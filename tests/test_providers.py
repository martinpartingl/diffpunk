"""Tests for pluggable CLI provider adapters, registry discovery, and error handling."""
from __future__ import annotations

import json
import sys

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture

sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
import local_state  # noqa: E402
import providers  # noqa: E402
from providers import antigravity  # noqa: E402

CUSTOM_PROVIDER_SOURCE = '''from __future__ import annotations
import json, shutil, subprocess
from pathlib import Path
import local_state
from providers import ProviderInvocation, ProviderResult

class CustomCliAdapter:
    name = 'custom-ai'
    executable = 'custom-ai'
    supported_efforts = frozenset({'low', 'high'})

    def check_cli(self) -> str:
        if not shutil.which(self.executable):
            raise local_state.Block('custom-ai not on PATH')
        res = subprocess.run([self.executable, '--version'], capture_output=True, text=True, check=False)
        if res.returncode:
            raise local_state.Block('custom-ai --version failed')
        return res.stdout.strip()

    def build_invocation(self, *, role, writable, model, effort, prompt, answer_path):
        cmd = [self.executable, '--role', role]
        if writable:
            cmd.append('--write')
        if model:
            cmd.extend(['--model', model])
        if effort:
            cmd.extend(['--effort', effort])
        return ProviderInvocation(argv=cmd, stdin=prompt, logged_argv=list(cmd))

    def parse_response(self, log_dir: Path) -> ProviderResult:
        obj = local_state.decode_json(local_state.read_file(log_dir / 'stdout', 1024 * 1024))
        return ProviderResult(text=obj['text'], reported_model=obj.get('model'), usage=obj.get('usage'))

    def review_prompt_addendum(self, *, tests_verified_count):
        return ''

def get_adapter():
    return CustomCliAdapter()
'''

CUSTOM_BIN_SOURCE = '''#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv[1:]
if '--version' in args:
    print('custom-ai 1.0')
    sys.exit(0)
_ = sys.stdin.read()
if '--write' in args:
    Path('parity.py').write_text('def is_even(n):\\n    return n % 2 == 0\\n')
    text = 'Implemented by custom-ai.'
else:
    text = json.dumps({'verdict': 'PASS', 'findings': []})
print(json.dumps({'text': text, 'model': 'custom-model-v1', 'usage': {'input_tokens': 10}}))
'''


class ProviderTests(WorkspaceFixture):
    def test_providers_command_lists_builtin_adapters_without_creating_state(self) -> None:
        self.assertFalse(self.state.exists())
        listed = json.loads(self.call('providers').stdout)
        self.assertEqual([item['name'] for item in listed], ['codex', 'antigravity', 'claude'])
        self.assertTrue(all(item['source'] == 'built-in' for item in listed))
        self.assertFalse(self.state.exists())

    def test_codex_non_dict_jsonl_blocks_cleanly_instead_of_crashing(self) -> None:
        self.call('on')
        res = self.start(mode='codex-nondict', ok=False)
        self.assertIn('non-object JSON event', res.stderr)
        _, state = self.last()
        self.assertEqual(state['status'], 'BLOCKED')

    def test_codex_extracts_reported_model_when_supplied(self) -> None:
        self.call('on')
        self.start(mode='codex-model')
        rows = json.loads(self.call('history', '--details').stdout)
        impl = next(r for r in rows if r['role'] == 'implementer')
        self.assertEqual(impl['reported_model'], 'codex-reported-v1')

    def test_antigravity_refined_stderr_regex_allows_benign_denied_word(self) -> None:
        self.call('on')
        self.call('role', 'reviewer', '--provider', 'antigravity')
        self.start(mode='benign-stderr')
        _, state = self.last()
        self.assertEqual(state['status'], 'DONE')

    def test_antigravity_enforces_argv_prompt_limit_before_spawn(self) -> None:
        adapter = antigravity.get_adapter()
        huge_prompt = 'A' * (antigravity.MAX_ARGV_PROMPT_BYTES + 10)
        with self.assertRaisesRegex(local_state.Block, 'safe CLI argument limit'):
            adapter.build_invocation(
                role='reviewer',
                writable=False,
                model=None,
                effort=None,
                prompt=huge_prompt,
                answer_path=self.base / 'answer.txt',
            )

    def _install_custom_provider(self, hook: str = '') -> None:
        custom_mod = self.repo / '.diffpunk/providers/custom/custom_ai.py'
        source = CUSTOM_PROVIDER_SOURCE.replace(
            '    def review_prompt_addendum', hook + '    def review_prompt_addendum'
        )
        custom_mod.write_text(source, encoding='utf-8')
        custom_bin = self.bin / 'custom-ai'
        custom_bin.write_text(CUSTOM_BIN_SOURCE, encoding='utf-8')
        custom_bin.chmod(0o755)

    def test_custom_provider_adapter_works_end_to_end_with_pair_profile(self) -> None:
        self._install_custom_provider()
        listed = json.loads(self.call('providers').stdout)
        self.assertIn('custom-ai', [item['name'] for item in listed])

        self.call('profile', 'pair', 'custom-ai', 'antigravity')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['routing']['tiers']['economy']['implementer']['effort'], 'low')
        self.assertIsNone(cfg['routing']['tiers']['balanced']['implementer']['effort'])
        self.assertEqual(cfg['routing']['tiers']['quality']['implementer']['effort'], 'high')
        self.assertEqual(cfg['routing']['tiers']['balanced']['reviewer']['effort'], 'medium')
        self.call('role', 'implementer', '--effort', 'high')
        self.call('on')
        self.start()
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.call('apply', run.name, '--confirm')
        details = json.loads(self.call('history', '--details').stdout)
        impl = next(r for r in details if r['role'] == 'implementer')
        self.assertEqual(impl['provider'], 'custom-ai')
        self.assertEqual(impl['reported_model'], 'custom-model-v1')

        # Portable history export/import accepts custom provider names.
        exported = json.loads(self.call('history', 'export').stdout)
        self.assertTrue(any(r['observation']['provider'] == 'custom-ai' for r in exported['records']))

    def test_legacy_role_prompt_addendum_with_incompatible_signature_is_ignored(self) -> None:
        self._install_custom_provider(
            '    def role_prompt_addendum(self, role):\n'
            '        raise AssertionError("unrelated legacy method")\n'
        )
        self.call('profile', 'pair', 'custom-ai', 'antigravity')
        self.call('on')
        self.start()
        _, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['ai_calls'], 2)

    def test_role_prompt_addendum_failure_blocks_without_spending_budget(self) -> None:
        signature = '    def role_prompt_addendum(self, *, role, writable):\n'
        self._install_custom_provider(signature + '        raise TypeError("hook bug")\n')
        self.call('profile', 'pair', 'custom-ai', 'antigravity')
        self.call('on')
        result = self.start(ok=False)
        run, _ = self.last()
        for attempt in ('start', 'resume'):
            with self.subTest(attempt=attempt):
                if attempt == 'resume':
                    result = self.call('resume', run.name, *CONSENT_ALL, ok=False)
                self.assertIn(
                    'custom-ai.role_prompt_addendum failed for implementer (TypeError)',
                    result.stderr,
                )
                self.assertNotIn('Traceback', result.stderr)
                _, state = self.last()
                self.assertEqual((state['status'], state['phase']), ('BLOCKED', 'IMPLEMENT'))
                self.assertEqual(state['ai_calls'], 0)
                self.assertFalse(list((run / 'logs').iterdir()))

        self._install_custom_provider(signature + '        return 42\n')
        result = self.call('resume', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('role_prompt_addendum must return a string', result.stderr)
        self.assertEqual(self.last()[1]['ai_calls'], 0)

        self._install_custom_provider(
            signature + '        return f"Role {role}, writable={writable}"\n'
        )
        self.call('resume', run.name, *CONSENT_ALL)
        _, state = self.last()
        self.assertEqual((state['status'], state['ai_calls']), ('DONE', 2))
        prompt = next((run / 'logs').glob('*-implementer/prompt.txt')).read_text(encoding='utf-8')
        self.assertIn('Role implementer, writable=True', prompt)

    def test_informational_commands_never_execute_custom_provider_modules(self) -> None:
        marker = self.base / 'custom-provider-executed'
        sentinel = self.repo / '.diffpunk/providers/custom/sentinel.py'
        sentinel.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\n'
            'def get_adapter(): raise RuntimeError("should not execute")\n',
            encoding='utf-8',
        )
        for args in (
            ('status',),
            ('roles',),
            ('storage',),
            ('cleanup', '--dry-run'),
            ('stacks', '--check'),
            ('inspect',),
            ('history',),
            ('automation',),
            ('doctor',),
            ('plan', '--task', 'Check', '--scope', 'parity.py', '--write', 'parity.py'),
            ('on',),
            ('off',),
        ):
            self.call(*args)
        # Even `start` refused on DiffPunk OFF or missing consent must never load custom providers.
        self.start(ok=False)
        self.call('on')
        self.call(
            'start',
            '--task',
            'x',
            '--scope',
            'parity.py',
            '--write',
            'parity.py',
            '--test',
            '["true"]',
            ok=False,
        )
        # And a normal run using built-in providers must never load unused custom adapters either.
        self.start()
        self.assertFalse(marker.exists())

    def test_selecting_one_custom_provider_imports_only_that_adapter_file(self) -> None:
        marker_b = self.base / 'local-b-imported'
        local_a = self.repo / '.diffpunk/providers/custom/local_a.py'
        local_b = self.repo / '.diffpunk/providers/custom/local_b.py'
        local_a.write_text(
            CUSTOM_PROVIDER_SOURCE.replace("name = 'custom-ai'", "name = 'local-a'").replace(
                "executable = 'custom-ai'",
                "executable = 'local-a'",
            ),
            encoding='utf-8',
        )
        local_b.write_text(
            f'from pathlib import Path\nPath({str(marker_b)!r}).write_text("ran")\n'
            'def get_adapter(): raise RuntimeError("local_b must not be imported")\n',
            encoding='utf-8',
        )

        # Selecting `local-a` via --interactive imports only local_a.py, never local_b.py.
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Interactive custom check',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--interactive',
                'local-a',
            ).stdout
        )
        self.assertEqual(plan['settings']['implementer']['provider'], 'local-a')
        self.assertFalse(marker_b.exists())

        # Assigning `local-a` to reviewer and planning imports only local_a.py, never local_b.py.
        self.call('role', 'reviewer', '--provider', 'local-a')
        plan2 = json.loads(
            self.call(
                'plan',
                '--task',
                'Reviewer custom check',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
            ).stdout
        )
        self.assertEqual(plan2['settings']['reviewer']['provider'], 'local-a')
        self.assertFalse(marker_b.exists())

    def test_cli_version_ignores_stderr_warnings_and_preserves_history_and_cleanup(self) -> None:
        self.call('on')
        self.start(mode='version-warn')
        run, _ = self.last()
        self.call('apply', run.name, '--confirm', mode='version-warn')
        rows = json.loads(self.call('history', '--details').stdout)
        self.assertGreaterEqual(len(rows), 2)
        for row in rows:
            executable = {'codex': 'codex', 'antigravity': 'agy', 'claude': 'claude'}[row['provider']]
            self.assertEqual(row['cli_version'], f'{executable} fake 1.0')
            self.assertNotIn('\n', row['cli_version'])
        cleaned = json.loads(
            self.call('cleanup', '--apply', '--older-than', '0s', '--keep-last', '0').stdout
        )
        self.assertGreater(cleaned['removed_bytes'], 0)

    def test_provider_registry_caches_check_cli_within_single_process(self) -> None:
        calls = 0

        class CountingAdapter:
            name = 'counting'
            executable = 'counting'
            supported_efforts = frozenset({'low'})

            def check_cli(self) -> str:
                nonlocal calls
                calls += 1
                return 'counting 1.0'

            def build_invocation(self, **kw: object) -> object:
                raise NotImplementedError

            def parse_response(self, log_dir: object) -> object:
                raise NotImplementedError

            def review_prompt_addendum(self, *, tests_verified_count: int | None) -> str:
                return ''

        reg = providers.ProviderRegistry({'counting': CountingAdapter()})  # type: ignore[dict-item]
        self.assertEqual(reg.check_cli('counting'), 'counting 1.0')
        self.assertEqual(reg.check_cli('counting'), 'counting 1.0')
        self.assertEqual(calls, 1)
        self.assertEqual(reg.check_cli('counting', use_cache=False), 'counting 1.0')
        self.assertEqual(calls, 2)

    def test_codex_accepts_none_max_ultra_and_warns_on_unrecognized_effort(self) -> None:
        for effort in ('none', 'max', 'ultra'):
            res = self.call('role', 'implementer', '--tier', 'economy', '--effort', effort)
            self.assertEqual(res.stderr.strip(), '')
            cfg = json.loads(self.config.read_text(encoding='utf-8'))
            self.assertEqual(cfg['routing']['tiers']['economy']['implementer']['effort'], effort)

        # Unrecognized but syntactically safe effort warns on stderr, keeps JSON stdout, and is flagged by doctor.
        warned = self.call('role', 'reviewer', '--tier', 'economy', '--effort', 'future-tier')
        self.assertEqual(json.loads(warned.stdout)['effort'], 'future-tier')
        self.assertIn("WARNING: Unrecognized effort 'future-tier'", warned.stderr)
        doc = self.call('doctor')
        self.assertIn("WARNING: Unrecognized effort 'future-tier'", doc.stdout)

        # Syntactically unsafe effort tokens remain fail-closed.
        self.call('role', 'reviewer', '--tier', 'economy', '--effort', 'bad effort', ok=False)
        self.call('role', 'reviewer', '--effort=--injected', ok=False)

        sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
        from providers.codex import CodexAdapter  # noqa: E402

        for effort in ('none', 'max', 'ultra'):
            inv = CodexAdapter().build_invocation(
                role='implementer',
                writable=True,
                model=None,
                effort=effort,
                prompt='hello',
                answer_path=self.base / 'answer.txt',
            )
            self.assertIn(f'model_reasoning_effort="{effort}"', inv.argv)

    def test_builtin_claude_adapter_end_to_end_and_fail_closed_checks(self) -> None:
        # Built-in claude works in single, paired, and 3-provider setups without custom files.
        self.call('profile', 'pair', 'codex', 'claude')
        self.call('role', 'reviewer', '--model', 'opus', '--effort', 'high')
        self.call('on')
        self.start(mode='review-no-shell')
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        rev_cmd = json.loads(
            next((run / 'logs').glob('*-reviewer/command.json')).read_text(encoding='utf-8')
        )['argv']
        self.assertEqual(rev_cmd[0], 'claude')
        self.assertIn('--print', rev_cmd)
        self.assertIn('--no-session-persistence', rev_cmd)
        self.assertEqual(rev_cmd[rev_cmd.index('--setting-sources') + 1], 'user')
        self.assertIn('--strict-mcp-config', rev_cmd)
        self.assertEqual(rev_cmd[rev_cmd.index('--permission-mode') + 1], 'dontAsk')
        self.assertEqual(rev_cmd[rev_cmd.index('--tools') + 1], 'Read,Glob,Grep')
        self.assertNotIn('--disallowedTools', rev_cmd)
        self.assertEqual(rev_cmd[rev_cmd.index('--model') + 1], 'opus')
        self.assertEqual(rev_cmd[rev_cmd.index('--effort') + 1], 'high')

        # Reported model extracted cleanly from modelUsage into local history.
        self.call('apply', run.name, '--confirm')
        details = json.loads(self.call('history', '--details').stdout)
        rev = next(r for r in details if r['role'] == 'reviewer')
        self.assertEqual(rev['provider'], 'claude')
        self.assertEqual(rev['reported_model'], 'claude-opus-4-6')
        self.git('checkout', '--', 'parity.py')

        # Fail closed on permission_denials, is_error, and non-success subtype.
        for fail_mode, expected in (
            ('claude-denial', 'permission denial (Bash)'),
            ('claude-error', 'error response'),
            ('claude-subtype-error', 'subtype not success'),
        ):
            res = self.start(mode=fail_mode, ok=False)
            self.assertIn(expected, res.stderr)

        # claude-only profile uses acceptEdits + allowlisted edit tools for writable implementer stage.
        self.call('profile', 'single', 'claude')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['profile'], 'claude-only')
        doc = self.call('doctor')
        self.assertIn('claude claude fake 1.0', doc.stdout)
        self.start()
        runs = sorted(p for p in self.state.iterdir() if p.is_dir() and len(p.name) == 12)
        latest = max(runs, key=lambda p: (p / 'state.json').stat().st_mtime)
        impl_cmd = json.loads(
            next((latest / 'logs').glob('*-implementer/command.json')).read_text(encoding='utf-8')
        )['argv']
        self.assertEqual(impl_cmd[impl_cmd.index('--setting-sources') + 1], 'user')
        self.assertIn('--strict-mcp-config', impl_cmd)
        self.assertEqual(impl_cmd[impl_cmd.index('--permission-mode') + 1], 'acceptEdits')
        self.assertEqual(
            impl_cmd[impl_cmd.index('--tools') + 1],
            'Read,Glob,Grep,Edit,Write,NotebookEdit',
        )
        self.assertNotIn('--disallowedTools', impl_cmd)

    def test_claude_model_usage_multi_key_and_tie(self) -> None:
        sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
        from providers.claude import ClaudeAdapter  # noqa: E402

        adapter = ClaudeAdapter()
        log_dir = self.base / 'claude-logs'
        log_dir.mkdir()

        # Multi-key modelUsage selects the unique dominant model by (outputTokens, inputTokens).
        (log_dir / 'stdout').write_text(
            json.dumps({
                'type': 'result',
                'subtype': 'success',
                'is_error': False,
                'result': 'ok',
                'permission_denials': [],
                'modelUsage': {
                    'claude-haiku-4-5': {'inputTokens': 200, 'outputTokens': 15},
                    'claude-opus-4-6': {'inputTokens': 150, 'outputTokens': 90},
                },
            }),
            encoding='utf-8',
        )
        res = adapter.parse_response(log_dir)
        self.assertEqual(res.reported_model, 'claude-opus-4-6')

        # Exact tie stays conservative and reports None.
        (log_dir / 'stdout').write_text(
            json.dumps({
                'type': 'result',
                'subtype': 'success',
                'is_error': False,
                'result': 'ok',
                'permission_denials': [],
                'modelUsage': {
                    'claude-sonnet-4-6': {'inputTokens': 100, 'outputTokens': 50},
                    'claude-opus-4-6': {'inputTokens': 100, 'outputTokens': 50},
                },
            }),
            encoding='utf-8',
        )
        tie = adapter.parse_response(log_dir)
        self.assertIsNone(tie.reported_model)

    def test_legacy_custom_claude_file_is_shadowed_without_executing(self) -> None:
        marker = self.base / 'legacy-claude-executed'
        custom_dir = self.repo / '.diffpunk/providers/custom'
        legacy = custom_dir / 'claude.py'
        legacy.write_text(
            'from pathlib import Path\n'
            f'Path({str(marker)!r}).write_text("executed", encoding="utf-8")\n'
            'raise RuntimeError("legacy custom/claude.py must not execute")\n',
            encoding='utf-8',
        )

        listed = self.call('providers')
        self.assertFalse(marker.exists())
        self.assertIn('WARNING: Legacy .diffpunk/providers/custom/claude.py is ignored', listed.stderr)
        names = {item['name']: item['source'] for item in json.loads(listed.stdout)}
        self.assertEqual(names['claude'], 'built-in')

        # Configuring built-in claude also works cleanly without loading legacy custom/claude.py.
        self.call('profile', 'single', 'claude')
        self.assertFalse(marker.exists())
        self.call('doctor')
        self.assertFalse(marker.exists())

        # Any other custom file attempting to hijack built-in name 'claude' still fails closed.
        legacy.unlink()
        (custom_dir / 'hijack.py').write_text(
            'class Fake:\n'
            '    name = "claude"\n'
            '    executable = "claude"\n'
            '    supported_efforts = frozenset({"low"})\n'
            '    def check_cli(self): return "1.0"\n'
            '    def build_invocation(self, **kw): pass\n'
            '    def parse_response(self, log_dir): pass\n'
            '    def review_prompt_addendum(self, *, tests_verified_count): return ""\n'
            'def get_adapter(): return Fake()\n',
            encoding='utf-8',
        )
        bad = self.call('providers', ok=False)
        self.assertIn('cannot override built-in provider: claude', bad.stderr)

    def test_codex_ephemeral_and_transient_error_handling(self) -> None:
        sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
        import local_state  # noqa: E402
        from providers.codex import CodexAdapter  # noqa: E402

        adapter = CodexAdapter()
        inv = adapter.build_invocation(
            role='implementer',
            writable=True,
            model=None,
            effort='medium',
            prompt='hello',
            answer_path=self.base / 'answer.txt',
        )
        self.assertIn('--ephemeral', inv.argv)

        log_dir = self.base / 'codex-logs'
        log_dir.mkdir()
        (log_dir / 'answer.txt').write_text('Implemented.', encoding='utf-8')

        # Transient error before turn.completed should not fail a recovered run.
        (log_dir / 'stdout').write_text(
            json.dumps({'type': 'error', 'message': 'reconnecting...'}) + '\n'
            + json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 12}}) + '\n',
            encoding='utf-8',
        )
        res = adapter.parse_response(log_dir)
        self.assertEqual(res.text, 'Implemented.')

        # Terminal error after turn.completed still fails closed.
        (log_dir / 'stdout').write_text(
            json.dumps({'type': 'turn.completed'}) + '\n'
            + json.dumps({'type': 'error', 'message': 'stream aborted'}) + '\n',
            encoding='utf-8',
        )
        with self.assertRaises(local_state.Block):
            adapter.parse_response(log_dir)

        # turn.failed always fails closed.
        (log_dir / 'stdout').write_text(
            json.dumps({'type': 'turn.failed'}) + '\n'
            + json.dumps({'type': 'turn.completed'}) + '\n',
            encoding='utf-8',
        )
        with self.assertRaises(local_state.Block):
            adapter.parse_response(log_dir)

    def test_antigravity_isolation_flags_and_none_effort(self) -> None:
        self.call('role', 'reviewer', '--provider', 'antigravity')
        res = self.call('role', 'reviewer', '--tier', 'economy', '--effort', 'none')
        self.assertEqual(res.stderr.strip(), '')

        sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
        from providers.antigravity import AntigravityAdapter  # noqa: E402

        adapter = AntigravityAdapter()
        self.assertIn('none', adapter.supported_efforts)
        inv = adapter.build_invocation(
            role='reviewer',
            writable=False,
            model=None,
            effort='none',
            prompt='review prompt',
            answer_path=self.base / 'answer.txt',
        )
        self.assertIn('--sandbox', inv.argv)
        self.assertIn('--disable-slash-commands', inv.argv)
        self.assertIn('--no-server', inv.argv)

    def test_antigravity_headless_guidance_distinguishes_read_and_write_scope(self) -> None:
        self.call('profile', 'antigravity-only')
        self.call('mode', 'quality')
        self.call('on')
        self.start(
            extra=(
                '--scope', 'unrelated.txt',
                '--design-ref', 'unrelated.txt',
                '--documentation', '--mr-review',
            ),
            mode='review-no-shell',
        )
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')

        for role in local_state.ROLES:
            with self.subTest(role=role):
                path = next((run / 'logs').glob(f'*-{role}/prompt.txt'))
                prompt = path.read_text(encoding='utf-8')
                self.assertEqual(prompt.count('Do not call Bash'), 1)
                if role == 'implementer':
                    self.assertIn('inspection tools anywhere within this snapshot', prompt)
                    self.assertIn('editing tools only on the exact writable paths', prompt)
                    self.assertIn('Approved local design references: ["unrelated.txt"]', prompt)
                    self.assertIn('Writable paths: ["parity.py"]', prompt)
                else:
                    self.assertIn('built-in read-only file inspection', prompt)
                if role in ('reviewer', 'documentation', 'mr-reviewer'):
                    self.assertIn('ran all 1 approved local validation commands', prompt)
                else:
                    self.assertNotIn('approved local validation commands', prompt)
