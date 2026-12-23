"""Security, resilience, and edge-case regression tests."""
from __future__ import annotations

import json
import subprocess
import sys
from unittest.mock import patch

from helpers import CONSENT_ALL, ROOT, WorkspaceFixture

sys.path.insert(0, str(ROOT / 'payload/.diffpunk'))
import git_ops  # noqa: E402
import history  # noqa: E402
import local_state  # noqa: E402
import workflow  # noqa: E402


class SecurityRegressionTests(WorkspaceFixture):
    def test_duplicate_json_keys_in_verdict_are_rejected(self) -> None:
        self.call('on')
        res = self.start(mode='dup-verdict', ok=False)
        self.assertIn('strict JSON', res.stderr)
        _, state = self.last()
        self.assertEqual(state['status'], 'BLOCKED')

    def test_duplicate_json_keys_in_config_are_rejected(self) -> None:
        raw = self.config.read_text(encoding='utf-8')
        tampered = raw.replace('"enabled": false,', '"enabled": true, "enabled": false,', 1)
        self.config.write_text(tampered, encoding='utf-8')
        res = self.call('status', ok=False)
        self.assertIn('Duplicate JSON object key', res.stderr)

    def test_managed_skill_is_protected_while_other_agent_skills_remain_editable(self) -> None:
        with self.assertRaises(local_state.Block):
            git_ops.safe_path('.agents/skills/diffpunk/SKILL.md')
        with self.assertRaises(local_state.Block):
            git_ops.safe_path('.agents/skills/diffpunk')
        self.assertEqual(
            git_ops.safe_path('.agents/skills/my-project-skill/SKILL.md'),
            '.agents/skills/my-project-skill/SKILL.md',
        )
        for secret in ('.npmrc', '.pypirc', '.netrc', '.git-credentials', 'keys/id_ecdsa'):
            with self.assertRaises(local_state.Block):
                git_ops.safe_path(secret)

    def test_read_only_commands_and_plan_do_not_create_state_directory(self) -> None:
        self.assertFalse(self.state.exists())
        for args in (
            ('status',),
            ('roles',),
            ('doctor',),
            ('providers',),
            ('stacks',),
            ('storage',),
            ('plan', '--task', 'Check parity', '--scope', 'parity.py', '--write', 'parity.py'),
        ):
            self.call(*args)
            self.assertFalse(self.state.exists(), f'Command {args} unexpectedly created state/')

    def test_config_writes_preserve_0644_permissions(self) -> None:
        self.call('on')
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)
        self.call('automation', 'auto')
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o644)

    def test_failed_run_initialization_leaves_no_orphan_run_directory(self) -> None:
        self.state.mkdir(mode=0o700)
        head, baseline = git_ops.source_baseline(self.repo, ['parity.py'], ['parity.py'])
        cfg = json.loads(self.config.read_text(encoding='utf-8'))
        with patch.object(git_ops, 'init_git', side_effect=OSError('simulated init failure')):
            with self.assertRaises(OSError):
                workflow.initialize_run(
                    self.repo,
                    self.state,
                    task='Test',
                    scopes=['parity.py'],
                    writes=['parity.py'],
                    tests=[['true']],
                    head=head,
                    baseline=baseline,
                    cfg=cfg,
                    plan={'tier': 'economy', 'active_roles': ['implementer', 'reviewer']},
                    mr_review=False,
                    cohort_key='0' * 64,
                )
        self.assertEqual(list(self.state.iterdir()), [])

    def test_apply_verification_never_mutates_stored_patch_file(self) -> None:
        self.call('on')
        self.start()
        run, state = self.last()
        patch_path = run / 'change.patch'
        before_bytes = patch_path.read_bytes()
        before_ino = patch_path.stat().st_ino
        with patch.object(git_ops, 'build_patch_bytes', return_value=b'different-patch-bytes'):
            with self.assertRaisesRegex(local_state.Block, 'Patch no longer reproducible'):
                workflow.apply_run(self.repo, run, state)
        self.assertEqual(patch_path.read_bytes(), before_bytes)
        self.assertEqual(patch_path.stat().st_ino, before_ino)

    def test_manual_apply_recovers_interrupted_journal_and_verifies_result(self) -> None:
        self.call('on')
        self.start()
        run, state = self.last()
        state['apply_attempt'] = state['patch_sha256']
        (run / 'state.json').write_text(json.dumps(state), encoding='utf-8')
        self.git('apply', '--binary', str(run / 'change.patch'))
        self.call('apply', run.name, '--confirm')
        updated = json.loads((run / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual((updated['status'], updated['applied_via']), ('APPLIED', 'manual'))
        self.assertNotIn('apply_attempt', updated)

    def test_batch_read_blobs_handles_many_files_and_rejects_oversized_scope_before_loading(self) -> None:
        # 150 files exercises multi-chunk batching (> BATCH_CHUNK_OIDS=64) without pipe deadlock.
        for i in range(150):
            self.write(f'many/f_{i:03d}.py', f'X = {i}\n')
        self.commit_files('many')
        _, baseline = git_ops.source_baseline(self.repo, ['many'], ['many/f_000.py'])
        self.assertEqual(len(baseline), 150)

        # Oversized total scope is rejected via ls-tree sizes before calling _batch_read_blobs.
        with patch.object(git_ops, 'MAX_SNAPSHOT_BYTES', 100), patch.object(
            git_ops, '_batch_read_blobs', side_effect=AssertionError('should reject before reading')
        ):
            with self.assertRaisesRegex(local_state.Block, 'Scope exceeds'):
                git_ops.source_baseline(self.repo, ['many'], ['many/f_000.py'])

    def test_save_state_enforces_readable_limit_and_offloads_plan_file(self) -> None:
        self.call('on')
        self.start()
        run, state = self.last()
        self.assertTrue((run / 'plan.txt').is_file())
        self.assertEqual(state['plan_file'], 'plan.txt')
        self.assertNotIn('plan', state)
        oversized = {**state, 'blob': 'X' * (history.META_LIMIT + 100)}
        with self.assertRaises(ValueError):
            workflow.save_state(run, oversized)
        # Existing state.json remains intact and readable.
        self.assertEqual(history.read_json(run / 'state.json')['status'], 'DONE')

    def test_subprocess_output_quota_terminates_runaway_process(self) -> None:
        log = self.base / 'runaway-log'
        log.mkdir()
        cmd = [sys.executable, '-c', 'import sys; [sys.stdout.write("A"*65536) for _ in range(50)]']
        with self.assertRaisesRegex(local_state.Block, 'output exceeded'):
            workflow.run_process(
                cmd,
                self.repo,
                None,
                log,
                timeout=30,
                state_root=self.base,
                max_output_bytes=128 * 1024,
            )
        meta = json.loads((log / 'process.json').read_text(encoding='utf-8'))
        self.assertTrue(meta['output_limit_exceeded'])
        self.assertLessEqual((log / 'stdout').stat().st_size, 128 * 1024)

    def test_local_tests_strip_sensitive_env_vars_unless_explicitly_allowed(self) -> None:
        self.call('on')
        polluted_env = {
            **self.env,
            'OPENAI_API_KEY': 'secret-openai',
            'GEMINI_API_KEY': 'secret-gemini',
            'AWS_SECRET_ACCESS_KEY': 'secret-aws',
            'SSH_AUTH_SOCK': '/tmp/fake-ssh.sock',
            'CUSTOM_TEST_TOKEN': 'allowed-when-opted-in',
        }
        check_stripped = [
            sys.executable,
            '-c',
            (
                'import os, sys; '
                'assert "OPENAI_API_KEY" not in os.environ; '
                'assert "GEMINI_API_KEY" not in os.environ; '
                'assert "AWS_SECRET_ACCESS_KEY" not in os.environ; '
                'assert "SSH_AUTH_SOCK" not in os.environ; '
                'assert "CUSTOM_TEST_TOKEN" not in os.environ'
            ),
        ]
        res = subprocess.run(
            [
                sys.executable,
                str(self.ctl),
                'start',
                '--task',
                'Check env stripping',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--test',
                json.dumps(check_stripped),
                *CONSENT_ALL,
            ],
            cwd=self.repo,
            env={**polluted_env, 'FAKE_MODE': 'ok'},
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stdout + '\n' + res.stderr)

        check_opt_in = [
            sys.executable,
            '-c',
            (
                'import os; '
                'assert os.environ.get("CUSTOM_TEST_TOKEN") == "allowed-when-opted-in"; '
                'assert "OPENAI_API_KEY" not in os.environ'
            ),
        ]
        res2 = subprocess.run(
            [
                sys.executable,
                str(self.ctl),
                'start',
                '--task',
                'Check opt-in test env',
                '--scope',
                'parity.py',
                '--write',
                'parity.py',
                '--test',
                json.dumps(check_opt_in),
                '--test-env',
                'CUSTOM_TEST_TOKEN',
                *CONSENT_ALL,
            ],
            cwd=self.repo,
            env={**polluted_env, 'FAKE_MODE': 'ok'},
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(res2.returncode, 0, res2.stdout + '\n' + res2.stderr)

    def test_deleting_the_only_file_in_scope_succeeds_end_to_end(self) -> None:
        target = self.write('obsolete.txt', 'delete me\n')
        self.commit_files('obsolete.txt')
        self.call('on')
        self.call(
            'start',
            '--task',
            'Remove obsolete file',
            '--scope',
            'obsolete.txt',
            '--write',
            'obsolete.txt',
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        (run / state['handoff']['dir'] / 'obsolete.txt').unlink()
        self.call('submit', run.name, *CONSENT_ALL)
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['candidate_hash'], {})
        self.call('apply', run.name, '--confirm')
        self.assertFalse(target.exists())
        self.assertEqual(
            json.loads((run / 'state.json').read_text(encoding='utf-8'))['status'],
            'APPLIED',
        )

    def test_install_new_file_write_failure_leaves_no_partial_file(self) -> None:
        fresh_repo = self.base / 'atomic-install-repo'
        fresh_repo.mkdir()
        self.run_cmd('git', '-C', str(fresh_repo), 'init', '-q', '--template=')
        sys.path.insert(0, str(ROOT))
        import install  # noqa: E402

        orig_write = local_state.write_bytes_atomic
        calls = 0

        def fail_on_third(*args: object, **kw: object) -> None:
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError('simulated disk full')
            orig_write(*args, **kw)  # type: ignore[arg-type]

        with patch.object(install.local_state, 'write_bytes_atomic', side_effect=fail_on_third):
            with self.assertRaises(OSError):
                install.run_install(fresh_repo, do_install=True, do_upgrade=False)

        # Clean retry succeeds without any partial-file collision.
        install.run_install(fresh_repo, do_install=True, do_upgrade=False)
        self.assertTrue((fresh_repo / '.diffpunk/diffpunk.py').is_file())

    def test_parse_test_spec_normalization_and_invalid_inputs(self) -> None:
        self.assertEqual(workflow.parse_test_spec(['true']), ['true'])
        self.assertEqual(workflow.parse_test_spec({'argv': ['true']}), ['true'])
        self.assertEqual(workflow.parse_test_spec({'cwd': '.', 'argv': ['true']}), ['true'])
        for bad in (
            {'cwd': '../outside', 'argv': ['true']},
            {'cwd': '/etc', 'argv': ['true']},
            {'cwd': '.git', 'argv': ['true']},
            {'cwd': 'sub/', 'argv': ['true']},
            {'cwd': '', 'argv': ['true']},
            {'cwd': 'sub', 'argv': ['true'], 'extra': 1},
            {'cwd': 123, 'argv': ['true']},
            {'cwd': None, 'argv': ['true']},
            {'cwd': 'sub', 'argv': []},
            {'cwd': 'sub'},
            {'argv': ['true', 'bad\x00arg']},
        ):
            with self.subTest(spec=bad), self.assertRaises(local_state.Block):
                workflow.parse_test_spec(bad)

    def test_scoped_test_cwd_rejects_symlink_in_parent_path(self) -> None:
        (self.base / 'other' / 'nested').mkdir(parents=True)
        (self.repo / 'link').symlink_to(self.base / 'other', target_is_directory=True)
        with self.assertRaisesRegex(local_state.Block, 'Test working directory not in snapshot'):
            workflow.resolve_test_cwd(self.repo, 'link/nested')

    def test_plan_and_start_reject_invalid_test_cwd_before_run_creation(self) -> None:
        self.write('mobile/ios/test_feature.py', '# outside scope\n')
        self.write('mobile/ios-extra/marker', 'in scope')
        self.commit_files('mobile/ios/test_feature.py', 'mobile/ios-extra/marker')
        self.call('on')
        for action in ('plan', 'start'):
            for cwd in (None, 'missing/sub', 'parity.py', 'mobile/ios'):
                with self.subTest(action=action, cwd=cwd):
                    result = self.call(
                        action,
                        '--task', 'Implement parity',
                        '--scope', 'parity.py',
                        '--scope', 'mobile/ios-extra',
                        '--write', 'parity.py',
                        '--test', json.dumps({'cwd': cwd, 'argv': ['true']}),
                        *(CONSENT_ALL if action == 'start' else ()),
                        ok=False,
                    )
                    expected = (
                        'Test cwd must be a relative directory path'
                        if cwd is None else f'Test working directory not in snapshot: {cwd}'
                    )
                    self.assertIn(expected, result.stderr)
                    self.assertNotIn('Run ID:', result.stdout)
                    self.assertFalse(list(self.state.glob('*/state.json')))

    def test_empty_candidate_test_directory_blocks_all_tests_and_resume(self) -> None:
        target = 'mobile/ios/test_feature.py'
        self.write(target, 'import unittest\n')
        self.commit_files(target)
        self.call('on')
        self.call(
            'start',
            '--task', 'Remove obsolete test',
            '--scope', target,
            '--write', target,
            '--interactive', 'codex',
            '--test', '["true"]',
            '--test', json.dumps({
                'cwd': 'mobile/ios',
                'argv': [sys.executable, '-m', 'unittest', 'discover'],
            }),
            *CONSENT_ALL,
        )
        run, state = self.last()
        test_file = run / state['handoff']['dir'] / target
        test_file.unlink()
        self.assertTrue(test_file.parent.is_dir())
        for action in ('submit', 'resume'):
            with self.subTest(action=action):
                result = self.call(action, run.name, *CONSENT_ALL, ok=False)
                self.assertIn('Test working directory not in snapshot: mobile/ios', result.stderr)
                _, state = self.last()
                self.assertEqual((state['status'], state['phase']), ('BLOCKED', 'TEST'))
                self.assertNotIn('test_evidence', state)
                self.assertFalse(list((run / 'logs').glob('*-test')))
                self.assertFalse((run / 'change.patch').exists())

    def test_scoped_test_cwd_runs_natively_alongside_root_tests(self) -> None:
        directory = ' spaced dir '
        marker = f'{directory}/marker.txt'
        self.write(marker, 'inside-spaced')
        self.commit_files(marker)
        self.call('on')
        check_code = (
            "import pathlib; "
            "assert pathlib.Path('marker.txt').read_text(encoding='utf-8') == 'inside-spaced'; "
            "assert pathlib.Path.cwd().name == ' spaced dir '"
        )
        spec = {'cwd': directory, 'argv': [sys.executable, '-c', check_code]}
        self.start(extra=('--scope', marker, '--test', json.dumps(spec)))
        run, state = self.last()
        self.assertEqual(state['status'], 'DONE')
        self.assertEqual(state['tests'][1], spec)
        requests = [
            json.loads(p.read_text(encoding='utf-8'))
            for p in sorted((run / 'logs').glob('*-test/request.json'))
        ]
        self.assertEqual(len(requests), 2)
        self.assertNotIn('cwd', requests[0])
        self.assertEqual(requests[1]['cwd'], directory)
        prompt = next((run / 'logs').glob('*-reviewer/prompt.txt')).read_text(encoding='utf-8')
        self.assertNotIn('inside-spaced', prompt)

    def test_scoped_test_rejects_empty_executable_without_shell_fallback(self) -> None:
        self.write('component/marker', 'inside')
        self.write('gradlew', '').chmod(0o755)
        self.commit_files('component/marker', 'gradlew')
        self.call('on')
        self.call(
            'start',
            '--task', 'Implement parity',
            '--scope', 'parity.py',
            '--scope', 'component',
            '--scope', 'gradlew',
            '--write', 'parity.py',
            '--test', json.dumps({'cwd': 'component', 'argv': ['../gradlew', 'test']}),
            *CONSENT_ALL,
            ok=False,
        )
        _, state = self.last()
        self.assertEqual((state['status'], state['phase']), ('BLOCKED', 'TEST'))
        self.assertIn('../gradlew', state['error'])
        self.assertNotIn('test_evidence', state)
