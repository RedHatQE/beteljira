"""Fixture suite for collector/validate tests: collected on demand via tmp_path."""

DOCSTRING_MODULE = '''
"""Module docstring with defaults.

:casecomponent: my-component
:subsystemteam: my-team
:caseautomation: Automated
"""

import pytest


def test_with_docstring():
    """
    :id: 11111111-1111-4111-8111-111111111111
    :title: A test with docstrings
    :description:
        Verifies the documented behavior.
    :tags: Tier 1
    :steps:
        1. Do the first thing
        2. Do the second thing
    :expectedresults:
        1. The first thing works
        2. The second thing works
    """
    assert True


def test_without_docstring():
    assert True


@pytest.mark.parametrize("x,y,expected", [(1, 2, 3), (2, 3, 5)])
def test_parametrized(x, y, expected):
    """
    :id: 22222222-2222-4222-8222-222222222222
    :title: Parametrized addition
    :tags: Tier 2
    :steps:
        1. Add x and y
    :expectedresults:
        1. x + y == expected
    """
    assert x + y == expected


class TestInAClass:
    def test_method_in_class(self):
        """
        :id: 33333333-3333-4333-8333-333333333333
        :title: A class-based test
        :steps:
            1. Run the method
        :expectedresults:
            1. It works
        """
        assert True


MODULE_CONSTANT = "not a test"
'''

NO_DOCSTRING_MODULE = """
def test_no_docstring():
    assert True
"""

BAD_MODULE = '''
def test_bad():
    """
    :id: 44444444-4444-4444-8444-444444444444
    :title: Bad test
    """
    assert True
'''

DUPLICATE_ID_MODULE = '''
def test_one():
    """
    :id: dupdupdup-1111-4111-8111-111111111111
    :title: First with duplicate id
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True

def test_two():
    """
    :id: dupdupdup-1111-4111-8111-111111111111
    :title: Second with duplicate id
    :description: x
    :steps:
        1. step
    :expectedresults:
        1. result
    """
    assert True
'''
