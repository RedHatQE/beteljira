import xml.etree.ElementTree as ET

from beteljira.collector import collect_tests, flatten_tests
from beteljira.junit import correlate, parse_junit


def write_module(tmp_path, name, content):
    module_path = tmp_path / name
    module_path.write_text(content)
    return tmp_path


MODULE = '''
def test_alpha():
    """
    :id: aaaaaaaa-1111-4111-8111-111111111111
    :title: Alpha test
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True


def test_beta():
    """
    :id: bbbbbbbb-2222-4222-8222-222222222222
    :title: Beta test
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
'''


def make_junit(tmp_path, cases):
    root = ET.Element("testsuite", name="suite")
    for classname, name, status in cases:
        tc = ET.SubElement(root, "testcase", classname=classname, name=name)
        if status != "passed":
            ET.SubElement(tc, status, message=f"{status} message")
    path = tmp_path / "junit.xml"
    ET.ElementTree(root).write(path)
    return str(path)


def test_parse_junit_statuses(tmp_path):
    module_path = tmp_path / "test_mod.py"
    module_path.write_text(MODULE)
    junit = make_junit(
        tmp_path,
        [
            ("tests.test_mod", "test_alpha", "passed"),
            ("tests.test_mod", "test_beta", "failure"),
        ],
    )
    outcomes = parse_junit(junit)
    assert [o.status for o in outcomes] == ["passed", "failure"]


def test_parse_junit_with_parametrize_ids(tmp_path):
    junit = make_junit(
        tmp_path,
        [
            ("tests.test_mod", "test_alpha[a-1-2]", "passed"),
            ("tests.test_mod", "test_alpha[b-2-4]", "failure"),
        ],
    )
    outcomes = parse_junit(junit)
    assert outcomes[0].base_id == "tests.test_mod.test_alpha"
    assert outcomes[0].parameters == "a-1-2"
    assert outcomes[1].parameters == "b-2-4"


def test_correlate_matches_by_junit_id(tmp_path):
    write_module(tmp_path, "test_mod.py", MODULE)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    junit = make_junit(
        tmp_path,
        [
            (
                f"{tests[0].module.replace('/', '.').removesuffix('.py')}",
                tests[0].name,
                "passed",
            ),
            ("tests.nonexistent", "test_nowhere", "failure"),
        ],
    )
    outcomes = parse_junit(junit)
    matched, unmatched = correlate(outcomes, tests)
    assert len(matched) == 1
    assert len(unmatched) == 1
    assert unmatched[0].base_id == "tests.nonexistent.test_nowhere"


def test_correlate_parametrized(tmp_path):
    write_module(tmp_path, "test_mod.py", MODULE)
    collected = collect_tests(str(tmp_path))
    tests = flatten_tests(collected)
    module_prefix = tests[0].module.replace("/", ".").removesuffix(".py")
    junit = make_junit(
        tmp_path,
        [
            (module_prefix, f"{tests[0].name}[a-1-2]", "passed"),
            (module_prefix, f"{tests[1].name}[b-2-4]", "failure"),
        ],
    )
    outcomes = parse_junit(junit)
    matched, unmatched = correlate(outcomes, tests)
    assert len(matched) == 2
    assert len(unmatched) == 0
