"""Configuration loading, validation, and atomic persistence."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import local_state
import providers
import router

CONFIG_LIMIT = 512 * 1024
VALID_PROFILES = frozenset({
    'mixed',
    'single',
    'custom',
    'codex-only',
    'antigravity-only',
    'claude-only',
})
DEFAULT_PAIR = {'implementer': 'codex', 'reviewer': 'antigravity'}


def validate_config(
    cfg: Any,
    registry: providers.ProviderRegistry | None = None,
) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        raise local_state.Block('Invalid config')
    if type(cfg.get('enabled')) is not bool:
        raise local_state.Block('Invalid config')
    profile = cfg.get('profile')
    if not isinstance(profile, str) or (
        profile not in VALID_PROFILES
        and not (
            profile.endswith('-only')
            and (
                registry.has(profile.removesuffix('-only'))
                if registry is not None
                else bool(local_state.IDENTIFIER_RE.fullmatch(profile.removesuffix('-only')))
            )
        )
    ):
        raise local_state.Block('Invalid config')
    if type(cfg.get('max_repairs')) is not int or not 0 <= cfg['max_repairs'] <= 3:
        raise local_state.Block('max_repairs must be 0..3')
    if type(cfg.get('timeout_seconds')) is not int or not 10 <= cfg['timeout_seconds'] <= 3600:
        raise local_state.Block('timeout_seconds must be 10..3600')
    roles = cfg.get('roles')
    if not isinstance(roles, dict) or set(roles) != set(local_state.ROLES):
        raise local_state.Block('Unknown or missing role')
    for setting in roles.values():
        if not isinstance(setting, dict) or set(setting) != {'provider', 'model', 'effort'}:
            raise local_state.Block('Invalid role configuration')
        provider_name = setting['provider']
        if not isinstance(provider_name, str) or (
            not registry.has(provider_name)
            if registry is not None
            else not local_state.IDENTIFIER_RE.fullmatch(provider_name)
        ):
            raise local_state.Block(f'Unknown provider: {provider_name}')
        model = setting['model']
        if model is not None and (
            not isinstance(model, str)
            or not local_state.TOKEN_RE.fullmatch(model)
            or model == 'default'
        ):
            raise local_state.Block('Invalid model ID')
        effort = setting['effort']
        if effort is not None and (
            not isinstance(effort, str)
            or not local_state.TOKEN_RE.fullmatch(effort)
            or effort == 'default'
        ):
            raise local_state.Block('Invalid effort for provider')

    router.validate_routing(cfg, registry, structural_only=registry is None)
    if cfg.setdefault('automation', 'manual') not in ('manual', 'auto'):
        raise local_state.Block('Automation must be manual or auto')
    return cfg


def effort_warnings(
    cfg: dict[str, Any],
    registry: providers.ProviderRegistry,
) -> list[str]:
    """Return advisory warnings for syntactically valid efforts not in an adapter's known set."""
    warnings: list[str] = []
    for role in local_state.ROLES:
        role_cfg = cfg['roles'][role]
        provider_name = role_cfg['provider']
        known = registry.supported_efforts(provider_name)
        known_text = ', '.join(sorted(known))
        base_effort = role_cfg.get('effort')
        if isinstance(base_effort, str) and base_effort not in known:
            warnings.append(
                f"Unrecognized effort {base_effort!r} for role '{role}' "
                f"(base, provider '{provider_name}'; known: {known_text}). "
                'It will still be passed to the provider CLI.'
            )
        for tier_name in local_state.TIERS:
            tier_effort = cfg['routing']['tiers'].get(tier_name, {}).get(role, {}).get('effort')
            if isinstance(tier_effort, str) and tier_effort not in known:
                warnings.append(
                    f"Unrecognized effort {tier_effort!r} for role '{role}' "
                    f"(tier '{tier_name}', provider '{provider_name}'; known: {known_text}). "
                    'It will still be passed to the provider CLI.'
                )
    return warnings


def load_config(
    cfg_path: Path,
    registry: providers.ProviderRegistry | None = None,
) -> dict[str, Any]:
    """Load and validate config; pass registry=None for structural check without loading custom providers."""
    try:
        raw = local_state.read_file(cfg_path, CONFIG_LIMIT)
        cfg = local_state.decode_json(raw)
    except (OSError, ValueError) as exc:
        raise local_state.Block(f'Unsafe/missing config: {exc}') from exc
    return validate_config(cfg, registry)


def save_config(cfg_path: Path, cfg: dict[str, Any]) -> None:
    local_state.write_json(
        cfg_path,
        cfg,
        replace=True,
        limit=CONFIG_LIMIT,
        mode=0o644,
        indent=2,
    )


def _apply_profile_assignments(
    cfg: dict[str, Any],
    assignments: dict[str, str],
    registry: providers.ProviderRegistry,
) -> None:
    """Set all roles to CLI defaults with portable tier effort settings."""
    for role, provider in assignments.items():
        cfg['roles'][role] = {'provider': provider, 'model': None, 'effort': None}
    cfg['routing']['tiers'] = {
        tier: {
            role: {'effort': effort if effort in registry.supported_efforts(provider) else None}
            for role, provider in assignments.items()
        }
        for tier, effort in (('economy', 'low'), ('balanced', 'medium'), ('quality', 'high'))
    }


def apply_single_profile(
    cfg: dict[str, Any],
    provider_name: str,
    registry: providers.ProviderRegistry,
) -> str:
    if not registry.has(provider_name):
        raise local_state.Block(f'Unknown provider: {provider_name}')
    _apply_profile_assignments(cfg, dict.fromkeys(local_state.ROLES, provider_name), registry)
    profile_name = f'{provider_name}-only'
    cfg['profile'] = profile_name
    cfg['routing'].pop('pair', None)
    return profile_name


def apply_pair_profile(
    cfg: dict[str, Any],
    implementer_provider: str,
    reviewer_provider: str,
    registry: providers.ProviderRegistry,
    *,
    profile_name: str = 'mixed',
) -> str:
    for name in (implementer_provider, reviewer_provider):
        if not registry.has(name):
            raise local_state.Block(f'Unknown provider: {name}')
    if implementer_provider == reviewer_provider:
        raise local_state.Block('Pair profile requires two distinct providers')
    assignments = {
        'architect': implementer_provider,
        'implementer': implementer_provider,
        'test-strategist': implementer_provider,
        'reviewer': reviewer_provider,
        'documentation': reviewer_provider,
        'mr-reviewer': reviewer_provider,
    }
    _apply_profile_assignments(cfg, assignments, registry)
    cfg['profile'] = profile_name
    cfg['routing']['pair'] = {
        'implementer': implementer_provider,
        'reviewer': reviewer_provider,
    }
    return profile_name
