"""Tests for manual vs. automatic workflow policy and interrupted-apply recovery."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from helpers import CONSENT_ALL, CONSENT_TESTS, WorkspaceFixture

DOCS_CLASS = '{"task_type":"docs","risk":"low","complexity":"low","confidence":"high"}'


class AutomationTests(WorkspaceFixture):
    def workflow(
        self,
        *extra: str,
        ok: bool = True,
        mode: str = 'ok',
    ) -> subprocess.CompletedProcess[str]:
        return self.call(
            'start',
            '--task',
            'Implement parity',
            '--scope',
            'parity.py',
            '--scope',
            'test_parity.py',
            '--write',
            'parity.py',
            '--test',
            json.dumps([sys.executable, '-m', 'unittest', '-v']),
            *extra,
            ok=ok,
            mode=mode,
        )

    def state_of(self, run: Path) -> dict[str, Any]:
        return json.loads((run / 'state.json').read_text(encoding='utf-8'))

    def handoff(self, *options: str) -> Path:
        self.workflow('--interactive', 'codex', *options)
        run, state = self.last()
        self.assertEqual(state['status'], 'WAITING_IMPLEMENTER')
        (run / state['handoff']['dir'] / 'parity.py').write_text(
            'def is_even(n):\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        return run

    def events(self, result: subprocess.CompletedProcess[str], name: str) -> list[dict[str, Any]]:
        return [
            json.loads(line.split(' ', 1)[1])
            for line in result.stdout.splitlines()
            if line.startswith(name + ' ')
        ]

    def test_default_and_explicit_manual_mode_requires_sharing_and_patch_confirmation(self) -> None:
        self.assertEqual(self.call('automation').stdout.strip(), 'Automation: manual')
        self.call('on')
        self.workflow(*CONSENT_TESTS, ok=False)
        self.call('automation', 'auto')
        self.call('automation', 'manual')
        result = self.workflow(*CONSENT_ALL)
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))
        self.assertFalse(self.events(result, 'AUTO_SHARE'))
        self.call('apply', run.name, ok=False)
        self.call('apply', run.name, '--confirm')
        self.assertEqual(self.state_of(run)['applied_via'], 'manual')

    def test_auto_shares_then_reports_all_required_reviews_and_applies_exact_candidate(self) -> None:
        self.call('on')
        self.call('role', 'reviewer', '--model', 'claude-test')
        self.call('automation', 'auto')
        head = self.git('rev-parse', 'HEAD').stdout
        (self.repo / 'unrelated.txt').write_text('leave me alone', encoding='utf-8')
        result = self.workflow(*CONSENT_TESTS, '--documentation', '--mr-review')
        run, state = self.last()
        shares = self.events(result, 'AUTO_SHARE')
        self.assertEqual(
            [(x['role'], x['provider']) for x in shares],
            [
                ('implementer', 'codex'),
                ('reviewer', 'claude'),
                ('documentation', 'antigravity'),
                ('mr-reviewer', 'antigravity'),
            ],
        )
        self.assertTrue(all(x['files'] == ['parity.py', 'test_parity.py'] for x in shares))
        verdicts = self.events(result, 'REVIEW_RESULT')
        self.assertEqual([x['role'] for x in verdicts], ['reviewer', 'documentation', 'mr-reviewer'])
        self.assertTrue(all(x['verdict'] == 'PASS' and x['findings'] == [] for x in verdicts))
        self.assertEqual(verdicts[0]['requested_model'], 'claude-test')
        self.assertEqual(verdicts[0]['reported_model'], 'claude-opus-4-6')
        self.assertLess(result.stdout.index('REVIEW_RESULT'), result.stdout.index('AUTO_APPLY_START'))
        self.assertLess(
            result.stdout.index('AUTO_APPLY_START'),
            result.stdout.index('AUTO_APPLY_RESULT'),
        )
        self.assertEqual(
            self.events(result, 'AUTO_APPLY_RESULT'),
            [{'run': run.name, 'status': 'APPLIED', 'recovered': False}],
        )
        self.assertEqual((state['status'], state['applied_via']), ('APPLIED', 'auto'))
        self.assertNotIn('apply_attempt', state)
        self.assertEqual(
            (self.repo / 'parity.py').read_bytes(),
            (run / state['candidate_dir'] / 'parity.py').read_bytes(),
        )
        self.assertEqual((self.repo / 'unrelated.txt').read_text(encoding='utf-8'), 'leave me alone')
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, head)

    def test_auto_preserves_local_test_consent(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        self.assertIn('--allow-tests', self.workflow(ok=False).stderr)
        self.assertFalse(any(path.is_dir() for path in self.state.iterdir()))

    def test_auto_cannot_skip_even_low_risk_documentation_review(self) -> None:
        readme = self.write('README.md', 'Before\n')
        self.commit_files('README.md')
        options = (
            '--task',
            'Update README',
            '--scope',
            'README.md',
            '--write',
            'README.md',
            '--classification',
            DOCS_CLASS,
            '--interactive',
            'codex',
        )
        self.call('on')
        self.assertNotIn('reviewer', json.loads(self.call('plan', *options).stdout)['active_roles'])
        self.call('automation', 'auto')
        plan = json.loads(self.call('plan', *options).stdout)
        self.assertEqual(plan['automation'], 'auto')
        self.assertIn('reviewer', plan['active_roles'])
        start_out = self.call('start', *options, '--test', '["true"]', *CONSENT_TESTS)
        self.assertNotIn('--allow-data-sharing', start_out.stdout)
        run, state = self.last()
        (run / state['handoff']['dir'] / 'README.md').write_text('After\n', encoding='utf-8')
        result = self.call('submit', run.name, *CONSENT_TESTS)
        self.assertEqual(self.events(result, 'REVIEW_RESULT')[0]['verdict'], 'PASS')
        self.assertEqual(readme.read_text(encoding='utf-8'), 'After\n')
        self.assertEqual(self.state_of(run)['status'], 'APPLIED')

    def test_test_failure_skips_auto_apply_and_never_sends_for_review(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        cfg['max_repairs'] = 0
        self.config.write_text(json.dumps(cfg), encoding='utf-8')
        result = self.workflow(*CONSENT_TESTS, mode='badtest', ok=False)
        _, state = self.last()
        self.assertEqual(state['status'], 'BLOCKED')
        self.assertEqual([x['role'] for x in self.events(result, 'AUTO_SHARE')], ['implementer'])
        self.assertEqual(self.events(result, 'AUTO_APPLY_RESULT')[0]['status'], 'SKIPPED')
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))

    def test_review_findings_skip_auto_apply(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        cfg['max_repairs'] = 0
        self.config.write_text(json.dumps(cfg), encoding='utf-8')
        result = self.workflow(*CONSENT_TESTS, mode='review-fail', ok=False)
        _, state = self.last()
        self.assertEqual(state['status'], 'BLOCKED')
        self.assertEqual(self.events(result, 'REVIEW_RESULT')[0]['verdict'], 'FAIL')
        self.assertEqual(self.events(result, 'AUTO_APPLY_RESULT')[0]['status'], 'SKIPPED')
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))

    def test_scope_decision_preserves_permissions_and_repair_budget(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        for role in ('implementer', 'reviewer', 'documentation', 'mr-reviewer'):
            with self.subTest(role=role):
                result = self.workflow(
                    *CONSENT_TESTS, '--documentation', '--mr-review', mode=f'scope-{role}', ok=False,
                )
                run_id = result.stdout.split('Run ID: ', 1)[1].splitlines()[0]
                run = self.state / run_id
                state = self.state_of(run)
                self.assertEqual((state['status'], state['phase']), ('BLOCKED', 'SCOPE_REQUIRED'))
                self.assertEqual(state['repairs'], 0)
                self.assertEqual(state['writes'], ['parity.py'])
                self.assertIn('README.md', state['error'])
                self.call('resume', run_id, *CONSENT_TESTS, ok=False)
                self.call('apply', run_id, '--confirm', ok=False)
                self.assertEqual(self.state_of(run)['ai_calls'], state['ai_calls'])
                self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text())

    def test_reviewer_receives_strategy_and_scoped_validation_evidence(self) -> None:
        self.write(
            'services/api/test_api.py',
            'import unittest\nclass Test(unittest.TestCase):\n    def test_api(self): pass\n',
        )
        self.commit_files('services/api/test_api.py')
        self.call('on')
        self.workflow(
            *CONSENT_ALL, '--test-strategy',
            '--scope', 'services/api',
            '--test', json.dumps([sys.executable, '-m', 'unittest', 'test_parity.py']),
            '--test', json.dumps({
                'cwd': 'services/api',
                'argv': [sys.executable, '-m', 'unittest', 'test_api.py'],
            }),
            '--test', json.dumps([sys.executable, '-c', 'print("LOCAL_ONLY_VALUE")']),
        )
        run, _ = self.last()
        prompt = next((run / 'logs').glob('*-reviewer/prompt.txt')).read_text()
        self.assertIn('Negative odd input: expect False', prompt)
        self.assertIn('"unittest test_parity.py": 1', prompt)
        self.assertIn('"unittest services/api/test_api.py": 1', prompt)
        self.assertNotIn('LOCAL_ONLY_VALUE', prompt)

    def test_turning_auto_off_restores_manual_flow_and_stale_scope_prevents_later_apply(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        run = self.handoff(*CONSENT_TESTS)
        self.call('automation', 'manual')
        self.call('submit', run.name, *CONSENT_TESTS, ok=False)
        self.call('submit', run.name, *CONSENT_ALL)
        self.assertEqual(self.state_of(run)['status'], 'DONE')
        self.call('automation', 'auto')
        (self.repo / 'test_parity.py').write_text(
            '# unrelated to patch, but part of review scope\n',
            encoding='utf-8',
        )
        result = self.call('resume', run.name, *CONSENT_TESTS, ok=False)
        self.assertEqual(self.events(result, 'AUTO_APPLY_RESULT')[0]['status'], 'BLOCKED')
        self.assertEqual(self.state_of(run)['status'], 'DONE')
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))

    def test_resuming_manual_origin_never_auto_applies(self) -> None:
        self.call('on')
        run = self.handoff(*CONSENT_ALL)
        self.call('automation', 'auto')
        self.call('submit', run.name, *CONSENT_TESTS, ok=False)
        self.call('submit', run.name, *CONSENT_ALL)
        self.assertEqual(self.state_of(run)['status'], 'DONE')
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))

    def test_resumes_interrupted_apply_journal_without_reapplying(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        run = self.handoff(*CONSENT_TESTS)
        self.call('automation', 'manual')
        self.call('submit', run.name, *CONSENT_ALL)
        state = self.state_of(run)
        state['apply_attempt'] = state['patch_sha256']
        (run / 'state.json').write_text(json.dumps(state), encoding='utf-8')
        self.git('apply', '--binary', str(run / 'change.patch'))
        self.call('automation', 'auto')
        result = self.call('resume', run.name, *CONSENT_TESTS)
        self.assertEqual(
            self.events(result, 'AUTO_APPLY_RESULT'),
            [{'run': run.name, 'status': 'APPLIED', 'recovered': True}],
        )
        self.assertFalse(self.events(result, 'AUTO_SHARE'))
        self.assertFalse(self.events(result, 'AUTO_APPLY_START'))
        self.assertEqual(self.state_of(run)['status'], 'APPLIED')
