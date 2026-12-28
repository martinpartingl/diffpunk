"""Static inspection of a Git revision and private report generation."""
from __future__ import annotations

import json
import os
import re
import shlex
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import local_state
import stacks
import swift_manifest

GitRunner = Callable[..., bytes]

FORMAT = 'diffpunk-inspection'
SCHEMA = 1
MARKER = f'<!-- diffpunk-inspection schema {SCHEMA} -->'
REPORT_SCHEMAS = (SCHEMA,)
REPORT_LIMIT = 16 * 1024 * 1024
MANIFEST_LIMIT = 512 * 1024
MAX_FILES = 200_000
SKIP_DIRS = frozenset({
    '.diffpunk',
    '.agents',
    '.codex',
    '.gemini',
    '.ssh',
    '.aws',
    '.config',
    '.git',
    'node_modules',
    'target',
    'vendor',
    '.venv',
    '__pycache__',
})
SOURCE_TYPES = {
    '.py': 'python',
    '.go': 'go',
    '.swift': 'swift',
    '.cs': 'dotnet',
    '.fs': 'dotnet',
    '.dart': 'dart',
    '.rb': 'ruby',
    '.php': 'php',
    '.ex': 'elixir',
    '.exs': 'elixir',
    '.zig': 'zig',
    '.scala': 'scala',
    '.js': 'javascript',
    '.mjs': 'javascript',
    '.cjs': 'javascript',
}
MARKERS = {
    'cargo.toml': 'rust',
    'package.json': 'javascript',
    'pom.xml': 'maven',
    'pyproject.toml': 'python',
    'setup.py': 'python',
    'setup.cfg': 'python',
    'requirements.txt': 'python',
    'pipfile': 'python',
    'pytest.ini': 'python',
    'tox.ini': 'python',
    'go.mod': 'go',
    'go.work': 'go',
    'package.swift': 'swift',
    'gradlew': 'gradle',
    'build.gradle': 'gradle',
    'build.gradle.kts': 'gradle',
    'settings.gradle': 'gradle',
    'settings.gradle.kts': 'gradle',
    'gemfile': 'ruby',
    'composer.json': 'php',
    'pubspec.yaml': 'dart',
    'mix.exs': 'elixir',
    'build.zig': 'zig',
    'build.sbt': 'scala',
}
FRAMEWORK_CONFIG = re.compile(r'(vite|next|astro)\.config\.(ts|js|mts|mjs|cjs|cts)')
PACKAGES = {
    'vite': 'vite',
    'next': 'next',
    'astro': 'astro',
    'react': 'react',
    'vue': 'vue',
    'svelte': 'svelte',
    '@angular/core': 'angular',
    '@tauri-apps/api': 'tauri',
    '@tauri-apps/cli': 'tauri',
}
CHECK_SCRIPTS = (
    'test',
    'test:unit',
    'test:integration',
    'test:e2e',
    'lint',
    'typecheck',
    'check',
    'build',
)
PACKAGE_LOCKS = {
    'npm': ('package-lock.json', 'npm-shrinkwrap.json'),
    'pnpm': ('pnpm-lock.yaml',),
    'yarn': ('yarn.lock',),
    'bun': ('bun.lock', 'bun.lockb'),
}
COMPONENT_CHECKS = {
    'Cargo.toml': ('test', ('cargo', 'test')),
    'go.mod': ('test', ('go', 'test', './...')),
    'pytest.ini': ('test', ('python3', '-m', 'pytest')),
    'tox.ini': ('test', ('python3', '-m', 'tox')),
    'mix.exs': ('test', ('mix', 'test')),
}
STATUS_MEANINGS = {
    'found': 'Declared script or convention-based candidate. Run it explicitly to verify it.',
    'blocked': 'Missing or ambiguous static information prevents a reliable command suggestion.',
    'verified': 'Successful execution evidence. Static inspection does not assign this status.',
}


def committed_files(
    root: Path,
    git: GitRunner,
    head: str,
) -> tuple[dict[PurePosixPath, tuple[str, str]], Counter[str]]:
    listing = git(root, 'ls-tree', '-r', '-z', head).split(b'\0')
    if len(listing) > MAX_FILES + 1:
        raise ValueError(f'Inspection is limited to {MAX_FILES} tracked entries')
    files: dict[PurePosixPath, tuple[str, str]] = {}
    skipped: Counter[str] = Counter()
    for entry in listing:
        if not entry:
            continue
        meta, name = entry.split(b'\t', 1)
        mode, kind, oid = meta.decode('ascii').split()
        path = PurePosixPath(name.decode('utf-8', 'surrogateescape'))
        if kind != 'blob' or mode not in ('100644', '100755'):
            skipped['nonregular_git_entries'] += 1
        elif any(part in SKIP_DIRS for part in path.parts[:-1]):
            skipped['managed_or_dependency_directories'] += 1
        else:
            files[path] = (mode, oid)
    return files, skipped


def manifest_kind(
    path: PurePosixPath,
    registry: stacks.StackRegistry,
) -> tuple[str, PurePosixPath] | None:
    name = path.name.lower()
    for spec in registry.all():
        if name in spec.manifest_files:
            return spec.id, path.parent
    if name in MARKERS:
        return MARKERS[name], path.parent
    if path.suffix.lower() in ('.csproj', '.fsproj', '.vbproj', '.sln', '.slnx'):
        return 'dotnet', path.parent
    if (name, path.parent.suffix.lower()) in (
        ('project.pbxproj', '.xcodeproj'),
        ('contents.xcworkspacedata', '.xcworkspace'),
    ):
        return 'swift', path.parent.parent
    if name.startswith('tauri.conf.') or name == 'tauri.toml':
        return 'tauri', path.parent
    framework = FRAMEWORK_CONFIG.fullmatch(name)
    if framework:
        return framework[1], path.parent
    return None


def manifest_bytes(root: Path, git: GitRunner, oid: str) -> bytes:
    try:
        size = int(git(root, 'cat-file', '-s', oid))
        if size > MANIFEST_LIMIT:
            raise ValueError('Package manifest exceeds the inspection size limit')
        return git(root, 'cat-file', 'blob', oid)
    except RuntimeError as exc:
        raise ValueError('Committed package manifest is unavailable locally') from exc


def load_package(root: Path, git: GitRunner, oid: str) -> dict[str, Any]:
    raw = manifest_bytes(root, git, oid)
    try:
        package = local_state.decode_json(raw)
        if not isinstance(package, dict) or not isinstance(package.get('scripts', {}), dict):
            raise ValueError()
    except (ValueError, RecursionError):
        raise ValueError('Invalid package.json or scripts object') from None
    return package


def command(
    label: str,
    directory: PurePosixPath,
    source: PurePosixPath,
    argv: tuple[str, ...] | list[str],
    basis: str = 'convention',
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        'label': label,
        'cwd': directory.as_posix(),
        'source': source.as_posix(),
        'argv': list(argv),
        'basis': basis,
        'status': 'blocked' if reason else 'found',
        'reason': reason or STATUS_MEANINGS['found'],
    }


def package_manager(
    directory: PurePosixPath,
    files: dict[PurePosixPath, tuple[str, str]],
    packages: dict[PurePosixPath, dict[str, Any]],
) -> tuple[str | None, str | None]:
    for folder in (directory, *directory.parents):
        declaration = packages.get(folder, {}).get('packageManager')
        declared = declaration.split('@', 1)[0] if isinstance(declaration, str) else None
        locks = {
            name
            for name, markers in PACKAGE_LOCKS.items()
            if any(folder / marker in files for marker in markers)
        }
        if declaration is not None:
            if declared not in PACKAGE_LOCKS:
                return None, 'Unrecognized packageManager declaration'
            if locks - {declared}:
                return None, 'packageManager and lockfiles disagree'
            return declared, None
        if len(locks) == 1:
            return next(iter(locks)), None
        if locks:
            return None, 'Several package managers have lockfiles here'
    return None, 'Package manager is undetermined. Check the project instructions.'


def package_checks(
    directory: PurePosixPath,
    files: dict[PurePosixPath, tuple[str, str]],
    packages: dict[PurePosixPath, dict[str, Any]],
) -> Iterator[dict[str, Any]]:
    path = directory / 'package.json'
    manager, problem = package_manager(directory, files, packages)
    scripts = packages[directory].get('scripts', {})
    for script in CHECK_SCRIPTS:
        if script not in scripts:
            continue
        if not isinstance(scripts[script], str) or not scripts[script].strip():
            yield command(script, directory, path, (), 'declared', 'Script has no valid command')
        else:
            argv = (manager, 'run', script) if manager else ()
            yield command(script, directory, path, argv, 'declared', problem)


def swift_checks(directory: PurePosixPath, info: dict[str, Any]) -> Iterator[dict[str, Any]]:
    path = directory / 'Package.swift'
    manifest = command('manifest', directory, path, ('swift', 'package', 'dump-package'))
    manifest['reason'] = (
        'Manifest evaluation only. Native compilation and tests require separate validation.'
    )
    yield manifest
    reasons: list[str] = []
    if info.get('manifest_unresolved'):
        reasons.append('Evaluate the manifest to resolve conditional or dynamic declarations')
    if info['apple_destination']:
        reasons.append(
            'Choose a destination for the declared Apple platform and verify the project setup'
        )
    if any(dep['status'] != 'present-in-head' for dep in info['local_dependencies']):
        reasons.append(
            'The revision does not provide evidence for every declared local SwiftPM dependency'
        )
    if info['test_target'] == 'unresolved' and not info.get('manifest_unresolved'):
        reasons.append('Evaluate the manifest to resolve its target declarations')
    reason = '. '.join(reasons) or None
    argv = () if reason else ('swift', 'build')
    yield command('native build', directory, path, argv, reason=reason)
    if info['test_target'] == 'declared':
        yield command('test', directory, path, () if reason else ('swift', 'test'), reason=reason)


def maven_modules(raw: bytes, root: PurePosixPath) -> set[PurePosixPath]:
    """Accept literal aggregator membership only, without evaluating Maven models."""
    text = raw.decode('utf-8-sig')
    if '<!DOCTYPE' in text or '<!ENTITY' in text:
        return set()
    project = ET.fromstring(text)
    modules = set()
    for element in project.findall('./{*}modules/{*}module'):
        name = (element.text or '').strip()
        path = PurePosixPath(name)
        if name and not path.is_absolute() and '..' not in path.parts and '$' not in name:
            modules.add(root / (path.parent if path.name == 'pom.xml' else path))
    return modules


def wrapper_command(
    directory: PurePosixPath, tool: str, files: dict[PurePosixPath, tuple[str, str]],
    modules: dict[PurePosixPath, set[PurePosixPath]],
) -> str:
    name = 'gradlew' if tool == 'gradle' else 'mvnw'
    member = directory
    for parent in (directory, *directory.parents):
        if tool == 'mvn' and parent != directory and parent / 'pom.xml' in files:
            if member not in modules.get(parent, set()):
                break
            member = parent
        wrapper = parent / name
        if wrapper in files:
            if files[wrapper][0] == '100755':
                relative = os.path.relpath(wrapper, directory)
                return relative if relative.startswith('../') else './' + relative
            break
        if tool == 'gradle' and any(parent / setting in files for setting in
                                     ('settings.gradle', 'settings.gradle.kts')):
            break
        if tool == 'mvn' and any(parent / '.mvn' / marker in files for marker in
                                  ('maven.config', 'extensions.xml', 'wrapper/maven-wrapper.properties')):
            break
    return tool


def component_checks(
    directory: PurePosixPath,
    manifests: list[PurePosixPath],
    files: dict[PurePosixPath, tuple[str, str]],
    packages: dict[PurePosixPath, dict[str, Any]],
    swift_packages: dict[PurePosixPath, dict[str, Any]],
    registry: stacks.StackRegistry,
    modules: dict[PurePosixPath, set[PurePosixPath]],
) -> Iterator[dict[str, Any]]:
    dir_posix = directory.as_posix()
    custom_checks: dict[str, list[stacks.StackCheckSpec]] = defaultdict(list)
    builtin_pack_checks: dict[str, list[stacks.StackCheckSpec]] = defaultdict(list)
    suppressed_manifests: set[str] = set()
    owned_manifests: set[str] = set()
    for spec in registry.all():
        owned_manifests.update(spec.manifest_files)
        for sup in spec.suppress_builtin_checks:
            if sup.component is None or sup.component == dir_posix:
                suppressed_manifests.add(sup.manifest.lower())
        applicable = [
            item for item in spec.checks if item.component is None or item.component == dir_posix
        ]
        # An extending pack's check replaces the inherited one wherever it applies.
        overridden = {(item.manifest.lower(), item.label) for item in applicable if item.from_custom}
        for check_spec in applicable:
            manifest = check_spec.manifest.lower()
            if check_spec.from_custom:
                custom_checks[manifest].append(check_spec)
            elif (manifest, check_spec.label) not in overridden:
                # Built-in commands depend on the tool's exact manifest spelling.
                builtin_pack_checks[check_spec.manifest].append(check_spec)
            if check_spec.replace_builtin_checks:
                suppressed_manifests.add(manifest)

    if directory in packages and 'package.json' not in suppressed_manifests:
        yield from package_checks(directory, files, packages)
    if directory in swift_packages and 'package.swift' not in suppressed_manifests:
        yield from swift_checks(directory, swift_packages[directory])
    for path in manifests:
        name = path.name
        key = name.lower()
        suppressed = key in suppressed_manifests
        if key in custom_checks:
            for check_spec in custom_checks[key]:
                yield command(
                    check_spec.label,
                    directory,
                    path,
                    check_spec.argv,
                    basis=check_spec.basis,
                )
        if not suppressed and name in builtin_pack_checks:
            for check_spec in builtin_pack_checks[name]:
                yield command(
                    check_spec.label,
                    directory,
                    path,
                    check_spec.argv,
                    basis=check_spec.basis,
                )
            continue
        if key in custom_checks or suppressed:
            continue
        if name in COMPONENT_CHECKS and key not in owned_manifests:
            label, argv = COMPONENT_CHECKS[name]
            yield command(label, directory, path, argv)
        elif name == 'pom.xml':
            executable = wrapper_command(directory, 'mvn', files, modules)
            yield command('test', directory, path, (executable, 'test'))
        elif name in ('settings.gradle', 'settings.gradle.kts', 'build.gradle', 'build.gradle.kts'):
            executable = wrapper_command(directory, 'gradle', files, modules)
            yield command('test', directory, path, (executable, 'test'))
        elif path.suffix.lower() in ('.sln', '.slnx', '.csproj', '.fsproj', '.vbproj'):
            yield command('test', directory, path, ('dotnet', 'test', './' + name))


def _suggest_custom_stacks(
    components: list[dict[str, Any]],
    registry: stacks.StackRegistry,
) -> list[dict[str, Any]]:
    """Build starter stack pack templates for report-only technologies."""
    known = set(registry.ids())
    grouped_suffixes: dict[str, set[str]] = defaultdict(set)
    grouped_manifests: dict[str, set[str]] = defaultdict(set)
    grouped_checks: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for ext, tech in SOURCE_TYPES.items():
        if tech not in known:
            grouped_suffixes[tech].add(ext)
    for marker, tech in MARKERS.items():
        if tech not in known:
            grouped_manifests[tech].add(marker)

    found_report_only: set[str] = set()
    for comp in components:
        for tech_info in comp['technologies']:
            tech = tech_info['technology']
            if tech_info['support'] == 'report-only' and tech not in known:
                if local_state.IDENTIFIER_RE.fullmatch(tech) and tech not in PACKAGES.values():
                    found_report_only.add(tech)
        # Checks are already deduplicated within each component. Keep their scope
        # even when another component has the same command or suppresses it.
        try:
            component = stacks.validate_component_path(comp['path'])
        except ValueError:
            # A Git directory may not be representable as a stack selector.
            continue
        for check in comp['checks']:
            if check['status'] == 'found' and check['argv']:
                source_name = PurePosixPath(check['source']).name.lower()
                tech_for_source = MARKERS.get(source_name)
                if tech_for_source and tech_for_source not in known:
                    grouped_checks[tech_for_source].append({
                        'manifest': PurePosixPath(check['source']).name,
                        'component': component,
                        'label': check['label'],
                        'argv': check['argv'],
                        'basis': check['basis'],
                    })

    suggestions: list[dict[str, Any]] = []
    for tech in sorted(found_report_only):
        suggestions.append({
            'target_file': f'.diffpunk/stacks/custom/{tech}.json',
            'template': {
                'schema': 1,
                'id': tech,
                'display_name': tech.replace('-', ' ').title(),
                'priority': 100,
                'file_suffixes': sorted(grouped_suffixes.get(tech, set())),
                'manifest_files': sorted(grouped_manifests.get(tech, set())),
                'security_manifest_files': sorted(grouped_manifests.get(tech, set())),
                'review_guidance': (
                    f'Inspect {tech} idioms, error handling, security boundaries, and test coverage.'
                ),
                'checks': grouped_checks.get(tech, []),
            },
        })
    return suggestions


def project_report(
    root: Path,
    git: GitRunner,
    *,
    stack_registry: stacks.StackRegistry | None = None,
) -> dict[str, Any]:
    registry = stack_registry or stacks.load_registry()
    head = git(root, 'rev-parse', '--verify', 'HEAD^{commit}').decode('ascii').strip()
    files, skipped = committed_files(root, git, head)
    roots: set[PurePosixPath] = {PurePosixPath('.')}
    manifests: dict[PurePosixPath, list[PurePosixPath]] = defaultdict(list)
    evidence: dict[PurePosixPath, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    packages: dict[PurePosixPath, dict[str, Any]] = {}
    swift_packages: dict[PurePosixPath, dict[str, Any]] = {}
    warnings: list[dict[str, str]] = []
    modules: dict[PurePosixPath, set[PurePosixPath]] = {}
    # Only aggregator POMs on a possible wrapper lookup path need their contents read.
    pom_roots = {path.parent for path in files if path.name == 'pom.xml'}
    wrappers = {path.parent for path in files if path.name == 'mvnw'}
    aggregators: set[PurePosixPath] = set()
    for module in pom_roots:
        ancestors = module.parents
        if module not in wrappers and any(parent in wrappers for parent in ancestors):
            aggregators.update(parent for parent in ancestors if parent in pom_roots)
    markers_by_path: dict[str, list[str]] = {}
    for component_root, group in stacks.component_files(p.as_posix() for p in files).items():
        markers_by_path.update(
            registry.component_markers(component_root, group, stacks.browser_scripts(group))
        )

    for path, (_, oid) in files.items():
        marker = manifest_kind(path, registry)
        if marker is not None:
            technology, directory = marker
            roots.add(directory)
            manifests[directory].append(path)
            evidence[directory][technology].add(path.as_posix())
        if path.name == 'package.json':
            try:
                packages[path.parent] = load_package(root, git, oid)
            except ValueError as exc:
                warnings.append({'path': path.as_posix(), 'status': 'blocked', 'reason': str(exc)})
        elif path.name == 'pom.xml' and path.parent in aggregators:
            try:
                modules[path.parent] = maven_modules(manifest_bytes(root, git, oid), path.parent)
            except (ValueError, ET.ParseError):
                warnings.append({'path': path.as_posix(), 'status': 'blocked',
                                 'reason': 'Cannot establish Maven aggregator membership'})
        elif path.name == 'Package.swift':
            try:
                raw = manifest_bytes(root, git, oid)
                swift_packages[path.parent] = swift_manifest.describe(
                    raw.decode('utf-8'),
                    path.parent,
                    files,
                )
            except ValueError as exc:
                reason = (
                    'Invalid UTF-8 in Package.swift' if isinstance(exc, UnicodeError) else str(exc)
                )
                warnings.append({'path': path.as_posix(), 'status': 'blocked', 'reason': reason})

    for directory, package in packages.items():
        for key in ('dependencies', 'devDependencies', 'peerDependencies'):
            dependencies = package.get(key)
            if isinstance(dependencies, dict):
                for name in set(dependencies) & PACKAGES.keys():
                    evidence[directory][PACKAGES[name]].add((directory / 'package.json').as_posix())

    count: Counter[PurePosixPath] = Counter()
    extensions: Counter[str] = Counter()
    stack_signals: dict[PurePosixPath, set[str]] = defaultdict(set)
    for path in files:
        area = next(parent for parent in path.parents if parent in roots)
        count[area] += 1
        name = path.as_posix()
        extension = path.suffix.lower()
        if extension:
            extensions[extension] += 1
        for technology in markers_by_path[name]:
            stack_signals[area].add(technology)
            evidence[area][technology].add(name)
        if extension in SOURCE_TYPES:
            evidence[area][SOURCE_TYPES[extension]].add(name)

    components: list[dict[str, Any]] = []
    all_stacks: set[str] = set()
    ordered_ids = registry.ids()
    for directory in sorted(roots, key=lambda item: item.as_posix()):
        technologies: list[dict[str, Any]] = []
        detected = [name for name in ordered_ids if name in stack_signals[directory]]
        all_stacks.update(detected)
        for name, paths in sorted(evidence[directory].items()):
            technologies.append({
                'technology': name,
                'support': 'router-detected' if name in detected else 'report-only',
                'evidence': sorted(paths)[:5],
                'evidence_count': len(paths),
            })
        checks: dict[tuple[str, tuple[str, ...], str], dict[str, Any]] = {}
        for check in component_checks(
            directory,
            manifests[directory],
            files,
            packages,
            swift_packages,
            registry,
            modules,
        ):
            identity = (check['label'], tuple(check['argv']), check['status'])
            checks.setdefault(identity, check)
        component: dict[str, Any] = {
            'path': directory.as_posix(),
            'file_count': count[directory],
            'router_stacks': detected or ['generic'],
            'technologies': technologies,
            'checks': list(checks.values()),
        }
        if directory in swift_packages:
            component['swift_package'] = swift_packages[directory]
        components.append(component)

    suggested = _suggest_custom_stacks(components, registry)
    return {
        'format': FORMAT,
        'schema': SCHEMA,
        'workspace_version': local_state.VERSION,
        'git_revision': head,
        'scope': 'regular Git HEAD entries',
        'file_count': len(files),
        'skipped_entries': dict(skipped),
        'router_stacks': [name for name in ordered_ids if name in all_stacks] or ['generic'],
        'file_extensions': dict(sorted(extensions.items(), key=lambda item: (-item[1], item[0]))[:30]),
        'components': components,
        'warnings': warnings,
        'suggested_custom_stacks': suggested,
        'check_statuses': STATUS_MEANINGS,
    }


def span(value: Any) -> str:
    visible = ''.join(ch if ch.isprintable() else ascii(ch)[1:-1] for ch in str(value))
    marker = '`' * (1 + max((len(run) for run in re.findall(r'`+', visible)), default=0))
    return f'{marker} {visible} {marker}'


def markdown(data: dict[str, Any]) -> str:
    lines = [
        MARKER,
        '# DiffPunk project inspection',
        '',
        f'Git revision {span(data["git_revision"])}. Scanned {data["file_count"]} tracked regular files.',
        '',
        'Router technologies: ' + ', '.join(data['router_stacks']) + '.',
        '',
        'The report contains static findings. Candidate commands require a separate validation run.',
        'Build prerequisites and access to dependencies are determined by the chosen validation run.',
        '',
    ]
    for component in data['components']:
        lines.extend([
            f'## {span(component["path"])}',
            '',
            f'Files in this component: {component["file_count"]}.',
            '',
        ])
        for info in component['technologies']:
            markers = ', '.join(map(span, info['evidence']))
            total = info['evidence_count']
            more = f' ({total} matching paths)' if total > len(info['evidence']) else ''
            lines.append(f'- **{info["technology"]}** ({info["support"]}) · {markers}{more}')
        if 'swift_package' in component:
            swift = component['swift_package']
            platform = ', '.join(map(span, swift['platforms'])) or 'unresolved or unspecified'
            lines.extend([
                '',
                'SwiftPM declarations',
                '',
                f'- Platforms: {platform}.',
                f'- Test target: {swift["test_target"]}.',
            ])
            for item in swift['local_dependencies']:
                dep_path = span(item['path']) if item['path'] else 'path omitted'
                lines.append(f'- Local dependency {dep_path} · {item["status"]}.')
        lines.extend(['', 'Candidate checks', ''])
        for check in component['checks']:
            description = shlex.join(check['argv']) if check['argv'] else check['label']
            lines.append(
                f'- {span(description)} · **{check["status"]}** ({check["basis"]}). '
                f'{check["reason"]} Source {span(check["source"])}.'
            )
        if not component['checks']:
            lines.append('Add a project-specific command when you validate this component.')
        lines.append('')
    if data.get('suggested_custom_stacks'):
        lines.extend(['## Suggested custom stacks', ''])
        for item in data['suggested_custom_stacks']:
            lines.append(
                f'- {span(item["template"]["id"])} → save refined template from `report.json` '
                f'to {span(item["target_file"])}.'
            )
        lines.append('')
    if data['warnings']:
        lines.extend(['## Findings', ''])
        for warning in data['warnings']:
            lines.append(
                f'- {span(warning["path"])} · **{warning["status"]}**. {warning["reason"]}.'
            )
        lines.append('')
    if data['file_extensions']:
        counts = ', '.join(
            f'{span(name)} ({cnt})' for name, cnt in data['file_extensions'].items()
        )
        lines.extend(['## File extensions', '', counts, ''])
    return '\n'.join(lines)


def existing_report(path: Path, dir_fd: int) -> bytes | None:
    try:
        data = local_state.read_file(path.name, REPORT_LIMIT, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    if path.suffix == '.json':
        try:
            obj = local_state.decode_json(data)
            owned = (
                isinstance(obj, dict)
                and obj.get('format') == FORMAT
                and type(obj.get('schema')) is int
                and obj['schema'] in REPORT_SCHEMAS
            )
        except (ValueError, RecursionError):
            owned = False
    else:
        owned = any(
            data.startswith(f'<!-- diffpunk-inspection schema {version} -->\n'.encode())
            for version in REPORT_SCHEMAS
        )
    if not owned:
        raise ValueError(f'Report path contains a file not generated by inspect: {path.name}')
    return data


def report(
    root: Path,
    state: Path,
    git: GitRunner,
    *,
    stack_registry: stacks.StackRegistry | None = None,
) -> dict[str, Any]:
    folder = state / 'inspect'
    relative = folder.relative_to(root).as_posix()
    filenames = ('report.md', 'report.json')
    if git(root, 'ls-files', '-z', '--', relative + '/'):
        raise ValueError('Inspection reports must be kept outside the Git index')
    for name in filenames:
        try:
            git(root, 'check-ignore', '--no-index', '-q', '--', f'{relative}/{name}')
        except RuntimeError as exc:
            raise ValueError('Inspection output must be ignored by Git') from exc

    data = project_report(root, git, stack_registry=stack_registry)
    documents = (markdown(data), json.dumps(data, indent=2, ensure_ascii=True) + '\n')
    encoded = tuple(doc.encode('utf-8') for doc in documents)
    if any(len(content) > REPORT_LIMIT for content in encoded):
        raise ValueError('Generated report exceeds the inspection size limit')
    local_state.checked_directory(folder, create=True)
    fd = os.open(folder, local_state.DIR_FLAGS)
    try:
        paths = tuple(folder / name for name in filenames)
        old = tuple(existing_report(path, fd) for path in paths)
        for path, previous, content, doc in zip(paths, old, encoded, documents):
            if previous != content:
                with local_state.private_text(
                    path,
                    replace=previous is not None,
                    limit=REPORT_LIMIT,
                    dir_fd=fd,
                ) as stream:
                    stream.write(doc)
    finally:
        os.close(fd)
    return {
        'markdown': f'{relative}/report.md',
        'json': f'{relative}/report.json',
        'revision': data['git_revision'],
        'components': len(data['components']),
        'router_stacks': data['router_stacks'],
    }
