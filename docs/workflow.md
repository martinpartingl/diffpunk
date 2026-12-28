# Workflow, Automation & History

## Roles & Activation

| Role | Responsibility | Activation |
|---|---|---|
| `implementer` | Implements the plan within the approved writable paths. The controller runs the approved tests. | Always, through a provider CLI or the existing `--interactive` session. |
| `architect` | Identifies affected interfaces, invariants and observable acceptance criteria. | `quality` tier or `classic` mode. |
| `test-strategist` | Describes inputs, expected outcomes and gaps in scoped tests. The implementer receives the strategy in the plan. | `quality` tier or explicit `--test-strategy`. |
| `reviewer` | Checks behavior against the task, acceptance criteria, test scenarios and candidate diff. Checks documentation impact when the documentation reviewer is inactive. | All code changes. A narrow, high-confidence manual `economy` documentation task can skip this review. Automatic apply requires it. |
| `documentation` (documentation reviewer) | Checks user-facing CLI, API, configuration, examples and migration guidance for concrete discrepancies. | Explicit `--documentation`, classifier `documentation_change`, or `classic` mode. |
| `mr-reviewer` | Checks compatibility, migration requirements and deployment ordering visible in the approved snapshot. | Explicit `--mr-review`. |

The reviewer receives bounded excerpts of the plan and test strategy and counts of passed local commands grouped by runner. A directly targeted scoped Python test filename may be included. Arguments, environment values and raw test output stay out of this summary. A passing command alone does not establish coverage of a specific scenario.

All three review roles return `PASS` with empty findings, `FAIL` with actionable in-scope findings, or `SCOPE_REQUIRED` with the missing path and reason. The response must be a JSON object with only `verdict` and `findings`, and each finding must be a nonempty string. Any other shape blocks the run. A scope request blocks the run without spending a repair attempt. Inspect the finding with `status TASK_ID`. If you approve the additional access, start a new task with the required `--scope` and `--write` paths. The original task retains its original permissions.

## Advisory Classification JSON

Pass via `--classification '<json>'` on `plan` or `start`. Unknown fields fail closed.

- `task_type`: `"unknown"` (default) | `"docs"` | `"test"` | `"bugfix"` | `"feature"` | `"refactor"`
- `complexity`: `"low"` | `"medium"` (default) | `"high"`
- `risk`: `"low"` | `"medium"` (default) | `"high"`
- `confidence`: `"low"` (default) | `"medium"` | `"high"`
- Optional booleans (all default `false`): `ui_change`, `security_sensitive`, `architectural_change`, `documentation_change`

Classification is advisory only: security paths, build/security manifests, sensitive code additions, broad write scopes (`> 5` files), and stack risk signals deterministically escalate to `quality` and cannot be downgraded.

## Task Lifecycle

1. **Plan (read-only, creates no state):**
   ```bash
   python3 .diffpunk/diffpunk.py plan \
     --task 'Implement feature X and update tests' \
     --scope AGENTS.md --scope src --write src/module.py \
     --classification '{"task_type":"feature","complexity":"low","risk":"low","confidence":"high"}'
   ```
2. **Start (automated or interactive):**
   - **Automated:** Runs `architect` / `test-strategist` (if active), `implementer`, local `--test` commands, repair loops (up to `max_repairs`), and independent review gates in disposable clean-room copies, then saves `.diffpunk/state/<TASK_ID>/change.patch`.
   - **Interactive (`--interactive <provider>`):** Stops at `WAITING_IMPLEMENTER` with a private workspace under `.diffpunk/state/<TASK_ID>/interactive-*`. Edit only approved `--write` paths in that workspace, then run:
     ```bash
     python3 .diffpunk/diffpunk.py submit <TASK_ID> --allow-data-sharing --allow-tests
     ```
3. **Inspect & Apply:**
   - Review `.diffpunk/state/<TASK_ID>/change.patch`, then apply to your working tree (DiffPunk never commits or pushes):
     ```bash
     python3 .diffpunk/diffpunk.py apply <TASK_ID> --confirm
     ```
4. **Resume:**
   - For a `BLOCKED` run (not `WAITING_IMPLEMENTER`), resume after resolving the cause:
     ```bash
     python3 .diffpunk/diffpunk.py resume <TASK_ID> --allow-data-sharing --allow-tests
     ```

### Per-Run `plan` / `start` Options

- `--task TEXT` (required) — Task description.
- `--scope PATH` (repeatable, required) — Committed files/directories included in the clean-room copy.
- `--write PATH` (repeatable, required) — Subset of `--scope` allowed to be modified.
- `--test JSON_SPEC` (repeatable, required for `start`) — A JSON argument array or an object with `argv` and an optional `cwd`. See [Local test commands](#local-test-commands).
- `--test-env VAR` (repeatable) — Forward a specific stripped environment variable to local `--test` commands.
- `--classification JSON` — Advisory classification JSON object.
- `--interactive PROVIDER` — Use an existing interactive session as `implementer`.
- `--design-ref PATH` (repeatable) — Committed read-only local design reference file (must be inside `--scope`, not `--write`; enables `ui: true` and at least `balanced` tier).
- `--test-strategy`, `--mr-review`, `--documentation` — Explicitly activate optional roles.
- `--allow-data-sharing`, `--allow-tests` — Explicit consent flags.

### Local test commands

Use an array to run at the snapshot root. Use an object to select a working directory for an individual command. You can mix both forms in a single run.

```bash
python3 .diffpunk/diffpunk.py start \
  --task 'Fix API validation' \
  --scope services/api --write services/api/validation.py \
  --test '["python3","-m","compileall","-q","services/api"]' \
  --test '{"cwd":"services/api","argv":["python3","-m","unittest","discover"]}' \
  --allow-data-sharing --allow-tests
```

- `argv` must be a nonempty array of nonempty strings. DiffPunk executes it directly without an implicit shell. Each command gets a fresh copy of the candidate, so files generated by one command are unavailable to the next.
- Omit `cwd` or use `"."` for the snapshot root. Otherwise, use a normalized relative path such as `services/api`. DiffPunk rejects `null`, absolute paths, `..`, trailing slashes, protected paths and unknown object keys.
- Pass the same tests to `plan` to check paths without running commands. Both `plan` and `start` require at least one committed file under each specified subdirectory in `--scope`. A directory that exists only in your working tree or only under a proposed new `--write` path does not qualify.
- Before running any tests, DiffPunk checks every subdirectory against the verified candidate. Removing the last scoped file under a test directory blocks the run, even if an empty directory remains on disk.

## Manual vs. Automatic Policy (`automation`)

```bash
python3 .diffpunk/diffpunk.py automation         # show effective policy
python3 .diffpunk/diffpunk.py automation auto    # opt in for new runs in this project
python3 .diffpunk/diffpunk.py automation manual  # default: explicit sharing & apply confirmation
```

- In `auto` mode, `--allow-data-sharing` can be omitted on new runs; the controller logs `AUTO_SHARE`, `REVIEW_RESULT`, `AUTO_APPLY_START`, and `AUTO_APPLY_RESULT`, enforces strict `PASS` from every selected review gate on the exact candidate hash, and supports interrupted-apply recovery.
- Manual-origin runs retain manual approval even if the project later switches to `auto`.
- Switching back to `manual` suspends auto-sharing and auto-apply for pending `submit` and `resume` calls.
- `--allow-tests` always remains an explicit consent.

## Storage, Cleanup, History & Learning

```bash
python3 .diffpunk/diffpunk.py storage
python3 .diffpunk/diffpunk.py cleanup --dry-run --older-than 30d --keep-last 5
python3 .diffpunk/diffpunk.py cleanup --apply --older-than 30d --keep-last 5

python3 .diffpunk/diffpunk.py learning on        # or off
python3 .diffpunk/diffpunk.py history
python3 .diffpunk/diffpunk.py history --details
python3 .diffpunk/diffpunk.py history export --output metrics.json
python3 .diffpunk/diffpunk.py history import /other/repo/.diffpunk/state/exports/metrics.json --use-for-learning
```

- `cleanup` defaults to `--dry-run`, `--older-than 30d` (units `s`, `m`, `h`, `d`, `w`), and `--keep-last 5` (non-negative integer). It only prunes verified `APPLIED` tasks after flushing durable `history-compact.json`.
- History telemetry is stored locally in `.diffpunk/state/history.sqlite3`. Exports contain only applied telemetry (no prompts, source code, or diffs).
- `learning` produces conservative observational Wilson-interval recommendations only; it never mutates `config.json`.
