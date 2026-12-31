"""Tests for release builder, smoke repo generator, and preset applier tools."""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture


class ToolsTests(WorkspaceFixture):
    def test_build_release_creates_valid_deterministic_zip(self) -> None:
        out_one = self.base / 'release-1.zip'
        out_two = self.base / 'release-2.zip'
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/build_release.py'),
            '--output',
            str(out_one),
            cwd=ROOT,
        )
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/build_release.py'),
            '--output',
            str(out_two),
            cwd=ROOT,
        )
        self.assertEqual(out_one.read_bytes(), out_two.read_bytes())
        version = self.call('--version').stdout.strip()
        prefix = f'diffpunk-{version}'
        with zipfile.ZipFile(out_one) as archive:
            self.assertIsNone(archive.testzip())
            names = set(archive.namelist())
            self.assertIn(f'{prefix}/LICENSE', names)
            self.assertIn(f'{prefix}/CHANGELOG.md', names)
            self.assertIn(f'{prefix}/previous-1.0.0.json', names)
            self.assertIn(f'{prefix}/previous-1.1.0.json', names)
            self.assertIn(f'{prefix}/payload/.diffpunk/LICENSE', names)
            self.assertIn(f'{prefix}/payload/.diffpunk/preset_store.py', names)
            self.assertIn(f'{prefix}/payload/.diffpunk/presets/README.md', names)
            self.assertIn(f'{prefix}/payload/.diffpunk/providers/claude.py', names)
            self.assertIn(f'{prefix}/docs/configuration.md', names)
            self.assertIn(f'{prefix}/docs/workflow.md', names)
            self.assertIn(f'{prefix}/docs/stacks.md', names)
            self.assertIn(f'{prefix}/docs/providers.md', names)
            self.assertIn(f'{prefix}/docs/security.md', names)
            self.assertIn(f'{prefix}/examples/preset-mixed.json', names)
            self.assertIn(f'{prefix}/examples/preset-mixed-tiered-models.json', names)
            self.assertIn(f'{prefix}/examples/custom-stack-elixir.json', names)
            self.assertIn(f'{prefix}/examples/custom-stack-python-extends.json', names)
            self.assertIn(f'{prefix}/pyproject.toml', names)
            self.assertIn(f'{prefix}/install.py', names)
            self.assertIn(f'{prefix}/tools/apply_preset.py', names)
            self.assertIn(f'{prefix}/tools/export_preset.py', names)
            self.assertIn(f'{prefix}/tools/build_release.py', names)
            self.assertIn(f'{prefix}/payload/.diffpunk/diffpunk.py', names)
            self.assertIn(f'{prefix}/payload/.diffpunk/stacks/builtin/python.json', names)
            self.assertFalse(any('__pycache__' in name for name in names))
            self.assertFalse(any('TEST-RESULTS.txt' in name for name in names))

        # Verify the unpacked ZIP is standalone outside the source checkout.
        unpacked = self.base / 'unpacked'
        with zipfile.ZipFile(out_one) as archive:
            archive.extractall(unpacked)
        dist_root = unpacked / prefix
        smoke_target = self.base / 'standalone-smoke'
        self.run_cmd(
            sys.executable,
            str(dist_root / 'create_smoke.py'),
            str(smoke_target),
            cwd=dist_root,
        )
        preset = self.base / 'standalone-preset.json'
        preset.write_text(
            json.dumps({'roles': {'reviewer': {'tiers': {'quality': {'effort': 'max'}}}}}),
            encoding='utf-8',
        )
        self.run_cmd(
            sys.executable,
            str(dist_root / 'tools/apply_preset.py'),
            str(smoke_target),
            '--preset',
            str(preset),
            cwd=dist_root,
        )
        self.run_cmd(
            sys.executable,
            '-m',
            'unittest',
            'discover',
            '-s',
            'tests',
            '-p',
            'test_upgrade.py',
            cwd=dist_root,
        )

    def test_create_smoke_python_and_rust_ignore_polluted_git_env(self) -> None:
        env = {**self.env, 'GIT_DIR': str(self.base / 'nonexistent-git-dir')}
        for stack in ('python', 'rust-tauri'):
            target = self.base / f'smoke-{stack}'
            res = subprocess.run(
                [sys.executable, str(ROOT / 'create_smoke.py'), str(target), '--stack', stack],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertTrue((target / '.diffpunk/diffpunk.py').is_file())
            self.assertTrue((target / '.diffpunk/LICENSE').is_file())
            self.assertTrue((target / '.agents/skills/diffpunk/SKILL.md').is_file())

    def test_apply_preset_previews_blocks_resumable_and_applies_cleanly(self) -> None:
        preset_path = self.base / 'preset.json'
        preset_path.write_text(
            json.dumps({
                'roles': {
                    'implementer': {
                        'provider': 'codex',
                        'tiers': {
                            'economy': {'model': 'fast-model', 'effort': 'low'},
                            'balanced': {'model': 'mid-model', 'effort': 'medium'},
                            'quality': {'model': 'pro-model', 'effort': 'high'},
                        },
                    }
                }
            }),
            encoding='utf-8',
        )
        # Dry run leaves config unchanged.
        before = self.config.read_bytes()
        preview = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(preset_path),
        )
        self.assertIn('Dry run', preview.stdout)
        self.assertEqual(self.config.read_bytes(), before)

        # Active waiting handoff blocks --apply so resumable task is protected.
        self.call('on')
        self.start(extra=('--interactive', 'codex'))
        run, state = self.last()
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(preset_path),
            '--apply',
            ok=False,
        )

        # Complete and apply the task, then preset applies cleanly with 0o644 mode.
        (run / state['handoff']['dir'] / 'parity.py').write_text(
            'def is_even(n):\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        self.call('submit', run.name, *CONSENT_ALL)
        self.call('apply', run.name, '--confirm')
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(preset_path),
            '--apply',
        )
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['roles']['implementer']['model'], 'mid-model')
        self.assertEqual(cfg['routing']['tiers']['quality']['implementer']['model'], 'pro-model')
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)

    def test_scope_request_allows_new_preset(self) -> None:
        self.call('on')
        self.start(mode='scope-reviewer', ok=False)
        self.assertEqual(self.last()[1]['phase'], 'SCOPE_REQUIRED')
        self.run_cmd(
            sys.executable, str(ROOT / 'tools/apply_preset.py'), str(self.repo),
            '--preset', str(ROOT / 'examples/preset-mixed.json'), '--apply',
        )

    def test_apply_preset_does_not_load_unused_custom_providers(self) -> None:
        marker = self.base / 'preset-sentinel-ran'
        sentinel = self.repo / '.diffpunk/providers/custom/sentinel.py'
        sentinel.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\n'
            'def get_adapter(): raise RuntimeError("must not execute")\n',
            encoding='utf-8',
        )
        preset_path = self.base / 'builtin-preset.json'
        preset_path.write_text(
            json.dumps({'roles': {'implementer': {'provider': 'codex', 'base': {'effort': 'high'}}}}),
            encoding='utf-8',
        )
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(preset_path),
        )
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(preset_path),
            '--apply',
        )
        self.assertFalse(marker.exists())

    def test_shipped_examples_validate_and_apply_cleanly(self) -> None:
        default_cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(ROOT / 'examples/preset-mixed.json'),
            '--apply',
        )
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['roles']['implementer']['model'], 'your-balanced-model')
        self.assertEqual(cfg['routing']['tiers']['quality']['reviewer']['effort'], 'max')

        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(ROOT / 'examples/preset-mixed-tiered-models.json'),
            '--apply',
        )
        cfg2 = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg2, default_cfg)
        self.assertEqual(cfg2['roles']['architect']['model'], 'gpt-6.3-astra')
        self.assertEqual(cfg2['routing']['tiers']['quality']['implementer']['model'], 'gpt-6.3-astra')
        self.assertEqual(cfg2['routing']['tiers']['quality']['mr-reviewer']['model'], 'gemini-4-neon-xhigh')
        self.assertEqual(cfg2['routing']['tiers']['quality']['reviewer'], {
            'model': 'claude-opus-5-6', 'effort': 'high',
        })

        elixir_dst = self.repo / '.diffpunk/stacks/custom/elixir.json'
        elixir_dst.write_bytes((ROOT / 'examples/custom-stack-elixir.json').read_bytes())
        py_dst = self.repo / '.diffpunk/stacks/custom/python.json'
        py_dst.write_bytes((ROOT / 'examples/custom-stack-python-extends.json').read_bytes())
        listed = json.loads(self.call('stacks', '--check').stdout)
        by_id = {item['id']: item for item in listed}
        self.assertIn('elixir', by_id)
        self.assertEqual(by_id['python']['extends'], 'python')
        self.assertEqual(by_id['python']['display_name'], 'Python')
        self.assertIn('.py', by_id['python']['file_suffixes'])

    def test_export_preset_round_trips_and_protects_outputs(self) -> None:
        # Sentinel custom provider must never execute during export.
        marker = self.base / 'export-sentinel-ran'
        sentinel = self.repo / '.diffpunk/providers/custom/sentinel.py'
        sentinel.write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\n'
            'def get_adapter(): raise RuntimeError("must not execute")\n',
            encoding='utf-8',
        )

        # Exporting from a fresh repo never creates state/ and never imports custom providers.
        self.assertFalse(self.state.exists())
        initial_res = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/export_preset.py'),
            str(self.repo),
        )
        self.assertFalse(self.state.exists())
        self.assertFalse(marker.exists())
        self.assertIn('implementer', json.loads(initial_res.stdout)['roles'])

        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(ROOT / 'examples/preset-mixed-tiered-models.json'),
            '--apply',
        )

        stdout_res = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/export_preset.py'),
            str(self.repo),
        )
        self.assertFalse(marker.exists())
        exported = json.loads(stdout_res.stdout)
        expected = json.loads(
            (ROOT / 'examples/preset-mixed-tiered-models.json').read_text(encoding='utf-8')
        )
        self.assertEqual(exported, expected)

        # Export to file enforces overwrite protection, --force, and rejects symlinks.
        out_file = self.base / 'exported-preset.json'
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/export_preset.py'),
            str(self.repo),
            '--output',
            str(out_file),
        )
        self.assertEqual(out_file.stat().st_mode & 0o777, 0o644)
        self.assertEqual(json.loads(out_file.read_text(encoding='utf-8')), expected)

        refused = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/export_preset.py'),
            str(self.repo),
            '--output',
            str(out_file),
            ok=False,
        )
        self.assertIn('--force', refused.stderr)

        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/export_preset.py'),
            str(self.repo),
            '--output',
            str(out_file),
            '--force',
        )

        link_file = self.base / 'link-preset.json'
        link_file.symlink_to(out_file)
        refused_link = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/export_preset.py'),
            str(self.repo),
            '--output',
            str(link_file),
            '--force',
            ok=False,
        )
        self.assertIn('symlink', refused_link.stderr.lower())

        # Round-trip: apply exported preset to a fresh repo and verify identical effective roles.
        fresh_repo = self.base / 'fresh-roundtrip'
        self.run_cmd(sys.executable, str(ROOT / 'create_smoke.py'), str(fresh_repo))
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(fresh_repo),
            '--preset',
            str(out_file),
            '--apply',
        )
        src_roles = json.loads(self.call('roles').stdout)
        dst_roles = json.loads(
            self.run_cmd(
                sys.executable,
                str(fresh_repo / '.diffpunk/diffpunk.py'),
                'roles',
                cwd=fresh_repo,
            ).stdout
        )
        self.assertEqual(src_roles, dst_roles)

    def test_apply_preset_warns_on_unrecognized_effort_and_blocks_unsafe_effort(self) -> None:
        future_preset = self.base / 'future-effort.json'
        future_preset.write_text(
            json.dumps({'roles': {'implementer': {'tiers': {'quality': {'effort': 'future-max'}}}}}),
            encoding='utf-8',
        )
        preview = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(future_preset),
        )
        self.assertIn("WARNING: Unrecognized effort 'future-max'", preview.stderr)
        applied = self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(future_preset),
            '--apply',
        )
        self.assertIn("WARNING: Unrecognized effort 'future-max'", applied.stderr)
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        self.assertEqual(cfg['routing']['tiers']['quality']['implementer']['effort'], 'future-max')

        unsafe_preset = self.base / 'unsafe-effort.json'
        unsafe_preset.write_text(
            json.dumps({'roles': {'implementer': {'base': {'effort': '--bad'}}}}),
            encoding='utf-8',
        )
        self.run_cmd(
            sys.executable,
            str(ROOT / 'tools/apply_preset.py'),
            str(self.repo),
            '--preset',
            str(unsafe_preset),
            ok=False,
        )
