"""Tests for the Jira REST client error contract and endpoints."""

import pytest
import requests

from beteljira.jiraclient import (
    JiraAmbiguousWriteError,
    JiraAuthenticationError,
    JiraClient,
    JiraClientError,
    JiraConfigurationError,
    JiraNotFoundError,
    JiraPermissionError,
    JiraWriteError,
    client_from_env,
    jql_escape,
)


@pytest.fixture(autouse=True)
def _allow_http_localhost(request, monkeypatch):
    """The client refuses plain HTTP; tests run against a local HTTP mock."""
    if "no_http_bypass" in request.keywords:
        return
    monkeypatch.setattr(
        "beteljira.jiraclient._require_https",
        lambda url, what="BETELJIRA_JIRA_URL": None,
    )


def basic_client(httpserver, **kwargs):
    return JiraClient(
        httpserver.url_for("/"),
        {"mode": "basic_email_token", "email": "me@example.com", "api_token": "secret"},
        **kwargs,
    )


@pytest.mark.no_http_bypass
def test_https_enforced():
    with pytest.raises(JiraConfigurationError):
        JiraClient("http://example.atlassian.net", {"mode": "bearer", "token": "x"})


def test_401_maps_to_authentication_error(httpserver):
    httpserver.expect_request("/rest/api/3/issue/CCT-1").respond_with_json(
        {}, status=401
    )
    client = basic_client(httpserver)
    with pytest.raises(JiraAuthenticationError):
        client.get_issue("CCT-1")


def test_403_maps_to_permission_error(httpserver):
    httpserver.expect_request("/rest/api/3/issue/CCT-1").respond_with_json(
        {"errorMessages": ["denied"]}, status=403
    )
    client = basic_client(httpserver)
    with pytest.raises(JiraPermissionError):
        client.get_issue("CCT-1")


def test_404_maps_to_not_found(httpserver):
    httpserver.expect_request("/rest/api/3/issue/NOPE-1").respond_with_json(
        {}, status=404
    )
    client = basic_client(httpserver)
    with pytest.raises(JiraNotFoundError):
        client.get_issue("NOPE-1")


def test_400_write_error_has_sanitized_detail(httpserver):
    httpserver.expect_request("/rest/api/3/issue", method="POST").respond_with_json(
        {"errorMessages": ["Summary is required"], "errors": {}}, status=400
    )
    client = basic_client(httpserver)
    with pytest.raises(JiraWriteError) as exc_info:
        client.create_issue({"summary": "x"})
    assert "Summary is required" in str(exc_info.value)
    assert "secret" not in str(exc_info.value)


def test_writes_error_is_not_retried(httpserver):
    httpserver.expect_request("/rest/api/3/issue", method="POST").respond_with_json(
        {}, status=400
    )
    client = basic_client(httpserver)
    with pytest.raises(JiraWriteError):
        client.create_issue({})
    matcher = httpserver.create_matcher("/rest/api/3/issue", method="POST")
    assert len(list(httpserver.iter_matching_requests(matcher))) == 1


def test_network_error_on_write_raises_ambiguous(httpserver):
    client = basic_client(httpserver)

    class BrokenSession(requests.Session):
        def request(self, *args, **kwargs):
            raise requests.ConnectionError("boom")

    client.session = BrokenSession()
    with pytest.raises(JiraAmbiguousWriteError):
        client.create_issue({"summary": "x"})


def test_search_jql_uses_search_jql_endpoint(httpserver):
    httpserver.expect_request(
        "/rest/api/3/search/jql", method="POST"
    ).respond_with_json({"issues": [{"key": "CCT-1"}], "isLast": True})
    client = basic_client(httpserver)
    issues = client.search_jql("project = CCT")
    assert issues == [{"key": "CCT-1"}]
    matcher = httpserver.create_matcher("/rest/api/3/search/jql", method="POST")
    assert len(list(httpserver.iter_matching_requests(matcher))) == 1


def test_search_jql_paginates_with_next_token(httpserver):
    httpserver.expect_oneshot_request(
        "/rest/api/3/search/jql", method="POST"
    ).respond_with_json({"issues": [{"key": "CCT-1"}], "nextPageToken": "tok"})
    httpserver.expect_oneshot_request(
        "/rest/api/3/search/jql", method="POST"
    ).respond_with_json({"issues": [{"key": "CCT-2"}], "isLast": True})
    client = basic_client(httpserver)
    issues = client.search_jql("project = CCT")
    assert [i["key"] for i in issues] == ["CCT-1", "CCT-2"]


def test_transition_by_name_resolves_to_id(httpserver):
    httpserver.expect_request("/rest/api/3/issue/CCT-1/transitions").respond_with_json(
        {"transitions": [{"id": "31", "name": "Done"}, {"id": "11", "name": "New"}]}
    )
    httpserver.expect_request(
        "/rest/api/3/issue/CCT-1/transitions", method="POST"
    ).respond_with_json({})
    client = basic_client(httpserver)
    client.transition_issue("CCT-1", "Done")
    matcher = httpserver.create_matcher(
        "/rest/api/3/issue/CCT-1/transitions", method="POST"
    )
    requests = list(httpserver.iter_matching_requests(matcher))
    assert len(requests) == 1
    import json

    body = json.loads(requests[0][0].data)
    assert body == {"transition": {"id": "31"}}


def test_transition_by_name_unknown_raises(httpserver):
    httpserver.expect_request("/rest/api/3/issue/CCT-1/transitions").respond_with_json(
        {"transitions": [{"id": "31", "name": "Done"}]}
    )
    client = basic_client(httpserver)
    with pytest.raises(JiraClientError) as exc_info:
        client.transition_issue("CCT-1", "Nonexistent")
    assert "Done" in str(exc_info.value)


def test_client_from_env_requires_url():
    with pytest.raises(JiraConfigurationError):
        client_from_env({})


def test_client_from_env_basic_auth():
    client = client_from_env(
        {
            "BETELJIRA_JIRA_URL": "https://example.atlassian.net",
            "BETELJIRA_EMAIL": "me@example.com",
            "BETELJIRA_API_TOKEN": "tok",
        }
    )
    assert client.base_url == "https://example.atlassian.net"


def test_jql_escape_quotes_and_backslashes():
    assert jql_escape('a"b\\c') == 'a\\"b\\\\c'
