"""Tests for project-local named presets and one-shot --preset / --mode run overrides."""
from __future__ import annotations

import json
import sys
from typing import Any

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture

CUSTOM_CLAUDE_SOURCE = '''from __future__ import annotations
import json, shutil, subprocess
from pathlib import Path
import local_state
from providers import ProviderInvocation, ProviderResult

class ClaudeAdapter:
    name = 'claude'
    executable = 'codex'
    supported_efforts = frozenset({'low', 'medium', 'high'})

    def check_cli(self) -> str:
        if not shutil.which(self.executable):
            raise local_state.Block('claude missing')
        return 'claude-fake 1.0'

    def build_invocation(self, *, role, writable, model, effort, prompt, answer_path):
        cmd = [
            self.executable, 'exec', '--json',
            '--sandbox', 'workspace-write' if writable else 'read-only',
            '--output-last-message', str(answer_path),
        ]
        if model:
            cmd.extend(['--model', model])
        if effort:
            cmd.extend(['--config', 'model_reasoning_effort=' + json.dumps(effort)])
        cmd.append('-')
        return ProviderInvocation(argv=cmd, stdin=prompt, logged_argv=list(cmd))

    def parse_response(self, log_dir: Path) -> ProviderResult:
        raw = local_state.read_file(log_dir / 'stdout', 1024 * 1024).decode('utf-8', errors='replace')
        events = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not any(item.get('type') == 'turn.completed' for item in events):
            raise local_state.Block('claude failed')
        return ProviderResult(reported_model=None, usage=None)

    def review_prompt_addendum(self, *, tests_verified_count):
        return ''

def get_adapter():
    return ClaudeAdapter()
'''


def _swapped_preset() -> dict[str, Any]:
    return {
        'description': 'Antigravity implementer + Codex reviewer',
        'roles': {
            'architect': {
                'provider': 'antigravity',
                'base': {'model': 'neon-arch', 'effort': None},
                'tiers': {
                    'economy': {'model': 'neon-low', 'effort': None},
                    'balanced': {'model': 'neon-arch', 'effort': None},
                    'quality': {'model': 'neon-high', 'effort': None},
                },
            },
            'implementer': {
                'provider': 'antigravity',
                'base': {'model': 'neon-impl', 'effort': None},
                'tiers': {
                    'economy': {'model': 'neon-low', 'effort': None},
                    'balanced': {'model': 'neon-impl', 'effort': None},
                    'quality': {'model': 'neon-high', 'effort': None},
                },
            },
            'test-strategist': {
                'provider': 'antigravity',
                'base': {'model': 'neon-ts', 'effort': None},
                'tiers': {
                    'economy': {'model': 'neon-low', 'effort': None},
                    'balanced': {'model': 'neon-ts', 'effort': None},
                    'quality': {'model': 'neon-high', 'effort': None},
                },
            },
            'reviewer': {
                'provider': 'codex',
                'base': {'model': 'sol-rev', 'effort': 'medium'},
                'tiers': {
                    'economy': {'model': 'sol-rev', 'effort': 'low'},
                    'balanced': {'model': 'sol-rev', 'effort': 'medium'},
                    'quality': {'model': 'sol-rev', 'effort': 'xhigh'},
                },
            },
            'documentation': {
                'provider': 'codex',
                'base': {'model': 'sol-doc', 'effort': 'low'},
                'tiers': {
                    'economy': {'model': 'sol-doc', 'effort': 'low'},
                    'balanced': {'model': 'sol-doc', 'effort': 'medium'},
                    'quality': {'model': 'sol-doc', 'effort': 'high'},
                },
            },
            'mr-reviewer': {
                'provider': 'codex',
                'base': {'model': 'sol-mr', 'effort': 'high'},
                'tiers': {
                    'economy': {'model': 'sol-mr', 'effort': 'medium'},
                    'balanced': {'model': 'sol-mr', 'effort': 'high'},
                    'quality': {'model': 'sol-mr', 'effort': 'xhigh'},
                },
            },
        },
    }


class PresetTests(WorkspaceFixture):
    def test_preset_list_show_save_delete_and_read_only_guarantees(self) -> None:
        # Sentinel custom provider must never execute during preset list/show/save/delete.
        marker = self.base / 'sentinel-ran'
        sentinel = self.repo / '.diffpunk/providers/custom/sentinel.py'
        sentinel.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\n'
            'def get_adapter(): raise RuntimeError("must not execute")\n',
            encoding='utf-8',
        )

        # Fresh repo: preset list is empty and does not create .diffpunk/state/.
        self.assertFalse(self.state.exists())
        self.assertEqual(json.loads(self.call('preset', 'list').stdout), [])
        self.assertFalse(self.state.exists())

        # Save current setup as a named preset.
        self.call('preset', 'save', 'primary', '--description', 'Default mixed setup')
        preset_file = self.repo / '.diffpunk/presets/primary.json'
        self.assertTrue(preset_file.is_file())
        self.assertEqual(preset_file.stat().st_mode & 0o777, 0o644)

        # Overwrite refused without --force, succeeds with --force.
        self.call('preset', 'save', 'primary', ok=False)
        self.call('preset', 'save', 'primary', '--description', 'Updated', '--force')

        # List and show reflect saved preset and mark it active.
        listed = json.loads(self.call('preset', 'list').stdout)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['name'], 'primary')
        self.assertEqual(listed[0]['description'], 'Updated')
        self.assertTrue(listed[0]['active'])
        self.assertEqual(listed[0]['providers'], ['antigravity', 'codex'])

        shown = json.loads(self.call('preset', 'show', 'primary').stdout)
        self.assertEqual(shown['description'], 'Updated')
        self.assertEqual(shown['roles']['implementer']['provider'], 'codex')

        # Invalid names and symlinks fail closed.
        self.call('preset', 'show', '../escape', ok=False)
        self.call('preset', 'save', 'BadName', ok=False)
        link_preset = self.repo / '.diffpunk/presets/linked.json'
        link_preset.symlink_to(preset_file)
        self.call('preset', 'show', 'linked', ok=False)
        self.call('preset', 'use', 'linked', ok=False)
        link_preset.unlink()

        # Delete removes the file cleanly.
        self.call('preset', 'delete', 'primary')
        self.assertFalse(preset_file.exists())
        self.assertEqual(json.loads(self.call('preset', 'list').stdout), [])
        self.assertFalse(marker.exists())

    def test_preset_use_dry_run_apply_external_file_and_profile_derivation(self) -> None:
        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        (presets_dir / 'agy-impl.json').write_text(
            json.dumps(_swapped_preset(), indent=2),
            encoding='utf-8',
        )

        # Dry run on fresh repo leaves config untouched and does not create state/.
        self.assertFalse(self.state.exists())
        before = self.config.read_bytes()
        preview = self.call('preset', 'use', 'agy-impl')
        self.assertIn('Dry run', preview.stdout)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse(self.state.exists())

        # Enable + auto mode before applying preset; preset must preserve policy fields.
        self.call('on')
        self.call('automation', 'auto')
        self.call('mode', 'balanced')

        # Apply swapped preset: auto-derives profile='mixed' and swapped routing.pair.
        self.call('preset', 'use', 'agy-impl', '--apply')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['profile'], 'mixed')
        self.assertEqual(cfg['routing']['pair'], {'implementer': 'antigravity', 'reviewer': 'codex'})
        self.assertEqual(cfg['roles']['implementer']['provider'], 'antigravity')
        self.assertEqual(cfg['roles']['implementer']['model'], 'neon-impl')
        self.assertEqual(cfg['roles']['reviewer']['provider'], 'codex')
        self.assertEqual(cfg['roles']['reviewer']['model'], 'sol-rev')
        self.assertEqual(cfg['routing']['tiers']['quality']['reviewer']['effort'], 'xhigh')
        # Project policy & routing.mode preserved.
        self.assertTrue(cfg['enabled'])
        self.assertEqual(cfg['automation'], 'auto')
        self.assertEqual(cfg['routing']['mode'], 'balanced')
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)

        # External --file works (and rejects unrecognized effort only with warning).
        ext_file = self.base / 'codex-only-future.json'
        ext_file.write_text(
            json.dumps({
                'roles': {
                    role: {'provider': 'codex', 'base': {'model': 'sol-all', 'effort': 'future-x'}}
                    for role in (
                        'architect',
                        'implementer',
                        'test-strategist',
                        'reviewer',
                        'documentation',
                        'mr-reviewer',
                    )
                }
            }),
            encoding='utf-8',
        )
        applied_ext = self.call('preset', 'use', '--file', str(ext_file), '--apply')
        self.assertIn("WARNING: Unrecognized effort 'future-x'", applied_ext.stderr)
        cfg_single = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg_single['profile'], 'codex-only')
        self.assertNotIn('pair', cfg_single['routing'])

        # 3-provider preset auto-derives profile='custom' with no pair.
        (self.repo / '.diffpunk/providers/custom/claude.py').write_text(
            CUSTOM_CLAUDE_SOURCE,
            encoding='utf-8',
        )
        three_way = presets_dir / 'three-way.json'
        three_way.write_text(
            json.dumps({
                'roles': {
                    'architect': {'provider': 'claude', 'base': {'model': 'opus', 'effort': 'high'}},
                    'implementer': {'provider': 'codex', 'base': {'model': 'sol', 'effort': 'medium'}},
                    'test-strategist': {'provider': 'codex', 'base': {'model': 'sol', 'effort': 'medium'}},
                    'reviewer': {'provider': 'antigravity', 'base': {'model': 'neon', 'effort': None}},
                    'documentation': {'provider': 'antigravity', 'base': {'model': 'neon', 'effort': None}},
                    'mr-reviewer': {'provider': 'antigravity', 'base': {'model': 'neon', 'effort': None}},
                }
            }),
            encoding='utf-8',
        )
        self.call('preset', 'use', 'three-way', '--apply')
        cfg_three = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg_three['profile'], 'custom')
        self.assertNotIn('pair', cfg_three['routing'])
        self.assertEqual(cfg_three['roles']['architect']['provider'], 'claude')

        # Normal resumable run blocks preset use --apply.
        self.call('automation', 'manual')
        self.start(extra=('--interactive', 'codex'))
        self.call('preset', 'use', 'agy-impl', '--apply', ok=False)

    def test_one_shot_preset_and_mode_overrides_on_plan_start_and_resume(self) -> None:
        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        (presets_dir / 'agy-impl.json').write_text(
            json.dumps(_swapped_preset(), indent=2),
            encoding='utf-8',
        )

        # plan --preset --mode does not mutate config.json and does not create state/.
        self.assertFalse(self.state.exists())
        before_cfg = self.config.read_bytes()
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Implement parity',
                '--scope',
                'parity.py',
                '--scope',
                'test_parity.py',
                '--write',
                'parity.py',
                '--preset',
                'agy-impl',
                '--mode',
                'quality',
                '--interactive',
                'antigravity',
            ).stdout
        )
        self.assertEqual(plan['tier'], 'quality')
        self.assertEqual(plan['overrides'], {'preset': 'agy-impl', 'mode': 'quality'})
        self.assertEqual(plan['settings']['architect']['provider'], 'antigravity')
        self.assertEqual(plan['settings']['architect']['model'], 'neon-high')
        self.assertEqual(plan['settings']['reviewer']['provider'], 'codex')
        self.assertEqual(plan['settings']['reviewer']['model'], 'sol-rev')
        self.assertEqual(plan['settings']['reviewer']['effort'], 'xhigh')
        self.assertEqual(self.config.read_bytes(), before_cfg)
        self.assertFalse(self.state.exists())

        # Security invariant: --mode economy can never downgrade a security-sensitive task.
        sec_plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Update authentication credential validation in parity.py',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--mode',
                'economy',
            ).stdout
        )
        self.assertEqual(sec_plan['tier'], 'quality')

        # Mutual exclusion: --preset and --preset-file together fail.
        ext_path = self.base / 'ext-swapped.json'
        ext_path.write_text(json.dumps(_swapped_preset()), encoding='utf-8')
        self.call(
            'plan',
            '--task',
            'Implement parity',
            '--scope',
            'parity.py',
            '--write',
            'parity.py',
            '--preset',
            'agy-impl',
            '--preset-file',
            str(ext_path),
            ok=False,
        )

        # One-shot start with --preset + --mode + --interactive antigravity:
        # leaves config.json unchanged AND allows config.json changes without breaking submit!
        self.call('on')
        self.start(extra=('--preset', 'agy-impl', '--mode', 'classic', '--interactive', 'antigravity'))
        run, state = self.last()
        self.assertEqual(state['status'], 'WAITING_IMPLEMENTER')
        self.assertEqual(state['run_overrides'], {'preset': 'agy-impl', 'mode': 'classic'})
        self.assertEqual(state['route']['settings']['reviewer']['provider'], 'codex')
        self.assertEqual(state['route']['settings']['reviewer']['model'], 'sol-rev')
        # config.json still has original codex implementer + adaptive mode.
        cur_cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cur_cfg['roles']['implementer']['provider'], 'codex')
        self.assertEqual(cur_cfg['routing']['mode'], 'adaptive')

        # Changing config.json while an overridden run is waiting is allowed and does not break submit.
        self.call('preset', 'use', '--file', str(ext_path), '--apply')
        (run / state['handoff']['dir'] / 'parity.py').write_text(
            'def is_even(n):\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        self.call('submit', run.name, *CONSENT_ALL)
        after_submit = json.loads((run / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(after_submit['status'], 'DONE')
        # Verify reviewer actually ran codex with preset's sol-rev model.
        rev_log = next((run / 'logs').glob('*-reviewer/command.json'))
        rev_argv = json.loads(rev_log.read_text(encoding='utf-8'))['argv']
        self.assertEqual(rev_argv[0], 'codex')
        self.assertIn('sol-rev', rev_argv)
        self.call('apply', run.name, '--confirm')
        self.assertEqual(
            json.loads((run / 'state.json').read_text(encoding='utf-8'))['status'],
            'APPLIED',
        )

    def test_effort_only_preset_in_custom_profile_preserves_custom_and_reviewer(self) -> None:
        # Entering custom profile while keeping 3+3 providers must not silently flip back to mixed.
        self.call('role', 'reviewer', '--provider', 'antigravity', '--model', 'pinned-rev')
        cfg_before = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg_before['profile'], 'custom')

        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        (presets_dir / 'arch-effort.json').write_text(
            json.dumps({'roles': {'architect': {'base': {'effort': 'high'}}}}),
            encoding='utf-8',
        )
        self.call('preset', 'use', 'arch-effort', '--apply')
        cfg_after = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg_after['profile'], 'custom')
        self.assertEqual(cfg_after['roles']['architect']['effort'], 'high')
        self.assertEqual(cfg_after['roles']['reviewer']['model'], 'pinned-rev')

        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Implement parity',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--interactive',
                'antigravity',
            ).stdout
        )
        self.assertEqual(plan['settings']['reviewer']['provider'], 'antigravity')
        self.assertEqual(plan['settings']['reviewer']['model'], 'pinned-rev')

    def test_partial_economy_only_preset_preserves_base_model_and_active_flag(self) -> None:
        self.call('role', 'implementer', '--model', 'base-model')
        self.call('role', 'implementer', '--tier', 'balanced', '--model', 'balanced-model')

        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        (presets_dir / 'econ-only.json').write_text(
            json.dumps({
                'roles': {
                    'implementer': {
                        'tiers': {'economy': {'model': 'econ-model', 'effort': 'low'}}
                    }
                }
            }),
            encoding='utf-8',
        )
        self.call('preset', 'use', 'econ-only', '--apply')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['roles']['implementer']['model'], 'base-model')
        self.assertEqual(cfg['routing']['tiers']['balanced']['implementer']['model'], 'balanced-model')
        self.assertEqual(cfg['routing']['tiers']['economy']['implementer']['model'], 'econ-model')

        listed = {item['name']: item for item in json.loads(self.call('preset', 'list').stdout)}
        self.assertTrue(listed['econ-only']['active'])

    def test_preset_recovers_after_custom_provider_adapter_is_removed(self) -> None:
        claude_path = self.repo / '.diffpunk/providers/custom/claude.py'
        claude_path.write_text(CUSTOM_CLAUDE_SOURCE, encoding='utf-8')
        self.call('role', 'architect', '--provider', 'claude', '--model', 'opus')
        claude_path.unlink()

        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        (presets_dir / 'recover-builtin.json').write_text(
            json.dumps({
                'roles': {
                    'architect': {'provider': 'codex', 'base': {'model': 'sol-arch', 'effort': 'high'}}
                }
            }),
            encoding='utf-8',
        )

        # Both one-shot plan --preset and preset use --apply succeed after adapter removal.
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Implement parity',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--preset',
                'recover-builtin',
                '--mode',
                'quality',
            ).stdout
        )
        self.assertEqual(plan['settings']['architect']['provider'], 'codex')
        self.assertEqual(plan['settings']['architect']['model'], 'sol-arch')

        self.call('preset', 'use', 'recover-builtin', '--apply')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['roles']['architect']['provider'], 'codex')
        self.assertEqual(cfg['roles']['architect']['model'], 'sol-arch')

    def test_pending_auto_done_run_is_protected_and_can_resume_apply(self) -> None:
        self.call('on')
        self.call('automation', 'auto')
        # Run a manual-paused auto-origin task that reaches DONE before apply:
        # simulate an approved auto run interrupted right before automatic_apply.
        self.start(extra=('--interactive', 'codex'))
        run, state = self.last()
        (run / state['handoff']['dir'] / 'parity.py').write_text(
            'def is_even(n):\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        # Switch automation off briefly so submit finishes at DONE without applying, then restore auto.
        self.call('automation', 'manual')
        self.call('submit', run.name, *CONSENT_ALL)
        self.call('automation', 'auto')
        done_state = json.loads((run / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(done_state['status'], 'DONE')
        self.assertEqual(done_state['phase'], 'DONE')
        self.assertEqual(done_state['route']['automation'], 'auto')

        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        (presets_dir / 'agy-impl.json').write_text(
            json.dumps(_swapped_preset(), indent=2),
            encoding='utf-8',
        )

        # preset use --apply protects pending DONE auto-apply runs.
        blocked = self.call('preset', 'use', 'agy-impl', '--apply', ok=False)
        self.assertIn(run.name, blocked.stderr)

        # Even if config changes independently (e.g. via role), resume still completes automatic_apply.
        self.call('role', 'architect', '--effort', 'high')
        self.call('resume', run.name, '--allow-tests')
        final_state = json.loads((run / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(final_state['status'], 'APPLIED')

    def test_effort_only_preset_loads_custom_provider_retained_in_routing_pair(self) -> None:
        (self.repo / '.diffpunk/providers/custom/claude.py').write_text(
            CUSTOM_CLAUDE_SOURCE,
            encoding='utf-8',
        )
        self.call('profile', 'pair', 'codex', 'claude')
        for role in ('reviewer', 'documentation', 'mr-reviewer'):
            self.call('role', role, '--provider', 'antigravity')
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['profile'], 'custom')
        self.assertEqual(cfg['routing']['pair'], {'implementer': 'codex', 'reviewer': 'claude'})

        presets_dir = self.repo / '.diffpunk/presets'
        presets_dir.mkdir(exist_ok=True)
        effort_preset = presets_dir / 'effort-tweak.json'
        effort_preset.write_text(
            json.dumps({'roles': {'architect': {'base': {'effort': 'high'}}}}),
            encoding='utf-8',
        )

        # plan --preset, preset use --apply, and tools/apply_preset.py must all succeed.
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Implement parity',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--preset',
                'effort-tweak',
                '--mode',
                'classic',
            ).stdout
        )
        self.assertEqual(plan['settings']['architect']['effort'], 'high')

        self.call('preset', 'use', 'effort-tweak', '--apply')
        self.assertEqual(
            json.loads(self.config.read_text(encoding='utf-8'))['roles']['architect']['effort'],
            'high',
        )

        ext_tweak = self.base / 'ext-effort-tweak.json'
        ext_tweak.write_text(
            json.dumps({'roles': {'architect': {'base': {'effort': 'low'}}}}),
            encoding='utf-8',
        )
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(ext_tweak),
            '--apply',
        )
        self.assertEqual(
            json.loads(self.config.read_text(encoding='utf-8'))['roles']['architect']['effort'],
            'low',
        )
