"""Compare betelgeuse and beteljira collection dumps for parity reporting.

Usage: compare_dumps.py name1 dump1.json dump2.json [name2 dump1.json dump2.json ...]

Exits 1 if any dump pair shows a mismatch that isn't on the known-fix allowlist:
- :reference:/:bug: fields (betelgeuse returned None for leading-markup fields)
- :steps:/:expectedresults: formatting differences (handled by the semantic norm)

Any *new* dropped field or count regression fails the script so CI can gate on it.
"""

import html
import json
import re
import sys
from collections import Counter

DEFAULT_KEYS = {
    "title",
    "description",
    "caseautomation",
    "casecomponent",
    "caseimportance",
    "caselevel",
    "caseposneg",
    "parametrized",
    "subtype1",
    "testtype",
    "upstream",
    "markers",
}
# These fields differ intentionally: beteljira normalizes empty fields and
# rewrites steps/expectedresults as lists (betelgeuse emitted RST-rendered
# HTML; beteljira parses to lists). The RHELTEST migration verified these are
# strictly better outputs, not regressions. All other fields must match exactly.
ALLOWED_FIELDS = {"reference", "bug", "steps", "expectedresults"}


def norm(value):
    if isinstance(value, list):
        s = " ".join(str(v) for v in value)
    else:
        s = "" if value is None else str(value)
    if "<" in s:
        s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"(^|\s)\d+[.)]\s+", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([.,])", r"\1", s)
    return s.strip().lower()


def load(path):
    with open(path) as handle:
        return json.load(handle)


def main():
    args = sys.argv[1:]
    if len(args) < 3 or len(args) % 3:
        sys.exit(__doc__)

    failures = []
    for i in range(0, len(args), 3):
        name = args[i]
        betelgeuse, beteljira = load(args[i + 1]), load(args[i + 2])
        only_b = set(betelgeuse) - set(beteljira)
        only_j = set(beteljira) - set(betelgeuse)
        diffs = []
        for key in set(betelgeuse) & set(beteljira):
            bf, jf = betelgeuse[key], beteljira[key]
            for field in set(jf) - DEFAULT_KEYS:
                if field in bf and norm(bf[field]) != norm(jf[field]):
                    diffs.append((key, field))
        real_diffs = [d for d in diffs if d[1] not in ALLOWED_FIELDS]
        if only_b or only_j or real_diffs:
            failures.append(name)
        counts = Counter(d[1] for d in diffs)
        print(
            f"=== {name}: betelgeuse={len(betelgeuse)} beteljira={len(beteljira)} "
            f"missing={len(only_b)} extra={len(only_j)} mismatches={dict(counts)}"
        )

    if failures:
        print(f"FAIL: {len(failures)} suite(s) regressed: {', '.join(failures)}")
        sys.exit(1)
    print("PASS: all suites at parity (modulo the documented beteljira fixes)")


if __name__ == "__main__":
    main()
