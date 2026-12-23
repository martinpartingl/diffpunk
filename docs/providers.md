# AI Providers & Custom Adapters

DiffPunk is provider-agnostic. All CLI coding agents implement the `ProviderAdapter` protocol defined in [payload/.diffpunk/providers/base.py](../payload/.diffpunk/providers/base.py).

List discovered providers and their `supported_efforts`:

```bash
python3 .diffpunk/diffpunk.py providers
python3 .diffpunk/diffpunk.py doctor
```

## Built-in Providers

| Provider | Executable | Supported Efforts | Invocation Summary | Notes |
|---|---|---|---|---|
| `codex` | `codex` | `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra` | `codex exec --json --ephemeral --sandbox <workspace-write\|read-only> --output-last-message <file>` (prompt via `stdin`) | Effort passed via `--config model_reasoning_effort="..."` (currently the only CLI override supported by `codex exec`). `--ephemeral` avoids persisting session transcripts to `~/.codex/sessions`. Transient `error` events before a final `turn.completed` do not fail recovered runs. |
| `antigravity` | `agy` | `none`, `low`, `medium`, `high`, `xhigh`, `max` | `agy --sandbox --disable-slash-commands --no-server --mode=<accept-edits\|plan> --output-format json --print <prompt>` | Disables repo slash-command/skill expansion (`--disable-slash-commands`) and shared background servers (`--no-server`), enforces a safe `argv` prompt byte guard (`100 KiB` on Linux, `256 KiB` on macOS), and fails closed on structured or stderr permission denials. |
| `claude` | `claude` | `low`, `medium`, `high`, `xhigh`, `max` | `claude --print --output-format json --no-session-persistence --setting-sources user --strict-mcp-config` + `--permission-mode acceptEdits --tools Read,Glob,Grep,Edit,Write,NotebookEdit` (writable) or `--permission-mode dontAsk --tools Read,Glob,Grep` (read-only), prompt via `stdin` | Ignores repo `.claude/settings.json` hooks via `--setting-sources user`, disables MCP server launches via `--strict-mcp-config`, allowlists built-in tools via `--tools`, has no OS-level `--sandbox` flag (see [Security Model](security.md)), extracts dominant `reported_model` from `modelUsage`, and fails closed on `is_error`, non-`success` `subtype`, or `permission_denials` (matching `agy`). Legacy `.diffpunk/providers/custom/claude.py` files are skipped with a warning after upgrade. |

### Headless Antigravity sessions

DiffPunk asks every headless Antigravity role to use built-in file tools and avoid terminal, Git and shell commands, including read-only commands. The architect and test strategist inspect files without editing. The implementer can inspect the entire scoped snapshot, including read-only tests and design references, and edit only the exact `--write` paths.

The three review roles receive separate instructions with the controller's validation evidence. These prompts guide tool use. The controller still checks for permission denials and verifies file changes against the approved paths.

## Adding a Custom Provider Adapter (e.g., Gemini CLI, OpenCode)

1. Copy `.diffpunk/providers/_template.py.example` to `.diffpunk/providers/custom/<name>.py`.
   - For hyphenated provider IDs (such as `my-agent`), name the file with underscores (`my_agent.py`) so Python can import it cleanly.
   - Built-in provider IDs (`codex`, `antigravity`, `claude`) cannot be overridden.
2. Implement `ProviderAdapter` and expose `get_adapter()`:
   - `name: str` — lowercase identifier (`^[a-z][a-z0-9-]{0,31}$`)
   - `executable: str` — CLI binary name on `PATH`
   - `supported_efforts: frozenset[str]` — known effort tokens used for advisory warnings in `role`, `doctor`, and `apply_preset.py` (unrecognized syntactically safe tokens still pass through to the CLI)
   - `check_cli() -> str` — verify binary availability, required flags, and return a version string
   - `build_invocation(*, role, writable, model, effort, prompt, answer_path) -> ProviderInvocation`
   - `parse_response(log_dir: Path) -> ProviderResult`
   - `review_prompt_addendum(*, tests_verified_count: int | None) -> str`
3. Verify discovery:
   ```bash
   python3 .diffpunk/diffpunk.py providers
   ```
4. Assign it to any role or pair profile:
   ```bash
   python3 .diffpunk/diffpunk.py profile pair my-agent codex
   python3 .diffpunk/diffpunk.py role implementer --provider my-agent
   ```

Custom adapters under `.diffpunk/providers/custom/` are preserved across `install.py --upgrade` and are imported selectively only when referenced by your configuration or CLI command (informational commands never execute unused custom provider modules).

### Optional role instructions

An adapter can define `role_prompt_addendum(self, *, role: str, writable: bool) -> str` to append provider-specific guidance. See the [adapter template](../payload/.diffpunk/providers/_template.py.example) for an example. This method is optional and leaves the required `ProviderAdapter` protocol unchanged.

| Role | Hook | `writable` |
|---|---|---|
| `architect`, `test-strategist` | `role_prompt_addendum` | `False` |
| `implementer` (including repairs) | `role_prompt_addendum` | `True` |
| `reviewer`, `documentation`, `mr-reviewer` | `review_prompt_addendum` | Uses `tests_verified_count` instead |

Return a string, or `""` to leave the prompt unchanged. DiffPunk skips missing or non-callable hooks and methods whose signatures cannot be inspected or called with both keywords. This preserves existing adapters with an unrelated method of the same name.

If a compatible hook raises an exception or returns a non-string value, DiffPunk marks the run `BLOCKED` before spending an AI call. Fix the adapter and [resume the run](workflow.md#task-lifecycle).
