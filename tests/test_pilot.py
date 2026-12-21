"""Core end-to-end controller workflow, consent, repair, and safety tests."""
from __future__ import annotations

import json
import sys
import unittest

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture


class Pilot(WorkspaceFixture):
    def test_off_and_consent(self) -> None:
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
        self.assertFalse(any(x.is_dir() for x in self.state.iterdir()))

    def test_default_three_provider_apply_preserves_unrelated(self) -> None:
        self.call('on')
        (self.repo / 'unrelated.txt').write_text('user edit', encoding='utf-8')
        self.start(extra=('--test-strategy', '--mr-review'))
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertIn('NotImplementedError', (self.repo / 'parity.py').read_text(encoding='utf-8'))
        self.assertTrue((run / 'change.patch').exists())
        logs = [json.loads(p.read_text(encoding='utf-8')) for p in (run / 'logs').glob('*/request.json')]
        self.assertEqual(
            {entry['provider'] for entry in logs if 'provider' in entry},
            {'codex', 'antigravity', 'claude'},
        )
        self.call('apply', run.name, ok=False)
        self.call('apply', run.name, '--confirm')
        self.assertIn('n % 2', (self.repo / 'parity.py').read_text(encoding='utf-8'))
        self.assertEqual((self.repo / 'unrelated.txt').read_text(encoding='utf-8'), 'user edit')
        self.assertEqual(self.last()[1]['status'], 'APPLIED')

    def test_provider_config(self) -> None:
        self.call('profile', 'antigravity-only')
        self.call('role', 'reviewer', '--model', 'gemini-test', '--effort', 'max')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['roles']['reviewer']['model'], 'gemini-test')
        self.call('role', 'reviewer', '--model', 'default', '--effort', 'default')
        self.assertIsNone(json.loads(self.config.read_text(encoding='utf-8'))['roles']['reviewer']['model'])
        self.call('profile', 'codex-only')
        self.call('role', 'reviewer', '--effort', 'bad effort', ok=False)
        warned = self.call('role', 'reviewer', '--effort', 'future-effort')
        self.assertIn('WARNING:', warned.stderr)
        self.call('role', 'reviewer', '--effort', 'default')
        self.call('on')
        self.start()
        self.assertEqual(self.last()[1]['status'], 'DONE')

    def test_profile_commands_reset_all_role_pins_and_restore_tier_efforts(self) -> None:
        self.call('on')
        self.call('mode', 'quality')
        before = self.config.read_bytes()
        cases = (
            (('single', 'codex'), 'codex-only', 'codex', 'codex'),
            (('single', 'claude'), 'claude-only', 'claude', 'claude'),
            (('antigravity-only',), 'antigravity-only', 'antigravity', 'antigravity'),
            (('mixed',), 'mixed', 'codex', 'antigravity'),
            (('pair', 'antigravity', 'claude'), 'mixed', 'antigravity', 'claude'),
        )
        for args, profile, implementer, reviewer in cases:
            with self.subTest(profile=args):
                self.config.write_bytes(before)
                self.call('profile', *args)
                cfg = json.loads(self.config.read_text(encoding='utf-8'))
                self.assertEqual(cfg['profile'], profile)
                self.assertTrue(cfg['enabled'])
                self.assertEqual(cfg['routing']['mode'], 'quality')
                for role, setting in cfg['roles'].items():
                    expected = (
                        implementer if role in ('architect', 'implementer', 'test-strategist')
                        else reviewer
                    )
                    self.assertEqual(setting, {'provider': expected, 'model': None, 'effort': None})
                self.assertEqual(cfg['routing']['tiers'], {
                    tier: {role: {'effort': effort} for role in cfg['roles']}
                    for tier, effort in (('economy', 'low'), ('balanced', 'medium'), ('quality', 'high'))
                })
                if profile == 'mixed':
                    self.assertEqual(cfg['routing']['pair'], {
                        'implementer': implementer, 'reviewer': reviewer,
                    })
                else:
                    self.assertNotIn('pair', cfg['routing'])
                doctor_lines = self.call('doctor').stdout.splitlines()
                checked = {line.split()[0] for line in doctor_lines if 'fake 1.0' in line}
                self.assertEqual(checked, {implementer, reviewer})

        # Selecting the same profile again also resets explicit pins.
        expected_cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.call('role', 'implementer', '--model', 'pinned-model', '--effort', 'high')
        self.call('profile', 'pair', 'antigravity', 'claude')
        self.assertEqual(json.loads(self.config.read_text(encoding='utf-8')), expected_cfg)

    def test_reverse_mixed_with_model_flags(self) -> None:
        self.call(
            'role',
            'implementer',
            '--provider',
            'antigravity',
            '--model',
            'gemini-test',
            '--effort',
            'high',
        )
        self.call(
            'role',
            'reviewer',
            '--provider',
            'codex',
            '--model',
            'gpt-test',
            '--effort',
            'medium',
        )
        self.call('on')
        self.start()
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        for path in (run / 'logs').glob('*/request.json'):
            request = json.loads(path.read_text(encoding='utf-8'))
            role = request.get('role')
            if role not in ('implementer', 'reviewer'):
                continue
            argv = json.loads((path.parent / 'command.json').read_text(encoding='utf-8'))['argv']
            if role == 'implementer':
                self.assertEqual(argv[0], 'agy')
                self.assertIn('--mode=accept-edits', argv)
                self.assertEqual(argv[argv.index('--model') + 1], 'gemini-test')
                self.assertEqual(argv[argv.index('--effort') + 1], 'high')
            else:
                self.assertEqual(argv[0], 'codex')
                self.assertIn('read-only', argv)
                self.assertEqual(argv[argv.index('--model') + 1], 'gpt-test')
                self.assertIn('model_reasoning_effort="medium"', argv)

    def test_repair(self) -> None:
        self.call('on')
        self.start(mode='repair')
        self.assertEqual(self.last()[1]['repairs'], 1)

    def test_repair_cap(self) -> None:
        self.call('on')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        cfg['max_repairs'] = 1
        self.config.write_text(json.dumps(cfg), encoding='utf-8')
        self.start(mode='badtest', ok=False)
        self.assertEqual(self.last()[1]['repairs'], 1)
        self.assertEqual(self.last()[1]['status'], 'BLOCKED')

    def test_readonly_changes_block(self) -> None:
        self.call('on')
        self.start(mode='editreview', ok=False)
        self.assertIn('Read-only role changed', self.last()[1]['error'])

    def test_scope_violation(self) -> None:
        self.call('on')
        self.start(mode='outscope', ok=False)
        self.assertIn('exceeded writable paths', self.last()[1]['error'])

    def test_exit_and_resume(self) -> None:
        self.call('on')
        self.start(mode='exit', ok=False)
        run, state = self.last()
        self.assertEqual(state['phase'], 'REVIEW')
        self.call('resume', run.name, *CONSENT_ALL)
        self.assertEqual(self.last()[1]['status'], 'DONE')

    def test_permission_denial_and_invalid_verdict(self) -> None:
        self.call('on')
        self.call('role', 'reviewer', '--provider', 'antigravity')
        self.start(mode='deny', ok=False)
        run, state = self.last()
        self.assertIn('permission denial', state['error'])
        self.call('resume', run.name, *CONSENT_ALL, mode='invalid', ok=False)
        self.assertIn('strict JSON', self.last()[1]['error'])

    def test_stale_source(self) -> None:
        self.call('on')
        self.start()
        run, _ = self.last()
        (self.repo / 'parity.py').write_text('user edit', encoding='utf-8')
        self.call('apply', run.name, '--confirm', ok=False)
        self.assertEqual((self.repo / 'parity.py').read_text(encoding='utf-8'), 'user edit')

    def test_tampered_patch(self) -> None:
        self.call('on')
        self.start()
        run, _ = self.last()
        (run / 'change.patch').write_text('tampered', encoding='utf-8')
        self.call('apply', run.name, '--confirm', ok=False)

    def test_install_collision_and_dry_run(self) -> None:
        self.run_cmd(sys.executable, str(ROOT / 'install.py'), str(self.repo))
        self.ctl.write_text('user modified', encoding='utf-8')
        self.run_cmd(sys.executable, str(ROOT / 'install.py'), str(self.repo), '--install', ok=False)
        self.assertEqual(self.ctl.read_text(encoding='utf-8'), 'user modified')

    def test_sensitive_scope(self) -> None:
        self.call('on')
        self.call(
            'start',
            '--task',
            'x',
            '--scope',
            '.env',
            '--write',
            '.env',
            '--test',
            '["true"]',
            *CONSENT_ALL,
            ok=False,
        )


if __name__ == '__main__':
    unittest.main()
