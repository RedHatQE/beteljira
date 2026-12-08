from click.testing import CliRunner

from beteljira.cli import main


def test_version():
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "beteljira" in result.output


def test_validate_command_runs(tmp_path):
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: 66666666-6666-4666-8666-666666666666
    :title: Sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')
    runner = CliRunner()
    result = runner.invoke(main, ["validate", str(tmp_path)])
    assert result.exit_code == 0
    assert result.output == ""


def test_validate_command_flags_missing(tmp_path):
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: 77777777-7777-4777-8777-777777777777
    """
    assert True
''')
    runner = CliRunner()
    result = runner.invoke(main, ["validate", str(tmp_path)])
    assert result.exit_code == 1
    assert ":title:" in result.output


def test_test_case_dry_run_json(tmp_path):
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: 88888888-8888-4888-8888-888888888888
    :title: Dry-run sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')
    runner = CliRunner()
    result = runner.invoke(
        main, ["test-case", "create", str(tmp_path), "--format", "json"]
    )
    assert result.exit_code == 0
    import json

    payloads = json.loads(result.output)
    assert payloads
    assert payloads[0]["summary"] == "Dry-run sample"
    assert payloads[0]["issuetype"] == {"name": "Task"}


def test_test_case_rheltest_profile(tmp_path):
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: 99999999-9999-4999-8999-999999999999
    :title: RHELTEST dry-run sample
    :description: x
    :tags: Tier 2
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "test-case",
            "create",
            str(tmp_path),
            "--profile",
            "rheltest",
            "--format",
            "json",
        ],
    )
    assert result.exit_code == 0
    import json

    payloads = json.loads(result.output)
    assert payloads
    payload = payloads[0]
    assert payload["issuetype"] == {"name": "Test Case"}
    assert payload["customfield_11499"] == {"value": "2"}
    assert "customfield_11498" in payload


def test_test_run_dry_run(tmp_path):
    import xml.etree.ElementTree as ET

    test_module = tmp_path / "test_sample.py"
    test_module.write_text('''
def test_sample():
    """
    :id: aaaaaaaa-2222-4222-8222-aaaaaaaaaaaa
    :title: Run dry-run sample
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

    runner = CliRunner()
    result = runner.invoke(
        main, ["test-run", str(suite), str(tmp_path), "--profile", "rheltest"]
    )
    assert result.exit_code == 0
    assert "DRY-RUN" in result.output
    assert "test_sample" in result.output


def test_test_run_skips_skipped(tmp_path):
    import xml.etree.ElementTree as ET

    test_module = tmp_path / "test_sample.py"
    test_module.write_text('''
def test_skipped():
    """
    :id: bbbbbbbb-3333-4333-8333-bbbbbbbbbbbb
    :title: Skipped sample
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
    tc = ET.SubElement(
        root, "testcase", classname=classname, name="test_skipped", time="0.0"
    )
    ET.SubElement(tc, "skipped", message="reason")
    ET.ElementTree(root).write(suite)

    runner = CliRunner()
    result = runner.invoke(
        main, ["test-run", str(suite), str(tmp_path), "--profile", "rheltest"]
    )
    assert result.exit_code == 0
    assert "SKIP" in result.output


def test_dry_run_never_calls_client(monkeypatch, tmp_path):
    """A dry-run must not touch Jira even if credentials are present."""
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: cccccccc-4444-4444-8444-cccccccccccc
    :title: Sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')
    called = []
    monkeypatch.setattr(
        "beteljira.cli._client_or_die",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("client called during dry-run")
        ),
    )
    runner = CliRunner()
    result = runner.invoke(main, ["test-case", "create", str(tmp_path)])
    assert result.exit_code == 0
    assert called == []


def test_test_case_json_output_valid_json(tmp_path):
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: dddddddd-5555-4555-8555-dddddddddddd
    :title: JSON sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')
    runner = CliRunner()
    result = runner.invoke(
        main, ["test-case", "create", str(tmp_path), "--format", "json"]
    )
    import json

    payloads = json.loads(result.output)
    assert isinstance(payloads, list) and payloads


def test_test_case_json_mode_exits_nonzero_on_failure(monkeypatch, tmp_path):
    """A failing upsert under --execute --format json must exit 1."""
    (tmp_path / "test_sample.py").write_text('''
def test_sample():
    """
    :id: eeeeeeee-6666-4666-8666-eeeeeeeeeeee
    :title: Sample
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''')

    class FailingReport:
        created = []
        updated = []
        skipped = []
        failed = [("x", "boom")]
        dry_run = False

        @property
        def ok(self):
            return False

    monkeypatch.setattr("beteljira.cli.upsert_cases", lambda *a, **k: FailingReport())
    monkeypatch.setattr("beteljira.cli._client_or_die", lambda *a, **k: object())

    runner = CliRunner()
    result = runner.invoke(
        main, ["test-case", "create", str(tmp_path), "--format", "json", "--execute"]
    )
    assert result.exit_code == 1
