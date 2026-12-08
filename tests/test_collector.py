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
