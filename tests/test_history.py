"""Tests for historical telemetry indexing and conservative learning recommendations."""
from __future__ import annotations

import json
import sys
import unittest
from typing import Any

from helpers import ROOT, WorkspaceFixture

sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
import history  # noqa: E402


class HistoryTests(unittest.TestCase):
    def row(self, index: int, model: str, outcome: str, **kw: Any) -> dict[str, Any]:
        return {
            'role': 'implementer',
            'provider': 'codex',
            'model': model,
            'reported_model': None,
            'effort': 'medium',
            'cli_version': '1',
            'cohort': 'same',
            'first_attempt': True,
            'outcome': outcome,
            'exit_code': 0,
            'run_id': str(index),
            'task_key': str(index),
            **kw,
        }

    def recommend(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        return history.recommend(rows, 'same', {'provider': 'codex', 'model': 'a', 'effort': 'medium'})

    def test_sparse_missing_and_mismatch_not_learned(self) -> None:
        rows = [self.row(i, 'a', 'FAIL') for i in range(10)] + [
            self.row(i + 100, 'b', 'PASS', reported_model='other') for i in range(20)
        ]
        self.assertEqual(self.recommend(rows)['status'], 'no_recommendation')
        self.assertEqual(len(self.recommend(rows)['samples']), 1)
        self.assertEqual(
            history.recommend(rows, 'same', {'provider': 'codex', 'model': None, 'effort': 'medium'})[
                'status'
            ],
            'insufficient',
        )

    def test_strong_evidence_recommends_without_mutating(self) -> None:
        rows = [self.row(i, 'a', 'FAIL') for i in range(15)] + [
            self.row(i + 100, 'b', 'PASS') for i in range(15)
        ]
        rec = self.recommend(rows)
        self.assertEqual(rec['status'], 'recommendation')
        self.assertEqual(rec['suggested']['model'], 'b')
        self.assertIn('unverified', rec['suggested']['identity'])

    def test_no_mixing_risk_repairs_versions_and_duplicates(self) -> None:
        rows = [self.row(i, 'a', 'FAIL') for i in range(15)]
        rows += [self.row(i + 100, 'b', 'PASS', cohort='other') for i in range(15)]
        rows += [self.row(i + 200, 'b', 'PASS', first_attempt=False) for i in range(15)]
        rows += [self.row(i + 300, 'b', 'PASS', cli_version='2') for i in range(15)]
        rows += [self.row(500 + i, 'b', 'PASS', task_key='same-repeat') for i in range(20)]
        self.assertEqual(self.recommend(rows)['status'], 'no_recommendation')

    def test_overlapping_intervals_no_recommendation(self) -> None:
        rows = [self.row(i, 'a', 'PASS' if i < 8 else 'FAIL') for i in range(10)] + [
            self.row(i + 100, 'b', 'PASS' if i < 9 else 'FAIL') for i in range(10)
        ]
        self.assertEqual(self.recommend(rows)['status'], 'no_recommendation')


class HistoryIntegrationTests(WorkspaceFixture):
    def test_history_evidence_and_idempotent_index(self) -> None:
        self.call('on')
        self.call('role', 'implementer', '--model', 'model-a', '--effort', 'medium')
        self.call('role', 'reviewer', '--provider', 'antigravity')
        self.start(mode='repair')
        rows = json.loads(self.call('history', '--details').stdout)
        self.assertEqual(rows, json.loads(self.call('history', '--details').stdout))
        attempts = [r for r in rows if r['role'] == 'implementer']
        self.assertEqual([r['outcome'] for r in attempts], ['FAIL', 'PASS'])
        self.assertEqual([r['first_attempt'] for r in attempts], [True, False])
        self.assertTrue((self.state / 'history.sqlite3').exists())
        self.assertTrue(all(r['reported_model'] is None for r in attempts))
        reviewer_rows = [r for r in rows if r['role'] == 'reviewer']
        self.assertEqual(reviewer_rows[0]['usage']['thinking_tokens'], 7)
        self.assertEqual(self.last()[1]['status'], 'DONE')

    def test_learning_off_retains_only_telemetry(self) -> None:
        self.call('on')
        self.call('learning', 'off')
        self.start()
        _, state = self.last()
        self.assertNotIn('learning_attempts', state)
        self.assertNotIn('historical_recommendation', state['route'])
        self.assertTrue(
            all(row['outcome'] is None for row in json.loads(self.call('history', '--details').stdout))
        )
