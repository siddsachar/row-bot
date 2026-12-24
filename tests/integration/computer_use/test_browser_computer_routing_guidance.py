from __future__ import annotations

from row_bot.prompts import _AGENT_GUIDELINES
from row_bot.tools.computer_use_tool import ComputerUseTool


def test_computer_static_guidance_is_tool_bound_deduplicated_and_within_budget() -> None:
    from row_bot import skills

    skills.load_skills()
    guide = skills.get_skill("computer_use_guide")
    assert guide is not None
    assert guide.tools == ["computer_use"]
    assert guide.name not in {skill.name for skill in skills.get_manual_skills()}
    # 300, and the finding-a-file line (R15 qwen check, 12 Dec: Outputs first, no terminal search of the user folder).
    # S8 (5.6): the right tool first: files, new documents, mail and calendar beside websites: 344.
    assert len(guide.instructions.split()) <= 344
    assert sum(
        1 for line in guide.instructions.splitlines() if line.lstrip().startswith("-")
    ) <= 10

    description = ComputerUseTool().description
    routing_line = next(
        line
        for line in _AGENT_GUIDELINES.splitlines()
        if "Interaction preference order" in line
    )
    # 120, and R15's words that keep it off the Row-Bot it runs in (the orchestrator's wording, 11 Dec): 124.
    assert len(description.split()) <= 125
    # Raised on purpose to the measured count, only with a rule that shipped on its measured effect:
    # 2,183 + T2's least-destructive rule = 2,218. Generative UI's INTERFACES and abilities line add 97
    # (kept rather than trimmed under the owner's 7 Dec rule that a cut must never regress; Learning agreed).
    # T1's check-against-the-request rule adds 42 (Learning's wording, measured 2,260 on its own).
    # J-A's pages-when-asked, pick-with-buttons, audience, shopping and named-link lines add 61 (Learning
    # agreed 2,376 on 8 Dec; with T1's 42, 2,418). J-B's Product and Compare line adds 42 (Learning agreed
    # 2,460 on 8 Dec). Its "asked for pictures, draw it" words add 10 (the jacket acceptance test; Learning's
    # wording, 2,470 on 9 Dec).
    # V9's wait, security-setting and saved-preference lines add 41 (Learning agreed 2,398 on 8 Dec; with J-A
    # and J-B, 2,511 on 9 Dec).
    assert len(_AGENT_GUIDELINES.split()) <= 2_511
    assert len((routing_line + " " + description + " " + guide.instructions).split()) <= 550
    assert description not in guide.instructions
    assert routing_line not in guide.instructions
