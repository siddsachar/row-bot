"""An app's install plan carried on as its page does: a step that is still going is looked at again."""
from __future__ import annotations

from typing import Any

from row_bot.application import client_integrations as api
from row_bot.integrations import plans
from tests.helpers.turn_workers import wait_until


def settled(ctx: plans.Context, plan: dict) -> dict:
    """The plan once it asks the person something or ends. A step that takes longer than Row-Bot's short wait answers
    "running": the page asks again until that step is over, then continues the plan. A plan that never gets on fails."""
    def over() -> bool:
        nonlocal plan
        if plan["state"] == "running":
            plan = plans.read_plan(ctx, plan["plan_id"])
        elif plan["pause"] == "resume":
            plan = plans.resume(ctx, plan["plan_id"])
        return plan["state"] != "running" and plan["pause"] != "resume"
    assert wait_until(over), f"the plan is still {plan['state']} ({plan['pause']}) at its {plan['current_step']} step"
    return plan


def start(ctx: plans.Context, **fields: Any) -> dict:
    """Start a plan and carry it on to the person's first choice, or its end."""
    return settled(ctx, api.start_plan(ctx, **fields))


def go_on(ctx: plans.Context, plan_id: str, **fields: Any) -> dict:
    """Continue a plan and carry it on to the person's next choice, or its end."""
    return settled(ctx, plans.resume(ctx, plan_id, **fields))
