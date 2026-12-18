# Changelog

All notable changes to DiffPunk are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/martinpartingl/diffpunk/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/martinpartingl/diffpunk/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/martinpartingl/diffpunk/releases/tag/v1.0.0
