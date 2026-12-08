# SPDX-FileCopyrightText: Red Hat
# SPDX-License-Identifier: GPL-3.0-or-later
"""Docstring linting for pytest suites (no Jira access required)."""

from dataclasses import dataclass, field

from beteljira.collector import collect_tests, flatten_tests

DEFAULT_REQUIRED_FIELDS = ("id", "title", "description", "steps", "expectedresults")

# Fields understood by betelgeuse-compatible profiles; anything else warns in strict mode.
KNOWN_FIELDS = frozenset(
    {
        "approvers",
        "assignee",
        "categories",
        "description",
        "duedate",
        "expectedresults",
        "id",
        "initialestimate",
        "parametrized",
        "requirement",
        "steps",
        "status",
        "title",
        "arch",
        "automation_script",
        "caseautomation",
        "casecomponent",
        "caseimportance",
        "caselevel",
        "caseposneg",
        "markers",
        "reference",
        "setup",
        "subcomponent",
        "subtype1",
        "subtype2",
        "tags",
        "tcmsarguments",
        "tcmsbug",
        "tcmscaseid",
        "tcmscategory",
        "tcmscomponent",
        "tcmsnotes",
        "tcmsplan",
        "tcmsreference",
        "tcmsrequirement",
        "tcmsscript",
        "tcmstag",
        "teardown",
        "testtier",
        "testtype",
        "upstream",
        "customerscenario",
        "subsystemteam",
        "poolteam",
        "component",
        "bug",
        "polarion-project-id",
        "polarion-include-skipped",
        "polarion-lookup-method",
    }
)


@dataclass
class Violation:
    path: str
    lineno: int
    test: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.lineno}: {self.test}: {self.message}"


@dataclass
class ValidationReport:
    violations: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


def validate_source(
    source_path,
    required_fields=DEFAULT_REQUIRED_FIELDS,
    strict=False,
    ignore_paths=None,
):
    """Validate all collected tests under ``source_path``.

    Returns a ValidationReport. Checks:

    * each test docstring contains every required field
    * ``:id:`` values are unique within the suite
    * (strict) no unknown fields are used
    """
    errors = []

    def on_error(module_path, exc):
        errors.append(Violation(module_path, 0, module_path, f"could not parse: {exc}"))

    collected = collect_tests(source_path, ignore_paths=ignore_paths, on_error=on_error)
    tests = flatten_tests(collected)

    violations = []
    seen_ids = {}

    for test in tests:

        def emit(message, _test=test):
            violations.append(
                Violation(_test.module, _test.lineno, _test.name, message)
            )

        fields = test.fields
        for required in required_fields:
            if not fields.get(required):
                emit(f"missing required field :{required}:")

        test_id = fields.get("id")
        if test_id:
            if test_id in seen_ids:
                emit(
                    f"duplicate :id: {test_id!r} (also used by "
                    f"{seen_ids[test_id].module}:{seen_ids[test_id].lineno})"
                )
            else:
                seen_ids[test_id] = test

        if strict:
            for name in fields:
                if name not in KNOWN_FIELDS:
                    emit(f"unknown field :{name}:")

    return ValidationReport(violations=[*errors, *violations])


def format_report_text(report):
    return "\n".join(violation.format() for violation in report.violations)


def format_report_json(report):
    import json

    return json.dumps(
        [
            {
                "path": v.path,
                "lineno": v.lineno,
                "test": v.test,
                "message": v.message,
            }
            for v in report.violations
        ],
        indent=2,
    )
