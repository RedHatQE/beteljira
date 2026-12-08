# Security Policy

## Reporting a Vulnerability

Do **not** open a public issue for security reports.

Report vulnerabilities to the Red Hat CSI Client Tools team via
`csi-client-tools-bugs@redhat.com` (or your Red Hat contact). Please include:

- A description of the issue and its impact
- Steps to reproduce, or a minimal reproducer
- Affected versions (if known)

We will acknowledge within 3 business days and provide a fix timeline.

## Scope

- Credential handling (OAuth client secrets, API tokens, Kerberos/tickets)
- TLS verification behavior
- JQL construction (injection into Jira query strings)
- Anything that could leak data from one Jira instance to another

Out of scope: issues in third-party dependencies (report to their projects)
and issues in Jira itself.
