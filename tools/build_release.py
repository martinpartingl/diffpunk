#!/usr/bin/env python3
"""Build a deterministic versioned installation archive from the source checkout."""
from __future__ import annotations

import argparse
import ast
import re
import stat
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_FILES = (
    'LICENSE',
    'README.md',
    'CHEATSHEET.md',
    'CHANGELOG.md',
    'pyproject.toml',
    'install.py',
    'create_smoke.py',
)
UPGRADE_MANIFEST = re.compile(r'previous-\d+\.\d+\.\d+\.json')
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
BUILD_ARTIFACTS = frozenset({'.DS_Store', '.git', '__pycache__', '.pytest_cache'})
PRIVATE_STATE = Path('payload/.diffpunk/state')


def get_version(root: Path = ROOT) -> str:
    path = root / 'payload/.diffpunk/local_state.py'
    module = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    for node in module.body:
        if not isinstance(node, ast.Assign) or not any(
            isinstance(target, ast.Name) and target.id == 'VERSION' for target in node.targets
        ):
            continue
        version = ast.literal_eval(node.value)
        if isinstance(version, str) and re.fullmatch(
            r'(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)',
            version,
        ):
            return version
    raise ValueError(f'No release version in {path.relative_to(root)}')


def verify_version_sync(version: str, root: Path = ROOT) -> None:
    checks = (
        (root / 'README.md', version),
        (root / 'CHEATSHEET.md', version),
        (root / 'CHANGELOG.md', f'## [{version}]'),
        (root / 'pyproject.toml', f'version = "{version}"'),
        (root / 'payload/.agents/skills/diffpunk/SKILL.md', version.rsplit('.', 1)[0]),
    )
    for path, marker in checks:
        if not path.is_file():
            raise ValueError(f'Missing expected release file: {path.relative_to(root)}')
        if marker not in path.read_text(encoding='utf-8'):
            raise ValueError(
                f'Version {marker!r} not found in {path.relative_to(root)}'
            )
    root_license = root / 'LICENSE'
    payload_license = root / 'payload/.diffpunk/LICENSE'
    if not root_license.is_file() or not payload_license.is_file():
        raise ValueError('Both LICENSE and payload/.diffpunk/LICENSE must exist')
    if root_license.read_bytes() != payload_license.read_bytes():
        raise ValueError('payload/.diffpunk/LICENSE must match root LICENSE')


def source_files(root: Path = ROOT) -> Iterator[Path]:
    files = [root / name for name in PACKAGE_FILES]
    files.extend(
        path for path in root.glob('previous-*.json') if UPGRADE_MANIFEST.fullmatch(path.name)
    )
    for name in ('docs', 'examples', 'payload', 'tests', 'tools'):
        directory = root / name
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(f'Expected a real directory at {name}')
        for path in directory.rglob('*'):
            relative = path.relative_to(root)
            if set(relative.parts) & BUILD_ARTIFACTS:
                continue
            if relative == PRIVATE_STATE or PRIVATE_STATE in relative.parents:
                continue
            if path.suffix in ('.pyc', '.pyo'):
                continue
            if path.is_dir() and not path.is_symlink():
                continue
            files.append(path)
    for path in sorted(files):
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f'Expected a regular file at {path.relative_to(root)}')
        yield path


def build_archive(
    destination: Path,
    package_name: str,
    files: list[Path],
    *,
    root: Path = ROOT,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.release-') as scratch:
        temporary = Path(scratch) / destination.name
        with zipfile.ZipFile(temporary, 'w') as archive:
            for path in files:
                name = (Path(package_name) / path.relative_to(root)).as_posix()
                entry = zipfile.ZipInfo(name, ZIP_TIMESTAMP)
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(
                    entry,
                    path.read_bytes(),
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                )
        with zipfile.ZipFile(temporary) as archive:
            if damaged := archive.testzip():
                raise ValueError(f'Damaged ZIP entry: {damaged}')
        temporary.replace(destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--output',
        type=Path,
        help='ZIP path, defaults to dist/<package>-<version>.zip',
    )
    args = parser.parse_args()
    version = get_version()
    verify_version_sync(version)
    package_name = f'diffpunk-{version}'
    destination = args.output or ROOT / 'dist' / f'{package_name}.zip'
    files = list(source_files())
    if destination.suffix.lower() != '.zip' or destination.resolve() in files:
        parser.error('Choose a .zip output path outside the packaged source files')
    build_archive(destination, package_name, files)
    print(destination.absolute())


if __name__ == '__main__':
    main()
