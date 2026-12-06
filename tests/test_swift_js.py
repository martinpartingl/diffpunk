"""Tests for Swift, browser JavaScript routing, and static SwiftPM manifest parsing."""
from __future__ import annotations

import json
from typing import Any

from helpers import CONSENT_ALL, WorkspaceFixture

LOW = json.dumps({'task_type': 'feature', 'complexity': 'low', 'risk': 'low', 'confidence': 'high'})


class SwiftAndJavascriptTests(WorkspaceFixture):
    def report(self) -> tuple[dict[str, Any], dict[str, Any]]:
        result = json.loads(self.call('inspect').stdout)
        data = json.loads((self.repo / result['json']).read_text(encoding='utf-8'))
        return result, data

    def route_args(self, write: str, scope: str | None = None) -> tuple[str, ...]:
        return (
            '--task',
            'Improve naming',
            '--scope',
            scope or write,
            '--write',
            write,
            '--classification',
            LOW,
        )

    def test_javascript_browser_route_and_experimental_tools_keep_distinct_context(self) -> None:
        for name in (
            'website/gallery.js',
            'src/client/main.cjs',
            'tools/p34/load.mjs',
            'web/vite.config.mjs',
            'web/tests/panel.js',
        ):
            self.write(name, 'console.log("demo");\n')
        self.commit_files('website', 'src', 'tools', 'web')
        for path in ('website/gallery.js', 'src/client/main.cjs'):
            plan = json.loads(self.call('plan', *self.route_args(path)).stdout)
            self.assertEqual(plan['stacks'], ['javascript', 'frontend'])
            self.assertTrue(plan['ui'])
            self.assertEqual(plan['tier'], 'balanced')
        for path in ('tools/p34/load.mjs', 'web/vite.config.mjs', 'web/tests/panel.js'):
            plan = json.loads(self.call('plan', *self.route_args(path)).stdout)
            self.assertEqual(plan['stacks'], ['javascript'])
            self.assertFalse(plan['ui'])
            self.assertEqual(plan['tier'], 'economy')

    def test_adjacent_html_provides_context_for_an_otherwise_generic_path(self) -> None:
        self.write('demo/view.mjs', 'export const show = () => {};\n')
        self.write('demo/index.html', '<p>Demo</p>\n')
        self.commit_files('demo')
        narrow = json.loads(self.call('plan', *self.route_args('demo/view.mjs')).stdout)
        scoped = json.loads(self.call('plan', *self.route_args('demo/view.mjs', 'demo')).stdout)
        self.assertEqual(narrow['stacks'], ['javascript'])
        self.assertEqual(scoped['stacks'], ['javascript', 'frontend'])
        self.assertTrue(scoped['ui'])
        _, report = self.report()
        self.assertIn('frontend', report['router_stacks'])

    def test_swift_native_bridge_requires_quality_and_installs_its_review_guidance(self) -> None:
        path = 'mobile/ios/NativePlugin.swift'
        self.write(path, 'struct Original {}\n')
        self.commit_files(path)
        self.call('on')
        plan = json.loads(self.call('plan', *self.route_args(path)).stdout)
        self.assertEqual(plan['stacks'], ['swift'])
        self.assertTrue(plan['swift_bridge'])
        self.assertEqual(plan['tier'], 'quality')
        self.call(
            'start',
            *self.route_args(path),
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        (run / state['handoff']['dir'] / path).write_text('struct Improved {}\n', encoding='utf-8')
        self.call('submit', run.name, *CONSENT_ALL)
        prompts = list((run / 'logs').glob('*-reviewer/prompt.txt'))
        self.assertEqual(len(prompts), 1)
        prompt = prompts[0].read_text(encoding='utf-8')
        self.assertIn('main-thread UI access', prompt)
        self.assertIn('security-scoped URL acquisition and release', prompt)
        self.assertIn('Swift, Rust and Tauri bridge', prompt)
        self.assertEqual(self.last()[1]['status'], 'DONE')
        details = json.loads(self.call('history', '--details').stdout)
        self.assertTrue(any(r['role'] == 'reviewer' and r['stacks'] == ['swift'] for r in details))
        self.call('apply', run.name, '--confirm')
        portable = json.loads(self.call('history', 'export').stdout)
        self.assertTrue(any(r['observation']['stacks'] == ['swift'] for r in portable['records']))

    def test_swift_to_rust_boundary_and_entitlements_are_risky_even_with_low_advice(self) -> None:
        self.write('native/Library.swift', 'struct Demo {}\n')
        self.write('native/lib.rs', 'fn main() {}\n')
        self.write('native/app.entitlements', '{}')
        self.write('native/Package.swift', 'let package = Package(name: "App", targets: [])\n')
        self.commit_files('native')
        for path in ('native/lib.rs', 'native/app.entitlements', 'native/Package.swift'):
            data = json.loads(self.call('plan', *self.route_args(path, 'native')).stdout)
            self.assertEqual(data['tier'], 'quality')
            self.assertTrue(data['security'])
        self.assertTrue(
            json.loads(self.call('plan', *self.route_args('native/lib.rs', 'native')).stdout)[
                'swift_bridge'
            ]
        )

    def test_detects_new_swift_file_permission_calls_before_tests_on_economy(self) -> None:
        path = 'src/Utilities.swift'
        self.write(path, 'struct Utility {}\n')
        self.commit_files(path)
        self.call('on')
        plan = json.loads(self.call('plan', *self.route_args(path)).stdout)
        self.assertFalse(plan['swift_bridge'])
        self.assertEqual(plan['tier'], 'economy')
        self.call(
            'start',
            *self.route_args(path),
            '--interactive',
            'codex',
            '--test',
            '["true"]',
            *CONSENT_ALL,
        )
        run, state = self.last()
        revised = 'func read(_ url: URL) { _ = url.startAccessingSecurityScopedResource() }\n'
        (run / state['handoff']['dir'] / path).write_text(revised, encoding='utf-8')
        result = self.call('submit', run.name, *CONSENT_ALL, ok=False)
        self.assertIn('replan as Quality', result.stderr)
        self.assertFalse(list((run / 'logs').glob('*-test')))
        self.assertEqual((self.repo / path).read_text(encoding='utf-8'), 'struct Utility {}\n')

    def test_inspect_distinguishes_ios_manifest_check_from_native_validation(self) -> None:
        path = 'mobile/ios/library/ios/Package.swift'
        self.write(
            path,
            '''import PackageDescription
/* Outer /* inner */ .testTarget(name: "Comment") */
let package = Package(name: "Library", platforms: [.iOS(.v15)],
    dependencies: [.package(name: "Tauri", path: "../.tauri/tauri-api")],
    targets: [.target(name: "Library", path: "Sources")])
''',
        )
        self.commit_files('mobile')
        paths, report = self.report()
        data = next(c for c in report['components'] if c['path'] == 'mobile/ios/library/ios')
        self.assertEqual(data['router_stacks'], ['swift'])
        self.assertEqual(data['swift_package']['platforms'], ['ios'])
        self.assertEqual(data['swift_package']['test_target'], 'absent')
        self.assertEqual(
            data['swift_package']['local_dependencies'],
            [{'status': 'missing-from-head', 'path': 'mobile/ios/library/.tauri/tauri-api'}],
        )
        checks = {c['label']: c for c in data['checks']}
        self.assertEqual(checks['manifest']['argv'], ['swift', 'package', 'dump-package'])
        self.assertEqual(checks['native build']['status'], 'blocked')
        self.assertNotIn('test', checks)
        self.assertIn('Test target: absent', (self.repo / paths['markdown']).read_text(encoding='utf-8'))

    def test_inspect_handles_static_test_targets_conditional_and_unbalanced_manifests(self) -> None:
        self.write(
            'app/Package.swift',
            '''let package = Package(name: "App", platforms: [.macOS(.v13)],
  dependencies: [.package(path: "../vendor-local")],
  targets: [.target(name: "App", dependencies: [.product(name: "Support", package: "vendor-local")]),
            .testTarget(name: "AppTests")])
''',
        )
        self.write(
            'vendor-local/Package.swift',
            'let package = Package(name: "Support", targets: [.target(name: "Support")])',
        )
        self.write(
            'dynamic/Package.swift',
            '''let package = Package(name: "Dynamic",
  dependencies: [.package(path: "/private/SENSITIVE_PATH"), .package(path: variable)],
  targets: someTargets + [.testTarget(name: "Extra")])
''',
        )
        self.write(
            'conditional/Package.swift',
            '''let package = Package(name: "Cond",
#if os(iOS)
  platforms: [.iOS(.v16)],
#endif
  targets: [.target(name: "Cond")])
''',
        )
        self.commit_files('app', 'vendor-local', 'dynamic', 'conditional')
        paths, report = self.report()
        packages = {c['path']: c for c in report['components']}
        app = packages['app']
        self.assertEqual(app['swift_package']['test_target'], 'declared')
        self.assertEqual(app['swift_package']['local_dependencies'][0]['status'], 'present-in-head')
        self.assertIn(['swift', 'test'], [c['argv'] for c in app['checks']])
        dynamic = packages['dynamic']
        self.assertEqual(dynamic['swift_package']['test_target'], 'unresolved')
        self.assertEqual(
            [x['status'] for x in dynamic['swift_package']['local_dependencies']],
            ['outside-project', 'unresolved'],
        )
        self.assertNotIn('SENSITIVE_PATH', (self.repo / paths['json']).read_text(encoding='utf-8'))
        self.assertIn('blocked', [x['status'] for x in dynamic['checks']])
        conditional = packages['conditional']
        self.assertTrue(conditional['swift_package']['manifest_unresolved'])
        self.assertEqual(
            {c['label']: c['status'] for c in conditional['checks']}['native build'],
            'blocked',
        )

    def test_dynamic_platforms_or_dependencies_mark_swift_manifest_unresolved(self) -> None:
        self.write(
            'dynplat/Package.swift',
            'let package = Package(name: "DynPlat", platforms: configuredPlatforms, '
            'targets: [.target(name: "DynPlat")])\n',
        )
        self.write(
            'dyndeps/Package.swift',
            'let package = Package(name: "DynDeps", dependencies: extraDeps, '
            'targets: [.target(name: "DynDeps")])\n',
        )
        self.write(
            'dynitem-plat/Package.swift',
            'let package = Package(name: "DynItemPlat", platforms: [iosTarget], '
            'targets: [.target(name: "DynItemPlat")])\n',
        )
        self.write(
            'dynitem-deps/Package.swift',
            'let package = Package(name: "DynItemDeps", dependencies: [localDependency], '
            'targets: [.target(name: "DynItemDeps")])\n',
        )
        self.commit_files('dynplat', 'dyndeps', 'dynitem-plat', 'dynitem-deps')
        _, report = self.report()
        packages = {c['path']: c for c in report['components']}
        for folder in ('dynplat', 'dyndeps', 'dynitem-plat', 'dynitem-deps'):
            self.assertTrue(packages[folder]['swift_package']['manifest_unresolved'])
            checks = {c['label']: c['status'] for c in packages[folder]['checks']}
            self.assertEqual(checks['native build'], 'blocked')

    def test_ios_literal_and_helper_method_platforms_both_block_native_build(self) -> None:
        self.write(
            'literal-ios/Package.swift',
            'let package = Package(name: "LitIOS", platforms: [.iOS(.v16)], '
            'targets: [.target(name: "LitIOS")])\n',
        )
        self.write(
            'helper-ios/Package.swift',
            'let package = Package(name: "HelpIOS", platforms: [.appDestination()], '
            'targets: [.target(name: "HelpIOS")])\n',
        )
        self.commit_files('literal-ios', 'helper-ios')
        _, report = self.report()
        packages = {c['path']: c for c in report['components']}

        lit = packages['literal-ios']
        self.assertFalse(lit['swift_package']['manifest_unresolved'])
        self.assertTrue(lit['swift_package']['apple_destination'])
        self.assertEqual(
            {c['label']: c['status'] for c in lit['checks']}['native build'],
            'blocked',
        )

        helper = packages['helper-ios']
        self.assertTrue(helper['swift_package']['manifest_unresolved'])
        self.assertEqual(helper['swift_package']['platforms'], [])
        self.assertEqual(
            {c['label']: c['status'] for c in helper['checks']}['native build'],
            'blocked',
        )
