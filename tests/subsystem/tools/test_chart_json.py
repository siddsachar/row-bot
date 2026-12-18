"""Charts are written with Python's own JSON: orjson has open advisories without a fixed release."""

from __future__ import annotations

import json

import orjson
import pytest

from row_bot.designer import ai_content
from row_bot.tools import chart_tool


@pytest.fixture
def no_orjson(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a chart was written with orjson")

    monkeypatch.setattr(orjson, "dumps", refuse)


@pytest.mark.parametrize("chart_type", ["bar", "line", "scatter", "pie", "box"])
def test_a_chart_is_written_without_orjson(chart_type, no_orjson):
    result = chart_tool._create_chart(chart_type, "day,sales\nMon,1.5\nTue,\nWed,3\n", x_column="day", y_column="sales")

    written = result.removeprefix(chart_tool._CHART_MARKER).split("\n\nChart created:")[0]
    assert "NaN" not in written  # an empty cell stays a gap
    assert len(json.loads(written)["data"]) == 1


def test_a_designer_chart_is_written_without_orjson(no_orjson):
    page = ai_content.build_chart_interactive_html("bar", "city,visits\nOslo,3\nRome,5\n", title="Visits")

    assert "Oslo" in page
