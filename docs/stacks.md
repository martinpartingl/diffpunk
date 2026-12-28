# Technology Stacks & Project Inspection

DiffPunk uses declarative JSON stack packs under `.diffpunk/stacks/` to drive stack detection, risk/tier escalation, sensitive-code replan checks, reviewer guidance, and static `inspect` candidate checks.

Multiple matching stacks activate together in an affected component (for example, `kotlin` + `android` + `gradle`, or `java` + `spring-boot` + `maven` + `sql-migrations`).

## Built-in Stacks (`payload/.diffpunk/stacks/builtin/`)

| Priority | ID | Display Name | Key Signals & Protections |
|---:|---|---|---|
| 10 | `rust` | Rust | `.rs`, `Cargo.toml`/`Cargo.lock`/`build.rs`, `unsafe`, `set_permissions`, concurrency/FFI escalation, `cargo test` |
| 20 | `tauri` | Tauri | `src-tauri/`, `tauri.conf.*`, `#[tauri::command]`, `tauri::generate_handler!`, IPC/capability review |
| 28 | `javascript` | JavaScript / TypeScript | Common source extensions, package.json, package manager lockfiles |
| 29 | `nodejs` | Node.js backend | JS/TS server and backend paths or entrypoints, Node version manifests |
| 30 | `frontend` | Frontend Web | UI files, browser JS/TS paths or colocated HTML, Angular/Next browser context |
| 32 | `nextjs` | Next.js | `next.config.*`, `next-env.d.ts`, `middleware.{ts,js}`, `'use server'`, `NEXT_PUBLIC_*` secret leakage, `dangerouslyAllowSVG` |
| 34 | `angular` | Angular | `angular.json`, `*.component.{ts,html}`, `*.guard.ts`, `*.interceptor.ts`, `proxy.conf.*`, `bypassSecurityTrust*`, `[innerHTML]` |
| 40 | `java` | Java | Java source, resource ownership, exception and API contracts |
| 41 | `kotlin` | Kotlin | Kotlin source and scripts, Java interoperability, nullability and coroutine cancellation. Gradle DSL belongs to Gradle. |
| 41 | `kotlin-multiplatform` | Kotlin Multiplatform | Shared and platform source sets, common API portability, `expect`/`actual` contracts and per-target build and test evidence. |
| 42 | `android` | Android | `AndroidManifest.xml`, `res/{layout,navigation,xml}`, `proguard-rules.pro`, `google-services.json`, `network_security_config.xml`, `.aidl`, WebView JS/interface, `android:exported="true"`, cleartext traffic |
| 44 | `spring-boot` | Spring / Spring Boot | `application*.{yml,yaml,properties}`, `bootstrap*`, `logback-spring.xml`, `META-INF/spring/`, `AutoConfiguration.imports`, Spring Security (`csrf.disable()`, `permitAll()`, wildcard CORS), Actuator `*`, SpEL, `nativeQuery` |
| 46 | `maven` | Maven | `pom.xml`, `mvnw`, `.mvn/`, insecure `http://` repos / `allowInsecureProtocol`, `./mvnw test` / `mvn test` |
| 48 | `gradle` | Gradle | `build.gradle(.kts)`, `settings.gradle(.kts)`, `gradlew`, `gradle.properties`, `libs.versions.toml`, `buildSrc/`, `allowInsecureProtocol`, `signingConfigs`, `./gradlew test` / `gradle test` |
| 50 | `swift` | Swift / Apple | `.swift`, `Package.swift`, `.entitlements`, `.xcodeproj`/`.xcworkspace`, security-scoped URLs, `NSFileCoordinator`, `@unchecked Sendable`, `nonisolated(unsafe)`, Swift/Rust/Tauri bridge |
| 52 | `ios` | iOS / Apple Apps | `Info.plist`, `PrivacyInfo.xcprivacy`, `Podfile(.lock)`, `Cartfile`, `project.yml`, `Tuist.swift`, `Fastfile`, `.m`/`.mm`, `.storyboard`/`.xib`, `.xcconfig`, `.xcassets/`, ATS (`NSAllowsArbitraryLoads`), Keychain, `WKWebView` |
| 60 | `python` | Python | `.py`, `pyproject.toml`/`setup.py`/`requirements.txt`/`Pipfile`/`pytest.ini`/`tox.ini`, `shell=True`, `pickle.load*`, `eval`/`exec`, `pytest`/`tox` |
| 65 | `go` | Go | Go modules/workspaces, concurrency and cancellation, candidate test and vet commands |
| 66 | `dotnet` | .NET | C#/F#/VB sources, projects and solutions, package and toolchain configuration |
| 70 | `docker` | Docker / Containers | `Dockerfile*`, `Containerfile`, `docker-compose.yml`/`compose.yml`, `privileged: true`, `network_mode: host`, `docker.sock`, `chmod 777`, `curl \| sh` |
| 75 | `sql-migrations` | SQL & Migrations | `.sql`, `flyway.conf`, `liquibase.properties`, `alembic.ini`, `/db/migration/`, `/db/changelog/`, destructive DDL (`DROP`, `TRUNCATE`, `GRANT ALL`) |
| 80 | `ci-cd` | CI / CD Workflows | `.github/workflows/`, `.github/actions/`, `.gitlab-ci.yml`, `Jenkinsfile`, `bitrise.yml`, `azure-pipelines.yml`, `.circleci/`, `pull_request_target`, PR script injection, `permissions: write-all` |

For planning, signals are evaluated in components containing writable paths. The nearest scoped build manifest identifies a component; conventional source directories supply a fallback. Framework rules can apply to language sources after detection. Standalone generic Spring configuration names require JVM evidence; `project.yml` requires Apple evidence. Python dependency review includes `uv.lock`.

The Kotlin Multiplatform pack detects conventional source-set paths such as `src/commonMain/`, `src/commonTest/` and `src/iosMain/` at the root or inside a module. A lone Kotlin file, `src/jvmMain/` or Gradle script is insufficient. Projects using only custom source-set paths can extend the pack with their own markers. A routine edit in shared code can use Economy. Tasks describing an `expect/actual` contract, target removal or a source-set hierarchy change use Quality. The reviewer reports build and test evidence per target.

Gradle and Maven test suggestions retain the module working directory. Inspection uses a committed executable wrapper in the module or its enclosing build. Nested Gradle settings delimit independent builds; a parent POM must list the child in its literal modules to supply a parent wrapper.

## Static Project Inspection (`inspect`)

```bash
python3 .diffpunk/diffpunk.py inspect
```

Scans committed Git `HEAD` offline and writes `.diffpunk/state/inspect/report.md` and `.diffpunk/state/inspect/report.json`. For any detected `report-only` technology (e.g., Elixir, Dart, Ruby, PHP, Zig, Scala), `report.json` includes a `suggested_custom_stacks` entry with a starter JSON template.

Each generated check names its original `component`, including `"."` for the root. Identical commands in two directories get separate entries. This keeps a command from appearing in a directory where it was suppressed. If a Git path cannot be expressed as a valid `component`, the template omits that check.

## Adding or Customizing Stacks (`.diffpunk/stacks/custom/`)

Never edit `.diffpunk/stacks/builtin/*.json` directly (upgrades verify managed file digests). Files in `.diffpunk/stacks/custom/` are preserved across `install.py --upgrade`.

### 1. New Technology or Framework Overlay
Save a pack with a unique `id` to `.diffpunk/stacks/custom/<id>.json` (see [examples/custom-stack-elixir.json](../examples/custom-stack-elixir.json)). Framework packs (e.g. `django.json` alongside built-in `python`) work additively with built-in stacks.

### 2. Extending a Built-in Stack (`extends`, Recommended)
Set `"extends"` to the same built-in `id` (see [examples/custom-stack-python-extends.json](../examples/custom-stack-python-extends.json)):
- `display_name`, `priority`, and `analyzer_hook` are inherited unless specified (`display_name` is optional when `extends` is set).
- List fields (`file_suffixes`, `manifest_files`, `security_manifest_files`, `sensitive_code_patterns`, etc.) merge additively so built-in security rules and future upstream updates are preserved.
- Guidance fields (`review_guidance`, `mr_review_guidance`, `bridge_review_guidance`) are appended to built-in guidance (combined cap `4000` chars).
- `checks` merge by `(manifest, label)`: new entries are added; matching `(manifest, label)` entries replace the built-in check. An entry with `component` replaces it only in that component.

### 3. Completely Replacing a Built-in Stack (`replace_builtin`)
Colliding with a built-in `id` without `"extends"` or `"replace_builtin": true` fails closed so security guardrails cannot be dropped accidentally. To intentionally replace a built-in pack from scratch:
1. Copy `.diffpunk/stacks/builtin/<id>.json` to `.diffpunk/stacks/custom/<id>.json`.
2. Add `"replace_builtin": true` (`display_name` is required; cannot be combined with `"extends"`).
3. Validate with `python3 .diffpunk/diffpunk.py stacks --check`.

### 4. Targeting and Suppressing `inspect` Checks
Set `"component"` on a check to limit it to one directory listed in the `inspect` report. To hide built-in suggestions, set `"replace_builtin_checks": true` on a custom check, or list the manifest in `suppress_builtin_checks` when you do not need a replacement:

```json
{
  "schema": 1,
  "id": "local-checks",
  "display_name": "Local Checks",
  "suppress_builtin_checks": [
    {"manifest": "package.json", "component": "mobile/ios"}
  ],
  "checks": [
    {
      "manifest": "package.json",
      "component": ".",
      "label": "offline test",
      "argv": ["npm", "test", "--offline"],
      "basis": "declared",
      "replace_builtin_checks": true
    }
  ]
}
```

- `component` is a case-sensitive relative path that matches one directory. Use `"."` for the repository root. In both `checks` and `suppress_builtin_checks`, omit `component` to match all directories. Explicit `null`, absolute paths, `..`, and trailing slashes are invalid.
- Custom checks, overrides and suppressions match manifest filenames case-insensitively. For example, a custom rule for `cargo.toml` matches `Cargo.toml` too. Built-in stack checks require the exact filename in the pack, so only `Cargo.toml` triggers the built-in `cargo test`.
- `replace_builtin_checks` hides **all** built-in checks for the manifest. For `go.mod`, that includes both `test` and `vet`. To replace only one, extend the built-in stack and reuse its `label`.
- Without `replace_builtin_checks`, a check from a separate pack is listed next to the built-in checks of `package.json`, `Package.swift` and the built-in stack packs. For Maven, Gradle and .NET manifests, it always replaces the built-in suggestion.
- These fields affect only `inspect` suggestions. Checks from other custom packs stay visible, and stack detection and security rules do not change.
- `stacks --check` validates the syntax only. A `component` or `manifest` that matches nothing has no effect and gives no warning, so rerun `inspect` to confirm.

## Stack Pack JSON Schema (`schema: 1`)

Unknown keys fail closed. Maximum file size is `256 KiB`. Duplicate `id`s across files fail closed.

| Key | Type | Required / Default | Purpose |
|---|---|---|---|
| `schema` | `int` (`1`) | Required | Schema version (must be `1`). |
| `id` | `str` | Required | Stack identifier (`^[a-z][a-z0-9-]{0,31}$`, cannot be `"generic"`). |
| `display_name` | `str` (`1..80` chars) | Required unless `extends` is set | Human-readable label (inherited when using `extends`). |
| `extends` | `str` | Optional (`custom/` only) | Built-in stack ID to extend (must equal `id`). |
| `replace_builtin` | `bool` | Optional (`false`, `custom/` only) | Explicit opt-in to completely replace an existing built-in stack. |
| `priority` | `int` (`0..1000`) | Optional (`100`, or inherited) | Deterministic ordering of detected stacks (lower runs first). |
| `exclude_suffixes` | `list[str]` | Optional (`[]`) | Exclude these path endings from direct detection, e.g. Gradle Kotlin DSL in the Kotlin pack. |
| `task_file_suffixes` | `list[str]` | Optional (`[]`) | Additional writable suffixes for task risk matching after a stack is detected in the component. |
| `file_suffixes` | `list[str]` | Optional (`[]`) | Case-insensitive path suffixes that activate this stack. |
| `manifest_files` | `list[str]` | Optional (`[]`) | Project/component root manifest filenames (also create component roots in `inspect`). |
| `path_prefixes` | `list[str]` | Optional (`[]`) | Case-insensitive repo-relative path prefixes that activate this stack. |
| `path_contains` | `list[str]` | Optional (`[]`) | Case-insensitive path substrings that activate this stack (without creating `inspect` component roots). |
| `security_manifest_files` | `list[str]` | Optional (`[]`) | Filenames/suffixes whose modification in `--write` forces `security: true` and `quality` tier. |
| `security_path_patterns` | `list[regex]` | Optional (`[]`) | Case-insensitive regexes against `--write` paths forcing `security: true` and `quality` tier. |
| `security_task_patterns` | `list[regex]` | Optional (`[]`) | Case-insensitive regexes against `--task` (when writing stack `file_suffixes` or `task_file_suffixes` in the same component) forcing `quality` tier. |
| `bridge_write_suffixes` | `list[str]` | Optional (`[]`) | `--write` suffixes that flag a cross-stack native bridge change (`quality` + `bridge_review_guidance`). |
| `bridge_write_contains` | `list[str]` | Optional (`[]`) | `--write` substrings that flag a cross-stack native bridge change. |
| `quality_task_patterns` | `list[regex]` | Optional (`[]`) | Case-insensitive regexes against `--task` (when stack is detected) forcing `quality` tier. |
| `sensitive_code_suffixes` | `list[str]` | Optional (`[]`) | File suffixes scanned for `sensitive_code_patterns` (empty scans all files). |
| `sensitive_code_patterns` | `list[regex]` | Optional (`[]`) | Regexes scanned on newly added diff lines; matches in lower tiers block and require replan as `quality`. |
| `ui_suffixes` | `list[str]` | Optional (`[]`) | Global UI suffixes matched across all `--write` paths (forces at least `balanced` tier and UI checklist). Avoid generic suffixes like `.xml` or `.json`. |
| `review_guidance` | `str` (`<= 2000` chars) | Optional (`""`) | Extra `reviewer` instructions injected when this stack is detected. |
| `mr_review_guidance` | `str` (`<= 2000` chars) | Optional (`""`) | Extra `mr-reviewer` instructions injected when this stack is detected. |
| `bridge_review_guidance` | `str` (`<= 2000` chars) | Optional (`""`) | Extra reviewer/`mr-reviewer` instructions injected when a bridge change is flagged. |
| `checks` | `list[object]` | Optional (`[]`) | Candidate commands for `inspect`: each object requires `manifest` (case-insensitive filename), `label`, `argv` (`list[str]`), and `basis` (`"convention"` \| `"declared"`). Optional: `component` (exact directory such as `"."` or `"mobile/ios"`; default: every component) and `replace_builtin_checks` (`bool`, default `false`; hides all built-in checks for that manifest where this check applies). |
| `suppress_builtin_checks` | `list[object]` | Optional (`[]`, `custom/` only) | Hides built-in `inspect` checks without adding a replacement: each object requires `manifest` (case-insensitive filename) and accepts optional `component`. |
| `analyzer_hook` | `str \| null` | Optional (`null`, or inherited) | Optional built-in hook: `"browser_js"`, `"swift_manifest"`, `"node_package"`, `"jvm_wrapper"`, `"node_server"`, `"spring_config"`, or `"apple_project"`. |
