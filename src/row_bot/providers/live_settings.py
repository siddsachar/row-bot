"""Provider connection cards for the interactive settings page."""
from __future__ import annotations

from row_bot.docs_capture import docs_capture_fake_provider_status, docs_capture_provider_cards
from row_bot.providers.status import provider_status_cards
from row_bot.providers.catalog import is_own_model_server, provider_billing


def read_live_provider_cards() -> dict:
    """Read the provider connection facts without exposing credentials."""
    cards = []
    if not docs_capture_fake_provider_status():
        # Settings always shows what Claude Code says now (after a sign-in in a terminal, say).
        from row_bot.providers.claude_subscription import forget_claude_plan_status

        forget_claude_plan_status()
    source_cards = (
        docs_capture_provider_cards()
        if docs_capture_fake_provider_status()
        else provider_status_cards(refresh_tokens=False)
    )
    for card in source_cards:
        probe = card.get("last_runtime_probe") or {}
        if not isinstance(probe, dict):
            probe = {}
        if str(card["provider_id"]).startswith("custom_openai_"):
            from row_bot.providers.custom import get_custom_endpoint

            # A server of the person's: as Your servers says, from its last check.
            found = str(((get_custom_endpoint(card["provider_id"]) or {}).get("last_probe") or {}).get("classification") or "")
            probe = {"ok": found != "unavailable"} if found else {}
        cards.append({
            "provider_id": card["provider_id"],
            "display_name": card["display_name"],
            "group": {
                "Local": "local",
                "Subscription Accounts": "subscription",
                "API Providers": "api",
                "Custom Endpoints": "custom",
            }[card["group"]],
            "icon": card.get("icon") or "AI",
            "configured": bool(card.get("configured")),
            "source": card.get("source") or "",
            "runtime_enabled": bool(card.get("runtime_enabled")),
            "model_count": card.get("model_count"),
            "model_count_source": card.get("model_count_source") or "",
            "chat_count": int(card.get("chat_count") or 0),
            "media_count": int(card.get("media_count") or 0),
            "plan_type": card.get("plan_type") or "",
            "fingerprint": card.get("fingerprint") or "",
            "account_id_hash": card.get("account_id_hash") or "",
            "user_hash": card.get("user_hash") or "",
            "oauth_client_id_fingerprint": card.get("oauth_client_id_fingerprint") or "",
            "oauth_client_id_configured": bool(card.get("oauth_client_id_configured")),
            "external_reference_exists": bool(card.get("external_reference_exists")),
            "reconnect_required": str(card.get("token_health") or "") in {"missing", "expired", "error", "revoked"},
            "key_refused": bool(card.get("key_refused")),
            "risk_label": card.get("risk_label") or "api_key",
            "last_runtime_probe_ok": bool(probe.get("ok")) if probe else None,
            "billing": provider_billing(card["provider_id"]),
            "server_name": _server_name(card["provider_id"]),
            "claude_plan": card.get("claude_plan") if card["provider_id"] == "claude_subscription" else None,
        })
    _list_claude_models_once_ready(cards)
    return {"schema_version": 1, "providers": cards}


def _list_claude_models_once_ready(cards: list[dict]) -> None:
    """Claude just became ready with no model list yet: ask Claude Code for it in the background."""
    claude = next((card for card in cards if card["provider_id"] == "claude_subscription"), None)
    plan = (claude or {}).get("claude_plan") or {}
    if plan.get("state") != "ready" or (claude or {}).get("model_count"):
        return
    try:
        from row_bot.providers.model_catalog_cache import start_model_catalog_refresh_background

        start_model_catalog_refresh_background(reason="claude_plan_ready", provider_id="claude_subscription",
                                               force=True)
    except Exception:
        import logging

        logging.getLogger(__name__).debug("Could not start listing Claude's models", exc_info=True)


def _server_name(provider_id: str) -> str:
    """What to call a server of the person's own on another computer; "" for one on this computer."""
    from row_bot.providers.resolution import where_a_model_runs
    from row_bot.providers.selection import model_ref

    # Any model of it: only Ollama's cloud models run elsewhere, and this names the server.
    return where_a_model_runs(model_ref(provider_id, "model"))[1] if is_own_model_server(provider_id) else ""
