from __future__ import annotations

from row_bot.providers.catalog import list_provider_definitions
from row_bot.providers.models import ModelInfo
from row_bot.providers.runtime import provider_status


def _provider_group(provider_id: str, risk_label: str) -> str:
    if provider_id == "ollama":
        return "Local"
    if risk_label == "subscription":
        return "Subscription Accounts"
    if provider_id.startswith("custom_openai_") or risk_label == "custom_endpoint":
        return "Custom Endpoints"
    return "API Providers"


def _cached_model_stats(provider_id: str) -> dict[str, int]:
    stats = {"model_count": 0, "chat_count": 0, "media_count": 0}
    try:
        from row_bot.models import _cloud_model_cache, _sync_custom_model_cache
        _sync_custom_model_cache()
        for info in _cloud_model_cache.values():
            if not isinstance(info, dict) or info.get("provider") != provider_id:
                continue
            stats["model_count"] += 1
            snapshot = info.get("capabilities_snapshot") if isinstance(info.get("capabilities_snapshot"), dict) else {}
            tasks = set(snapshot.get("tasks") or []) if isinstance(snapshot.get("tasks"), list) else set()
            if tasks.intersection({"chat", "responses"}) or not tasks:
                stats["chat_count"] += 1
            if tasks.intersection({"image_generation", "image_edit", "video_generation"}):
                stats["media_count"] += 1
    except Exception:
        pass
    return stats


def _source_label_for_model_infos(infos: list[ModelInfo], fallback: str) -> str:
    sources = sorted({str(info.source or "").strip() for info in infos if str(info.source or "").strip()})
    return sources[0] if len(sources) == 1 else (fallback if sources else "")


def _model_infos_stats(infos: list[ModelInfo], *, fallback_source: str) -> dict[str, object]:
    stats: dict[str, object] = {
        "model_count": len(infos),
        "chat_count": 0,
        "media_count": 0,
        "model_count_source": _source_label_for_model_infos(infos, fallback_source),
        "model_count_status": "known" if infos else "empty_verified",
    }
    for info in infos:
        tasks = {str(task) for task in (info.tasks or frozenset()) if str(task)}
        if tasks.intersection({"chat", "responses"}) or not tasks:
            stats["chat_count"] = int(stats["chat_count"]) + 1
        if tasks.intersection({"image_generation", "image_edit", "video_generation"}):
            stats["media_count"] = int(stats["media_count"]) + 1
    return stats


def _provider_catalog_stats(provider_id: str) -> dict[str, object]:
    try:
        if provider_id == "codex":
            from row_bot.providers.codex import list_codex_model_infos_for_status

            return _model_infos_stats(
                list_codex_model_infos_for_status(),
                fallback_source="codex_status_catalog",
            )
        if provider_id == "chatgpt_siwc":
            from row_bot.providers.chatgpt_siwc import list_chatgpt_siwc_model_infos_for_status

            return _model_infos_stats(
                list_chatgpt_siwc_model_infos_for_status(),
                fallback_source="chatgpt_siwc_status_catalog",
            )
        if provider_id == "claude_subscription":
            from row_bot.providers.claude_subscription import list_claude_subscription_model_infos_for_status

            return _model_infos_stats(
                list_claude_subscription_model_infos_for_status(),
                fallback_source="claude_subscription_status_catalog",
            )
        if provider_id == "xai_oauth":
            from row_bot.providers.xai_oauth import list_xai_oauth_model_infos_for_status

            return _model_infos_stats(
                list_xai_oauth_model_infos_for_status(),
                fallback_source="xai_oauth_status_catalog",
            )
    except Exception:
        return {
            "model_count": None,
            "chat_count": 0,
            "media_count": 0,
            "model_count_source": "",
            "model_count_status": "unavailable",
        }
    return {
        "model_count": None,
        "chat_count": 0,
        "media_count": 0,
        "model_count_source": "",
        "model_count_status": "unknown",
    }


def key_refused_words(name: str) -> str:
    """Why a refused key's models can't run, and where to fix it (O3)."""
    return f"{name} refused the API key saved in Row-Bot. Check it in Settings › Models, or save a new one."


def _key_refused(status: dict, refused_fingerprint: str | None) -> bool:
    """The saved key is the one the provider refused at its last model-list read (T10)."""
    return bool(status.get("configured") and refused_fingerprint
                and str(status.get("fingerprint") or "") == refused_fingerprint)


def provider_status_cards(*, refresh_tokens: bool = False) -> list[dict]:
    from row_bot.providers.client_status import refused_keys

    cards: list[dict] = []
    refused = refused_keys()
    for definition in list_provider_definitions():
        try:
            status = provider_status(definition.id, refresh_tokens=refresh_tokens)
        except TypeError:
            status = provider_status(definition.id)
        cache_stats = _cached_model_stats(definition.id)
        catalog_stats = _provider_catalog_stats(definition.id)
        model_count = status.get("model_count")
        model_count_source = str(status.get("model_count_source") or "")
        model_count_status = str(status.get("model_count_status") or "")
        chat_count = cache_stats["chat_count"]
        media_count = cache_stats["media_count"]
        if model_count is None:
            if cache_stats["model_count"]:
                model_count = cache_stats["model_count"]
                model_count_source = "cloud_cache"
                model_count_status = "known"
            elif catalog_stats.get("model_count") is not None:
                model_count = catalog_stats.get("model_count")
                model_count_source = str(catalog_stats.get("model_count_source") or "")
                model_count_status = str(catalog_stats.get("model_count_status") or "")
                chat_count = int(catalog_stats.get("chat_count") or 0)
                media_count = int(catalog_stats.get("media_count") or 0)
            else:
                model_count = None
                model_count_status = model_count_status or str(catalog_stats.get("model_count_status") or "unknown")
        else:
            try:
                model_count = int(model_count)
            except (TypeError, ValueError):
                model_count = None
                model_count_status = model_count_status or "unknown"
            else:
                model_count_status = model_count_status or ("empty_verified" if model_count == 0 else "known")
                model_count_source = model_count_source or "runtime_status"
        cards.append({
            "provider_id": definition.id,
            "display_name": definition.display_name,
            "configured": bool(status.get("configured")),
            "source": status.get("source") or "",
            "fingerprint": status.get("fingerprint") or "",
            "auth_method": status.get("auth_method") or "",
            "expires_at": status.get("expires_at") or "",
            "account_id_hash": status.get("account_id_hash") or "",
            "user_hash": status.get("user_hash") or "",
            "plan_type": status.get("plan_type") or "",
            "external_reference_label": status.get("external_reference_label") or "",
            "external_reference_path_hash": status.get("external_reference_path_hash") or "",
            "external_reference_exists": bool(status.get("external_reference_exists")),
            "external_reference_source": status.get("external_reference_source") or "",
            "external_reference_metadata_only": bool(status.get("external_reference_metadata_only")),
            "cli_installed": bool(status.get("cli_installed")),
            "cli_version": status.get("cli_version") or "",
            "runtime_enabled": bool(status.get("runtime_enabled")),
            "key_refused": _key_refused(status, refused.get(definition.id)),
            "token_health": status.get("token_health") or "",
            "token_health_detail": status.get("token_health_detail") or "",
            "last_runtime_probe": dict(status.get("last_runtime_probe") or {}),
            "last_vision_probe": dict(status.get("last_vision_probe") or {}),
            "runtime_probes": {
                str(model_id): dict(probe)
                for model_id, probe in (status.get("runtime_probes") or {}).items()
                if isinstance(probe, dict)
            } if isinstance(status.get("runtime_probes"), dict) else {},
            "last_error": status.get("last_error") or "",
            "model_count": model_count,
            "model_count_status": model_count_status or "unknown",
            "model_count_source": model_count_source,
            "chat_count": chat_count,
            "media_count": media_count,
            "oauth_client_id_configured": bool(status.get("oauth_client_id_configured")),
            "oauth_client_id_source": status.get("oauth_client_id_source") or "",
            "oauth_client_id_fingerprint": status.get("oauth_client_id_fingerprint") or "",
            "oauth_client_id_detail": status.get("oauth_client_id_detail") or "",
            "auth_methods": tuple(method.value for method in definition.auth_methods),
            "supports_catalog": bool(definition.supports_catalog),
            "risk_label": definition.risk_label,
            "icon": definition.icon,
            "group": _provider_group(definition.id, definition.risk_label),
            **({"claude_plan": dict(status["claude_plan"])} if isinstance(status.get("claude_plan"), dict) else {}),
        })
    return cards


# A saved sign-in that can't be renewed any more: only the person signs in again.
_SIGN_IN_GONE = frozenset({"expired", "revoked"})


def short_provider_name(display_name: str) -> str:
    """"ChatGPT / Codex" → "ChatGPT", "Claude (your Claude plan)" → "Claude"."""
    return display_name.split(" (", 1)[0].split(" / ", 1)[0].strip() or display_name


def sign_in_problems() -> list[dict[str, str]]:
    """Subscription sign-ins someone set up that can't be used now: provider id, name, status, words.

    Local reads only: saved sign-ins are read without renewing them, and Claude Code is asked
    only once Claude has been used here. A provider never connected is not a problem.
    """
    from row_bot.providers import claude_subscription

    problems: list[dict[str, str]] = []
    for definition in list_provider_definitions():
        if definition.risk_label != "subscription":
            continue
        name = short_provider_name(definition.display_name)
        if definition.id == claude_subscription.CLAUDE_SUBSCRIPTION_PROVIDER_ID:
            if not claude_subscription.signed_in_before():
                continue
            state = claude_subscription.claude_plan_status().state
            if state == "signed_out":
                problems.append(_sign_in_problem(definition.id, name, "error",
                                                 f"{name} isn't signed in any more. Sign in again to use its models."))
            elif state == "too_old":
                problems.append(_sign_in_problem(definition.id, name, "warn",
                                                 "Claude Code needs an update before Claude's models can run."))
            continue
        health = str(provider_status(definition.id, refresh_tokens=False).get("token_health") or "")
        if health in _SIGN_IN_GONE:
            problems.append(_sign_in_problem(definition.id, name, "error",
                                             f"Your {name} sign-in has expired. Sign in again to use its models."))
        elif health == "error":
            # The model check's words for the same state (W3): one wording wherever it shows.
            problems.append(_sign_in_problem(definition.id, name, "warn",
                                             f"{name} isn't connected. Sign in again to use its models."))
    # An API key the provider refused at its last model-list read, while it is still the key saved (T10).
    from row_bot.providers.auth_store import provider_secret_status
    from row_bot.providers.catalog import PROVIDER_DEFINITIONS
    from row_bot.providers.client_status import refused_keys

    for provider_id, fingerprint in sorted(refused_keys().items()):
        definition = PROVIDER_DEFINITIONS.get(provider_id)
        if definition is None or not _key_refused(provider_secret_status(provider_id, "api_key"), fingerprint):
            continue
        name = short_provider_name(definition.display_name)
        # "OpenAI API key", not "OpenAI API API key".
        title = f"{name} key" if name.endswith(" API") else f"{name} API key"
        problems.append(_sign_in_problem(provider_id, name, "warn", key_refused_words(name), title=title))
    return problems


def _sign_in_problem(provider_id: str, name: str, status: str, detail: str, *, title: str = "") -> dict[str, str]:
    return {"provider_id": provider_id, "name": name, "status": status, "detail": detail,
            "title": title or f"{name} sign-in"}


def summarize_providers() -> str:
    """Each provider's connection, with a sign-in that needs the person and where to fix it (G5)."""
    from row_bot.providers.catalog import PROVIDER_DEFINITIONS

    lines = ["**Providers** (connections and sign-ins; key values are never shown)"]
    needs_sign_in = {problem["provider_id"]: problem for problem in sign_in_problems()}
    unset: list[str] = []
    for card in provider_status_cards():
        if not card["configured"] and card.get("provider_id") in PROVIDER_DEFINITIONS:
            unset.append(str(card["provider_id"]))
        state = "configured" if card["configured"] else "not set"
        source = f" ({card['source']})" if card.get("source") else ""
        count_label = "local model(s)" if card.get("provider_id") == "ollama" else "catalog model(s)"
        if card.get("model_count") is not None:
            count = f", {card['model_count']} {count_label}"
        elif card.get("configured") or card.get("runtime_enabled"):
            count = ", catalog count unknown"
        else:
            count = ""
        extra = ""
        provider_id = str(card.get("provider_id") or "")
        if provider_id.startswith("custom_openai_"):
            try:
                from row_bot.providers.custom import custom_probe_summary, get_custom_endpoint

                endpoint = get_custom_endpoint(provider_id) or {}
                probe = endpoint.get("last_probe") if isinstance(endpoint.get("last_probe"), dict) else {}
                if probe:
                    summary = custom_probe_summary(probe)
                    classification = str(summary.get("classification") or "unknown").replace("_", " ")
                    details = [f"probe {classification}"]
                    if probe.get("tool_round_trip") is not None:
                        details.append(f"round-trip {'ok' if probe.get('tool_round_trip') else 'failed'}")
                    if probe.get("streaming_tool_calling") is not None:
                        details.append(f"stream tools {'ok' if probe.get('streaming_tool_calling') else 'failed'}")
                    if probe.get("vision_probed") is False:
                        skip = str(probe.get("vision_probe_skip_reason") or "not run")
                        details.append(f"vision not run ({skip})")
                    elif probe.get("vision_ok") is True:
                        details.append("vision ok")
                    elif probe.get("vision_ok") is False:
                        details.append("vision failed")
                    elif probe.get("vision_probed"):
                        details.append("vision inconclusive")
                    extra = f"; {', '.join(details)}"
            except Exception:
                extra = ""
        problem = needs_sign_in.get(provider_id)
        if problem is not None:
            extra += f"; {problem['detail']} Fix: [{problem['name']}](/settings/models?provider={provider_id})"
        lines.append(f"- {card['display_name']}: {state}{source}{count}{extra}")
    from row_bot.providers.model_visibility import read_model_visibility

    quick_count = len(read_model_visibility().favourites)
    lines.append(f"- Quick Choices: {quick_count} model(s)")
    if unset:  # The person connects one from a card: the key or sign-in never passes through the chat.
        lines.append("To connect one that's not set, row_bot_update_setting connect_provider with its id shows the "
                     f"person a Connect card: {', '.join(unset)}.")
    return "\n".join(lines)
