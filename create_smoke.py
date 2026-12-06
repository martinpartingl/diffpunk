#!/usr/bin/env python3
"""Create a new, non-production Git repository with DiffPunk installed."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}


def run(cwd: Path, *args: str) -> None:
    subprocess.run(args, cwd=cwd, check=True, env=clean_git_env())


def create_fixture(directory: Path, stack: str) -> Path:
    target = directory.absolute()
    target.mkdir(parents=True, exist_ok=False)
    if stack == 'python':
        (target / 'parity.py').write_text(
            'def is_even(n: int) -> bool:\n    raise NotImplementedError\n',
            encoding='utf-8',
        )
        (target / 'test_parity.py').write_text(
            'import unittest\n'
            'from parity import is_even\n\n\n'
            'class TestParity(unittest.TestCase):\n'
            '    def test_even(self) -> None:\n'
            '        self.assertTrue(is_even(2))\n\n'
            '    def test_odd(self) -> None:\n'
            '        self.assertFalse(is_even(3))\n\n'
            '    def test_negative(self) -> None:\n'
            '        self.assertTrue(is_even(-4))\n\n\n'
            "if __name__ == '__main__':\n"
            '    unittest.main()\n',
            encoding='utf-8',
        )
        (target / 'AGENTS.md').write_text(
            '# Smoke test instructions\n'
            'Only implement parity.py. Preserve existing tests. '
            'No network, commit or push by agents.\n',
            encoding='utf-8',
        )
    else:
        (target / 'src-tauri/src').mkdir(parents=True)
        (target / 'src-tauri/tests').mkdir()
        (target / 'src-tauri/Cargo.toml').write_text(
            '[package]\nname = "diffpunk_smoke"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding='utf-8',
        )
        (target / 'src-tauri/src/lib.rs').write_text(
            'pub fn is_even(n: i64) -> bool {\n    let _ = n;\n    todo!()\n}\n',
            encoding='utf-8',
        )
        (target / 'src-tauri/tests/parity.rs').write_text(
            'use diffpunk_smoke::is_even;\n\n'
            '#[test]\nfn even() {\n    assert!(is_even(2));\n}\n\n'
            '#[test]\nfn odd() {\n    assert!(!is_even(3));\n}\n\n'
            '#[test]\nfn negative() {\n    assert!(is_even(-4));\n}\n',
            encoding='utf-8',
        )
        (target / '.gitignore').write_text(
            'src-tauri/target/\nsrc-tauri/Cargo.lock\n',
            encoding='utf-8',
        )
        (target / 'AGENTS.md').write_text(
            '# Rust smoke test\n'
            'Only implement src-tauri/src/lib.rs. Preserve integration tests. '
            'No network, commits or pushes by agents. This is a dependency-free crate '
            'in a Tauri-style layout, not a Tauri GUI application.\n',
            encoding='utf-8',
        )

    run(target, 'git', 'init', '-q', '--template=')
    run(target, 'git', 'add', '--all')
    run(
        target,
        'git',
        '-c',
        'user.name=Smoke',
        '-c',
        'user.email=smoke@example.invalid',
        '-c',
        'commit.gpgsign=false',
        '-c',
        'core.hooksPath=/dev/null',
        'commit',
        '-qm',
        'Initial smoke fixture',
    )
    installer = Path(__file__).resolve().parent / 'install.py'
    run(target, sys.executable, str(installer), str(target), '--install')
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--stack', choices=('python', 'rust-tauri'), default='python')
    args = parser.parse_args()
    created = create_fixture(args.directory, args.stack)
    print('Created', created)


if __name__ == '__main__':
    main()
