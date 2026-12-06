"""Tests for storage inventory, conservative pruning, compaction, and portable history."""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture

sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
import history  # noqa: E402
import local_state  # noqa: E402
import storage  # noqa: E402


class ProjectTests(WorkspaceFixture):
    def applied(self, **kw: Any) -> Path:
        self.call('on')
        self.start(**kw)
        run, _ = self.last()
        self.call('apply', run.name, '--confirm')
        return run

    def cleanup_run(self, *args: str, **kw: Any) -> dict[str, Any]:
        return json.loads(
            self.call('cleanup', '--older-than', '0s', '--keep-last', '0', *args, **kw).stdout
        )

    def transfer_file(self, envelope: dict[str, Any], name: str = 'transfer.json') -> Path:
        result = self.base / name
        result.write_text(json.dumps(envelope), encoding='utf-8')
        return result

    def destination(self, name: str) -> tuple[Path, Callable[..., Any]]:
        repo = self.base / name
        repo.mkdir()
        self.run_cmd('git', '-C', str(repo), 'init', '-q', '--template=')
        self.run_cmd(sys.executable, str(ROOT / 'install.py'), str(repo), '--install')

        def call(*args: str, **kw: Any) -> Any:
            return self.run_cmd(sys.executable, str(repo / '.diffpunk/diffpunk.py'), *args, **kw)

        return repo / '.diffpunk/state', call

    def test_inventory_and_default_dry_run_do_not_create_state(self) -> None:
        self.assertFalse(self.state.exists())
        report = json.loads(self.call('storage').stdout)
        self.assertGreater(report['bytes_by_category']['installed'], 0)
        self.assertEqual(report['total_bytes'], sum(report['bytes_by_category'].values()))
        self.assertEqual(json.loads(self.call('cleanup').stdout)['mode'], 'dry-run')
        self.call('cleanup', '--apply', '--dry-run', ok=False)
        self.call('cleanup', '--older-than', '30months', ok=False)
        self.call('cleanup', '--keep-last', '-1', ok=False)
        self.assertFalse(self.state.exists())

    def test_real_pruning_compacts_repair_and_test_evidence_before_deletion(self) -> None:
        run = self.applied(mode='repair')
        baseline = run / 'baseline'
        candidates = sorted(run.glob('candidate-*'))
        self.assertEqual(len(candidates), 2)
        original = json.loads(self.call('history', '--details').stdout)
        original_export = json.loads(self.call('history', 'export').stdout)
        patch_bytes = (run / 'change.patch').read_bytes()
        src_bytes = (self.repo / 'parity.py').read_bytes()
        inventory = json.loads(self.call('storage').stdout)
        self.assertGreater(inventory['bytes_by_category']['logs'], 0)
        self.assertGreater(inventory['bytes_by_task'][run.name], 0)
        preview = self.cleanup_run('--dry-run')
        self.assertGreater(preview['planned_bytes'], 0)
        self.assertFalse((run / history.COMPACT).exists())
        self.assertTrue(baseline.exists())
        applied = self.cleanup_run('--apply')
        self.assertEqual(applied['artifacts'], preview['artifacts'])
        self.assertEqual(applied['removed_bytes'], preview['planned_bytes'])
        self.assertFalse(baseline.exists(), json.dumps(applied))
        self.assertFalse((run / 'logs').exists(), json.dumps(applied))
        self.assertTrue(all(not p.exists() for p in candidates), json.dumps(applied))
        self.assertEqual((run / 'change.patch').read_bytes(), patch_bytes)
        self.assertEqual((self.repo / 'parity.py').read_bytes(), src_bytes)
        data = json.loads((run / history.COMPACT).read_text(encoding='utf-8'))
        self.assertEqual([x['exit_code'] for x in data['tests']], [1, 0])
        (self.state / 'history.sqlite3').unlink()
        self.assertEqual(json.loads(self.call('history', '--details').stdout), original)
        self.assertEqual(json.loads(self.call('history', 'export').stdout), original_export)
        self.assertEqual(self.cleanup_run('--apply')['removed_bytes'], 0)

    def test_completion_and_retention_are_independent(self) -> None:
        self.call('on')
        self.call('history')
        now = time.time()
        repo_state = {'version': local_state.VERSION, 'status': 'APPLIED', 'phase': 'APPLIED'}

        def create(n: int, when: float, **overrides: Any) -> Path:
            run = self.state / f'{n:012x}'
            run.mkdir()
            (run / 'logs').mkdir()
            (run / 'change.patch').write_bytes(b'test patch')
            obj: dict[str, Any] = {
                **repo_state,
                'applied_at': when,
                'patch_sha256': hashlib.sha256(b'test patch').hexdigest(),
                **overrides,
            }
            storage.remember(run, obj, 'logs')
            (run / 'state.json').write_text(json.dumps(obj), encoding='utf-8')
            return run

        older = create(1, now - 60 * 86400)
        newest_older = create(2, now - 40 * 86400)
        pending = create(3, now - 90 * 86400, status='DONE', phase='DONE')
        blocked = create(4, now - 90 * 86400, status='BLOCKED')
        running = create(5, now - 90 * 86400, status='RUNNING')
        waiting = create(6, now - 90 * 86400, status='WAITING_IMPLEMENTER')
        ready = create(7, now - 90 * 86400, status='READY')
        changed = create(8, now - 90 * 86400)
        (changed / 'change.patch').write_text('unmatched patch', encoding='utf-8')
        ambiguous = create(9, now - 90 * 86400, handoff={'dir': 'pending'})
        report = json.loads(
            self.call('cleanup', '--apply', '--older-than', '30d', '--keep-last', '1').stdout
        )
        self.assertEqual([x['path'] for x in report['artifacts']], [f'{older.name}/logs'])
        recent = create(10, now - 5)
        report = json.loads(
            self.call('cleanup', '--apply', '--older-than', '30d', '--keep-last', '0').stdout
        )
        self.assertEqual([x['path'] for x in report['artifacts']], [f'{newest_older.name}/logs'])
        for run in (pending, blocked, running, waiting, ready, changed, ambiguous, recent):
            self.assertTrue((run / 'logs').is_dir())
            self.assertTrue((run / 'change.patch').is_file())
            self.assertFalse((run / history.COMPACT).exists())

    def test_user_paths_nested_links_unknown_artifacts_and_tracked_files_are_protected(self) -> None:
        run = self.applied(mode='repair')
        # Select real candidates BEFORE creating the unknown user-created candidate directory.
        one, two = sorted(run.glob('candidate-*'))
        user = self.repo / 'personal.txt'
        user.write_text('leave me alone', encoding='utf-8')
        unknown = run / ('candidate-' + 'e' * 32)
        unknown.mkdir()
        (unknown / 'personal.txt').write_text('user-created directory', encoding='utf-8')
        (run / 'baseline' / 'added.txt').write_text('user-created file', encoding='utf-8')
        os.link(user, one / 'linked.txt')
        original = sorted((run / 'logs').glob('*/stdout'))[0]
        self.git('add', '-f', str(original))
        report = self.cleanup_run('--apply')
        self.assertEqual(len(report['artifacts']), 1, json.dumps(report))
        self.assertEqual(report['artifacts'][0]['path'], f'{run.name}/{two.name}')
        self.assertTrue((run / 'baseline' / 'added.txt').exists())
        self.assertTrue((one / 'linked.txt').exists())
        self.assertTrue((unknown / 'personal.txt').exists())
        self.assertTrue(original.exists())
        bogus = self.state / '999999999999'
        bogus.symlink_to(self.repo, target_is_directory=True)
        other = self.state / 'outside'
        other.symlink_to(self.base, target_is_directory=True)
        inventory = json.loads(self.call('storage').stdout)
        self.assertGreaterEqual(inventory['skipped_entries']['symlinks'], 2)
        self.assertGreaterEqual(inventory['skipped_entries']['hard_links'], 1)
        self.cleanup_run('--apply')
        self.assertTrue(bogus.is_symlink())
        self.assertEqual(user.read_text(encoding='utf-8'), 'leave me alone')

    def test_hard_links_are_not_counted_in_total_bytes(self) -> None:
        run = self.applied()
        before = json.loads(self.call('storage').stdout)
        external = self.base / 'external.bin'
        external.write_bytes(b'X' * 4096)
        os.link(external, run / 'hardlinked.bin')
        after = json.loads(self.call('storage').stdout)
        self.assertEqual(after['total_bytes'], before['total_bytes'])
        self.assertEqual(after['skipped_entries']['hard_links'], 1)

    def test_symlinked_artifact_and_controller_lock_are_refused(self) -> None:
        run = self.applied()
        baseline = run / 'baseline'
        held = run / 'held-baseline'
        baseline.rename(held)
        baseline.symlink_to(held, target_is_directory=True)
        report = self.cleanup_run('--apply')
        self.assertIn(f'{run.name}/baseline', [x['path'] for x in report['protected']])
        self.assertTrue(baseline.is_symlink())
        self.assertTrue((held / 'parity.py').exists())
        (self.state / 'lock').unlink()
        (self.state / 'lock').symlink_to(self.repo / 'unrelated.txt')
        self.call('storage', ok=False)
        self.call('cleanup', '--apply', ok=False)
        self.assertEqual((self.repo / 'unrelated.txt').read_text(encoding='utf-8'), 'original')

    def test_operation_lock_excludes_upgrade_cleanup_and_history_writes(self) -> None:
        run = self.applied()
        with (self.state / 'lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for args in (
                ('storage',),
                ('cleanup', '--dry-run'),
                ('cleanup', '--apply'),
                ('history',),
                ('history', 'export'),
            ):
                result = self.call(*args, ok=False)
                self.assertIn('Another controller operation', result.stderr)
            self.run_cmd(
                sys.executable,
                str(ROOT / 'install.py'),
                str(self.repo),
                '--upgrade',
                '--install',
                ok=False,
            )
        self.assertTrue((run / 'logs').exists())
        self.assertGreater(self.cleanup_run('--apply')['removed_bytes'], 0)

    def test_compaction_failure_prevents_all_deletion(self) -> None:
        run = self.applied()
        with patch.object(
            history.local_state,
            'write_json',
            side_effect=OSError('simulated disk failure'),
        ):
            report = storage.cleanup(self.state, apply=True, older_than=0, keep_last=0, tracked=set())
        self.assertEqual(report['removed_bytes'], 0)
        self.assertTrue(report['errors'])
        self.assertTrue((run / 'baseline').is_dir())
        self.assertTrue((run / 'logs').is_dir())

    def test_interrupted_prune_retains_history_and_can_retry_an_untouched_artifact(self) -> None:
        run = self.applied()
        prior = json.loads(self.call('history', '--details').stdout)
        real_prune = storage.prune

        def fail_on_logs(fd: int, name: str, entries: Any) -> None:
            self.assertTrue((run / history.COMPACT).exists())
            if name == 'logs':
                raise OSError('simulated interruption before removing logs')
            real_prune(fd, name, entries)

        with patch.object(storage, 'prune', side_effect=fail_on_logs):
            report = storage.cleanup(self.state, apply=True, older_than=0, keep_last=0, tracked=set())
        self.assertTrue(report['errors'], json.dumps(report))
        self.assertFalse((run / 'baseline').exists(), json.dumps(report))
        self.assertTrue((run / 'logs').exists())
        self.assertEqual(json.loads(self.call('history', '--details').stdout), prior)
        self.assertGreater(self.cleanup_run('--apply')['removed_bytes'], 0)
        self.assertFalse((run / 'logs').exists())

    def test_new_user_file_during_deletion_is_never_swept_up(self) -> None:
        run = self.applied()
        baseline = run / 'baseline'
        entries, _ = storage.tree(baseline)
        original_unlink = os.unlink

        def add_during_first_unlink(path: Any, **kw: Any) -> None:
            extra = baseline / 'new-user-file'
            if not extra.exists():
                extra.write_text('keep even during cleanup', encoding='utf-8')
            original_unlink(path, **kw)

        fd = os.open(run, storage.local_state.DIR_FLAGS)
        try:
            with patch.object(storage.os, 'unlink', side_effect=add_during_first_unlink):
                with self.assertRaises((OSError, ValueError)):
                    storage.prune(fd, 'baseline', entries)
        finally:
            os.close(fd)
        self.assertEqual(
            (baseline / 'new-user-file').read_text(encoding='utf-8'),
            'keep even during cleanup',
        )

    def test_interactive_copy_only_after_submission_and_apply(self) -> None:
        self.call('on')
        self.start(extra=('--interactive', 'codex'))
        run, state = self.last()
        handoff = run / state['handoff']['dir']
        self.assertFalse(self.cleanup_run('--apply')['artifacts'])
        (handoff / 'parity.py').write_text('def is_even(n):\n    return n % 2 == 0\n', encoding='utf-8')
        self.call('submit', run.name, *CONSENT_ALL)
        self.assertFalse(self.cleanup_run('--apply')['artifacts'])
        self.call('apply', run.name, '--confirm')
        self.cleanup_run('--apply')
        self.assertFalse(handoff.exists())

    def test_export_import_duplicates_provenance_and_database_rebuild(self) -> None:
        run = self.applied()
        result = json.loads(self.call('history', 'export', '--output', 'sample.json').stdout)
        self.assertGreater(result['exported'], 0)
        transfer = self.repo / result['file']
        self.assertEqual(transfer.stat().st_mode & 0o777, 0o600)
        self.call('history', 'export', '--output', 'sample.json', ok=False)
        self.call('history', 'export', '--output', '../other.json', ok=False)
        self.assertNotIn('Implement parity', transfer.read_text(encoding='utf-8'))
        data = json.loads(transfer.read_text(encoding='utf-8'))
        destination, dest = self.destination('other')
        first = json.loads(dest('history', 'import', str(transfer)).stdout)
        self.assertEqual(first['imported'], result['exported'])
        again = json.loads(dest('history', 'import', str(transfer)).stdout)
        self.assertEqual(again['duplicates'], first['imported'])
        rows = json.loads(dest('history', '--details').stdout)
        self.assertEqual({r['run_id'] for r in rows}, {run.name})
        self.assertEqual({r['origin_project'] for r in rows}, {data['exporter_project']})
        self.assertEqual({r['received_from'] for r in rows}, {data['exporter_project']})
        self.assertEqual({r['source'] for r in rows}, {'imported'})
        self.assertFalse(any(r['use_for_learning'] for r in rows))
        (destination / 'history.sqlite3').unlink()
        self.assertEqual(json.loads(dest('history', '--details').stdout), rows)
        forwarded = json.loads(dest('history', 'export').stdout)
        self.assertNotEqual(forwarded['exporter_project'], data['exporter_project'])
        self.assertEqual(forwarded['records'], data['records'])
        _, third_cli = self.destination('third')
        forward_file = self.transfer_file(forwarded, 'forwarded.json')
        third_cli('history', 'import', str(forward_file))
        self.assertEqual(
            {r['received_from'] for r in json.loads(third_cli('history', '--details').stdout)},
            {forwarded['exporter_project']},
        )
        self.assertEqual(
            json.loads(self.call('history', 'import', str(forward_file)).stdout)['duplicates'],
            first['imported'],
        )
        opt_in = json.loads(dest('history', 'import', str(transfer), '--use-for-learning').stdout)
        self.assertEqual(opt_in['learning_enabled'], first['imported'])
        self.assertTrue(all(r['use_for_learning'] for r in json.loads(dest('history', '--details').stdout)))

    def test_invalid_and_conflicting_import_leave_catalog_unchanged(self) -> None:
        self.applied()
        envelope = json.loads(self.call('history', 'export').stdout)
        dest_state, dest = self.destination('invalid')
        source = self.transfer_file(envelope)
        dest('history', 'import', str(source))
        before = (dest_state / history.IMPORTS).read_bytes()
        for change in ('schema', 'fields', 'status', 'conflict', 'number'):
            with self.subTest(change=change):
                variant = copy.deepcopy(envelope)
                row = variant['records'][0]['observation']
                if change == 'schema':
                    variant['schema'] = True
                elif change == 'fields':
                    row['filename'] = '../../outside'
                elif change == 'status':
                    row['run_status'] = 'DONE'
                elif change == 'conflict':
                    row['seconds'] = 9999
                    extra = copy.deepcopy(variant['records'][0])
                    extra['observation']['run_id'] = 'a' * 12
                    variant['records'].insert(0, extra)
                else:
                    row['seconds'] = float('nan')
                dest('history', 'import', str(self.transfer_file(variant)), ok=False)
                self.assertEqual((dest_state / history.IMPORTS).read_bytes(), before)
        source.write_text('{"schema":1,"schema":1}', encoding='utf-8')
        dest('history', 'import', str(source), ok=False)
        self.assertEqual((dest_state / history.IMPORTS).read_bytes(), before)

    def test_export_does_not_follow_symlinked_directory_or_import_file(self) -> None:
        self.applied()
        (self.state / 'exports').symlink_to(self.base, target_is_directory=True)
        self.call('history', 'export', '--output', 'outside.json', ok=False)
        self.assertFalse((self.base / 'outside.json').exists())
        direct = self.transfer_file(json.loads(self.call('history', 'export').stdout))
        indirect = direct.with_name('symlink.json')
        indirect.symlink_to(direct)
        self.call('history', 'import', str(indirect), ok=False)

    def test_unsafe_history_database_is_untouched(self) -> None:
        self.call('on')
        self.call('history')
        target = self.base / 'other.sqlite3'
        link = self.state / 'history.sqlite3'
        link.unlink()
        target.write_bytes(b'untouched')
        link.symlink_to(target)
        self.call('history', ok=False)
        self.assertEqual(target.read_bytes(), b'untouched')
        link.unlink()
        with sqlite3.connect(link) as db:
            db.execute('CREATE TABLE personal(data TEXT)')
            db.execute("INSERT INTO personal VALUES ('keep')")
        original = link.read_bytes()
        self.call('history', ok=False)
        self.assertEqual(link.read_bytes(), original)


class LearningProvenanceTests(unittest.TestCase):
    def test_imported_results_require_explicit_learning_opt_in(self) -> None:
        def row(n: int, model: str, outcome: str, imported: bool) -> dict[str, Any]:
            return {
                'role': 'implementer',
                'cohort': 'same',
                'provider': 'codex',
                'first_attempt': True,
                'outcome': outcome,
                'exit_code': 0,
                'model': model,
                'effort': 'medium',
                'reported_model': None,
                'cli_version': 'one',
                'task_key': str(n),
                'use_for_learning': not imported,
            }

        observations = [row(i, 'a', 'FAIL', False) for i in range(20)]
        imported = [row(i + 100, 'b', 'PASS', True) for i in range(20)]
        cfg = {'provider': 'codex', 'model': 'a', 'effort': 'medium'}
        self.assertEqual(
            history.recommend(observations + imported, 'same', cfg)['status'],
            'no_recommendation',
        )
        for entry in imported:
            entry['use_for_learning'] = True
        self.assertEqual(
            history.recommend(observations + imported, 'same', cfg)['status'],
            'recommendation',
        )
