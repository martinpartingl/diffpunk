"""Shared isolated Git + fake CLI fixture for offline regression tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONSENT_ALL = ('--allow-data-sharing', '--allow-tests')
CONSENT_TESTS = ('--allow-tests',)


class WorkspaceFixture(unittest.TestCase):
    base: Path
    repo: Path
    bin: Path
    env: dict[str, str]
    ctl: Path
    config: Path
    state: Path

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(suffix='.noindex')
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        for name in ('codex', 'agy', 'claude'):
            dst = self.bin / name
            shutil.copy2(ROOT / 'tests/fake_cli.py', dst)
            dst.chmod(0o755)
        self.env = {
            **os.environ,
            'PATH': str(self.bin) + os.pathsep + os.environ['PATH'],
            'PYTHONDONTWRITEBYTECODE': '1',
        }
        self.git('init', '-q')
        (self.repo / 'parity.py').write_text(
            'def is_even(n):\n    raise NotImplementedError\n',
            encoding='utf-8',
        )
        (self.repo / 'test_parity.py').write_text(
            'import unittest\n'
            'from parity import is_even\n\n'
            'class Test(unittest.TestCase):\n'
            '    def test_even(self):\n'
            '        self.assertTrue(is_even(2))\n'
            '    def test_odd(self):\n'
            '        self.assertFalse(is_even(3))\n'
            '    def test_negative(self):\n'
            '        self.assertTrue(is_even(-4))\n',
            encoding='utf-8',
        )
        (self.repo / 'unrelated.txt').write_text('original', encoding='utf-8')
        self.git('add', '--all')
        self.git(
            '-c',
            'user.name=Test',
            '-c',
            'user.email=test@example.invalid',
            '-c',
            'commit.gpgsign=false',
            'commit',
            '-qm',
            'Initial',
        )
        self.run_cmd(sys.executable, str(ROOT / 'install.py'), str(self.repo), '--install')
        self.ctl = self.repo / '.diffpunk/diffpunk.py'
        self.config = self.repo / '.diffpunk/config.json'
        self.state = self.repo / '.diffpunk/state'

    def run_cmd(
        self,
        *args: str,
        ok: bool = True,
        mode: str = 'ok',
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            args,
            cwd=cwd or self.repo,
            env={**self.env, 'FAKE_MODE': mode},
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(result.returncode == 0, ok, result.stdout + '\n' + result.stderr)
        return result

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run_cmd('git', *args)

    def call(
        self,
        *args: str,
        ok: bool = True,
        mode: str = 'ok',
    ) -> subprocess.CompletedProcess[str]:
        return self.run_cmd(sys.executable, str(self.ctl), *args, ok=ok, mode=mode)

    def start(
        self,
        *,
        ok: bool = True,
        mode: str = 'ok',
        extra: tuple[str, ...] = (),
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
            *CONSENT_ALL,
            *extra,
            ok=ok,
            mode=mode,
        )

    def write(self, name: str, content: str) -> Path:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def commit_files(self, *files: str) -> None:
        self.git('add', '--', *files)
        self.git(
            '-c',
            'user.name=Test',
            '-c',
            'user.email=test@example.invalid',
            '-c',
            'commit.gpgsign=false',
            'commit',
            '-qm',
            'Fixture content',
        )

    def last(self) -> tuple[Path, dict[str, Any]]:
        run = next(
            entry
            for entry in sorted(self.state.iterdir())
            if entry.is_dir() and len(entry.name) == 12
        )
        return run, json.loads((run / 'state.json').read_text(encoding='utf-8'))
