# Developing DiffPunk

This repository contains the source for the **DiffPunk 1.0.0** distribution.
See [README.md](README.md) for usage documentation and [CHEATSHEET.md](CHEATSHEET.md) for quick commands.

## Repository Layout

- `payload/.diffpunk/` — Project-local controller, modular provider adapters (`providers/`), declarative technology stacks (`stacks/`), deterministic router, static inspector, storage/cleanup, and SQLite history.
- `payload/.agents/skills/diffpunk/` — Agent skill installed into target projects.
- `install.py` — Safe project installer and hash-verified upgrader.
- `create_smoke.py` — Creates isolated `python` or `rust-tauri` smoke repositories.
- `tools/build_release.py` — Builds a deterministic release ZIP in `dist/` and checks version synchronization.
- `tools/apply_preset.py` — Applies a user-supplied JSON model/effort preset to an installed repository.
- `tools/export_preset.py` — Exports an installed repository's role/tier model & effort settings as a portable preset JSON.
- `docs/` — Topic reference guides (`configuration.md`, `workflow.md`, `stacks.md`, `providers.md`, `security.md`) packaged into release archives.
- `examples/` — Ready-to-customize example JSON model presets (`preset-mixed.json`, `preset-mixed-tiered-models.json`) and custom stack packs (`custom-stack-elixir.json`, `custom-stack-python-extends.json`).
- `tests/` — Offline unit, integration, security, and upgrade regression suite.
- `.github/workflows/` — GitHub Actions CI (`ci.yml`) and SemVer tag-driven Release (`release.yml`).

## Verification & Release Build

Run from the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 tools/build_release.py
```

Optional static checks (when `ruff` and `mypy` are installed):

```bash
ruff check .
mypy payload/.diffpunk install.py create_smoke.py tools/
```

## Versioning Policy (SemVer 2.0.0)

DiffPunk follows **Semantic Versioning** (`MAJOR.MINOR.PATCH`, Git tags `vMAJOR.MINOR.PATCH`):

- **`PATCH` (`1.0.x`):** Backwards-compatible bug fixes, security fixes, documentation updates, and stack pattern refinements.
- **`MINOR` (`1.x.0`):** Backwards-compatible new features (new built-in stacks, new optional config/stack keys, new CLI options). Keep prior compatible versions in `TASK_VERSIONS` so pending tasks survive `install.py --upgrade`.
- **`MAJOR` (`x.0.0`):** Breaking changes to `.diffpunk/config.json`, stack pack schema (`schema`), `ProviderAdapter` protocol, or task state format.

## GitHub Actions CI & Releases

- **Pull Requests & `main` ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):** Runs automatically on every PR and push to `main` across Ubuntu + macOS (Python `3.9`, `3.11`, `3.13`), builds and tests the standalone release ZIP, and runs `ruff` + `mypy`. Recommended GitHub repository setting: protect `main` via *Settings → Rules* and require `CI` jobs to pass before merging.
- **Tag Releases ([`.github/workflows/release.yml`](.github/workflows/release.yml)):** Pushing an annotated SemVer tag `vMAJOR.MINOR.PATCH` validates that the tag matches `VERSION` (and synced docs/manifests), runs the test matrix and linters, builds `dist/diffpunk-<VERSION>.zip` + `SHA256SUMS.txt`, and publishes a GitHub Release with auto-generated release notes.

### Cutting a Release (`1.0.0` → `1.x.x`)

1. For any upgrade release (`> 1.0.0`), record SHA-256 digests of the previous release's managed `payload/` files in `previous-<old-version>.json` so `install.py --upgrade` can verify existing installations.
2. Bump `VERSION` in `payload/.diffpunk/local_state.py` (and include prior compatible task versions in `TASK_VERSIONS`).
3. Update `CHANGELOG.md` (move entries under `## [<new-version>] - YYYY-MM-DD` and refresh comparison links) and sync the version in `pyproject.toml`, `README.md`, `CHEATSHEET.md`, `DEVELOPMENT.md`, and (for major/minor bumps) `payload/.agents/skills/diffpunk/SKILL.md`.
4. Run the full test suite and `python3 tools/build_release.py`, open a PR, and merge to `main` once `CI` is green.
5. Tag and push from `main`:
   ```bash
   git tag -a v1.0.0 -m "Release v1.0.0"
   git push origin v1.0.0
   ```
   GitHub Actions (`release.yml`) will verify everything and publish the GitHub Release automatically. (Add `--draft` to `gh release create` in `release.yml` if you prefer manual approval before publishing.)
