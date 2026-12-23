"""Built-in adapter for Google Antigravity CLI (`agy`)."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import local_state
from providers.base import ProviderInvocation, ProviderResult, extract_version_line

RESPONSE_LIMIT = 16 * 1024 * 1024
# Linux enforces MAX_ARG_STRLEN (128 KiB per argv string); keep headroom for wrapper overhead.
MAX_ARGV_PROMPT_BYTES = 100_000 if sys.platform.startswith('linux') else 256_000
STDERR_DENIAL_RE = re.compile(
    r'\b(?:permission|tool|action|approval)\b[^\n]{0,60}\bdenied\b'
    r'|\bauto-denied\b'
    r'|\brequires approval\b'
    r'|\bpermission[^\n]{0,40}(?:ask|review)\b',
    re.I,
)
DENIED_LABEL_RE = re.compile(r'[A-Za-z0-9 ._-]{1,48}')


class AntigravityAdapter:
    name = 'antigravity'
    executable = 'agy'
    supported_efforts = frozenset({'none', 'low', 'medium', 'high', 'xhigh', 'max'})

    def check_cli(self) -> str:
        if not shutil.which(self.executable):
            raise local_state.Block('agy not installed / not on PATH')
        result = subprocess.run(
            [self.executable, '--help'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        text = result.stdout + result.stderr
        required = (
            '--output-format',
            '--sandbox',
            '--disable-slash-commands',
            '--no-server',
            '--model',
            '--effort',
            '--mode',
            '--print',
        )
        missing = [flag for flag in required if flag not in text]
        if result.returncode or missing:
            raise local_state.Block(f'agy help does not expose required flags: {missing}')
        version = subprocess.run(
            [self.executable, '--version'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if version.returncode:
            raise local_state.Block('agy --version failed')
        return extract_version_line(version.stdout, version.stderr)

    def build_invocation(
        self,
        *,
        role: str,
        writable: bool,
        model: str | None,
        effort: str | None,
        prompt: str,
        answer_path: Path,
    ) -> ProviderInvocation:
        del role, answer_path
        prompt_bytes = len(prompt.encode('utf-8'))
        if prompt_bytes > MAX_ARGV_PROMPT_BYTES:
            raise local_state.Block(
                f'Antigravity prompt ({prompt_bytes} bytes) exceeds safe CLI argument limit '
                f'({MAX_ARGV_PROMPT_BYTES} bytes); reduce diff or prompt context size'
            )
        cmd = [
            self.executable,
            '--sandbox',
            '--disable-slash-commands',
            '--no-server',
            '--mode=accept-edits' if writable else '--mode=plan',
            '--output-format',
            'json',
        ]
        if model:
            cmd.extend(['--model', model])
        if effort:
            cmd.extend(['--effort', effort])
        logged = [*cmd, '--print', '<prompt in prompt.txt>']
        cmd.extend(['--print', prompt])
        return ProviderInvocation(argv=cmd, stdin=None, logged_argv=logged)

    def parse_response(self, log_dir: Path) -> ProviderResult:
        raw = local_state.read_file(log_dir / 'stdout', RESPONSE_LIMIT)
        try:
            obj = local_state.decode_json(raw)
        except ValueError as exc:
            raise local_state.Block('Invalid Antigravity JSON response') from exc
        if not isinstance(obj, dict):
            raise local_state.Block('Invalid Antigravity response object')

        denied = obj.get('denied_actions')
        if denied is not None and not isinstance(denied, list):
            raise local_state.Block('Invalid Antigravity permission results')
        if denied:
            labels: list[str] = []
            for item in denied[:4]:
                if isinstance(item, dict):
                    parts = [
                        value
                        for value in (item.get('action'), item.get('display_name'))
                        if isinstance(value, str) and DENIED_LABEL_RE.fullmatch(value)
                    ]
                    label = ' / '.join(parts)
                    if label and label not in labels:
                        labels.append(label)
            suffix = f" ({', '.join(labels)})" if labels else ''
            raise local_state.Block(
                f'Antigravity reported a permission denial{suffix}; inspect stdout/stderr'
            )

        if obj.get('status') != 'SUCCESS':
            raise local_state.Block('Antigravity status not SUCCESS')

        stderr_text = local_state.read_file(log_dir / 'stderr', RESPONSE_LIMIT).decode(
            'utf-8',
            errors='replace',
        )
        # Headless permission denials may exit 0 without populating denied_actions.
        if STDERR_DENIAL_RE.search(stderr_text):
            raise local_state.Block(
                'Antigravity reported a possible permission denial; inspect stderr'
            )

        usage: dict[str, Any] | None = (
            obj.get('usage') if isinstance(obj.get('usage'), dict) else None
        )
        reported_model = obj.get('model') if isinstance(obj.get('model'), str) else None
        text = obj.get('response', '')
        if not isinstance(text, str) or not text.strip():
            raise local_state.Block('Empty agent response')
        return ProviderResult(text=text, reported_model=reported_model, usage=usage)

    def role_prompt_addendum(self, *, role: str, writable: bool) -> str:
        del role
        if writable:
            tools = (
                'Use built-in file inspection tools anywhere within this snapshot. '
                'Use built-in editing tools only on the exact writable paths.'
            )
        else:
            tools = 'Use only built-in read-only file inspection tools within this snapshot.'
        return (
            ' This is a headless session without terminal permissions. '
            f'{tools} Do not call Bash, the terminal, Git, or any shell commands, '
            'including read-only shell commands. A permission denial will abort this step.'
        )

    def review_prompt_addendum(self, *, tests_verified_count: int | None) -> str:
        guidance = (
            ' This is a headless review. Start with the task and the complete baseline diff below. '
            'If you need context, use built-in read-only file inspection within this snapshot. '
            'Do not call Bash, the terminal, Git, or shell commands, including read-only shell '
            'commands. Use the controller validation evidence below for checks already run.'
        )
        if tests_verified_count is not None:
            guidance += (
                f' The controller ran all {tests_verified_count} approved local validation '
                'commands on this exact candidate successfully. You do not need to rerun them.'
            )
        return guidance


def get_adapter() -> AntigravityAdapter:
    return AntigravityAdapter()
