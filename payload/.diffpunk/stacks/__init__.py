"""Declarative technology stack specifications and registry."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import local_state

STACK_FILE_LIMIT = 256 * 1024
ALLOWED_HOOKS = frozenset({'browser_js', 'swift_manifest', 'node_package', 'jvm_wrapper', 'spring_config', 'apple_project', 'node_server'})
REQUIRED_KEYS = frozenset({'schema', 'id'})
OPTIONAL_KEYS = frozenset({
    'display_name',
    'extends',
    'replace_builtin',
    'priority',
    'file_suffixes',
    'exclude_suffixes',
    'task_file_suffixes',
    'manifest_files',
    'path_prefixes',
    'path_contains',
    'security_manifest_files',
    'security_path_patterns',
    'security_task_patterns',
    'bridge_write_suffixes',
    'bridge_write_contains',
    'quality_task_patterns',
    'sensitive_code_suffixes',
    'sensitive_code_patterns',
    'ui_suffixes',
    'review_guidance',
    'mr_review_guidance',
    'bridge_review_guidance',
    'checks',
    'suppress_builtin_checks',
    'analyzer_hook',
})
ALL_KEYS = REQUIRED_KEYS | OPTIONAL_KEYS

SCRIPT_SUFFIXES = ('.js', '.mjs', '.cjs', '.ts', '.mts', '.cts')
WEB_DIRS = frozenset({'web', 'website', 'frontend', 'client', 'browser', 'public'})
TOOL_DIRS = frozenset({
    'tools',
    'scripts',
    'bin',
    'cli',
    'server',
    'backend',
    'api',
    'tests',
    'test',
    '__tests__',
})


@dataclass(frozen=True)
class StackCheckSpec:
    manifest: str
    label: str
    argv: tuple[str, ...]
    basis: str
    component: str | None = None
    replace_builtin_checks: bool = False
    from_custom: bool = False


@dataclass(frozen=True)
class SuppressCheckSpec:
    manifest: str
    component: str | None = None


@dataclass(frozen=True)
class StackSpec:
    id: str
    display_name: str
    source: str
    priority: int
    file_suffixes: tuple[str, ...]
    exclude_suffixes: tuple[str, ...]
    task_file_suffixes: tuple[str, ...]
    manifest_files: tuple[str, ...]
    path_prefixes: tuple[str, ...]
    path_contains: tuple[str, ...]
    security_manifest_files: tuple[str, ...]
    security_path_patterns: tuple[re.Pattern[str], ...]
    security_task_patterns: tuple[re.Pattern[str], ...]
    bridge_write_suffixes: tuple[str, ...]
    bridge_write_contains: tuple[str, ...]
    quality_task_patterns: tuple[re.Pattern[str], ...]
    sensitive_code_suffixes: tuple[str, ...]
    sensitive_code_patterns: tuple[re.Pattern[str], ...]
    ui_suffixes: tuple[str, ...]
    review_guidance: str
    mr_review_guidance: str
    bridge_review_guidance: str
    checks: tuple[StackCheckSpec, ...]
    analyzer_hook: str | None
    extends: str | None = None
    replace_builtin: bool = False
    suppress_builtin_checks: tuple[SuppressCheckSpec, ...] = ()


def browser_scripts(paths: Iterable[str]) -> set[str]:
    """Use scoped HTML/UI files and recognizable web directories as browser JS evidence."""
    names = [PurePosixPath(path.lower()) for path in paths]
    anchors = {
        p.parent for p in names
        if p.suffix in ('.html', '.svelte', '.vue', '.jsx', '.tsx')
        or p.name == 'angular.json' or p.name.startswith('next.config.')
    }
    scripts: set[str] = set()
    for path in names:
        if path.suffix not in SCRIPT_SUFFIXES:
            continue
        dirs = set(path.parts[:-1])
        stem = path.stem
        tooling = (
            bool(dirs & TOOL_DIRS)
            or stem.endswith(('.config', '.test', '.spec'))
            or stem in ('gulpfile', 'gruntfile', 'webpackfile', 'server', 'backend')
        )
        if not tooling and (dirs & WEB_DIRS or any(parent in anchors for parent in path.parents)):
            scripts.add(path.as_posix())
    return scripts


COMPONENT_MANIFESTS = frozenset({
    'package.json', 'cargo.toml', 'package.swift', 'go.mod', 'pom.xml', 'pyproject.toml',
    'build.gradle', 'settings.gradle', 'build.gradle.kts', 'settings.gradle.kts', 'podfile', 'project.yml',
})
SPRING_CONFIG = re.compile(r'(?:application|bootstrap)(?:-[^/]+)?\.(?:ya?ml|properties)$')


def component_files(paths: Iterable[str]) -> dict[PurePosixPath, list[str]]:
    """Partition scoped paths by their nearest project manifest or conventional source root."""
    names = {PurePosixPath(path) for path in paths}
    roots = {
        p.parent for p in names
        if p.name.lower() in COMPONENT_MANIFESTS or p.suffix.lower() in ('.csproj', '.fsproj', '.vbproj')
    }
    roots.update(p.parent.parent for p in names if p.parent.suffix.lower() == '.xcodeproj')
    groups: dict[PurePosixPath, list[str]] = {}
    for path in sorted(names):
        root = next((p for p in path.parents if p in roots), None)
        if root is None:
            root = next((p.parent for p in path.parents if p.name.lower() == 'src'), path.parent)
        groups.setdefault(root, []).append(path.as_posix())
    return groups


def _str_list(obj: dict[str, Any], key: str, *, lower: bool = False) -> tuple[str, ...]:
    raw = obj.get(key, [])
    if not isinstance(raw, list) or any(not isinstance(item, str) or not item for item in raw):
        raise ValueError(f'Stack field {key} must be a list of nonempty strings')
    return tuple(item.lower() if lower else item for item in raw)


def _regex_list(
    obj: dict[str, Any],
    key: str,
    *,
    flags: int = 0,
) -> tuple[re.Pattern[str], ...]:
    patterns = _str_list(obj, key)
    compiled: list[re.Pattern[str]] = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(pattern, flags))
        except re.error as exc:
            raise ValueError(f'Invalid regex in stack field {key}: {exc}') from exc
    return tuple(compiled)


def validate_component_path(raw: Any) -> str:
    if not isinstance(raw, str) or not raw:
        raise ValueError('Invalid stack check component path')
    if '\\' in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError('Invalid stack check component path')
    if raw == '.':
        return '.'
    if raw.startswith('/') or raw.endswith('/') or (len(raw) >= 2 and raw[1] == ':' and raw[0].isalpha()):
        raise ValueError('Invalid stack check component path')
    parts = raw.split('/')
    if any(not part or part in ('.', '..') for part in parts):
        raise ValueError('Invalid stack check component path')
    return raw


def _parse_checks(obj: dict[str, Any], *, from_custom: bool = False) -> tuple[StackCheckSpec, ...]:
    raw = obj.get('checks', [])
    if not isinstance(raw, list):
        raise ValueError('Stack field checks must be a list')
    required_keys = frozenset({'manifest', 'label', 'argv', 'basis'})
    allowed_keys = required_keys | frozenset({'component', 'replace_builtin_checks'})
    parsed: list[StackCheckSpec] = []
    for entry in raw:
        if (
            not isinstance(entry, dict)
            or required_keys - set(entry)
            or set(entry) - allowed_keys
        ):
            raise ValueError('Invalid stack check entry')
        manifest = entry['manifest']
        label = entry['label']
        argv = entry['argv']
        basis = entry['basis']
        component = validate_component_path(entry['component']) if 'component' in entry else None
        replace_builtin_checks = entry.get('replace_builtin_checks', False)
        if type(replace_builtin_checks) is not bool:
            raise ValueError('Invalid replace_builtin_checks in stack check entry')
        if (
            not isinstance(manifest, str)
            or not manifest
            or not isinstance(label, str)
            or not label
            or not isinstance(argv, list)
            or not argv
            or any(not isinstance(arg, str) or not arg or '\x00' in arg for arg in argv)
            or basis not in ('convention', 'declared')
        ):
            raise ValueError('Invalid stack check fields')
        parsed.append(
            StackCheckSpec(
                manifest=manifest,
                label=label,
                argv=tuple(argv),
                basis=basis,
                component=component,
                replace_builtin_checks=replace_builtin_checks,
                from_custom=from_custom,
            )
        )
    return tuple(parsed)


def _parse_suppress_builtin_checks(obj: dict[str, Any]) -> tuple[SuppressCheckSpec, ...]:
    raw = obj.get('suppress_builtin_checks', [])
    if not isinstance(raw, list):
        raise ValueError('Stack field suppress_builtin_checks must be a list')
    allowed_keys = frozenset({'manifest', 'component'})
    parsed: list[SuppressCheckSpec] = []
    for entry in raw:
        if (
            not isinstance(entry, dict)
            or 'manifest' not in entry
            or set(entry) - allowed_keys
        ):
            raise ValueError('Invalid suppress_builtin_checks entry')
        manifest = entry['manifest']
        if not isinstance(manifest, str) or not manifest or '/' in manifest or '\\' in manifest:
            raise ValueError('Invalid suppress_builtin_checks manifest')
        component = validate_component_path(entry['component']) if 'component' in entry else None
        spec = SuppressCheckSpec(manifest=manifest, component=component)
        if spec not in parsed:
            parsed.append(spec)
    return tuple(parsed)


def _merge_strs(base: tuple[str, ...], extra: tuple[str, ...]) -> tuple[str, ...]:
    if not extra:
        return base
    merged = list(base)
    for item in extra:
        if item not in merged:
            merged.append(item)
    return tuple(merged)


def _merge_regexes(
    base: tuple[re.Pattern[str], ...],
    extra: tuple[re.Pattern[str], ...],
) -> tuple[re.Pattern[str], ...]:
    if not extra:
        return base
    seen = {(pat.pattern, pat.flags) for pat in base}
    merged = list(base)
    for pat in extra:
        key = (pat.pattern, pat.flags)
        if key not in seen:
            seen.add(key)
            merged.append(pat)
    return tuple(merged)


def _merge_guidance(base: str, extra: str, *, key: str, source: str) -> str:
    if not extra:
        return base
    if not base or extra == base:
        return extra
    combined = f'{base} {extra}'
    if len(combined) > 4000:
        raise ValueError(f'Combined {key} exceeds limit in {source}')
    return combined


def _merge_checks(
    base: tuple[StackCheckSpec, ...],
    extra: tuple[StackCheckSpec, ...],
) -> tuple[StackCheckSpec, ...]:
    if not extra:
        return base
    override_keys = {(item.manifest.lower(), item.label, item.component) for item in extra}
    merged = [
        item
        for item in base
        if (item.manifest.lower(), item.label, item.component) not in override_keys
    ]
    for item in extra:
        if item not in merged:
            merged.append(item)
    return tuple(merged)


def _merge_suppressions(
    base: tuple[SuppressCheckSpec, ...],
    extra: tuple[SuppressCheckSpec, ...],
) -> tuple[SuppressCheckSpec, ...]:
    if not extra:
        return base
    merged = list(base)
    for item in extra:
        if item not in merged:
            merged.append(item)
    return tuple(merged)


def _decode_stack_object(data: bytes, *, source: str) -> dict[str, Any]:
    obj = local_state.decode_json(data)
    if not isinstance(obj, dict):
        raise ValueError(f'Stack file {source} must contain a JSON object')
    unknown = set(obj) - ALL_KEYS
    missing = REQUIRED_KEYS - set(obj)
    if unknown or missing:
        raise ValueError(f'Invalid stack keys in {source}')
    if type(obj['schema']) is not int or obj['schema'] != 1:
        raise ValueError(f'Unsupported stack schema in {source}')
    stack_id = obj['id']
    if (
        not isinstance(stack_id, str)
        or not local_state.IDENTIFIER_RE.fullmatch(stack_id)
        or stack_id == 'generic'
    ):
        raise ValueError(f'Invalid stack id in {source}')
    if 'extends' in obj:
        extends = obj['extends']
        if (
            not isinstance(extends, str)
            or not local_state.IDENTIFIER_RE.fullmatch(extends)
            or extends == 'generic'
        ):
            raise ValueError(f'Invalid extends in {source}')
        if extends != stack_id:
            raise ValueError(
                f'Stack extends in {source} must match id {stack_id!r} '
                '(use a standalone pack for a separate stack id)'
            )
    if 'replace_builtin' in obj and type(obj['replace_builtin']) is not bool:
        raise ValueError(f'Invalid replace_builtin in {source}')
    if 'extends' in obj and obj.get('replace_builtin', False):
        raise ValueError(f'Stack {source} cannot combine extends and replace_builtin')
    if 'extends' not in obj and 'display_name' not in obj:
        raise ValueError(f'Invalid stack keys in {source}')
    if 'display_name' in obj:
        display_name = obj['display_name']
        if not isinstance(display_name, str) or not 1 <= len(display_name) <= 80:
            raise ValueError(f'Invalid display_name in {source}')
    if 'priority' in obj:
        priority = obj['priority']
        if type(priority) is not int or not 0 <= priority <= 1000:
            raise ValueError(f'Invalid priority in {source}')
    if 'analyzer_hook' in obj:
        hook = obj['analyzer_hook']
        if hook is not None and (not isinstance(hook, str) or hook not in ALLOWED_HOOKS):
            raise ValueError(f'Unsupported analyzer_hook in {source}: {hook}')
    for text_key in ('review_guidance', 'mr_review_guidance', 'bridge_review_guidance'):
        val = obj.get(text_key, '')
        if not isinstance(val, str) or len(val) > 2000:
            raise ValueError(f'Invalid {text_key} in {source}')
    return obj


def _build_stack_spec(
    obj: dict[str, Any],
    *,
    source: str,
    base: StackSpec | None = None,
) -> StackSpec:
    stack_id = obj['id']
    extends = obj.get('extends')
    replace_builtin = bool(obj.get('replace_builtin', False))

    file_suffixes = _str_list(obj, 'file_suffixes', lower=True)
    exclude_suffixes = _str_list(obj, 'exclude_suffixes', lower=True)
    task_file_suffixes = _str_list(obj, 'task_file_suffixes', lower=True)
    manifest_files = _str_list(obj, 'manifest_files', lower=True)
    path_prefixes = _str_list(obj, 'path_prefixes', lower=True)
    path_contains = _str_list(obj, 'path_contains', lower=True)
    security_manifest_files = _str_list(obj, 'security_manifest_files', lower=True)
    security_path_patterns = _regex_list(obj, 'security_path_patterns', flags=re.I)
    security_task_patterns = _regex_list(obj, 'security_task_patterns', flags=re.I)
    bridge_write_suffixes = _str_list(obj, 'bridge_write_suffixes', lower=True)
    bridge_write_contains = _str_list(obj, 'bridge_write_contains', lower=True)
    quality_task_patterns = _regex_list(obj, 'quality_task_patterns', flags=re.I)
    sensitive_code_suffixes = _str_list(obj, 'sensitive_code_suffixes', lower=True)
    sensitive_code_patterns = _regex_list(obj, 'sensitive_code_patterns')
    ui_suffixes = _str_list(obj, 'ui_suffixes', lower=True)
    review_guidance = obj.get('review_guidance', '')
    mr_review_guidance = obj.get('mr_review_guidance', '')
    bridge_review_guidance = obj.get('bridge_review_guidance', '')
    checks = _parse_checks(obj, from_custom=source.startswith('custom/'))
    suppress_builtin_checks = _parse_suppress_builtin_checks(obj)

    if extends is not None:
        if base is None or base.id != extends:
            raise ValueError(f'Stack {source} extends unknown base stack: {extends}')
        return StackSpec(
            id=stack_id,
            display_name=obj['display_name'] if 'display_name' in obj else base.display_name,
            source=source,
            priority=obj['priority'] if 'priority' in obj else base.priority,
            file_suffixes=_merge_strs(base.file_suffixes, file_suffixes),
            exclude_suffixes=_merge_strs(base.exclude_suffixes, exclude_suffixes),
            task_file_suffixes=_merge_strs(base.task_file_suffixes, task_file_suffixes),
            manifest_files=_merge_strs(base.manifest_files, manifest_files),
            path_prefixes=_merge_strs(base.path_prefixes, path_prefixes),
            path_contains=_merge_strs(base.path_contains, path_contains),
            security_manifest_files=_merge_strs(
                base.security_manifest_files,
                security_manifest_files,
            ),
            security_path_patterns=_merge_regexes(
                base.security_path_patterns,
                security_path_patterns,
            ),
            security_task_patterns=_merge_regexes(
                base.security_task_patterns,
                security_task_patterns,
            ),
            bridge_write_suffixes=_merge_strs(base.bridge_write_suffixes, bridge_write_suffixes),
            bridge_write_contains=_merge_strs(base.bridge_write_contains, bridge_write_contains),
            quality_task_patterns=_merge_regexes(base.quality_task_patterns, quality_task_patterns),
            sensitive_code_suffixes=_merge_strs(
                base.sensitive_code_suffixes,
                sensitive_code_suffixes,
            ),
            sensitive_code_patterns=_merge_regexes(
                base.sensitive_code_patterns,
                sensitive_code_patterns,
            ),
            ui_suffixes=_merge_strs(base.ui_suffixes, ui_suffixes),
            review_guidance=_merge_guidance(
                base.review_guidance,
                review_guidance,
                key='review_guidance',
                source=source,
            ),
            mr_review_guidance=_merge_guidance(
                base.mr_review_guidance,
                mr_review_guidance,
                key='mr_review_guidance',
                source=source,
            ),
            bridge_review_guidance=_merge_guidance(
                base.bridge_review_guidance,
                bridge_review_guidance,
                key='bridge_review_guidance',
                source=source,
            ),
            checks=_merge_checks(base.checks, checks),
            analyzer_hook=obj['analyzer_hook'] if 'analyzer_hook' in obj else base.analyzer_hook,
            extends=base.id,
            replace_builtin=False,
            suppress_builtin_checks=_merge_suppressions(
                base.suppress_builtin_checks,
                suppress_builtin_checks,
            ),
        )

    if base is not None:
        raise ValueError(f'Unexpected base stack for {source}')

    return StackSpec(
        id=stack_id,
        display_name=obj['display_name'],
        source=source,
        priority=obj.get('priority', 100),
        file_suffixes=file_suffixes,
        exclude_suffixes=exclude_suffixes,
        task_file_suffixes=task_file_suffixes,
        manifest_files=manifest_files,
        path_prefixes=path_prefixes,
        path_contains=path_contains,
        security_manifest_files=security_manifest_files,
        security_path_patterns=security_path_patterns,
        security_task_patterns=security_task_patterns,
        bridge_write_suffixes=bridge_write_suffixes,
        bridge_write_contains=bridge_write_contains,
        quality_task_patterns=quality_task_patterns,
        sensitive_code_suffixes=sensitive_code_suffixes,
        sensitive_code_patterns=sensitive_code_patterns,
        ui_suffixes=ui_suffixes,
        review_guidance=review_guidance,
        mr_review_guidance=mr_review_guidance,
        bridge_review_guidance=bridge_review_guidance,
        checks=checks,
        analyzer_hook=obj.get('analyzer_hook'),
        extends=None,
        replace_builtin=replace_builtin,
        suppress_builtin_checks=suppress_builtin_checks,
    )


def parse_stack_spec(
    data: bytes,
    *,
    source: str,
    base: StackSpec | None = None,
) -> StackSpec:
    obj = _decode_stack_object(data, source=source)
    return _build_stack_spec(obj, source=source, base=base)


class StackRegistry:
    """Loaded collection of built-in and project-local stack packs."""

    def __init__(self, specs: list[StackSpec]) -> None:
        ordered = sorted(specs, key=lambda spec: (spec.priority, spec.id))
        self._specs = {spec.id: spec for spec in ordered}

    def all(self) -> tuple[StackSpec, ...]:
        return tuple(self._specs.values())

    def ids(self) -> tuple[str, ...]:
        return tuple(self._specs.keys())

    def get(self, stack_id: str) -> StackSpec | None:
        return self._specs.get(stack_id)

    def markers_for_path(self, path: str, browser: set[str] | tuple[str, ...] = ()) -> list[str]:
        low = path.lower()
        name = PurePosixPath(low).name
        matches: list[str] = []
        for spec in self._specs.values():
            if spec.exclude_suffixes and low.endswith(spec.exclude_suffixes):
                continue
            matched = False
            if spec.analyzer_hook == 'browser_js' and low in browser:
                matched = True
            if not matched and spec.file_suffixes and low.endswith(spec.file_suffixes):
                matched = True
            if not matched and spec.manifest_files and (
                name in spec.manifest_files
                or any('/' in item and low.endswith(item) for item in spec.manifest_files)
            ):
                matched = True
            if not matched and spec.path_prefixes and low.startswith(spec.path_prefixes):
                matched = True
            if not matched and any(token in low for token in spec.path_contains):
                matched = True
            if matched:
                matches.append(spec.id)
        return matches

    def component_markers(
        self, root: PurePosixPath, paths: list[str], browser: set[str],
    ) -> dict[str, list[str]]:
        markers = {path: self.markers_for_path(path, browser) for path in paths}
        active = {key for values in markers.values() for key in values}
        jvm = bool(active & {'java', 'kotlin', 'gradle', 'maven', 'spring-boot'})
        apple = bool(active & {'swift', 'ios'})
        for path, values in markers.items():
            local = PurePosixPath(path).relative_to(root)
            name = local.name.lower()
            dirs = {part.lower() for part in local.parts[:-1]}
            if root.name:
                dirs.add(root.name.lower())
            hooks: set[str] = set()
            if jvm and SPRING_CONFIG.fullmatch(name) and (
                len(local.parts) == 1 or local.parent.as_posix().lower() in
                ('config', 'src/main/resources', 'src/test/resources')
            ):
                hooks.add('spring_config')
            if apple and name == 'project.yml':
                hooks.add('apple_project')
            if local.suffix.lower() in SCRIPT_SUFFIXES and (
                dirs & {'server', 'backend'} or local.stem.lower() in ('server', 'backend')
            ):
                hooks.add('node_server')
            if hooks:
                values.extend(
                    spec.id for spec in self.all()
                    if spec.analyzer_hook in hooks and spec.id not in values
                )
        return markers

    def detect_stacks(
        self, paths: Iterable[str], browser: set[str] | None = None,
    ) -> list[str]:
        found: set[str] = set()
        for root, group in component_files(paths).items():
            scripts = browser_scripts(group) if browser is None else browser
            for values in self.component_markers(root, group, scripts).values():
                found.update(values)
        return [key for key in self.ids() if key in found] or ['generic']

    def sensitive_code(self, path: str, added_text: str) -> bool:
        low = path.lower()
        for spec in self._specs.values():
            if not spec.sensitive_code_patterns:
                continue
            if spec.sensitive_code_suffixes and not low.endswith(spec.sensitive_code_suffixes):
                continue
            if any(pattern.search(added_text) for pattern in spec.sensitive_code_patterns):
                return True
        return False

    def sensitive_suffixes(self) -> tuple[str, ...]:
        suffixes: set[str] = set()
        for spec in self._specs.values():
            suffixes.update(spec.sensitive_code_suffixes)
        return tuple(sorted(suffixes))

    def describe(self) -> list[dict[str, Any]]:
        described: list[dict[str, Any]] = []
        for spec in self._specs.values():
            item: dict[str, Any] = {
                'id': spec.id,
                'display_name': spec.display_name,
                'source': spec.source,
                'priority': spec.priority,
                'file_suffixes': list(spec.file_suffixes),
                'exclude_suffixes': list(spec.exclude_suffixes),
                'task_file_suffixes': list(spec.task_file_suffixes),
                'manifest_files': list(spec.manifest_files),
                'analyzer_hook': spec.analyzer_hook,
            }
            if spec.extends is not None:
                item['extends'] = spec.extends
            if spec.replace_builtin:
                item['replace_builtin'] = True
            described.append(item)
        return described


def _load_raw_dir(directory: Path, *, source_label: str) -> list[tuple[str, dict[str, Any]]]:
    if not directory.exists():
        return []
    local_state.checked_directory(directory)
    entries: list[tuple[str, dict[str, Any]]] = []
    for entry in sorted(directory.iterdir()):
        if entry.suffix != '.json':
            continue
        source = f'{source_label}/{entry.name}'
        data = local_state.read_file(entry, STACK_FILE_LIMIT)
        entries.append((source, _decode_stack_object(data, source=source)))
    return entries


def load_registry(base_dir: Path | None = None) -> StackRegistry:
    package_dir = (base_dir / 'stacks') if base_dir is not None else Path(__file__).resolve().parent
    builtin_raw = _load_raw_dir(package_dir / 'builtin', source_label='builtin')
    custom_raw = _load_raw_dir(package_dir / 'custom', source_label='custom')

    builtin_map: dict[str, StackSpec] = {}
    for source, obj in builtin_raw:
        if 'extends' in obj or 'replace_builtin' in obj or 'suppress_builtin_checks' in obj:
            raise ValueError(
                f'Built-in stack {source} cannot use extends, replace_builtin, or suppress_builtin_checks'
            )
        spec = _build_stack_spec(obj, source=source)
        if spec.id in builtin_map:
            raise ValueError(f'Duplicate built-in stack id: {spec.id}')
        builtin_map[spec.id] = spec

    merged: dict[str, StackSpec] = dict(builtin_map)
    seen_custom: set[str] = set()
    for source, obj in custom_raw:
        stack_id = obj['id']
        if stack_id in seen_custom:
            raise ValueError(f'Duplicate custom stack id: {stack_id}')
        seen_custom.add(stack_id)

        extends = obj.get('extends')
        replace_builtin = bool(obj.get('replace_builtin', False))
        if extends is not None:
            if extends not in builtin_map:
                raise ValueError(f'Custom stack {source} extends unknown built-in stack: {extends}')
            merged[stack_id] = _build_stack_spec(obj, source=source, base=builtin_map[extends])
        elif replace_builtin:
            if stack_id not in builtin_map:
                raise ValueError(
                    f'Custom stack {source} sets replace_builtin for unknown built-in stack: '
                    f'{stack_id}'
                )
            merged[stack_id] = _build_stack_spec(obj, source=source)
        else:
            if stack_id in builtin_map:
                raise ValueError(
                    f'Custom stack {source} collides with built-in stack {stack_id!r}; '
                    f'set "extends": "{stack_id}" to customize it or "replace_builtin": true '
                    'to replace it completely'
                )
            merged[stack_id] = _build_stack_spec(obj, source=source)
    return StackRegistry(list(merged.values()))
