"""The picture and chart tools' arguments, after their schemas were cut to a third (tools audit WP6).

A rule that left the text is enforced instead, with an error that says what to send: a size that isn't width x height
or a quality that isn't one of the four (or a provider's own word for one) is refused, and a fourth reference picture
is refused saying three is the most. A chart's optional columns are "" when not given, and mean what leaving them
out meant.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from row_bot.tools import chart_tool, image_gen_tool

pytestmark = pytest.mark.subsystem


@pytest.fixture
def picture_tools(monkeypatch):
    """generate_image and edit_image, each running a fake that says what it was given."""
    monkeypatch.setattr(image_gen_tool, "_generate_image_tool", lambda **kw: f"generated {kw['size']} {kw['quality']}")
    monkeypatch.setattr(image_gen_tool, "_edit_image_tool", lambda **kw: f"edited {kw['size']} {kw['quality']}")
    return {tool.name: tool for tool in image_gen_tool.ImageGenTool().as_langchain_tools()}


@pytest.mark.parametrize("name", ["generate_image", "edit_image"])
def test_any_width_x_height_and_the_providers_own_quality_words_reach_the_tool(picture_tools, name):
    assert picture_tools[name].invoke({"prompt": "a lighthouse", "size": "2560 X 1440", "quality": "HD"}) \
        .endswith("2560x1440 high")
    assert picture_tools[name].invoke({"prompt": "a lighthouse", "quality": "standard"}).endswith("auto medium")
    assert picture_tools[name].invoke({"prompt": "a lighthouse"}).endswith("auto auto")


@pytest.mark.parametrize("name", ["generate_image", "edit_image"])
@pytest.mark.parametrize(("field", "value", "says"), [("size", "huge", "width x height"), ("size", "0x512", "width x height"),
                                                    ("quality", "ultra", "medium")])
def test_a_size_or_quality_it_cant_read_is_refused_saying_what_to_send(picture_tools, name, field, value, says):
    with pytest.raises(ValidationError) as refused:
        picture_tools[name].invoke({"prompt": "a lighthouse", field: value})

    assert says in str(refused.value)


def test_a_fourth_reference_picture_is_refused_saying_three_is_the_most():
    with pytest.raises(ValueError, match="up to 3 reference pictures"):
        image_gen_tool.resolve_references(["a.png", "b.png", "c.png", "d.png"])


def test_a_chart_with_only_its_type_and_data_picks_its_columns():
    chart = next(tool for tool in chart_tool.ChartTool().as_langchain_tools() if tool.name == "create_chart")

    result = chart.invoke({"chart_type": "bar", "data_source": "city,visits\nOslo,3\nRome,5\n"})

    assert result.startswith(chart_tool._CHART_MARKER) and "Oslo" in result
    named = chart.invoke({"chart_type": "bar", "data_source": "city,visits\nOslo,3\nRome,5\n", "title": "Visits",
                          "x_column": "city", "y_column": "visits"})
    assert "Chart created: Visits" in named
