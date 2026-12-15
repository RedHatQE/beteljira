"""Tests for --report (self-contained HTML/Markdown run reports)."""

import xml.etree.ElementTree as ET

import pytest
from click.testing import CliRunner

from beteljira import __version__
from beteljira.cli import main
from beteljira.profile import load_builtin_profile
from beteljira.report import (
    ReportFormatError,
    ReportHeader,
    ReportRow,
    leading_issue_key,
    render_html,
    render_markdown,
    report_format_for,
    utcnow_iso,
    write_report,
)
from beteljira.testcases import upsert_cases
from tests.test_upsert import FakeJira, collect_all

MODULE = '''
def test_report_sample():
    """
    :id: aaaaaaaa-6666-4666-8666-aaaaaaaaaaaa
    :title: Report sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
'''


def _module(tmp_path, content=MODULE):
    test_module = tmp_path / "test_sample.py"
    test_module.write_text(content)
    return test_module


def _junit(tmp_path, test_module, name="test_report_sample"):
    suite = tmp_path / "junit.xml"
    root = ET.Element("testsuite", name="suite")
    classname = str(test_module).replace("/", ".").removesuffix(".py")
    ET.SubElement(root, "testcase", classname=classname, name=name, time="0.001")
    ET.ElementTree(root).write(suite)
    return suite


def _header(mode="DRY-RUN"):
    return ReportHeader(
        tool_version=__version__,
        project="RHELTEST",
        mode=mode,
        timestamp=utcnow_iso(),
        compose="RHEL-10.4-20261125.1",
        cycle="CTC1",
        arch="x86_64",
        git_ref="deadbeef1234",
    )


def _sample_rows():
    return [
        ReportRow(
            item="RHELTEST-100",
            action="created",
            result="RHELTEST-200",
            fix_version="rhel-10.4",
            arch="x86_64",
            assignee="Jane Doe",
            compose="RHEL-10.4-20261125.1",
        ),
        ReportRow(
            item="RHELTEST-101",
            action="created",
            result="RHELTEST-201",
            fix_version="rhel-10.4",
            arch="x86_64",
            assignee="Jane Doe",
            compose="RHEL-10.4-20261125.1",
        ),
        ReportRow(
            item="RHELTEST-102",
            action="updated",
            result="RHELTEST-202",
            fix_version="rhel-10.4",
            arch="x86_64",
            compose="RHEL-10.4-20261125.1",
        ),
        ReportRow(
            item="RHELTEST-103",
            action="failed",
            fix_version="rhel-9.4",
            arch="aarch64",
            compose="RHEL-9.4-20261125.1",
            detail="boom",
        ),
    ]


# ------------------------------------------------------------- unit: format


def test_report_format_for_html_and_md():
    assert report_format_for("x/report.html") == "html"
    assert report_format_for("x/report.md") == "markdown"
    assert report_format_for("x/REPORT.HTML") == "html"


def test_report_format_for_missing_extension():
    with pytest.raises(ReportFormatError) as excinfo:
        report_format_for("no-extension")
    assert ".html" in str(excinfo.value)


def test_report_format_for_unknown_extension():
    with pytest.raises(ReportFormatError) as excinfo:
        report_format_for("report.txt")
    assert ".html" in str(excinfo.value)


def test_leading_issue_key():
    assert leading_issue_key("RHELTEST-123: no fields differ") == "RHELTEST-123"
    assert leading_issue_key("abc") == ""
    assert leading_issue_key("") == ""
    assert leading_issue_key(None) == ""


# ---------------------------------------------------- unit: html/md render


def test_html_escapes_interpolated_values():
    rows = [
        ReportRow(
            item='<script>alert("x")</script>',
            action="failed",
            detail='a & b <i> "c"',
            fix_version="rhel-10.4<b>",
            assignee="<img src=x onerror=alert(1)>",
        )
    ]
    out = render_html(_header(), rows)
    assert "<script>alert" not in out
    assert "&lt;script&gt;" in out
    assert "a &amp; b &lt;i&gt; &quot;c&quot;" in out
    assert "rhel-10.4&lt;b&gt;" in out
    assert "&lt;img src=x" in out


def test_html_escapes_header_values():
    header = _header()
    header.project = "<b>RHELTEST</b>"
    out = render_html(header, [])
    assert "<b>RHELTEST</b>" not in out
    assert "&lt;b&gt;RHELTEST&lt;/b&gt;" in out


def test_markdown_escapes_pipes_and_newlines():
    rows = [ReportRow(item="K-1", action="skipped", detail="a | b\nc")]
    out = render_markdown(_header(), rows)
    assert "a \\| b c" in out
    assert "a | b\nc" not in out


def test_html_counts_by_action_and_fix_version():
    out = render_html(_header(), _sample_rows())
    assert "<li>created: 2</li>" in out
    assert "<li>updated: 1</li>" in out
    assert "<li>failed: 1</li>" in out
    assert "<li>rhel-10.4: 3</li>" in out
    assert "<li>rhel-9.4: 1</li>" in out
    assert "Totals by action" in out
    assert "Totals by fixVersion" in out


def test_markdown_counts_by_action_and_fix_version():
    out = render_markdown(_header(), _sample_rows())
    assert "- created: 2" in out
    assert "- updated: 1" in out
    assert "- failed: 1" in out
    assert "- rhel-10.4: 3" in out
    assert "- rhel-9.4: 1" in out
    assert "# beteljira report" in out
    assert "| Case | Action | Result |" in out


def test_html_and_md_empty_rows():
    for rendered in (render_html(_header(), []), render_markdown(_header(), [])):
        assert "(no items)" in rendered


def test_fix_version_summary_omitted_when_no_fix_versions():
    rows = [ReportRow(item="K-1", action="created")]
    for rendered in (render_html(_header(), rows), render_markdown(_header(), rows)):
        assert "Totals by fixVersion" not in rendered


def test_dry_run_banner_labeling():
    html_out = render_html(_header("DRY-RUN"), [])
    assert "DRY-RUN — no changes made to Jira" in html_out
    assert "banner-dry-run" in html_out
    md_out = render_markdown(_header("DRY-RUN"), [])
    assert "DRY-RUN" in md_out


def test_execute_banner_labeling():
    html_out = render_html(_header("EXECUTE"), [])
    assert "EXECUTE — changes were written to Jira" in html_out
    assert "banner-execute" in html_out
    md_out = render_markdown(_header("EXECUTE"), [])
    assert "EXECUTE" in md_out


def test_header_carries_version_and_git_ref():
    for rendered in (render_html(_header(), []), render_markdown(_header(), [])):
        assert __version__ in rendered
        assert "deadbeef1234" in rendered
        assert "RHELTEST" in rendered


def test_write_report_atomic_and_no_tmp_left(tmp_path):
    target = tmp_path / "report.html"
    write_report(target, _header(), _sample_rows())
    assert target.exists()
    leftovers = list(tmp_path.glob(".beteljira-report-*"))
    assert leftovers == []


def test_write_report_missing_parent_raises(tmp_path):
    with pytest.raises(OSError):
        write_report(tmp_path / "absent-dir" / "report.html", _header(), [])


# ---------------------------------------------------------- CLI end-to-end


def test_test_run_report_html_dry_run(tmp_path):
    test_module = _module(tmp_path)
    suite = _junit(tmp_path, test_module)
    target = tmp_path / "report.html"
    result = CliRunner().invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "rheltest",
            "--report",
            str(target),
        ],
    )
    assert result.exit_code == 0
    out = target.read_text()
    assert "DRY-RUN — no changes made to Jira" in out
    assert __version__ in out
    assert ">created<" in out or "created</td>" in out
    assert "Totals by action" in out


def test_test_run_report_markdown(tmp_path):
    test_module = _module(tmp_path)
    suite = _junit(tmp_path, test_module)
    target = tmp_path / "report.md"
    result = CliRunner().invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "rheltest",
            "--report",
            str(target),
        ],
    )
    assert result.exit_code == 0
    out = target.read_text()
    assert "# beteljira report" in out
    assert "| Case | Action | Result |" in out
    assert "- created: 1" in out


def test_test_run_report_bad_extension_is_usage_error(tmp_path):
    test_module = _module(tmp_path)
    suite = _junit(tmp_path, test_module)
    target = tmp_path / "report.txt"
    result = CliRunner().invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "rheltest",
            "--report",
            str(target),
        ],
    )
    assert result.exit_code != 0
    assert ".html" in result.output
    assert not target.exists()


def test_test_case_report_missing_extension_is_usage_error(tmp_path):
    _module(tmp_path)
    result = CliRunner().invoke(
        main, ["test-case", str(tmp_path), "--report", "no-extension"]
    )
    assert result.exit_code != 0
    assert ".html" in result.output


def test_test_run_report_write_failure_warns_not_fails(tmp_path):
    test_module = _module(tmp_path)
    suite = _junit(tmp_path, test_module)
    target = tmp_path / "absent-dir" / "report.html"
    result = CliRunner().invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "rheltest",
            "--report",
            str(target),
        ],
    )
    assert result.exit_code == 0
    assert "WARN could not write report" in result.output


def test_test_case_report_write_failure_warns_not_fails(tmp_path):
    _module(tmp_path)
    target = tmp_path / "absent-dir" / "report.md"
    result = CliRunner().invoke(
        main, ["test-case", str(tmp_path), "--report", str(target)]
    )
    assert result.exit_code == 0
    assert "WARN could not write report" in result.output


def test_test_case_report_html_offline_estimate(tmp_path):
    _module(tmp_path)
    target = tmp_path / "report.html"
    result = CliRunner().invoke(
        main, ["test-case", str(tmp_path), "--report", str(target)]
    )
    assert result.exit_code == 0
    out = target.read_text()
    assert "DRY-RUN — no changes made to Jira" in out
    assert "created</td>" in out
    # Offline estimate mode never reports an EXECUTE banner.
    assert "changes were written to Jira" not in out


def test_test_case_report_not_written_without_flag(tmp_path):
    _module(tmp_path)
    result = CliRunner().invoke(main, ["test-case", str(tmp_path)])
    assert result.exit_code == 0
    assert list(tmp_path.glob("*.html")) == []


def test_test_run_report_execute_mode_end_to_end(tmp_path, monkeypatch):
    tests = collect_all(tmp_path, MODULE)
    profile = load_builtin_profile("rheltest")
    profile.project = "RHELTEST"
    client = FakeJira()
    upsert_cases(client, tests, profile, dry_run=False)
    case_key = client.created_keys[0]

    test_module = tmp_path / "test_sample.py"
    suite = _junit(tmp_path, test_module)
    target = tmp_path / "report.html"
    monkeypatch.setattr("beteljira.jiraclient.client_from_env", lambda env: client)
    result = CliRunner().invoke(
        main,
        [
            "test-run",
            str(suite),
            str(tmp_path),
            "--profile",
            "rheltest",
            "--execute",
            "--jira-url",
            "https://fake",
            "--report",
            str(target),
        ],
    )
    assert result.exit_code == 0
    out = target.read_text()
    assert "EXECUTE — changes were written to Jira" in out
    assert case_key in out
    assert "created</td>" in out
    # The created result key shows up in the Result column.
    result_keys = [k for k in client.created_keys if k != case_key]
    assert result_keys
    assert result_keys[0] in out
