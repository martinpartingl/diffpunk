#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1
archive="$(python3 tools/build_release.py)"
unpacked="$(mktemp -d "$RUNNER_TEMP/diffpunk.XXXXXXXX")"
python3 -m zipfile -e "$archive" "$unpacked"
cd "$unpacked/$(basename "$archive" .zip)"
# unittest discovery also succeeds when the archive omits the test module.
if [[ ! -f tests/test_tools.py ]]; then
  echo "Missing tests/test_tools.py in $archive" >&2
  exit 1
fi
python3 -m unittest discover -s tests -p 'test_tools.py' -v
