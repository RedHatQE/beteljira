# SPDX-License-Identifier: GPL-3.0-or-later
"""Best-attempt source URLs for the Test Case "URL" field.

Computes a git-forge blob+line link to the test's source at upload time.
This is deliberately a *best attempt*: the link is pinned to the commit
detected when beteljira runs, and successive uploads refresh the field
with the best link available at that time.

Repo detection
--------------
The tests are expected to run from a checkout of the upstream repo (e.g.
``TEST_DIR=./integration-tests`` from the repo root). Detection shells out
to git rooted at the path given to the collector:

* ``git -C <path> remote get-url origin`` — the origin remote
* ``git -C <path> rev-parse --show-toplevel`` — the repo root (used to make
  the module path repo-root-relative)
* ``git -C <path> rev-parse HEAD`` — the commit SHA used as ``{ref}``
* ``git -C <path> rev-parse --abbrev-ref HEAD`` — the branch, used as
  ``{branch}`` and as a fallback for ``{ref}`` when the SHA is unavailable

Remote normalization
--------------------
SSH/scp-like remotes are rewritten to HTTPS and any trailing ``.git`` or
``/`` is stripped::

    git@github.com:org/repo.git          -> https://github.com/org/repo
    ssh://git@gitlab.cee.redhat.com/org/repo.git
                                         -> https://gitlab.cee.redhat.com/org/repo
    https://github.com/org/repo/         -> https://github.com/org/repo

Host handling
-------------
* ``github.com`` → ``{remote}/blob/{ref}/{path}#L{lineno}``
* ``gitlab.*``   → ``{remote}/-/blob/{ref}/{path}#L{lineno}``
* anything else  → the GitHub shape, plus a note (surfaced by the CLI)

If detection fails entirely (not a git checkout, no origin, no git binary),
the caller gets ``None`` and decides: in auto mode the field is omitted
rather than written with a broken value.
"""

import os
import re
import subprocess

from beteljira.fields import render_template

_GIT_TIMEOUT = 10.0


def _git(path, *args):
    """Run ``git -C path <args>``; return stripped stdout or None on any failure."""
    try:
        result = subprocess.run(
            ["git", "-C", path, *args],
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    out = result.stdout.strip()
    return out or None


def normalize_remote(url):
    """Normalize a git remote URL to a browsable HTTPS base (no trailing .git/)."""
    url = (url or "").strip()
    if not url:
        return ""
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[: -len(".git")]

    # scp-like syntax: [user@]host:path (e.g. git@github.com:org/repo)
    scp = re.match(r"^(?:([^/@:]+)@)?([^/:@]+):(.+)$", url)
    if scp and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        host, path = scp.group(2), scp.group(3)
        return f"https://{host}/{path.lstrip('/')}"

    for scheme in ("ssh://", "git://", "git+ssh://"):
        if url.startswith(scheme):
            rest = url[len(scheme) :]
            # strip userinfo if present
            if "@" in rest.split("/", 1)[0]:
                rest = rest.split("@", 1)[1]
            # strip explicit port if present (keep host); port is not usable in https browse URLs
            host, sep, path = rest.partition("/")
            host = host.split(":", 1)[0]
            return f"https://{host}/{path}" if sep else f"https://{host}"

    if url.startswith(("http://", "https://")):
        return url
    return url


def host_kind(remote):
    """Classify the forge host: 'github', 'gitlab', or 'unknown'."""
    match = re.match(r"^[a-z]+://([^/]+)", (remote or "").lower())
    host = match.group(1).split(":", 1)[0] if match else ""
    if host == "github.com":
        return "github"
    if host == "gitlab.com" or host.startswith("gitlab.") or ".gitlab." in host:
        return "gitlab"
    return "unknown"


def default_template(kind):
    if kind == "gitlab":
        return "{remote}/-/blob/{ref}/{path}#L{lineno}"
    # github.com and unknown hosts share the blob/{ref}/{path} shape
    return "{remote}/blob/{ref}/{path}#L{lineno}"


class RepoInfo:
    """Detected upstream repo coordinates (normalized)."""

    def __init__(self, remote, ref, branch, toplevel, kind):
        self.remote = remote
        self.ref = ref
        self.branch = branch
        self.toplevel = toplevel
        self.kind = kind

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"RepoInfo(remote={self.remote!r}, ref={self.ref!r}, branch={self.branch!r})"


def detect_repo(path):
    """Detect the repo containing ``path``. Returns RepoInfo or None."""
    root = path if os.path.isdir(path) else os.path.dirname(path) or "."
    remote_raw = _git(root, "remote", "get-url", "origin")
    if not remote_raw:
        return None
    remote = normalize_remote(remote_raw)
    if not remote:
        return None
    toplevel = _git(root, "rev-parse", "--show-toplevel") or os.path.abspath(root)
    sha = _git(root, "rev-parse", "HEAD")
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD") or ""
    if branch == "HEAD":  # detached HEAD — not a usable ref name
        branch = ""
    ref = sha or branch
    if not ref:
        return None
    return RepoInfo(remote, ref, branch, os.path.normpath(toplevel), host_kind(remote))


def repo_relpath(module, repo):
    """Repo-root-relative, forward-slash module path (normpath'd)."""
    if repo is None:
        return os.path.normpath(module).replace(os.sep, "/")
    try:
        absolute = os.path.abspath(module)
        rel = os.path.relpath(absolute, repo.toplevel)
    except ValueError:
        rel = module
    if rel.startswith(".."):
        rel = module
    return os.path.normpath(rel).replace(os.sep, "/")


def git_context(test, repo):
    """Template context additions for the URL template."""
    context = dict(getattr(test, "fields", {}) or {})
    context["path"] = repo_relpath(test.module, repo)
    context["lineno"] = str(test.lineno)
    context["id"] = str(context.get("id", ""))
    context["remote"] = repo.remote if repo else ""
    context["ref"] = repo.ref if repo else ""
    context["branch"] = repo.branch if repo else ""
    return context


def compute_source_url(test, profile, *, automation_script_format=None, repo=None):
    """Compute the source URL for one collected test.

    Precedence: explicit ``automation_script_format`` (CLI override) >
    profile ``case_automation_url_template`` (if set) > auto-detection from
    the test's git repository.

    Returns ``(url, note)``. ``url`` is None when no trustworthy value can
    be produced (auto mode with no detected repo) — callers omit the field
    rather than write a broken link. ``note`` carries a human-readable
    remark (e.g. unknown forge host) or None.
    """
    if not getattr(profile, "case_automation_url_field", ""):
        return None, None
    if repo is None:
        module_root = os.path.dirname(test.module) or "."
        repo = detect_repo(module_root)
    note = None
    if automation_script_format:
        template = automation_script_format
        if repo is None and re.search(r"\{(remote|ref|branch)\}", template):
            note = "git detection failed; {remote}/{ref}/{branch} render empty"
    elif getattr(profile, "case_automation_url_template", ""):
        template = profile.case_automation_url_template
        if repo is None and re.search(r"\{(remote|ref|branch)\}", template):
            note = "git detection failed; {remote}/{ref}/{branch} render empty"
    else:
        if repo is None:
            return None, (
                f"no git repo detected for {test.module!r}; "
                "automation URL field left unset"
            )
        template = default_template(repo.kind)
        if repo.kind == "unknown":
            note = (
                f"unknown forge host in {repo.remote!r}; "
                "using github-style /blob/{ref}/{path}#L{lineno}"
            )
    context = git_context(test, repo)
    return render_template(template, context), note
