"""Tests for `test-case --activate` (transition newly created cases to Active)."""

from beteljira.jiraclient import JiraClientError
from beteljira.profile import load_builtin_profile
from beteljira.testcases import upsert_cases
from tests.test_upsert import FakeJira, collect_all


class ActivatingFakeJira(FakeJira):
    def __init__(self, transitions=(), transitions_error=None, transition_error=None):
        super().__init__()
        self._transitions = [dict(t) for t in transitions]
        self._transitions_error = transitions_error
        self._transition_error = transition_error
        self.get_transitions_calls = []

    def get_transitions(self, key):
        self.get_transitions_calls.append(key)
        if self._transitions_error:
            raise JiraClientError(self._transitions_error)
        return [dict(t) for t in self._transitions]

    def transition_issue(self, key, transition_id):
        if self._transition_error:
            raise JiraClientError(self._transition_error)
        super().transition_issue(key, transition_id)


def _make_profile():
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    return profile


def _run(client, tests, profile, **kwargs):
    return upsert_cases(client, tests, profile, dry_run=False, **kwargs)


def test_activate_transitions_created_case_to_active(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[{"id": "41", "name": "Activate", "to": {"name": "Active"}}]
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert not report.failed
    created_keys = [key for _, key in report.created]
    assert created_keys
    assert client.transition_calls == [(key, "41") for key in created_keys]
    assert report.warnings == []


def test_activate_matches_transition_named_active(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(transitions=[{"id": "42", "name": "ACTIVE"}])
    report = _run(client, tests, _make_profile(), activate=True)
    assert not report.failed
    created_keys = [key for _, key in report.created]
    assert client.transition_calls == [(key, "42") for key in created_keys]


def test_activate_prefers_exact_active_over_case_insensitive(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[
            {"id": "43", "name": "ACTIVE"},
            {"id": "44", "name": "Active"},
        ]
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert not report.failed
    created_keys = [key for _, key in report.created]
    assert client.transition_calls == [(key, "44") for key in created_keys]


def test_activate_prefers_exact_active_target_name(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[
            {"id": "45", "name": "Go live", "to": {"name": "ACTIVE"}},
            {"id": "46", "name": "Publish", "to": {"name": "Active"}},
        ]
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert not report.failed
    created_keys = [key for _, key in report.created]
    assert client.transition_calls == [(key, "46") for key in created_keys]


def test_activate_no_matching_transition_keeps_draft(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[{"id": "31", "name": "Done"}, {"id": "11", "name": "New"}]
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert report.created  # case kept
    assert client.transition_calls == []
    assert report.failed == []
    assert any("not activated" in message for _, message in report.warnings)


def test_activate_ambiguous_case_insensitive_match_keeps_draft(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[
            {"id": "47", "name": "Go live", "to": {"name": "ACTIVE"}},
            {"id": "48", "name": "Publish", "to": {"name": "active"}},
        ]
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert client.transition_calls == []
    assert report.failed == []
    assert any(
        "ambiguous" in message or "not activated" in message
        for _, message in report.warnings
    )


def test_activate_multiple_exact_active_matches_keeps_draft(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[
            {"id": "49", "name": "Active"},
            {"id": "50", "name": "Active"},
        ]
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert client.transition_calls == []
    assert report.failed == []
    assert any("not activated" in message for _, message in report.warnings)


def test_activate_get_transitions_api_error_keeps_draft(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(transitions_error="HTTP 500: boom")
    report = _run(client, tests, _make_profile(), activate=True)
    assert report.created  # case kept
    assert client.transition_calls == []
    assert report.failed == []
    assert any("not activated" in message for _, message in report.warnings)


def test_activate_transition_api_error_keeps_draft(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[{"id": "41", "name": "Activate", "to": {"name": "Active"}}],
        transition_error="HTTP 400: cannot transition",
    )
    report = _run(client, tests, _make_profile(), activate=True)
    assert report.created  # case kept
    assert report.failed == []
    assert any("not activated" in message for _, message in report.warnings)


def test_activate_never_transitions_on_update_path(tmp_path):
    profile = _make_profile()
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[{"id": "41", "name": "Activate", "to": {"name": "Active"}}]
    )
    _run(client, tests, profile, activate=True)
    assert len(client.transition_calls) == len(tests)
    client.transition_calls.clear()
    client.get_transitions_calls.clear()

    second = _run(client, tests, profile, activate=True)
    assert second.created == []  # nothing changed -> update/skip path
    assert client.transition_calls == []
    assert client.get_transitions_calls == []


def test_activate_default_off_leaves_draft(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[{"id": "41", "name": "Activate", "to": {"name": "Active"}}]
    )
    report = _run(client, tests, _make_profile())
    assert not report.failed
    assert client.transition_calls == []
    assert client.get_transitions_calls == []


def test_activate_dry_run_makes_no_jira_calls(tmp_path):
    tests = collect_all(tmp_path)
    client = ActivatingFakeJira(
        transitions=[{"id": "41", "name": "Activate", "to": {"name": "Active"}}]
    )
    report = upsert_cases(client, tests, _make_profile(), dry_run=True, activate=True)
    assert report.created
    assert client.issues == {}
    assert client.transition_calls == []


def test_activate_flag_shown_in_help(tmp_path):
    from click.testing import CliRunner

    from beteljira.cli import main

    result = CliRunner().invoke(main, ["test-case", "--help"])
    assert result.exit_code == 0
    assert "--activate" in result.output
    assert "BETELJIRA_ACTIVATE" in result.output
