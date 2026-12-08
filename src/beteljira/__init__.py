"""beteljira: record pytest test cases and results in Jira.

Beteljira is the successor to Betelgeuse (which generated Polarion XML).
It parses Betelgeuse-style docstrings, correlates them with jUnit XML,
and creates/updates test case and test result issues in Jira.

Site-specific mappings (issue types, custom fields, workflow transitions)
live in *profiles* (TOML files), not in this package. See ``docs/profiles.md``.
"""

__version__ = "0.1.0.dev0"
