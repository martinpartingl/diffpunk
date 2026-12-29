"""Git wrappers, path safety validation, snapshot management, and patch verification."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import local_state

MAX_FILE_BYTES = 2_000_000
MAX_SNAPSHOT_BYTES = 20_000_000
MAX_SNAPSHOT_FILES = 2_000
MAX_PATCH_BYTES = 500_000
BATCH_CHUNK_OIDS = 64

PROTECTED_PARTS = frozenset({
    '.git',
    '.diffpunk',
    '.codex',
    '.gemini',
    '.ssh',
    '.aws',
    '.config',
    'node_modules',
    'target',
    '__pycache__',
})
SENSITIVE_FILENAMES = frozenset({
    'credentials.json',
    'secrets.json',
    'settings.xml',
    'id_rsa',
    'id_ed25519',
    'id_ecdsa',
    'id_dsa',
    '.npmrc',
    '.pypirc',
    '.netrc',
    '.git-credentials',
})
SENSITIVE_SUFFIXES = ('.pem', '.key', '.p12', '.pfx', '.jks', '.keystore')
PROTECTED_PREFIXES = ('.agents/skills/diffpunk',)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_digest(entries: dict[str, list[Any]]) -> str:
    encoded = json.dumps(entries, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return digest(encoded)


def git(
    root: Path,
    cwd: Path,
    *args: str,
    offline: bool = False,
    input_bytes: bytes | None = None,
) -> bytes:
    env = {key: val for key, val in os.environ.items() if not key.startswith('GIT_')}
    if Path(cwd).resolve() != root:
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
    if offline:
        env.update(
            GIT_NO_LAZY_FETCH='1',
            GIT_ALLOW_PROTOCOL='',
            GIT_TERMINAL_PROMPT='0',
            GIT_NO_REPLACE_OBJECTS='1',
            GIT_OPTIONAL_LOCKS='0',
        )
    literal = () if args and args[0] == 'check-ignore' else ('--literal-pathspecs',)
    result = subprocess.run(
        [
            'git',
            *literal,
            '-c',
            'core.hooksPath=/dev/null',
            '-c',
            'core.autocrlf=false',
            '-c',
            'gc.auto=0',
            '-c',
            'maintenance.auto=false',
            '-c',
            'core.fsmonitor=false',
            '-C',
            str(cwd),
            *args,
        ],
        input=input_bytes,
        capture_output=True,
        check=False,
        env=env,
    )
    if result.returncode:
        detail = result.stderr.decode('utf-8', errors='replace')[:1000]
        raise local_state.Block(f'Git command failed: {args} {detail}')
    return result.stdout


def _batch_read_blobs(
    root: Path,
    oids: list[str],
    *,
    max_total_bytes: int = MAX_SNAPSHOT_BYTES,
) -> dict[str, bytes]:
    """Read unique Git blobs in bounded chunks without pipe deadlocks or RAM blowups."""
    unique_oids = list(dict.fromkeys(oids))
    if not unique_oids:
        return {}
    env = {key: val for key, val in os.environ.items() if not key.startswith('GIT_')}
    blobs: dict[str, bytes] = {}
    loaded_bytes = 0

    for offset in range(0, len(unique_oids), BATCH_CHUNK_OIDS):
        chunk = unique_oids[offset : offset + BATCH_CHUNK_OIDS]
        # Each chunk is <= 64 * 41 bytes (~2.6 KiB), well below POSIX PIPE_BUF,
        # and communicate() drains stdout/stderr concurrently with a timeout.
        payload = ('\n'.join(chunk) + '\n').encode('ascii')
        try:
            result = subprocess.run(
                [
                    'git',
                    '-c',
                    'core.hooksPath=/dev/null',
                    '-c',
                    'core.autocrlf=false',
                    '-C',
                    str(root),
                    'cat-file',
                    '--batch',
                ],
                input=payload,
                capture_output=True,
                check=False,
                timeout=60,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise local_state.Block('Git batch cat-file timed out') from exc
        if result.returncode:
            detail = result.stderr.decode('utf-8', errors='replace')[:1000]
            raise local_state.Block(f'Git batch cat-file failed: {detail}')

        stream = memoryview(result.stdout)
        pos = 0
        end = len(stream)
        for oid in chunk:
            nl = result.stdout.find(b'\n', pos)
            if nl < 0:
                raise local_state.Block(f'Unexpected EOF reading git blob {oid}')
            header = result.stdout[pos:nl].decode('ascii').strip().split()
            pos = nl + 1
            if len(header) != 3 or header[1] != 'blob':
                raise local_state.Block(f'Invalid git blob header for {oid}')
            size = int(header[2])
            if size > MAX_FILE_BYTES:
                raise local_state.Block(f'File exceeds 2 MB: {oid}')
            loaded_bytes += size
            if loaded_bytes > max_total_bytes:
                raise local_state.Block('Scope exceeds 20 MB or 2000 files')
            if pos + size + 1 > end or result.stdout[pos + size : pos + size + 1] != b'\n':
                raise local_state.Block(f'Truncated git blob for {oid}')
            blobs[oid] = bytes(stream[pos : pos + size])
            pos += size + 1
    return blobs


def safe_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw or '\\' in raw or '\x00' in raw or any(
        ord(ch) < 32 for ch in raw
    ):
        raise local_state.Block('Unsafe path')
    posix = pathlib.PurePosixPath(raw)
    if posix.is_absolute() or any(part in ('.', '..') for part in raw.split('/')) or str(posix) != raw:
        raise local_state.Block(f'Use normalized relative paths: {raw}')
    low_full = raw.lower()
    for prefix in PROTECTED_PREFIXES:
        if low_full == prefix or low_full.startswith(prefix + '/'):
            raise local_state.Block(f'Protected or likely sensitive path: {raw}')
    for part in posix.parts:
        low = part.lower()
        if (
            low in PROTECTED_PARTS
            or low.startswith('.env')
            or low in SENSITIVE_FILENAMES
            or low.endswith(SENSITIVE_SUFFIXES)
        ):
            raise local_state.Block(f'Protected or likely sensitive path: {raw}')
    return raw


def within(path: str, scopes: Iterable[str]) -> bool:
    return any(path == scope or path.startswith(scope + '/') for scope in scopes)


def manifest(root: Path) -> dict[str, list[Any]]:
    result: dict[str, list[Any]] = {}
    total = 0
    for parent_str, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        files.sort()
        parent = Path(parent_str)
        for name in dirs[:]:
            path = parent / name
            if path == root / '.git':
                dirs.remove(name)
                continue
            if path.is_symlink():
                raise local_state.Block(f'Symlink in snapshot: {path}')
        for name in files:
            path = parent / name
            info = path.lstat()
            if not local_state.regular(info):
                raise local_state.Block(f'Nonregular file in snapshot: {path}')
            rel = path.relative_to(root).as_posix()
            safe_path(rel)
            size = info.st_size
            total += size
            if size > MAX_FILE_BYTES or total > MAX_SNAPSHOT_BYTES or len(result) >= MAX_SNAPSHOT_FILES:
                raise local_state.Block('Snapshot exceeds size limits')
            data = local_state.read_file(path, MAX_FILE_BYTES)
            result[rel] = [digest(data), bool(info.st_mode & 0o111)]
    return result


def source_baseline(
    root: Path,
    scopes: list[str],
    writes: list[str],
) -> tuple[str, dict[str, list[Any]]]:
    head = git(root, root, 'rev-parse', 'HEAD').decode('ascii').strip()
    rows = git(root, root, 'ls-tree', '-r', '-l', '-z', head).split(b'\0')
    selected: list[tuple[str, str, str, int]] = []
    declared_total = 0
    for row in rows:
        if not row:
            continue
        meta, raw_name = row.split(b'\t', 1)
        name = raw_name.decode('utf-8')
        mode, typ, oid, raw_size = meta.decode('ascii').split()
        if not within(name, scopes):
            continue
        safe_path(name)
        if typ != 'blob' or mode not in ('100644', '100755'):
            raise local_state.Block(f'Unsupported git entry: {name}')
        size = int(raw_size)
        if size > MAX_FILE_BYTES:
            raise local_state.Block(f'File exceeds 2 MB: {name}')
        declared_total += size
        if declared_total > MAX_SNAPSHOT_BYTES:
            raise local_state.Block('Scope exceeds 20 MB or 2000 files')
        selected.append((name, mode, oid, size))

    if not selected:
        raise local_state.Block('Scope contains no committed source files')
    if len(selected) > MAX_SNAPSHOT_FILES:
        raise local_state.Block('Scope exceeds 20 MB or 2000 files')

    blobs = _batch_read_blobs(root, [oid for _, _, oid, _ in selected])
    files: dict[str, list[Any]] = {}
    actual_total = 0
    for name, mode, oid, _ in selected:
        blob = blobs[oid]
        actual_total += len(blob)
        if actual_total > MAX_SNAPSHOT_BYTES:
            raise local_state.Block('Scope exceeds 20 MB or 2000 files')
        path = root / name
        if any(
            parent.is_symlink()
            for parent in [path, *path.parents]
            if parent != root and root in parent.parents
        ):
            raise local_state.Block(f'Symlink in source path: {name}')
        try:
            info = path.lstat()
            disk_bytes = local_state.read_file(path, MAX_FILE_BYTES)
        except (OSError, ValueError) as exc:
            raise local_state.Block(f'Selected source differs from HEAD: {name}') from exc
        if disk_bytes != blob or bool(info.st_mode & 0o111) != (mode == '100755'):
            raise local_state.Block(f'Selected source differs from HEAD: {name}')
        files[name] = [digest(blob), mode == '100755']

    for write_path in writes:
        if not within(write_path, scopes):
            raise local_state.Block(f'Writable path outside approved scope: {write_path}')
        path = root / write_path
        if write_path not in files and (path.exists() or path.is_symlink()):
            raise local_state.Block(f'New writable path already exists: {write_path}')
        if any(parent.is_symlink() for parent in path.parents if root in parent.parents):
            raise local_state.Block(f'Symlink in writable path: {write_path}')

    if git(root, root, 'diff', '--cached', '--name-only', '-z', 'HEAD', '--', *scopes):
        raise local_state.Block('Staged changes in approved scope')
    return head, files


def fresh(root: Path, state_obj: dict[str, Any]) -> None:
    head, baseline = source_baseline(root, state_obj['scope'], state_obj['writes'])
    if head != state_obj['head'] or baseline != state_obj['baseline']:
        raise local_state.Block('Source HEAD/scope changed; start a new task')


def materialize_source(root: Path, dst: Path, files: dict[str, list[Any]]) -> None:
    dst.mkdir()
    for name, (_, executable) in files.items():
        target = dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(local_state.read_file(root / name, MAX_FILE_BYTES))
        target.chmod(0o755 if executable else 0o644)


def init_git(root: Path, path: Path) -> None:
    git(root, path, 'init', '-q', '--template=')
    git(root, path, 'add', '-f', '--all')
    git(
        root,
        path,
        '-c',
        'user.name=DiffPunk Snapshot',
        '-c',
        'user.email=snapshot@example.invalid',
        '-c',
        'commit.gpgsign=false',
        '-c',
        'core.hooksPath=/dev/null',
        'commit',
        '--allow-empty',
        '-qm',
        'Baseline snapshot',
    )


def copy_snapshot(root: Path, src: Path, dst: Path) -> None:
    """Copy a snapshot without `.git` metadata and initialize a clean synthetic repo."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns('.git'))
    init_git(root, dst)


def delta(base: dict[str, list[Any]], now: dict[str, list[Any]]) -> list[str]:
    return sorted(key for key in set(base) | set(now) if base.get(key) != now.get(key))


@contextlib.contextmanager
def stagecopy(root: Path, src: Path, role: str) -> Iterator[Path]:
    """Create a disposable stage copy outside the source project."""
    with tempfile.TemporaryDirectory(prefix=f'diffpunk-{role}-') as tmp:
        path = Path(tmp) / 'snapshot'
        copy_snapshot(root, src, path)
        yield path


def verify_candidate(state_obj: dict[str, Any], candidate: Path) -> None:
    if manifest(candidate) != state_obj['candidate_hash']:
        raise local_state.Block('Candidate changed since recorded evidence')


def build_patch_bytes(root: Path, run: Path, state_obj: dict[str, Any]) -> bytes:
    """Pure patch generator + round-trip verification; never mutates run/change.patch or state."""
    candidate = run / state_obj['candidate_dir']
    verify_candidate(state_obj, candidate)
    changed = delta(state_obj['baseline'], state_obj['candidate_hash'])
    if any(name not in state_obj['writes'] for name in changed):
        raise local_state.Block('Candidate violates write scope')

    with tempfile.TemporaryDirectory(prefix='diffpunk-diff-') as tmp:
        dst = Path(tmp) / 'diff'
        copy_snapshot(root, run / 'baseline', dst)
        for name in changed:
            target = dst / name
            src = candidate / name
            if src.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    target.unlink()
                shutil.copy2(src, target)
                oid = (
                    git(root, dst, 'hash-object', '-w', '--no-filters', '--', name)
                    .decode('ascii')
                    .strip()
                )
                mode = '100755' if state_obj['candidate_hash'][name][1] else '100644'
                git(root, dst, 'update-index', '--add', '--cacheinfo', mode, oid, name)
            else:
                target.unlink()
                git(root, dst, 'update-index', '--force-remove', '--', name)
        patch_bytes = git(root, dst, 'diff', '--cached', '--binary', '--no-ext-diff', 'HEAD')
        if not patch_bytes or len(patch_bytes) > MAX_PATCH_BYTES:
            raise local_state.Block('Empty or oversized patch (>500 KB)')
        with stagecopy(root, run / 'baseline', 'patch-check') as trial:
            git(root, trial, 'apply', '--binary', '-', input_bytes=patch_bytes)
            if manifest(trial) != state_obj['candidate_hash']:
                raise local_state.Block('Patch does not reproduce tested file bytes')
    return patch_bytes


def write_verified_patch(root: Path, run: Path, state_obj: dict[str, Any]) -> str:
    patch_bytes = build_patch_bytes(root, run, state_obj)
    local_state.write_bytes_atomic(
        run / 'change.patch',
        patch_bytes,
        replace=True,
        limit=MAX_PATCH_BYTES,
    )
    state_obj['patch_sha256'] = digest(patch_bytes)
    proposal = state_obj.get('commit_proposal')
    if isinstance(proposal, dict):
        cand_hash = state_obj.get('candidate_hash')
        actual_digest = manifest_digest(cand_hash) if isinstance(cand_hash, dict) else None
        stored_digest = state_obj.get('candidate_digest')
        if (
            actual_digest is not None
            and proposal.get('candidate_digest') == actual_digest
            and (stored_digest is None or stored_digest == actual_digest)
        ):
            proposal['patch_sha256'] = state_obj['patch_sha256']
        else:
            state_obj.pop('commit_proposal', None)
    return patch_bytes.decode('utf-8', errors='replace')


def applied_candidate_matches(root: Path, state_obj: dict[str, Any]) -> bool:
    """Recognize the exact approved worktree after a recorded apply attempt."""
    if git(root, root, 'rev-parse', 'HEAD').decode('ascii').strip() != state_obj['head']:
        return False
    if git(root, root, 'diff', '--cached', '--name-only', '-z', 'HEAD', '--', *state_obj['scope']):
        return False
    expected = state_obj['candidate_hash']
    for name in set(state_obj['baseline']) | set(expected):
        path = root / safe_path(name)
        if any(
            parent.is_symlink()
            for parent in [path, *path.parents]
            if parent != root and root in parent.parents
        ):
            return False
        if name not in expected:
            if path.exists() or path.is_symlink():
                return False
            continue
        try:
            info = path.lstat()
            content = local_state.read_file(path, MAX_FILE_BYTES)
        except (OSError, ValueError):
            return False
        if digest(content) != expected[name][0] or bool(info.st_mode & 0o111) != expected[name][1]:
            return False
    return True
