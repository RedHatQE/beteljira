import json
import sys

from beteljira.collector import collect_tests, flatten_tests

collected = collect_tests(sys.argv[1])
out = {t.junit_id: t.fields for t in flatten_tests(collected)}
print(json.dumps(out, sort_keys=True))
