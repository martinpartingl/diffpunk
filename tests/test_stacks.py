"""Tests for modular declarative technology stacks and inspect -> custom stack workflow."""
from __future__ import annotations

import json

from helpers import CONSENT_ALL, WorkspaceFixture

LOW = json.dumps({'task_type': 'feature', 'complexity': 'low', 'risk': 'low', 'confidence': 'high'})


class StackTests(WorkspaceFixture):
    def test_stacks_command_lists_builtin_packs_without_creating_state(self) -> None:
        self.assertFalse(self.state.exists())
        listed = json.loads(self.call('stacks', '--check').stdout)
        ids = [item['id'] for item in listed]
        self.assertEqual(
            ids,
            [
                'rust',
                'tauri',
                'javascript',
                'nodejs',
                'frontend',
                'nextjs',
                'angular',
                'java',
                'kotlin',
                'kotlin-multiplatform',
                'android',
                'spring-boot',
                'maven',
                'gradle',
                'swift',
                'ios',
                'python',
                'go',
                'dotnet',
                'docker',
                'sql-migrations',
                'ci-cd',
            ],
        )
        self.assertFalse(self.state.exists())

    def test_inspect_to_custom_stack_pack_end_to_end(self) -> None:
        self.write('mix.exs', 'defmodule MixProject do end\n')
        self.write('lib/demo.ex', 'defmodule Demo do end\n')
        self.commit_files('mix.exs', 'lib/demo.ex')

        res = json.loads(self.call('inspect').stdout)
        report = json.loads((self.repo / res['json']).read_text(encoding='utf-8'))
        suggestion = next(
            item for item in report['suggested_custom_stacks'] if item['template']['id'] == 'elixir'
        )
        template = suggestion['template']
        template['review_guidance'] = 'Inspect process supervision and shutdown.'

        target = self.repo / suggestion['target_file']
        target.write_text(json.dumps(template, indent=2), encoding='utf-8')

        listed = json.loads(self.call('stacks', '--check').stdout)
        self.assertIn('elixir', [item['id'] for item in listed])

        # Re-running inspect promotes `elixir` from report-only to router-detected.
        res2 = json.loads(self.call('inspect').stdout)
        self.assertIn('elixir', res2['router_stacks'])

        # Router recognizes mix.exs as a security manifest forcing Quality.
        manifest_plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Bump dependency',
                '--scope',
                'mix.exs',
                '--write',
                'mix.exs',
                '--classification',
                LOW,
            ).stdout
        )
        self.assertEqual(manifest_plan['tier'], 'quality')
        self.assertTrue(manifest_plan['security'])
        self.assertIn('elixir', manifest_plan['stacks'])

        # Reviewer prompt receives custom stack review guidance, and history exports `elixir`.
        self.call('on')
        self.call(
            'start',
            '--task',
            'Update Elixir entrypoint',
            '--scope',
            'lib/demo.ex',
            '--write',
            'lib/demo.ex',
            '--classification',
            LOW,
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        (run / state['handoff']['dir'] / 'lib/demo.ex').write_text(
            'defmodule Demo do\n  def hello, do: :ok\nend\n',
            encoding='utf-8',
        )
        self.call('submit', run.name, *CONSENT_ALL)
        prompt = next((run / 'logs').glob('*-reviewer/prompt.txt')).read_text(encoding='utf-8')
        self.assertIn('process supervision', prompt)
        self.call('apply', run.name, '--confirm')
        exported = json.loads(self.call('history', 'export').stdout)
        self.assertTrue(any(r['observation']['stacks'] == ['elixir'] for r in exported['records']))

    def test_invalid_custom_stack_fails_closed(self) -> None:
        bad = self.repo / '.diffpunk/stacks/custom/broken.json'
        bad.write_text('{"schema": 1, "id": "broken", "display_name": "Broken", "unknown": 1}', encoding='utf-8')
        res = self.call('stacks', '--check', ok=False)
        self.assertIn('Invalid stack keys', res.stderr)

    def test_multiline_sensitive_code_detected_even_when_brace_line_exists_in_baseline(self) -> None:
        self.write('lib.rs', 'pub fn f()\n{\n    let _ = 1;\n}\n')
        self.commit_files('lib.rs')
        self.call('on')
        self.call(
            'start',
            '--task',
            'Minor edit',
            '--scope',
            'lib.rs',
            '--write',
            'lib.rs',
            '--classification',
            LOW,
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        # The standalone `{` line already exists in baseline; difflib must still catch `unsafe\n{`.
        (run / state['handoff']['dir'] / 'lib.rs').write_text(
            'pub fn f()\n{\n    unsafe\n{\n    }\n}\n',
            encoding='utf-8',
        )
        res = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', res.stderr)

    def test_python_and_js_sensitive_patterns_trigger_replan_in_lower_tier(self) -> None:
        self.write('web/app.js', 'export const ok = 1;\n')
        self.commit_files('web/app.js')
        self.call('on')
        self.call(
            'start',
            '--task',
            'Render widget',
            '--scope',
            'web/app.js',
            '--write',
            'web/app.js',
            '--classification',
            LOW,
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        (run / state['handoff']['dir'] / 'web/app.js').write_text(
            'export const ok = (el, s) => { el.innerHTML = s; };\n',
            encoding='utf-8',
        )
        res = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', res.stderr)

    def test_python_build_manifest_forces_quality(self) -> None:
        self.write('pyproject.toml', '[project]\nname = "demo"\n')
        self.commit_files('pyproject.toml')
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Edit metadata',
                '--scope',
                'pyproject.toml',
                '--write',
                'pyproject.toml',
                '--classification',
                LOW,
            ).stdout
        )
        self.assertEqual(plan['tier'], 'quality')
        self.assertTrue(plan['security'])

    def test_custom_stack_extends_builtin_merges_and_preserves_security(self) -> None:
        custom_py = self.repo / '.diffpunk/stacks/custom/python.json'
        custom_py.write_text(
            json.dumps({
                'schema': 1,
                'id': 'python',
                'extends': 'python',
                'security_manifest_files': ['requirements-prod.txt'],
                'sensitive_code_patterns': [r'\bsubprocess\.Popen\s*\('],
                'review_guidance': 'Check FastAPI dependencies.',
                'checks': [
                    {
                        'manifest': 'pyproject.toml',
                        'label': 'test',
                        'argv': ['uv', 'run', 'pytest'],
                        'basis': 'declared',
                    },
                    {
                        'manifest': 'pytest.ini',
                        'label': 'test',
                        'argv': ['uv', 'run', 'pytest', '-q'],
                        'basis': 'declared',
                    },
                ],
            }),
            encoding='utf-8',
        )

        listed = json.loads(self.call('stacks', '--check').stdout)
        py_entry = next(item for item in listed if item['id'] == 'python')
        self.assertEqual(py_entry['source'], 'custom/python.json')
        self.assertEqual(py_entry['extends'], 'python')
        self.assertNotIn('replace_builtin', py_entry)
        self.assertEqual(py_entry['display_name'], 'Python')
        self.assertEqual(py_entry['priority'], 60)
        self.assertIn('.py', py_entry['file_suffixes'])

        self.write('pyproject.toml', '[project]\nname = "demo"\n')
        self.write('pytest.ini', '[pytest]\n')
        self.write('requirements-prod.txt', 'version = 1\n')
        self.commit_files('pyproject.toml', 'pytest.ini', 'requirements-prod.txt')

        # Both inherited (pyproject.toml) and added (requirements-prod.txt) security manifests force Quality.
        for manifest in ('pyproject.toml', 'requirements-prod.txt'):
            plan = json.loads(
                self.call(
                    'plan',
                    '--task',
                    'Bump lock',
                    '--scope',
                    manifest,
                    '--write',
                    manifest,
                    '--classification',
                    LOW,
                ).stdout
            )
            self.assertEqual(plan['tier'], 'quality')
            self.assertTrue(plan['security'])

        # Inspect emits added pyproject.toml check and overrides pytest.ini test check without duplicate.
        inspected = json.loads(self.call('inspect').stdout)
        report = json.loads((self.repo / inspected['json']).read_text(encoding='utf-8'))
        checks = report['components'][0]['checks']
        argvs = [c['argv'] for c in checks]
        self.assertIn(['uv', 'run', 'pytest'], argvs)
        self.assertIn(['uv', 'run', 'pytest', '-q'], argvs)
        self.assertNotIn(['python3', '-m', 'pytest'], argvs)

        # Reviewer receives both built-in and extended review_guidance, and sensitive patterns merge.
        self.call('on')
        self.call(
            'start',
            '--task',
            'Update parity helper',
            '--scope',
            'parity.py',
            '--write',
            'parity.py',
            '--classification',
            LOW,
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        handoff_file = run / state['handoff']['dir'] / 'parity.py'

        # Built-in sensitive pattern still triggers replan.
        handoff_file.write_text('def is_even(n):\n    return eval("n % 2 == 0")\n', encoding='utf-8')
        res_builtin = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', res_builtin.stderr)

        # Newly added sensitive pattern also triggers replan.
        handoff_file.write_text(
            'import subprocess\ndef is_even(n):\n    subprocess.Popen(["true"])\n    return n % 2 == 0\n',
            encoding='utf-8',
        )
        res_custom = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', res_custom.stderr)

        # Safe edit proceeds to reviewer with merged guidance.
        handoff_file.write_text('def is_even(n):\n    return n % 2 == 0\n', encoding='utf-8')
        self.call('submit', run.name, *CONSENT_ALL)
        prompt = next((run / 'logs').glob('*-reviewer/prompt.txt')).read_text(encoding='utf-8')
        self.assertIn('file/subprocess safety', prompt)
        self.assertIn('Check FastAPI dependencies.', prompt)

    def test_custom_stack_colliding_with_builtin_fails_closed(self) -> None:
        custom_py = self.repo / '.diffpunk/stacks/custom/python.json'
        for extra in ({}, {'replace_builtin': False}):
            custom_py.write_text(
                json.dumps({'schema': 1, 'id': 'python', 'display_name': 'Python', **extra}),
                encoding='utf-8',
            )
            res = self.call('stacks', '--check', ok=False)
            self.assertIn('collides with built-in stack', res.stderr)
            self.assertIn('extends', res.stderr)
            self.assertIn('replace_builtin', res.stderr)

    def test_custom_stack_replace_builtin_overrides_completely(self) -> None:
        custom_rust = self.repo / '.diffpunk/stacks/custom/rust.json'
        custom_rust.write_text(
            json.dumps({
                'schema': 1,
                'id': 'rust',
                'replace_builtin': True,
                'display_name': 'Custom Rust',
                'file_suffixes': ['.rs'],
                'manifest_files': ['Cargo.toml'],
                'checks': [],
            }),
            encoding='utf-8',
        )

        listed = json.loads(self.call('stacks', '--check').stdout)
        rust_entry = next(item for item in listed if item['id'] == 'rust')
        self.assertEqual(rust_entry['source'], 'custom/rust.json')
        self.assertEqual(rust_entry['display_name'], 'Custom Rust')
        self.assertTrue(rust_entry['replace_builtin'])
        self.assertNotIn('extends', rust_entry)

        self.write('Cargo.toml', '[package]\nname = "demo"\nversion = "0.1.0"\n')
        self.write('src/lib.rs', 'pub fn x() -> i32 { 1 }\n')
        self.commit_files('Cargo.toml', 'src/lib.rs')

        # Explicitly empty checks are respected (no hardcoded cargo test fallback).
        inspected = json.loads(self.call('inspect').stdout)
        report = json.loads((self.repo / inspected['json']).read_text(encoding='utf-8'))
        self.assertEqual(report['components'][0]['checks'], [])

        # Without security_manifest_files, Cargo.toml no longer forces security=True.
        plan = json.loads(
            self.call(
                'plan',
                '--task',
                'Update package description',
                '--scope',
                'Cargo.toml',
                '--write',
                'Cargo.toml',
                '--classification',
                LOW,
            ).stdout
        )
        self.assertFalse(plan['security'])
        self.assertEqual(plan['tier'], 'economy')

    def test_invalid_extends_replace_builtin_and_duplicate_custom_ids_fail_closed(self) -> None:
        custom_dir = self.repo / '.diffpunk/stacks/custom'
        bad_file = custom_dir / 'bad.json'
        cases = (
            (
                {'schema': 1, 'id': 'python', 'extends': 'python', 'replace_builtin': True},
                'cannot combine extends and replace_builtin',
            ),
            (
                {'schema': 1, 'id': 'django', 'extends': 'python'},
                'must match id',
            ),
            (
                {'schema': 1, 'id': 'elixir', 'extends': 'elixir'},
                'extends unknown built-in stack',
            ),
            (
                {'schema': 1, 'id': 'elixir', 'display_name': 'Go', 'replace_builtin': True},
                'replace_builtin for unknown built-in stack',
            ),
            (
                {'schema': 1, 'id': 'python', 'display_name': 'Python', 'replace_builtin': 'yes'},
                'Invalid replace_builtin',
            ),
            (
                {'schema': 1, 'id': 'python', 'replace_builtin': True},
                'Invalid stack keys',
            ),
        )
        for payload, expected in cases:
            bad_file.write_text(json.dumps(payload), encoding='utf-8')
            res = self.call('stacks', '--check', ok=False)
            self.assertIn(expected, res.stderr, payload)
        bad_file.unlink()

        (custom_dir / 'go-a.json').write_text(
            json.dumps({'schema': 1, 'id': 'elixir', 'display_name': 'Go A'}),
            encoding='utf-8',
        )
        (custom_dir / 'go-b.json').write_text(
            json.dumps({'schema': 1, 'id': 'elixir', 'display_name': 'Go B'}),
            encoding='utf-8',
        )
        res_dup = self.call('stacks', '--check', ok=False)
        self.assertIn('Duplicate custom stack id: elixir', res_dup.stderr)

    def test_builtin_mobile_jvm_frontend_and_ops_stacks_detect_and_escalate(self) -> None:
        files = {
            'android-app/build.gradle.kts': 'plugins {}\n',
            'android-app/src/main/AndroidManifest.xml': '<manifest/>\n',
            'android-app/src/main/java/MainActivity.kt': 'class MainActivity\n',
            'ios-app/Podfile': 'platform :ios, "16.0"\n',
            'ios-app/MyApp/Info.plist': '<plist/>\n',
            'ios-app/MyApp/Main.storyboard': '<document/>\n',
            'backend/pom.xml': '<project/>\n',
            'backend/src/main/resources/application.yml': 'server:\n  port: 8080\n',
            'backend/src/main/java/App.java': 'class App {}\n',
            'backend/src/main/resources/db/migration/V1__init.sql': 'CREATE TABLE t (id INT);\n',
            'web-next/package.json': '{"scripts":{"build":"next build"}}\n',
            'web-next/next.config.mjs': 'export default {};\n',
            'web-next/middleware.ts': 'export function middleware() {}\n',
            'web-ng/angular.json': '{}\n',
            'web-ng/src/app/auth.guard.ts': 'export const authGuard = () => true;\n',
            'Dockerfile': 'FROM eclipse-temurin:21-jre\n',
            '.github/workflows/ci.yml': 'name: CI\n',
        }
        for path, content in files.items():
            self.write(path, content)
        self.commit_files(
            'android-app',
            'ios-app',
            'backend',
            'web-next',
            'web-ng',
            'Dockerfile',
            '.github',
        )

        cases = (
            (
                'android-app/src/main/AndroidManifest.xml',
                'android-app',
                {'kotlin', 'android', 'gradle'},
                'quality',
                True,
            ),
            (
                'ios-app/MyApp/Info.plist',
                'ios-app',
                {'ios'},
                'quality',
                True,
            ),
            (
                'ios-app/MyApp/Main.storyboard',
                'ios-app/MyApp/Main.storyboard',
                {'ios'},
                'balanced',
                False,
            ),
            (
                'backend/src/main/resources/application.yml',
                'backend',
                {'java', 'spring-boot', 'maven', 'sql-migrations'},
                'quality',
                True,
            ),
            (
                'backend/pom.xml',
                'backend/pom.xml',
                {'maven'},
                'quality',
                True,
            ),
            (
                'android-app/build.gradle.kts',
                'android-app/build.gradle.kts',
                {'gradle'},
                'quality',
                True,
            ),
            (
                'web-next/middleware.ts',
                'web-next',
                {'javascript', 'frontend', 'nextjs'},
                'quality',
                True,
            ),
            (
                'web-ng/src/app/auth.guard.ts',
                'web-ng',
                {'javascript', 'frontend', 'angular'},
                'quality',
                True,
            ),
            (
                'Dockerfile',
                'Dockerfile',
                {'docker'},
                'quality',
                True,
            ),
            (
                '.github/workflows/ci.yml',
                '.github/workflows/ci.yml',
                {'ci-cd'},
                'quality',
                True,
            ),
        )
        for write_path, scope_path, expected_stacks, expected_tier, expected_sec in cases:
            plan = json.loads(
                self.call(
                    'plan',
                    '--task',
                    'Routine config update',
                    '--scope',
                    scope_path,
                    '--write',
                    write_path,
                    '--classification',
                    LOW,
                ).stdout
            )
            self.assertEqual(set(plan['stacks']), expected_stacks, write_path)
            self.assertEqual(plan['tier'], expected_tier, write_path)
            self.assertEqual(plan['security'], expected_sec, write_path)

        # Static inspect discovers all stacks cleanly without spurious nested component roots.
        inspected = json.loads(self.call('inspect').stdout)
        report = json.loads((self.repo / inspected['json']).read_text(encoding='utf-8'))
        component_paths = {c['path'] for c in report['components']}
        for spurious in (
            'android-app/src/main',
            'backend/src/main/resources',
            'ios-app/MyApp',
            '.github/workflows',
        ):
            self.assertNotIn(spurious, component_paths)
        self.assertTrue(
            {
                'android',
                'ios',
                'spring-boot',
                'maven',
                'gradle',
                'nextjs',
                'angular',
                'docker',
                'sql-migrations',
                'ci-cd',
            }.issubset(set(report['router_stacks']))
        )

    def test_spring_boot_and_sql_sensitive_patterns_trigger_replan(self) -> None:
        self.write('src/WebConfig.java', 'class WebConfig {}\n')
        self.write('db/V2__cleanup.sql', 'SELECT 1;\n')
        self.commit_files('src/WebConfig.java', 'db/V2__cleanup.sql')
        self.call('on')

        for path, bad_content in (
            ('src/WebConfig.java', 'class WebConfig { void cfg(Http h) { h.csrf(c -> c.disable()); } }\n'),
            ('db/V2__cleanup.sql', 'DROP TABLE users;\n'),
        ):
            before = {p.name for p in self.state.iterdir()} if self.state.exists() else set()
            self.call(
                'start',
                '--task',
                'Small adjustment',
                '--scope',
                path,
                '--write',
                path,
                '--classification',
                LOW,
                '--interactive',
                'codex',
                '--test',
                '["true"]',
                *CONSENT_ALL,
            )
            created = [p for p in self.state.iterdir() if p.is_dir() and p.name not in before]
            self.assertEqual(len(created), 1)
            run = created[0]
            state = json.loads((run / 'state.json').read_text(encoding='utf-8'))
            (run / state['handoff']['dir'] / path).write_text(bad_content, encoding='utf-8')
            res = self.call('submit', run.name, *CONSENT_ALL, ok=False)
            self.assertIn('replan as Quality', res.stderr, path)

    def test_jvm_languages_and_framework_scope(self) -> None:
        files = {
            'app/build.gradle.kts': '', 'app/src/main/AndroidManifest.xml': '<manifest/>',
            'app/src/main/Main.java': 'class Main {}', 'app/src/main/Other.kt': 'class Other',
            'api/pom.xml': '<project/>', 'api/src/main/resources/application.yml': '',
            'api/src/main/App.java': 'class App {}', 'examples/application.yml': '',
            'plain/pom.xml': '<project/>', 'plain/src/App.java': 'class App {}',
            'tools/release.main.kts': '', 'common/src/commonMain/Shared.kt': 'class Shared',
        }
        for path, content in files.items():
            self.write(path, content)
        self.commit_files('app', 'api', 'examples', 'plain', 'tools', 'common')

        def plan(path: str, task: str, *scopes: str) -> dict:
            args = [arg for scope in scopes for arg in ('--scope', scope)]
            return json.loads(self.call('plan', '--task', task, '--write', path,
                                        '--classification', LOW, *args).stdout)

        android = plan('app/src/main/Other.kt', 'Adjust WebView', 'app', 'api')
        self.assertEqual(set(android['stacks']), {'android', 'gradle', 'java', 'kotlin'})
        self.assertEqual(android['tier'], 'quality')
        spring = plan('api/src/main/App.java', 'Adjust SecurityFilterChain', 'app', 'api')
        self.assertEqual(set(spring['stacks']), {'java', 'maven', 'spring-boot'})
        self.assertEqual(spring['tier'], 'quality')
        self.assertEqual(plan('plain/src/App.java', 'Adjust SecurityFilterChain', 'api', 'plain')['tier'], 'economy')
        self.assertEqual(plan('examples/application.yml', 'Edit example', 'api', 'examples')['tier'], 'economy')
        self.assertEqual(plan('tools/release.main.kts', 'Rename variable', 'tools')['stacks'], ['kotlin'])
        self.assertEqual(plan('common/src/commonMain/Shared.kt', 'Rename variable', 'common')['stacks'],
                         ['kotlin', 'kotlin-multiplatform'])
        self.assertEqual(plan('app/build.gradle.kts', 'Update plugin', 'app/build.gradle.kts')['stacks'], ['gradle'])

    def test_kmp_source_sets_and_review_tiers_are_module_scoped(self) -> None:
        shared = 'shared/src/commonTest/kotlin/Sample.kt'
        ios = 'shared/src/iosMain/kotlin/Platform.kt'
        jvm = 'plain/src/jvmMain/kotlin/Sample.kt'
        root = 'src/commonMain/kotlin/Sample.kt'
        paths = (shared, ios, jvm, root, 'plain/notsrc/commonMain/Sample.kt',
                 'plain/src/commonMainExample/Sample.kt', 'plain/build.gradle.kts',
                 'shared/build.gradle.kts', 'plain/src/main/AndroidManifest.xml')
        for path in paths:
            self.write(path, '')
        self.commit_files(*paths)
        kmp = 'kotlin-multiplatform'
        for path, scopes, task, expected, tier in (
            (root, (root,), 'Rename variable', ['kotlin', kmp], 'economy'),
            (ios, (ios,), 'Rename variable', ['kotlin', kmp], 'economy'),
            (shared, (shared,), 'Rename variable', ['kotlin', kmp], 'economy'),
            (shared, ('plain', 'shared'), 'Change expect/actual contract', ['kotlin', kmp, 'gradle'], 'quality'),
            (ios, ('shared',), 'Remove iOS target', ['kotlin', kmp, 'gradle'], 'quality'),
            (shared, ('shared',), 'Change source-set hierarchy', ['kotlin', kmp, 'gradle'], 'quality'),
            (jvm, ('plain', 'shared'), 'Rename variable', ['kotlin', 'android', 'gradle'], 'economy'),
            (jvm, (jvm,), 'Rename variable', ['kotlin'], 'economy'),
        ):
            with self.subTest(path=path, task=task, scopes=scopes):
                args = [arg for scope in scopes for arg in ('--scope', scope)]
                plan = json.loads(self.call('plan', '--task', task, '--write', path,
                                            '--classification', LOW, *args).stdout)
                self.assertEqual(plan['stacks'], expected)
                self.assertEqual(plan['tier'], tier)

        result = json.loads(self.call('inspect').stdout)
        report = json.loads((self.repo / result['json']).read_text(encoding='utf-8'))
        components = {item['path']: item['router_stacks'] for item in report['components']}
        self.assertIn(kmp, components['shared'])
        self.assertNotIn(kmp, components['plain'])

    def test_kmp_public_expect_declaration_requires_quality_on_submit(self) -> None:
        path = 'src/commonMain/kotlin/Clock.kt'
        self.write(path, 'package sample\n')
        self.commit_files(path)
        self.call('on')
        self.call('start', '--task', 'Small edit', '--scope', path, '--write', path,
                  '--classification', LOW, '--interactive', 'codex', '--test', '["true"]',
                  *CONSENT_ALL)
        run, state = self.last()
        candidate = run / state['handoff']['dir'] / path
        candidate.write_text('package sample\npublic expect fun clock(): Long\n', encoding='utf-8')
        result = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', result.stderr)

    def test_apple_web_and_ecosystem_pack_boundaries(self) -> None:
        files = {
            'mac/Package.swift': '', 'crate/Cargo.toml': '', 'crate/src/lib.rs': '',
            'plain/project.yml': '', 'plain/tool.py': '', 'apple/project.yml': '',
            'apple/Sources/App.swift': '', 'web/package.json': '{}',
            'web/client/index.ts': '', 'web/server/index.ts': '', 'lock/uv.lock': '',
            'service/go.mod': '', 'service/main.go': '', 'net/App.csproj': '', 'net/App.cs': '',
        }
        for path, content in files.items():
            self.write(path, content)
        self.commit_files(*files)
        for write, scopes, expected, tier in (
            ('crate/src/lib.rs', ('mac', 'crate'), {'rust'}, 'economy'),
            ('plain/project.yml', ('plain', 'apple'), {'python'}, 'economy'),
            ('apple/project.yml', ('apple',), {'swift', 'ios'}, 'economy'),
            ('web/server/index.ts', ('web/server', 'web/package.json'), {'javascript', 'nodejs'}, 'economy'),
            ('web/client/index.ts', ('web',), {'javascript', 'frontend', 'nodejs'}, 'balanced'),
            ('lock/uv.lock', ('lock',), {'python'}, 'quality'),
            ('service/go.mod', ('service',), {'go'}, 'quality'),
            ('net/App.csproj', ('net',), {'dotnet'}, 'quality'),
        ):
            with self.subTest(path=write):
                args = [arg for scope in scopes for arg in ('--scope', scope)]
                plan = json.loads(self.call('plan', '--task', 'Small edit', '--classification', LOW,
                                            '--write', write, *args).stdout)
                self.assertEqual(set(plan['stacks']), expected)
                self.assertEqual(plan['tier'], tier)
