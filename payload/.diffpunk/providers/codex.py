"""Built-in adapter for OpenAI Codex CLI (`codex`)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import local_state
from providers.base import ProviderInvocation, ProviderResult, extract_version_line

RESPONSE_LIMIT = 16 * 1024 * 1024


class CodexAdapter:
    name = 'codex'
    executable = 'codex'
    supported_efforts = frozenset({
        'none',
        'minimal',
        'low',
        'medium',
        'high',
        'xhigh',
        'max',
        'ultra',
    })

    def check_cli(self) -> str:
        if not shutil.which(self.executable):
            raise local_state.Block('codex not installed / not on PATH')
        result = subprocess.run(
            [self.executable, 'exec', '--help'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        text = result.stdout + result.stderr
        required = (
            '--json',
            '--ephemeral',
            '--sandbox',
            '--output-last-message',
            '--model',
            '--config',
        )
        missing = [flag for flag in required if flag not in text]
        if result.returncode or missing:
            raise local_state.Block(f'codex help does not expose required flags: {missing}')
        version = subprocess.run(
            [self.executable, '--version'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if version.returncode:
            raise local_state.Block('codex --version failed')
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
        cmd = [
            self.executable,
            'exec',
            '--json',
            '--ephemeral',
            '--sandbox',
            'workspace-write' if writable else 'read-only',
            '--output-last-message',
            str(answer_path),
        ]
        if model:
            cmd.extend(['--model', model])
        if effort:
            cmd.extend(['--config', 'model_reasoning_effort=' + json.dumps(effort)])
        cmd.append('-')
        return ProviderInvocation(argv=cmd, stdin=prompt, logged_argv=list(cmd))

    def parse_response(self, log_dir: Path) -> ProviderResult:
        raw = local_state.read_file(log_dir / 'stdout', RESPONSE_LIMIT).decode(
            'utf-8',
            errors='replace',
        )
        events: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = local_state.decode_json_text(line)
            except ValueError:
                continue
            if not isinstance(parsed, dict):
                raise local_state.Block('Codex emitted a non-object JSON event')
            events.append(parsed)

        last_completed_idx = next(
            (
                idx
                for idx in range(len(events) - 1, -1, -1)
                if events[idx].get('type') == 'turn.completed'
            ),
            None,
        )
        if (
            last_completed_idx is None
            or any(item.get('type') == 'turn.failed' for item in events)
            or any(item.get('type') == 'error' for item in events[last_completed_idx + 1 :])
        ):
            raise local_state.Block('Codex did not emit successful turn.completed')

        completed = next(
            (item for item in reversed(events) if item.get('type') == 'turn.completed'),
            {},
        )
        usage = completed.get('usage') if isinstance(completed.get('usage'), dict) else None
        reported_model: str | None = None
        for item in reversed(events):
            candidate = item.get('model')
            if isinstance(candidate, str) and candidate.strip():
                reported_model = candidate.strip()
                break

        try:
            text = local_state.read_file(log_dir / 'answer.txt', RESPONSE_LIMIT).decode('utf-8')
        except (OSError, ValueError) as exc:
            raise local_state.Block('Codex output-last-message file missing or unreadable') from exc

        if not text.strip():
            raise local_state.Block('Empty agent response')
        return ProviderResult(text=text, reported_model=reported_model, usage=usage)

    def review_prompt_addendum(self, *, tests_verified_count: int | None) -> str:
        return ''


def get_adapter() -> CodexAdapter:
    return CodexAdapter()
