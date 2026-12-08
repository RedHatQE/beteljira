from beteljira.validate import validate_source
from tests.conftest import DOCSTRING_MODULE, DUPLICATE_ID_MODULE, NO_DOCSTRING_MODULE


def write_module(tmp_path, name, content):
    module_path = tmp_path / name
    module_path.write_text(content)
    return tmp_path


def test_valid_module_passes(tmp_path):
    write_module(tmp_path, "test_ok.py", DOCSTRING_MODULE)
    report = validate_source(str(tmp_path))
    # module has tests with no docstring — they violate defaults
    assert any("test_without_docstring" in str(v) for v in report.violations)


def test_missing_required_fields_flagged(tmp_path):
    write_module(
        tmp_path,
        "test_bad.py",
        '''
def test_bad():
    """
    :id: 44444444-4444-4444-8444-444444444444
    :title: Bad test
    """
    assert True
''',
    )
    # Default OSS profile requires only id and title — fixture has both, so clean
    report = validate_source(str(tmp_path))
    assert not report.violations

    # Sub-teams can opt into the full CCT field set with --require
    full = ("id", "title", "description", "steps", "expectedresults")
    report = validate_source(str(tmp_path), required_fields=full)
    messages = [v.message for v in report.violations]
    assert any("description" in m for m in messages)
    assert any("steps" in m for m in messages)
    assert any("expectedresults" in m for m in messages)


def test_duplicate_ids_flagged(tmp_path):
    write_module(tmp_path, "test_dup.py", DUPLICATE_ID_MODULE)
    report = validate_source(str(tmp_path))
    assert any("duplicate" in v.message.lower() for v in report.violations)


def test_no_docstring_module_flags_all_tests(tmp_path):
    write_module(tmp_path, "test_bare.py", NO_DOCSTRING_MODULE)
    report = validate_source(str(tmp_path))
    assert len(report.violations) > 0


def test_strict_flags_unknown_fields(tmp_path):
    write_module(
        tmp_path,
        "test_strict.py",
        '''
def test_extra():
    """
    :id: 55555555-5555-4555-8555-555555555555
    :title: Has unknown field
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    :nonsensefield: value
    """
    assert True
''',
    )
    report = validate_source(str(tmp_path), strict=True)
    assert any("unknown field" in v.message for v in report.violations)
