# SPDX-License-Identifier: GPL-3.0-or-later
"""Command-line interface for beteljira."""

import click

from beteljira import __version__
from beteljira.validate import (
    DEFAULT_REQUIRED_FIELDS,
    format_report_json,
    format_report_text,
    validate_source,
)


@click.group()
@click.version_option(version=__version__, prog_name="beteljira")
def main() -> None:
    """Record pytest test cases and results in Jira.

    Beteljira reads Betelgeuse-style docstrings in your pytest suite and
    creates/updates test issues in Jira. Profiles (TOML files) define how
    docstring fields map to Jira issues. See `beteljira <command> --help`.
    """


@main.command(name="validate")
@click.argument("source_path", nargs=-1, required=True,
                type=click.Path(exists=True, dir_okay=True))
@click.option("--require", "requirements", multiple=True,
              help="Required docstring field (repeatable). Defaults: "
                   + ", ".join(DEFAULT_REQUIRED_FIELDS))
@click.option("--strict", is_flag=True, default=False,
              help="Treat unknown docstring fields as errors.")
@click.option("--format", "output_format",
              type=click.Choice(["text", "json"], case_sensitive=False),
              default="text")
@click.option("--ignore-path", "ignore_paths", multiple=True,
              help="Exact path to ignore (repeatable).")
def validate(source_path, requirements, strict, output_format, ignore_paths):
    """Validate docstrings in a pytest suite (no Jira access needed)."""
    required = tuple(requirements) if requirements else DEFAULT_REQUIRED_FIELDS
    all_violations = []
    for path in source_path:
        report = validate_source(path, required_fields=required, strict=strict,
                                 ignore_paths=ignore_paths or None)
        all_violations.extend(report.violations)

    class _Report:
        pass

    report = _Report()
    report.violations = all_violations
    if output_format == "json":
        click.echo(format_report_json(report))
    else:
        rendered = format_report_text(report)
        if rendered:
            click.echo(rendered)
    if report.violations:
        raise SystemExit(1)


@main.command(name="test-case")
def test_case() -> None:
    """Create or update Jira test cases from docstrings (not implemented yet)."""
    raise click.ClickException("test-case: not implemented yet (M2/M3)")


@main.command(name="test-run")
def test_run() -> None:
    """Record jUnit results as Jira test results (not implemented yet)."""
    raise click.ClickException("test-run: not implemented yet (M3)")


if __name__ == "__main__":
    main()
