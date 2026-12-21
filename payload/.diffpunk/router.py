"""Deterministic routing policy: no network or AI calls. Classifier input is advisory."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

import local_state
import providers
import stacks

TIERS = local_state.TIERS
ROLES = local_state.ROLES
TOKEN = local_state.TOKEN_RE

DEFAULT_ROUTING: dict[str, Any] = {
    'mode': 'adaptive',
    'max_ai_calls': 12,
    'tiers': {},
    'learning_enabled': True,
}
OPTIONAL_ROUTING_KEYS = frozenset({'pair'})

GENERIC_SECURITY_PATH_RE = re.compile(
    r'(^|/)(capabilities|permissions|auth|security|acl|ipc|commands)(/|\.|_|-)',
    re.I,
)
GENERIC_SECURITY_TASK_RE = re.compile(
    r'\b(ipc|permission|permissions|capability|capabilities|unsafe|'
    r'authentication|authorization|filesystem|credential|credentials|sandbox)\b',
    re.I,
)
DOCS_SENSITIVE_PATH_RE = re.compile(r'(^|/)(agents|skills|security)(/|\.|_|-)', re.I)


def validate_routing(
    cfg: dict[str, Any],
    provider_registry: providers.ProviderRegistry | None = None,
    *,
    structural_only: bool = False,
) -> dict[str, Any]:
    active_providers = (
        None if structural_only else (provider_registry or providers.load_registry())
    )
    raw = cfg.get('routing', DEFAULT_ROUTING)
    allowed_keys = set(DEFAULT_ROUTING) | set(OPTIONAL_ROUTING_KEYS)
    if not isinstance(raw, dict) or set(raw) - allowed_keys:
        raise ValueError('Invalid routing keys')
    routing = {**DEFAULT_ROUTING, **raw}
    cfg['routing'] = routing

    if routing['mode'] not in ('adaptive', 'economy', 'balanced', 'quality', 'classic'):
        raise ValueError('Invalid routing mode')
    if type(routing['max_ai_calls']) is not int or not 1 <= routing['max_ai_calls'] <= 50:
        raise ValueError('max_ai_calls must be 1..50')
    if type(routing['learning_enabled']) is not bool:
        raise ValueError('Invalid learning policy')
    if 'pair' in routing:
        pair = routing['pair']
        if (
            not isinstance(pair, dict)
            or set(pair) != {'implementer', 'reviewer'}
            or not all(
                isinstance(v, str)
                and (
                    active_providers.has(v)
                    if active_providers is not None
                    else bool(local_state.IDENTIFIER_RE.fullmatch(v))
                )
                for v in pair.values()
            )
            or pair['implementer'] == pair['reviewer']
        ):
            raise ValueError('Invalid provider pair configuration')

    if not isinstance(routing['tiers'], dict) or set(routing['tiers']) - set(TIERS):
        raise ValueError('Invalid tier map')
    for tier_roles in routing['tiers'].values():
        if not isinstance(tier_roles, dict) or set(tier_roles) - set(ROLES):
            raise ValueError('Unknown tier role')
        for setting in tier_roles.values():
            if not isinstance(setting, dict) or set(setting) - {'model', 'effort'}:
                raise ValueError('Tier overrides only model/effort')
            model = setting.get('model')
            effort = setting.get('effort')
            if model is not None and (
                not isinstance(model, str) or not TOKEN.fullmatch(model) or model == 'default'
            ):
                raise ValueError('Invalid tier model')
            if effort is not None and (
                not isinstance(effort, str) or not TOKEN.fullmatch(effort) or effort == 'default'
            ):
                raise ValueError('Invalid tier effort')
    return routing


def classification(raw: Any) -> dict[str, Any]:
    data = {} if raw is None else raw
    if not isinstance(data, dict):
        raise ValueError('Classification must be a JSON object')
    defaults: dict[str, Any] = {
        'task_type': 'unknown',
        'complexity': 'medium',
        'risk': 'medium',
        'confidence': 'low',
        'ui_change': False,
        'security_sensitive': False,
        'architectural_change': False,
        'documentation_change': False,
    }
    if set(data) - set(defaults):
        raise ValueError('Unknown classification field')
    merged = {**defaults, **data}
    enums = {
        'task_type': {'unknown', 'docs', 'test', 'bugfix', 'feature', 'refactor'},
        'complexity': {'low', 'medium', 'high'},
        'risk': {'low', 'medium', 'high'},
        'confidence': {'low', 'medium', 'high'},
    }
    for key, value in merged.items():
        if key in enums:
            if not isinstance(value, str) or value not in enums[key]:
                raise ValueError(f'Invalid classification: {key}')
        elif type(value) is not bool:
            raise ValueError(f'Expected boolean: {key}')
    return merged


def select_setting(cfg: dict[str, Any], role: str, tier: str) -> dict[str, Any]:
    base = dict(cfg['roles'][role])
    override = cfg['routing']['tiers'].get(tier, {}).get(role, {})
    return {**base, **override}


def browser_scripts(paths: Iterable[str]) -> set[str]:
    return stacks.browser_scripts(paths)


def detect_stacks(
    paths: Iterable[str],
    browser: set[str] | None = None,
    stack_registry: stacks.StackRegistry | None = None,
) -> list[str]:
    registry = stack_registry or stacks.load_registry()
    return registry.detect_stacks(paths, browser)


def sensitive_code(
    path: str,
    added_text: str,
    stack_registry: stacks.StackRegistry | None = None,
) -> bool:
    registry = stack_registry or stacks.load_registry()
    return registry.sensitive_code(path, added_text)


def _matches_manifest(path: str, names: tuple[str, ...]) -> bool:
    basename = path.rsplit('/', 1)[-1]
    return any(
        (path.endswith(item) if item.startswith('.') or '/' in item else basename == item)
        for item in names
    )


def _evaluate_stack_signals(
    markers: dict[str, list[str]],
    write_paths: list[str],
    task: str,
    registry: stacks.StackRegistry,
) -> tuple[bool, bool, list[str], list[str]]:
    stack_security = False
    stack_quality = False
    bridges: list[str] = []
    reasons: list[str] = []

    detected_stacks = {key for values in markers.values() for key in values}
    for spec in registry.all():
        applicable = write_paths
        if spec.analyzer_hook == 'spring_config':
            applicable = [
                p for p in write_paths
                if not stacks.SPRING_CONFIG.fullmatch(p.rsplit('/', 1)[-1]) or spec.id in markers[p]
            ]
        if any(_matches_manifest(p, spec.security_manifest_files) for p in applicable):
            stack_security = True
        if any(pat.search(p) for p in applicable for pat in spec.security_path_patterns):
            stack_security = True
        if spec.id not in detected_stacks:
            continue
        bridge_hit = any(
            (spec.bridge_write_suffixes and p.endswith(spec.bridge_write_suffixes))
            or any(token in p for token in spec.bridge_write_contains)
            for p in write_paths
        )
        if bridge_hit:
            bridges.append(spec.id)
            stack_security = True
            reasons.append(f'{spec.display_name} native bridge change: mandatory Quality')
        eligible = spec.file_suffixes + spec.task_file_suffixes
        stack_write = any(p.endswith(eligible) and not p.endswith(spec.exclude_suffixes) for p in applicable)
        if stack_write and any(pat.search(task) for pat in spec.security_task_patterns):
            stack_security = True
            reasons.append(f'{spec.display_name} sensitive access signal: mandatory Quality')
        if any(pat.search(task) for pat in spec.quality_task_patterns):
            stack_quality = True
            reasons.append(f'{spec.display_name} high-complexity task signal: mandatory Quality')
    return stack_security, stack_quality, bridges, reasons


def _is_doc_only(write_paths: list[str], cls: dict[str, Any]) -> bool:
    if not write_paths:
        return False
    doc_paths = all(
        (
            path in ('readme.md', 'changelog.md')
            or (path.startswith('docs/') and path.endswith(('.md', '.rst', '.adoc')))
        )
        and not DOCS_SENSITIVE_PATH_RE.search(path)
        for path in write_paths
    )
    return (
        doc_paths
        and cls['task_type'] == 'docs'
        and cls['confidence'] == 'high'
        and cls['risk'] == 'low'
        and cls['complexity'] == 'low'
    )


def _paired_reviewer_provider(
    cfg: dict[str, Any],
    interactive: str,
) -> str | None:
    pair = cfg['routing'].get('pair')
    if isinstance(pair, dict):
        members = (pair['implementer'], pair['reviewer'])
        if interactive in members:
            return next(name for name in members if name != interactive)
    role_pair = (cfg['roles']['implementer']['provider'], cfg['roles']['reviewer']['provider'])
    if role_pair[0] != role_pair[1] and interactive in role_pair:
        return next(name for name in role_pair if name != interactive)
    return None


def route(
    cfg: dict[str, Any],
    task: str,
    writes: Iterable[str],
    files: Iterable[str],
    raw: Any = None,
    test_strategy: bool = False,
    mr_review: bool = False,
    docs: bool = False,
    interactive: str | None = None,
    refs: Iterable[str] = (),
    *,
    stack_registry: stacks.StackRegistry | None = None,
    provider_registry: providers.ProviderRegistry | None = None,
) -> dict[str, Any]:
    active_stacks = stack_registry or stacks.load_registry()
    active_providers = provider_registry or providers.load_registry()

    cls = classification(raw)
    write_list = list(writes)
    ref_list = list(refs)
    paths = [path.lower() for path in write_list]
    all_files = [path.lower() for path in [*files, *write_list]]
    reasons: list[str] = []

    browser: set[str] = set()
    detected_ids: set[str] = set()
    bridges: list[str] = []
    stack_reasons: list[str] = []
    stack_quality = stack_security = False
    write_paths = set(paths)
    for root, group in stacks.component_files(all_files).items():
        group_writes = [p for p in group if p in write_paths]
        if not group_writes:
            continue
        scripts = browser_scripts(group)
        browser.update(scripts)
        markers = active_stacks.component_markers(root, group, scripts)
        detected_ids.update(key for values in markers.values() for key in values)
        security_hit, quality_hit, linked, signals = _evaluate_stack_signals(
            markers, group_writes, task, active_stacks,
        )
        stack_security |= security_hit
        stack_quality |= quality_hit
        bridges.extend(key for key in linked if key not in bridges)
        stack_reasons.extend(reason for reason in signals if reason not in stack_reasons)
    detected = [key for key in active_stacks.ids() if key in detected_ids] or ['generic']

    security = (
        cls['security_sensitive']
        or stack_security
        or any(GENERIC_SECURITY_PATH_RE.search(path) for path in paths)
        or bool(GENERIC_SECURITY_TASK_RE.search(task))
    )
    ui_suffixes = tuple(
        suffix for spec in active_stacks.all() for suffix in spec.ui_suffixes
    )
    ui = (
        cls['ui_change']
        or bool(ref_list)
        or any(path in browser or (ui_suffixes and path.endswith(ui_suffixes)) for path in paths)
    )
    architecture = cls['architectural_change'] or len(write_list) > 5 or cls['complexity'] == 'high'
    doc_only = _is_doc_only(paths, cls)

    if security:
        reasons.append('Security-sensitive path or task: mandatory Quality and focused review')
    reasons.extend(stack_reasons)
    if architecture:
        reasons.append('Architectural or broad change: mandatory Quality')
    if cls['risk'] == 'high':
        reasons.append('Classifier high risk')

    high = security or stack_quality or architecture or cls['risk'] == 'high'
    if high:
        minimum = 'quality'
    elif (
        ui
        or cls['confidence'] != 'high'
        or cls['risk'] != 'low'
        or cls['complexity'] != 'low'
        or len(write_list) > 2
    ):
        minimum = 'balanced'
        reasons.append('UI, uncertainty, or nontrivial scope: at least Balanced')
    else:
        minimum = 'economy'
        reasons.append('High-confidence narrow low-risk task')

    mode = cfg['routing']['mode']
    if mode in ('adaptive', 'classic'):
        tier = minimum
    else:
        tier = TIERS[max(TIERS.index(mode), TIERS.index(minimum))]
    if mode == 'classic':
        tier = 'quality' if high else 'balanced'

    active_roles = ['implementer']
    if tier == 'quality' or mode == 'classic':
        active_roles.insert(0, 'architect')
    if test_strategy or tier == 'quality':
        active_roles.insert(active_roles.index('implementer'), 'test-strategist')

    automation = cfg.get('automation', 'manual')
    optional_review = (
        doc_only and tier == 'economy' and not high and not ui and not docs and not mr_review
    )
    skip_review = optional_review and automation == 'manual'
    if optional_review and not skip_review:
        reasons.append('Automatic apply requires independent review')
    if not skip_review:
        active_roles.append('reviewer')
    if docs or mode == 'classic' or cls['documentation_change']:
        active_roles.append('documentation')
    if mr_review:
        active_roles.append('mr-reviewer')

    settings = {
        role: (dict(cfg['roles'][role]) if mode == 'classic' else select_setting(cfg, role, tier))
        for role in active_roles
    }

    if interactive:
        if not active_providers.has(interactive):
            raise ValueError(f'Unknown interactive provider: {interactive}')
        settings['implementer'] = {'provider': interactive, 'model': None, 'effort': None}
        if cfg['profile'] == 'mixed' and 'reviewer' in settings:
            other = _paired_reviewer_provider(cfg, interactive)
            if other and settings['reviewer']['provider'] != other:
                settings['reviewer'] = {'provider': other, 'model': None, 'effort': None}
                reasons.append(
                    'Mixed interactive: reviewer assigned to paired provider with default model/effort'
                )
        elif (
            cfg['profile'] == 'custom'
            and 'reviewer' in settings
            and settings['reviewer']['provider'] == interactive
            and len({setting['provider'] for setting in cfg['roles'].values()}) >= 3
        ):
            # Prefer the other review gate's configured model and effort, even when
            # that gate is not active in this run. Other roles provide a fallback
            # for custom presets where both review roles use the same provider.
            alternate_role = next(
                role
                for role in ('mr-reviewer', 'test-strategist', 'architect', 'documentation', 'implementer')
                if cfg['roles'][role]['provider'] != interactive
            )
            settings['reviewer'] = (
                dict(cfg['roles'][alternate_role]) if mode == 'classic'
                else select_setting(cfg, alternate_role, tier)
            )
            reasons.append(
                f"Custom interactive: reviewer assigned to {settings['reviewer']['provider']} "
                f'using {alternate_role} settings for independent review'
            )

    if skip_review:
        reasons.append('Explicit high-confidence documentation-only task: no separate reviewer')
    if 'documentation' not in active_roles and 'reviewer' in active_roles:
        reasons.append('Documentation impact folded into independent review')
    if ui:
        reasons.append(
            'UI review checklist; visual evidence is manual/local, not an automatic screenshot gate'
        )
    if interactive:
        reasons.append('Existing interactive session is implementer; no extra implementation CLI call')
    if mode == 'classic':
        reasons.append('Classic compatibility mode')

    return {
        'automation': automation,
        'tier': tier,
        'stacks': detected,
        'bridges': bridges,
        'classification': cls,
        'active_roles': active_roles,
        'settings': settings,
        'reasons': reasons,
        'security': security,
        'stack_quality': stack_quality,
        'swift_bridge': 'swift' in bridges,
        'ui': ui,
        'interactive': interactive,
        'design_refs': ref_list,
        'max_ai_calls': cfg['routing']['max_ai_calls'],
        'estimated_initial_calls': len(active_roles) - (1 if interactive else 0),
    }


def escalation(
    cfg: dict[str, Any],
    plan: dict[str, Any],
    current: str,
) -> tuple[str, dict[str, Any]]:
    del plan
    new_tier = TIERS[min(TIERS.index(current) + 1, len(TIERS) - 1)]
    return new_tier, select_setting(cfg, 'implementer', new_tier)
