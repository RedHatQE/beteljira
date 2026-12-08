#!/bin/bash
# Compare beteljira's collected fields against betelgeuse 1.12.0 for given suites.
# Usage: parity_check.sh <betelgeuse-python> <beteljira-python> <name=path>...
# Example: parity_check.sh /path/to/betelgeuse/bin/python .venv/bin/python rhc=rhc/integration-tests
set -euo pipefail
BETELGEUSE_PY="$1"; BETELJIRA_PY="$2"; shift 2
BETELGEUSE_DUMP=/tmp/opencode/dump_betelgeuse.py
BETELJIRA_DUMP="$(dirname "$0")/dump_beteljira.py"
[ -f "$BETELGEUSE_DUMP" ] || { echo "need betelgeuse dump script at $BETELGEUSE_DUMP" >&2; exit 2; }
TMP=$(mktemp -d)
declare -a ARGS=()
for spec in "$@"; do
  name="${spec%%=*}"; path="${spec#*=}"
  "$BETELGEUSE_PY" "$BETELGEUSE_DUMP" "$path" > "$TMP/$name.betelgeuse.json"
  "$BETELJIRA_PY" "$BETELJIRA_DUMP" "$path" > "$TMP/$name.beteljira.json"
  ARGS+=("$name" "$TMP/$name.betelgeuse.json" "$TMP/$name.beteljira.json")
done
"$BETELJIRA_PY" "$(dirname "$0")/compare_dumps.py" "${ARGS[@]}"
