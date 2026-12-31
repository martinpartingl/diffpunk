# Changelog

All notable changes to DiffPunk are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.2.0] - 2026-12-31

### Added

- Implementer runs can emit an optional sanitized `COMMIT_MESSAGE` proposal bound to the verified candidate digest (configurable via `--commit-message-language` / `--commit-message-conventional` on `start`, and passable via `--commit-message-proposal` / `--commit-message-proposal-file` on `submit` for interactive sessions). Malformed or oversized proposals are discarded without blocking the run.
- Added `previous-1.1.0.json` hash manifest for verified `1.1.0` → `1.2.0` upgrades via `install.py --upgrade`.

- Custom stack packs can target `inspect` checks at one directory with `component`, hide built-in checks for a manifest with `replace_builtin_checks`, or hide them without a replacement with the top-level `suppress_builtin_checks`. Omit `component` to match all directories. Explicit `null` is invalid. Existing packs remain valid. DiffPunk 1.1.0 and earlier reject packs that use the new fields.
- Custom providers can supply an optional `role_prompt_addendum(*, role, writable)` for the architect, test strategist and implementer. DiffPunk skips incompatible legacy methods. Errors in compatible hooks block the run without spending an AI call.
- `plan` and `start` now accept a working directory for each local test, for example `--test '{"cwd":"services/api","argv":["python3","-m","unittest"]}'`. DiffPunk checks the directory against the committed scope before any AI calls and against the candidate files before running tests. Existing argv arrays still run at the snapshot root.
- Added built-in **Anthropic Claude Code CLI** (`claude`) provider adapter (`payload/.diffpunk/providers/claude.py`) supporting headless `--print --output-format json --no-session-persistence --setting-sources user --strict-mcp-config` via `stdin` (`--permission-mode dontAsk --tools Read,Glob,Grep` for read-only stages; `--permission-mode acceptEdits --tools Read,Glob,Grep,Edit,Write,NotebookEdit` for writable stages), `low`–`max` efforts, dominant `modelUsage` reported-model extraction, `claude-only` / `profile pair` / 3-provider presets, legacy `.diffpunk/providers/custom/claude.py` upgrade shadowing with warning/notice, and fail-closed `is_error`, `subtype`, and `permission_denials` checks.

### Changed

- Generated `suggested_custom_stacks` templates scope each check to its original component so installing a template preserves per-directory suggestions and suppressions.
- Custom checks, overrides and suppressions match manifest names case-insensitively. Built-in stack checks still require the exact filename declared by the pack, such as `Cargo.toml`.
- Review prompts now include a `FAIL` example and require each finding to be a plain nonempty string. The accepted verdict format is unchanged.
- Headless Antigravity prompts now direct all roles to use built-in file tools and avoid shell commands. The implementer can inspect the whole scoped snapshot, including tests and design references, and edit only the exact `--write` paths.
- New installations use a three-provider model preset with GPT-6.2 Sol and GPT-6.3 Astra for architecture and implementation, Claude Sonnet 5.6 and Opus 5.6 for review, and Gemini Helium and Neon for test strategy, documentation, and merge-request review. In custom profiles with three or more configured providers, interactive runs select a different reviewer provider when necessary, preferring the configured `mr-reviewer` settings at the selected tier.
- Explicit single-provider and paired profile selection resets model/effort pins across every role and restores portable tier efforts (`low`, `medium`, `high`) where supported by the adapter.
- Hardened **OpenAI Codex CLI** (`codex`) adapter with `--ephemeral` (prevents persisting snapshots into `~/.codex/sessions`) and refined JSONL parsing so transient `error` events before a final `turn.completed` no longer block recovered runs while `turn.failed` and trailing/fatal `error` events still fail closed.
- Hardened **Google Antigravity CLI** (`agy`) adapter with `--disable-slash-commands` (prevents snapshot `.agents/skills/` expansion in print mode), `--no-server` (keeps execution inside DiffPunk's process group for clean timeout termination), and added `none` to `AntigravityAdapter.supported_efforts`.

## [1.1.0] - 2026-12-18

### Added

- Added project-local named presets under `.diffpunk/presets/` (preserved across `install.py --upgrade`) with `diffpunk.py preset list|show|save|use [--file PATH] [--apply]|delete`, automatic `profile`/`routing.pair` derivation on provider switches, and optional `"description"` metadata.
- Added one-shot run overrides `--preset NAME` / `--preset-file PATH` and `--mode <adaptive|economy|balanced|quality|classic>` on `plan` and `start` (persisted per-run in `state.json` so `resume`/`submit` stay independent of later `config.json` switches).
- Added `max` and `ultra` to `CodexAdapter.supported_efforts` for newer OpenAI Codex models (such as `gpt-6.2-sol` and `gpt-6.2-astra`).
- Added `previous-1.0.0.json` hash manifest for verified `1.0.0` → `1.1.0` upgrades via `install.py --upgrade`.

### Changed

- Relaxed `effort` checks against adapter `supported_efforts` from a hard block to an advisory warning in `role`, `doctor`, and `tools/apply_preset.py` (while keeping strict token syntax validation fail-closed), so future provider effort levels work immediately without requiring a DiffPunk release.
- Documented Windows **WSL2** (native Linux filesystem) requirement and POSIX-only runtime in `README.md` and `docs/security.md`.

## [1.0.0] - 2026-12-06

### Added

- **Project-local, zero-dependency multi-agent controller** (`.diffpunk/diffpunk.py` + `.agents/skills/diffpunk/SKILL.md`), requiring only Python 3.9+ and Git with no global `$HOME` edits or external PyPI packages.
- **Pluggable AI provider adapters** (`.diffpunk/providers/`): built-in **OpenAI Codex CLI** (`codex`, including `none`–`xhigh` reasoning effort) and **Google Antigravity CLI** (`agy`), plus drop-in custom Python adapters under `.diffpunk/providers/custom/`.
- **22 built-in technology stacks & static inspection** (`.diffpunk/stacks/`): declarative JSON packs covering `rust`, `tauri`, `javascript`, `nodejs`, `frontend`, `nextjs`, `angular`, `java`, `kotlin`, `kotlin-multiplatform`, `android`, `spring-boot`, `maven`, `gradle`, `swift`, `ios`, `python`, `go`, `dotnet`, `docker`, `sql-migrations`, and `ci-cd`, static `inspect`, and custom packs with `extends` and `replace_builtin`.
- **Deterministic adaptive routing:** tier selection (`economy`, `balanced`, `quality`) and active role planning without extra classifier LLM calls, fail-closed security/manifest escalation, repair budgets, and local `--design-ref` support.
- **Clean-room execution & verified patching:** disposable out-of-repo snapshot copies for non-interactive stages and local `--test` runs, private interactive handoff under `.diffpunk/state/`, `--test-env` sanitization, `manual` (default) and opt-in `auto` apply policies, and exact-hash patch verification.
- **Evidence, cleanup & portable history:** `storage` inventory, conservative hash-verified `cleanup`, SQLite telemetry (`history.sqlite3`), portable `history export`/`import`, and advisory Wilson-interval learning recommendations.
- **Installation, upgrades & tooling:** safe installer and hash-verified upgrader (`install.py`), smoke repo generator (`create_smoke.py`), portable preset tools (`tools/apply_preset.py`, `tools/export_preset.py`), deterministic release packager (`tools/build_release.py`), topic documentation (`docs/`), and GitHub Actions CI & SemVer Release workflows.

[Unreleased]: https://github.com/martinpartingl/diffpunk/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/martinpartingl/diffpunk/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/martinpartingl/diffpunk/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/martinpartingl/diffpunk/releases/tag/v1.0.0
