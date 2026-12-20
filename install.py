#!/usr/bin/env python3
"""Install or upgrade managed DiffPunk files while preserving project state."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / 'payload/.diffpunk'))

import local_state  # noqa: E402

UPGRADE_MANIFEST_RE = re.compile(r'previous-\d+\.\d+\.\d+\.json')
PRESERVED_PATHS = frozenset({'.diffpunk/config.json'})
PRESERVED_PREFIXES = (
    '.diffpunk/stacks/custom/',
    '.diffpunk/providers/custom/',
    '.diffpunk/presets/',
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_previous_manifests(distribution: Path) -> list[dict[str, str]]:
    manifests: list[dict[str, str]] = []
    for path in sorted(distribution.glob('previous-*.json')):
        if not UPGRADE_MANIFEST_RE.fullmatch(path.name):
            continue
        data = local_state.decode_json(path.read_bytes())
        if not isinstance(data, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in data.items()
        ):
            raise RuntimeError(f'Invalid upgrade manifest: {path.name}')
        manifests.append(data)
    return manifests


def is_preserved_user_path(rel_posix: str) -> bool:
    if rel_posix in PRESERVED_PATHS:
        return True
    return any(rel_posix.startswith(prefix) for prefix in PRESERVED_PREFIXES)


def safe(root: Path, dst: Path) -> None:
    device = root.stat().st_dev
    for path in [dst, *dst.parents]:
        if path == root:
            break
        if path.is_symlink():
            raise RuntimeError(f'Symlink collision: {path}')
        if path.exists():
            if path.stat().st_dev != device:
                raise RuntimeError(f'Mounted path collision: {path}')
            if path != dst and not path.is_dir():
                raise RuntimeError(f'Parent collision: {path}')


def replace(dst: Path, content: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.upgrade-', dir=dst.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def check_existing_tasks(state: Path) -> None:
    for run in state.iterdir():
        if run.is_symlink():
            raise RuntimeError(f'Unsafe state entry: {run}')
        if not run.is_dir() or not re.fullmatch(r'[0-9a-f]{12}', run.name):
            continue
        file_path = run / 'state.json'
        if not file_path.exists() or not local_state.regular(file_path.lstat()):
            raise RuntimeError(f'Unrecognized state folder: {run}')
        obj: Any = local_state.decode_json(local_state.read_file(file_path, 4 * 1024 * 1024))
        if not isinstance(obj, dict) or obj.get('version') not in local_state.TASK_VERSIONS:
            raise RuntimeError(f'Unknown task version: {run.name}')


def run_install(project: Path, *, do_install: bool, do_upgrade: bool) -> None:
    root = project.resolve()
    distribution = Path(__file__).resolve().parent
    src = distribution / 'payload'
    old_manifests = load_previous_manifests(distribution)

    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    actual = subprocess.check_output(
        ['git', '-C', str(root), 'rev-parse', '--show-toplevel'],
        text=True,
        stderr=subprocess.DEVNULL,
        env=env,
    ).strip()
    if Path(actual).resolve() != root:
        raise RuntimeError('Specify exact Git root')

    state = root / '.diffpunk/state'
    safe(root, state)
    safe(root, state / 'lock')

    with contextlib.ExitStack() as stack:
        if do_install:
            root_fd = os.open(root, local_state.DIR_FLAGS)
            stack.callback(os.close, root_fd)
            try:
                fcntl.flock(root_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Another install or upgrade is running') from exc

        pending: list[tuple[Path, bytes, bytes | None]] = []
        for file_path in sorted(src.rglob('*')):
            if not file_path.is_file() or '__pycache__' in file_path.parts:
                continue
            rel = file_path.relative_to(src)
            rel_posix = rel.as_posix()
            dst = root / rel
            safe(root, dst)
            content = file_path.read_bytes()
            prior: bytes | None = None
            if dst.exists():
                if not local_state.regular(dst.lstat()):
                    raise RuntimeError(f'File collision: {dst}')
                prior = dst.read_bytes()
                if prior == content:
                    continue
                if is_preserved_user_path(rel_posix):
                    continue
                if not do_upgrade or not any(
                    digest(prior) == manifest.get(rel_posix) for manifest in old_manifests
                ):
                    raise RuntimeError(f'File collision (unknown/modified file): {dst}')
            pending.append((dst, content, prior))

        if (do_upgrade and state.parent.is_dir()) or (do_install and state.is_dir()):
            stack.enter_context(local_state.lock_state(state, read_only=not do_install))

        pending.sort(key=lambda item: (item[0].name == 'diffpunk.py', str(item[0])))
        upgrades = [item for item in pending if item[2] is not None]
        if upgrades and state.is_dir():
            check_existing_tasks(state)

        for dst, _, prior in pending:
            prefix = '' if do_install else 'WOULD '
            action = 'UPGRADE ' if prior is not None else 'INSTALL '
            print(f'{prefix}{action}{dst.relative_to(root)}')
        legacy_claude = root / '.diffpunk/providers/custom/claude.py'
        if do_upgrade and (legacy_claude.exists() or legacy_claude.is_symlink()):
            print(
                'NOTE: .diffpunk/providers/custom/claude.py is now shadowed by the built-in '
                "'claude' provider adapter and can be safely removed."
            )

        if do_install:
            made: list[tuple[Path, bytes | None]] = []
            if upgrades:
                backup = Path(tempfile.mkdtemp(prefix='upgrade-backup-', dir=state))
                for dst, _, prior in upgrades:
                    assert prior is not None
                    dest = backup / dst.relative_to(root)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(prior)
                    dest.chmod(0o600)
                print('Original managed files saved:', backup)
            try:
                for dst, content, prior in pending:
                    safe(root, dst)
                    if prior is None:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        local_state.write_bytes_atomic(
                            dst,
                            content,
                            replace=False,
                            mode=0o644,
                        )
                    else:
                        if dst.read_bytes() != prior:
                            raise RuntimeError(f'File changed during upgrade: {dst}')
                        replace(dst, content)
                    made.append((dst, prior))
            except Exception:
                for dst, prior in reversed(made):
                    if prior is None:
                        with contextlib.suppress(FileNotFoundError):
                            dst.unlink()
                    else:
                        replace(dst, prior)
                raise

        if do_install:
            print('Installed; fresh installs initially OFF; existing config preserved.')
        else:
            print('Dry run; no files changed.')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--install', action='store_true')
    parser.add_argument(
        '--upgrade',
        action='store_true',
        help='Upgrade known managed files verified against previous-*.json manifests',
    )
    args = parser.parse_args()
    run_install(args.project, do_install=args.install, do_upgrade=args.upgrade)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print('BLOCKED:', exc, file=sys.stderr)
        sys.exit(2)
