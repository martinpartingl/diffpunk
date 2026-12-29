"""Regression tests for optional implementer and interactive commit message proposals."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture

sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
import git_ops  # noqa: E402
import workflow  # noqa: E402


class CommitProposalParserTests(unittest.TestCase):
    def test_extracts_valid_proposal_including_fenced_tail(self) -> None:
        prefs = {'language': 'en', 'conventional': False}
        text = (
            'Updated parity module.\n\n'
            '```text\n'
            'COMMIT_MESSAGE: {"subject": "  Implement parity check  ", "body": "Line 1\\nLine 2\\tindented"}\n'
            '```\n'
        )
        proposal = workflow._extract_commit_proposal(text, prefs)
        self.assertEqual(
            proposal,
            {
                'subject': 'Implement parity check',
                'body': 'Line 1\nLine 2\tindented',
                'language': 'en',
                'conventional': False,
                'source': 'implementer',
            },
        )

    def test_rejects_malformed_or_unsafe_proposals_without_raising(self) -> None:
        prefs = {'language': 'cs', 'conventional': True}
        cases = [
            'No proposal here.',
            'COMMIT_MESSAGE: ',
            'COMMIT_MESSAGE: not-json',
            'COMMIT_MESSAGE: {"subject": "Only subject"}',
            'COMMIT_MESSAGE: {"subject": "Ok", "body": "", "extra": true}',
            'COMMIT_MESSAGE: {"subject": "First", "subject": "Dup", "body": ""}',
            'COMMIT_MESSAGE: {"subject": "   ", "body": ""}',
            'COMMIT_MESSAGE: {"subject": "Line1\\nLine2", "body": ""}',
            'COMMIT_MESSAGE: {"subject": "Null\\u0000byte", "body": ""}',
            'COMMIT_MESSAGE: {"subject": "' + ('a' * 121) + '", "body": ""}',
            'COMMIT_MESSAGE: {"subject": "Ok", "body": "bad\\rcarriage"}',
            'COMMIT_MESSAGE: {"subject": "Broken \\ud800 surrogate", "body": ""}',
            'COMMIT_MESSAGE: {"subject": "Ok", "body": "Broken \\udfff surrogate"}',
            'COMMIT_MESSAGE: ' + ('{"a":' * 2500) + '1' + ('}' * 2500),
            'COMMIT_MESSAGE: {"subject": "Ok", "body": "' + ('x' * 8200) + '"}',
            'SCOPE_REQUIRED: missing.py\nCOMMIT_MESSAGE: {"subject": "Ignored", "body": ""}',
        ]
        for text in cases:
            with self.subTest(text=text[:60]):
                self.assertIsNone(workflow._extract_commit_proposal(text, prefs))

    def test_conventional_flag_reflects_actual_subject_syntax(self) -> None:
        prefs_conv = {'language': 'cs', 'conventional': True}
        prefs_plain = {'language': 'en', 'conventional': False}

        non_conv = workflow._extract_commit_proposal(
            'COMMIT_MESSAGE: {"subject": "Implement full parity check", "body": ""}',
            prefs_conv,
        )
        self.assertIsNotNone(non_conv)
        self.assertFalse(non_conv['conventional'])

        conv = workflow._extract_commit_proposal(
            'COMMIT_MESSAGE: {"subject": "feat(parity)!: implement full parity check", "body": ""}',
            prefs_plain,
        )
        self.assertIsNotNone(conv)
        self.assertTrue(conv['conventional'])

        for bad in (
            'Feat: uppercase type',
            'feat:missing space',
            'feat(): empty scope',
            'unknown: unrecognized type',
            'fix(bad:scope): colon in scope',
        ):
            with self.subTest(subject=bad):
                self.assertFalse(workflow._is_conventional_subject(bad))

    def test_uses_only_last_commit_message_line(self) -> None:
        prefs = {'language': 'en', 'conventional': False}
        text = (
            'Example: \n'
            'COMMIT_MESSAGE: {"subject": "Earlier valid", "body": ""}\n'
            'COMMIT_MESSAGE: {broken final line\n'
        )
        self.assertIsNone(workflow._extract_commit_proposal(text, prefs))


class CommitProposalWorkflowTests(WorkspaceFixture):
    def setUp(self) -> None:
        super().setUp()
        self.call('on')

    def _run_ids(self) -> set[str]:
        if not self.state.is_dir():
            return set()
        return {
            entry.name
            for entry in self.state.iterdir()
            if entry.is_dir() and len(entry.name) == 12
        }

    def _implementer_prompts(self, run: Path) -> list[str]:
        logs = sorted((run / 'logs').glob('*-implementer'))
        return [(log / 'prompt.txt').read_text(encoding='utf-8') for log in logs]

    def test_valid_proposal_is_bound_to_candidate_and_patch_sha(self) -> None:
        self.start(mode='commit-valid')
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        proposal = state.get('commit_proposal')
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal['subject'], 'Implement is_even parity check')
        self.assertEqual(proposal['body'], 'Return True for even integers including negatives.')
        self.assertEqual(proposal['language'], 'en')
        self.assertFalse(proposal['conventional'])
        self.assertEqual(proposal['source'], 'implementer')
        self.assertEqual(proposal['candidate_digest'], state['candidate_digest'])
        self.assertEqual(proposal['patch_sha256'], state['patch_sha256'])

        self.call('apply', run.name, '--confirm')
        _, applied = self.last()
        self.assertEqual(applied['status'], 'APPLIED')
        self.assertEqual(applied['commit_proposal']['patch_sha256'], applied['patch_sha256'])

    def test_missing_or_invalid_proposal_never_blocks_run(self) -> None:
        for mode in (
            'ok',
            'commit-broken',
            'commit-extra-key',
            'commit-control',
            'commit-surrogate',
            'commit-deep-json',
        ):
            with self.subTest(mode=mode):
                before = self._run_ids()
                self.start(mode=mode)
                created = self._run_ids() - before
                self.assertEqual(len(created), 1)
                run_id = next(iter(created))
                state = json.loads((self.state / run_id / 'state.json').read_text(encoding='utf-8'))
                self.assertEqual(state['status'], 'DONE')
                self.assertNotIn('commit_proposal', state)

    def test_repair_replaces_stale_proposal_with_final_attempt(self) -> None:
        self.start(mode='commit-repair-new')
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['repairs'], 1)
        proposal = state['commit_proposal']
        self.assertEqual(proposal['subject'], 'Implement full parity check')
        self.assertEqual(proposal['candidate_digest'], state['candidate_digest'])
        self.assertEqual(proposal['patch_sha256'], state['patch_sha256'])

        prompts = self._implementer_prompts(run)
        self.assertEqual(len(prompts), 2)
        self.assertNotIn('entire net change against the baseline', prompts[0])
        self.assertIn('entire net change against the baseline', prompts[1])

    def test_repair_clears_previous_proposal_when_final_attempt_omits_it(self) -> None:
        self.start(mode='commit-repair-none')
        _, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['repairs'], 1)
        self.assertNotIn('commit_proposal', state)

    def test_scope_required_takes_precedence_and_saves_no_proposal(self) -> None:
        self.start(ok=False, mode='commit-scope-with-msg')
        _, state = self.last()
        self.assertEqual(state['phase'], 'SCOPE_REQUIRED')
        self.assertNotIn('commit_proposal', state)

    def test_commit_lang_and_conventional_persisted_and_reflected_in_prompt(self) -> None:
        self.start(
            mode='commit-repair-conventional',
            extra=('--commit-lang', 'cs', '--commit-conventional'),
        )
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(
            state['commit_message_prefs'],
            {'language': 'cs', 'conventional': True},
        )
        proposal = state['commit_proposal']
        self.assertEqual(proposal['language'], 'cs')
        self.assertTrue(proposal['conventional'])

        prompts = self._implementer_prompts(run)
        self.assertEqual(len(prompts), 2)
        for prompt in prompts:
            self.assertIn('Write the commit message in Czech.', prompt)
            self.assertIn('Use Conventional Commits syntax', prompt)
            self.assertIn('Do not claim or mention test, build, or review results', prompt)

    def test_non_conventional_subject_is_marked_false_even_when_conventional_requested(self) -> None:
        self.start(
            mode='commit-repair-new',
            extra=('--commit-lang', 'cs', '--commit-conventional'),
        )
        _, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['commit_proposal']['subject'], 'Implement full parity check')
        self.assertFalse(state['commit_proposal']['conventional'])

    def test_write_verified_patch_rejects_stale_matching_stored_candidate_digest(self) -> None:
        self.start(mode='commit-valid')
        run, state = self.last()
        stale_digest = git_ops.digest(b'stale-manifest')
        state['candidate_digest'] = stale_digest
        state['commit_proposal']['candidate_digest'] = stale_digest
        state['commit_proposal']['patch_sha256'] = None
        git_ops.write_verified_patch(self.repo, run, state)
        self.assertNotIn('commit_proposal', state)

    def test_interactive_handoff_and_submit_proposal_and_repair_clearing(self) -> None:
        started = self.start(
            extra=('--interactive', 'codex', '--commit-lang', 'cs', '--commit-conventional'),
        )
        self.assertIn('COMMIT_MESSAGE:', started.stdout)
        self.assertIn('Czech', started.stdout)
        run, state = self.last()
        self.assertEqual(state['phase'], 'WAITING_IMPLEMENTER')

        # First submission fails tests -> repair should clear the interactive proposal.
        work1 = run / state['handoff']['dir']
        (work1 / 'parity.py').write_text('def is_even(n):\n    return False\n', encoding='utf-8')
        self.call(
            'submit',
            run.name,
            *CONSENT_ALL,
            '--commit-subject',
            'feat: prvni pokus',
            '--commit-body',
            'Zastaraly navrh',
        )
        _, after_fail = self.last()
        self.assertEqual(after_fail['phase'], 'WAITING_IMPLEMENTER')
        self.assertEqual(after_fail['repairs'], 1)
        self.assertNotIn('commit_proposal', after_fail)

        # Second submission succeeds with a valid interactive proposal.
        work2 = run / after_fail['handoff']['dir']
        (work2 / 'parity.py').write_text(
            'def is_even(n):\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        self.call(
            'submit',
            run.name,
            *CONSENT_ALL,
            '--commit-subject',
            'feat(parity): implementovat is_even',
            '--commit-body',
            'Vraci True pro suda cela cisla.',
        )
        _, done = self.last()
        self.assertEqual(done['status'], 'DONE')
        proposal = done['commit_proposal']
        self.assertEqual(proposal['subject'], 'feat(parity): implementovat is_even')
        self.assertEqual(proposal['body'], 'Vraci True pro suda cela cisla.')
        self.assertEqual(proposal['language'], 'cs')
        self.assertTrue(proposal['conventional'])
        self.assertEqual(proposal['source'], 'interactive')
        self.assertEqual(proposal['candidate_digest'], done['candidate_digest'])
        self.assertEqual(proposal['patch_sha256'], done['patch_sha256'])


if __name__ == '__main__':
    unittest.main()
