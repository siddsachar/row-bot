"""The video tools' arguments after their schemas were cut (tools audit WP6, part 2).

Every optional field keeps its null option in the schema (WP8: null, leave it, is not "" or [], clear it), so only
the texts were cut. An edit step's field left out or sent as null means not given; a video's change keeps every field
it leaves out or sends as null.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.subsystem


def test_an_edit_step_left_out_or_sent_as_null_means_not_given():
    from row_bot.tools import video_editing_tool

    edit = next(tool for tool in video_editing_tool.VideoEditingTool().as_langchain_tools() if tool.name == "edit_video")
    steps = edit.args_schema.model_validate({"inputs": ["rec-1"], "steps": [
        {"op": "trim", "start": 2, "end": 9}, {"op": "speed", "factor": 2, "start": None, "end": None}]}).steps

    assert (steps[0].start, steps[0].end, steps[0].factor) == (2, 9, None)
    assert (steps[1].start, steps[1].end, steps[1].factor) == (None, None, 2)


def test_a_video_change_left_out_keeps_the_projects_own_and_a_null_is_left_out_too():
    from row_bot.tools import video_project_tool

    change = video_project_tool._VideoInput.model_validate({"action": "change", "project": "vid-1", "music": None,
                                                            "scenes": [{"scene_id": "s1", "line": "Hello"}]})

    assert change.music is None and change.captions is None and change.caption_style is None
    assert change.scenes[0].zoom is None and change.scenes[0].shot is None
