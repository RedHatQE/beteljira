"""Tests for --created-log / BETELJIRA_CREATED_LOG (belt-and-braces dedup)."""

import os
import time

from click.testing import CliRunner

from beteljira.cli import main
from beteljira.createdlog import (
    MAX_LOG_BYTES,
    CreatedLog,
    load_created_log,
    parse_line,
)
from beteljira.profile import load_builtin_profile
from beteljira.testcases import upsert_cases
from tests.test_upsert import FakeJira, collect_all

MODULE = '''
def test_alpha():
    """
    :id: a1a1a1a1-1111-4111-8111-a1a1a1a1a1a1
    :title: Alpha
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True


def test_beta():
    """
    :id: b2b2b2b2-2222-4222-8222-b2b2b2b2b2b2
    :title: Beta
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
'''

ID_ALPHA = "a1a1a1a1-1111-4111-8111-a1a1a1a1a1a1"
ID_BETA = "b2b2b2b2-2222-4222-8222-b2b2b2b2b2b2"


def _write_module(tmp_path, content=MODULE):
    (tmp_path / "test_sample.py").write_text(content)


def _collect(tmp_path):
    _write_module(tmp_path)
    return collect_all(tmp_path, MODULE)


def _profile():
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    return profile


# ----------------------------------------------------------- unit: parsing


def test_parse_line_round_trip():
    parsed = parse_line(f"1700000000\tRHELTEST-1\t{ID_ALPHA}\n")
    assert parsed == (1700000000, "RHELTEST-1", ID_ALPHA)


def test_parse_line_rejects_malformed():
    assert parse_line("") is None
    assert parse_line("   \n") is None
    assert parse_line("not a log line\n") is None
    assert parse_line("123\tKEY-1\n") is None
    assert parse_line("123\tKEY-1\tid1\textra\n") is None
    assert parse_line("notanint\tKEY-1\tid1\n") is None
    assert parse_line("123\t\tid1\n") is None
    assert parse_line("123\tKEY-1\t\n") is None


def test_load_missing_file_is_empty_and_usable(tmp_path):
    log = load_created_log(str(tmp_path / "absent.log"))
    assert log.ids == set()
    assert not log.unusable
    assert log.warnings == []


def test_load_tolerates_malformed_lines(tmp_path):
    path = tmp_path / "created.log"
    path.write_text(
        "garbage line\n"
        f"1700000001\tRHELTEST-1\t{ID_ALPHA}\n"
        "\n"
        "1\tMISSING-ID-FIELD\n"
        f"1700000002\tRHELTEST-2\t{ID_BETA}\n"
    )
    log = load_created_log(str(path))
    assert log.ids == {ID_ALPHA, ID_BETA}
    assert log.malformed == 2
    assert any("malformed" in warning for warning in log.warnings)


def test_oversize_log_is_refused_with_warning(tmp_path):
    path = tmp_path / "big.log"
    with path.open("wb") as handle:
        handle.truncate(MAX_LOG_BYTES + 1)  # sparse file
    log = load_created_log(str(path))
    assert log.unusable
    assert any("refusing" in warning for warning in log.warnings)
    assert not log.contains(ID_ALPHA)
    # record() is a no-op on a refused log: file left untouched
    log.record("RHELTEST-9", ID_ALPHA)
    assert os.stat(path).st_size == MAX_LOG_BYTES + 1


def test_created_log_record_appends_and_round_trips(tmp_path):
    path = tmp_path / "created.log"
    log = load_created_log(str(path))
    log.record("RHELTEST-1", ID_ALPHA)
    log.record("RHELTEST-2", ID_BETA)
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    for line, key, docstring_id in zip(
        lines, ["RHELTEST-1", "RHELTEST-2"], [ID_ALPHA, ID_BETA], strict=True
    ):
        ts_raw, parsed_key, parsed_id = line.split("\t")
        assert ts_raw.isdigit()
        assert parsed_key == key
        assert parsed_id == docstring_id
    reloaded = load_created_log(str(path))
    assert reloaded.ids == {ID_ALPHA, ID_BETA}
    assert reloaded.malformed == 0


# ------------------------------------------------ upsert skip semantics


def test_skip_semantics_before_lookup(tmp_path):
    tests = _collect(tmp_path)
    log_path = tmp_path / "created.log"
    log = load_created_log(str(log_path))
    log.record("RHELTEST-1", ID_ALPHA)

    client = FakeJira()
    report = upsert_cases(client, tests, _profile(), dry_run=False, created_log=log)
    assert not report.failed
    skipped_ids = [t.fields["id"] for t, _ in report.skipped]
    assert skipped_ids == [ID_ALPHA]
    assert all("created-log" in reason for _, reason in report.skipped)
    created_ids = [t.fields["id"] for t, _ in report.created]
    assert ID_ALPHA not in created_ids
    assert ID_BETA in created_ids
    # No Jira create happened for the skipped test.
    assert len(client.created_keys) == len(report.created)


def test_skip_semantics_new_log_entries_skip_next_run(tmp_path):
    tests = _collect(tmp_path)
    profile = _profile()
    log_path = tmp_path / "created.log"

    client = FakeJira()
    first = upsert_cases(
        client,
        tests,
        profile,
        dry_run=False,
        created_log=load_created_log(str(log_path)),
    )
    assert len(first.created) == len(tests)

    first_created = len(client.created_keys)
    second = upsert_cases(
        client,
        tests,
        profile,
        dry_run=False,
        created_log=load_created_log(str(log_path)),
    )
    assert second.created == []
    assert len(second.skipped) == len(tests)
    assert all("created-log" in reason for _, reason in second.skipped)
    assert len(client.created_keys) == first_created  # zero new creates


def test_upsert_without_created_log_is_unchanged(tmp_path):
    tests = _collect(tmp_path)
    client = FakeJira()
    report = upsert_cases(client, tests, _profile(), dry_run=False)
    assert not report.skipped
    assert len(report.created) == len(tests)


def test_created_log_defaults_to_disabled(tmp_path):
    tests = _collect(tmp_path)
    client = FakeJira()
    upsert_cases(client, tests, _profile(), dry_run=False, created_log=None)
    # No log file appears next to the source tree.
    assert list(tmp_path.glob("*.log")) == []


def test_unusable_log_does_not_block_creates(tmp_path):
    tests = _collect(tmp_path)
    big = tmp_path / "big.log"
    with big.open("wb") as handle:
        handle.truncate(MAX_LOG_BYTES + 1)
    log = load_created_log(str(big))
    client = FakeJira()
    report = upsert_cases(client, tests, _profile(), dry_run=False, created_log=log)
    assert not report.failed
    assert len(report.created) == len(tests)  # fell back to cf[10591] only


def test_record_failure_warns_but_never_fails(tmp_path):
    tests = _collect(tmp_path)
    log_path = tmp_path / "absent-dir" / "created.log"
    log = CreatedLog(path=str(log_path))  # usable, but parent dir missing
    client = FakeJira()
    report = upsert_cases(client, tests, _profile(), dry_run=False, created_log=log)
    assert not report.failed  # run still succeeds
    assert any("created-log" in message for _, message in report.warnings)
    assert client.created_keys  # issues were still created


# ---------------------------------------------------------- CLI end-to-end


def _fake_client_env(monkeypatch, client):
    monkeypatch.setattr("beteljira.jiraclient.client_from_env", lambda env: client)


def test_cli_execute_appends_created_log(tmp_path, monkeypatch):
    _write_module(tmp_path)
    client = FakeJira()
    _fake_client_env(monkeypatch, client)
    log_path = tmp_path / "created.log"
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
            "--created-log",
            str(log_path),
        ],
    )
    assert result.exit_code == 0
    lines = log_path.read_text().splitlines()
    assert len(lines) == len(client.created_keys)
    logged_ids = {line.split("\t")[2] for line in lines}
    assert logged_ids == {ID_ALPHA, ID_BETA}
    for line in lines:
        ts_raw, key, docstring_id = line.split("\t")
        assert ts_raw.isdigit()
        assert key.startswith("RHELTEST-")


def test_cli_second_run_skips_via_created_log(tmp_path, monkeypatch):
    _write_module(tmp_path)
    client = FakeJira()
    _fake_client_env(monkeypatch, client)
    log_path = tmp_path / "created.log"
    runner = CliRunner()
    first = runner.invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
            "--created-log",
            str(log_path),
        ],
    )
    assert first.exit_code == 0
    created_after_first = len(client.created_keys)
    second = runner.invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
            "--created-log",
            str(log_path),
        ],
    )
    assert second.exit_code == 0
    assert "created-log" in second.output
    assert len(client.created_keys) == created_after_first


def test_cli_created_log_env_var(tmp_path, monkeypatch):
    _write_module(tmp_path)
    client = FakeJira()
    _fake_client_env(monkeypatch, client)
    log_path = tmp_path / "env-created.log"
    monkeypatch.setenv("BETELJIRA_CREATED_LOG", str(log_path))
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
        ],
    )
    assert result.exit_code == 0
    assert log_path.exists()
    assert log_path.read_text().strip()


def test_cli_created_log_disabled_by_default(tmp_path, monkeypatch):
    _write_module(tmp_path)
    client = FakeJira()
    _fake_client_env(monkeypatch, client)
    monkeypatch.delenv("BETELJIRA_CREATED_LOG", raising=False)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
        ],
    )
    assert result.exit_code == 0
    assert not (tmp_path / "created.log").exists()
    assert list(tmp_path.glob("*.log")) == []


def test_cli_append_failure_warns_but_exits_zero(tmp_path, monkeypatch):
    _write_module(tmp_path)
    client = FakeJira()
    _fake_client_env(monkeypatch, client)
    missing_parent = tmp_path / "absent-dir" / "created.log"
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
            "--created-log",
            str(missing_parent),
        ],
    )
    assert result.exit_code == 0
    assert "could not record" in result.output


def test_cli_oversize_log_warns_and_falls_back(tmp_path, monkeypatch):
    _write_module(tmp_path)
    client = FakeJira()
    _fake_client_env(monkeypatch, client)
    big = tmp_path / "big.log"
    with big.open("wb") as handle:
        handle.truncate(MAX_LOG_BYTES + 1)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--execute",
            "--created-log",
            str(big),
        ],
    )
    assert result.exit_code == 0
    assert "refusing" in result.output
    # cf[10591] fallback still allows the creates to proceed.
    assert client.created_keys


def test_record_and_load_use_current_time(tmp_path):
    path = tmp_path / "created.log"
    log = load_created_log(str(path))
    before = int(time.time())
    log.record("RHELTEST-7", ID_ALPHA)
    after = int(time.time())
    ts_raw = path.read_text().split("\t", 1)[0]
    assert before <= int(ts_raw) <= after
