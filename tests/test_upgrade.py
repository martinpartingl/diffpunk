"""Tests for hash-verified future upgrades (1.0.0 -> 1.x.x), backup, rollback, and preservation."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from helpers import ROOT, WorkspaceFixture


class UpgradeTests(WorkspaceFixture):
    def _build_synthetic_next_distribution(self) -> tuple[Path, str]:
        """Create a synthetic next-release distribution referencing current payload hashes."""
        dist = self.base / 'next-dist'
        shutil.copytree(ROOT / 'payload', dist / 'payload')
        shutil.copy2(ROOT / 'install.py', dist / 'install.py')
        current_version = self.call('--version').stdout.strip()
        major, minor, patch = (int(part) for part in current_version.split('.'))
        next_version = f'{major}.{minor}.{patch + 1}'
        manifest: dict[str, str] = {}
        for file_path in sorted((ROOT / 'payload').rglob('*')):
            if file_path.is_file() and '__pycache__' not in file_path.parts:
                rel = file_path.relative_to(ROOT / 'payload').as_posix()
                manifest[rel] = hashlib.sha256(file_path.read_bytes()).hexdigest()
        (dist / f'previous-{current_version}.json').write_text(
            json.dumps(manifest, indent=2),
            encoding='utf-8',
        )
        # Simulate a patch release bump in local_state.py while preserving prior task compatibility.
        ls_path = dist / 'payload/.diffpunk/local_state.py'
        ls_text = ls_path.read_text(encoding='utf-8')
        ls_path.write_text(
            ls_text.replace(f"VERSION = '{current_version}'", f"VERSION = '{next_version}'").replace(
                "TASK_VERSIONS = ('1.0.0', VERSION)",
                f"TASK_VERSIONS = ('1.0.0', '{current_version}', VERSION)",
            ),
            encoding='utf-8',
        )
        return dist, next_version

    def test_upgrade_verifies_hashes_backs_up_and_preserves_config_and_custom_extensions(self) -> None:
        # Customize config, custom stack, custom provider, and create a pending DONE task.
        self.call('on')
        self.call('role', 'reviewer', '--model', 'my-pinned-model')
        self.start()
        run, _ = self.last()
        custom_stack = self.repo / '.diffpunk/stacks/custom/elixir.json'
        custom_stack.write_text(
            json.dumps({'schema': 1, 'id': 'elixir', 'display_name': 'Elixir', 'file_suffixes': ['.ex']}),
            encoding='utf-8',
        )
        custom_readme = self.repo / '.diffpunk/stacks/custom/README.md'
        custom_readme.write_text('# User edited custom README\n', encoding='utf-8')
        custom_prov = self.repo / '.diffpunk/providers/custom/README.md'
        custom_prov.write_text('# User edited custom provider notes\n', encoding='utf-8')
        legacy_claude = self.repo / '.diffpunk/providers/custom/claude.py'
        legacy_claude.write_text('# Legacy user claude adapter\n', encoding='utf-8')
        custom_preset = self.repo / '.diffpunk/presets/my-team.json'
        custom_preset.write_text(
            json.dumps({'roles': {'implementer': {'provider': 'codex', 'base': {'effort': 'high'}}}}),
            encoding='utf-8',
        )

        old_cfg = self.config.read_bytes()
        old_ls = (self.repo / '.diffpunk/local_state.py').read_bytes()
        dist, next_version = self._build_synthetic_next_distribution()

        # Dry run changes nothing and notes shadowed legacy custom/claude.py.
        dry = self.run_cmd(sys.executable, str(dist / 'install.py'), str(self.repo), '--upgrade')
        self.assertIn('NOTE: .diffpunk/providers/custom/claude.py is now shadowed', dry.stdout)
        self.assertEqual((self.repo / '.diffpunk/local_state.py').read_bytes(), old_ls)

        # Real upgrade updates managed code, creates backup, preserves config + custom extensions + task.
        upgraded = self.run_cmd(
            sys.executable,
            str(dist / 'install.py'),
            str(self.repo),
            '--upgrade',
            '--install',
        )
        self.assertIn('NOTE: .diffpunk/providers/custom/claude.py is now shadowed', upgraded.stdout)
        self.assertEqual(self.call('--version').stdout.strip(), next_version)
        self.assertEqual(self.config.read_bytes(), old_cfg)
        self.assertTrue(custom_stack.exists())
        self.assertEqual(custom_readme.read_text(encoding='utf-8'), '# User edited custom README\n')
        self.assertEqual(
            custom_prov.read_text(encoding='utf-8'),
            '# User edited custom provider notes\n',
        )
        self.assertTrue(legacy_claude.exists())
        self.assertTrue(custom_preset.exists())
        backup = next(self.state.glob('upgrade-backup-*'))
        self.assertEqual((backup / '.diffpunk/local_state.py').read_bytes(), old_ls)

        # Existing 1.0.0 DONE task can still be applied cleanly after upgrade.
        self.call('apply', run.name, '--confirm')
        self.assertEqual(
            json.loads((run / 'state.json').read_text(encoding='utf-8'))['status'],
            'APPLIED',
        )
        # Re-running upgrade is idempotent.
        self.run_cmd(
            sys.executable,
            str(dist / 'install.py'),
            str(self.repo),
            '--upgrade',
            '--install',
        )

    def test_upgrade_refuses_modified_managed_file(self) -> None:
        dist, _ = self._build_synthetic_next_distribution()
        ls_dst = self.repo / '.diffpunk/local_state.py'
        ls_dst.write_bytes(ls_dst.read_bytes() + b'\n# user tampered\n')
        res = subprocess.run(
            [sys.executable, str(dist / 'install.py'), str(self.repo), '--upgrade', '--install'],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('File collision', res.stderr)
        self.assertIn(b'# user tampered', ls_dst.read_bytes())
