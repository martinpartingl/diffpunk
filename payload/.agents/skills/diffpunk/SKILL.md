---
name: diffpunk
description: Explicit project-local adaptive multi-agent workflow. Never activate for an ordinary coding request.
---
# DiffPunk 1.2

Only activate for an explicit user request. Read `AGENTS.md` and relevant project skills. Run `python3 .diffpunk/diffpunk.py status` and stop if `enabled` is `false`.

1. **Scope & classification** — Determine the committed `--scope`, exact `--write` paths and real local test commands. Confirm them upfront in `manual` mode. In `auto` mode proceed directly whenever the user's task defines them clearly. Form advisory JSON classification (`task_type`, `complexity`, `risk`, `confidence`, optional booleans `ui_change`, `security_sensitive`, `architectural_change`, `documentation_change`) without spawning a classifier agent. Run `plan` to determine chosen tier, detected stacks, providers, active roles, and automation policy.
   - Pass the same `--test` arguments to `plan` and `start`. Use a JSON argv array at the snapshot root or an object such as `--test '{"cwd":"services/api","argv":["python3","-m","unittest","discover"]}'` for a subdirectory. Omit `cwd` or use `"."` for the root. Never use `null`.
   - Include the files needed by each command in `--scope`. Each subdirectory must contain at least one scoped file in both Git `HEAD` and the candidate. Each command runs directly in a fresh copy.
2. **Interactive vs. automated implementation:** For an existing interactive session, pass `--interactive <provider>` matching the active frontend. When `WAITING_IMPLEMENTER` is returned, edit only approved paths in the printed private workspace; leave the original repository, task state, and Git index untouched until controller application, then run `submit ID`.
3. **Consent & automation policy:**
   - **Manual (default):** Show the plan and ask for explicit scope and sharing approval before passing `--allow-data-sharing` to `start`, `submit`, or `resume`. Inspect `change.patch`, then run `apply ID --confirm` only upon explicit approval.
   - **Auto:** Use only when `automation` reports `auto`. Do not pause to ask for separate scope, data-sharing, or apply approval when the user already requested the task: run `plan`, proceed directly with `start`/`submit` using `--allow-tests` (omit `--allow-data-sharing`), and report the controller's `REVIEW_RESULT` and `AUTO_APPLY_RESULT`. A run started in manual mode retains manual approval.
4. **Extensibility (`inspect`, `stacks`, `providers`):**
   - Run `inspect` on explicit request to scan committed Git `HEAD` into `.diffpunk/state/inspect/report.{md,json}`.
   - If the project uses a `report-only` technology, use `suggested_custom_stacks` in `report.json` to propose a declarative pack for `.diffpunk/stacks/custom/<tech>.json` and validate with `stacks --check` after user approval. To customize a built-in stack, prefer `"extends": "<id>"` in `.diffpunk/stacks/custom/<id>.json` (use `"replace_builtin": true` only when full replacement is explicitly requested). To change `inspect` checks for one directory, use `component` with `replace_builtin_checks` or `suppress_builtin_checks`, then rerun `inspect` to confirm the result.
   - Use `providers` to inspect available CLI agent adapters and `preset list|show|use [--apply]` to manage named model/effort presets in `.diffpunk/presets/` (or pass `--preset <name>` / `--mode <mode>` on `plan`/`start` when requested for a single task).
5. **Storage and history:**
   - Historical recommendations are advisory only; never change role settings without explicit approval.
   - Use `storage` and `cleanup --dry-run` before requesting approval for `cleanup --apply`.
