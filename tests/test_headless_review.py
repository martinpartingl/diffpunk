"""Tests for headless Antigravity permission denials and review resume."""
from __future__ import annotations

import json

from helpers import CONSENT_ALL, WorkspaceFixture


class HeadlessReviewTests(WorkspaceFixture):
    def setUp(self) -> None:
        super().setUp()
        self.call('role', 'reviewer', '--provider', 'antigravity')

    def test_blocks_structured_denial_even_when_exit_and_reported_verdict_pass(self) -> None:
        self.call('on')
        self.start(mode='structured-denial', ok=False)
        run, state = self.last()
        self.assertEqual((state['status'], state['phase']), ('BLOCKED', 'REVIEW'))
        self.assertIn('permission denial (command / Bash)', state['error'])
        log = next((run / 'logs').glob('*-reviewer'))
        self.assertEqual((log / 'stderr').read_text(encoding='utf-8'), '')
        self.assertEqual(json.loads((log / 'process.json').read_text(encoding='utf-8'))['exit_code'], 0)
        self.call('apply', run.name, '--confirm', ok=False)

    def test_resumes_blocked_review_with_same_candidate_and_checks(self) -> None:
        self.call('on')
        self.start(extra=('--interactive', 'codex', '--documentation'))
        run, state = self.last()
        (run / state['handoff']['dir'] / 'parity.py').write_text(
            'def is_even(n):\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        self.call('submit', run.name, *CONSENT_ALL, mode='bash-denied', ok=False)
        before = json.loads((run / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual((before['status'], before['phase']), ('BLOCKED', 'REVIEW'))
        patch = (run / 'change.patch').read_bytes()
        test_logs = sorted((run / 'logs').glob('*-test'))
        self.assertEqual(len(test_logs), 1)

        self.call('resume', run.name, *CONSENT_ALL, mode='review-no-shell')
        after = json.loads((run / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual((after['status'], after['phase']), ('DONE', 'DONE'))
        self.assertEqual(after['candidate_hash'], before['candidate_hash'])
        self.assertEqual(after['review_evidence'], after['test_evidence'])
        self.assertEqual(after['doc_evidence'], after['test_evidence'])
        self.assertEqual(patch, (run / 'change.patch').read_bytes())
        self.assertEqual(test_logs, sorted((run / 'logs').glob('*-test')))
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))
