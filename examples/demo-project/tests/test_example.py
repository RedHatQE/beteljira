"""Exemple test module for the beteljira demo project.

These tests deliberately pass, fail, skip, and parametrize so the jUnit
output exercises every beteljira code path.
"""

import pytest


def test_addition_works():
    """
    :id: 11111111-1111-4111-8111-111111111111
    :title: Addition of integers works
    :description:
        Verifies that 2 + 2 equals 4.
    :tags: Tier 1
    :steps:
        1. Compute 2 + 2
    :expectedresults:
        1. The result is 4
    """
    assert 2 + 2 == 4


def test_subtraction_fails():
    """
    :id: 22222222-2222-4222-8222-222222222222
    :title: Subtraction mismatch is detected
    :description:
        Fails on purpose to demonstrate FAIL results.
    :tags: Tier 2
    :steps:
        1. Compute 2 - 2
    :expectedresults:
        1. The result is 5 (deliberately wrong expectation)
    """
    assert 2 - 2 == 5


@pytest.mark.skip(reason="demonstrates skipped tests produce no result")
def test_skip_this():
    """
    :id: 33333333-3333-4333-8333-333333333333
    :title: Skipped tests are excluded from results
    :description:
        This test is always skipped.
    :tags: Tier 1
    :steps:
        1. Skip this test
    :expectedresults:
        1. The test is skipped
    """


@pytest.mark.parametrize("x,y,expected", [(1, 1, 2), (2, 2, 4), (3, 3, 6)])
def test_parametrized_addition(x, y, expected):
    """
    :id: 44444444-4444-4444-8444-444444444444
    :title: Parametrized addition works
    :description:
        Verifies addition for several inputs.
    :tags: Tier 1
    :steps:
        1. Compute x + y for the given parameters
    :expectedresults:
        1. x + y equals expected
    """
    assert x + y == expected
