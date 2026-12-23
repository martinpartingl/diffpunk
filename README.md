# DiffPunk 1.1.0

A standalone, zero-dependency, project-local controller for cooperative multi-agent software development. It orchestrates pluggable CLI coding agents (built-in **OpenAI Codex CLI**, **Google Antigravity CLI**, and **Anthropic Claude Code CLI**, plus a clean adapter interface for adding other CLI agents) over an explicit, committed slice of your Git repository.

Nothing is installed into `$HOME/.codex`, `$HOME/.gemini`, `$HOME/.claude`, or `$HOME/.local/bin`.

## Core Capabilities

- **Explicit scope & clean-room isolation:** Non-interactive agent stages and local `--test` commands execute in disposable copies outside your repository; `--interactive` handoff uses a private workspace under `.diffpunk/state/`. Unrelated local changes stay untouched.
- **Pluggable AI providers (`.diffpunk/providers/`):** Built-in `codex`, `antigravity`, and `claude` adapters plus drop-in custom Python adapters in `.diffpunk/providers/custom/`.
- **Modular technology stacks (`.diffpunk/stacks/`):** 22 built-in declarative JSON packs (`rust`, `tauri`, `javascript`, `nodejs`, `frontend`, `nextjs`, `angular`, `java`, `kotlin`, `kotlin-multiplatform`, `android`, `spring-boot`, `maven`, `gradle`, `swift`, `ios`, `python`, `go`, `dotnet`, `docker`, `sql-migrations`, `ci-cd`) plus `inspect`, `extends`, and `replace_builtin` support in `.diffpunk/stacks/custom/`.
- **Deterministic adaptive routing:** No extra classifier LLM call. Advisory classification combined with path/stack risk signals selects `economy`, `balanced`, or `quality` tier and active roles. High-risk paths and manifests enforce `quality` and cannot be downgraded.
- **Manual and optional automatic apply:** Default `manual` mode requires explicit consent and `apply TASK_ID --confirm`. Opt-in `auto` mode logs every review/apply receipt and enforces strict `PASS` on the exact candidate hash. Never commits or pushes.
- **Local evidence, cleanup & portable history:** Tracks telemetry in `.diffpunk/state/history.sqlite3`, safely prunes applied artifacts, and supports `history export`/`import` plus advisory Wilson-interval recommendations.

## Requirements

- macOS or Linux (POSIX). On **Windows**, run inside **WSL2** with the repository on the Linux filesystem (e.g., `~/projects/...`, not `/mnt/c/...`); native Windows (PowerShell / `cmd.exe`) is not supported because DiffPunk relies on POSIX `fcntl.flock`, `dir_fd`/`O_NOFOLLOW` guards, and process groups.
- Python 3.9+ (standard library only — zero PyPI dependencies)
- Git
- Authenticated provider CLIs on `PATH` with access to the configured models. The default preset uses `codex`, `agy`, and `claude` (Claude Code v2.1.354+ for Claude 5.6); `profile single <provider>` and `profile pair <impl> <reviewer>` support smaller provider setups.

## Installation & Upgrade

Preview, then install into a real Git repository root (with at least one commit):

```bash
python3 install.py /absolute/path/to/project
python3 install.py /absolute/path/to/project --install
```

Fresh installations start **OFF** (`enabled: false`, `automation: manual`). For future releases (`1.0.0` → `1.x.x`), run `install.py /path/to/project --upgrade` (dry-run) and `--upgrade --install`; verified managed files are backed up under `.diffpunk/state/upgrade-backup-*` while `config.json`, `.diffpunk/presets/`, `.diffpunk/stacks/custom/`, and `.diffpunk/providers/custom/` are always preserved.

## Quick Start (Isolated Smoke Test)

```bash
python3 create_smoke.py /tmp/diffpunk-smoke
cd /tmp/diffpunk-smoke

# The default uses all three provider CLIs and the pinned models.
# If you have fewer CLIs or lack access to the models, select a profile before doctor:
# python3 .diffpunk/diffpunk.py profile single codex
# python3 .diffpunk/diffpunk.py profile pair codex antigravity

python3 .diffpunk/diffpunk.py doctor
python3 .diffpunk/diffpunk.py providers
python3 .diffpunk/diffpunk.py stacks --check
python3 .diffpunk/diffpunk.py on

python3 .diffpunk/diffpunk.py start \
  --task 'Implement is_even in parity.py; preserve existing tests.' \
  --scope AGENTS.md \
  --scope parity.py \
  --scope test_parity.py \
  --write parity.py \
  --test '["python3","-m","unittest","-v"]' \
  --allow-data-sharing --allow-tests
```

Review `.diffpunk/state/TASK_ID/change.patch`, then apply to your working tree:

```bash
python3 .diffpunk/diffpunk.py apply TASK_ID --confirm
python3 -m unittest -v
```

For a monorepo, use `--test '{"cwd":"services/api","argv":["python3","-m","unittest"]}'` to run a command inside a scoped subdirectory. See [Local test commands](docs/workflow.md#local-test-commands) for scope requirements and examples.

## Documentation

- **[Cheatsheet](CHEATSHEET.md)** — Quick copy-paste CLI command reference.
- **[Configuration Reference](docs/configuration.md)** — Complete `.diffpunk/config.json` schema, provider profiles (`mixed`, `<provider>-only`, `custom`), routing modes, model & effort pinning, and reusable presets (`tools/apply_preset.py`).
- **[Workflow, Automation & History](docs/workflow.md)** — Roles, advisory classification, task lifecycle (`plan`/`start`/`submit`/`resume`/`apply`), local `--design-ref` references, `manual` vs. `auto` policy, `storage`/`cleanup`, and `history`/`learning`.
- **[Technology Stacks & Inspection](docs/stacks.md)** — All 22 built-in stacks, static `inspect`, creating custom packs, extending (`extends`) or replacing (`replace_builtin`) built-in stacks, and full stack JSON schema.
- **[AI Providers & Custom Adapters](docs/providers.md)** — Built-in `codex`/`antigravity`/`claude` adapters, `supported_efforts`, and authoring custom `ProviderAdapter` modules.
- **[Security Model & Limitations](docs/security.md)** — Isolation guarantees, `safe_path()`, `--test-env` sanitization, and explicit trust boundaries.
- **[Examples](examples/README.md)** — Ready-to-customize JSON presets and stack templates.
- **[Changelog](CHANGELOG.md)** — Version history following Keep a Changelog & SemVer.
- **[Development Guide](DEVELOPMENT.md)** — Repository layout, tests, and release cutting.

## Offline Tests

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

All tests use simulated local provider stubs (`tests/fake_cli.py`) and real Git repositories in temporary directories. No live provider calls or external network connections are made.

## License

Source-available under the **Functional Source License, Version 1.1, MIT Future License (`FSL-1.1-MIT`)** — see [LICENSE](LICENSE) (also installed into `.diffpunk/LICENSE`).

- **Personal & commercial development use:** You may freely use and modify DiffPunk for personal projects and internal company development, including building and shipping proprietary or commercial software. Installing `.diffpunk/` as a development tool does not affect the license of your project.
- **No competing products or services:** You may not offer DiffPunk as a competing commercial product or service.
- **Future MIT conversion:** Each released version automatically converts to the standard MIT License two years after its release date.
