# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve the ``--assignee`` value to a Jira accountId.

Used for Test Result attribution when a human manually triggers the upload
(e.g. a Jenkins job passing ``BUILD_USER_ID``). Read-only against Jira; the
resolution never raises — any failure means "leave the result unassigned".

Rules:

* Value containing ``@`` is treated as an emailAddress.
  Otherwise it is treated as an SSO login id and the candidate email is
  ``<id>@redhat.com``.
* A value that looks like an Atlassian accountId (``<digits>:<uuid>``) is
  looked up directly; if it exists it is used as-is.
* Otherwise Jira user search is queried with the candidate email and the
  results are filtered client-side to an *exact* emailAddress match
  (case-insensitive). Exactly one match → its accountId. Zero or more than
  one → unassigned (dual personal/alias accounts per person exist; guessing
  would mis-attribute).
* Non-human accounts (accountType other than ``atlassian``, e.g. bots or
  team/shared accounts) and inactive users are refused — results are left
  unassigned rather than assigned to a bot.
* Raw email addresses are never logged; only displayName and accountId are.
"""

import re
from dataclasses import dataclass

_ACCOUNT_ID_RE = re.compile(
    r"^\d{5,8}:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


@dataclass
class AssigneeResolution:
    """Outcome of an --assignee lookup. ``reason`` is set when unresolved."""

    account_id: str | None = None
    display_name: str | None = None
    reason: str = ""

    @property
    def resolved(self):
        return self.account_id is not None


def _unassigned(reason):
    return AssigneeResolution(account_id=None, display_name=None, reason=reason)


def _human(user):
    """True if the Jira user object looks like an active human (not a bot/app)."""
    account_type = str(user.get("accountType") or "").strip().lower()
    if account_type and account_type != "atlassian":
        return False
    return user.get("active", True) is not False


def _resolved(user):
    account_id = user.get("accountId")
    if not account_id:
        return _unassigned("matched Jira user has no accountId")
    return AssigneeResolution(
        account_id=account_id,
        display_name=user.get("displayName") or None,
        reason="",
    )


def candidate_email(value):
    value = value.strip()
    return value if "@" in value else f"{value}@redhat.com"


def resolve_assignee(client, value):
    """Resolve ``value`` to an AssigneeResolution. Never raises."""
    value = (value or "").strip()
    if not value:
        return _unassigned("empty --assignee value")
    try:
        if _ACCOUNT_ID_RE.match(value):
            try:
                user = client.get_user(account_id=value)
            except Exception as exc:  # noqa: BLE001 — lookup failure ⇒ unassigned
                return _unassigned(
                    f"accountId lookup failed ({exc.__class__.__name__})"
                )
            if not user:
                return _unassigned("accountId not found")
            if not _human(user):
                return _unassigned(
                    "accountId belongs to a non-human or inactive account"
                )
            return _resolved(user)

        email = candidate_email(value)
        users = client.find_users(email)
        matches = [
            u
            for u in users
            if str(u.get("emailAddress") or "").strip().lower() == email.lower()
        ]
        humans = [u for u in matches if _human(u)]
        if len(humans) == 1:
            return _resolved(humans[0])
        if len(humans) > 1:
            return _unassigned(
                f"{len(humans)} Jira accounts match exactly; leaving unassigned"
            )
        if matches:
            return _unassigned(
                "exact email match is a bot/shared or inactive account; leaving unassigned"
            )
        return _unassigned(
            "no exact emailAddress match in Jira user search; leaving unassigned"
        )
    except Exception as exc:  # noqa: BLE001 — lookup failure ⇒ unassigned
        return _unassigned(f"Jira lookup failed ({exc.__class__.__name__})")
