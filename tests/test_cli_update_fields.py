"""CLI end-to-end tests for --update-fields and --show-all-diffs."""

import logging

from click.testing import CliRunner

from beteljira.cli import main
from beteljira.profile import load_builtin_profile
from beteljira.testcases import upsert_cases
from tests.test_buckets import FMT, _stored, by_name, collect_all
from tests.test_upsert import FakeJira

# ------------------------------------------------------------- CLI end-to-end


def _cli_fake_client(monkeypatch, tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    upsert_cases(
        client, [by_name(tests)], profile, dry_run=False, automation_script_format=FMT
    )
    key = client.created_keys[0]
    _stored(client, key)["customfield_10933"] = "https://stale-url"
    _stored(client, key)["summary"] = "drifted summary"
    monkeypatch.setattr("beteljira.jiraclient.client_from_env", lambda env: client)
    return client, key


def test_cli_update_fields_flag_narrows_scope(tmp_path, monkeypatch):
    client, key = _cli_fake_client(monkeypatch, tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--automation-script-format",
            FMT,
            "--resolve",
            "--update-fields",
            "summary",
        ],
    )
    out = result.output
    assert result.exit_code == 0
    assert "summary: drifted summary → " in out
    assert "customfield_10933: " not in out


def test_cli_update_fields_empty_disables_updates(tmp_path, monkeypatch):
    client, key = _cli_fake_client(monkeypatch, tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--automation-script-format",
            FMT,
            "--resolve",
            "--update-fields",
            "",
        ],
    )
    out = result.output
    assert result.exit_code == 0
    assert "no in-scope fields differ" in out
    assert "customfield_10933: " not in out
    assert "0 to update" in out


def test_cli_unknown_update_fields_warns(tmp_path, monkeypatch, caplog):
    client, key = _cli_fake_client(monkeypatch, tmp_path)
    with caplog.at_level(logging.WARNING, logger="beteljira.buckets"):
        result = CliRunner().invoke(
            main,
            [
                "test-case",
                str(tmp_path),
                "--profile",
                "rheltest",
                "--jira-url",
                "https://fake",
                "--automation-script-format",
                FMT,
                "--resolve",
                "--update-fields",
                "customfield_10933,definitely_not_a_field",
            ],
        )
    assert result.exit_code == 0
    assert any("definitely_not_a_field" in r.message for r in caplog.records)


def test_cli_show_all_diffs_end_to_end(tmp_path, monkeypatch):
    client, key = _cli_fake_client(monkeypatch, tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--jira-url",
            "https://fake",
            "--automation-script-format",
            FMT,
            "--resolve",
            "--show-all-diffs",
        ],
    )
    out = result.output
    assert result.exit_code == 0
    assert "[A] in scope" in out
    assert "[C] preserved (out of scope)" in out
    assert "hidden diffs (out of scope)" not in out
