"""Command-line interface for beteljira."""

import click

from beteljira import __version__


@click.group()
@click.version_option(version=__version__, prog_name="beteljira")
def main() -> None:
    """Record pytest test cases and results in Jira.

    Beteljira reads Betelgeuse-style docstrings in your pytest suite and
    creates/updates test issues in Jira. Profiles (TOML files) define how
    docstring fields map to Jira issues. See `beteljira <command> --help`.
    """


@main.command()
@click.argument("source_path", type=click.Path(exists=True, dir_okay=True))
def validate(source_path: str) -> None:
    """Validate docstrings in a pytest suite (no Jira access needed)."""
    raise click.ClickException("validate: not implemented yet (M1)")


if __name__ == "__main__":
    main()
