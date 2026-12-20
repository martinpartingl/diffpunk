# Custom Provider Adapters

Place project-local CLI provider adapters (`<name>.py`, or `<name_with_underscores>.py`
for hyphenated provider IDs such as `custom_ai.py` for `custom-ai`) in this directory.
Each file must define `get_adapter()` returning an object matching `ProviderAdapter`
(see `../_template.py.example`). Only explicitly referenced custom providers are imported
during normal workflow commands.

- Files here are preserved across `install.py --upgrade`.
- Built-in providers (`codex`, `antigravity`, `claude`) cannot be overridden.
- Run `python3 .diffpunk/diffpunk.py providers` to verify discovered adapters.
