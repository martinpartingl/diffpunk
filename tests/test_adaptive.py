"""Unit and integration tests for adaptive routing, tiers, and interactive mode."""
from __future__ import annotations

import json
import sys
import unittest
from typing import Any

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture

sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
import router  # noqa: E402

LOW = {'task_type': 'test', 'complexity': 'low', 'risk': 'low', 'confidence': 'high'}


class RouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg: dict[str, Any] = json.loads(
            (ROOT / 'payload/.diffpunk/config.json').read_text(encoding='utf-8')
        )
        router.validate_routing(self.cfg)

    def route(
        self,
        task: str = 'Add unit test',
        writes: tuple[str, ...] | list[str] = ('src/lib.rs',),
        files: tuple[str, ...] | list[str] = ('Cargo.toml', 'src/lib.rs'),
        **kw: Any,
    ) -> dict[str, Any]:
        return router.route(self.cfg, task, writes, files, **kw)

    def test_low_and_unknown(self) -> None:
        low = self.route(raw=LOW)
        self.assertEqual(low['tier'], 'economy')
        self.assertEqual(low['active_roles'], ['implementer', 'reviewer'])
        self.assertEqual(low['settings']['implementer']['effort'], 'low')
        self.assertEqual(self.route()['tier'], 'balanced')

    def test_risk_cannot_downgrade(self) -> None:
        self.cfg['routing']['mode'] = 'economy'
        plan = self.route(
            writes=['src-tauri/capabilities/default.json'],
            files=['src-tauri/tauri.conf.json'],
            raw=LOW,
        )
        self.assertEqual(plan['tier'], 'quality')
        self.assertTrue(plan['security'])
        self.assertIn('architect', plan['active_roles'])
        self.assertIn('test-strategist', plan['active_roles'])
        self.assertIn('tauri', plan['stacks'])

    def test_rust_concurrency(self) -> None:
        self.assertEqual(self.route(task='Refactor Rust async ownership', raw=LOW)['tier'], 'quality')

    def test_ui_route_and_local_design_ref(self) -> None:
        plan = self.route(
            writes=['src/App.tsx'],
            files=['src/App.tsx', 'src-tauri/Cargo.toml'],
            raw=LOW,
        )
        self.assertEqual(plan['tier'], 'balanced')
        self.assertTrue(plan['ui'])
        self.assertIn('frontend', plan['stacks'])

        ref_plan = self.route(raw=LOW, refs=['docs/design.png'])
        self.assertTrue(ref_plan['ui'])
        self.assertEqual(ref_plan['tier'], 'balanced')
        self.assertEqual(ref_plan['design_refs'], ['docs/design.png'])

    def test_docs_interactive_zero_calls(self) -> None:
        plan = self.route(
            task='Fix typo',
            writes=['README.md'],
            files=['README.md'],
            raw={**LOW, 'task_type': 'docs'},
            interactive='codex',
        )
        self.assertEqual(plan['active_roles'], ['implementer'])
        self.assertEqual(plan['estimated_initial_calls'], 0)
        agents_plan = self.route(
            task='Edit AGENTS.md',
            writes=['AGENTS.md'],
            files=['AGENTS.md'],
            raw={**LOW, 'task_type': 'docs'},
        )
        self.assertIn('reviewer', agents_plan['active_roles'])

    def test_tier_pin_and_escalation(self) -> None:
        self.cfg['routing']['tiers']['balanced']['implementer']['model'] = 'stronger'
        self.cfg['routing']['tiers']['economy']['implementer']['model'] = None
        plan = self.route(raw=LOW)
        new_tier, setting = router.escalation(self.cfg, plan, 'economy')
        self.assertEqual(new_tier, 'balanced')
        self.assertEqual(setting['model'], 'stronger')
        self.assertEqual(setting['provider'], plan['settings']['implementer']['provider'])

    def test_invalid_classification(self) -> None:
        with self.assertRaises(ValueError):
            self.route(raw={'risk': 'none'})

    def test_reverse_interactive(self) -> None:
        plan = self.route(raw=LOW, interactive='antigravity')
        self.assertEqual(plan['settings']['reviewer']['provider'], 'codex')
        self.assertEqual(plan['estimated_initial_calls'], 1)

    def test_reverse_interactive_falls_back_to_role_pair_when_routing_pair_absent(self) -> None:
        self.cfg['routing'].pop('pair', None)
        self.cfg['profile'] = 'mixed'
        self.cfg['roles']['implementer']['provider'] = 'codex'
        self.cfg['roles']['reviewer']['provider'] = 'claude'
        for tier_entries in self.cfg['routing']['tiers'].values():
            tier_entries.pop('implementer', None)
            tier_entries.pop('reviewer', None)

        swapped = self.route(raw=LOW, interactive='claude')
        self.assertEqual(swapped['settings']['implementer']['provider'], 'claude')
        self.assertEqual(swapped['settings']['reviewer']['provider'], 'codex')

        unrelated = self.route(raw=LOW, interactive='antigravity')
        self.assertEqual(unrelated['settings']['implementer']['provider'], 'antigravity')
        self.assertEqual(unrelated['settings']['reviewer']['provider'], 'claude')


class AdaptiveIntegration(WorkspaceFixture):
    def test_plan_no_model(self) -> None:
        result = self.call(
            'plan',
            '--task',
            'Implement parity',
            '--scope',
            'parity.py',
            '--write',
            'parity.py',
            '--classification',
            json.dumps(LOW),
        )
        plan = json.loads(result.stdout)
        self.assertEqual(plan['estimated_initial_calls'], 2)
        self.assertFalse(self.state.exists())

    def test_adaptive_repair_and_budget(self) -> None:
        self.call('on')
        self.call('role', 'implementer', '--tier', 'balanced', '--model', 'stronger')
        self.start(mode='repair', extra=('--classification', json.dumps(LOW)))
        _, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['ai_calls'], 3)
        self.assertEqual(state['escalations'][0]['to']['model'], 'stronger')
        self.assertEqual(state['escalations'][0]['to_tier'], 'balanced')
        self.assertEqual(state['route']['settings']['reviewer']['effort'], 'low')

    def test_budget_blocks_before_run(self) -> None:
        self.call('on')
        self.call('budget', '1')
        self.start(ok=False)
        self.assertFalse(any(x.is_dir() for x in self.state.iterdir()))

    def test_interactive_submit(self) -> None:
        self.call('on')
        self.start(extra=('--interactive', 'codex', '--classification', json.dumps(LOW)))
        run, state = self.last()
        self.assertEqual(state['status'], 'WAITING_IMPLEMENTER')
        self.assertEqual(state['ai_calls'], 0)
        work = run / state['handoff']['dir']
        (work / 'parity.py').write_text('def is_even(n):\n    return n % 2 == 0\n', encoding='utf-8')
        self.call('submit', run.name, *CONSENT_ALL)
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['ai_calls'], 1)
        self.call('apply', run.name, '--confirm')
        self.assertIn('n % 2', (self.repo / 'parity.py').read_text(encoding='utf-8'))

    def test_default_clears_tier(self) -> None:
        self.call('role', 'reviewer', '--effort', 'default')
        self.call('role', 'reviewer', '--model', 'default')
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Implement parity',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
            ).stdout
        )
        self.assertIsNone(plan['settings']['reviewer']['effort'])
        self.assertIsNone(plan['settings']['reviewer']['model'])

    def test_multiple_tests(self) -> None:
        self.call('on')
        self.start(extra=('--test', json.dumps([sys.executable, '-c', 'assert True'])))
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(len(list((run / 'logs').glob('*-test'))), 2)

    def test_docs_zero_actual_provider_calls(self) -> None:
        self.write('README.md', 'teh project\n')
        self.commit_files('README.md')
        self.call('on')
        self.call(
            'start',
            '--task',
            'Fix typo',
            '--scope',
            'README.md',
            '--write',
            'README.md',
            '--classification',
            json.dumps({**LOW, 'task_type': 'docs'}),
            '--interactive',
            'codex',
            '--test',
            json.dumps([
                sys.executable,
                '-c',
                'from pathlib import Path; assert Path("README.md").read_text()=="the project\\n"',
            ]),
            *CONSENT_ALL,
        )
        run, state = self.last()
        (run / state['handoff']['dir'] / 'README.md').write_text('the project\n', encoding='utf-8')
        self.call('submit', run.name, *CONSENT_ALL)
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['ai_calls'], 0)
        self.assertFalse(any((run / 'logs').glob('*/response-meta.json')))
        self.call('apply', run.name, '--confirm')
        self.assertEqual((self.repo / 'README.md').read_text(encoding='utf-8'), 'the project\n')

    def test_new_sensitive_code_requires_replan(self) -> None:
        self.write('lib.rs', 'pub fn x() {}\n')
        self.commit_files('lib.rs')
        self.call('on')
        self.call(
            'start',
            '--task',
            'Update function',
            '--scope',
            'lib.rs',
            '--write',
            'lib.rs',
            '--classification',
            json.dumps(LOW),
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        (run / state['handoff']['dir'] / 'lib.rs').write_text(
            'pub fn x() { unsafe { } }\n',
            encoding='utf-8',
        )
        res = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', res.stderr)
        self.assertEqual((self.repo / 'lib.rs').read_text(encoding='utf-8'), 'pub fn x() {}\n')
