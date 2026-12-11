"""Tests for best-attempt source URL computation (cf[10933] automation URL)."""

import os
import subprocess

import pytest

from beteljira.collector import TestItem as _TestItem
from beteljira.profile import load_builtin_profile
from beteljira.sourceurl import (
    RepoInfo,
    compute_source_url,
    default_template,
    detect_repo,
    host_kind,
    normalize_remote,
    repo_relpath,
)
from beteljira.testcases import build_case_payload, refresh_automation_url


def make_test(module="integration-tests/test_connect.py", lineno=123):
    return _TestItem(
        name="test_connect",
        module=module,
        parent_class=None,
        junit_id="integration-tests.test_connect.test_connect",
        docstring="",
        fields={"id": "11111111-2222-4333-8444-555555555555", "title": "t"},
        lineno=lineno,
    )


def github_repo(**kw):
    defaults = {
        "remote": "https://github.com/RedHatInsights/rhc",
        "ref": "deadbeefcafe1234",
        "branch": "main",
        "toplevel": os.getcwd(),
        "kind": "github",
    }
    defaults.update(kw)
    return RepoInfo(**defaults)


# ---------------------------------------------------------------- remote parsing


@pytest.mark.parametrize(
    "raw,expected",
    [
        (
            "git@github.com:RedHatInsights/rhc.git",
            "https://github.com/RedHatInsights/rhc",
        ),
        ("git@github.com:RedHatInsights/rhc", "https://github.com/RedHatInsights/rhc"),
        (
            "ssh://git@github.com/RedHatInsights/rhc.git",
            "https://github.com/RedHatInsights/rhc",
        ),
        (
            "ssh://git@gitlab.cee.redhat.com/org/repo.git",
            "https://gitlab.cee.redhat.com/org/repo",
        ),
        ("git://github.com/org/repo.git", "https://github.com/org/repo"),
        ("https://github.com/org/repo.git", "https://github.com/org/repo"),
        ("https://github.com/org/repo/", "https://github.com/org/repo"),
        ("https://github.com/org/repo", "https://github.com/org/repo"),
    ],
)
def test_normalize_remote(raw, expected):
    assert normalize_remote(raw) == expected


@pytest.mark.parametrize(
    "remote,kind",
    [
        ("https://github.com/org/repo", "github"),
        ("https://gitlab.com/org/repo", "gitlab"),
        ("https://gitlab.cee.redhat.com/org/repo", "gitlab"),
        ("https://bitbucket.org/org/repo", "unknown"),
        ("https://git.example.internal/org/repo", "unknown"),
    ],
)
def test_host_kind(remote, kind):
    assert host_kind(remote) == kind


def test_default_template_per_forge():
    assert default_template("github") == "{remote}/blob/{ref}/{path}#L{lineno}"
    assert default_template("gitlab") == "{remote}/-/blob/{ref}/{path}#L{lineno}"
    assert default_template("unknown") == "{remote}/blob/{ref}/{path}#L{lineno}"


def test_repo_relpath_inside_repo():
    repo = github_repo(toplevel=os.getcwd())
    module = os.path.join(os.getcwd(), "integration-tests", "test_connect.py")
    assert repo_relpath(module, repo) == "integration-tests/test_connect.py"


def test_repo_relpath_falls_back_outside_repo():
    repo = github_repo(toplevel="/nonexistent-repo-root")
    module = "integration-tests/test_connect.py"
    assert repo_relpath(module, repo) == "integration-tests/test_connect.py"


# ---------------------------------------------------------------- URL computation


def test_auto_url_github():
    profile = load_builtin_profile("rheltest")
    url, note = compute_source_url(make_test(), profile, repo=github_repo())
    assert url == (
        "https://github.com/RedHatInsights/rhc/blob/deadbeefcafe1234/"
        "integration-tests/test_connect.py#L123"
    )
    assert note is None


def test_auto_url_gitlab():
    profile = load_builtin_profile("rheltest")
    repo = github_repo(
        remote="https://gitlab.cee.redhat.com/myorg/myrepo", kind="gitlab"
    )
    url, note = compute_source_url(make_test(), profile, repo=repo)
    assert url == (
        "https://gitlab.cee.redhat.com/myorg/myrepo/-/blob/deadbeefcafe1234/"
        "integration-tests/test_connect.py#L123"
    )
    assert note is None


def test_auto_url_unknown_host_uses_github_shape_with_note():
    profile = load_builtin_profile("rheltest")
    repo = github_repo(remote="https://git.example.internal/o/r", kind="unknown")
    url, note = compute_source_url(make_test(), profile, repo=repo)
    assert url == (
        "https://git.example.internal/o/r/blob/deadbeefcafe1234/"
        "integration-tests/test_connect.py#L123"
    )
    assert note and "unknown forge host" in note


def test_auto_url_no_repo_omitted():
    profile = load_builtin_profile("rheltest")

    class NoRepo:
        pass

    # repo detection is attempted (and fails) when nothing is passed
    import beteljira.sourceurl as sourceurl

    original = sourceurl.detect_repo
    sourceurl.detect_repo = lambda path: None
    try:
        url, note = compute_source_url(make_test("nosuch/test_x.py"), profile)
    finally:
        sourceurl.detect_repo = original
    assert url is None
    assert note and "no git repo detected" in note


def test_explicit_format_is_verbatim():
    profile = load_builtin_profile("rheltest")
    template = "https://forge/{remote}/{branch}/{ref}/{path}#L{lineno}?id={id}"
    url, note = compute_source_url(
        make_test(), profile, automation_script_format=template, repo=github_repo()
    )
    assert url == (
        "https://forge/https://github.com/RedHatInsights/rhc/main/"
        "deadbeefcafe1234/integration-tests/test_connect.py#L123"
        "?id=11111111-2222-4333-8444-555555555555"
    )
    assert note is None


def test_profile_template_beats_auto():
    profile = load_builtin_profile("rheltest")
    profile.case_automation_url_template = "https://profiles.example/{path}@{ref}"
    url, _ = compute_source_url(make_test(), profile, repo=github_repo())
    assert (
        url
        == "https://profiles.example/integration-tests/test_connect.py@deadbeefcafe1234"
    )


def test_cli_flag_beats_profile_template():
    profile = load_builtin_profile("rheltest")
    profile.case_automation_url_template = "https://profiles.example/{path}"
    url, _ = compute_source_url(
        make_test(),
        profile,
        automation_script_format="https://flag.example/{path}@{branch}",
        repo=github_repo(),
    )
    assert url == "https://flag.example/integration-tests/test_connect.py@main"


def test_disabled_field_produces_no_url():
    profile = load_builtin_profile("basic")  # no automation_url_field
    url, note = compute_source_url(make_test(), profile, repo=github_repo())
    assert url is None and note is None


# ---------------------------------------------------------------- payload building


def test_build_case_payload_auto_url():
    profile = load_builtin_profile("rheltest")
    payload = build_case_payload(make_test(), profile, repo=github_repo())
    assert payload["customfield_10933"] == (
        "https://github.com/RedHatInsights/rhc/blob/deadbeefcafe1234/"
        "integration-tests/test_connect.py#L123"
    )


def test_build_case_payload_omits_url_when_undetectable(monkeypatch):
    import beteljira.testcases as testcases

    monkeypatch.setattr(
        testcases, "compute_source_url", lambda *a, **k: (None, "no git repo detected")
    )
    profile = load_builtin_profile("rheltest")
    payload = build_case_payload(make_test(), profile)
    assert "customfield_10933" not in payload


# ---------------------------------------------------------------- refresh helper


class FakeClient:
    def __init__(self, current):
        self.current = current
        self.updated = []

    def get_issue(self, key, fields=None):
        return {"key": key, "fields": {"customfield_10933": self.current}}

    def update_issue(self, key, fields):
        self.updated.append((key, fields))
        self.current = fields.get("customfield_10933", self.current)


def test_refresh_puts_only_when_changed():
    profile = load_builtin_profile("rheltest")
    repo = github_repo()
    expected = (
        "https://github.com/RedHatInsights/rhc/blob/deadbeefcafe1234/"
        "integration-tests/test_connect.py#L123"
    )
    stale = FakeClient("https://old.example/link")
    status, url, _ = refresh_automation_url(
        stale, "RHELTEST-1", make_test(), profile, repo=repo
    )
    assert status == "updated" and url == expected
    assert stale.updated == [("RHELTEST-1", {"customfield_10933": expected})]

    fresh = FakeClient(expected)
    status, url, _ = refresh_automation_url(
        fresh, "RHELTEST-2", make_test(), profile, repo=repo
    )
    assert status == "unchanged"
    assert fresh.updated == []


def test_refresh_unavailable_leaves_jira_untouched(monkeypatch):
    import beteljira.testcases as testcases

    monkeypatch.setattr(
        testcases, "compute_source_url", lambda *a, **k: (None, "no git repo detected")
    )
    profile = load_builtin_profile("rheltest")
    client = FakeClient("https://old.example/link")
    status, url, note = refresh_automation_url(
        client, "RHELTEST-3", make_test(), profile
    )
    assert status == "unavailable" and url is None
    assert client.updated == []


# ---------------------------------------------------------------- real git detection


def test_detect_repo_against_real_git_repo(tmp_path):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}

    def git(*args):
        subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            check=True,
            capture_output=True,
            env=env,
        )

    subprocess.run(
        ["git", "init", str(tmp_path)], check=True, capture_output=True, env=env
    )
    git("config", "user.email", "beteljira@example.com")
    git("config", "user.name", "beteljira")
    git("remote", "add", "origin", "git@github.com:SomeOrg/some-repo.git")
    (tmp_path / "test_sample.py").write_text("def test_x():\n    assert True\n")
    git("add", ".")
    git("commit", "-m", "init")
    sha = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()

    repo = detect_repo(str(tmp_path))
    assert repo is not None
    assert repo.remote == "https://github.com/SomeOrg/some-repo"
    assert repo.ref == sha
    assert repo.kind == "github"


def test_detect_repo_not_a_repo(tmp_path):
    assert detect_repo(str(tmp_path)) is None


# ---------------------------------------------------------------- CLI integration


def test_test_run_dry_run_prints_computed_url(monkeypatch, tmp_path):
    import xml.etree.ElementTree as ET

    from click.testing import CliRunner

    from beteljira import cli

    test_module = tmp_path / "test_sample.py"
    test_module.write_text('''
def test_sample():
    """
    :id: eeeeeeee-6666-4666-8666-eeeeeeeeeeee
    :title: URL print sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')
    suite = tmp_path / "junit.xml"
    root = ET.Element("testsuite", name="suite")
    classname = str(test_module).replace("/", ".").removesuffix(".py")
    ET.SubElement(
        root, "testcase", classname=classname, name="test_sample", time="0.001"
    )
    ET.ElementTree(root).write(suite)

    fake_repo = github_repo(toplevel=os.getcwd())
    monkeypatch.setattr(cli, "_detect_repo", lambda paths: fake_repo)
    called = []
    monkeypatch.setattr(
        cli,
        "_client_or_die",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("Jira touched in dry-run")
        ),
    )
    runner = CliRunner()
    result = runner.invoke(
        cli.main,
        ["test-run", str(suite), str(tmp_path), "--profile", "rheltest"],
    )
    assert result.exit_code == 0, result.output
    assert "URL" in result.output
    assert (
        "https://github.com/RedHatInsights/rhc/blob/deadbeefcafe1234/" in result.output
    )
    assert "#L" in result.output
    assert called == []


def test_detect_repo_falls_back_to_branch_when_sha_fails(monkeypatch, tmp_path):
    import beteljira.sourceurl as sourceurl

    def fake_git(path, *args):
        cmd = " ".join(args)
        if cmd == "remote get-url origin":
            return "git@github.com:org/repo.git"
        if cmd == "rev-parse --show-toplevel":
            return str(tmp_path)
        if cmd == "rev-parse HEAD":
            return None  # sha unavailable
        if cmd == "rev-parse --abbrev-ref HEAD":
            return "rhel-9-main"
        return None

    monkeypatch.setattr(sourceurl, "_git", fake_git)
    repo = sourceurl.detect_repo(str(tmp_path))
    assert repo.ref == "rhel-9-main"
    assert repo.branch == "rhel-9-main"


def test_detect_repo_detached_head_branch_is_empty(monkeypatch, tmp_path):
    import beteljira.sourceurl as sourceurl

    def fake_git(path, *args):
        cmd = " ".join(args)
        if cmd == "remote get-url origin":
            return "https://github.com/org/repo.git"
        if cmd == "rev-parse --show-toplevel":
            return str(tmp_path)
        if cmd == "rev-parse HEAD":
            return "abc123"
        if cmd == "rev-parse --abbrev-ref HEAD":
            return "HEAD"  # detached
        return None

    monkeypatch.setattr(sourceurl, "_git", fake_git)
    repo = sourceurl.detect_repo(str(tmp_path))
    assert repo.ref == "abc123"
    assert repo.branch == ""
