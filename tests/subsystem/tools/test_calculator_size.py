"""The calculator refuses at once what would keep all of Row-Bot waiting (5.6)."""
from __future__ import annotations

import math
import subprocess
import sys

import pytest

from row_bot.tools.calculator_tool import _calculate

TOO_BIG = [
    "factorial(3000000) % 7",
    "factorial(1000000000)",
    "3999999 ** 3999999",
    "-3999999 ** 3999999",
    "pow(9, 1000000000)",
    "pow(7, factorial(20000), factorial(20001))",
    "comb(1000000000, 500000000)",
    "perm(1000000000)",
    "perm(1000000000, 900000000)",
    "round(5, -1000000000)",
    "'%2000000000d' % 5",
    "1 << 10000000000",
]


@pytest.mark.slow
def test_a_sum_that_would_take_long_is_refused_at_once():
    """In a process of its own: without the limits these would not come back, or take all memory."""
    code = ("import sys; from row_bot.tools.calculator_tool import _calculate\n"
            "for line in sys.argv[1:]: print(_calculate(line))")
    done = subprocess.run([sys.executable, "-c", code, *TOO_BIG], capture_output=True, text=True, timeout=60)
    answers = done.stdout.splitlines()
    assert len(answers) == len(TOO_BIG), done.stderr
    for asked, answer in zip(TOO_BIG, answers):
        assert "rror" in answer or "Invalid" in answer or "won't" in answer, (asked, answer[:200])


@pytest.mark.parametrize("expression, answer", [
    ("2 ** 10", "1024"),
    ("2 ** -1", "0.5"),
    ("2.5 ** 2", "6.25"),
    ("1 ** 999999999999", "1"),
    ("pow(2, 10)", "1024"),
    ("pow(3, 10**50, 7)", "4"),
    ("factorial(0)", "1"),
    ("factorial(20)", "2432902008176640000"),
    ("factorial(50000) % 50021", str(math.factorial(50000) % 50021)),
    ("comb(52, 5)", "2598960"),
    ("comb(1000000000, 2)", "499999999500000000"),
    ("comb(3, 5)", "0"),
    ("perm(5)", "120"),
    ("perm(5, 2)", "20"),
    ("round(2.567, 1)", "2.6"),
    ("round(1234, -2)", "1200"),
    ("round(2.5)", "2"),
    ("17 % 5", "2"),
    ("-7.5 % 2", "0.5"),
])
def test_ordinary_sums_come_out_as_before(expression, answer):
    assert _calculate(expression) == f"{expression} = {answer}"


@pytest.mark.parametrize("expression", ["factorial(200000) % 7", "3 ** 2000000 % 7", "pow(3, 2000000) % 7"])
def test_a_number_with_too_many_digits_says_so(expression):
    assert _calculate(expression) == "Math error: this number is too big to work out here"


def test_impossible_sums_still_say_why():
    assert "not defined for negative" in _calculate("factorial(-1)")
    assert _calculate("2.5 % 0") == "Error: division by zero"
