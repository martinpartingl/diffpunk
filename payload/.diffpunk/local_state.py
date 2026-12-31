"""Filesystem primitives, strict JSON decoding, locking, and shared constants."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import stat
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TextIO

VERSION = '1.2.0'
TASK_VERSIONS = ('1.0.0', '1.1.0', VERSION)
ROLES = (
    'architect',
    'implementer',
    'reviewer',
    'test-strategist',
    'documentation',
    'mr-reviewer',
)
TIERS = ('economy', 'balanced', 'quality')

IDENTIFIER_RE = re.compile(r'^[a-z][a-z0-9-]{0,31}$')
TOKEN_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}$')

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class Block(RuntimeError):
    """Fail-closed operational block reported cleanly to the user."""


def same_entry(first: os.stat_result, second: os.stat_result) -> bool:
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def regular(st: os.stat_result) -> bool:
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def read_file(path: Path | str, limit: int, *, dir_fd: int | None = None) -> bytes:
    with os.fdopen(os.open(path, READ_FLAGS, dir_fd=dir_fd), 'rb') as stream:
        st = os.fstat(stream.fileno())
        if not regular(st) or st.st_size > limit:
            raise ValueError(f'Unsafe or oversized file: {path}')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f'Oversized file: {path}')
        return data


def decode_json(data: bytes) -> Any:
    return decode_json_text(data.decode('utf-8'))


def decode_json_text(text: str) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('Duplicate JSON object key')
        return result

    def reject_constant(value: str) -> Any:
        raise ValueError(f'Invalid JSON number: {value}')

    return json.loads(text, object_pairs_hook=pairs, parse_constant=reject_constant)


def write_json(
    path: Path,
    obj: Any,
    *,
    replace: bool = False,
    limit: int | None = None,
    dir_fd: int | None = None,
    mode: int = 0o600,
    indent: int | None = None,
) -> None:
    """Publish a complete JSON file atomically and sync its parent directory."""
    with private_text(path, replace=replace, limit=limit, dir_fd=dir_fd, mode=mode) as stream:
        json.dump(obj, stream, sort_keys=True, ensure_ascii=True, allow_nan=False, indent=indent)
        stream.write('\n')


def write_bytes_atomic(
    path: Path,
    data: bytes,
    *,
    replace: bool = False,
    limit: int | None = None,
    dir_fd: int | None = None,
    mode: int = 0o600,
) -> None:
    """Write binary content privately, then atomically publish it with directory fsync."""
    if limit is not None and len(data) > limit:
        raise ValueError(f'Oversized private file: {path.name}')
    with contextlib.ExitStack() as stack:
        if dir_fd is None:
            dir_fd = os.open(path.parent, DIR_FLAGS)
            stack.callback(os.close, dir_fd)
        pending = '.pending-' + uuid.uuid4().hex
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(pending, flags, 0o600, dir_fd=dir_fd)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                if mode != 0o600:
                    os.fchmod(stream.fileno(), mode)
                os.fsync(stream.fileno())
            if replace:
                os.replace(pending, path.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            else:
                os.link(
                    pending,
                    path.name,
                    src_dir_fd=dir_fd,
                    dst_dir_fd=dir_fd,
                    follow_symlinks=False,
                )
                os.unlink(pending, dir_fd=dir_fd)
            os.fsync(dir_fd)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(pending, dir_fd=dir_fd)


@contextlib.contextmanager
def private_text(
    path: Path,
    *,
    replace: bool = False,
    limit: int | None = None,
    dir_fd: int | None = None,
    mode: int = 0o600,
) -> Iterator[TextIO]:
    """Write text privately, then atomically publish a single complete file."""
    with contextlib.ExitStack() as stack:
        if dir_fd is None:
            dir_fd = os.open(path.parent, DIR_FLAGS)
            stack.callback(os.close, dir_fd)
        pending = '.pending-' + uuid.uuid4().hex
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(pending, flags, 0o600, dir_fd=dir_fd)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                yield stream
                stream.flush()
                if limit is not None and os.fstat(stream.fileno()).st_size > limit:
                    raise ValueError(f'Oversized private file: {path.name}')
                if mode != 0o600:
                    os.fchmod(stream.fileno(), mode)
                os.fsync(stream.fileno())
            if replace:
                os.replace(pending, path.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            else:
                os.link(
                    pending,
                    path.name,
                    src_dir_fd=dir_fd,
                    dst_dir_fd=dir_fd,
                    follow_symlinks=False,
                )
                os.unlink(pending, dir_fd=dir_fd)
            os.fsync(dir_fd)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(pending, dir_fd=dir_fd)


@contextlib.contextmanager
def lock_state(state: Path, *, read_only: bool = False) -> Iterator[bool]:
    """Acquire shared (read_only) or exclusive flock on the private state directory."""
    base = state.parent
    base_fd = os.open(base, DIR_FLAGS)
    with contextlib.ExitStack() as stack:
        stack.callback(os.close, base_fd)
        if os.fstat(base_fd).st_dev != base.parent.stat().st_dev:
            raise ValueError('Package is on a different filesystem')
        if not read_only:
            with contextlib.suppress(FileExistsError):
                os.mkdir(state.name, 0o700, dir_fd=base_fd)
        try:
            state_fd = os.open(state.name, DIR_FLAGS, dir_fd=base_fd)
        except FileNotFoundError:
            if not read_only:
                raise
            yield False
            return
        stack.callback(os.close, state_fd)
        if os.fstat(state_fd).st_dev != os.fstat(base_fd).st_dev:
            raise ValueError('State is on a different filesystem')
        flags = READ_FLAGS if read_only else os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            lock_fd = os.open('lock', flags, 0o600, dir_fd=state_fd)
        except FileNotFoundError:
            if not read_only:
                raise
        else:
            stack.callback(os.close, lock_fd)
            if not regular(os.fstat(lock_fd)):
                raise ValueError('Unsafe state lock')
            lock_mode = fcntl.LOCK_NB | (fcntl.LOCK_SH if read_only else fcntl.LOCK_EX)
            try:
                fcntl.flock(lock_fd, lock_mode)
            except BlockingIOError as exc:
                raise ValueError('Another controller operation is running') from exc
            entry = os.stat('lock', dir_fd=state_fd, follow_symlinks=False)
            if not same_entry(os.fstat(lock_fd), entry) or not regular(entry):
                raise ValueError('State lock changed')
        if not same_entry(os.fstat(state_fd), state.lstat()):
            raise ValueError('State directory changed')
        yield True


@contextlib.contextmanager
def lock_run(run: Path) -> Iterator[str]:
    """Publish a locked attempt marker while the project lock is held."""
    with contextlib.ExitStack() as stack:
        run_fd = os.open(run, DIR_FLAGS)
        stack.callback(os.close, run_fd)
        path = run / 'controller.lock'
        with contextlib.suppress(FileNotFoundError):
            entry = os.stat(path.name, dir_fd=run_fd, follow_symlinks=False)
            if not regular(entry):
                raise ValueError('Unsafe run controller lock')
        attempt_id = uuid.uuid4().hex
        # Publish only after locking the new inode, so a reader sees the ID of the lock it probes.
        with private_text(path, replace=True, dir_fd=run_fd, limit=32) as stream:
            stream.write(attempt_id)
            lock_fd = os.dup(stream.fileno())
            stack.callback(os.close, lock_fd)
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield attempt_id


def checked_directory(path: Path, *, create: bool = False) -> Path:
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_dev != Path(path.parent).lstat().st_dev:
        raise ValueError(f'Unsafe directory: {path.name}')
    return path
