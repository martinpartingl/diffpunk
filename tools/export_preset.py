#!/usr/bin/env python3
"""Export a project's DiffPunk role/tier model & effort settings as a portable preset JSON."""
from __future__ import annotations

import argparse
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True


def load_controller(root: Path) -> Any:
    directory = root / '.diffpunk'
    controller = directory / 'diffpunk.py'
    if directory.is_symlink() or controller.is_symlink() or not controller.is_file():
        raise ValueError('Target project does not contain a valid .diffpunk/diffpunk.py')
    sys.path.insert(0, str(directory))
    for name in (
        'diffpunk',
        'config_store',
        'local_state',
        'preset_store',
        'router',
        'providers',
        'stacks',
        'history',
    ):
        sys.modules.pop(name, None)
    module = importlib.import_module('diffpunk')
    module_file = module.__file__
    if module_file is None or Path(module_file).resolve() != controller:
        raise ValueError('Loaded unexpected diffpunk module path')
    actual = Path(os.fsdecode(module.git(root, 'rev-parse', '--show-toplevel')).strip()).resolve()
    if actual != root:
        raise ValueError('Specify the exact Git repository root')
    return module


def build_preset(controller: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    """Build a self-contained preset preserving effective base and per-tier settings."""
    roles: dict[str, Any] = {}
    for role in controller.local_state.ROLES:
        base_cfg = cfg['roles'][role]
        tiers: dict[str, dict[str, Any]] = {}
        for tier_name in controller.local_state.TIERS:
            effective = controller.router.select_setting(cfg, role, tier_name)
            tiers[tier_name] = {
                'model': effective['model'],
                'effort': effective['effort'],
            }
        roles[role] = {
            'provider': base_cfg['provider'],
            'base': {
                'model': base_cfg['model'],
                'effort': base_cfg['effort'],
            },
            'tiers': tiers,
        }
    return {'roles': roles}


def write_preset(controller: Any, output_path: Path, preset: dict[str, Any], *, force: bool) -> None:
    if output_path.is_symlink():
        raise ValueError(f'Refusing symlink output path: {output_path}')
    if output_path.exists():
        if not force:
            raise ValueError(f'Output file already exists (pass --force to overwrite): {output_path}')
        if not controller.local_state.regular(output_path.lstat()):
            raise ValueError(f'Refusing non-regular output path: {output_path}')
    parent = output_path.parent
    if parent.is_symlink():
        raise ValueError(f'Refusing symlink parent directory: {parent}')
    parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(preset, indent=2, ensure_ascii=True) + '\n').encode('utf-8')
    controller.local_state.write_bytes_atomic(
        output_path,
        payload,
        replace=force,
        limit=256 * 1024,
        mode=0o644,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path, help='Git root of a project with DiffPunk.')
    parser.add_argument(
        '--output',
        type=Path,
        help='Write preset JSON to this file instead of stdout.',
    )
    parser.add_argument(
        '--force',
        action='store_true',
        help='Overwrite --output if it already exists.',
    )
    args = parser.parse_args()

    controller = load_controller(args.project.resolve())
    with controller.local_state.lock_state(controller.STATE, read_only=True):
        if not controller.local_state.regular(controller.CFG.lstat()):
            raise ValueError('Project config must be a regular file without links')
        cfg = controller.config(None)

    preset = build_preset(controller, cfg)
    if args.output is not None:
        target = Path(os.path.abspath(args.output))
        write_preset(controller, target, preset, force=args.force)
        print(f'Preset exported to {target}')
    else:
        print(json.dumps(preset, indent=2, ensure_ascii=True))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        sys.exit(2)
