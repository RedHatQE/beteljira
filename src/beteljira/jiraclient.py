# SPDX-FileCopyrightText: Red Hat
# SPDX-License-Identifier: GPL-3.0-or-later
"""Thin Jira Cloud/Data Center REST API client.

Deliberately minimal: create/read/update issues, comments, labels,
transitions and issue links — nothing else. No automatic retries on writes:
Jira issue writes are not safely repeatable, and a network error during a
write leaves the outcome ambiguous (see JiraAmbiguousWriteError).

Auth modes:

* ``basic_email_token`` — HTTP Basic auth with email + API token (Jira Cloud)
* ``bearer`` — Authorization: Bearer <token> (Jira Data Center personal access tokens)
* ``oauth2_client_credentials`` — OAuth 2.0 client-credentials for Jira Cloud,
  exchanging client id/secret at the token endpoint, then using a Bearer token
  against https://api.atlassian.com/ex/jira/<cloudId>
"""

import os
import time

import requests

API_PREFIX_V3 = "rest/api/3"
API_PREFIX_V2 = "rest/api/2"

DEFAULT_TIMEOUT = (10.0, 30.0)
_MAX_ERROR_MESSAGE_LENGTH = 500


class JiraClientError(RuntimeError):
    """Base error for Jira client failures. Messages never contain credentials."""


class JiraConfigurationError(JiraClientError):
    """Missing or invalid configuration."""


class JiraAuthenticationError(JiraClientError):
    """Authentication rejected (HTTP 401)."""


class JiraPermissionError(JiraClientError):
    """Authorization rejected (HTTP 403)."""


class JiraNotFoundError(JiraClientError):
    """Resource not found (HTTP 404)."""


class JiraWriteError(JiraClientError):
    """A write failed with an HTTP error response.

    Jira rejected (or failed to acknowledge) the request, but the write may
    still have been applied server-side — notably compliance-gateway 5xx
    responses returned after the change landed. Callers that need to know
    the outcome should read the resource back before retrying.
    """


class JiraAmbiguousWriteError(JiraClientError):
    """A write failed before any response was received (network error/timeout).

    The outcome is unknown — the request may have reached Jira and been
    applied. Callers MUST NOT blindly retry; verify against Jira first.
    """


def _sanitize_error_body(response):
    """Extract a short, safe summary from a Jira error response body."""
    try:
        data = response.json()
    except ValueError:
        text = response.text or ""
        return text[:_MAX_ERROR_MESSAGE_LENGTH].strip()
    if not isinstance(data, dict):
        return (
            str(data)[:_MAX_ERROR_MESSAGE_LENGTH].strip() or "(unreadable error body)"
        )
    parts = []
    for message in data.get("errorMessages", []) or []:
        parts.append(str(message))
    for field, message in (data.get("errors") or {}).items():
        parts.append(f"{field}: {message}")
    summary = "; ".join(parts) or str(data)[:_MAX_ERROR_MESSAGE_LENGTH]
    return summary[:_MAX_ERROR_MESSAGE_LENGTH]


def _require_https(url, what="BETELJIRA_JIRA_URL"):
    if not url.lower().startswith("https://"):
        raise JiraConfigurationError(
            f"{what} must use HTTPS (refusing to send credentials): {url}"
        )


class JiraClient:
    """Thin Jira REST client. Writes are never retried automatically."""

    def __init__(
        self,
        base_url,
        auth,
        *,
        api_version="3",
        timeout=DEFAULT_TIMEOUT,
        session=None,
        oauth_token_url="https://auth.atlassian.com/oauth/token",
        oauth_cloud_name=None,
    ):
        if auth.get("mode") not in (
            "basic_email_token",
            "bearer",
            "oauth2_client_credentials",
        ):
            raise JiraConfigurationError(f"Unknown auth mode: {auth.get('mode')!r}")
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self.timeout = timeout
        self.session = session or requests.Session()
        self.api_version = api_version
        self.oauth_token_url = oauth_token_url
        self.oauth_cloud_name = oauth_cloud_name

        _require_https(self.base_url)
        self._setup_auth()

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    def _setup_auth(self):
        mode = self.auth["mode"]
        if mode == "basic_email_token":
            email = self.auth.get("email")
            token = self.auth.get("api_token")
            if not email or not token:
                raise JiraConfigurationError(
                    "email and api_token are required for basic_email_token auth"
                )
            self.session.auth = (email, token)
            self._cloud_id = None
            self._api_base = f"{self.base_url}/{API_PREFIX_V3 if self.api_version == '3' else API_PREFIX_V2}"
        elif mode == "bearer":
            token = self.auth.get("token")
            if not token:
                raise JiraConfigurationError("token is required for bearer auth")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            self._cloud_id = None
            self._api_base = f"{self.base_url}/{API_PREFIX_V3 if self.api_version == '3' else API_PREFIX_V2}"
        else:  # oauth2_client_credentials
            client_id = self.auth.get("client_id")
            client_secret = self.auth.get("client_secret")
            if not client_id or not client_secret:
                raise JiraConfigurationError(
                    "client_id and client_secret are required for oauth2_client_credentials auth"
                )
            if not self.auth.get("cloud_id") and self.oauth_cloud_name:
                self._api_base = None
            # cloud_id is optional: when absent, discovered via /tenant_info at first use
            self._oauth_client_id = client_id
            self._oauth_client_secret = client_secret
            self._cloud_id = self.auth.get("cloud_id")
            if self._cloud_id:
                self._api_base = f"https://api.atlassian.com/ex/jira/{self._cloud_id}/{API_PREFIX_V3 if self.api_version == '3' else API_PREFIX_V2}"
            else:
                self._api_base = None  # resolved lazily from tenant_info
            self._oauth_access_token = None
            self._oauth_expires_at = 0.0

    def _resolve_oauth_api_base(self):
        if self._api_base:
            return self._api_base
        response = self.session.get(
            f"{self.base_url}/_edge/tenant_info", timeout=self.timeout
        )
        response.raise_for_status()
        cloud_id = response.json()["cloudId"]
        self._cloud_id = cloud_id
        self._api_base = f"https://api.atlassian.com/ex/jira/{cloud_id}/{API_PREFIX_V3 if self.api_version == '3' else API_PREFIX_V2}"
        return self._api_base

    def _oauth_token(self):
        now = time.time()
        # Refresh 5 minutes early.
        if self._oauth_access_token and now < self._oauth_expires_at - 300:
            return self._oauth_access_token
        response = self.session.post(
            self.oauth_token_url,
            json={
                "grant_type": "client_credentials",
                "client_id": self._oauth_client_id,
                "client_secret": self._oauth_client_secret,
                "audience": "api.atlassian.com",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        self._oauth_access_token = payload["access_token"]
        self._oauth_expires_at = now + payload.get("expires_in", 3600)
        return self._oauth_access_token

    def _headers(self):
        if self.auth["mode"] == "oauth2_client_credentials":
            return {"Authorization": f"Bearer {self._oauth_token()}"}
        return {}

    def _url(self, path):
        base = (
            self._resolve_oauth_api_base()
            if self.auth["mode"] == "oauth2_client_credentials"
            else self._api_base
        )
        return f"{base}/{path.lstrip('/')}"

    # ------------------------------------------------------------------
    # HTTP plumbing
    # ------------------------------------------------------------------

    def _request(self, method, path, *, json_body=None, params=None, mutating=False):
        url = self._url(path)
        headers = dict(self._headers())
        if json_body is not None:
            headers.setdefault("Content-Type", "application/json")
        try:
            response = self.session.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            if mutating:
                raise JiraAmbiguousWriteError(
                    f"{method} {path} failed before a response was received; the write may or may not have been applied — do not blindly retry"
                ) from exc
            raise JiraClientError(
                f"{method} {path} failed: {exc.__class__.__name__}"
            ) from exc

        if response.status_code == 401:
            raise JiraAuthenticationError(
                f"{method} {path} failed: authentication invalid (HTTP 401)"
            )
        if response.status_code == 403:
            raise JiraPermissionError(
                f"{method} {path} failed: missing permission (HTTP 403)"
            )
        if response.status_code == 404:
            raise JiraNotFoundError(f"{method} {path}: not found (HTTP 404)")
        if not response.ok:
            detail = _sanitize_error_body(response)
            if mutating:
                raise JiraWriteError(
                    f"{method} {path} failed: HTTP {response.status_code}: {detail}"
                )
            raise JiraClientError(
                f"{method} {path} failed: HTTP {response.status_code}: {detail}"
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    # ------------------------------------------------------------------
    # API surface
    # ------------------------------------------------------------------

    def search_jql(self, jql, fields=None, max_results=100):
        """Run a JQL query. Returns list of issue dicts.

        Jira Cloud removed the legacy `POST /rest/api/3/search` endpoint
        (410 Gone). The replacement is `POST /rest/api/3/search/jql`, which
        paginates via `nextPageToken`.
        """
        issues = []
        remaining = max_results
        token = None
        pages = 0
        while remaining > 0 and pages < 50:
            pages += 1
            body = {
                "jql": jql,
                "fields": fields or ["*all"],
                "maxResults": min(remaining, 100),
            }
            if token:
                body["nextPageToken"] = token
            result = self._request("POST", "search/jql", json_body=body)
            if not result:
                break
            issues.extend(result.get("issues", []))
            token = result.get("nextPageToken")
            remaining = max_results - len(issues)
            if not token:
                break
            if not result.get("issues"):
                break  # defensive: never trust an endless server-driven loop
        return issues

    def get_issue(self, key, fields=None):
        query = ",".join(fields) if fields else None
        return self._request(
            "GET", f"issue/{key}", params={"fields": query} if query else None
        )

    def list_fields(self):
        """List every field visible to this client (GET /rest/api/3/field).

        Returns a flat list of field dicts (``id``, ``name``, ...). Used for
        runtime profile field name→id resolution; callers should memoize.
        """
        result = self._request("GET", "field")
        return result if isinstance(result, list) else []

    def find_users(self, query, max_results=20):
        """User search (GET /rest/api/3/user/search). Returns a list of user dicts."""
        result = self._request(
            "GET",
            "user/search",
            params={"query": query, "maxResults": int(max_results)},
        )
        return result if isinstance(result, list) else []

    def get_user(self, account_id):
        """Fetch a single user by accountId (GET /rest/api/3/user)."""
        return self._request("GET", "user", params={"accountId": account_id})

    def create_issue(self, fields):
        result = self._request(
            "POST", "issue", json_body={"fields": fields}, mutating=True
        )
        key = result.get("key") if isinstance(result, dict) else None
        if not key:
            raise JiraWriteError("POST issue succeeded but the response had no key")
        return key

    def update_issue(self, key, fields):
        self._request(
            "PUT", f"issue/{key}", json_body={"fields": fields}, mutating=True
        )

    def _resolve_transition_id(self, key, transition):
        """Resolve a transition name to its numeric id. Jira Cloud only accepts ids."""
        transitions = self.get_transitions(key)
        target = str(transition).strip().lower()
        for entry in transitions:
            if str(entry.get("name", "")).strip().lower() == target:
                return str(entry["id"])
        available = ", ".join(sorted(str(t.get("name", "")) for t in transitions))
        raise JiraClientError(
            f"No transition named {transition!r} on issue {key}. Available: {available or '(none)'}"
        )

    def transition_issue(self, key, transition_id):
        tid = str(transition_id)
        if not tid.isdigit():
            tid = self._resolve_transition_id(key, tid)
        body = {"transition": {"id": tid}}
        self._request("POST", f"issue/{key}/transitions", json_body=body, mutating=True)

    def get_transitions(self, key):
        result = self._request("GET", f"issue/{key}/transitions")
        return result.get("transitions", []) if result else []

    def add_label(self, key, label):
        self._request(
            "PUT",
            f"issue/{key}",
            json_body={"update": {"labels": [{"add": label}]}},
            mutating=True,
        )

    def close(self):
        self.session.close()


def client_from_env(env=None):
    """Build a JiraClient from environment variables.

    Required:
      BETELJIRA_JIRA_URL            e.g. https://redhat.atlassian.net

    Auth (one of):
      BETELJIRA_EMAIL + BETELJIRA_API_TOKEN   (Cloud basic auth)
      BETELJIRA_TOKEN                         (Data Center bearer PAT)
      BETELJIRA_OAUTH_CLIENT_ID + BETELJIRA_OAUTH_CLIENT_SECRET
        (+ optional BETELJIRA_OAUTH_CLOUD_ID; discovered from /tenant_info otherwise)

    Optional:
      BETELJIRA_JIRA_API_VERSION    '3' (default) or '2'
    """
    source = env if env is not None else os.environ
    url = source.get("BETELJIRA_JIRA_URL", "")
    if not url:
        raise JiraConfigurationError(
            "BETELJIRA_JIRA_URL is required (e.g. https://your-instance.atlassian.net)"
        )

    api_version = source.get("BETELJIRA_JIRA_API_VERSION", "3")
    if source.get("BETELJIRA_OAUTH_CLIENT_ID"):
        auth = {
            "mode": "oauth2_client_credentials",
            "client_id": source["BETELJIRA_OAUTH_CLIENT_ID"],
            "client_secret": source.get("BETELJIRA_OAUTH_CLIENT_SECRET", ""),
            "cloud_id": source.get("BETELJIRA_OAUTH_CLOUD_ID"),
        }
    elif source.get("BETELJIRA_EMAIL"):
        auth = {
            "mode": "basic_email_token",
            "email": source["BETELJIRA_EMAIL"],
            "api_token": source.get("BETELJIRA_API_TOKEN", ""),
        }
    elif source.get("BETELJIRA_TOKEN"):
        auth = {"mode": "bearer", "token": source["BETELJIRA_TOKEN"]}
    else:
        raise JiraConfigurationError(
            "Jira credentials required: set BETELJIRA_EMAIL+BETELJIRA_API_TOKEN (Cloud), "
            "BETELJIRA_TOKEN (DC PAT), or BETELJIRA_OAUTH_CLIENT_ID+BETELJIRA_OAUTH_CLIENT_SECRET (OAuth 2.0)"
        )
    return JiraClient(url, auth, api_version=api_version)


def jql_escape(value):
    """Escape a string for use inside a double-quoted JQL string literal."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"')
