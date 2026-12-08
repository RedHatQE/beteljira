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


class _StubResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.content = b"x" if payload else b""
        self.ok = status < 400

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise Exception(f"HTTP {self.status_code}")


class _StubSession:
    """Records calls and returns canned responses in order."""

    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if url.endswith("/_edge/tenant_info"):
            return _StubResponse({"cloudId": "cloud-123"})
        if "myself" in url:
            return _StubResponse({"accountId": "x"})
        return _StubResponse({}, 404)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return _StubResponse(
            {"access_token": "tok-abc", "expires_in": 3600, "token_type": "Bearer"}
        )

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/_edge/tenant_info"):
            return _StubResponse({"cloudId": "cloud-123"})
        if url == "https://auth.atlassian.com/oauth/token":
            return _StubResponse(
                {"access_token": "tok-abc", "expires_in": 3600, "token_type": "Bearer"}
            )
        if "/rest/api/3/myself" in url:
            return _StubResponse({"accountId": "x"})
        if "/rest/api/3/issue/CCT-1" in url:
            return _StubResponse({"key": "CCT-1"})
        return _StubResponse({}, 404)

    def close(self):
        pass


def test_oauth2_client_credentials_flow():
    """OAuth client-credentials: token exchange + tenant_info discovery."""
    from beteljira.jiraclient import JiraClient

    client = JiraClient(
        "https://example.atlassian.net",
        {
            "mode": "oauth2_client_credentials",
            "client_id": "ci",
            "client_secret": "cs",
            "cloud_id": None,
        },
        oauth_token_url="https://auth.atlassian.com/oauth/token",
    )
    session = _StubSession()
    client.session = session
    result = client._request("GET", "myself")
    assert result == {"accountId": "x"}

    # token exchange happened once, against auth.atlassian.com
    token_calls = [
        c for c in session.calls if c[1] == "https://auth.atlassian.com/oauth/token"
    ]
    assert len(token_calls) == 1
    # tenant discovery happened once against the base url
    tenant_calls = [c for c in session.calls if c[1].endswith("/_edge/tenant_info")]
    assert len(tenant_calls) == 1
    # the actual API call went to api.atlassian.com/ex/jira/cloud-123
    api_calls = [c for c in session.calls if "/rest/api/3/myself" in c[1]]
    assert api_calls and "api.atlassian.com/ex/jira/cloud-123" in api_calls[0][1]


def test_oauth2_token_cached():
    """The OAuth token is cached and refreshed only when near expiry."""
    from beteljira.jiraclient import JiraClient

    client = JiraClient(
        "https://example.atlassian.net",
        {
            "mode": "oauth2_client_credentials",
            "client_id": "ci",
            "client_secret": "cs",
            "cloud_id": None,
        },
        oauth_token_url="https://auth.atlassian.com/oauth/token",
    )
    session = _StubSession()
    client.session = session
    client._request("GET", "myself")
    client._request("GET", "issue/CCT-1")
    token_calls = [
        c for c in session.calls if c[1] == "https://auth.atlassian.com/oauth/token"
    ]
    assert len(token_calls) == 1  # cached across calls


def test_oauth2_missing_credentials_raises(httpserver):
    from beteljira.jiraclient import JiraClient, JiraConfigurationError

    with pytest.raises(JiraConfigurationError):
        JiraClient(
            "https://example.atlassian.net",
            {"mode": "oauth2_client_credentials", "client_id": "", "client_secret": ""},
        )


def test_unknown_auth_mode_raises():
    from beteljira.jiraclient import JiraClient, JiraConfigurationError

    with pytest.raises(JiraConfigurationError):
        JiraClient("https://example.atlassian.net", {"mode": "kerberos"})
