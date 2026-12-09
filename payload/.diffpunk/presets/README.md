# Named Presets

Store project-local model/effort/provider presets (`<name>.json`, lowercase letters,
digits, and hyphens) in this directory. Each preset defines `"roles"` (and an optional
`"description"`) without altering `enabled`, `automation`, `routing.mode`, or budgets.

- Files here are preserved across `install.py --upgrade`.
- Save your current setup: `python3 .diffpunk/diffpunk.py preset save my-setup`
- List available presets: `python3 .diffpunk/diffpunk.py preset list`
- Preview / apply a preset: `python3 .diffpunk/diffpunk.py preset use my-setup [--apply]`
- Run a single task with a different preset: `python3 .diffpunk/diffpunk.py start --preset my-setup ...`
