# Configuration Reference

Project settings live in `.diffpunk/config.json` and are preserved across `install.py --upgrade`. Unknown keys, duplicate JSON keys, or out-of-range values fail closed.

## `.diffpunk/config.json` Schema

| Setting | Default | Allowed values | How to change |
|---|---|---|---|
| `enabled` | `false` | `true` / `false` | `on` / `off` |
| `automation` | `"manual"` | `"manual"`, `"auto"` | `automation [manual\|auto]` |
| `profile` | `"mixed"` | `"mixed"`, `"single"`, `"custom"`, `"<provider>-only"` | `profile mixed \| single <p> \| pair <impl> <rev> \| <p>-only` |
| `max_repairs` | `2` | integer `0..3` (max repair loops per run) | edit `.diffpunk/config.json` |
| `timeout_seconds` | `600` | integer `10..3600` (per agent or test step) | edit `.diffpunk/config.json` |
| `roles.<role>.provider` | `codex` (`architect`, `implementer`, `test-strategist`) / `antigravity` (`reviewer`, `documentation`, `mr-reviewer`) | any registered provider ID | `role <role> --provider <p>` or `profile` |
| `roles.<role>.model` | `null` | model token string or `null` (CLI default) | `role <role> --model <id\|default>` |
| `roles.<role>.effort` | `null` | effort token string (warns if outside adapter `supported_efforts`) or `null` (CLI default) | `role <role> --effort <lvl\|default>` |
| `routing.mode` | `"adaptive"` | `"adaptive"`, `"economy"`, `"balanced"`, `"quality"`, `"classic"` | `mode <name>` |
| `routing.max_ai_calls` | `12` | integer `1..50` (per-run AI call budget) | `budget <N>` |
| `routing.learning_enabled` | `true` | `true` / `false` | `learning on\|off` |
| `routing.pair` | `{"implementer": "codex", "reviewer": "antigravity"}` | optional `{implementer, reviewer}` (two distinct providers) | `profile mixed` / `profile pair <impl> <rev>` |
| `routing.tiers.<tier>.<role>` | `economy: {effort: "low"}`, `balanced: {effort: "medium"}`, `quality: {effort: "high"}` | optional `{model, effort}` per tier (`economy`, `balanced`, `quality`) | `role <role> --tier <tier> --model ... --effort ...` |

## Provider Profiles (`profile`)

- **`mixed` (default):** Two-provider pairing configured via `profile mixed` (`codex` + `antigravity`) or `profile pair <impl_provider> <rev_provider>`. Assigns `architect`, `implementer`, and `test-strategist` to the first provider and `reviewer`, `documentation`, and `mr-reviewer` to the second, sets `routing.pair`, and in `--interactive <provider>` mode automatically routes `reviewer` to the paired opposite provider (with `model: null`, `effort: null`).
- **`<provider>-only` (e.g., `codex-only`, `antigravity-only`, `claude-only`):** Single-provider setup configured via `profile single <provider>` or `profile <provider>-only`. Assigns all six roles to one provider and removes `routing.pair`.
- **`custom`:** Set automatically whenever you assign a provider on an individual role (`role <role> --provider <p>` or `tools/apply_preset.py`). Preserves per-role provider choices without automatic `--interactive` reviewer flipping.

Changing a role's provider resets that role's prior `model`/`effort` pins and tier overrides so incompatible model or effort settings are never carried across providers.

## Routing Modes (`routing.mode`)

- **`adaptive` (default):** Picks the minimum safe tier (`economy`, `balanced`, or `quality`) from classification, paths, and stack risk signals.
- **`economy` / `balanced` / `quality`:** Sets a minimum tier floor; high-risk or security signals still escalate to `quality` and cannot be downgraded.
- **`classic`:** Uses base `roles.<role>` settings directly (no tier overrides) and always includes `architect` and `documentation`.

## Models & Effort Levels

By default, all roles leave `model: null` (using each CLI's own default model) and configure tier efforts as `economy: low`, `balanced: medium`, `quality: high` (base `effort: null` is used in `classic` mode).

Built-in adapter known `supported_efforts` (inspectable via `python3 .diffpunk/diffpunk.py providers`):
- **`codex`:** `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`
- **`antigravity`:** `none`, `low`, `medium`, `high`, `xhigh`, `max`
- **`claude`:** `low`, `medium`, `high`, `xhigh`, `max`

> **Note:** DiffPunk enforces strict token syntax on `effort` (rejecting unsafe characters or flag-like values), while checking against `supported_efforts` as an **advisory warning** in `role`, `doctor`, and `tools/apply_preset.py`. New provider effort levels work immediately without waiting for a DiffPunk release; actual support for each level (`none`, `minimal`, `xhigh`, `max`, `ultra`, etc.) is enforced by your installed provider CLI and selected model (`low`, `medium`, and `high` are the safest cross-model defaults).

Role pinning commands:

```bash
python3 .diffpunk/diffpunk.py roles
python3 .diffpunk/diffpunk.py role reviewer --provider antigravity --model default --effort high
python3 .diffpunk/diffpunk.py role implementer --tier quality --model <id> --effort high
```

- Omitting `--tier` updates the base setting and clears that field's tier overrides.
- Passing `--model default` or `--effort default` clears the pin back to `null`.
- `--provider` can only be set on the base role (never with `--tier`).

## Named Presets (`.diffpunk/presets/`) & One-Shot Run Overrides

DiffPunk supports project-local named presets under `.diffpunk/presets/<name>.json` (preserved across `install.py --upgrade`) so you can switch complete multi-provider model/effort setups without losing pins or hand-editing `config.json`:

```bash
python3 .diffpunk/diffpunk.py preset save codex-impl --description "Codex implementer + Antigravity reviewer"
python3 .diffpunk/diffpunk.py preset list
python3 .diffpunk/diffpunk.py preset show codex-impl
python3 .diffpunk/diffpunk.py preset use agy-impl              # dry-run preview
python3 .diffpunk/diffpunk.py preset use agy-impl --apply      # write to .diffpunk/config.json
python3 .diffpunk/diffpunk.py preset use --file /path/to/shared-preset.json --apply
python3 .diffpunk/diffpunk.py preset delete old-setup
```

You can also override the preset and/or routing mode for a **single run** without modifying `.diffpunk/config.json`:

```bash
python3 .diffpunk/diffpunk.py plan --preset agy-impl --mode quality --task "..." --scope ... --write ...
python3 .diffpunk/diffpunk.py start --preset agy-impl --mode quality --interactive antigravity --task "..." --scope ... --write ... --test '...' --allow-data-sharing --allow-tests
python3 .diffpunk/diffpunk.py start --preset-file /path/to/shared-preset.json --task "..." ...
```

- One-shot `--preset` / `--preset-file` / `--mode` runs store their effective config snapshot in `state.json` (`run_overrides`), so `resume`/`submit`/`apply` continue cleanly even if `.diffpunk/config.json` changes later.
- `--mode economy` still obeys all safety invariants (high-risk and security-sensitive tasks always escalate to `quality`).

## Exporting & Applying Reusable Model Presets Across Repositories

To export a project's current role/tier model & effort settings into a portable preset JSON (without touching `.diffpunk/state/` or loading unused custom providers):

```bash
python3 tools/export_preset.py /path/to/source-project
python3 tools/export_preset.py /path/to/source-project --output /path/to/my-preset.json
```

Pass `--force` to overwrite an existing `--output` file. The exported file records each role's `provider`, `base`, and effective `economy`/`balanced`/`quality` settings so applying it to another repository reproduces the exact same behavior.

To apply a preset from outside the repository (exported or customized from [examples/preset-mixed.json](../examples/preset-mixed.json) / [examples/preset-mixed-tiered-models.json](../examples/preset-mixed-tiered-models.json)):

```bash
python3 tools/apply_preset.py /path/to/project --preset examples/preset-mixed.json
python3 tools/apply_preset.py /path/to/project --preset examples/preset-mixed.json --apply
```

Preset JSON schema:
- Top-level object must contain `"roles"` and an optional `"description"` string (presets never modify `enabled`, `automation`, `routing.mode`, `max_ai_calls`, `max_repairs`, or `timeout_seconds`).
- Each `"roles.<role>"` entry accepts optional `"provider"`, `"base"` (`{"model": ..., "effort": ...}`), and `"tiers"` (`"economy"` / `"balanced"` / `"quality"` -> `{"model": ..., "effort": ...}`).
- If `"base"` is omitted, `"balanced"` tier values are copied to `"base"`.
- `profile` and `routing.pair` are derived automatically from the resulting role providers (all 6 roles on one provider → `<provider>-only`; `architect`/`implementer`/`test-strategist` on provider A and `reviewer`/`documentation`/`mr-reviewer` on distinct provider B → `mixed` with `routing.pair`; any 3+ provider or asymmetric mix → `custom`).
- `--apply` refuses to run while normal resumable (`WAITING_IMPLEMENTER`, `READY`, `RUNNING`, `BLOCKED`) tasks depend on the prior `roles`/`routing` snapshot.
