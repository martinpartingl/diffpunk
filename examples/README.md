# Examples

Ready-to-customize templates for configuring DiffPunk in your repositories:

- **[preset-mixed.json](preset-mixed.json)** — Reusable role/tier model & effort preset template with placeholder model IDs for `tools/apply_preset.py`. Replace placeholders with the model IDs supported by your installed provider CLIs, preview changes, then apply:
  ```bash
  python3 tools/apply_preset.py /path/to/project --preset examples/preset-mixed.json
  python3 tools/apply_preset.py /path/to/project --preset examples/preset-mixed.json --apply
  ```
- **[preset-mixed-tiered-models.json](preset-mixed-tiered-models.json)** — Concrete mixed `codex` + `antigravity` preset showing explicit `base` + per-tier models (`gpt-6.2-sol`/`gpt-6.2-astra` with `low`/`medium`/`high` effort on `codex`, and effort-encoded `gemini-4-*` model variants with `"effort": null` on `antigravity`). You can also generate a preset from any configured project with:
  ```bash
  python3 tools/export_preset.py /path/to/project --output my-preset.json
  ```
- **[custom-stack-elixir.json](custom-stack-elixir.json)** — Example declarative custom technology stack pack (Elixir). Copy it to `.diffpunk/stacks/custom/elixir.json` inside a target repository and validate:
  ```bash
  python3 .diffpunk/diffpunk.py stacks --check
  ```
- **[custom-stack-python-extends.json](custom-stack-python-extends.json)** — Example customization of a built-in stack using `"extends": "python"`. Inherits all built-in Python detection, security manifests, sensitive-code checks, and guidance while adding project-specific lockfiles, patterns, review guidance, and `pyproject.toml` checks. Copy it to `.diffpunk/stacks/custom/python.json` and validate with `stacks --check`.
  (To completely replace a built-in pack instead of extending it, start from `.diffpunk/stacks/builtin/<id>.json`, save to `.diffpunk/stacks/custom/<id>.json`, and set `"replace_builtin": true`.)
- **Custom CLI provider adapter template** — Located inside the installed payload at `payload/.diffpunk/providers/_template.py.example` (copied to `.diffpunk/providers/_template.py.example` on install). Copy it to `.diffpunk/providers/custom/<provider_name>.py` to integrate another CLI agent such as Claude Code or Gemini CLI.
