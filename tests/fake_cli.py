#!/usr/bin/env python3
"""Simulated local CLI stub for offline testing of Codex, Antigravity, and Claude adapters."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def extract_prompt(name: str, args: list[str]) -> str:
    if name in ('codex', 'claude'):
        return sys.stdin.read()
    for flag in ('--print', '-p'):
        if flag in args:
            return args[args.index(flag) + 1]
    raise SystemExit(9)


def main() -> None:
    args = sys.argv[1:]
    name = Path(sys.argv[0]).name
    if '--help' in args:
        print(
            '--json --ephemeral --sandbox --output-last-message --model --config '
            '--output-format --effort --mode --print '
            '--disable-slash-commands --no-server '
            '--permission-mode --setting-sources --strict-mcp-config --tools '
            '--no-session-persistence'
        )
        sys.exit(0)
    if '--version' in args:
        if os.environ.get('FAKE_MODE') == 'version-warn':
            print('WARNING: diagnostic notice on stderr', file=sys.stderr)
            print(f'{name} fake 1.0\nextra diagnostic line')
        else:
            print(f'{name} fake 1.0')
        sys.exit(0)

    prompt = extract_prompt(name, args)
    role = prompt.split('DiffPunk role: ', 1)[1].split('.', 1)[0]
    mode = os.environ.get('FAKE_MODE', 'ok')

    if mode == 'exit' and role == 'reviewer':
        sys.exit(7)
    if mode == 'deny' and role == 'reviewer':
        print('permission denied', file=sys.stderr)
    if mode == 'benign-stderr' and role == 'reviewer':
        print('debug: unit test test_access_denied passed cleanly', file=sys.stderr)

    if name in ('agy', 'claude') and role in ('reviewer', 'documentation', 'mr-reviewer'):
        if mode == 'review-no-shell':
            if (
                'Do not call Bash' not in prompt
                or 'built-in read-only file inspection' not in prompt
                or 'approved local validation commands on this exact candidate successfully'
                not in prompt
            ):
                sys.exit(8)
        if name == 'agy' and mode in ('bash-denied', 'structured-denial') and role == 'reviewer':
            denied_text = (
                '' if mode == 'bash-denied' else json.dumps({'verdict': 'PASS', 'findings': []})
            )
            if mode == 'bash-denied':
                print(
                    'a tool required the "command" permission and was auto-denied',
                    file=sys.stderr,
                )
            print(
                json.dumps({
                    'status': 'SUCCESS',
                    'response': denied_text,
                    'denied_actions': [{'action': 'command', 'display_name': 'Bash'}],
                })
            )
            sys.exit(0)
        if name == 'claude' and mode == 'claude-denial' and role == 'reviewer':
            print(
                json.dumps({
                    'type': 'result',
                    'subtype': 'success',
                    'is_error': False,
                    'result': json.dumps({'verdict': 'PASS', 'findings': []}),
                    'permission_denials': [{'tool_name': 'Bash'}],
                })
            )
            sys.exit(0)
        if name == 'claude' and mode == 'claude-error' and role == 'reviewer':
            print(
                json.dumps({
                    'type': 'result',
                    'subtype': 'error_during_execution',
                    'is_error': True,
                    'result': 'internal error',
                    'permission_denials': [],
                })
            )
            sys.exit(0)
        if name == 'claude' and mode == 'claude-subtype-error' and role == 'reviewer':
            print(
                json.dumps({
                    'type': 'result',
                    'subtype': 'error_max_turns',
                    'is_error': False,
                    'result': json.dumps({'verdict': 'PASS', 'findings': []}),
                    'permission_denials': [],
                })
            )
            sys.exit(0)

    if role == 'implementer':
        parity = Path('parity.py')
        if mode == 'badtest':
            text_now = parity.read_text(encoding='utf-8')
            parity.write_text(
                'def is_even(n):\n    return False\n'
                if 'False' not in text_now
                else 'def is_even(n):\n    return None\n',
                encoding='utf-8',
            )
        elif (
            mode in ('repair', 'commit-repair-new', 'commit-repair-conventional', 'commit-repair-none')
            and 'Repair feedback:\nTests failed' not in prompt
        ):
            parity.write_text('def is_even(n):\n    return False\n', encoding='utf-8')
        elif mode == 'outscope':
            Path('extra.py').write_text('bad', encoding='utf-8')
        else:
            parity.write_text('def is_even(n):\n    return n % 2 == 0\n', encoding='utf-8')
        if mode == 'scope-implementer':
            text = 'SCOPE_REQUIRED: README.md needs a CLI example'
        elif mode == 'commit-scope-with-msg':
            text = (
                'SCOPE_REQUIRED: README.md needs a CLI example\n'
                'COMMIT_MESSAGE: {"subject": "Should not be saved", "body": ""}'
            )
        elif mode == 'commit-valid':
            text = (
                'Implemented parity helper.\n\n'
                'COMMIT_MESSAGE: {"subject": "Implement is_even parity check", '
                '"body": "Return True for even integers including negatives."}'
            )
        elif mode == 'commit-broken':
            text = 'Implemented parity helper.\nCOMMIT_MESSAGE: {not valid json'
        elif mode == 'commit-extra-key':
            text = (
                'Implemented parity helper.\n'
                'COMMIT_MESSAGE: {"subject": "Add parity", "body": "", "extra": 1}'
            )
        elif mode == 'commit-control':
            text = (
                'Implemented parity helper.\n'
                'COMMIT_MESSAGE: {"subject": "Add\\nparity", "body": ""}'
            )
        elif mode == 'commit-surrogate':
            text = (
                'Implemented parity helper.\n'
                'COMMIT_MESSAGE: {"subject": "Broken \\ud800 surrogate", "body": ""}'
            )
        elif mode == 'commit-deep-json':
            text = (
                'Implemented parity helper.\n'
                'COMMIT_MESSAGE: ' + ('{"a":' * 2500) + '1' + ('}' * 2500)
            )
        elif mode == 'commit-repair-new':
            if 'Repair feedback:\nTests failed' in prompt:
                text = (
                    'Fixed parity logic.\n'
                    'COMMIT_MESSAGE: {"subject": "Implement full parity check", '
                    '"body": "Compute modulo 2 for all integers."}'
                )
            else:
                text = (
                    'Initial draft.\n'
                    'COMMIT_MESSAGE: {"subject": "Stale first attempt", "body": "Old"}'
                )
        elif mode == 'commit-repair-conventional':
            if 'Repair feedback:\nTests failed' in prompt:
                text = (
                    'Fixed parity logic.\n'
                    'COMMIT_MESSAGE: {"subject": "feat(parity): implement full parity check", '
                    '"body": "Compute modulo 2 for all integers."}'
                )
            else:
                text = (
                    'Initial draft.\n'
                    'COMMIT_MESSAGE: {"subject": "feat: stale first attempt", "body": "Old"}'
                )
        elif mode == 'commit-repair-none':
            if 'Repair feedback:\nTests failed' in prompt:
                text = 'Fixed parity logic without commit proposal.'
            else:
                text = (
                    'Initial draft.\n'
                    'COMMIT_MESSAGE: {"subject": "Stale first attempt", "body": "Old"}'
                )
        else:
            text = 'Implemented.'
    elif role in ('reviewer', 'documentation', 'mr-reviewer'):
        if mode == 'editreview' and role == 'reviewer':
            Path('parity.py').write_text('changed', encoding='utf-8')
        if mode == 'invalid' and role == 'reviewer':
            text = 'not json'
        elif mode == 'dup-verdict' and role == 'reviewer':
            text = '{"verdict":"FAIL","verdict":"PASS","findings":[]}'
        elif mode == f'scope-{role}':
            text = json.dumps({'verdict': 'SCOPE_REQUIRED', 'findings': ['Update README.md']})
        elif mode == 'review-fail' and role == 'reviewer':
            text = json.dumps({
                'verdict': 'FAIL',
                'findings': ['Independent review found a regression'],
            })
        else:
            text = json.dumps({'verdict': 'PASS', 'findings': []})
    elif role == 'test-strategist':
        text = 'Negative odd input: expect False; inspect test_parity.py.'
    else:
        text = 'Plan: implement parity, validate three cases.'

    if name == 'codex':
        out_path = Path(args[args.index('--output-last-message') + 1])
        out_path.write_text(text, encoding='utf-8')
        if mode == 'codex-nondict':
            print('["unexpected-json-array"]')
        event: dict[str, object] = {'type': 'turn.completed', 'usage': {'input_tokens': 42}}
        if mode == 'codex-model':
            event['model'] = 'codex-reported-v1'
        print(json.dumps(event))
    elif name == 'claude':
        print(
            json.dumps({
                'type': 'result',
                'subtype': 'success',
                'is_error': False,
                'result': text,
                'permission_denials': [],
                'usage': {'input_tokens': 51, 'output_tokens': 19},
                'modelUsage': {'claude-opus-4-6': {'inputTokens': 51, 'outputTokens': 19}},
            })
        )
    else:
        print(
            json.dumps({
                'status': 'SUCCESS',
                'response': text,
                'usage': {'input_tokens': 42, 'thinking_tokens': 7, 'cache_read_tokens': 0},
                'model': 'fake-model',
            })
        )


if __name__ == '__main__':
    main()
