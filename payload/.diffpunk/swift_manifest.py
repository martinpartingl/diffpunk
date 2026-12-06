"""Read literal SwiftPM declarations without evaluating a project manifest."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Any

TOKEN = re.compile(r'//[^\n]*|/\*|""".*?"""|"(?:\\.|[^"\\])*"|#[A-Za-z_]\w*|[A-Za-z_]\w*|[^\s]', re.S)
COMMENT_MARKER = re.compile(r'/\*|\*/')
OPEN = {'(': ')', '[': ']', '{': '}'}
TARGETS = frozenset({'target', 'executableTarget', 'macro', 'systemLibrary', 'binaryTarget', 'plugin'})
APPLE_DESTINATIONS = frozenset({'ios', 'tvos', 'watchos', 'visionos', 'maccatalyst', 'driverkit'})
KNOWN_PLATFORMS = APPLE_DESTINATIONS | frozenset({'macos', 'linux', 'windows', 'openbsd', 'wasi', 'android'})
CONDITIONAL_DIRECTIVES = frozenset({'#if', '#elseif', '#else', '#endif'})


def tokenize(source: str) -> Iterator[str]:
    index = 0
    while index < len(source):
        match = TOKEN.search(source, index)
        if match is None:
            return
        token = match[0]
        index = match.end()
        if token.startswith('//'):
            continue
        if token == '/*':
            depth = 1
            while depth:
                mark = COMMENT_MARKER.search(source, index)
                if mark is None:
                    return
                depth += 1 if mark[0] == '/*' else -1
                index = mark.end()
            continue
        yield token


def entries(tokens: list[str]) -> Iterator[list[str]]:
    """Split comma-separated arguments or literals at their outer level."""
    endings: list[str] = []
    start = 0
    for index, token in enumerate(tokens):
        if token in OPEN:
            endings.append(OPEN[token])
        elif endings and token == endings[-1]:
            endings.pop()
        elif token == ',' and not endings:
            yield tokens[start:index]
            start = index + 1
    if start < len(tokens):
        yield tokens[start:]


def call_arguments(tokens: list[str], opening: int) -> list[str] | None:
    endings = [')']
    for index in range(opening + 1, len(tokens)):
        token = tokens[index]
        if token in OPEN:
            endings.append(OPEN[token])
        elif token == endings[-1]:
            endings.pop()
            if not endings:
                return tokens[opening + 1 : index]
    return None


def fields(args: list[str]) -> dict[str, list[str]]:
    return {
        entry[0]: entry[2:]
        for entry in entries(args)
        if len(entry) >= 3 and entry[1] == ':'
    }


def literal_array(tokens: list[str] | None) -> list[list[str]] | None:
    # A variable, concatenation, or conditional expression requires real manifest evaluation.
    if not tokens or tokens[0] != '[':
        return None
    if any(token in CONDITIONAL_DIRECTIVES for token in tokens):
        return None
    depth = 1
    for index, token in enumerate(tokens[1:], 1):
        if token == '[':
            depth += 1
        elif token == ']':
            depth -= 1
            if depth == 0:
                return list(entries(tokens[1:index])) if index == len(tokens) - 1 else None
    return None


def member_name(entry: list[str]) -> str | None:
    return entry[1] if len(entry) >= 3 and entry[0] == '.' and entry[2] == '(' else None


def dependency(
    directory: PurePosixPath,
    tokens: list[str],
    files: dict[PurePosixPath, tuple[str, str]] | set[PurePosixPath],
) -> dict[str, str | None]:
    if len(tokens) != 1 or not re.fullmatch(r'"[^"\\\n]+"', tokens[0]):
        return {'path': None, 'status': 'unresolved'}
    value = tokens[0][1:-1]
    if PurePosixPath(value).is_absolute():
        return {'path': None, 'status': 'outside-project'}
    resolved = PurePosixPath(posixpath.normpath((directory / value).as_posix()))
    if '..' in resolved.parts:
        return {'path': None, 'status': 'outside-project'}
    status = 'present-in-head' if resolved / 'Package.swift' in files else 'missing-from-head'
    return {'path': resolved.as_posix(), 'status': status}


def describe(
    source: str,
    directory: PurePosixPath,
    files: dict[PurePosixPath, tuple[str, str]] | set[PurePosixPath],
) -> dict[str, Any]:
    tokens = list(tokenize(source))
    opening = next(
        (index + 1 for index in range(len(tokens) - 1) if tokens[index : index + 2] == ['Package', '(']),
        None,
    )
    raw_args = call_arguments(tokens, opening) if opening is not None else None
    conditional_top = raw_args is not None and any(
        token in CONDITIONAL_DIRECTIVES for token in raw_args
    )
    if raw_args is None or conditional_top:
        return {
            'platforms': [],
            'test_target': 'unresolved',
            'local_dependencies': [],
            'apple_destination': False,
            'manifest_unresolved': True,
        }

    args = fields(raw_args)
    target_entries = literal_array(args.get('targets'))
    names = [member_name(entry) for entry in target_entries] if target_entries is not None else []
    if 'testTarget' in names:
        test_target = 'declared'
    elif target_entries is not None and all(name in TARGETS for name in names):
        test_target = 'absent'
    else:
        test_target = 'unresolved'

    platform_entries = literal_array(args.get('platforms'))
    platforms_unresolved = 'platforms' in args and (
        platform_entries is None
        or any(
            (name := member_name(entry)) is None or name.lower() not in KNOWN_PLATFORMS
            for entry in platform_entries
        )
    )
    platforms = sorted(
        {
            name.lower()
            for entry in platform_entries or ()
            if (name := member_name(entry)) is not None and name.lower() in KNOWN_PLATFORMS
        }
    )
    local_deps: list[dict[str, str | None]] = []
    deps = literal_array(args.get('dependencies'))
    deps_unresolved = 'dependencies' in args and (
        deps is None or any(member_name(entry) != 'package' for entry in deps)
    )
    if deps is not None:
        for entry in deps:
            if member_name(entry) == 'package':
                dep_args = call_arguments(entry, 2)
                if dep_args is None:
                    local_deps.append({'path': None, 'status': 'unresolved'})
                    continue
                path_tokens = fields(dep_args).get('path')
                if path_tokens is not None:
                    local_deps.append(dependency(directory, path_tokens, files))

    return {
        'platforms': platforms,
        'test_target': test_target,
        'local_dependencies': local_deps,
        'apple_destination': bool(set(platforms) & APPLE_DESTINATIONS and 'macos' not in platforms),
        'manifest_unresolved': platforms_unresolved or deps_unresolved,
    }
