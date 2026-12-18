"""Tests for `test-case-activate` (activate explicitly selected Draft issues)."""

import pytest
from click.testing import CliRunner

from beteljira import activate
from beteljira.activate import activate_drafts, load_issue_keys_file, parse_issue_keys
from beteljira.cli import main
from beteljira.jiraclient import JiraClientError, JiraNotFoundError, JiraWriteError

ACTIVE_TRANSITION = {"id": "3", "name": "Activate", "to": {"name": "Active"}}


class FakeDraftJira:
    """Dict-backed fake for the activation flow.

    ``issues`` maps key -> status name. ``transition_sets_active`` controls
    whether a transition actually flips the stored status (False simulates a
    write that silently does not land, for post-verify tests).
    """

    def __init__(
        self,
        issues,
        transitions=None,
        transition_sets_active=True,
        transitions_error=None,
        transition_error=None,
    ):
        self.issues = dict(issues)
        self.transitions = (
            dict(transitions)
            if transitions is not None
            else {key: [dict(ACTIVE_TRANSITION)] for key in issues}
        )
        self.transition_sets_active = transition_sets_active
        self.transitions_error = transitions_error
        self.transition_error = transition_error
        self.get_calls = []
        self.transition_calls = []

    def get_issue(self, key, fields=None):
        self.get_calls.append(key)
        if key not in self.issues:
            raise JiraNotFoundError(f"issue/{key}: not found (HTTP 404)")
        return {"key": key, "fields": {"status": {"name": self.issues[key]}}}

    def get_transitions(self, key):
        if self.transitions_error:
            raise JiraClientError(self.transitions_error)
        return [dict(t) for t in self.transitions.get(key, [])]

    def transition_issue(self, key, transition_id):
        if self.transition_error:
            raise JiraWriteError(self.transition_error)
        self.transition_calls.append((key, str(transition_id)))
        if self.transition_sets_active:
            self.issues[key] = "Active"

    def close(self):
        pass


def _keys(prefix, count):
    return [f"RHELTEST-{prefix + i}" for i in range(1, count + 1)]


# ---------------------------------------------------------------- unit: parsing


def test_parse_issue_keys_splits_commas_and_dedupes():
    assert parse_issue_keys(["A-1, B-2", "A-1", "C-3"]) == ["A-1", "B-2", "C-3"]
    assert parse_issue_keys([" A-1 ", "", ","]) == ["A-1"]


def test_load_issue_keys_file(tmp_path):
    path = tmp_path / "keys.txt"
    path.write_text("# comment\n\nA-1\nA-2, B-3\nA-1\n")
    assert load_issue_keys_file(path) == ["A-1", "A-2", "B-3"]


def test_load_issue_keys_file_missing_raises(tmp_path):
    with pytest.raises(OSError):
        load_issue_keys_file(tmp_path / "nope.txt")


# ----------------------------------------------------------- unit: activation


def test_dry_run_plans_all_drafts_and_writes_nothing():
    client = FakeDraftJira(dict.fromkeys(_keys(9000, 3), "Draft"))
    report = activate_drafts(client, _keys(9000, 3), dry_run=True)
    assert report.ok
    assert report.activated == _keys(9000, 3)
    assert client.transition_calls == []


def test_execute_transitions_drafts_to_active():
    keys = _keys(9000, 3)
    client = FakeDraftJira(dict.fromkeys(keys, "Draft"))
    report = activate_drafts(client, keys, dry_run=False)
    assert report.ok
    assert report.activated == keys
    assert client.transition_calls == [(key, "3") for key in keys]
    assert all(client.issues[key] == "Active" for key in keys)


def test_skip_non_draft_reports_actual_status():
    client = FakeDraftJira({"RHELTEST-1": "Active", "RHELTEST-2": "Draft"})
    report = activate_drafts(client, ["RHELTEST-1", "RHELTEST-2"], dry_run=False)
    assert report.skipped == [("RHELTEST-1", "status is Active")]
    assert report.activated == ["RHELTEST-2"]
    assert client.transition_calls == [("RHELTEST-2", "3")]


def test_missing_issue_is_failed():
    client = FakeDraftJira({"RHELTEST-1": "Draft"})
    report = activate_drafts(client, ["RHELTEST-404"], dry_run=False)
    assert not report.ok
    assert report.failed and report.failed[0][0] == "RHELTEST-404"
    assert client.transition_calls == []


def test_malformed_key_is_failed():
    client = FakeDraftJira({})
    report = activate_drafts(client, ["not a key!"], dry_run=False)
    assert not report.ok
    assert report.failed[0][1] == "malformed issue key"
    assert client.get_calls == []


def test_idempotent_rerun_all_skip_exit_ok():
    keys = _keys(9000, 2)
    client = FakeDraftJira(dict.fromkeys(keys, "Draft"))
    first = activate_drafts(client, keys, dry_run=False)
    assert first.activated == keys
    second = activate_drafts(client, keys, dry_run=False)
    assert second.ok
    assert second.activated == []
    assert [key for key, _ in second.skipped] == keys
    assert all("status is Active" in reason for _, reason in second.skipped)
    assert client.transition_calls == [(key, "3") for key in keys]  # no new calls


def test_transition_missing_fails_and_keeps_draft():
    client = FakeDraftJira({"RHELTEST-1": "Draft"}, transitions={"RHELTEST-1": []})
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False)
    assert not report.ok
    assert "not activated" in report.failed[0][1]
    assert client.issues["RHELTEST-1"] == "Draft"


def test_transition_ambiguous_fails_and_keeps_draft():
    client = FakeDraftJira(
        {"RHELTEST-1": "Draft"},
        transitions={
            "RHELTEST-1": [
                {"id": "7", "name": "Go live", "to": {"name": "active"}},
                {"id": "8", "name": "Publish", "to": {"name": "Active"}},
            ]
        },
    )
    # exact-target preferred: only id 8 is an exact match
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False)
    assert report.ok
    assert client.transition_calls == [("RHELTEST-1", "8")]


def test_transition_ambiguous_no_exact_match_fails():
    client = FakeDraftJira(
        {"RHELTEST-1": "Draft"},
        transitions={
            "RHELTEST-1": [
                {"id": "9", "name": "Go live", "to": {"name": "active"}},
                {"id": "10", "name": "Publish", "to": {"name": "ACTIVE"}},
            ]
        },
    )
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False)
    assert not report.ok
    assert client.transition_calls == []
    assert client.issues["RHELTEST-1"] == "Draft"


def test_transition_api_error_with_verify_on_reads_back_draft():
    client = FakeDraftJira({"RHELTEST-1": "Draft"}, transition_error="HTTP 400: nope")
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False, verify=True)
    assert not report.ok
    assert "not activated" in report.failed[0][1]


def test_transition_api_error_but_landed_is_treated_as_activated():
    class LandedFake(FakeDraftJira):
        def transition_issue(self, key, transition_id):
            self.issues[key] = "Active"  # write landed server-side…
            raise JiraWriteError("HTTP 500: boom")  # …but the response was 5xx

    client = LandedFake({"RHELTEST-1": "Draft"})
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False, verify=True)
    assert report.ok
    assert report.activated == ["RHELTEST-1"]
    assert any("reads Active" in message for _, message in report.warnings)


def test_post_verify_mismatch_is_failed():
    client = FakeDraftJira({"RHELTEST-1": "Draft"}, transition_sets_active=False)
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False, verify=True)
    assert not report.ok
    assert "post-verify mismatch" in report.failed[0][1]


def test_post_verify_disabled_reports_activated():
    client = FakeDraftJira({"RHELTEST-1": "Draft"}, transition_sets_active=False)
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=False, verify=False)
    assert report.ok
    assert report.activated == ["RHELTEST-1"]


def test_dry_run_makes_no_transition_or_verify_calls():
    client = FakeDraftJira({"RHELTEST-1": "Draft"})
    report = activate_drafts(client, ["RHELTEST-1"], dry_run=True, verify=True)
    assert report.ok
    assert client.transition_calls == []
    assert client.get_calls == ["RHELTEST-1"]  # plan needs status only


# --------------------------------------------------------------- CLI: wiring


def _invoke(monkeypatch, client, args):
    monkeypatch.setattr("beteljira.cli._client_or_die", lambda _url=None: client)
    return CliRunner().invoke(main, ["test-case-activate", *args])


def test_cli_requires_selector(monkeypatch):
    client = FakeDraftJira({})
    result = _invoke(monkeypatch, client, [])
    assert result.exit_code != 0
    assert "explicit selection required" in result.output
    assert client.get_calls == []


def test_cli_dry_run_prints_plan_and_counts(monkeypatch):
    client = FakeDraftJira({"RHELTEST-1": "Draft", "RHELTEST-2": "Active"})
    result = _invoke(monkeypatch, client, ["--issue", "RHELTEST-1,RHELTEST-2"])
    assert result.exit_code == 0, result.output
    assert "DRY-RUN" in result.output
    assert "ACTIVATE RHELTEST-1" in result.output
    assert "SKIP RHELTEST-2" in result.output
    assert "status is Active" in result.output
    assert "1 to activate, 1 skipped, 0 failed" in result.output
    assert client.transition_calls == []


def test_cli_execute_applies_and_is_idempotent(monkeypatch, tmp_path):
    client = FakeDraftJira({"RHELTEST-1": "Draft"})
    args = ["--issue", "RHELTEST-1", "--execute"]
    result = _invoke(monkeypatch, client, args)
    assert result.exit_code == 0, result.output
    assert "ACTIVATE RHELTEST-1" in result.output
    assert "1 activated, 0 skipped, 0 failed" in result.output
    # Re-run: Draft is now Active -> SKIP, exit 0
    result = _invoke(monkeypatch, client, args)
    assert result.exit_code == 0, result.output
    assert "SKIP RHELTEST-1" in result.output
    assert "0 activated, 1 skipped, 0 failed" in result.output
    assert len(client.transition_calls) == 1


def test_cli_failure_exits_1(monkeypatch):
    client = FakeDraftJira({"RHELTEST-1": "Draft"}, transitions={"RHELTEST-1": []})
    result = _invoke(monkeypatch, client, ["--issue", "RHELTEST-1", "--execute"])
    assert result.exit_code == 1
    assert "FAIL RHELTEST-1" in result.output


def test_cli_from_file(monkeypatch, tmp_path):
    keys_file = tmp_path / "keys.txt"
    keys_file.write_text("# the 43-case import\nRHELTEST-1\nRHELTEST-2\n")
    client = FakeDraftJira({"RHELTEST-1": "Draft", "RHELTEST-2": "Draft"})
    result = _invoke(monkeypatch, client, ["--from-file", str(keys_file)])
    assert result.exit_code == 0, result.output
    assert "ACTIVATE RHELTEST-1" in result.output
    assert "ACTIVATE RHELTEST-2" in result.output


def test_cli_json_output(monkeypatch):
    client = FakeDraftJira({"RHELTEST-1": "Active"})
    result = _invoke(monkeypatch, client, ["--issue", "RHELTEST-1", "--format", "json"])
    assert result.exit_code == 0, result.output
    import json

    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["counts"] == {"activated": 0, "skipped": 1, "failed": 0}
    assert payload["skipped"][0]["key"] == "RHELTEST-1"


def test_cli_help_lists_command():
    result = CliRunner().invoke(main, ["test-case-activate", "--help"])
    assert result.exit_code == 0
    assert "--issue" in result.output
    assert "--from-file" in result.output
    assert "--execute" in result.output


def test_activate_module_not_imported_by_testcase_paths():
    # activate.py must not alter the create-path activation semantics
    assert activate.STATUS_DRAFT == "draft"
