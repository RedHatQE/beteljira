"""Unit tests for --assignee resolution and create/update-path behavior."""

from beteljira.assignee import (
    AssigneeResolution,
    candidate_email,
    resolve_assignee,
)
from beteljira.jiraclient import JiraClientError, JiraNotFoundError
from beteljira.junit import JUnitOutcome
from beteljira.profile import load_builtin_profile
from beteljira.testcases import upsert_cases
from beteljira.testresults import ResultItem, RunContext, upsert_results
from tests.test_upsert import FakeJira, collect_all

HUMAN = {
    "accountId": "70121:2289f926-8186-491b-9e49-aefa3912b990",
    "displayName": "J.C. Molet",
    "emailAddress": "jmolet@redhat.com",
    "accountType": "atlassian",
    "active": True,
}
ALIAS = {
    "accountId": "712020:beba0cef-0000-4000-8000-000000000000",
    "displayName": "John (rhelentqe) Sefler",
    "emailAddress": "rhelentqe@redhat.com",
    "accountType": "atlassian",
    "active": True,
}


class StubClient:
    """Minimal stand-in for the user-search endpoints (read-only)."""

    def __init__(self, users=(), search_error=None, by_account_id=None, get_error=None):
        self.users = list(users)
        self.search_error = search_error
        self.by_account_id = by_account_id
        self.get_error = get_error
        self.last_query = None

    def find_users(self, query, max_results=20):
        self.last_query = query
        if self.search_error is not None:
            raise self.search_error
        return list(self.users)

    def get_user(self, account_id):
        if self.get_error is not None:
            raise self.get_error
        if self.by_account_id is not None:
            return self.by_account_id
        raise JiraNotFoundError("User does not exist")


def test_candidate_email():
    assert candidate_email("jmolet") == "jmolet@redhat.com"
    assert candidate_email("Some.One@Example.COM") == "Some.One@Example.COM"


def test_sso_login_resolves_via_redhat_com_exact_email():
    client = StubClient(users=[HUMAN])
    res = resolve_assignee(client, "jmolet")
    assert client.last_query == "jmolet@redhat.com"
    assert res.resolved
    assert res.account_id == HUMAN["accountId"]
    assert res.display_name == "J.C. Molet"


def test_email_resolves_case_insensitively():
    client = StubClient(users=[HUMAN])
    res = resolve_assignee(client, "JMOLET@redhat.com")
    assert res.resolved
    assert res.account_id == HUMAN["accountId"]


def test_non_exact_email_hits_are_ignored():
    # displayName/substring match but different emailAddress ⇒ unassigned
    client = StubClient(users=[ALIAS, {**HUMAN, "emailAddress": "other@redhat.com"}])
    res = resolve_assignee(client, "jmolet")
    assert not res.resolved
    assert "no exact emailAddress match" in res.reason


def test_ambiguous_exact_match_is_unassigned():
    twin = dict(HUMAN, accountId="70121:ffffffff-8186-491b-9e49-aefa3912b990")
    client = StubClient(users=[HUMAN, twin])
    res = resolve_assignee(client, "jmolet")
    assert not res.resolved
    assert "2" in res.reason


def test_miss_is_unassigned_and_reason_hides_email():
    client = StubClient(users=[])
    res = resolve_assignee(client, "jmolet")
    assert not res.resolved
    assert "jmolet" not in res.reason
    assert "redhat.com" not in res.reason


def test_lookup_error_is_unassigned_not_failure():
    client = StubClient(search_error=JiraClientError("boom"))
    res = resolve_assignee(client, "jmolet")
    assert not res.resolved
    assert "JiraClientError" in res.reason


def test_accountid_passthrough_when_account_exists():
    client = StubClient(by_account_id=HUMAN)
    res = resolve_assignee(client, HUMAN["accountId"])
    assert res.resolved
    assert res.account_id == HUMAN["accountId"]


def test_accountid_not_found_is_unassigned():
    client = StubClient()  # get_user raises JiraNotFoundError
    res = resolve_assignee(client, "70121:2289f926-8186-491b-9e49-aefa3912b990")
    assert not res.resolved


def test_accountid_lookup_error_is_unassigned():
    client = StubClient(get_error=JiraClientError("boom"))
    res = resolve_assignee(client, "70121:2289f926-8186-491b-9e49-aefa3912b990")
    assert not res.resolved
    assert "JiraClientError" in res.reason


def test_bot_account_is_refused():
    bot = dict(HUMAN, accountType="app", displayName="CSI Client Tools Bugs Bot")
    client = StubClient(users=[bot])
    res = resolve_assignee(client, "jmolet")
    assert not res.resolved


def test_inactive_account_is_refused():
    ghost = dict(HUMAN, active=False)
    client = StubClient(users=[ghost])
    res = resolve_assignee(client, "jmolet")
    assert not res.resolved


def test_bot_accountid_is_refused():
    bot = dict(HUMAN, accountType="app")
    client = StubClient(by_account_id=bot)
    res = resolve_assignee(client, HUMAN["accountId"])
    assert not res.resolved


def _resolved(account_id, display_name="J.C. Molet"):
    return AssigneeResolution(account_id=account_id, display_name=display_name)


def _outcome(status="passed"):
    return JUnitOutcome(
        classname="x",
        name="test_with_docstring",
        base_id="x",
        parameters=None,
        status=status,
        message=None,
        time=0.1,
    )


def _setup(tmp_path):
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    tests = collect_all(tmp_path)
    client = FakeJira()
    case_key = upsert_cases(client, tests, profile, dry_run=False).created[0][1]
    item = ResultItem(test=tests[0], outcome=_outcome(), case_key=case_key)
    run = RunContext(compose="RHEL-10.4-20261125.1", architecture="x86_64")
    return profile, tests, client, item, run


def test_create_path_sets_assignee(tmp_path):
    profile, tests, client, item, run = _setup(tmp_path)
    res = _resolved(HUMAN["accountId"])
    report = upsert_results(client, [item], profile, run, dry_run=False, assignee=res)
    assert not report.failed
    result_key = report.created[0][1]
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": HUMAN["accountId"]
    }


def test_created_results_without_resolution_have_no_assignee(tmp_path):
    profile, tests, client, item, run = _setup(tmp_path)
    report = upsert_results(client, [item], profile, run, dry_run=False)
    assert not report.failed
    result_key = report.created[0][1]
    assert "assignee" not in client.issues[result_key]["fields"]


def test_update_path_leaves_assignee_untouched(tmp_path):
    profile, tests, client, item, run = _setup(tmp_path)
    first = upsert_results(
        client,
        [item],
        profile,
        run,
        dry_run=False,
        assignee=_resolved("99999:00000000-0000-0000-0000-000000000000", "Old Owner"),
    )
    assert not first.failed
    result_key = first.created[0][1]
    # Simulate the result being (re)assigned to someone else out-of-band.
    client.issues[result_key]["fields"]["assignee"] = {
        "accountId": "88888:11111111-1111-1111-1111-111111111111"
    }

    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    second = upsert_results(
        client,
        [item2],
        profile,
        run,
        dry_run=False,
        assignee=_resolved(HUMAN["accountId"], "J.C. Molet"),
    )
    assert not second.failed
    assert second.updated == [(tests[0], result_key)]
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": "88888:11111111-1111-1111-1111-111111111111"
    }


def test_unresolved_assignee_still_creates(tmp_path):
    profile, tests, client, item, run = _setup(tmp_path)
    res = AssigneeResolution(reason="no exact emailAddress match in Jira user search")
    report = upsert_results(client, [item], profile, run, dry_run=False, assignee=res)
    assert not report.failed
    result_key = report.created[0][1]
    assert "assignee" not in client.issues[result_key]["fields"]


def test_dry_run_with_resolution_makes_no_writes(tmp_path):
    profile, tests, client, item, run = _setup(tmp_path)
    before = dict(client.issues)
    report = upsert_results(
        None,
        [item],
        profile,
        run,
        dry_run=True,
        assignee=_resolved(HUMAN["accountId"]),
    )
    assert not report.failed
    assert client.issues == before
    assert client.created_keys  # only the case created in _setup


def test_assignee_option_envvar_fallback():
    """The --assignee flag falls back to BETELJIRA_ASSIGNEE (flag > env)."""
    from beteljira import cli

    option = next(
        p for p in cli.test_run.params if getattr(p, "name", None) == "assignee"
    )
    assert option.envvar == "BETELJIRA_ASSIGNEE"
    assert option.default is None


# ---------------------------------------------------------------- reattribute


def _reattribute_setup(tmp_path, stored_assignee=None):
    profile, tests, client, item, run = _setup(tmp_path)
    first = upsert_results(
        client,
        [item],
        profile,
        run,
        dry_run=False,
        assignee=_resolved("99999:00000000-0000-0000-0000-000000000000", "Old Owner"),
    )
    result_key = first.created[0][1]
    if stored_assignee is None:
        stored_assignee = {"accountId": "88888:11111111-1111-1111-1111-111111111111"}
    client.issues[result_key]["fields"]["assignee"] = stored_assignee
    return profile, tests, client, item, run, result_key


def test_reattribute_update_path_puts_new_assignee_when_different(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=False, assignee=res, reattribute=True
    )
    assert not report.failed
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": HUMAN["accountId"]
    }
    assert [a for _, a, _, _ in report.reattributed] == ["set"]


def test_reattribute_unchanged_makes_no_assignee_write(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(
        tmp_path, stored_assignee={"accountId": HUMAN["accountId"]}
    )
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=False, assignee=res, reattribute=True
    )
    assert not report.failed
    # The update PUT happens (other fields) but must not carry an assignee.
    update_calls = [f for k, f in client.update_calls if k == result_key]
    assert update_calls and all("assignee" not in f for f in update_calls)
    assert [a for _, a, _, _ in report.reattributed] == ["unchanged"]


def test_reattribute_unresolvable_assignee_no_write_no_failure(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = AssigneeResolution(reason="no exact emailAddress match in Jira user search")
    report = upsert_results(
        client, [item2], profile, run, dry_run=False, assignee=res, reattribute=True
    )
    assert not report.failed
    assert report.reattributed == []
    update_calls = [f for k, f in client.update_calls if k == result_key]
    assert update_calls and all("assignee" not in f for f in update_calls)
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": "88888:11111111-1111-1111-1111-111111111111"
    }


def test_reattribute_create_path_unaffected(tmp_path):
    profile, tests, client, item, run = _setup(tmp_path)  # nothing exists yet
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item], profile, run, dry_run=False, assignee=res, reattribute=True
    )
    assert not report.failed
    result_key = report.created[0][1]
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": HUMAN["accountId"]
    }
    assert report.reattributed == []


def test_reattribute_default_off_preserves_update_behavior(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=False, assignee=res
    )  # reattribute defaults to False
    assert not report.failed
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": "88888:11111111-1111-1111-1111-111111111111"
    }
    assert report.reattributed == []


def test_reattribute_dry_run_reports_would_set_and_writes_nothing(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    before = {k: dict(v["fields"]) for k, v in client.issues.items()}
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=True, assignee=res, reattribute=True
    )
    assert not report.failed
    assert [a for _, a, _, _ in report.reattributed] == ["would-set"]
    assert {k: v["fields"] for k, v in client.issues.items()} == before


def test_reattribute_dry_run_unchanged_reports_skip(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(
        tmp_path, stored_assignee={"accountId": HUMAN["accountId"]}
    )
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=True, assignee=res, reattribute=True
    )
    assert [a for _, a, _, _ in report.reattributed] == ["unchanged"]


def test_reattribute_dry_run_without_client_is_a_noop(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        None, [item2], profile, run, dry_run=True, assignee=res, reattribute=True
    )
    assert not report.failed
    assert report.reattributed == []


def test_reattribute_malformed_stored_assignee_is_reattributed(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(
        tmp_path, stored_assignee={"displayName": "No Account Id"}
    )
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=False, assignee=res, reattribute=True
    )
    assert not report.failed
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": HUMAN["accountId"]
    }
    assert [a for _, a, _, _ in report.reattributed] == ["set"]


def test_reattribute_missing_stored_assignee_is_reattributed(tmp_path):
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    client.issues[result_key]["fields"].pop("assignee")
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    res = _resolved(HUMAN["accountId"], "J.C. Molet")
    report = upsert_results(
        client, [item2], profile, run, dry_run=False, assignee=res, reattribute=True
    )
    assert not report.failed
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": HUMAN["accountId"]
    }
    assert [a for _, a, _, _ in report.reattributed] == ["set"]


def test_reattribute_never_assigns_a_bot(tmp_path):
    # A bot-shaped value resolves to unassigned, so re-attribution is impossible.
    bot = dict(HUMAN, accountType="app", displayName="CSI Client Tools Bugs Bot")
    stub = StubClient(users=[bot])
    resolution = resolve_assignee(stub, "jmolet")
    assert not resolution.resolved
    profile, tests, client, item, run, result_key = _reattribute_setup(tmp_path)
    item2 = ResultItem(test=tests[0], outcome=_outcome(), case_key=item.case_key)
    report = upsert_results(
        client,
        [item2],
        profile,
        run,
        dry_run=False,
        assignee=resolution,
        reattribute=True,
    )
    assert not report.failed
    assert report.reattributed == []
    assert client.issues[result_key]["fields"]["assignee"] == {
        "accountId": "88888:11111111-1111-1111-1111-111111111111"
    }


def test_reattribute_option_envvar_fallback():
    """The --reattribute flag falls back to BETELJIRA_REATTRIBUTE (flag > env)."""
    from beteljira import cli

    option = next(
        p for p in cli.test_run.params if getattr(p, "name", None) == "reattribute"
    )
    assert option.envvar == "BETELJIRA_REATTRIBUTE"
    assert option.is_flag
    assert option.default is False


def test_print_report_renders_reattribute_lines(capsys):
    import beteljira.cli as cli
    from beteljira.testcases import UpsertReport

    report = UpsertReport(dry_run=True)
    test = type("T", (), {"module": "m", "name": "t"})()
    report.reattributed = [
        (test, "would-set", "Old Owner", "J.C. Molet"),
        (test, "unchanged", "J.C. Molet", "J.C. Molet"),
    ]
    cli._print_report(report, dry_run=True)
    out = capsys.readouterr().out
    assert "ASSIGNEE-reattribute would set m::t from Old Owner to J.C. Molet" in out
    assert "ASSIGNEE-reattribute skips: unchanged" in out


def test_print_report_renders_reattribute_set_line(capsys):
    import beteljira.cli as cli
    from beteljira.testcases import UpsertReport

    report = UpsertReport(dry_run=False)
    test = type("T", (), {"module": "m", "name": "t"})()
    report.reattributed = [(test, "set", "Old Owner", "J.C. Molet")]
    cli._print_report(report, dry_run=False)
    out = capsys.readouterr().out
    assert "ASSIGNEE-reattribute set m::t from Old Owner to J.C. Molet" in out
