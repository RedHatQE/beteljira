# SPDX-License-Identifier: GPL-3.0-or-later
"""Runtime field name→id resolution (beteljira.fieldmap)."""

import json

import pytest
from click.testing import CliRunner

from beteljira.cli import _resolve_fields_or_die, main
from beteljira.fieldmap import (
    FieldResolutionError,
    is_passthrough_token,
    resolve_profile_fields,
)
from beteljira.profile import Profile, load_builtin_profile


class FakeFieldClient:
    """Minimal client exposing only list_fields (with call counting)."""

    def __init__(self, fields=None, fail=False):
        self.fields = fields if fields is not None else []
        self.fail = fail
        self.list_calls = 0

    def list_fields(self):
        self.list_calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return self.fields


FIELDS = [
    {"id": "customfield_10591", "name": "Test ID"},
    {"id": "customfield_11498", "name": "Test Steps"},
    {"id": "customfield_11499", "name": "Tier"},
    {"id": "customfield_10606", "name": "AssignedTeam"},
    {"id": "customfield_10001", "name": "Tier"},  # duplicate name on purpose
]


def name_profile(**overrides):
    profile = Profile(name="names")
    profile.case_type.name = "Task"
    profile.result_type.name = "Sub-task"
    for key, value in overrides.items():
        setattr(profile, key, value)
    return profile


def test_passthrough_token_detection():
    assert is_passthrough_token("customfield_11498")
    assert is_passthrough_token("customfield_1")
    assert is_passthrough_token("labels")
    assert is_passthrough_token("fixVersions")
    assert is_passthrough_token("SUMMARY")
    assert not is_passthrough_token("Test Steps")
    assert not is_passthrough_token("customfield_")


def test_offline_passthrough_unchanged():
    profile = name_profile(case_tier_field="Tier", result_fix_version_field="My Fix")
    assert resolve_profile_fields(profile, None) == []
    assert profile.case_tier_field == "Tier"
    assert profile.result_fix_version_field == "My Fix"


def test_id_and_system_tokens_never_fetch():
    profile = load_builtin_profile("rheltest")
    client = FakeFieldClient(fail=True)  # would raise if /field were called
    assert resolve_profile_fields(profile, client) == []
    assert client.list_calls == 0
    assert profile.case_test_steps_field == "customfield_11498"
    assert profile.result_fix_version_field == "fixVersions"
    assert profile.lookup_field == "customfield_10591"


def test_exact_case_insensitive_match():
    profile = name_profile(
        case_test_steps_field="test steps",
        case_assigned_team_field="ASSIGNEDTEAM",
        result_fix_version_field="My Fix Version",
    )
    client = FakeFieldClient(
        FIELDS + [{"id": "customfield_20000", "name": "My Fix Version"}]
    )
    warnings = resolve_profile_fields(profile, client)
    assert profile.case_test_steps_field == "customfield_11498"
    assert profile.case_assigned_team_field == "customfield_10606"
    assert profile.result_fix_version_field == "customfield_20000"
    assert warnings == []


def test_miss_keeps_token_and_suggests_candidates():
    profile = name_profile(case_test_steps_field="Steps")
    client = FakeFieldClient(FIELDS)
    warnings = resolve_profile_fields(profile, client)
    assert profile.case_test_steps_field == "Steps"  # kept as-is
    assert len(warnings) == 1
    assert "'Steps'" in warnings[0]
    assert "Did you mean" in warnings[0]
    assert "Test Steps" in warnings[0]
    assert "customfield_11498" in warnings[0]


def test_miss_without_candidates_reports_none():
    profile = name_profile(case_tier_field="Zzzqqq")
    client = FakeFieldClient(FIELDS)
    warnings = resolve_profile_fields(profile, client)
    assert profile.case_tier_field == "Zzzqqq"
    assert len(warnings) == 1
    assert "no similarly named fields found" in warnings[0]


def test_ambiguous_keeps_first_and_warns_all():
    profile = name_profile(case_tier_field="Tier")
    client = FakeFieldClient(FIELDS)  # customfield_11499 and customfield_10001
    warnings = resolve_profile_fields(profile, client)
    assert profile.case_tier_field == "customfield_11499"  # first in /field order
    assert len(warnings) == 1
    assert "customfield_11499" in warnings[0]
    assert "customfield_10001" in warnings[0]


def test_field_endpoint_called_once_for_many_fields():
    profile = name_profile(
        lookup_field="Test ID",
        case_test_steps_field="Test Steps",
        case_assigned_team_field="AssignedTeam",
        case_tier_field="Tier",
        result_architecture_field="Tier",
        case_update_fields=["Test Steps", "customfield_10933"],
        upsert_match=["AssignedTeam", "fixVersions"],
    )
    client = FakeFieldClient(FIELDS)
    resolve_profile_fields(profile, client)
    assert client.list_calls == 1
    assert profile.lookup_field == "customfield_10591"
    assert profile.case_update_fields == ["customfield_11498", "customfield_10933"]
    assert profile.upsert_match == ["customfield_10606", "fixVersions"]


def test_same_missing_token_warns_once():
    profile = name_profile(
        case_tier_field="Bogus Name", result_architecture_field="Bogus Name"
    )
    client = FakeFieldClient(FIELDS)
    warnings = resolve_profile_fields(profile, client)
    assert len(warnings) == 1


def test_fetch_failure_raises_resolution_error():
    profile = name_profile(case_tier_field="Tier")
    client = FakeFieldClient(fail=True)
    with pytest.raises(FieldResolutionError):
        resolve_profile_fields(profile, client)


@pytest.mark.parametrize("payload", [{"error": "nope"}, "oops", 42])
def test_non_list_field_payload_raises_resolution_error(payload):
    profile = name_profile(case_tier_field="Tier")
    client = FakeFieldClient(payload)
    with pytest.raises(FieldResolutionError, match="expected a list"):
        resolve_profile_fields(profile, client)


def test_none_field_payload_raises_resolution_error():
    class NoneClient:
        def list_fields(self):
            return None

    profile = name_profile(case_tier_field="Tier")
    with pytest.raises(FieldResolutionError, match="expected a list"):
        resolve_profile_fields(profile, NoneClient())


def test_empty_token_warns_without_fetching():
    client = FakeFieldClient(FIELDS)
    profile = name_profile(case_update_fields=["Test Steps"])
    profile.upsert_match = [""]
    warnings = resolve_profile_fields(profile, client)
    assert profile.upsert_match == [""]
    assert any("empty field token" in w for w in warnings)
    assert client.list_calls == 1  # only for the real token, not the empty one


def test_empty_override_means_no_updates_and_no_fetch():
    client = FakeFieldClient(FIELDS)
    assert _resolve_fields_or_die(name_profile(), client, []) == []
    assert client.list_calls == 0


def test_passthrough_tokens_use_canonical_casing():
    assert is_passthrough_token("CUSTOMFIELD_11500")
    assert not is_passthrough_token("customfield_١٢٣")  # unicode digits not ids
    profile = name_profile(case_update_fields=["LABELS", "CUSTOMFIELD_11500"])
    profile.result_fix_version_field = "FixVersions"
    client = FakeFieldClient(fail=True)  # must not be called at all
    warnings = resolve_profile_fields(profile, client)
    assert warnings == []
    assert profile.case_update_fields == ["labels", "customfield_11500"]
    assert profile.result_fix_version_field == "fixVersions"
    assert client.list_calls == 0


def test_ambiguity_warning_is_capped():
    fields = [{"id": f"customfield_5{i:04}", "name": "Tier"} for i in range(60)]
    profile = name_profile(case_tier_field="Tier")
    warnings = resolve_profile_fields(profile, FakeFieldClient(fields))
    assert profile.case_tier_field == "customfield_50000"
    assert "+52 more" in warnings[0]
    assert warnings[0].count("customfield_5") < 20


def test_resolve_fields_or_die_resolves_update_fields_override():
    profile = name_profile()
    client = FakeFieldClient(FIELDS)
    resolved = _resolve_fields_or_die(profile, client, ["Tier", "summary"])
    assert resolved == ["customfield_11499", "summary"]


def test_resolve_fields_or_die_without_client_passthrough():
    profile = name_profile(case_tier_field="Tier")
    assert _resolve_fields_or_die(profile, None, ["Tier"]) == ["Tier"]
    assert profile.case_tier_field == "Tier"


# --------------------------------------------------------------- CLI end-to-end

NAME_PROFILE = """\
[project]
key = "ST"
test_case = "Task"
test_result = "Sub-task"

[lookup]
field = "labels"
from = "id"
label_prefix = "tc-"

[case]
summary = "{title}"
description = "description"
test_steps = "Test Steps"
test_steps_format = "text"
"""

MODULE = '''
def test_with_docstring():
    """
    :id: 11111111-1111-4111-8111-111111111111
    :title: A test with docstrings
    :steps:
        1. Do the first thing
    :expectedresults:
        1. The first thing works
    """
    assert True
'''


def _stub_client(monkeypatch, fields):
    from tests.test_upsert import FakeJira

    client = FakeJira()
    client.list_fields = lambda: fields
    monkeypatch.setattr("beteljira.jiraclient.client_from_env", lambda env: client)
    return client


def test_cli_resolves_names_when_client_configured(tmp_path, monkeypatch):
    (tmp_path / "test_sample.py").write_text(MODULE)
    profile_path = tmp_path / "names.toml"
    profile_path.write_text(NAME_PROFILE)
    _stub_client(monkeypatch, FIELDS)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            str(profile_path),
            "--jira-url",
            "https://fake",
            "--format",
            "json",
        ],
    )
    assert result.exit_code == 0, result.output
    payloads = json.loads(result.output[result.output.index("[") :])
    assert payloads[0].get("customfield_11498"), payloads[0]
    assert "Test Steps" not in payloads[0]


def test_cli_offline_passthrough_keeps_names(tmp_path, monkeypatch):
    (tmp_path / "test_sample.py").write_text(MODULE)
    profile_path = tmp_path / "names.toml"
    profile_path.write_text(NAME_PROFILE)
    for var in (
        "BETELJIRA_JIRA_URL",
        "BETELJIRA_TOKEN",
        "BETELJIRA_EMAIL",
        "BETELJIRA_API_TOKEN",
        "BETELJIRA_OAUTH_CLIENT_ID",
    ):
        monkeypatch.delenv(var, raising=False)
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            str(profile_path),
            "--format",
            "json",
        ],
    )
    assert result.exit_code == 0, result.output
    payloads = json.loads(result.output[result.output.index("[") :])
    assert "Test Steps" in payloads[0]
    assert "customfield_11498" not in payloads[0]


def test_cli_fetch_failure_plain_dry_run_warns_and_proceeds(tmp_path, monkeypatch):
    # A plain dry-run writes nothing, so an unreachable /field endpoint must
    # not hold it hostage: warn, keep the names as-is, exit 0.
    (tmp_path / "test_sample.py").write_text(MODULE)
    profile_path = tmp_path / "names.toml"
    profile_path.write_text(NAME_PROFILE)

    class BrokenClient:
        def list_fields(self):
            raise RuntimeError("401")

        def search_jql(self, *a, **k):
            return []

        def close(self):
            pass

    monkeypatch.setattr(
        "beteljira.jiraclient.client_from_env", lambda env: BrokenClient()
    )
    result = CliRunner().invoke(
        main,
        [
            "test-case",
            str(tmp_path),
            "--profile",
            str(profile_path),
            "--jira-url",
            "https://fake",
            "--format",
            "json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "could not resolve field names" in result.output
    payloads = json.loads(result.output[result.output.index("[") :])
    assert "Test Steps" in payloads[0]


def test_resolve_fields_or_die_strict_raises(monkeypatch):
    # strict=True (execute/--resolve) fails fast before any writes.
    import click

    profile = name_profile(case_tier_field="Tier")
    client = FakeFieldClient(fail=True)
    with pytest.raises(click.ClickException, match="could not list Jira fields"):
        _resolve_fields_or_die(profile, client, ["Tier"], strict=True)


def test_list_fields_endpoint(httpserver, monkeypatch):
    monkeypatch.setattr(
        "beteljira.jiraclient._require_https",
        lambda url, what="BETELJIRA_JIRA_URL": None,
    )
    from beteljira.jiraclient import JiraClient

    httpserver.expect_request("/rest/api/3/field").respond_with_json(FIELDS)
    client = JiraClient(
        httpserver.url_for("/"),
        {"mode": "bearer", "token": "secret"},
    )
    assert client.list_fields() == FIELDS
