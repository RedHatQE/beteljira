# Quickstart

This walks you from nothing to a validated dry-run against your own Jira.

## 1. Install

```console
$ python3 -m venv .venv && source .venv/bin/activate
$ pip install git+https://github.com/RedHatQE/beteljira.git
```

(Or from a local checkout: `pip install -e '.[test]'`. PyPI release is pending
OIDC trusted-publisher setup.)

For development, install from a checkout:

```console
$ pip install -e '.[test]'
```

## 2. Annotate a test (if you haven't already)

Betelgeuse-style docstrings — beteljira reads the same grammar:

```python
def test_connect_registers_host():
    """
    :id: 3f6e5c1a-0c6b-4d2f-9a1b-9b0a2d3e4f5a
    :title: Verify RHC connect registers the host
    :description:
        The host is registered against Subscription Manager after rhc connect runs.
    :tags: Tier 1
    :steps:
        1. Disconnect any existing registration
        2. Run 'rhc connect'
    :expectedresults:
        1. The command succeeds
        2. The system is registered
    """
    ...
```

## 3. Validate docstrings

```console
$ beteljira validate tests/
tests/test_connect.py:131: test_connect_with_nonexistent_template: missing required field :title:
```

Beteljira requires `:id:` and `:title:` by default; opt into the full field set
(`--require id,title,description,steps,expectedresults`) for stricter checks.
Exit code is 0 when clean, 1 when violations are found — ready for CI.

## 4. Dry-run everything against Jira

```console
$ beteljira test-case create tests/
DRY-RUN: no changes made to Jira
  WOULD CREATE tests/test_connect.py::test_connect_registers_host
  ...
120 to create, 0 to update, 0 skipped, 0 failed
```

```console
$ pytest --junitxml=results.xml
$ beteljira test-run results.xml tests/ --compose RHEL-10.4-20261125.1
DRY-RUN: no changes made to Jira
  ...
5 to create, 1 skipped, 0 failed
```

## 5. Execute for real

```console
$ export BETELJIRA_JIRA_URL=https://your-instance.atlassian.net
$ export BETELJIRA_EMAIL=me@example.com
$ export BETELJIRA_API_TOKEN=...
$ beteljira test-case create tests/ --execute
```

See [Authentication](authentication.md) for Data Center PATs and OAuth 2.0.

## Next steps

- Compare your workflow against [Migration from betelgeuse](migration-from-betelgeuse.md)
- Write your own [profile](profiles.md) if the defaults don't fit your Jira
