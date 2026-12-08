#!/bin/sh
# Compare beteljira's collected fields against betelgeuse 1.12.0 for given test suites.
# Usage: parity_check.sh <betelgeuse-python> <beteljira-python> <name=path>...
# Example: parity_check.sh /path/to/betelgeuse/venv/bin/python .venv/bin/python rhc=rhc/integration-tests
set -e
BETELGEUSE_PY="$1"; BETELJIRA_PY="$2"; shift 2
for spec in "$@"; do
  name="${spec%%=*}"; path="${spec#*=}"
  "$BETELGEUSE_PY" /tmp/opencode/dump_betelgeuse.py "$path" > "/tmp/opencode/parity-$name.betelgeuse.json"
  "$BETELJIRA_PY" "$(dirname "$0")/dump_beteljira.py" "$path" > "/tmp/opencode/parity-$name.beteljira.json"
  echo "wrote /tmp/opencode/parity-$name.{betelgeuse,beteljira}.json"
done
echo "Compare with: python scripts/compare_dumps.py /tmp/opencode/parity-*.json"
