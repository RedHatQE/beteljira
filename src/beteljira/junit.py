# SPDX-FileCopyrightText: Red Hat
# SPDX-License-Identifier: GPL-3.0-or-later
"""jUnit XML parsing and correlation with collected tests.

Correlates ``<testcase>`` elements with collected tests by matching the dotted
``classname.name`` identifier (with the pytest ``[parametrize-id]`` suffix on
``name`` stripped) against a collected test's ``junit_id``.
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass


@dataclass
class JUnitOutcome:
    """A single jUnit testcase outcome."""

    classname: str
    name: str
    base_id: str  # classname.name with the [parametrize-id] suffix removed
    parameters: str | None  # contents of [...], if any
    status: str  # 'passed' | 'failure' | 'error' | 'skipped'
    message: str | None
    time: float | None


def test_id(classname, name):
    return f"{classname}.{name}"


def _split_parameters(name):
    if "[" not in name:
        return name, None
    base, rest = name.split("[", 1)
    parameters = rest[:-1] if rest.endswith("]") else rest
    return base, parameters


def parse_junit(path):
    """Parse a jUnit XML file into a list of JUnitOutcome."""
    outcomes = []
    tree = ET.parse(path)
    for testcase in tree.iter("testcase"):
        classname = testcase.attrib.get("classname", "")
        name = testcase.attrib.get("name", "")
        base_name, parameters = _split_parameters(name)
        status = "passed"
        message = None
        for child in list(testcase):
            if child.tag in ("error", "failure", "skipped"):
                status = child.tag
                message = child.attrib.get("message")
                break
        time = None
        try:
            time = float(testcase.attrib["time"]) if "time" in testcase.attrib else None
        except ValueError:
            time = None
        outcomes.append(
            JUnitOutcome(
                classname=classname,
                name=name,
                base_id=test_id(classname, base_name),
                parameters=parameters,
                status=status,
                message=message,
                time=time,
            )
        )
    return outcomes


def filter_tests_by_junit(tests, junit_path):
    """Restrict collected tests to those present in a jUnit XML corpus.

    Matching uses exactly the same rule as :func:`correlate` — a collected
    test is kept iff its ``junit_id`` equals some outcome's ``base_id``
    (``classname.name`` with the ``[parametrize-id]`` suffix stripped). The
    jUnit file must be produced with the same relative invocation path as the
    ``SOURCE_PATH`` arguments passed to beteljira (the collector dotted-paths
    modules exactly that way).

    Returns ``(kept, filtered_out)`` — two flat lists of TestItem, preserving
    collection order. Note this drops the *collected* tests not in the jUnit;
    jUnit outcomes without a collected test are simply ignored here (they are
    reported as unmatched by ``test-run``'s correlate step).
    """
    outcomes = parse_junit(junit_path)
    base_ids = {outcome.base_id for outcome in outcomes}
    kept, filtered_out = [], []
    for test in tests:
        (kept if test.junit_id in base_ids else filtered_out).append(test)
    return kept, filtered_out


def correlate(outcomes, collected_tests):
    """Match jUnit outcomes to collected tests by base_id.

    ``collected_tests``: flat list of TestItem.

    Returns (matched, unmatched_outcomes) where matched is a list of
    ``(outcome, test_item)`` and unmatched_outcomes are outcomes with no
    corresponding source test.
    """
    by_id = {test.junit_id: test for test in collected_tests}
    matched = []
    unmatched = []
    for outcome in outcomes:
        test_item = by_id.get(outcome.base_id)
        if test_item is not None:
            matched.append((outcome, test_item))
        else:
            unmatched.append(outcome)
    return matched, unmatched
