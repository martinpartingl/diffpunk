"""Local evidence index, compaction, portable history, and Wilson recommendations."""
from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import math
import os
import re
import sqlite3
import statistics
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import local_state
import router

if TYPE_CHECKING:
    from workflow import TestSpec

RUN_ID = re.compile(r'[0-9a-f]{12}')
PROJECT_ID = re.compile(r'[0-9a-f]{32}')
SHA = re.compile(r'[0-9a-f]{64}')
ROLES = local_state.ROLES
LOG_ID = re.compile(r'[0-9]{1,20}-(' + '|'.join((*ROLES, 'test')) + r')')
STATUSES = ('READY', 'RUNNING', 'WAITING_IMPLEMENTER', 'BLOCKED', 'DONE', 'APPLIED')
REASONS = (
    'all_required_gates_passed',
    'test_exit_nonzero',
    'independent_review_failed',
    'documentation_review_failed',
    'mr_review_failed',
)
FIELDS = frozenset(
    'run_id log_id role provider model reported_model effort cli_version tier cohort '
    'task_key stacks classification exit_code seconds usage outcome first_attempt reason '
    'run_status'.split()
)
USAGE_FIELDS = frozenset(
    'input_tokens cached_input_tokens output_tokens reasoning_output_tokens '
    'thinking_tokens cache_read_tokens total_tokens prompt_tokens completion_tokens '
    'cache_read_input_tokens cache_creation_input_tokens thoughts_token_count '
    'promptTokenCount candidatesTokenCount totalTokenCount cachedContentTokenCount '
    'thoughtsTokenCount'.split()
)
FORMAT = 'diffpunk-history'
LIMIT = 32 * 1024 * 1024
META_LIMIT = 4 * 1024 * 1024
MAX_RECORDS = 100_000
MAX_STACKS_PER_ROW = 32
COMPACT = 'history-compact.json'
IMPORTS = 'history-imports.json'


def cohort(
    route_plan: dict[str, Any],
    tests: list[TestSpec],
    cfg: dict[str, Any],
) -> str:
    """Hash declared task class, required gates, test commands and directories, and review settings."""
    payload = {
        'stacks': sorted(route_plan['stacks']),
        'risk': route_plan['classification']['risk'],
        'complexity': route_plan['classification']['complexity'],
        'task_type': route_plan['classification']['task_type'],
        'tier': route_plan['tier'],
        'security': route_plan['security'],
        'ui': route_plan['ui'],
        'design_refs': bool(route_plan.get('design_refs')),
        'roles': route_plan['active_roles'],
        'gates': {k: v for k, v in route_plan['settings'].items() if k != 'implementer'},
        'tests': tests,
        'profile': cfg['profile'],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def text_field(value: Any, limit: int = 256) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and all(ch.isprintable() for ch in value)
    )


def project_id(value: Any) -> bool:
    return isinstance(value, str) and bool(PROJECT_ID.fullmatch(value))


def hash_field(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA.fullmatch(value))


def _identifier_field(value: Any) -> bool:
    return isinstance(value, str) and bool(local_state.IDENTIFIER_RE.fullmatch(value))


def validate_process(obj: dict[str, Any]) -> None:
    code, seconds = obj['exit_code'], obj['seconds']
    if code is not None and (type(code) is not int or not -(2**31) <= code < 2**31):
        raise ValueError('Invalid process exit code')
    if seconds is not None and (
        type(seconds) not in (int, float) or not 0 <= seconds <= 10**9
    ):
        raise ValueError('Invalid process duration')


def validate_row(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError('Invalid history observation fields')
    for key, pattern in (('run_id', RUN_ID), ('log_id', LOG_ID)):
        if not isinstance(row[key], str) or not pattern.fullmatch(row[key]):
            raise ValueError(f'Invalid observation {key}')
    log_match = LOG_ID.fullmatch(row['log_id'])
    if row['role'] not in ROLES or log_match is None or row['role'] != log_match[1]:
        raise ValueError('History role and log ID disagree')
    if row['provider'] is not None and not _identifier_field(row['provider']):
        raise ValueError('Invalid observation provider')
    for key in ('model', 'reported_model', 'effort', 'cli_version'):
        if row[key] is not None and not text_field(row[key], 512):
            raise ValueError(f'Invalid observation {key}')
    for key, choices in (
        ('tier', local_state.TIERS),
        ('outcome', ('PASS', 'FAIL')),
        ('reason', REASONS),
    ):
        if row[key] is not None and row[key] not in choices:
            raise ValueError(f'Invalid observation {key}')
    if row['run_status'] not in STATUSES or type(row['first_attempt']) is not bool:
        raise ValueError('Invalid history status or attempt')
    for key in ('cohort', 'task_key'):
        if row[key] is not None and not hash_field(row[key]):
            raise ValueError(f'Invalid observation {key}')
    stack_list = row['stacks']
    if (
        not isinstance(stack_list, list)
        or len(stack_list) > MAX_STACKS_PER_ROW
        or any(not _identifier_field(item) for item in stack_list)
    ):
        raise ValueError('Invalid history stacks')
    if not isinstance(row['classification'], dict):
        raise ValueError('Invalid history classification')
    router.classification(row['classification'])
    validate_process(row)
    usage = row['usage']
    if usage is not None and (
        not isinstance(usage, dict)
        or any(
            k not in USAGE_FIELDS or type(v) is not int or not 0 <= v < 2**53
            for k, v in usage.items()
        )
    ):
        raise ValueError('Invalid history usage')
    return row


def safe_usage(usage: Any) -> dict[str, int] | None:
    if not isinstance(usage, dict):
        return None
    cleaned = {
        key: val
        for key, val in usage.items()
        if key in USAGE_FIELDS and type(val) is int and 0 <= val < 2**53
    }
    return cleaned or None


def read_json(path: Path, limit: int = META_LIMIT) -> Any:
    return local_state.decode_json(local_state.read_file(path, limit))


def optional_json(path: Path, limit: int = META_LIMIT) -> Any:
    try:
        return read_json(path, limit)
    except FileNotFoundError:
        return None


def observation(
    run_id: str,
    state_obj: dict[str, Any],
    log_id: str,
    request: Any,
    process: Any,
    response: Any,
) -> dict[str, Any]:
    if not isinstance(request, dict) or not isinstance(process, dict):
        raise ValueError('Malformed agent log records')
    if response is not None and not isinstance(response, dict):
        raise ValueError('Malformed response metadata')
    resp = response or {}
    route_info = state_obj.get('route', {})
    attempt = state_obj.get('learning_attempts', {}).get(log_id, {})
    row = {
        'run_id': run_id,
        'log_id': log_id,
        'role': request.get('role'),
        'provider': request.get('provider'),
        'model': request.get('requested_model'),
        'reported_model': resp.get('reported_model'),
        'effort': request.get('requested_effort'),
        'cli_version': request.get('cli_version'),
        'tier': request.get('tier'),
        'cohort': state_obj.get('learning_cohort'),
        'task_key': state_obj.get('learning_task_key'),
        'stacks': route_info.get('stacks', []),
        'classification': route_info.get('classification', {}),
        'exit_code': process.get('exit_code'),
        'seconds': process.get('seconds'),
        'usage': safe_usage(resp.get('usage')),
        'outcome': attempt.get('outcome'),
        'first_attempt': attempt.get('first_attempt', False),
        'reason': attempt.get('reason'),
        'run_status': state_obj.get('status'),
    }
    return validate_row(row)


def log_records(
    run: Path,
    state_obj: dict[str, Any],
    *,
    strict: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read the same observations for the index and for durable compaction."""
    logs = run / 'logs'
    try:
        local_state.checked_directory(logs)
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError):
        if strict:
            raise
        return [], []
    observations: list[dict[str, Any]] = []
    tests: list[dict[str, Any]] = []
    for log in sorted(logs.iterdir()):
        match = LOG_ID.fullmatch(log.name)
        if not match:
            continue
        try:
            local_state.checked_directory(log)
            req = read_json(log / 'request.json')
            process = optional_json(log / 'process.json')
            if match[1] == 'test':
                if not isinstance(req, dict) or not isinstance(req.get('argv'), list):
                    raise ValueError('Malformed test request')
                if not isinstance(process, dict):
                    raise ValueError('Missing test process metadata')
                validate_process(process)
                interrupted = process.get('timed_out_or_interrupted')
                if type(interrupted) is not bool:
                    raise ValueError('Invalid interruption status')
                tests.append({
                    'log_id': log.name,
                    'exit_code': process['exit_code'],
                    'seconds': process['seconds'],
                    'timed_out_or_interrupted': interrupted,
                })
            elif process is not None:
                row = observation(
                    run.name,
                    state_obj,
                    log.name,
                    req,
                    process,
                    optional_json(log / 'response-meta.json'),
                )
                observations.append(row)
            elif strict:
                raise ValueError('Incomplete provider log')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            if strict:
                raise
    return observations, tests


def validate_test(test: Any) -> dict[str, Any]:
    if (
        not isinstance(test, dict)
        or set(test) != {'log_id', 'exit_code', 'seconds', 'timed_out_or_interrupted'}
        or not isinstance(test['log_id'], str)
        or not re.fullmatch(r'[0-9]{1,20}-test', test['log_id'])
        or type(test['timed_out_or_interrupted']) is not bool
    ):
        raise ValueError('Invalid compact test result')
    validate_process(test)
    return test


def validate_records(
    records: Any,
    validator: Callable[[Any], dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise ValueError('Invalid history record list or record limit exceeded')
    return [validator(record) for record in records]


def read_compact(run: Path) -> dict[str, Any] | None:
    path = run / COMPACT
    obj = optional_json(path, LIMIT)
    if obj is None and not path.exists():
        return None
    if (
        not isinstance(obj, dict)
        or set(obj) != {'schema', 'run_id', 'patch_sha256', 'observations', 'tests'}
        or type(obj['schema']) is not int
        or obj['schema'] != 1
        or obj['run_id'] != run.name
        or not hash_field(obj['patch_sha256'])
    ):
        raise ValueError(f'Invalid compact history for {run.name}')
    seen: set[str] = set()
    for row in validate_records(obj['observations'], validate_row):
        if row['run_id'] != run.name or row['run_status'] != 'APPLIED' or row['log_id'] in seen:
            raise ValueError(f'Conflicting compact observation for {run.name}')
        seen.add(row['log_id'])
    for test in validate_records(obj['tests'], validate_test):
        if test['log_id'] in seen:
            raise ValueError(f'Duplicate compact log in {run.name}')
        seen.add(test['log_id'])
    return obj


def check_compaction(
    run: Path,
    state_obj: dict[str, Any],
    *,
    write: bool,
    dir_fd: int,
) -> None:
    existing = read_compact(run)
    if existing is not None:
        if existing['patch_sha256'] != state_obj['patch_sha256']:
            raise ValueError('Compact history patch identity changed')
        observations, tests = log_records(run, state_obj)
        if (
            any(row not in existing['observations'] for row in observations)
            or any(test not in existing['tests'] for test in tests)
        ):
            raise ValueError('Remaining logs differ from retained compact history')
        if write:
            os.fsync(dir_fd)
        return
    observations, tests = log_records(run, state_obj, strict=True)
    attempts = state_obj.get('learning_attempts', {})
    if not isinstance(attempts, dict) or not attempts.keys() <= {r['log_id'] for r in observations}:
        raise ValueError('Missing source metadata for recorded learning attempts')
    obj = {
        'schema': 1,
        'run_id': run.name,
        'patch_sha256': state_obj['patch_sha256'],
        'observations': observations,
        'tests': tests,
    }
    if write:
        local_state.write_json(run / COMPACT, obj, limit=LIMIT, dir_fd=dir_fd)


def local_rows(state: Path) -> Iterator[dict[str, Any]]:
    if not state.exists():
        return
    for run in sorted(state.iterdir()):
        if not RUN_ID.fullmatch(run.name):
            continue
        try:
            local_state.checked_directory(run)
        except (OSError, ValueError):
            continue
        compact = read_compact(run)
        if compact is not None:
            yield from compact['observations']
            continue
        try:
            state_obj = read_json(run / 'state.json')
        except (OSError, ValueError):
            continue
        if isinstance(state_obj, dict):
            yield from log_records(run, state_obj)[0]


def read_origin(state: Path) -> str | None:
    try:
        result = read_json(state / 'history-origin.json')
    except FileNotFoundError:
        return None
    if not project_id(result):
        raise ValueError('Invalid project history origin')
    return result


def origin(state: Path) -> str:
    result = read_origin(state)
    if result is None:
        result = uuid.uuid4().hex
        local_state.write_json(state / 'history-origin.json', result)
    return result


def applied_row(row: Any) -> dict[str, Any]:
    validated = validate_row(row)
    if validated['run_status'] != 'APPLIED':
        raise ValueError('Portable history only accepts applied observations')
    return validated


def import_entry(entry: Any) -> dict[str, Any]:
    if (
        not isinstance(entry, dict)
        or set(entry) != {'origin_project', 'received_from', 'use_for_learning', 'observation'}
        or not project_id(entry['origin_project'])
        or not project_id(entry['received_from'])
        or type(entry['use_for_learning']) is not bool
    ):
        raise ValueError('Invalid imported history provenance')
    applied_row(entry['observation'])
    return entry


def portable_entry(entry: Any) -> dict[str, Any]:
    if (
        not isinstance(entry, dict)
        or set(entry) != {'origin_project', 'observation'}
        or not project_id(entry['origin_project'])
    ):
        raise ValueError('Invalid portable history provenance')
    applied_row(entry['observation'])
    return entry


def record_id(row: dict[str, Any]) -> tuple[str, str]:
    return row['run_id'], row['log_id']


def entry_id(entry: dict[str, Any]) -> tuple[str, str, str]:
    return entry['origin_project'], *record_id(entry['observation'])


def imports(state: Path) -> dict[tuple[str, str, str], dict[str, Any]]:
    try:
        obj = read_json(state / IMPORTS, LIMIT)
    except FileNotFoundError:
        return {}
    if (
        not isinstance(obj, dict)
        or set(obj) != {'schema', 'records'}
        or type(obj['schema']) is not int
        or obj['schema'] != 1
    ):
        raise ValueError('Invalid project import catalog')
    entries = validate_records(obj['records'], import_entry)
    result = {entry_id(entry): entry for entry in entries}
    if len(result) != len(entries):
        raise ValueError('Duplicate entry in project import catalog')
    return result


def with_provenance(
    row: dict[str, Any],
    project: str,
    source: str,
    received_from: str | None = None,
    use_for_learning: bool = True,
) -> dict[str, Any]:
    return {
        **row,
        'origin_project': project,
        'source': source,
        'received_from': received_from,
        'use_for_learning': use_for_learning,
    }


def _sync_sqlite(db: Path, live: dict[tuple[str, str], dict[str, Any]]) -> None:
    """Incrementally reconcile local observations into the SQLite index."""
    for suffix in ('', '-journal', '-wal', '-shm'):
        path = db.with_name(db.name + suffix)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not local_state.regular(info):
            raise ValueError(f'Unsafe history database file: {path.name}')

    with contextlib.closing(sqlite3.connect(db)) as conn:
        with conn:
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('Unsupported history index version')
            conn.execute('PRAGMA trusted_schema=OFF')
            objects = conn.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if objects and objects != [('table', 'observations')]:
                raise ValueError('Unexpected objects in history database')
            conn.execute(
                'CREATE TABLE IF NOT EXISTS observations '
                '(run_id TEXT, log_id TEXT, data TEXT NOT NULL, PRIMARY KEY(run_id, log_id))'
            )
            cols = [
                (col[1], col[2], col[3], col[5])
                for col in conn.execute('PRAGMA table_info(observations)')
            ]
            if cols != [('run_id', 'TEXT', 0, 1), ('log_id', 'TEXT', 0, 2), ('data', 'TEXT', 1, 0)]:
                raise ValueError('Unexpected history database table definition')

            existing = {
                (run_id, log_id): blob
                for run_id, log_id, blob in conn.execute(
                    'SELECT run_id, log_id, data FROM observations'
                )
            }
            desired = {
                key: json.dumps(row, sort_keys=True) for key, row in live.items()
            }
            removed = [key for key in existing if key not in desired]
            upserts = [
                (key[0], key[1], blob)
                for key, blob in sorted(desired.items())
                if existing.get(key) != blob
            ]
            if removed:
                conn.executemany(
                    'DELETE FROM observations WHERE run_id = ? AND log_id = ?',
                    removed,
                )
            if upserts:
                conn.executemany(
                    'INSERT OR REPLACE INTO observations VALUES (?, ?, ?)',
                    upserts,
                )
            if version != 1:
                conn.execute('PRAGMA user_version=1')


def read_observations(state: Path) -> list[dict[str, Any]]:
    """Read local and imported observations without creating state files or writing SQLite."""
    if not state.exists():
        return []
    project = read_origin(state) or '0' * 32
    foreign = imports(state)
    live = {record_id(row): row for row in local_rows(state)}
    data = [
        with_provenance(row, project, 'local')
        for _, row in sorted(live.items())
    ]
    data.extend(
        with_provenance(
            entry['observation'],
            entry['origin_project'],
            'imported',
            entry['received_from'],
            entry['use_for_learning'],
        )
        for _, entry in sorted(foreign.items())
        if entry['origin_project'] != project
    )
    return data


def sync(state: Path) -> list[dict[str, Any]]:
    project = origin(state)
    foreign = imports(state)
    live = {record_id(row): row for row in local_rows(state)}
    _sync_sqlite(state / 'history.sqlite3', live)
    data = [
        with_provenance(row, project, 'local')
        for _, row in sorted(live.items())
    ]
    data.extend(
        with_provenance(
            entry['observation'],
            entry['origin_project'],
            'imported',
            entry['received_from'],
            entry['use_for_learning'],
        )
        for _, entry in sorted(foreign.items())
        if entry['origin_project'] != project
    )
    return data


def export_history(state: Path, *, output: str | None = None) -> dict[str, Any]:
    if output is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.json', output):
        raise ValueError('Output must be a simple .json filename in state/exports')
    data = sync(state)
    records = [
        {
            'origin_project': row['origin_project'],
            'observation': {key: row[key] for key in FIELDS},
        }
        for row in data
        if row['run_status'] == 'APPLIED'
    ]
    envelope = {
        'format': FORMAT,
        'schema': 1,
        'exporter_project': origin(state),
        'records': records,
    }
    if len(records) > MAX_RECORDS or len(json.dumps(envelope, indent=2).encode('utf-8')) + 1 > LIMIT:
        raise ValueError('Export exceeds the portable format limit')
    if output is None:
        return envelope
    folder = local_state.checked_directory(state / 'exports', create=True)
    local_state.write_json(folder / output, envelope, limit=LIMIT)
    return {'exported': len(records), 'file': f'.diffpunk/state/exports/{output}'}


def import_history(
    state: Path,
    source: Path,
    *,
    use_for_learning: bool = False,
) -> dict[str, int]:
    envelope = read_json(source, LIMIT)
    if (
        not isinstance(envelope, dict)
        or set(envelope) != {'format', 'schema', 'exporter_project', 'records'}
        or envelope['format'] != FORMAT
        or type(envelope['schema']) is not int
        or envelope['schema'] != 1
        or not project_id(envelope['exporter_project'])
    ):
        raise ValueError('Unsupported or invalid history export')
    records = validate_records(envelope['records'], portable_entry)
    project = read_origin(state)
    current: dict[tuple[str, str], dict[str, Any]] | None = None
    foreign = imports(state)
    result = {'imported': 0, 'duplicates': 0, 'learning_enabled': 0}

    for incoming in records:
        key = entry_id(incoming)
        row = incoming['observation']
        previous = foreign.get(key)
        local: dict[str, Any] | None = None
        if key[0] == project:
            if current is None:
                current = {record_id(r): r for r in local_rows(state)}
            local = current.get(record_id(row))
        if local is not None or previous is not None:
            stored = previous['observation'] if previous else local
            if stored != row:
                raise ValueError(f'Conflicting history observation: {"/".join(key)}')
            result['duplicates'] += 1
            if previous and use_for_learning and not previous['use_for_learning']:
                foreign[key] = {**previous, 'use_for_learning': True}
                result['learning_enabled'] += 1
            continue
        if key[0] == project:
            raise ValueError('Import cannot introduce observations under the local project identity')
        foreign[key] = {
            **incoming,
            'received_from': envelope['exporter_project'],
            'use_for_learning': use_for_learning,
        }
        result['imported'] += 1

    if result['imported'] or result['learning_enabled']:
        if len(foreign) > MAX_RECORDS:
            raise ValueError('Project import record limit exceeded')
        origin(state)
        local_state.write_json(
            state / IMPORTS,
            {'schema': 1, 'records': list(foreign.values())},
            replace=True,
            limit=LIMIT,
        )
    return result


def interval(success: int, total: int) -> tuple[float, float]:
    """Wilson 95% score interval for descriptive screening, not causal inference."""
    proportion = success / total
    z = 1.96
    z2 = z * z
    denom = 1.0 + z2 / total
    mid = (proportion + z2 / (2.0 * total)) / denom
    half = z * math.sqrt(proportion * (1.0 - proportion) / total + z2 / (4.0 * total * total)) / denom
    return max(0.0, mid - half), min(1.0, mid + half)


def summarize(data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = collections.defaultdict(list)
    for row in data:
        groups[(row['role'], row['provider'], row['model'], row['effort'])].append(row)
    summary: list[dict[str, Any]] = []
    for key, rows in sorted(groups.items(), key=lambda item: str(item[0])):
        durations = [r['seconds'] for r in rows if isinstance(r['seconds'], (int, float))]
        summary.append({
            'role': key[0],
            'provider': key[1],
            'requested_model': key[2],
            'effort': key[3],
            'calls': len(rows),
            'sources': dict(collections.Counter(r.get('source', 'local') for r in rows)),
            'gate_passes': sum(r['outcome'] == 'PASS' for r in rows),
            'gate_failures': sum(r['outcome'] == 'FAIL' for r in rows),
            'process_failures': sum(r['exit_code'] != 0 for r in rows),
            'reported_models': sorted(
                {r['reported_model'] for r in rows if isinstance(r['reported_model'], str)}
            ),
            'median_seconds': statistics.median(durations) if durations else None,
            'usage_available': sum(r['usage'] is not None for r in rows),
        })
    return summary


def recommend(
    data: list[dict[str, Any]],
    cohort_key: str,
    current: dict[str, Any],
    min_samples: int = 10,
) -> dict[str, Any]:
    if not current.get('model') or not current.get('effort'):
        return {
            'status': 'insufficient',
            'reason': 'Explicit model and effort required for a comparison; provider defaults can change',
        }
    groups: dict[tuple[str, str, str, bool], dict[str, dict[str, Any]]] = collections.defaultdict(dict)
    for row in data:
        if (
            not row.get('use_for_learning', True)
            or row['role'] != 'implementer'
            or row['cohort'] != cohort_key
            or row['provider'] != current['provider']
            or not row['first_attempt']
            or row['outcome'] not in ('PASS', 'FAIL')
            or row['exit_code'] != 0
            or not row['model']
            or not row['effort']
            or not row['cli_version']
            or not row.get('task_key')
        ):
            continue
        if row['reported_model'] not in (None, row['model']):
            continue
        group_key = (
            row['model'],
            row['effort'],
            row['cli_version'],
            row['reported_model'] is not None,
        )
        groups[group_key].setdefault(row['task_key'], row)

    samples: list[dict[str, Any]] = []
    for (model, effort, version, reported), unique_rows in groups.items():
        values = list(unique_rows.values())
        total = len(values)
        successes = sum(r['outcome'] == 'PASS' for r in values)
        lo, hi = interval(successes, total)
        samples.append({
            'model': model,
            'effort': effort,
            'cli_version': version,
            'identity': 'provider-reported match' if reported else 'requested only; unverified',
            'n': total,
            'passed': successes,
            'wilson95': [round(lo, 4), round(hi, 4)],
        })

    baselines = [
        sample
        for sample in samples
        if (sample['model'], sample['effort']) == (current['model'], current['effort'])
        and sample['n'] >= min_samples
    ]
    choices: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for base in baselines:
        for candidate in samples:
            if (
                (candidate['model'], candidate['effort']) == (base['model'], base['effort'])
                or candidate['n'] < min_samples
                or candidate['cli_version'] != base['cli_version']
                or candidate['identity'] != base['identity']
            ):
                continue
            if candidate['wilson95'][0] > base['wilson95'][1]:
                choices.append((candidate, base))

    result: dict[str, Any] = {
        'status': 'no_recommendation',
        'samples': samples,
        'min_samples_per_setting': min_samples,
        'warning': (
            'Observational first-attempt gate results, not causal or human-rated quality. '
            'No automatic changes.'
        ),
    }
    if choices:
        best_candidate, best_base = max(
            choices,
            key=lambda pair: pair[0]['wilson95'][0] - pair[1]['wilson95'][1],
        )
        result.update(status='recommendation', suggested=best_candidate, baseline=best_base)
    return result
