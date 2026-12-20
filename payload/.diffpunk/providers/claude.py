"""Built-in adapter for Anthropic Claude Code CLI (`claude`)."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import local_state
from providers.base import ProviderInvocation, ProviderResult, extract_version_line

RESPONSE_LIMIT = 16 * 1024 * 1024
DENIED_LABEL_RE = re.compile(r'^[A-Za-z0-9 _.:/()\-]{1,64}$')


class ClaudeAdapter:
    name = 'claude'
    executable = 'claude'
    supported_efforts = frozenset({'low', 'medium', 'high', 'xhigh', 'max'})

    def check_cli(self) -> str:
        if not shutil.which(self.executable):
            raise local_state.Block('claude not installed / not on PATH')
        result = subprocess.run(
            [self.executable, '--help'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        text = result.stdout + result.stderr
        required = (
            '--print',
            '--output-format',
            '--permission-mode',
            '--setting-sources',
            '--strict-mcp-config',
            '--tools',
            '--model',
            '--effort',
            '--no-session-persistence',
        )
        missing = [flag for flag in required if flag not in text]
        if result.returncode or missing:
            raise local_state.Block(f'claude help does not expose required flags: {missing}')
        version = subprocess.run(
            [self.executable, '--version'],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if version.returncode:
            raise local_state.Block('claude --version failed')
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
        cmd = [
            self.executable,
            '--print',
            '--output-format',
            'json',
            '--no-session-persistence',
            '--setting-sources',
            'user',
            '--strict-mcp-config',
        ]
        if writable:
            cmd.extend([
                '--permission-mode',
                'acceptEdits',
                '--tools',
                'Read,Glob,Grep,Edit,Write,NotebookEdit',
            ])
        else:
            cmd.extend([
                '--permission-mode',
                'dontAsk',
                '--tools',
                'Read,Glob,Grep',
            ])
        if model:
            cmd.extend(['--model', model])
        if effort:
            cmd.extend(['--effort', effort])
        return ProviderInvocation(argv=cmd, stdin=prompt, logged_argv=list(cmd))

    def parse_response(self, log_dir: Path) -> ProviderResult:
        raw = local_state.read_file(log_dir / 'stdout', RESPONSE_LIMIT)
        try:
            obj = local_state.decode_json(raw)
        except ValueError as exc:
            raise local_state.Block('Invalid Claude JSON response') from exc
        if not isinstance(obj, dict):
            raise local_state.Block('Invalid Claude response object')

        denials = obj.get('permission_denials')
        if denials is not None and not isinstance(denials, list):
            raise local_state.Block('Invalid Claude permission results')
        if denials:
            labels: list[str] = []
            for item in denials[:4]:
                if isinstance(item, dict):
                    for key in ('tool_name', 'name', 'tool'):
                        val = item.get(key)
                        if isinstance(val, str) and DENIED_LABEL_RE.fullmatch(val):
                            if val not in labels:
                                labels.append(val)
                            break
            suffix = f" ({', '.join(labels)})" if labels else ''
            raise local_state.Block(
                f'Claude reported a permission denial{suffix}; inspect stdout/stderr'
            )

        if obj.get('is_error'):
            raise local_state.Block('Claude returned an error response; inspect stdout/stderr')

        subtype = obj.get('subtype')
        if subtype is not None and subtype != 'success':
            raise local_state.Block(f'Claude response subtype not success: {subtype!r}')

        text = obj.get('result', '')
        if not isinstance(text, str) or not text.strip():
            raise local_state.Block('Empty agent response')

        usage: dict[str, Any] | None = (
            obj.get('usage') if isinstance(obj.get('usage'), dict) else None
        )
        reported_model: str | None = (
            obj['model']
            if isinstance(obj.get('model'), str) and obj['model'].strip()
            else None
        )
        if reported_model is None:
            model_usage = obj.get('modelUsage')
            if isinstance(model_usage, dict) and model_usage:
                if len(model_usage) == 1:
                    only_key = next(iter(model_usage))
                    if isinstance(only_key, str) and only_key.strip():
                        reported_model = only_key
                else:
                    scored: list[tuple[int, int, str]] = []
                    for key, stats in model_usage.items():
                        if not isinstance(key, str) or not key.strip() or not isinstance(stats, dict):
                            continue
                        out_tok = stats.get('outputTokens', 0)
                        in_tok = stats.get('inputTokens', 0)
                        if isinstance(out_tok, int) and not isinstance(out_tok, bool) and isinstance(
                            in_tok, int
                        ) and not isinstance(in_tok, bool):
                            scored.append((out_tok, in_tok, key))
                    if scored:
                        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
                        if len(scored) == 1 or scored[0][:2] > scored[1][:2]:
                            reported_model = scored[0][2]
        return ProviderResult(text=text, reported_model=reported_model, usage=usage)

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


def get_adapter() -> ClaudeAdapter:
    return ClaudeAdapter()
