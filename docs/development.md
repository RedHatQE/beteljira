# Development

## Setup

```console
$ python3 -m venv .venv && source .venv/bin/activate
$ pip install -e '.[test,docs]'
```

## Tests

```console
$ pytest                    # unit tests
$ ruff check src tests      # lint
$ ruff format src tests     # format
```

## Parity check vs betelgeuse

Used during development to verify the parser is a drop-in replacement:

```console
$ betelgeuse_dump=/path/to/betelgeuse/venv/bin/python
$ /home/jmolet/Projects/beteljira/scripts/parity_check.sh $betelgeuse_dump .venv/bin/python \
      rhc=/path/to/rhc/integration-tests
$ python scripts/compare_dumps.py /tmp/opencode/parity-rhc.{betelgeuse,beteljira}.json
```

The collector must reproduce betelgeuse's field extraction on existing
test suites, modulo the intentional improvements documented in
`docs/migration-from-betelgeuse.md`.

## Release

Not set up yet. When ready: tag, build wheel, publish to PyPI via GitHub
trusted publishing.
