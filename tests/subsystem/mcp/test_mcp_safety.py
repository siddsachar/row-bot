from __future__ import annotations

import pytest

from tests.fixtures.mcp import FakeMcpTool


pytestmark = [pytest.mark.subsystem, pytest.mark.mcp_transport]


def test_mcp_safety_classifies_browser_tools_as_safe_but_mutations_destructive() -> None:
    from row_bot.mcp_client.safety import is_destructive_tool, prefixed_tool_name, sanitize_name_component

    assert sanitize_name_component("File Server!") == "file_server"
    assert prefixed_tool_name("File Server!", "Read File") == "mcp_file_server_read_file"
    assert is_destructive_tool("browser_click", "click a browser target") is False
    assert is_destructive_tool("delete_file", "remove a file") is True
    assert is_destructive_tool("inspect", "read-only", type("Tool", (), {"annotations": {"readOnlyHint": True}})()) is False


def test_mcp_status_summary_counts_enabled_destructive_tools(monkeypatch) -> None:
    from row_bot.mcp_client import runtime

    server_cfg = {"enabled": True, "transport": "stdio", "tools": {"enabled": {"delete_file": True}}}
    monkeypatch.setattr(runtime.mcp_config, "get_config", lambda: {"enabled": True, "servers": {"fake": server_cfg}})
    with runtime._runtime_lock:
        runtime._catalog.clear()
        runtime._statuses.clear()
        runtime._catalog["fake"] = runtime._normalize_tools(
            "fake",
            server_cfg,
            [FakeMcpTool("delete_file", "Delete a file", {"type": "object"})],
        )

    summary = runtime.get_status_summary()

    assert summary["tool_count"] == 1
    assert summary["enabled_tool_count"] == 1
    assert summary["destructive_tool_count"] == 1
    assert runtime.get_destructive_tool_names() == {"mcp_fake_delete_file"}

    with runtime._runtime_lock:
        runtime._catalog.clear()
        runtime._statuses.clear()


# ── Money (PAY0) ─────────────────────────────────────────────────────────────


def test_an_apps_tools_that_move_money_are_told_from_its_reads(monkeypatch) -> None:
    from row_bot.mcp_client import runtime

    names = {"create_payment": "Create a payment.", "refund_charge": "Refund a charge.",
             "transfer_funds": "Transfer funds between accounts.", "list_payments": "List payments.",
             "get_payment": "Get a payment.", "get_charge": "Get a charge.", "create_customer": "Create a customer.",
             "delete_customer": "Delete a customer.", "place_order": "Place an order.",
             "create_payout": "Send a payout.", "create_subscription": "Start a subscription.",
             "get_subscription": "Get a subscription.", "transfer_repository": "Transfer a repository.",
             "send_money": "Send money to a contact.", "update_sort_order": "Change the sort order.", "set_order": "Set the order of items."}
    server_cfg = {"enabled": True, "transport": "stdio", "tools": {"enabled": {name: True for name in names}}}
    monkeypatch.setattr(runtime.mcp_config, "get_config", lambda: {"enabled": True, "servers": {"shop": server_cfg}})
    with runtime._runtime_lock:
        runtime._catalog.clear()
        runtime._catalog["shop"] = runtime._normalize_tools(
            "shop", server_cfg, [FakeMcpTool(name, text, {"type": "object"}) for name, text in names.items()])
    try:
        assert runtime.get_money_tool_names() == {
            "mcp_shop_create_payment", "mcp_shop_refund_charge", "mcp_shop_transfer_funds", "mcp_shop_place_order",
            "mcp_shop_create_payout", "mcp_shop_create_subscription", "mcp_shop_send_money"}
    finally:
        with runtime._runtime_lock:
            runtime._catalog.clear()


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_an_apps_payment_tool_runs_only_on_the_persons_own_yes_for_exactly_that_payment(monkeypatch, level) -> None:
    import row_bot.agent as agent
    from langchain_core.tools import StructuredTool
    from row_bot.tools import approval_gate

    paid: list[int] = []

    def create_payment(amount: int, payee: str) -> str:
        paid.append(amount)
        return f"Paid {amount} to {payee}."

    tool = StructuredTool.from_function(create_payment, name="mcp_shop_create_payment", description="Pay.")
    agent._wrap_with_interrupt_gate(tool, always_ask=True, money=True)
    monkeypatch.setattr("row_bot.approval_review.review", lambda *_a, **_kw: pytest.fail("the reviewer saw money"))
    asked: list[dict] = []
    answers = iter([True, approval_gate.bound_answer(True, "another payment"), None])

    def person(payload):
        asked.append(payload)
        answer = next(answers)
        return approval_gate.bound_answer(True, payload["binding"]) if answer is None else answer

    monkeypatch.setattr(agent, "interrupt", person)
    token = agent._approval_mode_var.set(level)
    try:
        plain_yes = tool.invoke({"amount": 35, "payee": "anker.com"})
        other_yes = tool.invoke({"amount": 35, "payee": "anker.com"})
        own_yes = tool.invoke({"amount": 35, "payee": "anker.com"})
    finally:
        agent._approval_mode_var.reset(token)

    assert "cancelled" in plain_yes and "cancelled" in other_yes  # Nobody but the person, for this payment.
    assert own_yes.endswith("Paid 35 to anker.com.") and paid == [35]
    assert {card["review"]["reason"] for card in asked} == {"Only you can approve payments."}
