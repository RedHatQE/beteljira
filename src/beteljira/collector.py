# SPDX-FileCopyrightText: Red Hat
# SPDX-License-Identifier: GPL-3.0-or-later
"""AST collection of pytest tests and their docstring fields.

Adapted from Betelgeuse (https://github.com/SatelliteQE/betelgeuse),
originally Copyright (C) 2017-2021 Red Hat, Inc., licensed under GPL-3.0.

Notable changes from upstream:

* Files are read as UTF-8 explicitly (upstream used the locale encoding).
* The junit_id builder handles ``os.sep`` (upstream only handled ``/``) and
  strips only a trailing ``.py`` suffix (upstream replaced it globally).
* Decorators are unparsed with ``ast.unparse`` (Python 3.9+) instead of the
  bespoke source_generator module.
* ``:id:`` defaults are only applied when absent, as upstream.
"""

import ast
import fnmatch
import os
from collections import OrderedDict
from dataclasses import dataclass, field

from beteljira.parser import parse_docstring, parse_markers

TEST_FILE_PATTERNS = ("test_*.py", "*_test.py")

# Directories never worth traversing when collecting a suite.
DEFAULT_IGNORE_DIRS = frozenset(
    {
        ".venv",
        "venv",
        "env",
        "node_modules",
        "tmp",
        "build",
        "dist",
        "__pycache__",
        ".git",
        ".tox",
        ".eggs",
        "site-packages",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".cache",
    }
)


@dataclass
class TestItem:
    """A single collected test function/method."""

    name: str
    module: str
    parent_class: str | None
    junit_id: str
    docstring: str
    fields: dict = field(default_factory=dict)
    decorators: list = field(default_factory=list)
    class_decorators: list = field(default_factory=list)
    lineno: int = 0
    col_offset: int = 0


def is_test_module(path):
    """Return True if the path looks like a pytest module."""
    name = os.path.basename(path)
    return any(fnmatch.fnmatch(name, pattern) for pattern in TEST_FILE_PATTERNS)


def _module_markers(module_tree):
    """Extract module-level ``pytestmark`` assignments (bare attributes / attribute lists)."""
    markers = []
    for node in module_tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not (isinstance(target, ast.Name) and target.id == "pytestmark"):
                continue
            value = node.value
            if isinstance(value, ast.Attribute):
                markers.append(ast.unparse(value))
            elif isinstance(value, ast.List):
                for elt in value.elts:
                    if isinstance(elt, ast.Attribute):
                        markers.append(ast.unparse(elt))
    return markers


def _function_source_docstring(node):
    return ast.get_docstring(node) or ""


def _unparse_decorators(decorator_list):
    rendered = []
    for dec in decorator_list:
        try:
            rendered.append(ast.unparse(dec))
        except Exception:
            rendered.append("")
    return rendered


def _package_init_docstring(module_path):
    package_dir = os.path.dirname(module_path)
    init_path = os.path.join(package_dir, "__init__.py")
    if not os.path.exists(init_path):
        return ""
    try:
        with open(init_path, encoding="utf-8") as handle:
            return ast.get_docstring(ast.parse(handle.read())) or ""
    except (OSError, SyntaxError, UnicodeDecodeError):
        return ""


def _junit_id(testmodule, name, parent_class=None):
    dotted = testmodule.replace(os.sep, ".")
    if dotted.endswith(".py"):
        dotted = dotted[:-3]
    parts = [dotted]
    if parent_class:
        parts.append(parent_class)
    parts.append(name)
    return ".".join(parts)


def _build_fields(
    pkginit_docstring, module_docstring, class_docstring, function_docstring
):
    fields = {}
    for docstring in (
        pkginit_docstring,
        module_docstring,
        class_docstring,
        function_docstring,
    ):
        if docstring:
            fields.update(parse_docstring(docstring))
    return fields


def _collect_module(
    path, module_docstring, module_markers, class_nodes, module_level_functions
):
    tests = []
    pkginit_docstring = _package_init_docstring(path)

    def build_item(
        function_def, parent_class=None, class_docstring="", class_decorators=None
    ):
        class_decorators = class_decorators or []
        docstring = _function_source_docstring(function_def)

        fields = _build_fields(
            pkginit_docstring, module_docstring, class_docstring, docstring
        )
        module_dec = module_markers
        fn_dec = _unparse_decorators(function_def.decorator_list)
        cls_dec = list(class_decorators)
        fields["markers"] = parse_markers([module_dec, cls_dec, fn_dec])

        junit_id = _junit_id(path, function_def.name, parent_class)
        fields.setdefault("id", junit_id)

        return TestItem(
            name=function_def.name,
            module=path,
            parent_class=parent_class,
            junit_id=junit_id,
            docstring=docstring,
            fields=fields,
            decorators=fn_dec,
            class_decorators=cls_dec,
            lineno=function_def.lineno,
            col_offset=function_def.col_offset,
        )

    def test_function(node):
        return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))

    for class_def in class_nodes:
        class_docstring = ast.get_docstring(class_def) or ""
        class_decorators = _unparse_decorators(class_def.decorator_list)
        for node in class_def.body:
            if test_function(node) and node.name.startswith("test_"):
                tests.append(
                    build_item(node, class_def.name, class_docstring, class_decorators)
                )

    for node in module_level_functions:
        if test_function(node) and node.name.startswith("test_"):
            tests.append(build_item(node))

    return tests


def collect_tests(path, ignore_paths=None, on_error=None):
    """Collect all tests under a path into an OrderedDict module -> [TestItem].

    Traversal is deterministic: files are visited in sorted path order, and
    tests within a module appear in docstring order. Collection order is the
    order in which tests are uploaded and in which ``--limit`` is applied.

    ``on_error``: optional callable ``on_error(module_path, exc)`` invoked when a
    module cannot be parsed; the module is skipped instead of aborting the run.
    Files and directories matching DEFAULT_IGNORE_DIRS are never traversed.
    """
    ignore_paths = ignore_paths or []
    path = os.path.normpath(path)

    if os.path.isfile(path):
        module_paths = [path] if is_test_module(path) else []
    else:
        module_paths = []
        for dirpath, dirnames, filenames in os.walk(path):
            # Sort for a deterministic traversal order (os.walk order is
            # filesystem-dependent); collection order is the order in which
            # tests are uploaded and --limit is applied.
            dirnames[:] = sorted(d for d in dirnames if d not in DEFAULT_IGNORE_DIRS)
            for filename in sorted(filenames):
                full = os.path.join(dirpath, filename)
                if full in ignore_paths:
                    continue
                if is_test_module(full):
                    module_paths.append(full)

    collected = OrderedDict()
    for module_path in module_paths:
        try:
            with open(module_path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
        except (SyntaxError, UnicodeDecodeError, ValueError, OSError) as exc:
            if on_error is not None:
                on_error(module_path, exc)
            else:
                import sys

                print(
                    f"beteljira: skipping unparseable file {module_path}: {exc}",
                    file=sys.stderr,
                )
            continue

        module_docstring = ast.get_docstring(tree) or ""
        module_markers = _module_markers(tree)
        class_nodes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
        module_level_functions = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]

        tests = _collect_module(
            module_path,
            module_docstring,
            module_markers,
            class_nodes,
            module_level_functions,
        )
        if tests:
            collected[module_path] = tests

    return collected


def flatten_tests(collected):
    """Return a flat list of TestItem, preserving collection order."""
    return [test for tests in collected.values() for test in tests]
