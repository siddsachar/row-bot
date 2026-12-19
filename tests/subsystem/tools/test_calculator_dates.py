from __future__ import annotations

import pytest

from row_bot.tools.calculator_tool import CalculatorTool


pytestmark = pytest.mark.subsystem


def calculate(expression: str, **kwargs: str) -> str:
    (tool,) = CalculatorTool().as_langchain_tools()
    return tool.invoke({"expression": expression, **kwargs})


@pytest.mark.parametrize(
    ("expression", "answer"),
    [
        ("weekday('2026-10-18')", "Sunday"),
        ("days_between('2026-10-07', '2026-12-25')", "79"),
        ("add_days('2026-10-07', 10)", "2026-10-17 (Saturday)"),
        ("add_months('2026-01-31', 1)", "2026-02-28 (Saturday)"),
        ("add_months('2026-11-15', 3)", "2027-02-15 (Monday)"),
        ("hours_between('2026-10-07T09:00', '2026-10-08T17:30')", "32.5"),
        ("add_hours('2026-10-07T22:00', 3)", "2026-10-08 01:00 (Thursday)"),
        ("date('2026-12-25') - date('2026-10-07')", "79 days"),
        ("date(2026, 2, 29 - 1)", "2026-02-28 (Saturday)"),
        ("2 ** 10", "1024"),
    ],
)
def test_dates_weekdays_and_durations_need_no_shell(expression: str, answer: str) -> None:
    assert calculate(expression) == f"{expression} = {answer}"


def test_text_length_counts_the_text_as_given() -> None:
    post = 'Four-day week: "it works" — 32 hours, same pay. It\'s here.'

    assert calculate("len(text)", text=post) == f"len(text) = {len(post)}"
    assert calculate("280 - len(text)", text=post) == f"280 - len(text) = {280 - len(post)}"


def test_an_unreadable_date_says_what_it_expected() -> None:
    assert "expected a date like 2026-10-18" in calculate("weekday('next Tuesday')")


# Up to 5.5.1 a list was refused: "Sorry, List is not available in this evaluator".
@pytest.mark.parametrize(
    ("expression", "answer"),
    [
        ("sum([1.5, 2, 3])", "6.5"),
        ("sum((1.5, 2, 3))", "6.5"),
        ("sum(1, 2, 3)", "6"),
        ("sum([0.1, 0.1, 0.1])", "0.3"),
        ("sum([19.99, 5.01, 0.1, 0.2])", "25.3"),
        ("sum([100, 50], 25)", "175"),
        ("sum([10 ** 20, 1])", "100000000000000000001"),
        ("max([3, 9.5, 4])", "9.5"),
        ("min([3, 9.5, 4])", "3"),
        ("max(['2026-01-31', '2026-11-15'])", "2026-11-15"),
        ("len([4, 5, 6])", "3"),
        ("round(sum([10.1, 20.2]) * 1.2, 2)", "36.36"),
        ("sum([5] * 12)", "60"),
        ("[1.5, 2.0]", "[1.5, 2]"),
    ],
)
def test_a_list_of_amounts_is_added_up_and_compared(expression: str, answer: str) -> None:
    assert calculate(expression) == f"{expression} = {answer}"


@pytest.mark.parametrize("expression", ["x = 5; x * 2", "5 * 2; 7 * 3", "5 * 2\n7 * 3", "x = 5", "x += 5", ""])
def test_anything_but_one_expression_is_refused_not_answered_by_its_first_part(expression: str) -> None:
    assert calculate(expression) == (
        "Invalid expression: nothing was calculated. Send one expression, with no assignments")


@pytest.mark.parametrize("expression", ["sum([q * p for q, p in [(2, 9.5), (3, 4)]])", "max(n * 2 for n in (1, 2))"])
def test_a_loop_over_rows_is_told_to_write_the_list_out(expression: str) -> None:
    reply = calculate(expression)

    assert reply.startswith("Invalid expression: nothing was calculated.") and "write the list out" in reply


def test_one_expression_may_run_over_several_lines() -> None:
    assert calculate("sum([\n  1.5,\n  2,\n])").endswith("= 3.5")


@pytest.mark.parametrize(
    "expression",
    [
        "[n for n in (1, 2)]",
        "sum(n for n in (1, 2))",
        "{'a': 1}",
        "{1, 2}",
        "list((1, 2))",
        "tuple([1, 2])",
        "(lambda: 1)()",
        "[1, 2].__class__",
        "[1, 2].append(3)",
        "().__class__.__bases__",
        "[0] * 10 ** 9",
        "10 ** 9 * [0]",
        "[text] * 100000",
        "['a' * 1000] * 101",
        "[[0] * 100000] * 100000",
        "[(1, 2)]",
        "2 ** 10 ** 9",
        "[open]",
    ],
)
def test_lists_open_nothing_else_and_stay_short(expression: str) -> None:
    reply = calculate(expression, text="a" * 1000)

    assert reply.startswith(("Invalid expression: ", "Math error: ")), reply[:200]
