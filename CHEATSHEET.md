# DiffPunk 1.2.0 — Cheatsheet

Run all `diffpunk.py` commands from the target repository's Git root. Fresh installations start OFF.
For full schemas and options, see [docs/configuration.md](docs/configuration.md), [docs/workflow.md](docs/workflow.md), [docs/stacks.md](docs/stacks.md), and [docs/providers.md](docs/providers.md).

## Setup & Discovery

```bash
python3 .diffpunk/diffpunk.py doctor
python3 .diffpunk/diffpunk.py providers
python3 .diffpunk/diffpunk.py stacks --check
python3 .diffpunk/diffpunk.py inspect
python3 .diffpunk/diffpunk.py mode adaptive      # adaptive | economy | balanced | quality | classic
python3 .diffpunk/diffpunk.py budget 12          # per-run AI call cap (1..50, default 12)
python3 .diffpunk/diffpunk.py on
python3 .diffpunk/diffpunk.py status
python3 .diffpunk/diffpunk.py roles
```

## Provider Profiles & Role Pins

```bash
python3 .diffpunk/diffpunk.py profile single codex
python3 .diffpunk/diffpunk.py profile pair codex antigravity
python3 .diffpunk/diffpunk.py role implementer --tier economy --effort low
python3 .diffpunk/diffpunk.py role implementer --tier balanced --effort medium
python3 .diffpunk/diffpunk.py role implementer --tier quality --effort high
python3 .diffpunk/diffpunk.py role reviewer --model default --effort default
```

- The default uses Codex, Claude, and Antigravity (`custom`). In interactive mode, Claude reviews Codex and Antigravity changes, and Antigravity reviews Claude changes. `profile mixed` selects the Codex/Antigravity pair, `profile pair` selects a pair explicitly, and `profile single` selects a single provider. See [docs/configuration.md](docs/configuration.md).
- Profile selection resets all role pins to CLI default models and basic `low` / `medium` / `high` tier efforts where supported. Use `preset save` to retain customized pins for later reuse.
- `--model default` / `--effort default` clears pins to `null`. Known `supported_efforts`: `codex` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`), `antigravity` (`none`, `low`, `medium`, `high`, `xhigh`, `max`), `claude` (`low`, `medium`, `high`, `xhigh`, `max`); unrecognized safe tokens warn on `stderr` and still pass through.

## Named Presets (`.diffpunk/presets/`)

```bash
python3 .diffpunk/diffpunk.py preset list
python3 .diffpunk/diffpunk.py preset show agy-impl
python3 .diffpunk/diffpunk.py preset save my-setup --description "Codex impl + Antigravity review"
python3 .diffpunk/diffpunk.py preset use agy-impl            # dry-run preview
python3 .diffpunk/diffpunk.py preset use agy-impl --apply    # write config.json
python3 .diffpunk/diffpunk.py preset use --file /path/to/shared.json --apply
python3 .diffpunk/diffpunk.py preset delete my-setup
```

## Planning & Running a Task

```bash
python3 .diffpunk/diffpunk.py plan \
  --task 'Implement feature X and update tests' \
  --scope AGENTS.md --scope src --write src/module.py \
  --classification '{"task_type":"feature","complexity":"low","risk":"low","confidence":"high"}'

python3 .diffpunk/diffpunk.py start \
  --task 'Implement feature X and update tests' \
  --scope AGENTS.md --scope src --write src/module.py \
  --test '["python3","-m","unittest","-v"]' \
  --allow-data-sharing --allow-tests
```

*(Optional `plan`/`start` flags: `--preset NAME` / `--preset-file PATH`, `--mode adaptive|economy|balanced|quality|classic`, `--test-env VAR`, `--design-ref PATH`, `--test-strategy`, `--mr-review`, `--documentation`.)*

For a monorepo, pass the same `--test` options to `plan` and `start`. Here `plan` validates the paths without running the commands. During `start`, the first check runs at the snapshot root and the second inside `services/api`.

```bash
python3 .diffpunk/diffpunk.py plan \
  --task 'Fix API validation' \
  --scope services/api --write services/api/validation.py \
  --test '["python3","-m","compileall","-q","services/api"]' \
  --test '{"cwd":"services/api","argv":["python3","-m","unittest","discover"]}'
```

Each command gets a fresh copy. A subdirectory must contain a scoped file both in Git `HEAD` and in the candidate. Omit `cwd` or use `"."` for the root. See [Local test commands](docs/workflow.md#local-test-commands).

For an existing interactive session, add `--interactive <provider>`, edit only the printed private workspace, then run:

```bash
python3 .diffpunk/diffpunk.py submit TASK_ID --allow-data-sharing --allow-tests
python3 .diffpunk/diffpunk.py status --id TASK_ID
python3 .diffpunk/diffpunk.py apply TASK_ID --confirm
```

For a `BLOCKED` run (not `WAITING_IMPLEMENTER`):

```bash
python3 .diffpunk/diffpunk.py resume TASK_ID --allow-data-sharing --allow-tests
```

## Manual vs. Automatic Policy

```bash
python3 .diffpunk/diffpunk.py automation
python3 .diffpunk/diffpunk.py automation auto
python3 .diffpunk/diffpunk.py automation manual
```

In `auto` mode, omit `--allow-data-sharing` on new runs (keep `--allow-tests`).

## Custom Stacks, Providers & Presets

- Custom / extended stacks: `.diffpunk/stacks/custom/<id>.json` (`"extends": "<id>"` or `"replace_builtin": true`; see [docs/stacks.md](docs/stacks.md)).
- Target or hide `inspect` checks per component: `component`, `replace_builtin_checks`, `suppress_builtin_checks` (see [Targeting and Suppressing `inspect` Checks](docs/stacks.md#4-targeting-and-suppressing-inspect-checks)).
- Custom provider adapters: `.diffpunk/providers/custom/<provider>.py` (start from `.diffpunk/providers/_template.py.example`; see [docs/providers.md](docs/providers.md)).
- Export / apply a reusable JSON model & effort preset across repositories:
  ```bash
  python3 tools/export_preset.py /path/to/source-project --output /path/to/my-preset.json
  python3 tools/apply_preset.py /path/to/project --preset /path/to/my-preset.json
  python3 tools/apply_preset.py /path/to/project --preset /path/to/my-preset.json --apply
  ```

## Storage, Cleanup, and History

```bash
python3 .diffpunk/diffpunk.py storage
python3 .diffpunk/diffpunk.py cleanup --dry-run --older-than 30d --keep-last 5
python3 .diffpunk/diffpunk.py cleanup --apply --older-than 30d --keep-last 5

python3 .diffpunk/diffpunk.py learning on
python3 .diffpunk/diffpunk.py history
python3 .diffpunk/diffpunk.py history --details
python3 .diffpunk/diffpunk.py history export --output history.json
python3 .diffpunk/diffpunk.py history import /other/project/.diffpunk/state/exports/history.json --use-for-learning
```
