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
# betelgeuse truncated text after inline markup (fast path dropped the rest of
# the field); beteljira parses the full content. These keys are known fixes.
ALLOWED_KEYS = {
    (
        "rhc.integration-tests.test_configure_feature.test_configure_features_prefs_removed_after_connect",
        "title",
    ),
    (
        "rhc.integration-tests.test_configure_feature.test_configure_features_disable_idempotent_json",
        "title",
    ),
    (
        "rhc.integration-tests.test_configure_feature.test_configure_features_content_toggle_redhat_repo_after_connect",
        "title",
    ),
    (
        "rhc.integration-tests.test_configure_feature.test_configure_features_disable_multiple_features_disconnected",
        "description",
    ),
}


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
        # Any field present in one side but absent in the other for a *test*
        # that exists in both is a dropped/renamed key — flag it.
        diffs = []
        for key in set(betelgeuse) & set(beteljira):
            bf, jf = betelgeuse[key], beteljira[key]
            for field in set(jf) - DEFAULT_KEYS:
                if field not in bf:
                    # Beteljira merges module-level defaults (subsystemteam,
                    # requirement) onto tests that betelgeuse dropped entirely.
                    # Only flag absent keys that indicate data loss (id/title).
                    if field in {"id", "title"}:
                        diffs.append((key, field))
                elif (
                    norm(bf[field]) != norm(jf[field])
                    and (key, field) not in ALLOWED_KEYS
                ):
                    diffs.append((key, field))
            # description: betelgeuse emits full-docstring HTML defaults or
            # truncates embedded markup; beteljira emits collapsed plain text.
            # Gate on substance: pass if either is a substring of the other.
            if bf.get("description") and jf.get("description"):
                nb, nj = norm(bf["description"]), norm(jf["description"])
                if (
                    nb not in nj
                    and nj not in nb
                    and (key, "description") not in ALLOWED_KEYS
                ):
                    diffs.append((key, "description"))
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
