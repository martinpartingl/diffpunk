#!/usr/bin/env python3
"""Project-local cooperative multi-agent development controller."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterable
from copy import deepcopy
from functools import partial
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

ENTRY = Path(os.path.abspath(__file__))
if ENTRY.is_symlink() or ENTRY.parent.is_symlink():
    sys.exit('BLOCKED: Controller symlink refused')

import config_store  # noqa: E402
import git_ops  # noqa: E402
import history  # noqa: E402
import inspect_project  # noqa: E402
import local_state  # noqa: E402
import preset_store  # noqa: E402
import providers  # noqa: E402
import router  # noqa: E402
import stacks  # noqa: E402
import storage  # noqa: E402
import workflow  # noqa: E402

VERSION = local_state.VERSION
Block = local_state.Block
ROOT = ENTRY.parent.parent.resolve()
BASE = ROOT / '.diffpunk'
CFG = BASE / 'config.json'
STATE = BASE / 'state'
SKILL = ROOT / '.agents/skills/diffpunk/SKILL.md'

BUILTIN_PROVIDERS = providers.BUILTIN_NAMES


def _requested_custom_providers(
    cfg: dict[str, Any],
    extra: tuple[str, ...] = (),
) -> tuple[str, ...]:
    referenced: set[str] = {
        role['provider']
        for role in cfg.get('roles', {}).values()
        if isinstance(role, dict) and isinstance(role.get('provider'), str)
    }
    pair = cfg.get('routing', {}).get('pair')
    if isinstance(pair, dict):
        referenced.update(val for val in pair.values() if isinstance(val, str))
    referenced.update(name for name in extra if name)
    return tuple(sorted(name for name in referenced if name not in BUILTIN_PROVIDERS))


def _load_providers_for_names(names: Iterable[str]) -> providers.ProviderRegistry:
    custom = tuple(
        sorted(
            {
                name
                for name in names
                if name and name not in BUILTIN_PROVIDERS
            }
        )
    )
    return providers.load_registry(
        BASE,
        include_custom=False,
        custom_names=custom if custom else None,
    )


def _load_providers_for_config(
    cfg: dict[str, Any],
    extra: tuple[str, ...] = (),
) -> providers.ProviderRegistry:
    custom = _requested_custom_providers(cfg, extra)
    registry = providers.load_registry(
        BASE,
        include_custom=False,
        custom_names=custom if custom else None,
    )
    config_store.validate_config(cfg, registry)
    return registry


def git(cwd: Path, *args: str, offline: bool = False) -> bytes:
    return git_ops.git(ROOT, cwd, *args, offline=offline)


def config(provider_registry: providers.ProviderRegistry | None = None) -> dict[str, Any]:
    return config_store.load_config(CFG, provider_registry)


def save_config(cfg: dict[str, Any]) -> None:
    config_store.save_config(CFG, cfg)


def get_run(task_id: str) -> tuple[Path, dict[str, Any]]:
    if not re.fullmatch(r'[0-9a-f]{12}', task_id):
        raise Block('Invalid task ID')
    run = STATE / task_id
    if run.is_symlink() or not run.is_dir():
        raise Block('Unknown task')
    return run, history.read_json(run / 'state.json')


def check_consent(args: argparse.Namespace, *, automatic: bool) -> None:
    if not args.allow_tests:
        raise Block('Explicit --allow-tests required to execute the approved validation commands')
    if not automatic and not args.allow_data_sharing:
        raise Block('Explicit --allow-data-sharing required in manual mode')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=VERSION)
    sub = parser.add_subparsers(dest='cmd', required=True)

    for name in ('on', 'off', 'doctor', 'roles', 'providers', 'storage'):
        sub.add_parser(name)

    q = sub.add_parser('stacks', help='List and validate loaded technology stacks')
    q.add_argument('--check', action='store_true', help='Validate all built-in and custom stacks')

    q = sub.add_parser('status')
    q.add_argument('--id')

    q = sub.add_parser('automation', help='Show or change the project automation policy')
    q.add_argument('value', nargs='?', choices=('manual', 'auto'))

    q = sub.add_parser(
        'profile',
        help='Select provider profile and reset role model/effort pins',
        description=(
            'Select mixed, <provider>-only, single <provider>, or pair <impl> <reviewer>. '
            'Resets all role model/effort pins and restores basic tier efforts.'
        ),
    )
    q.add_argument('spec', nargs='+')

    q = sub.add_parser('role')
    q.add_argument('name', choices=local_state.ROLES)
    q.add_argument('--provider')
    q.add_argument('--model')
    q.add_argument('--effort')
    q.add_argument('--tier', choices=local_state.TIERS)

    q = sub.add_parser('mode')
    q.add_argument('name', choices=('adaptive', 'economy', 'balanced', 'quality', 'classic'))

    q = sub.add_parser('budget')
    q.add_argument('max_ai_calls', type=int)

    q = sub.add_parser('learning')
    q.add_argument('value', choices=('on', 'off'))

    q = sub.add_parser('history')
    q.add_argument('--details', action='store_true')
    transfer = q.add_subparsers(dest='history_cmd')
    export = transfer.add_parser('export')
    export.add_argument('--output', metavar='NAME.json')
    imp = transfer.add_parser('import')
    imp.add_argument('file', type=Path)
    imp.add_argument('--use-for-learning', action='store_true')

    sub.add_parser('inspect', help='Write a private technology and validation report from Git HEAD')

    q = sub.add_parser('cleanup')
    confirm = q.add_mutually_exclusive_group()
    confirm.add_argument('--dry-run', action='store_true', help='Preview changes (default)')
    confirm.add_argument(
        '--apply',
        action='store_true',
        help='Remove listed artifacts after preserving evidence',
    )
    q.add_argument('--older-than', type=storage.duration, default='30d', metavar='AGE')
    q.add_argument('--keep-last', type=storage.retention, default=5, metavar='N')

    q = sub.add_parser('preset', help='Manage named model/effort/provider presets in .diffpunk/presets/')
    preset_sub = q.add_subparsers(dest='preset_cmd', required=True)
    preset_sub.add_parser('list', help='List available project-local presets')
    pshow = preset_sub.add_parser('show', help='Show JSON contents of a named preset')
    pshow.add_argument('name')
    psave = preset_sub.add_parser('save', help='Save current role/tier setup as a named preset')
    psave.add_argument('name')
    psave.add_argument('--description', help='Optional short description for preset list')
    psave.add_argument('--force', action='store_true', help='Overwrite existing preset file')
    puse = preset_sub.add_parser('use', help='Preview or apply a named preset or external preset file')
    puse.add_argument('name', nargs='?', help='Preset name from .diffpunk/presets/<name>.json')
    puse.add_argument('--file', type=Path, help='Path to an external preset JSON file')
    puse.add_argument('--apply', action='store_true', help='Write preset changes to .diffpunk/config.json')
    pdel = preset_sub.add_parser('delete', help='Delete a named preset from .diffpunk/presets/')
    pdel.add_argument('name')

    for action in ('start', 'plan'):
        q = sub.add_parser(action)
        q.add_argument('--task', required=True)
        q.add_argument('--scope', action='append', required=True)
        q.add_argument('--write', action='append', required=True)
        q.add_argument(
            '--test',
            action='append',
            required=action == 'start',
            default=[],
            metavar='JSON_SPEC',
            help='JSON argv array or {"cwd":"subdir","argv":[...]} within the scoped snapshot',
        )
        q.add_argument(
            '--test-env',
            action='append',
            default=[],
            metavar='VAR',
            help='Explicitly allow forwarding this environment variable to local --test commands',
        )
        q.add_argument('--classification')
        q.add_argument('--interactive')
        preset_override = q.add_mutually_exclusive_group()
        preset_override.add_argument(
            '--preset',
            metavar='NAME',
            help='Use a named preset from .diffpunk/presets/<NAME>.json for this run only',
        )
        preset_override.add_argument(
            '--preset-file',
            type=Path,
            metavar='PATH',
            help='Use an external preset JSON file for this run only',
        )
        q.add_argument(
            '--mode',
            choices=('adaptive', 'economy', 'balanced', 'quality', 'classic'),
            help='Override routing.mode for this run only',
        )
        q.add_argument('--design-ref', action='append', default=[])
        q.add_argument(
            '--commit-lang',
            choices=('en', 'cs'),
            default=None,
            help='Preferred language for the optional implementer commit message proposal',
        )
        q.add_argument(
            '--commit-conventional',
            action='store_true',
            help='Prefer Conventional Commits syntax for the implementer commit message proposal',
        )
        for flag in (
            '--test-strategy',
            '--mr-review',
            '--documentation',
            '--allow-data-sharing',
            '--allow-tests',
        ):
            q.add_argument(flag, action='store_true')

    for action in ('resume', 'submit'):
        q = sub.add_parser(action)
        q.add_argument('id')
        q.add_argument('--allow-data-sharing', action='store_true')
        q.add_argument('--allow-tests', action='store_true')
        if action == 'submit':
            q.add_argument(
                '--commit-subject',
                default=None,
                help='Optional commit subject proposal for the submitted interactive change',
            )
            q.add_argument(
                '--commit-body',
                default=None,
                help='Optional commit body proposal for the submitted interactive change',
            )

    q = sub.add_parser('apply')
    q.add_argument('id')
    q.add_argument('--confirm', action='store_true')
    return parser


def _is_read_only(args: argparse.Namespace) -> bool:
    if args.cmd in (
        'storage',
        'status',
        'roles',
        'doctor',
        'providers',
        'stacks',
        'plan',
    ):
        return True
    if args.cmd == 'cleanup' and not args.apply:
        return True
    if args.cmd == 'preset':
        if args.preset_cmd in ('list', 'show'):
            return True
        if args.preset_cmd == 'use' and not args.apply:
            return True
    return args.cmd == 'automation' and args.value is None


def _handle_profile(
    args: argparse.Namespace,
    cfg: dict[str, Any],
    provider_registry: providers.ProviderRegistry,
) -> None:
    spec = args.spec
    if len(spec) == 1 and spec[0] == 'mixed':
        label = config_store.apply_pair_profile(
            cfg,
            config_store.DEFAULT_PAIR['implementer'],
            config_store.DEFAULT_PAIR['reviewer'],
            provider_registry,
            profile_name='mixed',
        )
    elif len(spec) == 1 and spec[0].endswith('-only'):
        label = config_store.apply_single_profile(
            cfg,
            spec[0].removesuffix('-only'),
            provider_registry,
        )
    elif len(spec) == 2 and spec[0] == 'single':
        label = config_store.apply_single_profile(cfg, spec[1], provider_registry)
    elif len(spec) == 3 and spec[0] == 'pair':
        label = config_store.apply_pair_profile(
            cfg,
            spec[1],
            spec[2],
            provider_registry,
            profile_name='mixed',
        )
    else:
        raise Block(
            'Use `profile mixed`, `profile <provider>-only`, `profile single <provider>`, '
            'or `profile pair <implementer_provider> <reviewer_provider>`'
        )
    save_config(cfg)
    print(label)


def _handle_role(
    args: argparse.Namespace,
    cfg: dict[str, Any],
    provider_registry: providers.ProviderRegistry,
) -> None:
    role_cfg = cfg['roles'][args.name]
    if args.tier and args.provider:
        raise Block('Tier overrides cannot change provider')
    if args.provider:
        if not provider_registry.has(args.provider):
            raise Block(f'Unknown provider: {args.provider}')
        if args.provider != role_cfg['provider']:
            role_cfg.update(provider=args.provider, model=None, effort=None)
            for tier_map in cfg['routing']['tiers'].values():
                tier_map.pop(args.name, None)
    target = (
        cfg['routing']['tiers'].setdefault(args.tier, {}).setdefault(args.name, {})
        if args.tier
        else role_cfg
    )
    for key in ('model', 'effort'):
        value = getattr(args, key)
        if value is not None:
            target[key] = None if value == 'default' else value
            if not args.tier:
                for tier_map in cfg['routing']['tiers'].values():
                    tier_map.get(args.name, {}).pop(key, None)
    if role_cfg['model'] is not None and not local_state.TOKEN_RE.fullmatch(role_cfg['model']):
        raise Block('Invalid model ID')
    if role_cfg['effort'] is not None and not local_state.TOKEN_RE.fullmatch(role_cfg['effort']):
        raise Block('Invalid effort')
    if args.provider:
        cfg['profile'] = 'custom'
    router.validate_routing(cfg, provider_registry)
    save_config(cfg)
    if args.effort is not None and target.get('effort') is not None:
        known = provider_registry.supported_efforts(role_cfg['provider'])
        if target['effort'] not in known:
            scope = f"tier '{args.tier}'" if args.tier else 'base'
            print(
                f"WARNING: Unrecognized effort {target['effort']!r} for role '{args.name}' "
                f"({scope}, provider '{role_cfg['provider']}'; known: {', '.join(sorted(known))}). "
                'It will still be passed to the provider CLI.',
                file=sys.stderr,
            )
    print(json.dumps(target))


def _handle_preset(args: argparse.Namespace, cfg: dict[str, Any]) -> None:
    if args.preset_cmd == 'list':
        print(json.dumps(preset_store.list_presets(BASE, cfg), indent=2))
        return
    if args.preset_cmd == 'show':
        path = preset_store.resolve_preset_path(BASE, args.name)
        print(json.dumps(preset_store.load_preset_file(path), indent=2))
        return
    if args.preset_cmd == 'save':
        saved = preset_store.save_preset(
            BASE,
            args.name,
            cfg,
            description=args.description,
            force=args.force,
        )
        print(f'Saved preset {args.name!r} to {saved}')
        return
    if args.preset_cmd == 'delete':
        removed = preset_store.delete_preset(BASE, args.name)
        print(f'Deleted preset {args.name!r} ({removed})')
        return
    if args.preset_cmd == 'use':
        if bool(args.name) == bool(args.file):
            raise Block('Specify either a preset name or --file PATH (not both)')
        path = (
            preset_store.resolve_preset_path(BASE, args.name)
            if args.name
            else Path(os.path.abspath(args.file))
        )
        preset_obj = preset_store.load_preset_file(path)
        preset_roles = preset_obj['roles']
        provider_registry = _load_providers_for_names(
            preset_store.resulting_providers(cfg, preset_roles)
        )
        updated = preset_store.apply_to_config(cfg, preset_roles, provider_registry)
        for warning in config_store.effort_warnings(updated, provider_registry):
            print(f'WARNING: {warning}', file=sys.stderr)
        if cfg == updated:
            print('Project already matches the requested preset.')
            return
        print(f'Project {ROOT}')
        changes = preset_store.format_changes(cfg, updated, list(preset_roles))
        for line in changes:
            print(line)
        if not changes:
            print('Only explicit inherited fields or profile metadata will be updated.')
        pending = preset_store.resumable_runs(STATE, updated)
        if pending:
            reason = 'Applying this preset would block resuming tasks: ' + ', '.join(pending)
            if args.apply:
                raise Block(reason)
            print(reason)
        if args.apply:
            save_config(updated)
            print('Preset saved to .diffpunk/config.json.')
        else:
            print('Dry run. Pass --apply to write changes.')


def _resolve_run_config(
    args: argparse.Namespace,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], providers.ProviderRegistry, dict[str, Any] | None]:
    preset_obj: dict[str, Any] | None = None
    overrides: dict[str, Any] = {}
    if args.preset:
        preset_path = preset_store.resolve_preset_path(BASE, args.preset)
        preset_obj = preset_store.load_preset_file(preset_path)
        overrides['preset'] = args.preset
    elif args.preset_file:
        preset_path = Path(os.path.abspath(args.preset_file))
        preset_obj = preset_store.load_preset_file(preset_path)
        overrides['preset_file'] = str(preset_path)

    if preset_obj is not None:
        needed = list(preset_store.resulting_providers(cfg, preset_obj['roles']))
        if args.interactive:
            needed.append(args.interactive)
        provider_registry = _load_providers_for_names(needed)
        effective_cfg = preset_store.apply_to_config(
            deepcopy(cfg),
            preset_obj['roles'],
            provider_registry,
        )
        for warning in config_store.effort_warnings(effective_cfg, provider_registry):
            print(f'WARNING: {warning}', file=sys.stderr)
    else:
        extra = (args.interactive,) if args.interactive else ()
        provider_registry = _load_providers_for_config(cfg, extra)
        effective_cfg = deepcopy(cfg)
    if args.mode:
        effective_cfg['routing']['mode'] = args.mode
        router.validate_routing(effective_cfg, provider_registry)
        overrides['mode'] = args.mode
    return effective_cfg, provider_registry, (overrides or None)


def _handle_start_or_plan(
    args: argparse.Namespace,
    cfg: dict[str, Any],
    provider_registry: providers.ProviderRegistry,
    stack_registry: stacks.StackRegistry,
    run_overrides: dict[str, Any] | None = None,
) -> None:
    automatic = cfg['automation'] == 'auto'
    if args.cmd == 'start':
        check_consent(args, automatic=automatic)
    scopes = [git_ops.safe_path(item) for item in args.scope]
    writes = [git_ops.safe_path(item) for item in args.write]
    tests = [workflow.parse_test_spec(local_state.decode_json_text(item)) for item in args.test]
    test_env = [workflow.validate_test_env_name(name) for name in args.test_env]
    if not args.task.strip() or len(args.task) > 12_000:
        raise Block('Task must be 1..12000 chars')
    if args.interactive:
        if not provider_registry.has(args.interactive):
            raise Block(f'Unknown interactive provider: {args.interactive}')
        if cfg['profile'].endswith('-only') and args.interactive != cfg['profile'].removesuffix('-only'):
            raise Block('Interactive provider contradicts single-provider profile')

    head, baseline = git_ops.source_baseline(ROOT, scopes, writes)
    workflow.validate_test_cwds(tests, baseline)
    refs = [git_ops.safe_path(item) for item in args.design_ref]
    if any(ref not in baseline for ref in refs):
        raise Block('Design references must be committed files in approved scope')

    raw_cls = local_state.decode_json_text(args.classification) if args.classification else None
    plan = router.route(
        cfg,
        args.task,
        writes,
        baseline,
        raw_cls,
        args.test_strategy,
        args.mr_review,
        args.documentation,
        args.interactive,
        refs,
        stack_registry=stack_registry,
        provider_registry=provider_registry,
    )
    cohort_key = history.cohort(plan, tests, cfg)
    if cfg['routing']['learning_enabled'] and not args.interactive:
        impl_setting = plan['settings']['implementer']
        if impl_setting.get('model') and impl_setting.get('effort'):
            rows = (
                history.read_observations(STATE)
                if args.cmd == 'plan'
                else history.sync(STATE)
            )
            plan['historical_recommendation'] = history.recommend(rows, cohort_key, impl_setting)
        else:
            plan['historical_recommendation'] = history.recommend([], cohort_key, impl_setting)

    if run_overrides:
        plan['overrides'] = dict(run_overrides)

    if args.cmd == 'plan':
        print(json.dumps(plan, indent=2))
        return
    if plan['estimated_initial_calls'] > plan['max_ai_calls']:
        raise Block('Initial workflow exceeds AI call budget')

    for provider_name in sorted(
        {
            setting['provider']
            for role, setting in plan['settings'].items()
            if not (role == 'implementer' and args.interactive)
        }
    ):
        provider_registry.check_cli(provider_name)

    commit_message_prefs = {
        'language': args.commit_lang or 'en',
        'conventional': bool(args.commit_conventional),
    }

    run, state_obj = workflow.initialize_run(
        ROOT,
        STATE,
        task=args.task,
        scopes=scopes,
        writes=writes,
        tests=tests,
        test_env=test_env,
        head=head,
        baseline=baseline,
        cfg=cfg,
        plan=plan,
        mr_review=args.mr_review,
        cohort_key=cohort_key,
        run_overrides=run_overrides,
        commit_message_prefs=commit_message_prefs,
    )
    print('Run ID:', run.name, flush=True)
    with local_state.lock_run(run) as attempt_id:
        state_obj['attempt_id'] = attempt_id
        workflow.pipeline(
            ROOT,
            STATE,
            run,
            state_obj,
            automatic=automatic,
            provider_registry=provider_registry,
            stack_registry=stack_registry,
        )


def _profile_requested_providers(spec: list[str]) -> tuple[str, ...]:
    if len(spec) == 1 and spec[0].endswith('-only'):
        return (spec[0].removesuffix('-only'),)
    if len(spec) == 2 and spec[0] == 'single':
        return (spec[1],)
    if len(spec) == 3 and spec[0] == 'pair':
        return (spec[1], spec[2])
    return ()


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    os.umask(0o077)
    if Path(git(ROOT, 'rev-parse', '--show-toplevel').decode('utf-8').strip()).resolve() != ROOT:
        raise Block('Install at Git root')

    with local_state.lock_state(STATE, read_only=_is_read_only(args)):
        if args.cmd == 'providers':
            provider_registry = providers.load_registry(BASE, include_custom=True)
            for warning in provider_registry.warnings:
                print(f'WARNING: {warning}', file=sys.stderr)
            print(json.dumps(provider_registry.describe(), indent=2))
            return
        if args.cmd == 'stacks':
            stack_registry = stacks.load_registry(BASE)
            print(json.dumps(stack_registry.describe(), indent=2))
            return
        if args.cmd == 'storage':
            print(json.dumps(storage.inventory(BASE, STATE, SKILL), indent=2))
            return
        if args.cmd == 'inspect':
            stack_registry = stacks.load_registry(BASE)
            print(
                json.dumps(
                    inspect_project.report(
                        ROOT,
                        STATE,
                        partial(git, offline=True),
                        stack_registry=stack_registry,
                    ),
                    indent=2,
                )
            )
            return
        if args.cmd == 'cleanup':
            prefix = '.diffpunk/state/'
            tracked = {
                name[len(prefix) :]
                for name in git(ROOT, 'ls-files', '-z', '--', prefix)
                .decode('utf-8', errors='surrogateescape')
                .split('\0')
                if name.startswith(prefix)
            }
            report = storage.cleanup(
                STATE,
                apply=args.apply,
                older_than=args.older_than,
                keep_last=args.keep_last,
                tracked=tracked,
            )
            print(json.dumps(report, indent=2))
            if report['errors']:
                raise Block('Cleanup did not finish for every planned artifact; see report')
            return

        # Structural validation first; custom provider Python modules are never imported here.
        cfg = config(None)
        if args.cmd in ('on', 'off'):
            cfg['enabled'] = args.cmd == 'on'
            save_config(cfg)
            print(args.cmd.upper())
            return
        if args.cmd == 'automation':
            if args.value is not None:
                cfg['automation'] = args.value
                save_config(cfg)
            print('Automation:', cfg['automation'])
            if cfg['automation'] == 'auto':
                print(
                    'New runs share their explicit scope with configured agents '
                    'and apply after tests and independent review.'
                )
            return
        if args.cmd == 'profile':
            provider_registry = _load_providers_for_config(
                cfg,
                _profile_requested_providers(args.spec),
            )
            _handle_profile(args, cfg, provider_registry)
            return
        if args.cmd == 'history':
            if args.details and args.history_cmd:
                raise Block('--details is for local history display')
            if args.history_cmd == 'export':
                result: Any = history.export_history(STATE, output=args.output)
            elif args.history_cmd == 'import':
                result = history.import_history(
                    STATE,
                    args.file,
                    use_for_learning=args.use_for_learning,
                )
            else:
                data = history.sync(STATE)
                result = data if args.details else history.summarize(data)
            print(json.dumps(result, indent=2))
            return
        if args.cmd == 'learning':
            cfg['routing']['learning_enabled'] = args.value == 'on'
            save_config(cfg)
            print(
                f'Historical recommendations: {args.value} '
                '(never changes configuration automatically)'
            )
            return
        if args.cmd in ('mode', 'budget'):
            if args.cmd == 'mode':
                cfg['routing']['mode'] = args.name
            else:
                cfg['routing']['max_ai_calls'] = args.max_ai_calls
            router.validate_routing(cfg, structural_only=True)
            save_config(cfg)
            print(json.dumps(cfg['routing'], indent=2))
            return
        if args.cmd == 'role':
            extra = (args.provider,) if args.provider else ()
            provider_registry = _load_providers_for_config(cfg, extra)
            _handle_role(args, cfg, provider_registry)
            return
        if args.cmd == 'roles':
            print(json.dumps({'base': cfg['roles'], 'tiers': cfg['routing']['tiers']}, indent=2))
            return
        if args.cmd == 'preset':
            _handle_preset(args, cfg)
            return
        if args.cmd == 'status':
            if args.id:
                print(json.dumps(get_run(args.id)[1], indent=2))
            else:
                print(json.dumps(cfg, indent=2))
                runs = (
                    sorted(
                        entry.name
                        for entry in STATE.iterdir()
                        if not entry.is_symlink()
                        and entry.is_dir()
                        and re.fullmatch(r'[0-9a-f]{12}', entry.name)
                    )
                    if STATE.is_dir()
                    else []
                )
                print('Runs:', ', '.join(runs))
            return
        if args.cmd == 'doctor':
            provider_registry = _load_providers_for_config(cfg)
            print('Project:', ROOT, 'enabled:', cfg['enabled'])
            errors: list[str] = []
            for provider_name in sorted({role['provider'] for role in cfg['roles'].values()}):
                try:
                    print(provider_name, provider_registry.check_cli(provider_name, use_cache=False))
                except (Block, OSError, subprocess.SubprocessError) as exc:
                    errors.append(str(exc))
                    print('BLOCKED:', exc)
            for warning in config_store.effort_warnings(cfg, provider_registry):
                print('WARNING:', warning)
            print('Local flag/version checks only; authentication/model/tool access not verified.')
            if errors:
                raise Block('Doctor failed')
            return

        if not cfg['enabled'] and args.cmd != 'plan':
            raise Block('DiffPunk OFF')
        if args.cmd in ('start', 'plan'):
            if args.cmd == 'start':
                check_consent(args, automatic=cfg['automation'] == 'auto')
            effective_cfg, provider_registry, run_overrides = _resolve_run_config(args, cfg)
            stack_registry = stacks.load_registry(BASE)
            _handle_start_or_plan(
                args,
                effective_cfg,
                provider_registry,
                stack_registry,
                run_overrides=run_overrides,
            )
            return

        run, state_obj = get_run(args.id)
        if state_obj.get('version') not in local_state.TASK_VERSIONS:
            raise Block(
                'Incompatible task version; finish with original controller or start new task'
            )
        if args.cmd in ('resume', 'submit'):
            if state_obj['phase'] == 'SCOPE_REQUIRED':
                raise Block(state_obj['error'])
            automatic = (
                cfg['automation'] == 'auto' and state_obj['route'].get('automation') == 'auto'
            )
            check_consent(args, automatic=automatic)
            if (
                args.cmd == 'resume'
                and automatic
                and not state_obj.get('exhausted')
                and state_obj['status'] == 'DONE'
                and state_obj['phase'] == 'DONE'
            ):
                workflow.automatic_apply(ROOT, run, state_obj)
                return
            has_overrides = bool(state_obj.get('run_overrides'))
            if not has_overrides and (
                state_obj['config']['roles'] != cfg['roles']
                or state_obj['config']['routing'] != cfg['routing']
            ):
                raise Block('Routing configuration changed; start new task')
            effective_cfg = state_obj['config'] if has_overrides else cfg
            provider_registry = _load_providers_for_config(effective_cfg)
            if has_overrides:
                config_store.validate_config(effective_cfg, provider_registry)
            stack_registry = stacks.load_registry(BASE)
            if args.cmd == 'resume':
                if state_obj.get('exhausted'):
                    raise Block('Repair limit reached; start a new task after inspection')
                if state_obj['status'] not in ('BLOCKED', 'RUNNING', 'READY'):
                    raise Block('Run is not resumable')
            with local_state.lock_run(run) as attempt_id:
                state_obj['attempt_id'] = attempt_id
                if args.cmd == 'submit':
                    workflow.submit_handoff(
                        ROOT,
                        run,
                        state_obj,
                        stack_registry=stack_registry,
                        commit_subject=args.commit_subject,
                        commit_body=args.commit_body,
                    )
                workflow.pipeline(
                    ROOT,
                    STATE,
                    run,
                    state_obj,
                    automatic=automatic,
                    provider_registry=provider_registry,
                    stack_registry=stack_registry,
                )
            return

        if not args.confirm:
            raise Block('Inspect change.patch then pass --confirm')
        workflow.apply_run(ROOT, run, state_obj)


if __name__ == '__main__':
    try:
        main()
    except (
        Block,
        OSError,
        ValueError,
        KeyError,
        sqlite3.Error,
        RecursionError,
        subprocess.SubprocessError,
    ) as exc:
        print('BLOCKED:', exc, file=sys.stderr)
        sys.exit(2)
