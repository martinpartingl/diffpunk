# Security Model & Limitations

DiffPunk is designed to fail closed on configuration errors, path violations, hash mismatches, and unverified review states, while staying transparent about its exact trust boundaries.

## Isolation & Verification Guarantees

- **Explicit committed scope:** Only committed Git `HEAD` files listed in `--scope` are materialized into clean-room copies; unrelated local working-tree modifications are never shared or overwritten.
- **Clean-room execution:** Non-interactive agent stages and local `--test` commands run in disposable copies outside your repository (a synthetic Git repository in the system temp directory with no history or remotes). Interactive handoff (`--interactive`) creates a private workspace under `.diffpunk/state/<TASK_ID>/interactive-*`.
- **Strict write-scope & patch verification:** Candidate diffs are verified against `--write`, scanned for newly introduced sensitive code in lower tiers (blocking and requiring replan as `quality`), verified in memory before application, and applied strictly to your working tree — DiffPunk never runs `git commit` or `git push`.
- **Safe path filtering (`safe_path()`):** Rejects absolute paths, `..` traversal, symlinks, control characters, and obvious protected/sensitive paths (`.git`, `.diffpunk`, `.agents/skills/diffpunk`, `.env*`, `.npmrc`, `.pypirc`, `.netrc`, `*.pem`, `*.key`, SSH keys, etc.).
- **Local `--test` environment sanitization:** Strips common cloud/AI/VCS credential and SSH agent environment variables (`AWS_*`, `OPENAI_*`, `GEMINI_*`, `ANTHROPIC_*`, `GITHUB_*`, `GITLAB_*`, `AZURE_*`, `DOCKER_AUTH_*`, `*_API_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `*_PASSWD`, `*_CREDENTIALS`, `*_PRIVATE_KEY`, `SSH_AUTH_SOCK`, `GOOGLE_APPLICATION_CREDENTIALS`, `NPM_TOKEN`, `PYPI_TOKEN`, `GH_TOKEN`, `HF_TOKEN`, `NETRC`) unless explicitly forwarded via repeatable `--test-env VAR`, and enforces a `16 MiB` per-process output cap.
- **Strict JSON & file hygiene:** Duplicate JSON object keys and `NaN`/`Infinity` fail closed; private state and inspection outputs refuse symlinks, hard links, and Git-tracked paths; `install.py --upgrade` verifies SHA-256 digests against `previous-*.json` before modifying any managed file and backs up prior files under `.diffpunk/state/upgrade-backup-*`.
- **Selective custom provider loading:** Custom Python modules in `.diffpunk/providers/custom/` are only imported when explicitly referenced by config or CLI flags.

## Explicit Limitations

- **Not an OS security sandbox:** `--test` commands still execute generated code under your OS user privileges, and provider-side MCP servers, tools, or plugins are outside controller management. Run untrusted or highly sensitive repositories inside a dedicated VM or container.
- **Not a secret scanner:** `safe_path()` blocks obvious sensitive filenames and directories, but cannot guarantee credentials are absent from source files or model output.
- **Antigravity CLI argument boundary:** Antigravity headless `--print` passes prompts on `argv` (potentially visible to local process listings and bounded by OS `ARG_MAX`). The adapter enforces a conservative byte guard (`100 KiB` on Linux, `256 KiB` on macOS) and fails closed before `E2BIG`.
- **Effort token validation:** DiffPunk strictly validates `effort` syntax (rejecting spaces, quotes, control characters, and leading `-` flags), while adapter `supported_efforts` acts as an advisory warning in `role`, `doctor`, and `apply_preset.py`; whether a specific CLI version and model supports a given effort level is enforced fail-closed by the provider CLI at runtime.
- **POSIX-only runtime:** Supported on macOS, Linux, and Windows via **WSL2** (using the native Linux filesystem inside WSL2 for full POSIX locking, symlink guards, and permissions). Native Windows is not supported.
