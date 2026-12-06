# Custom Technology Stacks

Place project-specific stack definitions (`<stack-id>.json`) in this directory.
Files here are preserved across `install.py --upgrade`.

## 1. Adding a New Technology or Framework Pack

1. Run static inspection from your project Git root:
   ```bash
   python3 .diffpunk/diffpunk.py inspect
   ```
2. Open `.diffpunk/state/inspect/report.json` and review `suggested_custom_stacks`
   for any `report-only` technology detected in your repository.
3. Ask your AI assistant (or edit manually) to refine the suggested template and
   save it as `.diffpunk/stacks/custom/<stack-id>.json`.
4. Validate your custom stack packs:
   ```bash
   python3 .diffpunk/diffpunk.py stacks --check
   ```

Because `StackRegistry` supports multiple matching stacks per repository or file,
you can also add a standalone framework pack with its own unique `id` (for
example `django.json` alongside the built-in `python` pack) without modifying or
replacing any built-in stack.

## 2. Extending a Built-in Stack (Recommended)

To customize a built-in stack (`rust`, `tauri`, `javascript`, `nodejs`, `frontend`, `nextjs`, `angular`,
`java`, `kotlin`, `kotlin-multiplatform`, `android`, `spring-boot`, `maven`, `gradle`, `swift`, `ios`,
`python`, `go`, `dotnet`, `docker`, `sql-migrations`, `ci-cd`) without losing its detection
rules, security guardrails, or future upstream updates, set `"extends"` to the
same built-in `id`:

```json
{
  "schema": 1,
  "id": "python",
  "extends": "python",
  "security_manifest_files": ["requirements-prod.txt"],
  "review_guidance": "Also check project-specific async lifecycles and migrations.",
  "checks": [
    {
      "manifest": "pyproject.toml",
      "label": "test",
      "argv": ["uv", "run", "pytest"],
      "basis": "declared"
    }
  ]
}
```

When `"extends"` is set:
- `display_name`, `priority`, and `analyzer_hook` are inherited unless specified.
- List fields (`file_suffixes`, `manifest_files`, `security_manifest_files`,
  `sensitive_code_patterns`, etc.) are merged additively with the built-in pack.
- Guidance fields (`review_guidance`, `mr_review_guidance`,
  `bridge_review_guidance`) are appended to the built-in guidance.
- `checks` are merged by `(manifest, label)`: new entries are added, and an
  entry with the same `(manifest, label)` replaces the built-in check.

## 3. Completely Replacing a Built-in Stack (`replace_builtin`)

A custom pack using a built-in `id` **without** `"extends"` fails closed by
default so security rules are never dropped accidentally. If you intentionally
want to replace a built-in pack from scratch (for example, to remove built-in
patterns or checks):

1. Copy `.diffpunk/stacks/builtin/<id>.json` to `.diffpunk/stacks/custom/<id>.json`.
2. Add `"replace_builtin": true` and edit the full definition (`display_name` is
   required; `"extends"` cannot be combined with `"replace_builtin": true`).
3. Validate with `python3 .diffpunk/diffpunk.py stacks --check`.

## 4. Stack Pack Schema Reference (`schema: 1`)

Unknown keys fail closed. Maximum file size is `256 KiB`.

| Key | Type | Required / Default | Purpose |
|---|---|---|---|
| `schema` | `int` (`1`) | Required | Schema version (must be `1`). |
| `id` | `str` | Required | Stack identifier (`^[a-z][a-z0-9-]{0,31}$`, cannot be `"generic"`). |
| `display_name` | `str` (`1..80` chars) | Required unless `extends` is set | Human-readable label (inherited when using `extends`). |
| `extends` | `str` | Optional (`custom/` only) | Built-in stack ID to extend (must equal `id`; mutually exclusive with `replace_builtin: true`). |
| `replace_builtin` | `bool` | Optional (`false`, `custom/` only) | Must be `true` to completely replace an existing built-in stack. |
| `priority` | `int` (`0..1000`) | Optional (`100`, or inherited) | Deterministic ordering of detected stacks (lower runs first). |
| `exclude_suffixes` | `list[str]` | Optional (`[]`) | Exclude these path endings from direct detection, e.g. Gradle Kotlin DSL in the Kotlin pack. |
| `task_file_suffixes` | `list[str]` | Optional (`[]`) | Additional writable suffixes for task risk matching after a stack is detected in the component. |
| `file_suffixes` | `list[str]` | Optional (`[]`) | Case-insensitive path suffixes that activate this stack (e.g. `[".go"]`). |
| `manifest_files` | `list[str]` | Optional (`[]`) | Project/component root manifest filenames (also create component roots in `inspect`). |
| `path_prefixes` | `list[str]` | Optional (`[]`) | Case-insensitive repository-relative path prefixes that activate this stack. |
| `path_contains` | `list[str]` | Optional (`[]`) | Case-insensitive path substrings that activate this stack (without creating `inspect` component roots). |
| `security_manifest_files` | `list[str]` | Optional (`[]`) | Filenames/suffixes whose modification in `--write` forces `security: true` and `quality` tier. |
| `security_path_patterns` | `list[regex]` | Optional (`[]`) | Case-insensitive regexes against `--write` paths forcing `security: true` and `quality` tier. |
| `security_task_patterns` | `list[regex]` | Optional (`[]`) | Case-insensitive regexes against `--task` (when writing stack `file_suffixes` or `task_file_suffixes` in the same component) forcing `quality` tier. |
| `bridge_write_suffixes` | `list[str]` | Optional (`[]`) | `--write` suffixes that flag a cross-stack native bridge change (forces `quality` + `bridge_review_guidance`). |
| `bridge_write_contains` | `list[str]` | Optional (`[]`) | `--write` substrings that flag a cross-stack native bridge change. |
| `quality_task_patterns` | `list[regex]` | Optional (`[]`) | Case-insensitive regexes against `--task` (when stack is detected) forcing `quality` tier. |
| `sensitive_code_suffixes` | `list[str]` | Optional (`[]`) | File suffixes scanned for `sensitive_code_patterns` (empty scans all files). |
| `sensitive_code_patterns` | `list[regex]` | Optional (`[]`) | Regexes scanned on newly added diff lines; matches in lower tiers block and require replan as `quality`. |
| `ui_suffixes` | `list[str]` | Optional (`[]`) | Global UI file suffixes (matched across all `--write` paths; forces at least `balanced` tier and UI checklist). Avoid generic suffixes like `.xml` or `.json`. |
| `review_guidance` | `str` (`<= 2000` chars) | Optional (`""`) | Extra reviewer instructions injected when this stack is detected. |
| `mr_review_guidance` | `str` (`<= 2000` chars) | Optional (`""`) | Extra `mr-reviewer` instructions injected when this stack is detected. |
| `bridge_review_guidance` | `str` (`<= 2000` chars) | Optional (`""`) | Extra reviewer/`mr-reviewer` instructions injected when a bridge change is flagged. |
| `checks` | `list[object]` | Optional (`[]`) | Candidate commands for `inspect`: each object requires `manifest`, `label`, `argv` (`list[str]`), and `basis` (`"convention"` \| `"declared"`). |
| `analyzer_hook` | `str \| null` | Optional (`null`, or inherited) | Optional built-in hook: `"browser_js"`, `"swift_manifest"`, `"node_package"`, `"jvm_wrapper"`, `"node_server"`, `"spring_config"`, or `"apple_project"`. |
