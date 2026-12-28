"""Tests for static Git HEAD inspection, report protection, and custom stack templates."""
from __future__ import annotations

import fcntl
import json
from typing import Any

from helpers import WorkspaceFixture

OUT = '.diffpunk/state/inspect'


class InspectionTests(WorkspaceFixture):
    def report(self) -> tuple[dict[str, Any], dict[str, Any]]:
        result = json.loads(self.call('inspect').stdout)
        data = json.loads((self.repo / result['json']).read_text(encoding='utf-8'))
        return result, data

    def test_scans_real_components_and_suggests_custom_stacks_for_report_only_tech(self) -> None:
        self.write(
            'package.json',
            '{"scripts":{"test":"echo PRIVATE_SCRIPT_BODY","typecheck":"tsc"},"dependencies":{"vite":"1"}}',
        )
        self.write('package-lock.json', '{}')
        self.write('src-tauri/Cargo.toml', '[package]\nname="app"\nversion="0.1.0"\n')
        self.write('src-tauri/src/main.rs', 'fn main() {}\n')
        self.write('src-tauri/tauri.conf.json', '{}')
        self.write('services/worker/go.mod', 'module example.invalid/worker\n')
        self.write('services/worker/main.go', 'package main\n')
        self.write('services/server/pom.xml', '<project/>\n')
        self.write('services/server/src/App.kt', 'class App\n')
        self.write('services/jobs/mix.exs', 'defmodule MixProject do end')
        self.commit_files('package.json', 'package-lock.json', 'src-tauri', 'services')
        result, data = self.report()
        self.assertEqual(
            result['router_stacks'],
            ['rust', 'tauri', 'javascript', 'kotlin', 'maven', 'python', 'go'],
        )
        self.assertEqual(data['git_revision'], self.git('rev-parse', 'HEAD').stdout.strip())
        self.assertEqual(data['schema'], 1)
        areas = {c['path']: c for c in data['components']}
        self.assertEqual(areas['.']['checks'][0]['argv'], ['npm', 'run', 'test'])
        self.assertEqual(areas['src-tauri']['checks'][0]['argv'], ['cargo', 'test'])
        self.assertEqual(areas['services/server']['checks'][0]['argv'], ['mvn', 'test'])
        go = areas['services/worker']
        self.assertEqual(go['router_stacks'], ['go'])
        self.assertEqual(go['technologies'][0]['support'], 'router-detected')
        self.assertEqual(go['checks'][0]['argv'], ['go', 'test', './...'])
        self.assertEqual(go['checks'][0]['status'], 'found')

        suggested_ids = [item['template']['id'] for item in data['suggested_custom_stacks']]
        self.assertNotIn('go', suggested_ids)
        self.assertIn('elixir', suggested_ids)
        elixir_suggestion = next(
            item for item in data['suggested_custom_stacks'] if item['template']['id'] == 'elixir'
        )
        self.assertEqual(elixir_suggestion['target_file'], '.diffpunk/stacks/custom/elixir.json')
        self.assertIn('.ex', elixir_suggestion['template']['file_suffixes'])

        for path in (result['json'], result['markdown']):
            output = (self.repo / path).read_text(encoding='utf-8')
            self.assertNotIn('PRIVATE_SCRIPT_BODY', output)
            self.assertIn(data['git_revision'], output)
            self.git('check-ignore', '-q', '--', path)

    def test_inheritance_in_subprojects_and_conflicting_lockfiles(self) -> None:
        self.write('package.json', '{"packageManager":"pnpm@9","scripts":{}}')
        self.write('pnpm-lock.yaml', '{}')
        self.write('apps/site/package.json', '{"scripts":{"lint":"eslint","test":false}}')
        self.write('apps/conflict/package.json', '{"scripts":{"build":"build"}}')
        self.write('apps/conflict/yarn.lock', 'locked')
        self.write('apps/conflict/package-lock.json', '{}')
        self.commit_files('package.json', 'pnpm-lock.yaml', 'apps')
        _, data = self.report()
        reports = {c['path']: c['checks'] for c in data['components']}
        site = {c['label']: c for c in reports['apps/site']}
        self.assertEqual(site['lint']['argv'], ['pnpm', 'run', 'lint'])
        self.assertEqual(site['test']['status'], 'blocked')
        self.assertEqual(reports['apps/conflict'][0]['status'], 'blocked')
        self.assertEqual(reports['apps/conflict'][0]['argv'], [])

    def test_detected_library_marker_does_not_overstate_router_rules(self) -> None:
        self.write('tauri.toml', '[product]\n')
        self.commit_files('tauri.toml')
        _, data = self.report()
        tauri = next(r for r in data['components'][0]['technologies'] if r['technology'] == 'tauri')
        self.assertEqual(tauri['support'], 'report-only')
        self.assertEqual(data['router_stacks'], ['python'])

    def test_only_committed_regular_entries_and_no_provider_or_project_execution(self) -> None:
        package = self.write('package.json', '{"packageManager":"npm@11","scripts":{"test":"touch ran"}}')
        self.commit_files('package.json')
        package.write_text(
            '{"packageManager":"npm@11","scripts":{"test":"touch ran","lint":"private"}}',
            encoding='utf-8',
        )
        self.git('add', 'package.json')
        self.write('go.mod', 'module example.invalid/other\n')
        self.write('other/sources.cjs', 'module.exports = 1;\n')
        (self.repo / 'other/package.json').symlink_to(self.base / 'secrets.json')
        self.git('add', 'other/package.json')
        self.git(
            '-c',
            'user.name=Test',
            '-c',
            'user.email=test@example.invalid',
            'commit',
            '-qm',
            'A symlink only',
            '--',
            'other/package.json',
        )
        for provider in self.bin.iterdir():
            provider.write_text('#!/bin/sh\ntouch provider-ran\nexit 1\n', encoding='utf-8')
            provider.chmod(0o755)
        result, data = self.report()
        self.assertEqual([x['label'] for x in data['components'][0]['checks']], ['test'])
        self.assertEqual(data['skipped_entries']['nonregular_git_entries'], 1)
        self.assertFalse((self.repo / 'provider-ran').exists())
        self.assertFalse((self.repo / 'ran').exists())
        self.assertIn('"enabled": false', self.config.read_text(encoding='utf-8'))
        self.assertFalse((self.state / 'history.sqlite3').exists())
        self.assertTrue((self.repo / result['markdown']).exists())

    def test_repeated_inspection_updates_same_two_files_and_regenerates_new_revision(self) -> None:
        route1, data1 = self.report()
        before = (self.repo / route1['json']).stat().st_mtime_ns
        route2, _ = self.report()
        self.assertEqual(route1, route2)
        self.assertEqual(before, (self.repo / route1['json']).stat().st_mtime_ns)
        self.write('go.mod', 'module example.invalid/project\n')
        self.commit_files('go.mod')
        route3, data3 = self.report()
        self.assertNotEqual(data1['git_revision'], data3['git_revision'])
        self.assertEqual(route1['markdown'], route3['markdown'])
        self.assertEqual(route1['json'], route3['json'])
        self.assertEqual({p.name for p in (self.repo / OUT).iterdir()}, {'report.json', 'report.md'})
        inventory = json.loads(self.call('storage').stdout)
        self.assertGreater(inventory['bytes_by_category']['inspection'], 0)

    def test_invalid_or_oversized_manifest_is_reported_without_its_contents(self) -> None:
        self.write('package.json', '{"secret":"PRIVATE_PACKAGE_PAYLOAD","scripts":[]}')
        self.write('huge/package.json', 'A' * (512 * 1024 + 1))
        self.commit_files('package.json', 'huge')
        paths, data = self.report()
        self.assertEqual({w['path'] for w in data['warnings']}, {'package.json', 'huge/package.json'})
        self.assertEqual({w['status'] for w in data['warnings']}, {'blocked'})
        self.assertNotIn('PRIVATE_PACKAGE_PAYLOAD', (self.repo / paths['json']).read_text(encoding='utf-8'))

    def test_refuses_unignored_or_tracked_report_files(self) -> None:
        ignore = self.config.with_name('.gitignore')
        text = ignore.read_text(encoding='utf-8')
        ignore.write_text('', encoding='utf-8')
        self.assertIn('must be ignored', self.call('inspect', ok=False).stderr)
        self.assertFalse((self.repo / OUT).exists())
        ignore.write_text(text, encoding='utf-8')
        result, _ = self.report()
        self.git('add', '-f', result['json'])
        self.assertIn('outside the Git index', self.call('inspect', ok=False).stderr)

    def test_refuses_user_files_and_symlinks_at_output_paths(self) -> None:
        self.call('on')
        directory = self.repo / OUT
        directory.mkdir(parents=True)
        user_report = self.write(OUT + '/report.json', '{"user": true}')
        self.assertIn('file not generated by inspect', self.call('inspect', ok=False).stderr)
        self.assertEqual(user_report.read_text(encoding='utf-8'), '{"user": true}')
        self.assertFalse((directory / 'report.md').exists())
        user_report.unlink()
        sentinel = self.write('user.txt', 'preserve this')
        user_report.symlink_to(sentinel)
        self.call('inspect', ok=False)
        self.assertTrue(user_report.is_symlink())
        self.assertEqual(sentinel.read_text(encoding='utf-8'), 'preserve this')
        user_report.unlink()
        directory.rmdir()
        directory.symlink_to(self.repo, target_is_directory=True)
        self.call('inspect', ok=False)
        self.assertFalse((self.repo / 'report.md').exists())

    def test_uses_the_workflow_lock(self) -> None:
        self.call('on')
        self.call('history')
        with (self.state / 'lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertIn('Another controller operation', self.call('inspect', ok=False).stderr)
        self.assertFalse((self.repo / OUT).exists())

    def test_cjs_extension_is_recognized_as_javascript(self) -> None:
        self.write('scripts/helper.cjs', 'module.exports = {};\n')
        self.commit_files('scripts/helper.cjs')
        _, data = self.report()
        techs = {t['technology'] for t in data['components'][0]['technologies']}
        self.assertIn('javascript', techs)

    def test_wrappers_stay_inside_the_owning_build(self) -> None:
        files = {
            'g/gradlew': '', 'g/settings.gradle.kts': '', 'g/lib/build.gradle.kts': '',
            'g/other/settings.gradle': '', 'g/other/lib/build.gradle': '',
            'm/mvnw': '', 'm/pom.xml': '<project><modules><module>lib</module></modules></project>',
            'm/lib/pom.xml': '<project/>', 'm/other/pom.xml': '<project/>',
        }
        for path, content in files.items():
            f = self.write(path, content)
            if path.endswith(('gradlew', 'mvnw')):
                f.chmod(0o755)
        self.commit_files('g', 'm')
        _, report = self.report()
        checks = {area['path']: area['checks'] for area in report['components']}
        for directory, expected in (('g/lib', '../gradlew'), ('g/other/lib', 'gradle'),
                                    ('m/lib', '../mvnw'), ('m/other', 'mvn')):
            self.assertEqual(checks[directory][0]['cwd'], directory)
            self.assertEqual(checks[directory][0]['argv'], [expected, 'test'])

    def test_custom_stack_can_target_component_replace_and_suppress_builtin_checks(self) -> None:
        self.write('package.json', '{"scripts":{"test":"vitest","check":"svelte-check"}}')
        self.write('package-lock.json', '{}')
        self.write('mobile/ios/package.json', '{"scripts":{"build":"vite build"}}')
        self.write('mobile/ios/library/Cargo.toml', '[package]\nname="lib"\nversion="0.1.0"\n')
        self.write('mobile/ios/library/src/lib.rs', 'pub fn x() {}\n')
        self.write(
            'mobile/ios/library/ios/Package.swift',
            '// swift-tools-version: 5.9\nimport PackageDescription\nlet package = Package(name: "Lib", platforms: [.iOS(.v16)], targets: [.target(name: "Lib")])\n',
        )
        self.write('mobile/ios/library/ios/Sources/Lib/Lib.swift', 'struct Lib {}\n')
        self.commit_files('package.json', 'package-lock.json', 'mobile')

        custom_pack = {
            'schema': 1,
            'id': 'local-offline',
            'display_name': 'Local Offline Checks',
            'suppress_builtin_checks': [
                {'manifest': 'package.json', 'component': 'mobile/ios'},
                {'manifest': 'Cargo.toml', 'component': 'mobile/ios/library'},
            ],
            'checks': [
                {
                    'manifest': 'package.json',
                    'component': '.',
                    'label': 'offline test',
                    'argv': ['/bin/sh', '-c', 'npm ci --offline && npm run check'],
                    'basis': 'declared',
                    'replace_builtin_checks': True,
                },
                {
                    'manifest': 'Package.swift',
                    'component': 'mobile/ios/library/ios',
                    'label': 'swift parse',
                    'argv': ['/bin/sh', '-c', 'swiftc -parse Sources/Lib/Lib.swift'],
                    'basis': 'declared',
                    'replace_builtin_checks': True,
                },
            ],
        }
        pack_path = self.repo / '.diffpunk/stacks/custom/local-offline.json'
        pack_path.write_text(json.dumps(custom_pack, indent=2), encoding='utf-8')

        self.call('stacks', '--check')
        _, report = self.report()
        by_path = {c['path']: c['checks'] for c in report['components']}

        self.assertEqual([c['label'] for c in by_path['.']], ['offline test'])
        self.assertEqual(by_path['.'][0]['argv'], ['/bin/sh', '-c', 'npm ci --offline && npm run check'])
        self.assertEqual(by_path['mobile/ios'], [])
        self.assertEqual(by_path['mobile/ios/library'], [])
        self.assertEqual([c['label'] for c in by_path['mobile/ios/library/ios']], ['swift parse'])

        # Reject unsafe component path traversal in custom stack pack
        bad_pack = dict(custom_pack)
        bad_pack['suppress_builtin_checks'] = [{'manifest': 'package.json', 'component': '../escape'}]
        pack_path.write_text(json.dumps(bad_pack, indent=2), encoding='utf-8')
        res = self.call('stacks', '--check', ok=False)
        self.assertIn('Invalid stack check component path', res.stderr)

    def write_pack(self, **fields: object) -> None:
        pack = {'schema': 1, 'display_name': 'Local', **fields}
        path = self.repo / f'.diffpunk/stacks/custom/{pack["id"]}.json'
        path.write_text(json.dumps(pack), encoding='utf-8')

    def test_null_component_is_rejected_but_omission_matches_all_components(self) -> None:
        for directory in ('a', 'b'):
            self.write(f'{directory}/go.mod', f'module example.com/{directory}\n')
        self.commit_files('a', 'b')
        for field in ('checks', 'suppress_builtin_checks'):
            with self.subTest(field=field):
                entry: dict[str, Any] = {'manifest': 'GO.MOD'}
                if field == 'checks':
                    entry.update(
                        label='local', argv=['make', 'test'], basis='declared',
                        replace_builtin_checks=True,
                    )
                self.write_pack(id='local', **{field: [{**entry, 'component': None}]})
                for args in (('stacks', '--check'), ('inspect',)):
                    result = self.call(*args, ok=False)
                    self.assertIn('Invalid stack check component path', result.stderr)

                self.write_pack(id='local', **{field: [entry]})
                self.call('stacks', '--check')
                _, report = self.report()
                labels = {c['path']: [x['label'] for x in c['checks']] for c in report['components']}
                expected = ['local'] if field == 'checks' else []
                self.assertEqual(labels, {'.': [], 'a': expected, 'b': expected})

    def test_installing_suggested_stack_preserves_component_checks_and_suppressions(self) -> None:
        for directory in ('.', 'a', 'b', 'c'):
            self.write(f'{directory}/mix.exs', 'defmodule MixProject do end\n')
        self.commit_files('mix.exs', 'a', 'b', 'c')
        self.write_pack(
            id='local',
            checks=[{
                'manifest': 'mix.exs', 'component': 'a', 'label': 'test',
                'argv': ['make', 'test-a'], 'basis': 'declared', 'replace_builtin_checks': True,
            }],
            suppress_builtin_checks=[{'manifest': 'mix.exs', 'component': 'b'}],
        )
        _, before = self.report()
        suggestion = next(
            s for s in before['suggested_custom_stacks'] if s['template']['id'] == 'elixir'
        )
        (self.repo / suggestion['target_file']).write_text(
            json.dumps(suggestion['template']), encoding='utf-8'
        )
        self.call('stacks', '--check')
        _, after = self.report()
        for report in (before, after):
            commands = {
                c['path']: [check['argv'] for check in c['checks']] for c in report['components']
            }
            self.assertEqual(commands, {
                '.': [['mix', 'test']], 'a': [['make', 'test-a']], 'b': [], 'c': [['mix', 'test']],
            })

    def test_suggested_checks_do_not_widen_unrepresentable_git_paths(self) -> None:
        self.write('odd\\name/mix.exs', 'defmodule MixProject do end\n')
        self.commit_files('odd\\name/mix.exs')
        _, report = self.report()
        suggestion = next(
            s for s in report['suggested_custom_stacks'] if s['template']['id'] == 'elixir'
        )
        self.assertEqual(suggestion['template']['checks'], [])
        self.write_pack(**suggestion['template'])
        self.call('stacks', '--check')

    def test_builtin_checks_require_exact_manifest_case_even_with_extensions(self) -> None:
        for path in ('a/GO.MOD', 'b/cargo.toml', 'c/TOX.INI', 'd/go.mod'):
            self.write(path, '')
        self.commit_files('a', 'b', 'c', 'd')
        _, report = self.report()
        checks = {c['path']: [x['label'] for x in c['checks']] for c in report['components']}
        self.assertEqual(checks, {'.': [], 'a': [], 'b': [], 'c': [], 'd': ['test', 'vet']})

        self.write_pack(id='go', extends='go', checks=[{
            'manifest': 'Go.Mod', 'label': 'test', 'argv': ['make', 'test'], 'basis': 'declared',
        }])
        _, report = self.report()
        commands = {c['path']: [x['argv'] for x in c['checks']] for c in report['components']}
        self.assertEqual(commands['a'], [['make', 'test']])
        self.assertEqual(commands['d'], [['make', 'test'], ['go', 'vet', './...']])

    def test_custom_check_manifest_name_ignores_case(self) -> None:
        self.write('Cargo.toml', '[package]\nname="x"\nversion="0.1.0"\n')
        self.commit_files('Cargo.toml')
        check = {'manifest': 'cargo.toml', 'argv': ['make', 'check'], 'basis': 'declared'}

        self.write_pack(id='local', checks=[
            {**check, 'label': 'offline', 'replace_builtin_checks': True},
        ])
        _, report = self.report()
        self.assertEqual(
            [(c['label'], c['argv']) for c in report['components'][0]['checks']],
            [('offline', ['make', 'check'])],
        )

        (self.repo / '.diffpunk/stacks/custom/local.json').unlink()
        self.write_pack(id='rust', extends='rust', checks=[{**check, 'label': 'test'}])
        _, report = self.report()
        self.assertEqual(
            [(c['label'], c['argv']) for c in report['components'][0]['checks']],
            [('test', ['make', 'check'])],
        )

    def test_extending_check_for_component_replaces_builtin_only_there(self) -> None:
        self.write('a/go.mod', 'module example.com/a\n')
        self.write('b/go.mod', 'module example.com/b\n')
        self.commit_files('a', 'b')
        self.write_pack(id='go', extends='go', checks=[{
            'manifest': 'go.mod', 'component': 'a', 'label': 'test',
            'argv': ['make', 'test'], 'basis': 'declared',
        }])
        _, report = self.report()
        checks = {
            c['path']: sorted((x['label'], x['argv']) for x in c['checks'])
            for c in report['components']
        }
        vet = ('vet', ['go', 'vet', './...'])
        self.assertEqual(checks['a'], [('test', ['make', 'test']), vet])
        self.assertEqual(checks['b'], [('test', ['go', 'test', './...']), vet])
