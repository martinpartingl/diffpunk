"""Tests for pluggable CLI provider adapters, registry discovery, and error handling."""
from __future__ import annotations

import json
import sys

from helpers import ROOT, WorkspaceFixture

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
        self.assertEqual([item['name'] for item in listed], ['codex', 'antigravity'])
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

    def test_custom_provider_adapter_works_end_to_end_with_pair_profile(self) -> None:
        custom_mod = self.repo / '.diffpunk/providers/custom/custom_ai.py'
        custom_mod.write_text(CUSTOM_PROVIDER_SOURCE, encoding='utf-8')
        custom_bin = self.bin / 'custom-ai'
        custom_bin.write_text(CUSTOM_BIN_SOURCE, encoding='utf-8')
        custom_bin.chmod(0o755)

        listed = json.loads(self.call('providers').stdout)
        self.assertIn('custom-ai', [item['name'] for item in listed])

        self.call('profile', 'pair', 'custom-ai', 'antigravity')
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
            self.assertEqual(row['cli_version'], f"{'codex' if row['provider'] == 'codex' else 'agy'} fake 1.0")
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
