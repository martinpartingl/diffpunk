"""Project-local named presets for switching or overriding role/model/effort setups."""
from __future__ import annotations

import os
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from typing import Any

import config_store
import history
import local_state
import providers
import router

PRESET_LIMIT = 256 * 1024
PRESETS_DIR_NAME = 'presets'
MAX_DESCRIPTION_LEN = 500
IMPL_ROLES = frozenset({'architect', 'implementer', 'test-strategist'})
REVIEW_ROLES = frozenset({'reviewer', 'documentation', 'mr-reviewer'})


def validate_preset_name(name: str) -> str:
    if not isinstance(name, str) or not local_state.IDENTIFIER_RE.fullmatch(name):
        raise local_state.Block(
            f'Invalid preset name {name!r}; use lowercase letters, digits, and hyphens (1..32 chars)'
        )
    return name


def presets_dir(base: Path) -> Path:
    return base / PRESETS_DIR_NAME


def _check_presets_dir(base: Path, *, must_exist: bool = False) -> Path | None:
    directory = presets_dir(base)
    if directory.is_symlink():
        raise local_state.Block(f'Refusing symlinked presets directory: {directory}')
    if not directory.exists():
        if must_exist:
            raise local_state.Block(f'Presets directory does not exist: {directory}')
        return None
    if not directory.is_dir():
        raise local_state.Block(f'Presets path is not a directory: {directory}')
    return directory


def resolve_preset_path(base: Path, name: str) -> Path:
    valid = validate_preset_name(name)
    directory = _check_presets_dir(base, must_exist=False)
    target = (directory if directory is not None else presets_dir(base)) / f'{valid}.json'
    if target.is_symlink():
        raise local_state.Block(f'Refusing symlinked preset file: {target}')
    return target


def validate_description(description: Any) -> str | None:
    if description is None:
        return None
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION_LEN:
        raise local_state.Block(f'Preset description must be a string up to {MAX_DESCRIPTION_LEN} chars')
    if any(ord(ch) < 32 and ch != '\t' for ch in description):
        raise local_state.Block('Preset description cannot contain control characters')
    return description.strip()


def load_preset_file(path: Path) -> dict[str, Any]:
    raw_path = Path(os.path.abspath(path))
    if raw_path.is_symlink():
        raise local_state.Block(f'Refusing symlinked preset file: {raw_path}')
    try:
        raw = local_state.read_file(raw_path, PRESET_LIMIT)
        obj = local_state.decode_json(raw)
    except (OSError, ValueError) as exc:
        raise local_state.Block(f'Cannot read preset {raw_path}: {exc}') from exc
    if not isinstance(obj, dict):
        raise local_state.Block('Preset must be a JSON object')
    extra = set(obj) - {'roles', 'description'}
    if extra or 'roles' not in obj or not isinstance(obj['roles'], dict):
        raise local_state.Block('Preset must be a JSON object with "roles" (and optional "description")')
    unknown_roles = set(obj['roles']) - set(local_state.ROLES)
    if unknown_roles:
        raise local_state.Block(f'Unknown role(s) in preset: {sorted(unknown_roles)}')
    if not obj['roles']:
        raise local_state.Block('Preset "roles" mapping cannot be empty')
    description = validate_description(obj.get('description'))
    result: dict[str, Any] = {'roles': obj['roles']}
    if description:
        result['description'] = description
    return result


def preset_providers(preset_roles: dict[str, Any]) -> tuple[str, ...]:
    found: list[str] = []
    for spec in preset_roles.values():
        if isinstance(spec, dict) and isinstance(spec.get('provider'), str):
            found.append(spec['provider'])
    return tuple(found)


def resulting_providers(
    current: dict[str, Any],
    preset_roles: dict[str, Any],
) -> tuple[str, ...]:
    """Return all provider names referenced after applying `preset_roles` onto `current`."""
    names: list[str] = []
    provider_changed = False
    for role in local_state.ROLES:
        current_provider = current['roles'][role]['provider']
        spec = preset_roles.get(role)
        if isinstance(spec, dict) and isinstance(spec.get('provider'), str):
            chosen = spec['provider']
            if chosen != current_provider:
                provider_changed = True
            names.append(chosen)
        elif isinstance(current_provider, str):
            names.append(current_provider)
    if not provider_changed:
        pair = current.get('routing', {}).get('pair')
        if isinstance(pair, dict):
            for val in pair.values():
                if isinstance(val, str):
                    names.append(val)
    return tuple(dict.fromkeys(names))


def derive_profile_and_pair(cfg: dict[str, Any]) -> None:
    """Derive profile and routing.pair cleanly from role provider assignments."""
    impl_providers = {cfg['roles'][role]['provider'] for role in IMPL_ROLES}
    rev_providers = {cfg['roles'][role]['provider'] for role in REVIEW_ROLES}
    all_providers = impl_providers | rev_providers
    if len(all_providers) == 1:
        only = next(iter(all_providers))
        cfg['profile'] = f'{only}-only'
        cfg['routing'].pop('pair', None)
    elif len(impl_providers) == 1 and len(rev_providers) == 1 and impl_providers != rev_providers:
        cfg['profile'] = 'mixed'
        cfg['routing']['pair'] = {
            'implementer': next(iter(impl_providers)),
            'reviewer': next(iter(rev_providers)),
        }
    else:
        cfg['profile'] = 'custom'
        cfg['routing'].pop('pair', None)


def apply_to_config(
    current: dict[str, Any],
    preset_roles: dict[str, Any],
    provider_registry: providers.ProviderRegistry,
) -> dict[str, Any]:
    """Return a validated copy of `current` with `preset_roles` applied."""
    updated = deepcopy(current)
    tiers_map = updated['routing']['tiers']
    provider_changed = False
    for role, spec in preset_roles.items():
        if not isinstance(spec, dict) or not set(spec) <= {'provider', 'base', 'tiers'}:
            raise local_state.Block(f'Invalid preset entry for role {role}')
        if 'provider' in spec:
            provider = spec['provider']
            if not isinstance(provider, str) or not provider_registry.has(provider):
                raise local_state.Block(f'Unknown provider {provider!r} for role {role}')
            if updated['roles'][role]['provider'] != provider:
                updated['roles'][role].update(provider=provider, model=None, effort=None)
                for tier_entries in tiers_map.values():
                    tier_entries.pop(role, None)
                provider_changed = True
        role_tiers: dict[str, Any] | None = None
        if 'tiers' in spec:
            raw_tiers = spec['tiers']
            if not isinstance(raw_tiers, dict) or set(raw_tiers) - set(local_state.TIERS):
                raise local_state.Block(f'Invalid tier keys for role {role}')
            role_tiers = raw_tiers
            for tier_name, setting in role_tiers.items():
                if not isinstance(setting, dict) or set(setting) - {'model', 'effort'}:
                    raise local_state.Block(f'Invalid tier setting for {role}/{tier_name}')
                tiers_map.setdefault(tier_name, {}).setdefault(role, {}).update(setting)
        if 'base' in spec:
            base_setting = spec['base']
            if not isinstance(base_setting, dict) or set(base_setting) - {'model', 'effort'}:
                raise local_state.Block(f'Invalid base setting for role {role}')
            updated['roles'][role].update(base_setting)
        elif role_tiers is not None and 'balanced' in role_tiers:
            updated['roles'][role].update(role_tiers['balanced'])
    if provider_changed:
        derive_profile_and_pair(updated)
    config_store.validate_config(updated, provider_registry)
    return updated


def build_preset(cfg: dict[str, Any], *, description: str | None = None) -> dict[str, Any]:
    """Build a self-contained preset dict from an existing config."""
    roles: dict[str, Any] = {}
    for role in local_state.ROLES:
        base_cfg = cfg['roles'][role]
        tiers: dict[str, dict[str, Any]] = {}
        for tier_name in local_state.TIERS:
            effective = router.select_setting(cfg, role, tier_name)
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
    result: dict[str, Any] = {}
    clean_desc = validate_description(description)
    if clean_desc:
        result['description'] = clean_desc
    result['roles'] = roles
    return result


def save_preset(
    base: Path,
    name: str,
    cfg: dict[str, Any],
    *,
    description: str | None = None,
    force: bool = False,
) -> Path:
    target = resolve_preset_path(base, name)
    directory = presets_dir(base)
    if not directory.exists():
        directory.mkdir(mode=0o755)
    elif directory.is_symlink() or not directory.is_dir():
        raise local_state.Block(f'Unsafe presets directory: {directory}')
    if target.exists() and not force:
        raise local_state.Block(f'Preset {name!r} already exists: {target} (pass --force to overwrite)')
    payload = build_preset(cfg, description=description)
    local_state.write_json(target, payload, replace=force, limit=PRESET_LIMIT, mode=0o644, indent=2)
    return target


def delete_preset(base: Path, name: str) -> Path:
    target = resolve_preset_path(base, name)
    if not target.exists():
        raise local_state.Block(f'Preset {name!r} not found: {target}')
    info = target.lstat()
    if not local_state.regular(info):
        raise local_state.Block(f'Refusing non-regular or linked preset file: {target}')
    target.unlink()
    return target


def _matches_current(preset_roles: dict[str, Any], current_cfg: dict[str, Any]) -> bool:
    for role, spec in preset_roles.items():
        if not isinstance(spec, dict) or role not in current_cfg['roles']:
            return False
        cur_base = current_cfg['roles'][role]
        if 'provider' in spec and cur_base['provider'] != spec['provider']:
            return False
        if 'base' in spec and isinstance(spec['base'], dict):
            for key, val in spec['base'].items():
                if cur_base.get(key) != val:
                    return False
        elif isinstance(spec.get('tiers'), dict) and isinstance(spec['tiers'].get('balanced'), dict):
            for key, val in spec['tiers']['balanced'].items():
                if cur_base.get(key) != val:
                    return False
        if 'tiers' in spec and isinstance(spec['tiers'], dict):
            for tier_name, tier_spec in spec['tiers'].items():
                if not isinstance(tier_spec, dict) or tier_name not in local_state.TIERS:
                    return False
                effective = router.select_setting(current_cfg, role, tier_name)
                for key, val in tier_spec.items():
                    if effective.get(key) != val:
                        return False
    return True


def list_presets(base: Path, current_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    directory = _check_presets_dir(base, must_exist=False)
    if directory is None:
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(directory.iterdir()):
        if entry.suffix != '.json':
            continue
        name = entry.stem
        if not local_state.IDENTIFIER_RE.fullmatch(name):
            continue
        preset = load_preset_file(entry)
        roles_map = preset['roles']
        items.append({
            'name': name,
            'path': f'.diffpunk/{PRESETS_DIR_NAME}/{entry.name}',
            'description': preset.get('description'),
            'active': _matches_current(roles_map, current_cfg),
            'providers': sorted(set(preset_providers(roles_map))),
        })
    return items


def format_changes(
    before: dict[str, Any],
    after: dict[str, Any],
    roles: Iterable[str],
) -> list[str]:
    lines: list[str] = []
    for role in roles:
        for tier in ('base', *local_state.TIERS):
            if tier == 'base':
                old, new = before['roles'][role], after['roles'][role]
            else:
                old = router.select_setting(before, role, tier)
                new = router.select_setting(after, role, tier)
            if old != new:
                lines.append(
                    f"{role:<16} {tier:<8} "
                    f"{old['provider']}:{old['model'] or 'default'}/{old['effort'] or 'default'}"
                    f" -> {new['provider']}:{new['model'] or 'default'}/{new['effort'] or 'default'}"
                )
    return lines


def resumable_runs(state_dir: Path, after: dict[str, Any]) -> list[str]:
    """Return IDs of resumable runs whose config would be invalidated by saving `after`."""
    if not state_dir.is_dir():
        return []
    protected: list[str] = []
    for run in sorted(state_dir.iterdir()):
        if not history.RUN_ID.fullmatch(run.name) or run.is_symlink() or not run.is_dir():
            continue
        try:
            state = history.read_json(run / 'state.json')
        except FileNotFoundError:
            continue
        if not isinstance(state, dict) or state.get('version') not in local_state.TASK_VERSIONS:
            continue
        if state.get('run_overrides'):
            continue
        status = state.get('status')
        if state.get('phase') == 'SCOPE_REQUIRED':
            continue
        pending_auto_apply = (
            status == 'DONE'
            and state.get('phase') == 'DONE'
            and isinstance(state.get('route'), dict)
            and state['route'].get('automation') == 'auto'
        )
        if not pending_auto_apply and status != 'WAITING_IMPLEMENTER' and (
            status not in ('READY', 'RUNNING', 'BLOCKED') or state.get('exhausted')
        ):
            continue
        saved = state.get('config')
        if not isinstance(saved, dict) or any(
            saved.get(key) != after[key] for key in ('roles', 'routing')
        ):
            protected.append(f'{run.name} ({status})')
    return protected
