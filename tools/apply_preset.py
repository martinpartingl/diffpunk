#!/usr/bin/env python3
"""Apply a user-supplied JSON model/effort preset safely to an installed project.

Preset JSON format:
{
  "roles": {
    "implementer": {
      "provider": "codex",
      "tiers": {
        "economy": {"model": "my-fast-model", "effort": "low"},
        "balanced": {"model": "my-default-model", "effort": "medium"},
        "quality": {"model": "my-strong-model", "effort": "high"}
      }
    }
  }
}
"""
from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
from copy import deepcopy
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


def load_preset(controller: Any, preset_path: Path) -> dict[str, Any]:
    if hasattr(controller, 'preset_store'):
        return dict(controller.preset_store.load_preset_file(preset_path)['roles'])
    raw = controller.local_state.read_file(preset_path, 256 * 1024)
    obj = controller.local_state.decode_json(raw)
    if not isinstance(obj, dict) or set(obj) - {'roles', 'description'} or 'roles' not in obj or not isinstance(obj['roles'], dict):
        raise ValueError('Preset must be a JSON object with a "roles" mapping')
    unknown_roles = set(obj['roles']) - set(controller.local_state.ROLES)
    if unknown_roles:
        raise ValueError(f'Unknown role(s) in preset: {sorted(unknown_roles)}')
    return obj['roles']


def apply_preset_to_config(
    controller: Any,
    current: dict[str, Any],
    preset_roles: dict[str, Any],
    provider_registry: Any,
) -> dict[str, Any]:
    if hasattr(controller, 'preset_store'):
        return dict(
            controller.preset_store.apply_to_config(current, preset_roles, provider_registry)
        )
    updated = deepcopy(current)
    tiers_map = updated['routing']['tiers']
    for role, spec in preset_roles.items():
        if not isinstance(spec, dict) or not set(spec) <= {'provider', 'base', 'tiers'}:
            raise ValueError(f'Invalid preset entry for role {role}')
        if 'provider' in spec:
            provider = spec['provider']
            if not isinstance(provider, str) or not provider_registry.has(provider):
                raise ValueError(f'Unknown provider {provider!r} for role {role}')
            if updated['roles'][role]['provider'] != provider:
                updated['roles'][role].update(provider=provider, model=None, effort=None)
                for tier_entries in tiers_map.values():
                    tier_entries.pop(role, None)
                updated['profile'] = 'custom'
        role_tiers: dict[str, Any] | None = None
        if 'tiers' in spec:
            raw_tiers = spec['tiers']
            if not isinstance(raw_tiers, dict) or set(raw_tiers) - set(controller.local_state.TIERS):
                raise ValueError(f'Invalid tier keys for role {role}')
            role_tiers = raw_tiers
            for tier_name, setting in role_tiers.items():
                if not isinstance(setting, dict) or set(setting) - {'model', 'effort'}:
                    raise ValueError(f'Invalid tier setting for {role}/{tier_name}')
                tiers_map.setdefault(tier_name, {}).setdefault(role, {}).update(setting)
        if 'base' in spec:
            base_setting = spec['base']
            if not isinstance(base_setting, dict) or set(base_setting) - {'model', 'effort'}:
                raise ValueError(f'Invalid base setting for role {role}')
            updated['roles'][role].update(base_setting)
        elif role_tiers is not None and 'balanced' in role_tiers:
            updated['roles'][role].update(role_tiers['balanced'])
    controller.config_store.validate_config(updated, provider_registry)
    return updated


def resumable_runs(controller: Any, after: dict[str, Any]) -> list[str]:
    if hasattr(controller, 'preset_store'):
        return list(controller.preset_store.resumable_runs(controller.STATE, after))
    if not controller.STATE.is_dir():
        return []
    protected: list[str] = []
    for run in sorted(controller.STATE.iterdir()):
        if not controller.history.RUN_ID.fullmatch(run.name) or run.is_symlink() or not run.is_dir():
            continue
        try:
            state = controller.history.read_json(run / 'state.json')
        except FileNotFoundError:
            continue
        if not isinstance(state, dict) or state.get('version') not in controller.local_state.TASK_VERSIONS:
            continue
        status = state.get('status')
        if state.get('phase') == 'SCOPE_REQUIRED':
            continue
        if status != 'WAITING_IMPLEMENTER' and (
            status not in ('READY', 'RUNNING', 'BLOCKED') or state.get('exhausted')
        ):
            continue
        saved = state.get('config')
        if not isinstance(saved, dict) or any(
            saved.get(key) != after[key] for key in ('roles', 'routing')
        ):
            protected.append(f'{run.name} ({status})')
    return protected


def show_changes(controller: Any, before: dict[str, Any], after: dict[str, Any], roles: list[str]) -> int:
    count = 0
    for role in roles:
        for tier in ('base', *controller.local_state.TIERS):
            if tier == 'base':
                old, new = before['roles'][role], after['roles'][role]
            else:
                old = controller.router.select_setting(before, role, tier)
                new = controller.router.select_setting(after, role, tier)
            if old != new:
                print(
                    f"{role:<16} {tier:<8} "
                    f"{old['provider']}:{old['model'] or 'default'}/{old['effort'] or 'default'}"
                    f" -> {new['provider']}:{new['model'] or 'default'}/{new['effort'] or 'default'}"
                )
                count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path, help='Git root of a project with DiffPunk.')
    parser.add_argument('--preset', type=Path, required=True, help='Path to a JSON preset file.')
    parser.add_argument('--apply', action='store_true', help='Write updated settings to config.json.')
    args = parser.parse_args()

    controller = load_controller(args.project.resolve())
    preset_roles = load_preset(controller, args.preset.resolve())
    os.umask(0o077)

    with controller.local_state.lock_state(controller.STATE, read_only=not args.apply):
        if not controller.local_state.regular(controller.CFG.lstat()):
            raise ValueError('Project config must be a regular file without links')
        current = controller.config(None)
        if hasattr(controller, 'preset_store') and hasattr(controller, '_load_providers_for_names'):
            provider_registry = controller._load_providers_for_names(
                controller.preset_store.resulting_providers(current, preset_roles)
            )
        else:
            preset_providers = tuple(
                spec['provider']
                for spec in preset_roles.values()
                if isinstance(spec, dict) and isinstance(spec.get('provider'), str)
            )
            provider_registry = controller._load_providers_for_config(current, preset_providers)
        updated = apply_preset_to_config(controller, current, preset_roles, provider_registry)
        for warning in controller.config_store.effort_warnings(updated, provider_registry):
            print(f'WARNING: {warning}', file=sys.stderr)
        if current == updated:
            print('Project already matches the requested preset.')
            return

        print(f'Project {controller.ROOT}')
        changes = show_changes(controller, current, updated, list(preset_roles))
        if not changes:
            print('Only explicit inherited fields will be written.')

        pending = resumable_runs(controller, updated)
        if pending:
            reason = 'Applying this preset would block resuming tasks: ' + ', '.join(pending)
            if args.apply:
                raise ValueError(reason)
            print(reason)

        if args.apply:
            controller.save_config(updated)
            print('Preset saved to .diffpunk/config.json.')
        else:
            print('Dry run. Pass --apply to write changes.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        sys.exit(2)
