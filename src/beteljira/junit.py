# SPDX-FileCopyrightText: Red Hat
# SPDX-License-Identifier: GPL-3.0-or-later
"""jUnit XML parsing and correlation with collected tests.

Correlates ``<testcase>`` elements with collected tests by matching the dotted
``classname.name`` identifier (with the pytest ``[parametrize-id]`` suffix on
``name`` stripped) against a collected test's ``junit_id``.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_PARAM_RE = re.compile(r"^(.*?)(\[.*\])?$")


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
