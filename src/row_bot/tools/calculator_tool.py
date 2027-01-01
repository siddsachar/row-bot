"""Calculator tool — safe math, date and text-length evaluation via simpleeval."""

from __future__ import annotations

import ast
import calendar
import math
from datetime import date, datetime, timedelta
from decimal import Decimal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from row_bot.tools.base import BaseTool
from row_bot.tools import registry


def _sum(first: object, *rest: object, start: object = 0) -> object:
    """The total of a list, or of the numbers given one by one, as a person adds them up (0.1 three times is 0.3)."""
    items = [*first, *rest] if isinstance(first, (list, tuple)) else [first, *rest]
    if start != 0:
        items.append(start)
    if any(isinstance(item, float) for item in items) and all(
            isinstance(item, (int, float)) and math.isfinite(item) for item in items):
        return float(sum(Decimal(str(item)) for item in items))
    return sum(items)


# A sum runs to its end in one piece, which holds up all of Row-Bot: Stop, other chats, every window. What could take
# long is refused before it starts. Whole numbers may have up to about 300,000 digits on the way to a result.
_MOST_BITS = 1_000_000
_MOST_MODULUS_BITS = 10_000


def _fits(bits: float) -> None:
    if bits > _MOST_BITS:
        raise ValueError("this number is too big to work out here")


def _power(base: object, exponent: object, modulus: object = None) -> object:
    numbers = [number for number in (base, exponent, modulus) if number is not None]
    if all(isinstance(number, int) for number in numbers):
        if modulus is not None:
            if max(number.bit_length() for number in numbers) > _MOST_MODULUS_BITS:
                raise ValueError("these numbers are too big to work out here")
        elif abs(base) > 1:
            _fits(abs(exponent) * base.bit_length())
    return pow(base, exponent, modulus)


def _factorial(number: int) -> int:
    if number > 1:
        _fits(number * math.log2(number))
    return math.factorial(number)


def _comb(among: int, chosen: int) -> int:
    fewer = min(chosen, among - chosen)
    if fewer > 1:
        _fits(fewer * math.log2(among))
    return math.comb(among, chosen)


def _perm(among: int, chosen: int | None = None) -> int:
    places = among if chosen is None else min(chosen, among)
    if places > 1:
        _fits(places * math.log2(among))
    return math.perm(among, chosen)


def _round(number: object, digits: int | None = None) -> object:
    if digits is not None and abs(digits) > 1000:
        raise ValueError("round() takes up to 1000 digits")
    return round(number, digits)


def _remainder(number: object, by: object) -> object:
    if isinstance(number, (str, bytes)):  # Python would read it as a format, of any width.
        raise TypeError("% works with numbers")
    return number % by


# Functions exposed to the expression evaluator
_MATH_FUNCTIONS = {
    # Basic
    "abs": abs,
    "round": _round,
    "min": min,
    "max": max,
    "sum": _sum,
    "int": int,
    "float": float,
    # Powers & roots
    "pow": _power,
    "sqrt": math.sqrt,
    "cbrt": math.cbrt,
    # Logarithms
    "log": math.log,
    "log2": math.log2,
    "log10": math.log10,
    # Trigonometry
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "radians": math.radians,
    "degrees": math.degrees,
    # Rounding
    "ceil": math.ceil,
    "floor": math.floor,
    "trunc": math.trunc,
    # Combinatorics
    "factorial": _factorial,
    "comb": _comb,
    "perm": _perm,
    # Other
    "gcd": math.gcd,
    "lcm": math.lcm,
    "hypot": math.hypot,
}



# Dates (F25): checking a weekday or a gap between dates needs no shell. Local time, as the scheduler uses.
def _as_moment(value: date | datetime | str) -> date | datetime:
    if isinstance(value, (date, datetime)):
        return value
    text = str(value).strip()
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"expected a date like 2026-10-18 or 2026-10-18T09:00, not {value!r}") from None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment.date() if len(text) <= 10 else moment


def _date(value: date | datetime | str | int, month: int | None = None, day: int | None = None) -> date | datetime:
    if month is not None and day is not None:
        return date(int(value), month, day)
    return _as_moment(value)


def _add_months(value: date | datetime | str, months: int) -> date | datetime:
    moment = _as_moment(value)
    index = moment.month - 1 + int(months)
    year, month = moment.year + index // 12, index % 12 + 1
    return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def _days_between(start: date | datetime | str, end: date | datetime | str) -> int:
    first, last = _as_moment(start), _as_moment(end)
    first = first.date() if isinstance(first, datetime) else first
    last = last.date() if isinstance(last, datetime) else last
    return (last - first).days


def _date_time(value: date | datetime | str) -> datetime:
    moment = _as_moment(value)
    return moment if isinstance(moment, datetime) else datetime.combine(moment, datetime.min.time())


def _hours_between(start: date | datetime | str, end: date | datetime | str) -> float:
    return (_date_time(end) - _date_time(start)).total_seconds() / 3600


_DATE_FUNCTIONS = {
    "today": date.today,
    "now": lambda: datetime.now().replace(second=0, microsecond=0),
    "date": _date,
    "weekday": lambda value: calendar.day_name[_as_moment(value).weekday()],
    "add_days": lambda value, days: _as_moment(value) + timedelta(days=days),
    "add_hours": lambda value, hours: _date_time(value) + timedelta(hours=hours),
    "add_months": _add_months,
    "days_between": _days_between,
    "hours_between": _hours_between,
    "len": len,
}


def _format(result: object) -> str:
    if isinstance(result, datetime):
        return f"{result:%Y-%m-%d %H:%M} ({calendar.day_name[result.weekday()]})"
    if isinstance(result, date):
        return f"{result.isoformat()} ({calendar.day_name[result.weekday()]})"
    if isinstance(result, timedelta):
        hours = result.seconds / 3600
        return f"{result.days} days" + (f" {hours:g} hours" if hours else "")
    if isinstance(result, tuple):
        return f"[{', '.join(_format(item) for item in result)}]"
    # Avoid a trailing .0 for integers
    if isinstance(result, float) and result.is_integer() and abs(result) < 1e15:
        return str(int(result))
    return str(result)


# Constants exposed to the expression evaluator
_MATH_NAMES = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
    "inf": math.inf,
}


_LOOPS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class _CalculateInput(BaseModel):
    # The date functions are listed in the tool description; every function is in math_guide.
    expression: str = Field(description="e.g. '2 ** 10', 'sum([1.5, 2])' or 'days_between(today(), \"2026-12-25\")'.")
    text: str = Field(default="", description="Text the expression reads as `text`, e.g. len(text).")


def _evaluator(names: dict[str, object]):
    """simpleeval's plain evaluator, which also takes a list or tuple of single values.

    Its own class for compound types opens comprehensions, dicts, sets and the list() and tuple() functions too. A
    list is held as a tuple, which has no method that changes it, and holds no other list: multiplied, a list of
    lists or of long texts would grow past simpleeval's length limit, which counts only the outer one.
    """
    from simpleeval import DEFAULT_OPERATORS, MAX_STRING_LENGTH, IterableTooLong, SimpleEval, safe_mult

    def items(node: ast.List | ast.Tuple) -> tuple:
        values = tuple(evaluator._eval(item) for item in node.elts)
        if any(isinstance(value, (list, tuple)) for value in values):
            raise ValueError("a list can hold numbers, dates and text, not another list")
        return values

    def multiply(a: object, b: object) -> object:
        for values, times in ((a, b), (b, a)):
            if isinstance(values, (list, tuple)) and isinstance(times, int):
                if times * sum(len(value) for value in values if isinstance(value, str)) > MAX_STRING_LENGTH:
                    raise IterableTooLong("Sorry, I will not evaluate something that long.")
        return safe_mult(a, b)

    evaluator = SimpleEval(
        operators={**DEFAULT_OPERATORS, ast.Mult: multiply, ast.Pow: _power, ast.Mod: _remainder},
        functions={**_MATH_FUNCTIONS, **_DATE_FUNCTIONS}, names=names)
    evaluator.nodes.update({ast.List: items, ast.Tuple: items})
    return evaluator


def _calculate(expression: str, text: str = "") -> str:
    """Evaluate a math, date or text-length expression safely."""
    from simpleeval import InvalidExpression

    try:
        parsed = ast.parse(expression.strip())
        # simpleeval answers the first of several and only warns: "x = 5; x * 2" came back as 5.
        if len(parsed.body) != 1 or not isinstance(parsed.body[0], ast.Expr):
            raise InvalidExpression("nothing was calculated. Send one expression, with no assignments")
        if any(isinstance(node, _LOOPS) for node in ast.walk(parsed)):
            raise InvalidExpression("nothing was calculated. No loops here: write the list out, as in "
                                    "sum([2 * 9.5, 3 * 4])")
        result = _evaluator({**_MATH_NAMES, "text": text}).eval(expression)
        return f"{expression} = {_format(result)}"
    except InvalidExpression as e:
        return f"Invalid expression: {e}"
    except ZeroDivisionError:
        return "Error: division by zero"
    except (ValueError, OverflowError, TypeError) as e:
        return f"Math error: {e}"
    except Exception as e:
        return f"Calculation error: {e}"


class CalculatorTool(BaseTool):

    @property
    def name(self) -> str:
        return "calculator"

    @property
    def display_name(self) -> str:
        return "🧮 Calculator"

    @property
    def description(self) -> str:
        return (
            "Evaluate mathematical expressions safely. Supports arithmetic, "
            "powers, roots, trigonometry, logarithms, factorials, dates, "
            "weekdays, durations and text length. Use this for any "
            "calculation the user asks about."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_calculate,
                name="calculate",
                description=(
                    "Evaluate a math, date or text-length expression, Python-style, with the math functions "
                    "(sqrt, log, sin, factorial, gcd…) and pi, e. Dates (local): today(), now(), date('2026-10-18'), "
                    "weekday(d), add_days/add_hours/add_months(d, n), days_between(a, b), hours_between(a, b). "
                    "Use it instead of the shell for dates, weekdays and lengths."
                ),
                args_schema=_CalculateInput,
            )
        ]

    def execute(self, query: str) -> str:
        return _calculate(query)


registry.register(CalculatorTool())
