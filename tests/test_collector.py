from beteljira.collector import collect_tests, flatten_tests
from tests.conftest import DOCSTRING_MODULE, NO_DOCSTRING_MODULE


def write_module(tmp_path, name, content):
    module_path = tmp_path / name
    module_path.write_text(content)
    return tmp_path


def test_collect_tests_finds_all(tmp_path):
    write_module(tmp_path, "test_sample.py", DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    names = {test.name for test in tests}
    assert "test_with_docstring" in names
    assert "test_without_docstring" in names
    assert "test_parametrized" in names
    assert "test_method_in_class" in names


def test_collected_fields_merge_module_and_function(tmp_path):
    write_module(tmp_path, "test_sample.py", DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = {test.name: test for test in flatten_tests(collected)}

    function_test = tests["test_with_docstring"]
    assert (
        function_test.fields["casecomponent"] == "my-component"
    )  # from module docstring
    assert function_test.fields["id"] == "11111111-1111-4111-8111-111111111111"
    assert function_test.fields["steps"] == [
        "Do the first thing",
        "Do the second thing",
    ]
    assert function_test.parent_class is None

    method_test = tests["test_method_in_class"]
    assert method_test.parent_class == "TestInAClass"
    assert method_test.fields["id"] == "33333333-3333-4333-8333-333333333333"


def test_test_without_docstring_is_collected_with_defaults(tmp_path):
    write_module(tmp_path, "test_sample.py", DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = {test.name: test for test in flatten_tests(collected)}

    bare = tests["test_without_docstring"]
    assert bare.fields["id"].endswith("test_without_docstring")
    assert "title" not in bare.fields  # not invented


def test_parametrized_id_strips_brackets(tmp_path):
    write_module(tmp_path, "test_sample.py", DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = {test.name: test for test in flatten_tests(collected)}

    parametrized = tests["test_parametrized"]
    assert "test_parametrized" in parametrized.junit_id


def test_module_without_docstring_collects(tmp_path):
    write_module(tmp_path, "test_sample.py", NO_DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    assert [test.name for test in tests] == ["test_no_docstring"]


def test_junit_id_uses_forward_slashes(tmp_path):
    write_module(tmp_path, "test_sample.py", DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    # In the temp dir the path is absolute; the junit_id must have no backslashes
    for test in tests:
        assert "\\" not in test.junit_id


def test_async_test_functions_are_collected(tmp_path):
    write_module(
        tmp_path,
        "test_async.py",
        '''
async def test_async():
    """
    :id: aaaaaaaa-4444-4444-8444-aaaaaaaaaaaa
    :title: Async test
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''',
    )
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    assert [test.name for test in tests] == ["test_async"]


def test_syntax_error_file_does_not_abort(tmp_path):
    write_module(tmp_path, "test_ok.py", DOCSTRING_MODULE)
    (tmp_path / "test_broken.py").write_text("def test_broken(:\n    pass\n")
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    names = {test.name for test in tests}
    assert "test_with_docstring" in names  # good files still collected


def test_default_ignore_dirs_not_traversed(tmp_path):
    venv = tmp_path / ".venv" / "lib"
    venv.mkdir(parents=True)
    (venv / "test_phantom.py").write_text(DOCSTRING_MODULE)
    write_module(tmp_path, "test_real.py", DOCSTRING_MODULE)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    assert all(".venv" not in test.module for test in tests)


def test_multiline_title_does_not_bleed_newlines(tmp_path):
    write_module(
        tmp_path,
        "test_sample.py",
        '''
def test_multiline():
    """
    :id: eeeeeeee-6666-4666-8666-eeeeeeeeeeee
    :title: Verify thing
        across two lines
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
''',
    )
    collected = collect_tests(str(tmp_path))
    test = flatten_tests(collected)[0]
    assert "\n" not in test.fields["title"]
    assert test.fields["title"] == "Verify thing across two lines"
