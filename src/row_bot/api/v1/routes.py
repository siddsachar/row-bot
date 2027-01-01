"""Authenticated JSON commands and observational SSE over application services."""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Awaitable, Callable, Coroutine
import concurrent.futures
from contextlib import asynccontextmanager, nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import secrets
import sys
import threading
import traceback
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.responses import JSONResponse, Response, StreamingResponse

from row_bot.access.middleware import AccessMiddleware
from row_bot.access.request_context import (
    ACCESS_CONTEXT_SCOPE_KEY,
    AccessContext,
    request_origin_matches,
)
from row_bot.api.v1.schemas import (
    Acknowledgement,
    Command,
    EVENT_LIMIT,
    Event,
    Handshake,
    JSON_LIMIT,
    Problem,
    PROTOCOL_VERSION,
)
from row_bot.api.v1.security import (
    ClientSecurity,
    ProtocolError,
    current_policy_snapshot,
)
from row_bot.api.v1 import schemas as dto
from row_bot.application.media_sizes import add_media_sizes

HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
}
logger = logging.getLogger(__name__)
# Why an event stream ended when its window deleted the subscription: it does so to
# follow something new (each turn, each model choice) and as it closes (S10).
RELEASED = "the window released it, to follow something new or as it closed"
_APPLICATION_CAPABILITIES = (
    "client:conversations",
    "client:resources",
    "client:artifacts",
    "client:settings",
    "client:tasks",
    "client:knowledge",
    "client:monitor",
    "client:voice",
    "browser:upload",
)
_LOCAL_APPLICATION_CAPABILITIES = (
    "native:bridge",
    "native:filesystem",
    "native:terminal",
    "native:logs",
    "computer:interactive",
)
_PRESENTATION_FEATURES = frozenset({"panels", "responsive", "pwa", "compact"})


def _payments_preview() -> bool:
    from row_bot.payments import preview

    return preview()


def _hosted() -> bool:
    from row_bot.hosting import hosted_by

    return hosted_by() is not None


def _in_docker() -> bool:
    from row_bot.hosting import docker_host

    return docker_host() is not None


# Settings actions that act on this computer's screen (Computer Use's test
# opens Calculator; the others ask macOS, open Finder, or restart
# Row-Bot for a Mac permission): desktop app only.
_SCREEN_SETTINGS_ACTIONS = frozenset({
    ("system", "computer_use.test"),
    ("system", "computer_use.ask_accessibility"),
    ("system", "computer_use.ask_screen_recording"),
    ("system", "computer_use.show_app"),
    ("system", "computer_use.restart"),
})


def _schedule_zone_name() -> str:
    """The computer's IANA zone, as a new workflow schedule starts with it."""
    from row_bot.schedule_zones import local_zone_name

    return local_zone_name()


_STATUS = {
    "not_found": 404,
    # Always allow (D1): a rule that can't be made, changed or read.
    "rule_not_eligible": 409,
    "rules_full": 409,
    "rule_exists": 409,
    "rule_command_refused": 422,
    "rule_not_editable": 422,
    "rules_unavailable": 503,
    "cursor_expired": 410,
    "invalid_command": 422,
    "project_default_hands_off": 422,
    "invalid_task_query": 422,
    "task_metadata_unavailable": 503,
    "invalid_knowledge_query": 422,
    "checkpoint_unavailable": 503,
    "message_not_sent": 503,
    "model_selection_required": 422,
    "authentication_required": 401,
    "action_denied": 403,
    "sign_in_required": 403,
    "upload_expired": 410,
    "upload_incomplete": 409,
    "payload_too_large": 413,
    "rate_limited": 429,
    "model_selection_mismatch": 422,
    "invalid_resource": 422,
}
_STATUS.update(
    {
        "approval_required": 409,
        "reply_withdrawn": 409,
        "conversation_deleting": 409,
        "restore_expired": 409,
        "reasoning_model_mismatch": 422,
        "invalid_reasoning_selection": 422,
        "reasoning_capabilities_changed": 409,
        "reasoning_snapshot_unavailable": 409,
        "resource_state_invalid": 503,
        "capability_unavailable": 403,
        "resource_unavailable": 404,
        "resource_revision_conflict": 409,
        "resource_target_changed": 409,
        "resource_ambiguous": 409,
        "resource_limit": 413,
        "resource_binding_revoked": 403,
        "resource_setup_partial": 409,
        "resource_not_discardable": 409,
        "resource_not_empty": 409,
        "agent_run_finished": 409,
        "agent_work_not_resumable": 409,
        "agent_resume_unavailable": 409,
        "helper_reasoning_unavailable": 422,
        "media_scope_conflict": 403,
        "media_type_conflict": 422,
        "media_destination_unavailable": 409,
        "media_destination_conflict": 409,
        "media_destination_is_code_folder": 409,
    }
)
_STATUS.update(
    {
        "invalid_settings_command": 422,
        "settings_action_unavailable": 409,
        "settings_changed": 409,
        "settings_review_changed": 409,
        "settings_unavailable": 503,
        "settings_save_unconfirmed": 409,
        "workspace_in_program_folder": 422,
    }
)
_STATUS.update(
    {
        "invalid_onboarding_command": 422,
        "onboarding_command_conflict": 409,
        "onboarding_changed": 409,
        "onboarding_model_required": 409,
        "onboarding_config_unavailable": 503,
    }
)
_STATUS.update(
    {
        "invalid_update_command": 422,
        "update_command_conflict": 409,
        "update_changed": 409,
        "update_unavailable": 409,
        "update_not_ready": 409,
        "update_restart_busy": 409,
        "update_busy": 429,
        "update_no_previous": 409,
    }
)
_STATUS.update(
    {
        "migration_source_not_found": 404,
        "invalid_migration_selection": 422,
        "migration_plan_too_large": 413,
        "migration_plan_missing": 404,
        "migration_changed": 409,
        "migration_path_escaped": 403,
        "invalid_migration_command": 422,
        "migration_command_conflict": 409,
        "migration_apply_busy": 429,
        "migration_confirmation_required": 409,
        "migration_receipt_missing": 404,
        "migration_key_backup_missing": 409,
        "migration_key_restore_failed": 503,
        "migration_key_delete_failed": 503,
    }
)
_STATUS.update(
    {
        "invalid_account_command": 422,
        "account_command_conflict": 409,
        "account_changed": 409,
        "account_busy": 429,
        "github_cli_missing": 409,
        "github_cli_host_terminal_required": 409,
        "github_cli_unauthenticated": 409,
        "account_receipt_missing": 404,
        "account_credentials_invalid": 422,
        "account_credentials_required": 409,
        "account_confirmation_required": 409,
        # A sign-in through Row-Bot's public address: there isn't exactly one,
        # or the Google client doesn't list its callback.
        "account_callback_unavailable": 409,
        "account_redirect_mismatch": 422,
        # Outlook: an Application (client) ID or tenant Microsoft can't have issued; no sign-in code from
        # Microsoft (the app doesn't allow public client flows).
        "account_microsoft_app_invalid": 422,
        "account_device_code_unavailable": 409,
    }
)


_STATUS.update(
    dict.fromkeys(
        (
            "origin_repair_required",
            "workspace_identity_conflict",
            "cursor_revision_conflict",
            "directory_revision_conflict",
            "snapshot_revision_conflict",
            "draft_revision_conflict",
            "draft_incognito",
            "answer_state_revision_conflict",
            "answer_choice_taken",
            "answer_state_full",
            "board_full",
            "project_revision_conflict",
            "project_archived",
            "project_documents_full",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "workspace_path_denied",
            "folder_selection_denied",
            "path_denied",
            "workspace_read_hooks_unavailable",
        ),
        403,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "invalid_limit",
            "invalid_cursor",
            "invalid_template",
            "invalid_canvas",
            "invalid_setup",
            "folder_selection_required",
        ),
        422,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "conversation_unavailable",
            "change_set_unavailable",
            "page_unavailable",
            "artifact_type_unavailable",
        ),
        404,
    )
)
_STATUS.update(
    dict.fromkeys(
        ("resource_too_large", "preview_too_large", "preview_page_limit"), 413
    )
)
_STATUS.update(dict.fromkeys(("inspector_unavailable", "draft_save_failed"), 503))
_STATUS.update(
    dict.fromkeys(
        ("queue_revision_conflict", "queue_pending", "queue_requires_resume"), 409
    )
)
_STATUS.update({"queue_content_unavailable": 503, "queue_capacity": 413})
_STATUS.update({"profile_unavailable": 409, "profile_snapshot_unavailable": 503})
_STATUS.update(dict.fromkeys(("invalid_fields", "invalid_query"), 422))
_STATUS.update(
    {
        "import_expired": 410,
        "import_busy": 409,
        "import_applied": 409,
        "import_preview_stale": 409,
        "import_file_too_large": 413,
        "import_too_many_files": 422,
        "import_storage_full": 507,
        "import_storage_unavailable": 503,
        "import_model_unavailable": 503,
        "review_expired": 410,
        "review_busy": 409,
        "review_stale": 409,
        "review_backup_failed": 503,
        "review_storage_unavailable": 503,
    }
)
_STATUS.update(
    dict.fromkeys(
        (
            "goal_revision_conflict",
            "goal_review_stale",
            "goal_action_unavailable",
            "profile_revision_conflict",
            "profile_review_stale",
            "profile_slug_conflict",
            "profile_read_only",
        ),
        409,
    )
)
_STATUS.update(
    {
        "goal_library_too_large": 413,
        # A goal's check that can't be set (B3): it can't run here, the chat only allows checks that read,
        # or the conversation is a channel's.
        "goal_check_refused": 422,
        "goal_check_read_only": 422,
        "goal_check_unavailable": 422,
        "profile_library_too_large": 413,
        "receipt_unavailable": 404,
        "goal_operation_unconfirmed": 409,
        "profile_operation_unconfirmed": 409,
        "profile_mutation_rejected": 409,
    }
)
_STATUS.update(
    {
        "invalid_conversation_action": 422,
        "conversation_archive_unavailable": 409,
        "conversation_review_changed": 409,
        "conversation_transcript_changed": 409,
        "conversation_action_unconfirmed": 409,
        "conversation_export_unconfirmed": 409,
        "conversation_export_pdf_unavailable": 503,
        "conversation_export_too_large": 413,
        "conversation_state_unavailable": 503,
        "conversation_transcript_unavailable": 503,
    }
)
_STATUS.update(
    dict.fromkeys(
        (
            "developer_repository_revision_conflict",
            "developer_repository_outcome_uncertain",
            "developer_repository_action_unavailable",
            "git_status_unavailable",
            "developer_runtime_status_unavailable",
            "developer_worktree_status_unavailable",
            "sandbox_history_unavailable",
            "git_root_required",
            "clean_git_root_required",
            "dirty_git_root_required",
            "git_remote_required",
            "worktree_exists",
            "worktree_unavailable",
            "sandbox_busy_or_pending_import",
            "docker_sandbox_required",
            "git_push_failed",
            "pull_request_failed",
            "worktree_create_failed",
        ),
        409,
    )
)
_STATUS.update(
    {
        "invalid_developer_repository_command": 422,
        "invalid_branch_name": 422,
        "developer_repository_action_denied": 403,
        "git_read_hooks_unavailable": 403,
        "developer_repository_receipt_unavailable": 404,
        "no_recoverable_repository_delete_owner": 409,
        "use_workspace_setup": 409,
        "use_workspace_process_review": 409,
    }
)
_STATUS.update(
    {
        "desktop_only": 409,
        "backup_not_row_bot": 422,
        "backup_newer": 422,
        "backup_invalid": 422,
        "backup_too_large": 413,
        "backup_review_expired": 409,
        "backup_unavailable": 404,
        "backup_storage_unavailable": 503,
        "backup_storage_full": 507,
        "attachment_storage_full": 507,
        "data_job_running": 409,
        "custom_tool_draft_unavailable": 404,
        "custom_tool_unavailable": 404,
        "custom_tool_receipt_unavailable": 404,
        "custom_tool_revision_conflict": 409,
        "invalid_custom_tool_command": 422,
        "invalid_insight_command": 422,
        "insight_revision_conflict": 409,
        "insight_unavailable": 404,
        "insight_proposal_unavailable": 404,
        "insight_proposal_finished": 409,
        "insight_proposal_draft_only": 409,
        "insight_receipt_unavailable": 404,
        "learning_unavailable": 404,
        "invalid_learning_command": 422,
        "learning_revision_conflict": 409,
        "learning_off": 409,
        "learning_paused": 409,
        "learning_chat_not_used": 409,
        "learning_data_missing": 409,
        "learning_data_busy": 409,
        "learning_settings_unavailable": 409,
        "learning_save_unconfirmed": 503,
        "learning_receipt_unavailable": 404,
        "learning_nothing_to_train": 409,
        "learning_training_changed": 409,
        "learning_download_unavailable": 409,
        "learning_not_enough_disk": 409,
        "learning_download_busy": 409,
        "learning_download_changed": 409,
        "learning_version_changed": 409,
        "learning_version_busy": 409,
        "learning_compare_unavailable": 409,
        "learning_export_unavailable": 409,
        "learning_change_changed": 409,
        "learning_change_refused": 409,
        "learning_change_busy": 409,
        "learning_skill_changed": 409,
        "learning_skill_changed_in_use": 409,
        "learning_change_needs_more_work": 409,
        "learning_change_source_gone": 409,
        "learning_method_changed": 409,
        "learning_question_changed": 409,
        "learning_hugging_face_unavailable": 409,
        "learning_hugging_face_unreachable": 503,
        "learning_hugging_face_refused": 409,
        "learning_hugging_face_busy": 409,
        "learning_hugging_face_signed_out": 409,
        "learning_hugging_face_over_cap": 409,
        "learning_quote_changed": 409,
        "learning_licence_needed": 409,
        "learning_model_unavailable": 409,
        "learning_model_check_busy": 409,
        "learning_model_check_changed": 409,
        "learning_model_in_use": 409,
        "learning_engine_needed": 409,
        "invalid_plugin_lifecycle_command": 422,
        "plugin_marketplace_unavailable": 409,
        "plugin_marketplace_entry_unavailable": 404,
        "plugin_source_unavailable": 409,
        "plugin_source_unsupported": 409,
        "plugin_checksum_unavailable": 409,
        "plugin_already_installed": 409,
        "plugin_not_installed": 409,
        "plugin_update_unavailable": 409,
        "plugin_lifecycle_changed": 409,
        "plugin_lifecycle_receipt_unavailable": 404,
    }
)
_STATUS.update(
    {
        "invalid_browser_command": 422,
        "invalid_browser_url": 422,
        "browser_disabled": 403,
        "browser_navigation_denied": 403,
        "browser_unavailable": 503,
        # Show Row-Bot how (C3).
        "demo_private": 409,
        "demo_no_page": 409,
        "demo_browser_busy": 409,
        "demo_recording": 409,
        "demo_missing": 404,
        "demo_changed": 409,
        "demo_no_steps": 409,
        "demo_step_missing": 404,
        "narration_no_model": 409,
        "narration_unavailable": 503,
    }
)
_STATUS.update(
    {
        "invalid_computer_use_command": 422,
        "computer_use_local_only": 403,
        "computer_use_outcome_uncertain": 409,
    }
)
_STATUS.update(
    {"invalid_edit": 422, "element_unavailable": 409, "history_unavailable": 409}
)
_STATUS["invalid_preview_identity"] = 422
_STATUS.update(
    {
        "invalid_design_control": 422,
        "design_catalog_unavailable": 409,
        "design_catalog_too_large": 413,
        "design_review_unavailable": 409,
        "design_review_too_large": 413,
        "brand_website_unavailable": 422,
        "font_unavailable": 409,
    }
)
_STATUS["editing_record_too_large"] = 413
_STATUS.update(
    {
        "artifact_busy": 429,
        "artifact_design_unconfirmed": 409,
        "invalid_design_checkpoint": 409,
        "upload_unavailable": 409,
        "upload_identity_conflict": 409,
        "asset_unavailable": 404,
        "asset_type_unavailable": 415,
        "asset_content_unsafe": 422,
        "asset_too_large": 413,
        "asset_still_referenced": 409,
        "asset_already_on_page": 409,
        "asset_identity_conflict": 409,
        "design_preset_unavailable": 409,
        "design_preset_exists": 409,
        "design_preset_builtin": 409,
        "design_preset_logo_unavailable": 409,
        "design_finding_unavailable": 409,
    }
)
_STATUS.update(
    {
        "invalid_export": 422,
        "invalid_page_range": 422,
        "export_busy": 429,
        "export_conflict": 409,
        "export_incomplete": 409,
        "export_runtime_missing": 409,
        "export_expired": 410,
        "export_unavailable": 404,
        "export_storage_unavailable": 503,
        "export_capacity_reached": 413,
        "export_size_limit": 413,
    }
)
# Say to run (5.6): a phrase refused on save, with its plain reason; nothing is saved.
_STATUS.update(
    dict.fromkeys(
        (
            "say_to_run_invalid",
            "say_to_run_too_long",
            "say_to_run_filler",
            "say_to_run_end_voice",
            "say_to_run_answer",
            "say_to_run_run_control",
        ),
        422,
    )
)
_STATUS.update({"say_to_run_taken": 409, "voice_phrase_gone": 404})
_STATUS.update(
    dict.fromkeys(
        (
            "invalid_task_fields",
            "invalid_task_schedule",
            "task_schedule_too_often",
            "task_time_passed",
            "invalid_task_identity",
            "invalid_task_revision",
        ),
        422,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "task_revision_conflict",
            "task_creation_conflict",
            "task_advanced_edit_required",
            "task_delivery_review_required",
            "task_review_unsupported_fields",
            "task_delete_revision_conflict",
            "task_delete_review_required",
            "task_delivery_revision_conflict",
        ),
        409,
    )
)
_STATUS.update(
    {
        "task_not_found": 404,
        "task_metadata_too_large": 413,
        "task_schedule_unconfirmed": 503,
        "task_saved_read_unconfirmed": 503,
        "task_delete_schedule_unconfirmed": 503,
        "task_delivery_unconfirmed": 503,
    }
)
_STATUS.update(
    {
    }
)
_STATUS.update(
    {
        "invalid_task_settings": 422,
        "task_settings_profile_conflict": 409,
        "task_settings_profile_unavailable": 409,
        "task_settings_folder_unavailable": 409,
        "task_settings_model_unavailable": 409,
        "task_settings_unavailable": 409,
        "task_settings_too_large": 413,
        "task_settings_read_unconfirmed": 503,
        "task_webhook_unavailable": 409,
    }
)
_STATUS.update(
    {
        "invalid_share": 422,
        "share_review_changed": 409,
        "sharing_busy": 429,
        "sharing_incomplete": 409,
        "sharing_outcome_uncertain": 409,
        "channel_unavailable": 409,
        "recipient_unavailable": 409,
        "delivery_unavailable": 409,
        "sharing_media_limit": 413,
        "x_account_required": 409,
        "x_account_unavailable": 409,
        "interactive_publish_requires_all_pages": 422,
    }
)
_STATUS.update(
    {
        "task_run_not_found": 404,
        "task_run_metadata_unavailable": 503,
        "task_policy_unavailable": 409,
        "task_policy_revision_conflict": 409,
        "task_run_unconfirmed": 409,
    }
)
_STATUS["invalid_catalog_query"] = 422
_STATUS.update(
    {
        "invalid_skill_query": 422,
        "skill_catalog_expired": 410,
        "skill_catalog_changed": 409,
        "skill_preview_expired": 410,
        "skill_preview_changed": 409,
        "skill_preview_unavailable": 503,
        "skill_source_timeout": 504,
        "skill_command_conflict": 409,
        "skill_install_pending": 409,
        "skill_receipt_missing": 404,
        "skill_not_installed": 404,
        "skill_record_changed": 409,
        "skill_confirmation_required": 409,
        "invalid_skill_action": 422,
    }
)
_STATUS.update(
    dict.fromkeys(
        ("subscription_flow_unavailable", "subscription_recovery_unavailable"), 409
    )
)
_STATUS.update(dict.fromkeys(("subscription_busy", "subscription_capacity"), 429))
_STATUS.update(
    dict.fromkeys(
        (
            "subscription_uncertain",
            "subscription_review_invalid",
            "subscription_listener_active",
            "subscription_cancelled",
            "subscription_expired",
            "subscription_storage_unavailable",
            "subscription_callback_invalid",
            "subscription_denied",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "subscription_response_invalid",
            "subscription_endpoint_invalid",
            "subscription_listener_unavailable",
        ),
        503,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "mcp_runtime_identity_changed",
            "mcp_runtime_missing",
            "mcp_runtime_disabled",
            "mcp_runtime_recovery_required",
            "mcp_runtime_review_stale",
            "mcp_runtime_unconfirmed",
            "mcp_cleanup_incomplete",
        ),
        409,
    )
)
_STATUS["mcp_runtime_unavailable"] = 503
_STATUS.update(
    dict.fromkeys(
        (
            "runtime_installation_unavailable",
            "runtime_installation_unconfirmed",
            "runtime_installation_owner_unavailable",
            "runtime_installation_policy_changed",
            "runtime_plan_unavailable",
            "runtime_plan_changed",
            "runtime_review_changed",
            "runtime_installation_pending",
        ),
        409,
    )
)
_STATUS["runtime_installation_command_unavailable"] = 404
_STATUS["runtime_disk_full"] = 507
_STATUS["mcp_policy_unavailable"] = 409
_STATUS.update(dict.fromkeys(("mcp_catalog_unavailable", "mcp_catalog_stale"), 409))
_STATUS.update(dict.fromkeys(("knowledge_changed", "knowledge_outcome_uncertain"), 409))
_STATUS.update(
    {
        "invalid_monitor_query": 422,
        "invalid_dream_command": 422,
        "dream_changed": 409,
        "dream_disabled": 409,
        "dream_unavailable": 503,
        "dream_operation_unavailable": 404,
        "dream_outcome_uncertain": 409,
        "dream_failed": 503,
    }
)
_STATUS.update(
    dict.fromkeys(("knowledge_missing", "knowledge_operation_unavailable"), 404)
)
_STATUS["knowledge_unavailable"] = 503
_STATUS["knowledge_undo_expired"] = 410  # Undo of a forget-by-source ran out (30 days).
_STATUS["knowledge_forget_too_many"] = 413
_STATUS["knowledge_copy_not_deleted"] = 409  # A forget's kept copy is still there (its file is in use, say).
_STATUS.update(
    dict.fromkeys(
        (
            "wiki_changed",
            "wiki_disabled",
            "wiki_conflict_review_required",
            "wiki_outcome_uncertain",
            "wiki_conflict",
            "wiki_cancelled",
            "wiki_enumeration_incomplete",
            "wiki_note_not_deleted",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(("wiki_article_unavailable", "wiki_operation_unavailable"), 404)
)
_STATUS.update(dict.fromkeys(("invalid_wiki_query", "invalid_wiki_command"), 422))
_STATUS["wiki_scope_unavailable"] = 403
_STATUS.update(
    {
        "wiki_unavailable": 503,
        "wiki_source_unavailable": 503,
        "wiki_review_too_large": 413,
    }
)
_STATUS.update(
    dict.fromkeys(
        (
            "channel_review_stale",
            "channel_operation_unconfirmed",
            "channel_pairing_unconfirmed",
            "channel_revoke_unconfirmed",
            "channel_start_failed",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(("channel_operation_unavailable", "action_unavailable"), 404)
)
_STATUS["channel_status_unavailable"] = 503
# A worker plugin that was prepared meanwhile (B129).
_STATUS["plugin_environment_ready"] = 409
# "Send a test message to me" needs a running channel that knows the person.
_STATUS["channel_not_running"] = 409
_STATUS["channel_test_target_missing"] = 409
# A custom endpoint that did not answer a refresh or probe (B114), refused its key or has none,
# or whose address is on a hosted server's private network (H16).
_STATUS.update(
    dict.fromkeys(
        (
            "endpoint_unreachable",
            "endpoint_slow",
            "endpoint_key_rejected",
            "endpoint_key_missing",
            "endpoint_no_model_list",
            "endpoint_private_address",
            "endpoint_address_blocked",
        ),
        409,
    )
)
# "Enable in chat" (B130): the MCP tool isn't registered in this process.
_STATUS["native_mcp_unavailable"] = 409
# The Claude plan (H14, H15): Claude Code to install, or Claude's own sign-in.
_STATUS.update(
    dict.fromkeys(
        (
            "claude_code_missing",
            "claude_code_present",
            "claude_code_installing",
            "claude_sign_in_ended",
            "claude_sign_in_unavailable",
            "claude_sign_out_failed",
        ),
        409,
    )
)
_STATUS.update(dict.fromkeys(("invalid_plugin_query", "invalid_plugin_command"), 422))
_STATUS.update(
    dict.fromkeys(
        (
            "plugin_changed",
            "plugin_review_changed",
            "plugin_operation_unconfirmed",
            "plugin_configuration_unconfirmed",
            "plugin_enablement_unconfirmed",
            "plugin_runtime_unavailable",
            "plugin_setup_or_test_required",
            "disable_plugin_to_configure",
            "plugin_already_disabled",
            "plugin_lifecycle_worker_unavailable",
        ),
        409,
    )
)
_STATUS.update({"plugin_not_found": 404, "plugin_catalog_unavailable": 503})
_STATUS.update(
    dict.fromkeys(
        (
            "invalid_skill_query",
            "invalid_skill_command",
            "invalid_skill_fields",
            "invalid_skill_import",
            "invalid_skill_target",
        ),
        422,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "skill_revision_conflict",
            "skill_exists",
            "skill_proposal_changed",
            "skill_outcome_uncertain",
        ),
        409,
    )
)
_STATUS.update(dict.fromkeys(("skill_missing", "skill_operation_unavailable"), 404))
# "Save as a skill" (C1): an offer gone or settled, a draft already being written, a chat that is
# or was incognito, a reply with no steps, the chat's model unavailable, or a draft refused.
_STATUS.update(
    {
        "skill_offer_missing": 404,
        "skill_offer_changed": 409,
        "skill_draft_busy": 409,
        "skill_draft_private": 409,
        "skill_draft_payment": 409,
        "skill_draft_no_steps": 409,
        "skill_draft_unavailable": 503,
        "skill_draft_failed": 422,
        "skill_draft_refused": 422,
        "skill_draft_secret": 422,
    }
)
_STATUS.update(
    {
        "skill_unavailable": 503,
        "skill_proposals_unavailable": 503,
        "skills_response_too_large": 413,
    }
)
_STATUS["relation_changed"] = 409
_STATUS.update(
    dict.fromkeys(
        (
            "invalid_relation_page",
            "invalid_relation_command",
            "invalid_relation_type",
            "relation_type_too_vague",
            "invalid_relation_target",
        ),
        422,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "invalid_knowledge_target",
            "invalid_knowledge_command",
            "invalid_knowledge_fields",
        ),
        422,
    )
)
_STATUS["invalid_subscription_options"] = 422
_STATUS.update(
    dict.fromkeys(
        ("invalid_buddy_command", "invalid_buddy_preferences", "invalid_hatch_request"),
        422,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "buddy_config_unavailable",
            "buddy_revision_conflict",
            "buddy_cursor_changed",
            "buddy_pack_unavailable",
            "buddy_review_changed",
            "buddy_outcome_uncertain",
            "buddy_policy_changed",
            "buddy_policy_unavailable",
            "buddy_account_unavailable",
            "buddy_action_blocked",
            "buddy_tool_unavailable",
            "buddy_tool_policy_denied",
            "buddy_media_capability_unavailable",
            "buddy_image_model_cannot_edit",
            "buddy_image_model_unsupported",
            "buddy_data_policy_denied",
            "hatch_source_changed",
            "hatch_job_unavailable",
            "hatch_worker_unavailable",
        ),
        409,
    )
)
_STATUS.update(
    {
        "buddy_command_unavailable": 404,
        "buddy_asset_unavailable": 404,
        "buddy_pack_limit": 413,
    }
)
_STATUS["file_review_conflict"] = 409
_STATUS.update({"file_revision_conflict": 409, "edit_recovery_conflict": 409})
_STATUS.update(
    {
        "workspace_undo_not_admitted": 404,
        "workspace_undo_unavailable": 404,
        "workspace_undo_review_changed": 409,
        "change_set_unavailable": 404,
        "change_set_already_reverted": 409,
        "change_set_revision_conflict": 409,
        "workspace_undo_proof_unavailable": 409,
        "workspace_undo_too_large": 413,
        "workspace_undo_approval_required": 409,
        "workspace_undo_unconfirmed": 409,
    }
)
_STATUS.update(
    {
        "workspace_import_unavailable": 404,
        "workspace_import_not_admitted": 404,
        "workspace_import_review_changed": 409,
        "sandbox_change_unavailable": 404,
        "sandbox_change_revision_conflict": 409,
        "sandbox_change_already_imported": 409,
        "sandbox_patch_unavailable": 409,
        "sandbox_import_format_unavailable": 409,
        "sandbox_import_too_large": 413,
    }
)
_STATUS["invalid_subscription_probe"] = 422
_STATUS.update(
    dict.fromkeys(
        ("subscription_probe_review_invalid", "subscription_probe_unconfirmed"), 409
    )
)
_STATUS["subscription_probe_limit"] = 413
_STATUS.update(
    dict.fromkeys(("invalid_document_target", "invalid_document_command"), 422)
)
_STATUS.update(
    dict.fromkeys(("invalid_document_queue", "invalid_document_control"), 422)
)
_STATUS["invalid_document_upload"] = 422
_STATUS.update({"document_upload_timeout": 408, "document_upload_closed": 409})
_STATUS["invalid_document_processing"] = 422
_STATUS["document_processing_denied"] = 403
_STATUS.update(
    dict.fromkeys(
        (
            "document_processing_unavailable",
            "document_processing_uncertain",
            "document_processing_authority_unavailable",
            "document_processing_authority_changed",
            "document_processing_proof_unavailable",
            "document_processing_policy_changed",
            "document_processing_policy_unavailable",
            "document_processing_model_unavailable",
            "document_processing_search_key_missing",
            "document_processing_search_model_missing",
            "document_processing_reasoning_unavailable",
            "document_processing_worker_unavailable",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(("document_upload_unavailable", "document_upload_uncertain"), 409)
)
_STATUS.update(
    dict.fromkeys(
        (
            "document_queue_unavailable",
            "document_queue_changed",
            "document_control_unavailable",
            "document_removal_pending",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "document_review_unavailable",
            "document_review_changed",
            "document_operation_unavailable",
            "document_outcome_uncertain",
            "document_action_rejected",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "subscription_options_review_invalid",
            "subscription_options_unconfirmed",
        ),
        409,
    )
)
_STATUS.update(
    {
        "invalid_model_selection": 422,
        "model_configuration_unavailable": 409,
        # A send whose model isn't ready (signed out, not running): unlisted, it read "Part of Row-Bot isn't responding".
        "model_configuration_required": 409,
        "model_settings_unavailable": 503,
        "command_metadata_unavailable": 503,
        "provider_settings_unavailable": 503,
        "provider_credential_unconfirmed": 409,
        "provider_key_not_removed": 409,
        "provider_recovery_unavailable": 409,
        "invalid_api_key": 422,
        "provider_unavailable": 404,
    }
)
_STATUS.update(
    {
        "mcp_configuration_unavailable": 503,
        "mcp_configuration_unconfirmed": 409,
        "mcp_configuration_recovery_required": 409,
        "mcp_server_collision": 409,
        "invalid_query": 422,
        "provider_configuration_unavailable": 503,
        "invalid_provider_configuration": 422,
        "invalid_provider_endpoint_url": 422,
        "invalid_provider_extra_body": 422,
        "provider_endpoint_identity_conflict": 409,
    }
)
_STATUS.update(
    {
        "voice_session_busy": 429,
        "voice_service_busy": 503,
        "voice_session_expired": 410,
        "whisper_model_missing": 409,
        "sensevoice_unavailable": 409,
        "speech_model_missing": 409,
        "cloud_key_missing": 409,
        "cloud_voice_failed": 503,
        "cloud_speech_failed": 503,
        "speech_engine_closed": 503,
        "voice_provider_unavailable": 409,
        "audio_decode_unavailable": 503,
        "unsupported_audio_type": 415,
        "empty_audio": 422,
        "malformed_audio": 422,
        "audio_duration_invalid": 422,
        "audio_decode_timeout": 408,
        "audio_receive_timeout": 408,
        "transcript_too_large": 413,
        "voice_operation_failed": 503,
        "voice_rate_limited": 429,
        "kokoro_model_missing": 409,
        "nothing_to_read": 422,
        "voice_language_unspoken": 422,
        "wake_word_off": 409,
        "wake_model_missing": 409,
    }
)
_STATUS.update(
    dict.fromkeys(
        (
            "voice_run_changed",
            "voice_output_consumed",
            "voice_output_unavailable",
            "voice_event_consumed",
            "realtime_credential_expired",
        ),
        409,
    )
)
_STATUS.update(
    {
        "voice_exchange_consumed": 409,
        "voice_policy_changed": 409,
        "invalid_voice_sdp": 422,
        "voice_sdp_too_large": 413,
        "realtime_exchange_timeout": 504,
        "invalid_voice_event": 422,
        "voice_event_too_large": 413,
        "voice_output_too_large": 413,
        "voice_session_limit": 429,
        "realtime_auth_unavailable": 409,
        "realtime_quota_or_rate_limit": 429,
        "realtime_provider_unavailable": 503,
        "realtime_credential_unavailable": 503,
        "realtime_key_missing": 409,
    }
)
_STATUS.update(
    {
        "workspace_name_invalid": 422,
        "clone_source_invalid": 422,
        "workspace_creation_denied": 403,
        "workspace_registration_failed": 503,
    }
)
_STATUS.update(
    dict.fromkeys(("process_command_invalid", "process_cursor_invalid"), 422)
)
_STATUS.update(
    dict.fromkeys(
        (
            "process_review_stale",
            "process_start_unconfirmed",
            "process_cleanup_unconfirmed",
            "process_cleanup_incomplete",
            "process_history_incomplete",
            "process_owner_lost",
            "process_recovery_unavailable",
            "process_containment_unavailable",
            "sandbox_process_unavailable",
            "process_admission_failed",
        ),
        409,
    )
)
_STATUS.update(
    {
        "process_policy_denied": 403,
        "process_unavailable": 404,
        "recording_unavailable": 404,
        "recording_not_kept": 409,
        "recording_no_room": 507,
        "recording_cut_short": 409,
        "recording_too_large": 413,
        "recording_not_saved": 409,
        "local_address_unavailable": 404,
        "video_edit_unavailable": 404,
        "video_project_unavailable": 404,
        "video_project_stale": 409,
        "video_project_invalid": 422,
        "video_project_needs_ffmpeg": 409,
        "video_project_not_made": 409,
        "video_project_asks_voice": 409,
        "video_brand_invalid": 422,
        "row_bot_sandbox_unavailable": 404,
        "wait_unavailable": 404,
        # A watch (B4): a command that needs the approval card goes to the model; a private page, a full set of
        # watches, a bad interval; one at its 7 days, or paused for Check now.
        "watch_needs_approval": 409,
        "watch_page_refused": 422,
        "watch_limit": 409,
        "watch_invalid": 422,
        "watch_lifetime_max": 409,
        "watch_paused": 409,
        "row_bot_sandbox_refused": 409,
        # Save would restart a sandbox while one of its chats works: the person is asked first.
        "row_bot_sandbox_busy": 409,
        "sent_file_unavailable": 404,
        "sent_file_expired": 410,
        "sent_files_gone": 409,
        # The workspace root's folder browser (F19) and a clone's network check.
        "workspace_folder_refused": 403,
        "workspace_folder_unavailable": 404,
        "workspace_folder_root": 422,
        "clone_blocked": 403,
        "clone_confirmation_required": 409,
        # Prepare sandbox and the sandbox image (F18).
        "sandbox_unavailable": 404,
        "sandbox_job_unavailable": 404,
        "sandbox_docker_required": 409,
        "sandbox_nothing_to_install": 409,
        "sandbox_runtime_unavailable": 409,
        "sandbox_prepare_blocked": 403,
        "process_history_unavailable": 503,
        "process_limit": 429,
    }
)
_STATUS.update(
    dict.fromkeys(
        (
            "workspace_destination_exists",
            "workspace_destination_not_empty",
            "workspace_recovery_conflict",
            "workspace_creation_unconfirmed",
        ),
        409,
    )
)
_STATUS.update(
    dict.fromkeys(
        (
            "invalid_queue_text",
            "invalid_submission_id",
            "invalid_queue_page",
            "invalid_queue_cursor",
        ),
        422,
    )
)


# An MCP Registry listing that changed or went away since the person saw it (B405): a 409 in words, never a 503.
_STATUS.update(dict.fromkeys(('registry_entry_removed', 'registry_recipe_changed', 'registry_recipe_unsupported',
                              'registry_identity_missing'), 409))
_STATUS.update(dict.fromkeys(('plan_changed', 'plan_unsupported', 'plan_not_resumable', 'invalid_access_preset', 'invalid_integration_query', 'invalid_mcp_auth', 'invalid_mcp_target', 'mcp_auth_busy', 'mcp_auth_callback_invalid', 'mcp_auth_callback_unavailable', 'mcp_auth_configuration_changed', 'mcp_auth_connection_unavailable', 'mcp_auth_denied', 'mcp_auth_expired', 'mcp_auth_flow_unavailable', 'mcp_auth_not_completed', 'mcp_auth_state_invalid', 'mcp_oauth_http_required', 'mcp_auth_endpoint_invalid', 'mcp_auth_issuer_mismatch', 'mcp_auth_origin_mismatch', 'mcp_auth_redirect_refused', 'mcp_credentials_endpoint_changed', 'mcp_credentials_too_large', 'mcp_credentials_unavailable', 'invalid_credential_reference', 'mcp_durable_storage_required', 'mcp_sign_in_required', 'mcp_package_recipe_unsupported', 'mcp_package_install_scripts_unsupported', 'mcp_package_locked_dependencies_required', 'mcp_package_integrity_required', 'mcp_package_integrity_changed', 'mcp_package_invalid', 'mcp_package_node_required', 'mcp_package_preparation_required', 'mcp_package_preview_capacity', 'mcp_package_preview_expired', 'mcp_package_source_invalid', 'mcp_package_too_large', 'mcp_package_unreadable', 'package_link_or_collision', 'unsafe_package_path', 'hermes_recipe_unsupported', 'package_download_too_large', 'package_preview_changed', 'package_preview_expired', 'package_source_not_supported', 'package_source_removed', 'plugin_child_owned', 'plugin_child_parent_owned', 'plugin_child_source_immutable', 'plugin_mcp_state_unavailable', 'plugin_package_state_unavailable'), 409))
# An address pasted back to finish a sign-in from another device: not that address, another sign-in's, already
# used, or its sign-in has ended.
_STATUS.update({"mcp_auth_address_invalid": 422, "mcp_auth_address_other": 409, "mcp_auth_address_used": 409,
                "mcp_auth_address_expired": 409})

_STATUS.update(dict.fromkeys(('integration_link_unsupported', 'invalid_upload', 'unsupported_upload', 'unsafe_upload',
                              'bundle_signature_invalid', 'bundle_unsupported'), 422))
_STATUS['upload_too_large'] = 413
# An answer that doesn't fit Row-Bot's question, or answers sent for an approval (N4).
_STATUS['question_answer_invalid'] = 422
_STATUS['approval_edit_invalid'] = 422
_STATUS['media_unavailable'] = 404
_STATUS['scheduled_post_unavailable'] = 404
_STATUS['scheduled_post_invalid'] = 422
_STATUS['app_not_connected'] = 409  # A workflow template whose app is not connected yet.
# Pages (N5): gone, not valid, too big, written to too often, or nothing to send.
_STATUS.update({"chat_page_unavailable": 404, "chat_page_invalid": 422, "chat_page_too_large": 413,
                "chat_page_rate_limited": 429, "chat_page_nothing_to_send": 409})
# App views in chat: each reaches the client as itself (unlisted, every one read "Part of Row-Bot isn't responding").
_STATUS.update({"views_off": 403, "view_tool_refused": 403, "view_tool_denied": 403, "view_rate_limited": 429,
                "view_busy": 409, "view_unavailable": 409, "view_tool_failed": 502})

# Codes a problem may carry without an entry in _STATUS (the status comes
# from the raised error, else 409).
_KNOWN_CODES = frozenset(
    {
        "revision_conflict",
        "idempotency_mismatch",
        "idempotency_expired",
        "approval_expired",
        "approval_already_resolved",
        "cursor_expired",
        "not_found",
        "invalid_command",
        "payload_too_large",
        "rate_limited",
        "protocol_incompatible",
        "authentication_required",
        "session_expired",
        "origin_rejected",
        "action_denied",
        "capability_revoked",
        "dependency_unavailable",
        "operation_uncertain",
        "operation_pending",
        "operation_cut_short",
        "channel_test_cut_short",
        "custom_tool_test_cut_short",
        "push_cut_short",
        "pull_request_cut_short",
        "generation_active",
        "generation_not_steerable",
        "model_selection_required",
        "subscription_in_use",
        "checkpoint_unavailable",
        "upload_expired",
        "upload_incomplete",
        "model_selection_mismatch",
        "invalid_resource",
    }
)


def public_problem_codes() -> dict[str, int]:
    """Every code a problem response can carry, with its default status.

    The client's error catalog must describe each one; the contract generator
    publishes this list so a client test can enumerate it.
    """
    codes = {code: 409 for code in _KNOWN_CODES}
    codes.update(_STATUS)
    codes["dependency_unavailable"] = _STATUS.get("dependency_unavailable", 503)
    return dict(sorted(codes.items()))


class ProtocolRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        original = super().get_route_handler()

        async def safe_handler(request: Request) -> Response:
            try:
                return await original(request)
            except (RequestValidationError, ValidationError):
                return problem(ProtocolError("invalid_command", 422))
            except Exception as exc:
                return problem(exc)

        return safe_handler


def _is_sandbox() -> bool:
    from row_bot.sandboxes import is_sandbox

    return is_sandbox()


def _raised_by(exc: BaseException) -> str:
    """What went wrong and where, for the log: the error's type and its last place in Row-Bot, never its message."""
    seen = {id(exc)}  # Errors can name each other as cause: stop at the first one met again.
    while (cause := exc.__cause__ or exc.__context__) is not None and id(cause) not in seen:
        exc = cause
        seen.add(id(exc))
    places = traceback.extract_tb(exc.__traceback__)
    own = [place for place in places if "row_bot" in Path(place.filename).parts] or places
    return f"{type(exc).__name__} at {Path(own[-1].filename).name}:{own[-1].lineno}" if own else type(exc).__name__


def problem(exc: Exception) -> JSONResponse:
    code = getattr(exc, "code", "dependency_unavailable")
    # Retained readers use exact ValueError codes; never expose arbitrary messages.
    if isinstance(exc, ValueError) and (str(exc) in _STATUS or str(exc) in _KNOWN_CODES):
        code = str(exc)
    # Only codes are public. Never interpolate exceptions or validator input.
    if code not in _KNOWN_CODES and code not in _STATUS:
        # The code alone, never the message: it names the missing mapping.
        logger.warning("Unmapped error code %r from %s", code, type(exc).__name__)
        code = "dependency_unavailable"
    elif code == "dependency_unavailable":
        logger.warning("A request ended with %s: %s", code, _raised_by(exc))
    status = getattr(
        exc,
        "status",
        _STATUS.get(code, 503 if code == "dependency_unavailable" else 409),
    )
    revision = getattr(exc, "revision", getattr(exc, "current_revision", None))
    revision = str(revision) if revision is not None else None
    if revision is not None and not 1 <= len(revision) <= 128:
        revision = None
    envelope = Problem(
        type=f"urn:row-bot:error:{code}",
        title=code.replace("_", " ").capitalize(),
        status=status,
        code=code,
        request_id=uuid4(),
        current_revision=revision,
        retryable=status in {429, 503},
        recovery="reload_then_review"
        if status == 409
        else "authenticate"
        if status == 401
        else "update_client"
        if status == 426
        else "retry"
        if status in {429, 503}
        else "none",
    )
    return JSONResponse(
        envelope.model_dump(mode="json", exclude_none=True),
        status_code=status,
        media_type="application/problem+json",
        headers=HEADERS,
    )


def _wire(model: Any, value: Any, *, status_code: int = 200) -> JSONResponse:
    # Validate the *outgoing* closed record, including UUID wire strings. Unknown
    # internal fields fail closed rather than leaking through JSONResponse.
    try:
        record = model.model_validate_json(json.dumps(value))
    except (ValueError, ValidationError, TypeError) as exc:
        # Only the record's name and the failing fields: never their values.
        fields = sorted({".".join(map(str, error["loc"])) for error in exc.errors()}) if isinstance(
            exc, ValidationError) else []
        logger.warning("Outgoing %s failed its schema (%s)", getattr(model, "__name__", "record"),
                       ", ".join(fields[:5]) or type(exc).__name__)
        raise ProtocolError("dependency_unavailable", 503) from None
    return JSONResponse(
        record.model_dump(mode="json", exclude_unset=True),
        status_code=status_code,
        headers=HEADERS,
    )


async def _body(request: Request, model, maximum: int = JSON_LIMIT):
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise ProtocolError("invalid_command", 422)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > maximum:
            raise ProtocolError("payload_too_large", 413)
        data.extend(chunk)
    try:
        return model.model_validate_json(bytes(data))
    except (ValidationError, ValueError):
        raise ProtocolError("invalid_command", 422) from None


def result_from_loop(pending: Coroutine[Any, Any, Any], loop: asyncio.AbstractEventLoop, *, waits: int = 30,
                     each: float = 0.5) -> Any:
    """What ``pending`` answers on the server's loop, waited for on a worker thread: 15 s of a busy server.

    Counted in short waits rather than by the clock, so a computer that stood still meanwhile (asleep, or out of
    memory) still gives the loop its time. A server that closes ends the wait at once. No answer is a refusal.
    """
    if not loop.is_running():
        pending.close()
        raise ProtocolError("authentication_required", 401)
    try:
        future = asyncio.run_coroutine_threadsafe(pending, loop)
    except BaseException:
        pending.close()
        raise
    try:
        for _ in range(waits):
            if concurrent.futures.wait([future], timeout=each).done:
                return future.result()
            if not loop.is_running():
                raise ProtocolError("authentication_required", 401)
        raise TimeoutError("The server's loop gave no answer")
    finally:
        future.cancel()  # Nothing, once it has answered.


async def _context(request: Request, *, reuse: bool = False) -> AccessContext:
    """The request's access, checked again. ``reuse``, for a check that delivers nothing: this request's
    last check, while under a second old (P9)."""
    context = request.scope.get(ACCESS_CONTEXT_SCOPE_KEY)
    validate = request.scope.get("row_bot_revalidate_access")
    if validate is not None:
        context = await validate(reuse=reuse)
    if not isinstance(context, AccessContext) or not context.authenticated:
        raise ProtocolError("authentication_required", 401)
    if request.headers.get("origin") is not None and not request_origin_matches(
        context, request.scope
    ):
        raise ProtocolError("origin_rejected", 403)
    return context


def cached_choices() -> dict:
    """Read existing caches/catalogues; opening a client never refreshes a provider."""
    from row_bot.providers.client_status import catalog_is_stale, picker_choices
    from row_bot.providers.model_visibility import annotate, withheld
    from row_bot.tools import registry as tool_registry
    from row_bot.plugins import registry as plugin_registry, state as plugin_state
    from row_bot.mcp_client.runtime import get_catalog_snapshot

    from row_bot.application.provider_default_model import read_default_model
    from row_bot.providers.config import ProviderConfigError

    # The composer offers the Brain picker's list, judged by the same rule, with
    # each person's stars marked; the main model is always in it, starred or not.
    try:
        main_model = read_default_model().selection_ref or ""
    except ProviderConfigError:
        # model_settings.json can't be read: the list still opens, without it.
        main_model = ""
    models = annotate(
        (
            {
                "provider_id": option["provider_id"],
                "model_ref": option["selection_ref"],
                "label": option["label"],
                "available": option["available"],
                "unavailable_reason": option["unavailable_reason"],
                "billing": option["billing"],
                "execution_location": option.get("execution_location", "unknown"),
                "chat_only": bool(option.get("chat_only")),
                # Learning (preview, D11): a personal-model version, tagged Personal in the picker.
                "personal": withheld(option["provider_id"], option["selection_ref"]),
            }
            for option in picker_choices("chat", main_model)
        ),
        key="model_ref",
    )
    capabilities = []

    def add(identifier: str, enabled: bool, destructive: bool) -> None:
        capabilities.append(
            {
                "id": identifier,
                "available": enabled,
                "requires_approval": destructive,
                "unavailable_reason": None if enabled else "unavailable",
            }
        )

    for tool in tool_registry.get_all_tools():
        add(
            tool.name,
            tool_registry.is_enabled(tool.name),
            bool(tool.destructive_tool_names),
        )
    for manifest in plugin_registry.get_loaded_manifests():
        for tool in plugin_registry.get_plugin_tools(manifest.id):
            # Parent capability IDs preserve native aliases in the execution
            # registry; metadata reads never invoke plugin as_langchain_tools.
            add(
                tool.name,
                plugin_state.is_plugin_enabled(manifest.id),
                bool(tool.destructive_tool_names),
            )
    for tools in get_catalog_snapshot().values():
        for tool in tools:
            add(
                tool["prefixed_name"],
                bool(tool["enabled"]),
                bool(tool["requires_approval"]),
            )
    return {
        "models": models,
        "capabilities": capabilities,
        "catalog_stale": catalog_is_stale(),
    }


def create_router(
    service: Any,
    security: ClientSecurity,
    *,
    choices: Callable[[], dict] = cached_choices,
    folder_selections: Any = None,
) -> APIRouter:
    from row_bot.application.attachments import AttachmentUploads

    uploads = AttachmentUploads(clock=security.clock)
    from row_bot.application.mcp_runtime_installation import (
        McpRuntimeInstallationService,
    )

    runtime_installations = McpRuntimeInstallationService()
    voice_workers: set[asyncio.Task] = set()
    document_workers: set[asyncio.Task] = set()
    terminal_clients: dict[str, Any] = {}
    terminal_clients_lock = threading.RLock()

    def voice_worker_finished(worker: asyncio.Task) -> None:
        voice_workers.discard(worker)
        try:
            worker.result()
        except BaseException:
            # The request owns the safe response; observe abandoned failures
            # without logging private transcription or service error content.
            pass

    if folder_selections is None:
        from row_bot.application.folder_selections import FolderSelections

        folder_selections = FolderSelections(clock=security.clock)

    @asynccontextmanager
    async def upload_lifespan(app: FastAPI) -> Any:
        async def expire_uploads() -> None:
            while True:
                await asyncio.sleep(30)
                await asyncio.to_thread(uploads.expire)
                # Archives sent to restore from: expired ones, and an earlier run's.
                from row_bot.application.client_data_backup import (
                    expire_uploads as expire_backup_uploads,
                )

                await asyncio.to_thread(expire_backup_uploads)
                # Abandoned memory imports (never loaded: none was started).
                memory_imports = sys.modules.get("row_bot.application.memory_import")
                if memory_imports is not None:
                    await asyncio.to_thread(memory_imports.sweep)
                memory_reviews = sys.modules.get("row_bot.application.memory_review")
                if memory_reviews is not None:
                    await asyncio.to_thread(memory_reviews.sweep)

        cleanup = asyncio.create_task(expire_uploads(), name="client-upload-expiry")
        try:
            yield
        finally:
            cleanup.cancel()
            security.clear_worker_validations()
            try:
                await cleanup
            except asyncio.CancelledError:
                pass
            # On a thread: a request may hold what these three wait for while its own check waits for this loop,
            # and the server then stood still, closing, until that check gave up (15 s).
            await asyncio.to_thread(uploads.close)
            # Never loaded means no archive was sent to restore from.
            data_backups = sys.modules.get("row_bot.application.client_data_backup")
            if data_backups is not None:
                data_backups.close_uploads()
            memory_imports = sys.modules.get("row_bot.application.memory_import")
            if memory_imports is not None:
                await asyncio.to_thread(memory_imports.close_batches)
            memory_reviews = sys.modules.get("row_bot.application.memory_review")
            if memory_reviews is not None:
                await asyncio.to_thread(memory_reviews.close_runs)
            with terminal_clients_lock:
                closing_terminals = tuple(terminal_clients.values())
                terminal_clients.clear()
            for terminal_client in closing_terminals:
                terminal_client.disconnect()
            # Claude's sign-in never outlives the server (never opened: never loaded).
            claude_sign_in = sys.modules.get("row_bot.providers.claude_sign_in")
            if claude_sign_in is not None:
                await asyncio.to_thread(claude_sign_in.close_claude_sign_ins)
            if not await asyncio.to_thread(runtime_installations.close):
                logger.warning(
                    "Managed runtime shutdown has admitted work still stopping"
                )
            transport = getattr(service, "dictation", None)
            if transport is not None:
                transport.close()
            if voice_workers:
                await asyncio.wait(tuple(voice_workers), timeout=5.0)
            if document_workers:
                await asyncio.wait(tuple(document_workers), timeout=5.0)
                if document_workers:
                    logger.warning(
                        "Document upload shutdown has admitted work still stopping"
                    )
            if transport is not None and not transport.close():
                logger.warning(
                    "Client dictation shutdown has admitted work still stopping"
                )

    router = APIRouter(
        prefix="/api/v1", route_class=ProtocolRoute, lifespan=upload_lifespan
    )

    async def session(request: Request, *, lane: str = "query") -> Any:
        # A route's first check, just after admission's: it delivers nothing, so admission's answer serves.
        context = await _context(request, reuse=True)
        current = security.session(
            context,
            request.headers.get("x-client-session", ""),
            request.headers.get("x-csrf-token", ""),
        )
        security.rate(current, lane)
        return current

    async def integration_owner(request: Request) -> str:
        """Durable principal identity; every effect still validates its session.

        Row-Bot has one owner, so each of their signed-in devices is the same
        principal: a change started on one can be read or finished on another.
        """
        context = await _context(request)
        if not context.authenticated:
            raise ProtocolError("authentication_required", 401)
        return security.instance_id

    def on_this_computer(context: AccessContext) -> bool:
        """The desktop app on the computer Row-Bot runs on (not a permission).

        Every signed-in device has the owner's full authority. Only what has to
        happen on this computer's own screen (a native window, picker or
        terminal, the file manager, its browser, Computer Use) needs it.
        """
        return context.is_local_owner and context.direct_loopback

    def require_this_computer(context: AccessContext) -> None:
        if not on_this_computer(context):
            raise ProtocolError("desktop_only", 409)

    async def call(method: Callable, *args: Any, **kwargs: Any) -> Any:
        from row_bot.runtime.admissions import work

        return await asyncio.to_thread(work, method, *args, **kwargs)

    async def readable_conversation(conversation_id: str) -> None:
        await call(service._metadata, conversation_id)
        from row_bot.runtime import admissions

        if admissions.deletion_state(conversation_id) != "active":
            raise ProtocolError("conversation_deleting", 409)

    def dispatch_validation(request: Request, current: Any) -> Callable[[], None]:
        loop = asyncio.get_running_loop()

        def validate() -> None:
            latest = result_from_loop(_context(request), loop)
            security.session(latest, current.id, current.csrf)

        return validate

    async def respond(
        request: Request, model: Any, value: Any, *, status_code: int = 200
    ) -> JSONResponse:
        # Query work can wait on a store lock too. Revoke delivery if authority
        # changed while the worker was reading, even for an idempotent replay.
        latest = await _context(request)
        if request.headers.get("x-client-session"):
            security.session(
                latest,
                request.headers["x-client-session"],
                request.headers.get("x-csrf-token", ""),
            )
        return _wire(model, value, status_code=status_code)

    @router.post("/handshake")
    async def handshake(request: Request) -> JSONResponse:
        context = await _context(request)
        if not request_origin_matches(context, request.scope):
            raise ProtocolError("origin_rejected", 403)
        body = await _body(request, Handshake, 16384)
        if (
            body.protocol_major != 1
            or body.minimum_minor > 0
            or body.maximum_minor < body.minimum_minor
        ):
            raise ProtocolError("protocol_incompatible", 426)
        build = body.client_build.strip().lower()
        if build.startswith("row-bot-client-v"):
            try:
                build_major = int(
                    build.removeprefix("row-bot-client-v").split("/", 1)[0]
                )
            except ValueError:
                raise ProtocolError("protocol_incompatible", 426) from None
            if build_major < 2:
                raise ProtocolError("protocol_incompatible", 426)
            compatibility = "current" if build_major == 2 else "newer"
        else:
            compatibility = "unknown"
        current = security.handshake(
            context,
            session_id=str(body.client_session_id) if body.client_session_id else None,
            group_id=str(body.client_group_id) if body.client_group_id else None,
        )
        from row_bot.application import live_updates

        # Read under the revisions' own lock, so it never tears against a publish.
        current.live_baseline = live_updates.live_updates.frame()
        security.rate(current, "query")
        discovery = await call(choices)
        local_owner = on_this_computer(context)
        if not local_owner:
            discovery = {
                **discovery,
                "capabilities": [
                    {
                        **item,
                        "available": False,
                        "unavailable_reason": "unavailable",
                    }
                    if item["id"] == "computer_use"
                    else item
                    for item in discovery["capabilities"]
                ],
            }
        # Where Row-Bot runs, from this browser's side (U7): "this computer" only when it is.
        from row_bot.hosting import hosted_by, request_place
        from row_bot.server_memory import limit_bytes
        from row_bot import appearance

        kind = request_place(not local_owner)
        host = hosted_by() if kind == "hosted" else None
        place = {"kind": kind, "host_name": host.name if host else None}
        # The native bridge is a person's window: only a signed-in one gets its token.
        native_window = local_owner and context.may_act
        native_attestation = (
            security.issue_native_attestation(current) if native_window else None
        )
        return await respond(
            request,
            dto.HandshakeView,
            {
                "protocol_version": PROTOCOL_VERSION,
                "minimum_client_version": "1.0",
                "instance_id": security.instance_id,
                "server_epoch": service.server_epoch,
                "client_session_id": current.id,
                "client_group_id": current.group_id,
                "csrf_token": current.csrf,
                "authentication_kind": context.authentication_kind,
                "may_act": context.may_act,
                "client_compatibility": compatibility,
                "application_capabilities": [
                    *_APPLICATION_CAPABILITIES,
                    *(_LOCAL_APPLICATION_CAPABILITIES if local_owner else ()),
                    # A known host runs this Row-Bot (H13): its first chat and phone card (U3, U10).
                    *(("hosted",) if _hosted() else ()),
                    # Row-Bot's own Docker container: model servers run on the computer around it.
                    *(("docker",) if _in_docker() else ()),
                    # Settings › Payments, only in a build with the Payments preview.
                    *(("payments",) if _payments_preview() else ()),
                ],
                "presentation_capabilities": sorted(
                    set(body.presentation_features) & _PRESENTATION_FEATURES
                ),
                "policy_revision": security.policy_revision,
                "session_ttl_seconds": max(0, int(current.expires - security.clock())),
                # Most saved times are this computer's wall clock without an offset; a device
                # in another timezone reads them with this (B341).
                "server_utc_offset_minutes": round(
                    datetime.now().astimezone().utcoffset().total_seconds() / 60
                ),
                # A new schedule keeps its times in this zone unless another is chosen (N9).
                "server_timezone": _schedule_zone_name(),
                "sandbox": _is_sandbox(),
                "place": place,
                "memory_limit_bytes": limit_bytes(),
                "appearance": appearance.load(),
                "native_adapter": {
                    "available": native_window,
                    "proof_required": True,
                    "instance_id": security.instance_id if native_window else None,
                    "attestation": native_attestation,
                },
                "limits": dto.Limits().model_dump(),
                **discovery,
            },
        )

    def require_native_local(request: Request, context: AccessContext) -> None:
        # The native bridge's own routes, for the desktop app on this computer;
        # their one-shot attestation and grants keep other tabs out as well.
        if not on_this_computer(context):
            raise ProtocolError("action_denied", 403)
        # Browsers omit Origin on ordinary same-origin GETs. Keep a supplied
        # Origin strict, and require it for commands that can change state.
        origin_required = request.method not in {"GET", "HEAD"} or bool(
            request.headers.get("origin")
        )
        if origin_required and not request_origin_matches(context, request.scope):
            raise ProtocolError("origin_rejected", 403)

    @router.get("/native/bootstrap")
    async def native_bootstrap(request: Request) -> JSONResponse:
        """Expose only the process identity needed to compose a trusted shell.

        This endpoint does not create a client session or native authority.  A
        loaded React document must still perform the ordinary handshake and
        exchange its one-shot attestation through the native bridge.
        """
        context = await _context(request)
        require_native_local(request, context)
        return await respond(
            request,
            dto.NativeBootstrapView,
            {"instance_id": security.instance_id},
        )

    @router.post("/native/attest")
    async def native_attest(request: Request) -> JSONResponse:
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeAttestationRequest, 4096)
        current, revision, grant = security.exchange_native_attestation(
            body.attestation,
            instance_id=body.instance_id,
            window_id=body.window_id,
            window_epoch=body.window_epoch,
        )
        return await respond(
            request,
            dto.NativeAttestationView,
            {
                "session_id": current.id,
                "policy_revision": revision,
                "authority_grant": grant,
            },
        )

    @router.post("/native/authorize")
    async def native_authorize(request: Request) -> JSONResponse:
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeGrantRequest, 4096)
        if not security.authorize_native_grant(
            body.authority_grant,
            session_id=body.session_id,
            policy_revision=body.policy_revision,
            instance_id=body.instance_id,
            window_id=body.window_id,
            window_epoch=body.window_epoch,
        ):
            raise ProtocolError("action_denied", 403)
        return await respond(request, dto.NativeTerminalChanged, {"ok": True})

    @router.post("/native/revoke")
    async def native_revoke(request: Request) -> JSONResponse:
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeGrantRequest, 4096)
        revoked = security.revoke_native_grant(
            body.authority_grant,
            session_id=body.session_id,
            instance_id=body.instance_id,
            window_id=body.window_id,
            window_epoch=body.window_epoch,
        )
        folder_selections.revoke_window(
            instance_id=body.instance_id,
            session_id=body.session_id,
            window_id=body.window_id,
        )
        return await respond(
            request,
            dto.NativeRevocationView,
            {"revoked": revoked},
        )

    @router.post("/native/selections/complete")
    async def native_selection_complete(request: Request) -> JSONResponse:
        """Admit one host-selected path and return only an opaque reference."""
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeSelectionCompleteRequest, 16384)

        def authorized() -> None:
            if not security.authorize_native_grant(
                body.authority_grant,
                session_id=body.session_id,
                policy_revision=body.policy_revision,
                instance_id=body.instance_id,
                window_id=body.window_id,
                window_epoch=body.window_epoch,
            ):
                raise ProtocolError("action_denied", 403)

        authorized()
        from row_bot.application.folder_selections import FolderSelectionScope

        scope = FolderSelectionScope(
            session_id=body.session_id,
            instance_id=body.instance_id,
            window_id=body.window_id,
            window_epoch=body.window_epoch,
            intent=body.intent,
            conversation_id=body.conversation_id,
            destination=body.destination,
            authority_grant=body.authority_grant,
            policy_revision=body.policy_revision,
        )
        selected = Path(body.path)
        if body.selection_kind == "folder":
            native_intent = await call(folder_selections.begin_exact, scope)
            value = await call(
                folder_selections.complete_exact,
                native_intent,
                scope,
                selected,
                authorized,
            )
            if value.get("status") != "selected":
                raise ProtocolError("action_denied", 403)
            return await respond(
                request,
                dto.NativeSelectionView,
                {"reference": value["grant_id"], "kind": "folder"},
            )

        exact_picks = {("restore_backup", "data-restore"): "file", ("migration_source", "migration"): "folder",
                       ("settings_folder", "settings"): "folder"}
        wanted = exact_picks.get((body.intent, body.destination))
        if wanted is not None and body.conversation_id is None:
            # Settings › Data: a backup to restore (one .zip) or the old app's
            # folder to import from; a setting's folder (the wiki vault, the
            # workspace folder, B280); each granted by reference.
            if body.selection_kind != wanted or (wanted == "file" and selected.suffix.lower() != ".zip"):
                raise ProtocolError("invalid_command", 422)
            native_intent = await call(folder_selections.begin_exact, scope)
            value = await call(
                folder_selections.complete_exact,
                native_intent,
                scope,
                selected,
                authorized,
                kind=wanted,
            )
            if value.get("status") != "selected":
                raise ProtocolError("action_denied", 403)
            return await respond(
                request,
                dto.NativeSelectionView,
                {"reference": value["grant_id"], "kind": wanted},
            )
        if body.conversation_id is None or body.intent != "attachment":
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.attachments import read_native_selection

        name, data = await call(read_native_selection, selected)
        authorized()
        identity = str(uuid4())
        value = await call(
            service.register_attachment,
            owner_id=security.instance_id,
            idempotency_key=identity,
            command_id=identity,
            client_session_id=body.session_id,
            conversation_id=body.conversation_id,
            name=name,
            data=data,
            mime_type="application/octet-stream",
            validate=authorized,
        )
        return await respond(
            request,
            dto.NativeSelectionView,
            {"reference": value["attachment_ref"], "kind": "file"},
        )

    @router.post("/native/terminal/open")
    async def native_terminal_open(request: Request) -> JSONResponse:
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeTerminalOpenRequest, 4096)

        def authorize(authority: Any) -> bool:
            return security.authorize_native_grant(
                authority.authority_grant,
                session_id=authority.session_id,
                policy_revision=authority.policy_revision,
                instance_id=authority.instance_id,
                window_id=authority.window_id,
                window_epoch=authority.window_epoch,
            )

        from row_bot.terminal_bridge import TerminalBridge, TerminalClientAuthority

        authority = TerminalClientAuthority(
            instance_id=body.instance_id,
            session_id=body.session_id,
            window_id=body.window_id,
            window_epoch=body.window_epoch,
            policy_revision=body.policy_revision,
            authority_grant=body.authority_grant,
            conversation_id=body.conversation_id,
        )
        bridge = TerminalBridge.get_instance()
        if not bridge.is_running:
            bridge.start()
        client = bridge.open_native_client(
            authority,
            authorize=authorize,
            local_owner=True,
            direct_loopback=True,
        )
        with terminal_clients_lock:
            if len(terminal_clients) >= 32:
                client.disconnect()
                raise ProtocolError("rate_limited", 429)
            identifier = secrets.token_urlsafe(32)
            terminal_clients[identifier] = client
        return await respond(
            request,
            dto.NativeTerminalView,
            {"terminal_id": identifier},
        )

    @router.post("/native/terminal/external")
    async def native_terminal_external(request: Request) -> JSONResponse:
        """Open the person's own terminal app at the conversation's folder.

        Only the trusted desktop host calls this, with the document's grant.
        The folder is resolved here from the conversation's bound code
        folder (else home); no path ever comes from a page.
        """
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeTerminalExternalRequest, 4096)

        def authorize() -> None:
            if not security.authorize_native_grant(
                body.authority_grant,
                session_id=body.session_id,
                policy_revision=body.policy_revision,
                instance_id=body.instance_id,
                window_id=body.window_id,
                window_epoch=body.window_epoch,
            ):
                raise ProtocolError("action_denied", 403)

        authorize()
        from row_bot.application import external_terminal

        await call(
            external_terminal.open_external_terminal,
            body.conversation_id,
            validate=authorize,
        )
        return await respond(request, dto.NativeTerminalChanged, {"ok": True})

    @router.post("/native/attachments/{reference}")
    async def native_attachment_download(reference: str, request: Request) -> Response:
        context = await _context(request)
        require_native_local(request, context)
        body = await _body(request, dto.NativeGrantRequest, 4096)

        def authorize() -> None:
            if not security.authorize_native_grant(
                body.authority_grant,
                session_id=body.session_id,
                policy_revision=body.policy_revision,
                instance_id=body.instance_id,
                window_id=body.window_id,
                window_epoch=body.window_epoch,
            ):
                raise ProtocolError("action_denied", 403)

        authorize()
        from row_bot.api.v1.file_stream import Held, send_file
        from row_bot.application import save_offers
        from row_bot.application.attachments import stored_file
        from urllib.parse import quote

        # The Save dialog reads a conversation's file, or a file offered to this window's session.
        if save_offers.is_offer(reference):
            metadata, data = await call(save_offers.take, reference, body.session_id)
            source: Any = Held(data)
        else:
            source = await call(stored_file, reference)
            metadata = source.metadata

        async def check() -> None:
            authorize()

        return await send_file(
            request,
            source,
            check=check,
            media_type="application/octet-stream",
            headers={
                **HEADERS,
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(metadata["name"], safe=""),
            },
        )

    def terminal_client(identifier: str, current: Any) -> Any:
        with terminal_clients_lock:
            client = terminal_clients.get(identifier)
        if client is None or client.authority.session_id != current.id:
            raise ProtocolError("not_found", 404)
        return client

    @router.get("/native/terminals/{terminal_id}")
    async def native_terminal_read(
        terminal_id: str,
        request: Request,
        cursor: int = 0,
        max_bytes: int = 65536,
    ) -> JSONResponse:
        current = await session(request, lane="terminal")
        try:
            value = await call(
                terminal_client(terminal_id, current).read, cursor, max_bytes
            )
        except (ValueError, RuntimeError) as exc:
            raise ProtocolError(str(exc), 403) from exc
        return await respond(request, dto.NativeTerminalOutput, value)

    @router.post("/native/terminals/{terminal_id}/input")
    async def native_terminal_input(terminal_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="terminal")
        body = await _body(request, dto.NativeTerminalInput, 32768)
        try:
            await call(terminal_client(terminal_id, current).input, body.data)
        except (ValueError, RuntimeError) as exc:
            raise ProtocolError(str(exc), 403) from exc
        return await respond(request, dto.NativeTerminalChanged, {"ok": True})

    @router.post("/native/terminals/{terminal_id}/resize")
    async def native_terminal_resize(
        terminal_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="terminal")
        body = await _body(request, dto.NativeTerminalResize, 4096)
        try:
            await call(
                terminal_client(terminal_id, current).resize, body.cols, body.rows
            )
        except (ValueError, RuntimeError) as exc:
            raise ProtocolError(str(exc), 403) from exc
        return await respond(request, dto.NativeTerminalChanged, {"ok": True})

    @router.delete("/native/terminals/{terminal_id}")
    async def native_terminal_disconnect(
        terminal_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="control")
        client = terminal_client(terminal_id, current)
        with terminal_clients_lock:
            terminal_clients.pop(terminal_id, None)
        await call(client.disconnect)
        return await respond(
            request,
            dto.NativeTerminalClosed,
            {"disconnected": True},
        )

    def dictation_transport() -> Any:
        transport = getattr(service, "dictation", None)
        if transport is None:
            raise ProtocolError("capability_unavailable", 403)
        return transport

    async def dictation_owner(
        request: Request, current: Any, conversation_id: str
    ) -> Any:
        from row_bot.voice.client_transport import DictationOwner

        latest = await _context(request)
        security.session(latest, current.id, current.csrf)
        if latest.scheme != "https" and not latest.direct_loopback:
            raise ProtocolError("action_denied", 403)
        await readable_conversation(conversation_id)
        return DictationOwner(
            current.id, current.binding, conversation_id, service.server_epoch
        )

    def dictation_validation(
        request: Request, current: Any, conversation_id: str
    ) -> Callable[[], None]:
        auth = dispatch_validation(request, current)

        def validate() -> None:
            auth()
            service._metadata(conversation_id)
            from row_bot.runtime import admissions

            if admissions.deletion_state(conversation_id) != "active":
                raise ProtocolError("conversation_deleting", 409)

        return validate

    def dictation_handle(
        conversation_id: str, lease_id: str, identity: dto.DictationIdentity
    ) -> Any:
        from row_bot.voice.client_transport import DictationHandle

        value = dto.DictationHandle.model_validate_json(
            json.dumps(
                {
                    "conversation_id": conversation_id,
                    "lease_id": lease_id,
                    **identity.model_dump(mode="json"),
                }
            )
        )
        return DictationHandle(
            lease_id=str(value.lease_id),
            voice_session_id=value.voice_session_id,
            conversation_id=value.conversation_id,
            server_epoch=value.server_epoch,
        )

    def voice_header(request: Request, name: str, maximum: int) -> str:
        values = request.headers.getlist(name)
        if len(values) != 1 or not 1 <= len(values[0]) <= maximum:
            raise ProtocolError("invalid_command", 422)
        return values[0]

    def dictation_headers(request: Request) -> dto.DictationIdentity:
        session_id = voice_header(request, "x-voice-session-id", 16)
        if not session_id.isascii() or not session_id.isdecimal():
            raise ProtocolError("invalid_command", 422)
        return dto.DictationIdentity.model_validate(
            {
                "voice_session_id": int(session_id),
                "server_epoch": voice_header(request, "x-server-epoch", 128),
            }
        )

    @router.get("/voice/dictation/capability")
    async def dictation_capability(request: Request) -> JSONResponse:
        await session(request)
        context = await _context(request)
        transport = getattr(service, "dictation", None)
        value = (
            asdict(transport.capability())
            if transport is not None
            else {
                "schema_version": 1,
                "browser_dictation_available": False,
                "native_capture_available": False,
                "reason": "host_unavailable",
            }
        )
        talk = getattr(service, "talk", None)
        live: list[dict] = []
        if getattr(service, "realtime", None) is not None:
            from row_bot.voice.live_voice import live_voice_readiness

            # Each front is available when the person's provider key is saved (no provider call).
            live = await call(live_voice_readiness)
        realtime_reason = (
            "host_unavailable"
            if getattr(service, "realtime", None) is None
            else "available"
            if any(row["available"] for row in live)
            else "realtime_key_missing"
        )
        value.update(
            talk_available=talk is not None,
            realtime_available=realtime_reason == "available",
            # What starting Talk would answer now: the model it still needs, or nothing.
            talk_reason="host_unavailable"
            if talk is None
            else await call(talk.engine.readiness) or "available",
            realtime_reason=realtime_reason,
            live_providers=live,
            wake_reason="host_unavailable"
            if getattr(service, "wake", None) is None
            else "not_this_computer"
            if not on_this_computer(context)
            else service.wake.reason(),
        )
        if value["wake_reason"] == "available":
            value["wake_on"] = await call(service.wake.options.enabled)
        if transport is not None:
            from row_bot.application.read_aloud import read_aloud_reason

            value["read_aloud_reason"] = await call(read_aloud_reason)
        return await respond(request, dto.DictationCapability, value)

    @router.post("/conversations/{conversation_id}/voice/dictation")
    @router.post("/conversations/{conversation_id}/voice/talk")
    @router.post("/conversations/{conversation_id}/voice/realtime")
    async def start_dictation(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        mode, transport = browser_voice_transport(request)
        body = await _body(
            request,
            dto.DictationStart if mode == "dictation" else dto.TalkStart,
            1024 if mode == "dictation" else 8192,
        )
        chat_context = (
            body.model_dump(mode="json", exclude={"request_id"})
            if mode != "dictation"
            else None
        )
        owner = await dictation_owner(request, current, conversation_id)
        cancelled = threading.Event()
        validate_owner = dictation_validation(request, current, conversation_id)
        if chat_context is not None:
            chat_context = await call(
                service.voice_admission.prepare_context,
                owner,
                chat_context,
                validate_owner,
            )
        if (
            mode == "talk"
            and await call(service.voice_admission.active, owner) is not None
        ):
            raise ProtocolError("generation_active", 409)

        def validate_start() -> None:
            if cancelled.is_set():
                raise ProtocolError("voice_session_expired", 410)
            validate_owner()
            if chat_context is not None:
                service.voice_admission.validate_context(
                    owner, chat_context, validate_owner
                )
            if cancelled.is_set():
                raise ProtocolError("voice_session_expired", 410)

        async def watch_start_disconnect() -> None:
            while True:
                if (await request.receive())["type"] == "http.disconnect":
                    cancelled.set()
                    return

        worker = asyncio.create_task(
            call(
                transport.start,
                owner,
                request_id=str(body.request_id),
                validate=validate_start,
                **({"chat_context": chat_context} if chat_context is not None else {}),
                **({"csrf": current.csrf} if mode in {"talk", "realtime"} else {}),
                **({"live_provider": body.live_provider} if mode == "realtime" else {}),
            ),
            name="client-voice-start",
        )
        voice_workers.add(worker)
        worker.add_done_callback(voice_worker_finished)
        disconnect_watch: asyncio.Task | None = None
        try:
            disconnect_watch = asyncio.create_task(
                watch_start_disconnect(), name="client-dictation-start-disconnect"
            )
            disconnect_watch.add_done_callback(voice_worker_finished)
            result = await asyncio.shield(worker)
            if cancelled.is_set():
                raise ProtocolError("voice_session_expired", 410)
            value = asdict(result)
            if mode == "realtime":
                # The host keeps OpenAI's ephemeral secret for the SDP exchange; the browser
                # holds only the ticket for its socket to Row-Bot.
                value = {
                    "snapshot": value["snapshot"],
                    "exchange_available": bool(result.client_secret),
                    "ticket": result.ticket,
                    "ticket_expires_in_ms": result.ticket_expires_in_ms,
                }
            return await respond(
                request,
                {"realtime": dto.RealtimeStart, "talk": dto.TalkStarted}.get(
                    mode, dto.DictationSnapshot
                ),
                value,
            )
        except BaseException:
            cancelled.set()

            # A cancelled HTTP task cannot cancel its readiness thread. Keep
            # ownership until return, then retire only its exact returned lease.
            def discard_start(completed: asyncio.Task) -> None:
                try:
                    snapshot = completed.result()
                    if mode in {"realtime", "talk"}:
                        snapshot = snapshot.snapshot
                    transport.stop(owner, snapshot.handle, validate=lambda: None)
                except BaseException:
                    pass

            worker.add_done_callback(discard_start)
            raise
        finally:
            if disconnect_watch is not None:
                disconnect_watch.cancel()

    def browser_voice_transport(request: Request) -> tuple[str, Any]:
        mode = request.url.path.split("/voice/", 1)[1].split("/", 1)[0]
        if mode == "dictation":
            return mode, dictation_transport()
        if mode not in {"talk", "realtime"} or getattr(service, mode, None) is None:
            raise ProtocolError("dependency_unavailable", 503)
        return mode, getattr(service, mode)

    def voice_snapshot_dto(
        mode: str,
    ) -> (
        type[dto.DictationSnapshot]
        | type[dto.TalkSnapshot]
        | type[dto.RealtimeSnapshot]
    ):
        return {
            "dictation": dto.DictationSnapshot,
            "talk": dto.TalkSnapshot,
            "realtime": dto.RealtimeSnapshot,
        }[mode]

    @router.get("/conversations/{conversation_id}/voice/dictation/{lease_id}")
    @router.get("/conversations/{conversation_id}/voice/realtime/{lease_id}")
    async def inspect_dictation(
        conversation_id: str, lease_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        handle = dictation_handle(conversation_id, lease_id, dictation_headers(request))
        owner = await dictation_owner(request, current, conversation_id)
        mode, transport = browser_voice_transport(request)
        result = await call(
            transport.snapshot,
            owner,
            handle,
            validate=dictation_validation(request, current, conversation_id),
        )
        return await respond(request, voice_snapshot_dto(mode), asdict(result))

    @router.post("/conversations/{conversation_id}/voice/dictation/{lease_id}/stop")
    @router.post("/conversations/{conversation_id}/voice/talk/{lease_id}/stop")
    @router.post("/conversations/{conversation_id}/voice/realtime/{lease_id}/stop")
    async def stop_dictation(
        conversation_id: str, lease_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="control")
        identity = await _body(request, dto.DictationIdentity, 1024)
        handle = dictation_handle(conversation_id, lease_id, identity)
        owner = await dictation_owner(request, current, conversation_id)
        mode, transport = browser_voice_transport(request)
        result = await call(
            transport.stop,
            owner,
            handle,
            validate=dictation_validation(request, current, conversation_id),
        )
        return await respond(request, voice_snapshot_dto(mode), asdict(result))

    @router.post("/conversations/{conversation_id}/voice/talk/{lease_id}/ticket")
    @router.post("/conversations/{conversation_id}/voice/realtime/{lease_id}/ticket")
    async def voice_ticket(
        conversation_id: str, lease_id: str, request: Request
    ) -> JSONResponse:
        """A fresh single-use ticket for a Row-Bot Voice or Live voice socket (a reconnect)."""
        current = await session(request, lane="mutation")
        identity = await _body(request, dto.DictationIdentity, 1024)
        handle = dictation_handle(conversation_id, lease_id, identity)
        owner = await dictation_owner(request, current, conversation_id)
        _, transport = browser_voice_transport(request)
        result = await call(
            transport.ticket,
            owner,
            handle,
            csrf=current.csrf,
            validate=dictation_validation(request, current, conversation_id),
        )
        return await respond(request, dto.VoiceTicket, asdict(result))

    @router.post("/voice/wake")
    async def wake_ticket(request: Request) -> JSONResponse:
        """A single-use ticket for the voice socket's wake mode ("Hey Row-Bot").

        Only the desktop app on this computer may arm it, over loopback, and
        only while the person has turned it on in Settings.
        """
        from row_bot.voice.client_transport import DictationOwner

        current = await session(request, lane="mutation")
        context = await _context(request)
        require_this_computer(context)
        wake = getattr(service, "wake", None)
        if wake is None:
            raise ProtocolError("dependency_unavailable", 503)
        owner = DictationOwner(current.id, current.binding, "", service.server_epoch)
        result = await call(wake.ticket, owner, current.csrf)
        return await respond(request, dto.VoiceTicket, asdict(result))

    async def wake_socket(websocket: WebSocket, context: Any, ticket: object) -> None:
        """The voice socket's wake mode: 16 kHz PCM up, ``ready`` and ``wake`` events down."""
        from row_bot.voice.wake import run_wake_socket

        wake = getattr(service, "wake", None)
        try:
            if wake is None or not on_this_computer(context):
                raise ProtocolError("action_denied", 403)
            redeemed = await call(wake.redeem, ticket)
            owner = redeemed.owner
            current = security.session(context, owner.client_session_id, redeemed.csrf)
            if current.binding != owner.access_binding or owner.server_epoch != service.server_epoch:
                raise ProtocolError("action_denied", 403)
        except Exception:
            await websocket.close(code=1008)
            return

        async def send_event(event: dict) -> None:
            await websocket.send_text(json.dumps(event))

        async def receive() -> Any:
            incoming = await websocket.receive()
            if incoming["type"] == "websocket.disconnect":
                return None
            if incoming.get("bytes") is not None:
                return incoming["bytes"]
            text = incoming.get("text") or ""
            value = json.loads(text) if len(text) <= 1024 else None
            if not isinstance(value, dict):
                raise ProtocolError("invalid_command", 422)
            return value

        async def revalidate() -> None:
            latest = await _context(websocket)
            security.session(latest, current.id, current.csrf)
            if not on_this_computer(latest):
                raise ProtocolError("action_denied", 403)

        code = 1000
        try:
            await run_wake_socket(wake, send_event=send_event, receive=receive, revalidate=revalidate)
        except Exception as exc:
            code = 1011 if not isinstance(exc, (ProtocolError, ValueError)) else 1008
            logger.warning("Wake word listening ended: %s", type(exc).__name__)
        try:
            await websocket.close(code=code)
        except Exception:
            pass

    @router.websocket("/voice/stream")
    async def voice_stream(websocket: WebSocket) -> None:
        """Row-Bot Voice: the person's audio in, events and speech out.

        The access middleware has authenticated the socket and checked its
        origin, and closes it when the device's sign-in ends. The first message
        must present a ticket from an authenticated start: it binds the socket
        to that client session, conversation and voice lease, once.
        """
        import struct

        from row_bot.voice.client_duplex import run_socket_session, session_settings

        transport = getattr(service, "talk", None)
        try:
            context = await _context(websocket)
            if transport is None or websocket.headers.get("origin") is None:
                raise ProtocolError("origin_required", 403)
        except Exception:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        # The hello is waited for while a ticket it could carry still lives (30 s at most), not just a fixed
        # few seconds: a server busy for a moment (a model loading) closed sockets whose hello was on its way.
        # Never less than 5 s: a window may open the socket before it asks for its ticket.
        tickets = [store for store in (transport, getattr(service, "wake", None)) if store is not None]
        try:
            async with asyncio.timeout(max(5.0, *(store.ticket_seconds_left() for store in tickets))):
                hello = await websocket.receive_text()
            message = json.loads(hello) if len(hello) <= 1024 else None
            if not isinstance(message, dict) or message.get("type") != "hello":
                raise ProtocolError("invalid_command", 422)
            wake = message.get("mode") == "wake"
            if not wake:
                redeemed = await call(transport.redeem, message.get("ticket"))
                owner = redeemed.owner
                current = security.session(context, owner.client_session_id, redeemed.csrf)
                if (
                    current.binding != owner.access_binding
                    or owner.server_epoch != service.server_epoch
                    or (context.scheme != "https" and not context.direct_loopback)
                ):
                    raise ProtocolError("action_denied", 403)
                await readable_conversation(owner.conversation_id)
        except Exception:
            await websocket.close(code=1008)
            return
        if wake:
            await wake_socket(websocket, context, message.get("ticket"))
            return
        validate = dictation_validation(websocket, current, owner.conversation_id)
        sending = asyncio.Lock()

        class Link:
            async def send_event(self, event: dict) -> None:
                async with sending:
                    await websocket.send_text(json.dumps(event))

            async def send_audio(self, segment: int, pcm16: bytes) -> None:
                async with sending:
                    await websocket.send_bytes(struct.pack("<BI", 1, segment) + pcm16)

        async def receive() -> Any:
            incoming = await websocket.receive()
            if incoming["type"] == "websocket.disconnect":
                return None
            if incoming.get("bytes") is not None:
                return incoming["bytes"]
            text = incoming.get("text") or ""
            value = json.loads(text) if len(text) <= 4096 else None
            if not isinstance(value, dict):
                raise ProtocolError("invalid_command", 422)
            return value

        async def revalidate() -> None:
            security.session(await _context(websocket), current.id, current.csrf)
            await readable_conversation(owner.conversation_id)

        code = 1000
        try:
            await run_socket_session(
                transport,
                redeemed,
                link=Link(),
                receive=receive,
                validate=validate,
                revalidate=revalidate,
                settings=await call(session_settings),
                tick_seconds=transport.tick_seconds,
            )
        except Exception as exc:
            code = 1011 if not isinstance(exc, (ProtocolError, ValueError)) else 1008
            logger.warning("Row-Bot Voice session ended: %s", type(exc).__name__)
        try:
            await websocket.close(code=code)
        except Exception:
            pass

    @router.websocket("/voice/live")
    async def live_voice_stream(websocket: WebSocket) -> None:
        """Live voice: the session's events both ways, and a relayed front's audio.

        As the Row-Bot Voice socket: authenticated and origin-checked by the
        access middleware, bound by the first message's ticket to the client
        session, conversation and Live voice lease, once.
        """
        import struct

        from row_bot.voice.live_relay import run_live_socket

        transport = getattr(service, "realtime", None)
        try:
            context = await _context(websocket)
            if transport is None or websocket.headers.get("origin") is None:
                raise ProtocolError("origin_required", 403)
        except Exception:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        try:
            async with asyncio.timeout(5):
                hello = await websocket.receive_text()
            message = json.loads(hello) if len(hello) <= 1024 else None
            if not isinstance(message, dict) or message.get("type") != "hello":
                raise ProtocolError("invalid_command", 422)
            redeemed = await call(transport.redeem, message.get("ticket"))
            owner = redeemed.owner
            current = security.session(context, owner.client_session_id, redeemed.csrf)
            if (
                current.binding != owner.access_binding
                or owner.server_epoch != service.server_epoch
                or (context.scheme != "https" and not context.direct_loopback)
            ):
                raise ProtocolError("action_denied", 403)
            await readable_conversation(owner.conversation_id)
        except Exception:
            await websocket.close(code=1008)
            return
        validate = dictation_validation(websocket, current, owner.conversation_id)
        sending = asyncio.Lock()

        class Link:
            async def send_event(self, event: dict) -> None:
                async with sending:
                    await websocket.send_text(json.dumps(event))

            async def send_audio(self, segment: int, pcm16: bytes) -> None:
                async with sending:
                    await websocket.send_bytes(struct.pack("<BI", 1, segment) + pcm16)

        async def receive() -> Any:
            incoming = await websocket.receive()
            if incoming["type"] == "websocket.disconnect":
                return None
            if incoming.get("bytes") is not None:
                return incoming["bytes"]
            text = incoming.get("text") or ""
            value = json.loads(text) if len(text) <= 32768 else None
            if not isinstance(value, dict):
                raise ProtocolError("invalid_command", 422)
            return value

        async def revalidate() -> None:
            security.session(await _context(websocket), current.id, current.csrf)
            await readable_conversation(owner.conversation_id)

        code = 1000
        try:
            await run_live_socket(transport, redeemed, link=Link(), receive=receive,
                                  validate=validate, revalidate=revalidate)
        except Exception as exc:
            code = 1011 if not isinstance(exc, (ProtocolError, ValueError)) else 1008
            logger.warning("Live voice session ended: %s", type(exc).__name__)
        try:
            await websocket.close(code=code)
        except Exception:
            pass

    @router.post(
        "/conversations/{conversation_id}/voice/dictation/{lease_id}/transcribe"
    )
    async def transcribe_dictation(
        conversation_id: str, lease_id: str, request: Request
    ) -> JSONResponse:
        from row_bot.voice.browser_local import MAX_INPUT_BYTES

        current = await session(request, lane="mutation")
        handle = dictation_handle(conversation_id, lease_id, dictation_headers(request))
        utterance = voice_header(request, "x-dictation-utterance", 36)
        mime = voice_header(request, "content-type", 128)
        length_headers = request.headers.getlist("content-length")
        declared_size = None
        if length_headers:
            length = length_headers[0]
            if (
                len(length_headers) != 1
                or not 1 <= len(length) <= 20
                or not length.isascii()
                or not length.isdecimal()
            ):
                raise ProtocolError("invalid_command", 422)
            declared_size = int(length)
        owner = await dictation_owner(request, current, conversation_id)
        transport = dictation_transport()
        validate = dictation_validation(request, current, conversation_id)
        started = asyncio.get_running_loop().time()
        before = await call(transport.snapshot, owner, handle, validate=validate)
        remaining = max(
            0.0,
            before.expires_in_ms / 1000 - (asyncio.get_running_loop().time() - started),
        )
        operation = transport.begin_receive(
            owner,
            handle,
            utterance_id=utterance,
            content_type=mime,
            declared_size=declared_size,
        )
        handed_off = False
        disconnect_watch: asyncio.Task | None = None
        try:
            data = bytearray()
            async with asyncio.timeout(min(30.0, remaining)):
                iterator = request.stream().__aiter__()
                while True:
                    transport.check_receive(operation)
                    try:
                        chunk = await anext(iterator)
                    except StopAsyncIteration:
                        break
                    transport.check_receive(operation)
                    security.session(await _context(request), current.id, current.csrf)
                    if len(data) + len(chunk) > MAX_INPUT_BYTES:
                        raise ProtocolError("payload_too_large", 413)
                    data.extend(chunk)
            await dictation_owner(request, current, conversation_id)
            transport.check_receive(operation)
            audio = bytes(data)
            del data
            worker = asyncio.create_task(
                call(
                    transport.complete_receive,
                    operation,
                    audio=audio,
                    validate=validate,
                ),
                name="client-dictation",
            )
            handed_off = True
            voice_workers.add(worker)
            worker.add_done_callback(voice_worker_finished)

            async def watch_disconnect() -> None:
                # The body reader is finished. An ASGI host need not cancel a
                # handler on TCP close, so explicitly revoke this operation.
                while True:
                    message = await request.receive()
                    if message["type"] == "http.disconnect":
                        transport.cancel_operation(operation)
                        return

            disconnect_watch = asyncio.create_task(
                watch_disconnect(), name="client-dictation-disconnect"
            )
            disconnect_watch.add_done_callback(voice_worker_finished)
            result = await asyncio.shield(worker)
            return await respond(request, dto.DictationResult, asdict(result))
        except TimeoutError:
            transport.cancel_operation(operation)
            raise ProtocolError("audio_receive_timeout", 408) from None
        except BaseException:
            transport.cancel_operation(operation)
            raise
        finally:
            if disconnect_watch is not None:
                disconnect_watch.cancel()
            if not handed_off:
                transport.abort_receive(operation)

    async def voice_work(
        request: Request, operation: Callable[[], Any], cancel: Callable[[], None]
    ) -> Any:
        """Keep admitted work owned until return even if its HTTP peer leaves."""
        worker = asyncio.create_task(call(operation), name="client-voice-operation")
        voice_workers.add(worker)
        worker.add_done_callback(voice_worker_finished)

        async def watch_disconnect() -> None:
            while True:
                if (await request.receive())["type"] == "http.disconnect":
                    cancel()
                    return

        watcher = asyncio.create_task(
            watch_disconnect(), name="client-voice-operation-disconnect"
        )
        watcher.add_done_callback(voice_worker_finished)
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancel()
            raise
        finally:
            watcher.cancel()

    @router.post("/settings/voice/speech-test")
    async def voice_speech_test(request: Request) -> Response:
        """Speak the fixed test phrase to this browser, never the host speaker."""
        current = await session(request, lane="mutation")
        talk = getattr(service, "talk", None)
        if talk is None:
            raise ProtocolError("capability_unavailable", 403)
        validate = dispatch_validation(request, current)
        speech = await call(talk.speech_test, current.id, validate=validate)
        await call(validate)
        return Response(speech.audio, media_type=speech.content_type, headers=HEADERS)

    @router.post("/conversations/{conversation_id}/read-aloud/{message_id}")
    async def read_aloud(conversation_id: str, message_id: str, request: Request) -> Response:
        """Speak one part of a saved reply to this browser: the reply's words are read here, never sent."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ReadAloudRequest, 256)
        if not 1 <= len(message_id) <= 256:
            raise ProtocolError("invalid_command", 422)
        await readable_conversation(conversation_id)
        validate = dispatch_validation(request, current)
        from row_bot.application.read_aloud import read_aloud as speak

        result = await call(speak, service, conversation_id, message_id, body.part,
                            session_key=current.id, validate=validate)
        await call(validate)
        return Response(result.audio, media_type=result.content_type, headers={
            **HEADERS, "X-Read-Aloud-Part": str(result.part), "X-Read-Aloud-Parts": str(result.parts)})

    @router.post("/conversations/{conversation_id}/voice/realtime/{lease_id}/exchange")
    async def realtime_exchange(
        conversation_id: str, lease_id: str, request: Request
    ) -> Response:
        current = await session(request, lane="mutation")
        handle = dictation_handle(conversation_id, lease_id, dictation_headers(request))
        if (
            voice_header(request, "content-type", 128).split(";", 1)[0].lower()
            != "application/sdp"
        ):
            raise ProtocolError("invalid_command", 422)
        owner = await dictation_owner(request, current, conversation_id)
        _, transport = browser_voice_transport(request)
        validate = dictation_validation(request, current, conversation_id)
        await call(transport.snapshot, owner, handle, validate=validate)
        data = bytearray()
        try:
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > 1048576:
                        raise ProtocolError("payload_too_large", 413)
                    security.session(await _context(request), current.id, current.csrf)
                    data.extend(chunk)
        except TimeoutError:
            raise ProtocolError("audio_receive_timeout", 408) from None
        if not data:
            raise ProtocolError("invalid_command", 422)
        offer = bytes(data)
        del data
        result = await voice_work(
            request,
            lambda: transport.exchange(owner, handle, offer=offer, validate=validate),
            lambda: transport.stop(owner, handle, validate=lambda: None),
        )
        await call(validate)
        return Response(result, media_type="application/sdp", headers=HEADERS)

    @router.get("/conversations")
    async def conversations(
        request: Request, limit: int = 50, cursor: str | None = None, group: str = "all",
        project: str = "",
    ) -> JSONResponse:
        await session(request)
        if not 1 <= limit <= 200 or (cursor and len(cursor) > 2048) or len(project) > 128:
            raise ProtocolError("invalid_command", 422)
        return await respond(
            request,
            dto.ConversationPage,
            await call(service.list_conversations, limit, cursor, group, project),
        )

    @router.get("/conversations/{conversation_id}")
    async def conversation(conversation_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        return await respond(
            request,
            dto.ConversationView,
            await call(service.get_conversation, conversation_id),
        )

    @router.get("/conversations/{conversation_id}/actions")
    async def conversation_actions(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.conversation_actions import read_conversation_actions

        result = await call(
            read_conversation_actions,
            service,
            conversation_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.ConversationActionSnapshot, result)

    @router.post("/conversations/{conversation_id}/actions/review")
    async def conversation_action_review(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ConversationActionReviewRequest, 16 * 1024)
        from row_bot.application.conversation_actions import review_conversation_action

        result = await call(
            review_conversation_action,
            service,
            conversation_id,
            body.type,
            body.expected_revision,
            body.payload,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "conversation-actions:" + conversation_id,
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.ConversationActionReview, result)

    @router.get("/conversations/{conversation_id}/actions/commands/{command_id}")
    async def conversation_action_receipt(
        conversation_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.conversation_actions import (
            read_conversation_action_receipt,
        )

        result = await call(
            read_conversation_action_receipt,
            service,
            conversation_id,
            str(command_id),
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.ConversationActionReceipt, result)

    @router.post("/conversations/{conversation_id}/actions/commands")
    async def conversation_action_command(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ConversationActionCommand, 32 * 1024)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_conversation_action", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        wire = body.model_dump(mode="json")
        review_id = wire["payload"].pop("review_id")
        validate = dispatch_validation(request, current)

        def validate_review(review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "conversation-actions:" + conversation_id,
                review["revision"],
                review["action_digest"],
                review_id,
                str(body.command_id),
            )

        from row_bot.application.conversation_actions import execute_conversation_action

        result = await call(
            execute_conversation_action,
            service,
            conversation_id,
            wire,
            owner_id=current.id,
            key=key,
            validate=validate,
            validate_review=validate_review,
        )
        return await respond(request, dto.ConversationActionReceipt, result)

    async def browser_authority(conversation_id: str, request: Request, current: Any) -> Callable[[], None]:
        """The Browser pane is the person's own view: any signed-in device of theirs, for a visible chat."""

        await readable_conversation(conversation_id)
        access = dispatch_validation(request, current)

        def validate() -> None:
            from row_bot.runtime import admissions

            access()
            service._metadata(conversation_id)
            if admissions.deletion_state(conversation_id) != "active":
                raise ProtocolError("conversation_deleting", 409)

        return validate

    # The Browser pane (N12-A): state, the live page, the person's input and the pane's controls.
    @router.get("/conversations/{conversation_id}/browser")
    async def browser_pane_state(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.client_browser import pane_state

        await call(validate)
        return await respond(request, dto.BrowserPaneState, await call(pane_state, conversation_id))

    @router.get("/conversations/{conversation_id}/browser/live")
    async def browser_live(
        conversation_id: str,
        request: Request,
        view: str = "pane",
        width: int = 1280,
        height: int = 0,
        scale: float = 1.0,
    ) -> StreamingResponse:
        """The pane's state and live picture as server-sent events, while the client watches.

        A pane sends its own size (``width`` × ``height`` CSS pixels at ``scale``): the
        page lays out at that size while it shows, so the picture fills it 1:1.
        Pictures come at most ``fps`` a second and only the latest is sent, so a
        slow connection gets fewer pictures rather than a growing queue; a slow
        connection also gets them smaller and lighter. A hidden pane closes the
        stream and the screencast stops when nobody watches.
        """

        current = await session(request, lane="observation")
        if view not in {"pane", "thumb"} or not 0 <= height <= 4000 or not 1.0 <= scale <= 4.0:
            raise ProtocolError("invalid_browser_command", 422)
        validate = await browser_authority(conversation_id, request, current)
        await call(validate)
        from row_bot.application.client_browser import _manager, frame_view, pane_state

        engine = _manager().get_session()
        watch = engine.watch(
            conversation_id,
            kind=view,
            width=max(160, min(int(width), 1600)),
            loop=asyncio.get_running_loop(),
            height=height if view == "pane" else 0,
            scale=scale,
        )
        fps = 12.0 if view == "pane" else 2.0

        async def stream() -> Any:
            sent_seq, sent_revision = -1, -1
            heartbeat = opened = security.clock()
            slow = 0
            # How it ended, for the log, as for /events and /live (#568).
            ended = "the window went away"
            logger.debug("Browser pane stream opened (session %s)", current.id[:8])
            try:
                yield ": connected\n\n"
                # The stream ends with the browser too (Row-Bot quitting), so shutdown never waits on it.
                while not await request.is_disconnected() and not engine.closed:
                    security.session(await _context(request), current.id, current.csrf)
                    changed = await watch.changed(timeout=15.0)
                    state = pane_state(conversation_id)
                    if state["revision"] != sent_revision:
                        sent_revision = state["revision"]
                        yield "event: state\ndata: " + dto.BrowserPaneState.model_validate(state).model_dump_json() + "\n\n"
                    frame = watch.frame()
                    if frame is not None and frame.seq != sent_seq and state["status"] == "running":
                        sent_seq = frame.seq
                        view_frame = frame_view(frame)
                        if slow >= 3:
                            view_frame = await asyncio.to_thread(_lighter, view_frame)
                        started = security.clock()
                        yield "event: frame\ndata: " + dto.BrowserFrame.model_validate(view_frame).model_dump_json() + "\n\n"
                        spent = security.clock() - started
                        # A send that waits means the connection is slow: lighter pictures until it isn't.
                        slow = min(6, slow + 1) if spent > 0.25 else max(0, slow - 1)
                        await asyncio.sleep(max(0.0, 1.0 / fps - spent))
                    if not changed and security.clock() - heartbeat >= 15:
                        yield ": heartbeat\n\n"
                        heartbeat = security.clock()
                if engine.closed:
                    ended = "the browser closed, or Row-Bot is stopping"
            except ProtocolError as error:
                ended = f"refused ({error.code})"
                return
            finally:
                watch.close()
                logger.debug("Browser pane stream ended after %.0f s: %s (session %s)",
                             security.clock() - opened, ended, current.id[:8])

        return StreamingResponse(stream(), media_type="text/event-stream", headers=HEADERS)

    def _lighter(frame: dict[str, Any]) -> dict[str, Any]:
        """A smaller, lighter JPEG of one picture, for a slow connection."""

        import base64
        import io

        from PIL import Image

        try:
            picture = Image.open(io.BytesIO(base64.b64decode(frame["image_base64"])))
            picture.thumbnail((max(160, picture.width // 2), max(120, picture.height // 2)))
            output = io.BytesIO()
            picture.convert("RGB").save(output, format="JPEG", quality=45)
            return {**frame, "image_base64": base64.b64encode(output.getvalue()).decode("ascii")}
        except Exception:
            return frame

    @router.post("/conversations/{conversation_id}/browser/input")
    async def browser_input(conversation_id: str, request: Request) -> JSONResponse:
        # The person's keys and clicks in the shared page: the terminal's interactive lane, not the write budget.
        current = await session(request, lane="terminal")
        body = await _body(request, dto.BrowserInput, 64 * 1024)
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.client_browser import pane_input

        await call(validate)
        events = [event.model_dump(mode="json") for event in body.events]
        return await respond(request, dto.BrowserInputResult, await call(pane_input, conversation_id, events))

    @router.post("/conversations/{conversation_id}/browser/actions")
    async def browser_action(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.BrowserPaneAction, 16 * 1024)
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.client_browser import pane_action

        await call(validate)
        result = await call(pane_action, conversation_id, body.action, url=body.url, tab=body.tab)
        return await respond(request, dto.BrowserPaneState, result)

    # Show Row-Bot how (C3): the person's own steps in the pane, recorded in memory for a skill.
    @router.get("/conversations/{conversation_id}/browser/demo")
    async def browser_demo(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.client_browser import demo_page

        await call(validate)
        return await respond(request, dto.BrowserDemoPage, await call(demo_page, conversation_id))

    @router.post("/conversations/{conversation_id}/browser/demo")
    async def browser_demo_start(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.client_browser import demo_start

        await call(validate)
        return await respond(request, dto.BrowserDemoPage, await call(demo_start, conversation_id))

    def _demo_id(demo_id: str) -> str:
        if len(demo_id or "") != 32 or any(char not in "0123456789abcdef" for char in demo_id):
            raise ProtocolError("demo_missing", 404)
        return demo_id

    def _demo_control_route(action: str) -> None:
        async def control(conversation_id: str, demo_id: str, request: Request) -> JSONResponse:
            current = await session(request, lane="mutation")
            validate = await browser_authority(conversation_id, request, current)
            from row_bot.application.client_browser import demo_control

            await call(validate)
            result = await call(demo_control, conversation_id, _demo_id(demo_id), action)
            return await respond(request, dto.BrowserDemoPage, result)

        control.__name__ = f"browser_demo_{action}"
        router.post(f"/conversations/{{conversation_id}}/browser/demo/{{demo_id}}/{action}")(control)

    # Done, Undo last step and Discard.
    for _action in ("stop", "undo", "discard"):
        _demo_control_route(_action)

    @router.post("/conversations/{conversation_id}/browser/demo/{demo_id}/narration")
    async def browser_demo_narration(conversation_id: str, demo_id: str, request: Request,
                                     offset: float = 0.0) -> JSONResponse:
        """One narration clip (audio, when it started in the demo), transcribed on this computer only."""
        from row_bot.voice.narration import MAX_BYTES, MAX_SECONDS

        current = await session(request, lane="mutation")
        if not 0 <= offset <= MAX_SECONDS:
            raise ProtocolError("invalid_command", 422)
        mime = request.headers.get("content-type", "")[:128]
        validate = await browser_authority(conversation_id, request, current)
        await call(validate)
        data = bytearray()
        try:
            async with asyncio.timeout(120):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > MAX_BYTES:
                        raise ProtocolError("payload_too_large", 413)
                    data.extend(chunk)
        except TimeoutError:
            raise ProtocolError("audio_receive_timeout", 408) from None
        audio = bytes(data)
        del data
        from row_bot.application.client_browser import demo_narration

        result = await call(demo_narration, conversation_id, _demo_id(demo_id), audio, mime, offset,
                            session_key=str(current.id))
        return await respond(request, dto.BrowserDemoPage, result)

    @router.post("/conversations/{conversation_id}/browser/demo/{demo_id}/steps/{step_id}/always")
    async def browser_demo_always(conversation_id: str, demo_id: str, step_id: int, request: Request) -> JSONResponse:
        """"Always this" for one typed value, or back to an input."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.BrowserDemoAlways, 1024)
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.client_browser import demo_control

        await call(validate)
        result = await call(demo_control, conversation_id, _demo_id(demo_id), "always", step=step_id,
                            always=body.always)
        return await respond(request, dto.BrowserDemoPage, result)

    @router.get("/browser/sites")
    async def browser_sites(request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.client_browser import sites

        return await respond(request, dto.BrowserSitePage, await call(sites))

    @router.post("/browser/sites/clear")
    async def browser_sites_clear(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.BrowserSitesClear, 4096)
        from row_bot.application.client_browser import clear_sites

        return await respond(request, dto.BrowserSitesCleared, await call(clear_sites, body.site))

    # Local addresses (F4): what this conversation's browser may open now, and Remove.
    @router.get("/conversations/{conversation_id}/browser/local-addresses")
    async def browser_local_addresses(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        validate = await browser_authority(conversation_id, request, current)
        from row_bot.application.recording_views import read_local_addresses

        await call(validate)
        result = await call(read_local_addresses, conversation_id)
        return await respond(request, dto.LocalAddressPage, result)

    @router.post("/conversations/{conversation_id}/browser/local-addresses/{grant_id}/remove")
    async def remove_browser_local_address(
        conversation_id: str, grant_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        validate = await browser_authority(conversation_id, request, current)
        if len(grant_id or "") != 32 or any(char not in "0123456789abcdef" for char in grant_id):
            raise ProtocolError("local_address_unavailable", 404)
        from row_bot.application.recording_views import remove_local_address

        await call(validate)
        result = await call(remove_local_address, conversation_id, grant_id)
        if result is None:
            raise ProtocolError("local_address_unavailable", 404)
        return await respond(request, dto.LocalAddressPage, result)

    async def computer_control_authority(
        conversation_id: str, request: Request, current: Any
    ) -> Callable[[], None]:
        # The picture and the controls are this computer's own screen: they
        # are there only in the desktop app on this computer (a capability).
        context = await _context(request)
        if not on_this_computer(context):
            raise ProtocolError("computer_use_local_only", 403)
        await readable_conversation(conversation_id)
        access = dispatch_validation(request, current)

        def validate() -> None:
            from row_bot.runtime import admissions

            access()
            service._metadata(conversation_id)
            if admissions.deletion_state(conversation_id) != "active":
                raise ProtocolError("conversation_deleting", 409)

        return validate

    @router.get("/conversations/{conversation_id}/computer")
    async def computer_use_snapshot(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="observation")
        validate = await computer_control_authority(conversation_id, request, current)
        from row_bot.application.client_computer_controls import read_computer_controls

        result = await call(
            read_computer_controls, service, conversation_id, validate=validate
        )
        return await respond(request, dto.ComputerUseSnapshot, result)

    @router.get("/conversations/{conversation_id}/computer/preview")
    async def computer_use_preview(
        conversation_id: str, request: Request, revision: str
    ) -> JSONResponse:
        current = await session(request, lane="observation")
        validate = await computer_control_authority(conversation_id, request, current)
        from row_bot.application.client_computer_controls import read_computer_preview

        result = await call(
            read_computer_preview,
            service,
            conversation_id,
            revision,
            validate=validate,
        )
        response = await respond(request, dto.ComputerUsePreview, result)
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.post("/conversations/{conversation_id}/computer/commands")
    async def computer_use_command(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="control")
        validate = await computer_control_authority(conversation_id, request, current)
        body = await _body(request, dto.ComputerUseCommand, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_computer_use_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_computer_controls import (
            execute_computer_command,
        )

        result = await call(
            execute_computer_command,
            service,
            body.model_dump(mode="json"),
            conversation_id,
            owner_id=current.id,
            key=key,
            validate=validate,
        )
        return await respond(request, dto.ComputerUseReceipt, result)

    @router.get("/presence/live")
    async def presence_live(request: Request, surface: str = "stage") -> StreamingResponse:
        """Buddy's stage (WP1): presence events as server-sent events, in the desktop app on this computer only.

        The stream starts with the scene (everything since the latest state) and goes on with each event in
        order; a reader that fell behind gets the scene again. While it is open its page counts as showing
        (``surface``: the full-screen stage or the pill), so computer use gives the spark its lead, and the Tk
        Stop bar stays away only while the pill is up. The desktop app's stage windows read the pill's stream
        (one connection for them all, so the pill's Stop always has one to go on): the pill counts as the
        stage too.
        """

        current = await session(request, lane="observation")
        if surface not in {"stage", "pill"}:
            raise ProtocolError("invalid_computer_use_command", 422)
        if not on_this_computer(await _context(request)):
            raise ProtocolError("computer_use_local_only", 403)
        from row_bot.buddy import presence

        bus = presence.bus()
        watch = bus.watch(asyncio.get_running_loop())

        async def stream() -> Any:
            sent = 0
            opened = heartbeat = security.clock()
            try:
                with bus.showing(surface), bus.showing("stage") if surface == "pill" else nullcontext():
                    yield ": connected\n\n"
                    batch: list[dict[str, Any]] | None = bus.scene()
                    while not await request.is_disconnected():
                        security.session(await _context(request), current.id, current.csrf)
                        for event in batch or ():
                            sent = event["seq"]
                            yield ("event: presence\ndata: "
                                   + dto.PresenceEvent.model_validate(event).model_dump_json() + "\n\n")
                        left = presence.STREAM_SECONDS - (security.clock() - opened)
                        if left <= 0:
                            return
                        changed = await watch.changed(timeout=min(5.0, left))
                        batch = bus.after(sent)
                        if batch is None:
                            batch = bus.scene()
                        if not changed and security.clock() - heartbeat >= 15:
                            yield ": heartbeat\n\n"
                            heartbeat = security.clock()
            except ProtocolError:
                return
            finally:
                watch.close()

        return StreamingResponse(stream(), media_type="text/event-stream", headers=HEADERS)

    @router.get("/conversations/{conversation_id}/open")
    async def open_conversation(conversation_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.conversation_open import read_open

        result = await call(read_open, service, conversation_id)
        await call(add_media_sizes, conversation_id, result["history"]["rows"])
        await readable_conversation(conversation_id)
        return await respond(request, dto.ConversationOpenView, result)

    @router.get("/conversations/{conversation_id}/transcript")
    async def transcript(
        conversation_id: str,
        request: Request,
        limit: int = 100,
        cursor: str | None = None,
    ) -> JSONResponse:
        await session(request)
        if not 1 <= limit <= 100 or (cursor and len(cursor) > 2048):
            raise ProtocolError("invalid_command", 422)
        result = await call(service.transcript, conversation_id, limit, cursor)
        await call(add_media_sizes, conversation_id, result["rows"])
        return await respond(request, dto.TranscriptPage, result)

    @router.get("/conversations/{conversation_id}/content/{message_id}")
    async def lazy_content(
        conversation_id: str,
        message_id: str,
        request: Request,
        limit_bytes: int = 65536,
        cursor: str | None = None,
    ) -> JSONResponse:
        await session(request)
        if not 1 <= limit_bytes <= 65536 or (cursor and len(cursor) > 2048):
            raise ProtocolError("invalid_command", 422)
        result = await call(
            service.lazy_content, conversation_id, message_id, limit_bytes, cursor
        )
        await _context(request)
        return await respond(request, dto.LazyContent, result)

    @router.get("/search")
    async def search_library(
        request: Request,
        query: str,
        conversation_id: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
        project: str = "",
    ) -> JSONResponse:
        await session(request)
        if not 1 <= limit <= 50 or len(query) > 200 or (cursor and len(cursor) > 2048) or len(project) > 128:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.conversation_search import search
        from row_bot.application.client_platform import ClientPlatformError

        result = await call(
            search,
            service,
            query,
            conversation_id=conversation_id,
            cursor=cursor,
            limit=limit,
            project=project,
        )
        if conversation_id:
            await readable_conversation(conversation_id)
        readable = set()
        for identity in {item["conversation_id"] for item in result["items"]}:
            try:
                await readable_conversation(identity)
                readable.add(identity)
            except (ClientPlatformError, ProtocolError) as exc:
                if exc.code not in {"not_found", "conversation_deleting"}:
                    raise
        # Delivery filtering never refills a bounded scan or changes its cursor.
        result = {
            **result,
            "items": [
                item for item in result["items"] if item["conversation_id"] in readable
            ],
        }
        return await respond(request, dto.SearchPage, result)

    @router.get("/conversations/{conversation_id}/text/{message_id}")
    async def message_text(
        conversation_id: str,
        message_id: str,
        request: Request,
        cursor: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        if len(message_id) > 128 or (cursor and len(cursor) > 2048):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.message_text import read_text

        return await respond(
            request,
            dto.LazyContent,
            await call(read_text, service, conversation_id, message_id, cursor=cursor),
        )

    @router.get("/conversations/{conversation_id}/history")
    async def history_window(
        conversation_id: str,
        request: Request,
        message_id: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> JSONResponse:
        await session(request)
        if (
            not 1 <= limit <= 100
            or (cursor and len(cursor) > 2048)
            or (message_id and len(message_id) > 256)
        ):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.conversation_search import history_window as read

        result = await call(
            read,
            service,
            conversation_id,
            message_id=message_id,
            cursor=cursor,
            limit=limit,
        )
        await call(add_media_sizes, conversation_id, result["rows"])
        await readable_conversation(conversation_id)
        return await respond(request, dto.TranscriptPage, result)

    @router.get("/conversations/{conversation_id}/workspace")
    async def workspace_view(conversation_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.workspace_setup import conversation_workspace

        result = await call(conversation_workspace, service, conversation_id)
        await readable_conversation(conversation_id)
        return await respond(request, dto.ConversationWorkspace, result)

    @router.post("/conversations/{conversation_id}/composer/query")
    async def composer_query(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.ConversationComposerQuery, 20 * 1024)
        from row_bot.application.conversation_composer import read_conversation_composer

        validate = dictation_validation(request, current, conversation_id)
        result = await call(
            read_conversation_composer,
            conversation_id,
            command_query=body.command_query,
            command_limit=body.command_limit,
            validate=validate,
        )
        await readable_conversation(conversation_id)
        return await respond(request, dto.ConversationComposer, result)

    @router.post("/conversations/{conversation_id}/attachments/fit")
    async def attachment_fit(conversation_id: str, request: Request) -> JSONResponse:
        """How much of each draft file the chat's model would see (H1), for the composer's tiles. Read only."""
        await session(request, lane="view")
        body = await _body(request, dto.AttachmentFitRequest, 16 * 1024)
        await readable_conversation(conversation_id)
        from row_bot.application.attachment_context import attachment_fit as fit

        result = await call(fit, conversation_id, list(body.attachment_refs), body.model_ref or None)
        return await respond(request, dto.AttachmentFitView, result)

    @router.post("/conversations/{conversation_id}/setting-changes/undo")
    async def undo_setting_change(conversation_id: str, request: Request) -> JSONResponse:
        """The person's Undo on a setting Row-Bot changed: their own action, so nothing is asked."""
        await session(request, lane="mutation")
        body = await _body(request, dto.SettingChangeUndoRequest, 1024)
        await readable_conversation(conversation_id)
        from row_bot.application.client_self import undo_setting_change as undo

        result = await call(undo, conversation_id, body.message_id)
        return await respond(request, dto.SettingChangeUndoResult, result)

    @router.get("/conversations/{conversation_id}/used-memories")
    async def used_memories(conversation_id: str, request: Request, message_id: str) -> JSONResponse:
        """The memories one reply used, read when the person opens its details (G2)."""
        await session(request, lane="view")
        if not 0 < len(message_id) <= 256:
            raise ProtocolError("invalid_command", 422)
        await readable_conversation(conversation_id)
        from row_bot.application.used_memories import read_used_memories

        result = await call(read_used_memories, conversation_id, message_id)
        return await respond(request, dto.UsedMemoriesView, result)

    @router.post("/conversations/{conversation_id}/used-memories/hold")
    async def hold_used_memory_for_review(conversation_id: str, request: Request) -> JSONResponse:
        """Hold for review on a memory a reply used: it waits in Knowledge's Review, with Undo (G2)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.UsedMemoryHoldRequest, 1024)
        await readable_conversation(conversation_id)
        from row_bot.application.used_memories import hold_for_review

        result = await call(hold_for_review, conversation_id, body.message_id, body.memory_id)
        return await respond(request, dto.UsedMemoryHoldResult, result)

    @router.post("/conversations/{conversation_id}/used-memories/hold/undo")
    async def undo_hold_used_memory(conversation_id: str, request: Request) -> JSONResponse:
        """Undo Hold for review: the memory comes back exactly as it was, unless it was changed since (G2)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.UsedMemoryHoldRequest, 1024)
        await readable_conversation(conversation_id)
        from row_bot.application.used_memories import undo_hold_for_review

        result = await call(undo_hold_for_review, conversation_id, body.message_id, body.memory_id)
        return await respond(request, dto.UsedMemoryHoldResult, result)

    @router.post("/conversations/{conversation_id}/saved-memories/undo")
    async def forget_saved_memory(conversation_id: str, request: Request) -> JSONResponse:
        """Undo on the Remembered chip: the person's own action, so nothing is asked (G1)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.SavedMemoryForgetRequest, 1024)
        await readable_conversation(conversation_id)
        from row_bot.application.saved_memory_undo import forget_saved_memory as forget

        result = await call(forget, conversation_id, body.message_id, body.revision)
        return await respond(request, dto.SavedMemoryUndoResult, result)

    @router.post("/conversations/{conversation_id}/saved-memories/redo")
    async def restore_saved_memory(conversation_id: str, request: Request) -> JSONResponse:
        """Redo after that Undo: the memory comes back exactly as it was, while its copy is held (G1)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.SavedMemoryUndoRequest, 1024)
        await readable_conversation(conversation_id)
        from row_bot.application.saved_memory_undo import restore_saved_memory as restore

        result = await call(restore, conversation_id, body.message_id)
        return await respond(request, dto.SavedMemoryUndoResult, result)

    @router.get("/guides/page")
    async def guide_page(request: Request, route: str) -> JSONResponse:
        """One of Row-Bot's guides, from the copy this install ships."""
        # Opened by the person's click on a cited guide: a view read, never behind background reads.
        await session(request, lane="view")
        if len(route) > 256:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_self import read_guide_page

        return await respond(request, dto.GuidePageView, await call(read_guide_page, route))

    @router.post("/conversations/{conversation_id}/composer/command")
    async def composer_command(conversation_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        body = await _body(request, dto.SlashCommandRead, 1024)
        await readable_conversation(conversation_id)
        if body.command_id == "status":
            # For the person: never the model's overview, its ids or paths (G6).
            from row_bot.application.client_self import person_status

            # Needs you counts the sidebar's listed conversations too (W3).
            listed = await call(service.list_conversations)
            title, text = "Status", await call(person_status, conversation_id, listed["items"])
        elif body.command_id == "tools":
            from row_bot.tools.row_bot_status_tool import _row_bot_status

            title, text = "Tools", _row_bot_status("tools")
        elif body.command_id == "profiles":
            from row_bot.agent_commands import format_agent_profiles

            title, text = "Agents", format_agent_profiles()
        elif body.command_id == "agents":
            from row_bot.agent_commands import format_agents_status

            title = "Agents"
            text = format_agents_status(parent_thread_id=conversation_id)
        else:
            from row_bot.slash_commands import help_text

            title, text = "Slash Commands", help_text(include_skills=True)
        await readable_conversation(conversation_id)
        return await respond(
            request,
            dto.SlashCommandResult,
            {"command_id": body.command_id, "title": title, "text": str(text)[:16384]},
        )

    @router.get("/conversations/{conversation_id}/delegated")
    async def delegated_activity(
        conversation_id: str, request: Request, cursor: str | None = None
    ) -> JSONResponse:
        await session(request, lane="view")
        if cursor and len(cursor) > 2048:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.delegated_activity import read_activity

        result = await call(read_activity, service, conversation_id, cursor=cursor)
        await call(service._metadata, conversation_id)
        return await respond(request, dto.DelegatedActivityView, result)

    @router.get("/conversations/{conversation_id}/delegated/{run_id}")
    async def delegated_run(
        conversation_id: str, run_id: str, request: Request
    ) -> JSONResponse:
        await session(request)
        if len(run_id) > 128:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.delegated_activity import read_run

        result = await call(read_run, service, conversation_id, run_id)
        await call(service._metadata, conversation_id)
        return await respond(request, dto.DelegatedRun, result)

    @router.get("/conversations/{conversation_id}/draft")
    async def draft_view(conversation_id: str, request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.conversation_drafts import read_draft

        result = await call(read_draft, service, conversation_id)
        await readable_conversation(conversation_id)
        return await respond(request, dto.DraftView, result)

    @router.get("/conversations/{conversation_id}/answer-state")
    async def answer_state_view(conversation_id: str, request: Request) -> JSONResponse:
        """The person's ticks and sent choices on this chat's answer components (F3): read as the reply is
        shown, so it doesn't wait behind background reads (the client paces it the same way)."""
        await session(request, lane="view")
        from row_bot.application.answer_state import read_answer_state

        result = await call(read_answer_state, service, conversation_id)
        return await respond(request, dto.AnswerStateView, result)

    @router.put("/conversations/{conversation_id}/answer-state")
    async def answer_state_save(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.AnswerStateChange, 80 * 1024)
        from row_bot.application.answer_state import save_answer_state

        return await respond(
            request,
            dto.AnswerStateView,
            await call(
                save_answer_state,
                service,
                conversation_id,
                body.model_dump(mode="json"),
                dispatch_validation(request, current),
            ),
        )

    @router.get("/conversations/{conversation_id}/skill-offers")
    async def skill_offers_view(conversation_id: str, request: Request) -> JSONResponse:
        """This chat's "Save as a skill" offers and drafts (C1)."""
        await session(request)
        from row_bot.application.skill_offer_views import read_skill_offers

        result = await call(read_skill_offers, service, conversation_id)
        return await respond(request, dto.SkillOfferPage, result)

    @router.post("/conversations/{conversation_id}/skill-offers/draft")
    async def skill_offer_draft(conversation_id: str, request: Request) -> JSONResponse:
        """Draft a skill from one reply's turn, on the chat's own model, for the person to review."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SkillDraftRequest, 4096)
        from row_bot.application.skill_offer_views import draft_skill

        result = await call(
            draft_skill, service, conversation_id, body.model_dump(mode="json"),
            dispatch_validation(request, current),
        )
        return await respond(request, dto.SkillOfferPage, result)

    @router.post("/conversations/{conversation_id}/browser/demo/{demo_id}/draft")
    async def skill_demo_draft(conversation_id: str, demo_id: str, request: Request) -> JSONResponse:
        """Show Row-Bot how (C3): draft a skill from the steps the person showed, for their review."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SkillDemoDraftRequest, 4096)
        if len(demo_id or "") != 32 or any(char not in "0123456789abcdef" for char in demo_id):
            raise ProtocolError("demo_missing", 404)
        from row_bot.application.skill_offer_views import draft_demo_skill

        result = await call(
            draft_demo_skill, service, conversation_id, demo_id, body.model_dump(mode="json"),
            dispatch_validation(request, current),
        )
        return await respond(request, dto.SkillOfferPage, result)

    @router.post("/skills/{name}/try")
    async def skill_try(name: str, request: Request) -> JSONResponse:
        """Try it: a new chat with the saved skill pinned and its request in the composer, not sent."""
        current = await session(request, lane="mutation")
        from row_bot.application.skill_offer_views import try_skill

        result = await call(try_skill, service, name, dispatch_validation(request, current))
        return await respond(request, dto.SkillTryResult, result)

    @router.post("/conversations/{conversation_id}/skill-offers/{offer_id}/dismiss")
    async def skill_offer_dismiss(conversation_id: str, offer_id: str, request: Request) -> JSONResponse:
        """"Not now": the offer closes; its task isn't offered again for 30 days."""
        current = await session(request, lane="mutation")
        from row_bot.application.skill_offer_views import dismiss_skill_offer

        result = await call(
            dismiss_skill_offer, service, conversation_id, offer_id, dispatch_validation(request, current)
        )
        return await respond(request, dto.SkillOfferPage, result)

    @router.get("/conversations/{conversation_id}/queue")
    async def queue_view(
        conversation_id: str,
        request: Request,
        generation_id: str = "",
        cursor: str | None = None,
        limit: int = 100,
        waiting: bool = False,
    ) -> JSONResponse:
        await session(request)
        if (
            not 1 <= limit <= 256
            or len(generation_id) > 128
            or (cursor and len(cursor) > 2048)
        ):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_queue import read_queue

        result = await call(
            read_queue,
            service,
            conversation_id,
            generation_id=generation_id,
            cursor=cursor,
            limit=limit,
            waiting=waiting,
        )
        await call(service._metadata, conversation_id)
        return await respond(request, dto.ClientQueueView, asdict(result))

    @router.get("/conversations/{conversation_id}/linked-chats")
    async def linked_chats(conversation_id: str, request: Request, ids: str) -> JSONResponse:
        """The names of the chats an answer here links to, by their ids."""
        await session(request)
        from row_bot.chat_links import MAX_LOOKUPS, is_chat_id, look_up

        asked = ids.split(",")
        if len(asked) > MAX_LOOKUPS or not all(is_chat_id(item) for item in asked):
            raise ProtocolError("invalid_command", 422)
        await readable_conversation(conversation_id)
        found = await call(look_up, asked, viewer=conversation_id)
        return await respond(request, dto.LinkedChatNames, {"items": found})

    @router.get("/conversations/{conversation_id}/links")
    async def conversation_links(conversation_id: str, request: Request) -> JSONResponse:
        """The conversations this one started, proposed or messaged, with what each is doing."""
        # Its card is in the chat the person is looking at: a view read, never behind background reads.
        await session(request, lane="view")
        await call(service._metadata, conversation_id)
        from row_bot.linked_conversations import links, unread

        cards = await call(links, conversation_id)
        items = [{key: value for key, value in card.items() if key != "kind"} for card in cards]
        waiting = await call(unread, conversation_id)
        return await respond(request, dto.ConversationLinkPage, {"schema_version": 1, "items": items, **waiting})

    @router.get("/conversations/{conversation_id}/steering")
    async def steering_view(
        conversation_id: str,
        request: Request,
        generation_id: str = "",
        cursor: str | None = None,
        limit: int = 100,
    ) -> JSONResponse:
        await session(request)
        if (
            not 1 <= limit <= 256
            or len(generation_id) > 128
            or (cursor and len(cursor) > 2048)
        ):
            raise ProtocolError("invalid_command", 422)
        from row_bot.agent_orchestrator import read_parent_steering, OrchestrationError

        await call(service._metadata, conversation_id)
        try:
            result = await call(
                read_parent_steering,
                conversation_id,
                generation_id=generation_id,
                cursor=cursor,
                limit=limit,
            )
        except OrchestrationError:
            raise ProtocolError(
                "cursor_expired" if cursor else "invalid_command",
                410 if cursor else 422,
            ) from None
        await call(service._metadata, conversation_id)
        return await respond(request, dto.ParentSteeringView, asdict(result))

    @router.put("/conversations/{conversation_id}/draft")
    async def draft_save(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DraftSave)
        from row_bot.application.conversation_drafts import save_draft

        return await respond(
            request,
            dto.DraftView,
            await call(
                save_draft,
                service,
                conversation_id,
                body.model_dump(mode="json"),
                dispatch_validation(request, current),
            ),
        )

    @router.post("/conversations/{conversation_id}/draft/handover")
    async def draft_handover(conversation_id: str, request: Request) -> JSONResponse:
        """An incognito chat's text from before it stayed in its window, for the first window that opens it."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DraftHandoverRequest)
        from row_bot.application.conversation_drafts import hand_over

        return await respond(
            request,
            dto.DraftHandover,
            await call(hand_over, service, conversation_id, str(body.claim), body.kept,
                       dispatch_validation(request, current)),
        )

    async def command(
        target: str,
        request: Request,
        *,
        approval: bool = False,
        create: bool = False,
        resource_setup: bool = False,
        task_command: bool = False,
        provider_command: bool = False,
        mcp_command: bool = False,
        document_command: bool = False,
    ) -> JSONResponse:
        body = await _body(request, Command, 16384 if approval else JSON_LIMIT)
        current = await session(
            request,
            lane="control"
            if body.type
            in {
                "conversation.stop",
                "agent.stop",
                "task.stop",
                "approval.resolve",
                "workspace.process.stop",
                "workspace.process.recover",
                "provider.subscription.cancel",
            }
            or body.type == "mcp.runtime.control"
            and body.payload["operation"] == "disconnect"
            else "mutation",
        )
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        if approval != (body.type == "approval.resolve") or create != (
            body.type == "conversation.create"
        ):
            raise ProtocolError("invalid_command", 422)
        if task_command != (
            body.type
            in {
                "task.create",
                "task.update",
                "task.delete",
                "task.duplicate",
                "task.delivery.update",
                "task.settings.update",
                "task.webhook.rotate",
                "task.run",
                "task.stop",
            }
        ):
            raise ProtocolError("invalid_command", 422)
        if provider_command != body.type.startswith("provider."):
            raise ProtocolError("invalid_command", 422)
        if mcp_command != body.type.startswith("mcp."):
            raise ProtocolError("invalid_command", 422)
        if document_command != body.type.startswith("document."):
            raise ProtocolError("invalid_command", 422)
        if resource_setup and body.type not in {
            "resource.setup",
            "resource.continue",
            "resource.forget",
        }:
            raise ProtocolError("invalid_command", 422)
        try:
            key = str(UUID(request.headers.get("idempotency-key", "")))
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        wire = body.model_dump(mode="json")
        if body.type == "artifact.share":
            security.consume_nonce(
                current,
                body.payload["target"]["resource_id"],
                body.payload["target"]["resource_revision"],
                body.payload["review_id"],
                body.payload["nonce"],
                str(body.command_id),
            )
            wire["payload"] = {k: v for k, v in wire["payload"].items() if k != "nonce"}
        if body.type == "workspace.process.start":
            wire["payload"] = {k: v for k, v in wire["payload"].items() if k != "nonce"}
        if provider_command or mcp_command:
            wire["payload"] = {k: v for k, v in wire["payload"].items() if k != "nonce"}
        if body.type == "artifact.preset.mutate":
            wire["payload"] = {k: v for k, v in wire["payload"].items() if k != "nonce"}
        if approval:
            try:
                previous = await call(
                    service.receipt, security.instance_id, str(body.command_id)
                )
            except Exception as exc:
                if getattr(exc, "code", None) != "not_found":
                    raise
                previous = None
            if not previous or previous.get("status") not in {"completed", "accepted"}:
                view = await call(service.get_approval, target)
                security.consume_nonce(
                    current,
                    target,
                    body.expected_revision,
                    str(view["action_digest"]),
                    body.payload["nonce"],
                    str(body.command_id),
                )
            wire["payload"] = {k: v for k, v in wire["payload"].items() if k != "nonce"}
        # Revalidate after asynchronous reads, before entering the durable command owner.
        await _context(request)
        validate_access = dispatch_validation(request, current)
        folder = None
        native_folder_scope = None
        root_folder: tuple[str, bool] | None = None
        if (
            body.type == "resource.setup"
            and body.payload.get("intent") == "new_conversation"
            and body.payload.get("folder_grant") is not None
        ):
            # A saved-workspace conversation never consumes a folder capability.
            raise ProtocolError("invalid_command", 422)
        if body.type in {"resource.setup", "resource.continue"} and body.payload.get(
            "root_folder"
        ) is not None:
            # A folder chosen in the workspace root's folder browser (F19), from any signed-in
            # device: checked against the root here and again just before the setup runs.
            from row_bot.developer import workspace_folders

            root_folder = (
                str(body.payload["root_folder"]),
                body.type == "resource.continue"
                or body.payload.get("clone_workspace") is not None
                or body.payload.get("empty_workspace") is not None,
            )
            try:
                folder = await call(
                    workspace_folders.authorize, root_folder[0], parent=root_folder[1]
                )
            except workspace_folders.FolderRefused as exc:
                raise ProtocolError(exc.code, _STATUS[exc.code]) from None
        if body.type in {"resource.setup", "resource.continue"} and body.payload.get(
            "folder_grant"
        ):
            context = await _context(request)
            if not on_this_computer(context):
                raise ProtocolError("action_denied", 403)  # a pick in the desktop app's own picker

            def validate_native_folder(scope: Any) -> None:
                if not security.authorize_native_grant(
                    scope.authority_grant,
                    session_id=scope.session_id,
                    policy_revision=scope.policy_revision,
                    instance_id=scope.instance_id,
                    window_id=scope.window_id,
                    window_epoch=scope.window_epoch,
                ):
                    raise ProtocolError("action_denied", 403)

            exact = await call(
                folder_selections.consume_exact_resource,
                body.payload["folder_grant"],
                current.id,
                validate_native_folder,
            )
            if exact is None:
                folder = await call(
                    folder_selections.resolve,
                    body.payload["folder_grant"],
                    current.id,
                )
            else:
                folder, native_folder_scope = exact

        def validate_dispatch() -> None:
            validate_access()
            if body.type == "artifact.share":
                security.consume_nonce(
                    current,
                    body.payload["target"]["resource_id"],
                    body.payload["target"]["resource_revision"],
                    body.payload["review_id"],
                    body.payload["nonce"],
                    str(body.command_id),
                )
            if root_folder is not None:
                from row_bot.developer import workspace_folders

                try:
                    again = workspace_folders.authorize(root_folder[0], parent=root_folder[1])
                except workspace_folders.FolderRefused as exc:
                    raise ProtocolError(exc.code, _STATUS[exc.code]) from None
                if again.path != folder.path or again.scope_root != folder.scope_root:
                    raise ProtocolError("workspace_folder_refused", 403)
            elif folder is not None:
                if native_folder_scope is not None:
                    validate_native_folder(native_folder_scope)
                    if not folder.path.is_dir():
                        raise ProtocolError("resource_unavailable", 404)
                else:
                    folder_selections.resolve(body.payload["folder_grant"], current.id)
            if approval and (
                not previous or previous.get("status") not in {"completed", "accepted"}
            ):
                # Recheck the exact current stored action, policy and nonce deadline
                # after the admission lock wait, immediately before CAS/effect.
                latest = service.get_approval(target)
                security.consume_nonce(
                    current,
                    target,
                    body.expected_revision,
                    str(latest["action_digest"]),
                    body.payload["nonce"],
                    str(body.command_id),
                )

        def validate_process_approval(review: dict) -> None:
            validate_access()
            security.consume_nonce(
                current,
                review["resource_id"],
                review["resource_revision"],
                review["action_digest"],
                body.payload["nonce"],
                str(body.command_id),
            )

        if document_command:
            from row_bot.application.document_commands import (
                execute_document_command,
                public_receipt,
            )
            from row_bot.runtime.admissions import keyed_digest

            def validate_document_review(original: dict, review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "documents:" + (review["document_id"] or "all"),
                    review["source_revision"],
                    keyed_digest(review),
                    original["payload"]["review_id"],
                    original["command_id"],
                )

            def validate_document_action(kind: str) -> None:
                validate_access()
                if kind not in {"document.remove", "document.removal.retry"}:
                    raise ProtocolError("action_denied", 403)
                # The explicit settings confirmation binds current saved policy;
                # the review callback rechecks it at every canonical effect.

            result = await call(
                execute_document_command,
                wire,
                owner_id=current.id,
                authority_id=current.id,
                key=key,
                validate=validate_access,
                validate_action=validate_document_action,
                validate_review=validate_document_review,
            )
            return await respond(
                request, dto.DocumentRemovalReceipt, public_receipt(result)
            )
        if body.type == "mcp.runtime.control":
            from row_bot.application.capability_runtime_controls import (
                execute_mcp_runtime_command,
                review_mcp_runtime_command,
                public_receipt,
            )
            from row_bot.runtime.admissions import read_command_metadata

            def validate_runtime_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "settings:mcp-runtime:" + review["server_id"],
                    review["resource_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            def validate_admitted_runtime_review(review: dict, runtime_id: str) -> None:
                validate_access()
                security.consume_admitted_mcp_nonce(
                    current,
                    "settings:mcp-runtime:" + review["server_id"],
                    review["resource_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                    server_id=review["server_id"],
                    runtime_id=runtime_id,
                )

            original = await call(
                read_command_metadata, security.instance_id, str(body.command_id)
            )
            if original is None:
                reviewed = await call(
                    review_mcp_runtime_command,
                    **wire["payload"],
                    validate=validate_access,
                )
                await call(validate_runtime_review, reviewed)
            result = await call(
                execute_mcp_runtime_command,
                owner_id=security.instance_id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_runtime_review,
                validate_admitted_review=validate_admitted_runtime_review,
            )
            return await respond(request, dto.CommandReceipt, public_receipt(result))
        if body.type == "mcp.facade.control":
            # "Enable in chat" (B130): external MCP tools reach the chat.
            from row_bot.application.native_mcp_controls import (
                execute_native_mcp_command,
                public_receipt as native_public_receipt,
            )
            from row_bot.runtime.admissions import keyed_digest, read_command_metadata

            def validate_chat_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "settings:mcp-chat",
                    review["resource_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            chat_intent = {
                "resource_revision": body.payload["resource_revision"],
                "enabled": body.payload["enabled"],
            }
            reviewed = {**chat_intent, "action_digest": await call(keyed_digest, chat_intent)}
            original = await call(
                read_command_metadata, security.instance_id, str(body.command_id)
            )
            if original is None:
                await call(validate_chat_review, reviewed)
            result = await call(
                execute_native_mcp_command,
                owner_id=security.instance_id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=lambda _review: validate_access(),
            )
            return await respond(request, dto.CommandReceipt, native_public_receipt(result))
        if body.type in {"mcp.configuration.save", "mcp.configuration.control"}:
            from row_bot.application.capability_configuration_controls import (
                execute_mcp_configuration_command,
                public_receipt,
            )
            from row_bot.application.capability_policy_controls import (
                execute_mcp_policy_command,
            )
            from row_bot.runtime.admissions import keyed_digest, read_command_metadata

            def validate_mcp_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "settings:mcp",
                    review["configuration_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            reviewed = {
                "configuration_revision": body.payload["configuration_revision"],
                "action_digest": await call(
                    keyed_digest,
                    {
                        "revision": body.payload["configuration_revision"],
                        "intent": body.payload["intent"],
                    },
                ),
            }
            original = await call(
                read_command_metadata, security.instance_id, str(body.command_id)
            )
            # Existing exact commands only reconcile private publication proof.
            # Their canonical verifier still rejects any changed intent/key;
            # expired effect approval must not prevent read-only recovery.
            if original is None:
                await call(validate_mcp_review, reviewed)
            execute_configuration = (
                execute_mcp_policy_command
                if body.type == "mcp.configuration.control"
                else execute_mcp_configuration_command
            )
            result = await call(
                execute_configuration,
                owner_id=security.instance_id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_mcp_review,
            )
            return await respond(request, dto.CommandReceipt, public_receipt(result))
        if body.type == "provider.default_model.save":
            from row_bot.application.provider_default_model import execute_default_model
            from row_bot.runtime.admissions import keyed_digest

            def validate_default_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "default_model",
                    review["settings_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            intent = {
                name: body.payload[name]
                for name in ("settings_revision", "provider_id", "model_id")
            }
            await call(
                validate_default_review,
                {**intent, "action_digest": await call(keyed_digest, intent)},
            )
            result = await call(
                execute_default_model,
                owner_id=security.instance_id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_default_review,
            )
            return await respond(request, dto.CommandReceipt, result)
        if body.type in {
            "provider.subscription.client_id.save",
            "provider.subscription.client_id.reset",
        }:
            from row_bot.application.subscription_options import (
                COMMANDS,
                execute_options,
                review_options,
            )
            from row_bot.runtime.admissions import read_command_metadata

            operation = next(
                name for name, kind in COMMANDS.items() if kind == body.type
            )

            def validate_options_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "subscription-options:" + review["provider_id"],
                    review["provider_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            original = await call(
                read_command_metadata, current.id, str(body.command_id)
            )
            if original is None:
                reviewed = await call(
                    review_options,
                    body.payload["provider_id"],
                    body.payload["provider_revision"],
                    operation,
                    body.payload.get("value"),
                    validate=validate_access,
                )
                await call(validate_options_review, reviewed)
            result = await call(
                execute_options,
                owner_id=current.id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_options_review,
            )
            return await respond(request, dto.SubscriptionOptionsResult, result)
        if body.type == "provider.subscription.probe":
            from row_bot.application.subscription_probes import (
                execute_probe,
                review_probe,
            )
            from row_bot.runtime.admissions import read_command_metadata

            def validate_probe_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "subscription-probe:" + review["provider_id"],
                    review["provider_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            original = await call(
                read_command_metadata, current.id, str(body.command_id)
            )
            approved = None
            if original is None:
                approved = await call(
                    review_probe, **wire["payload"], validate=validate_access
                )
                await call(validate_probe_review, approved)

            def validate_probe_access() -> None:
                validate_access()
                if approved is not None:
                    validate_probe_review(approved)

            result = await call(
                execute_probe,
                flows=service.subscription_flows,
                owner_id=current.id,
                key=key,
                command=wire,
                validate=validate_probe_access,
                validate_review=validate_probe_review,
            )
            return await respond(request, dto.SubscriptionProbeCommandResult, result)
        if body.type.startswith("provider.subscription."):
            from row_bot.runtime.admissions import keyed_digest, read_command_metadata

            operation = body.type.removeprefix("provider.subscription.")

            def validate_subscription_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "subscription:" + review["provider_id"],
                    review["provider_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            intent = {
                name: body.payload.get(name)
                for name in (
                    "provider_id",
                    "provider_revision",
                    "value",
                    "flow_id",
                    "server_epoch",
                )
            }
            intent["operation"] = operation
            original = await call(
                read_command_metadata, current.id, str(body.command_id)
            )
            if original is None:
                await call(
                    validate_subscription_review,
                    {**intent, "action_digest": await call(keyed_digest, intent)},
                )
            result = await call(
                service.subscription_flows.execute,
                owner_id=current.id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_subscription_review,
            )
            return await respond(request, dto.SubscriptionActionResult, result)
        if provider_command and not body.type.startswith(
            ("provider.credential.", "provider.custom_credential.")
        ):
            from row_bot.application.provider_configuration_controls import (
                execute_provider_configuration,
            )
            from row_bot.runtime.admissions import keyed_digest

            def validate_configuration_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    "provider_configuration",
                    review["configuration_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            reviewed = {
                "configuration_revision": body.payload["configuration_revision"],
                "action_digest": await call(
                    keyed_digest,
                    {
                        "operation": body.type,
                        "revision": body.payload["configuration_revision"],
                        "payload": body.payload["fields"],
                    },
                ),
            }
            await call(validate_configuration_review, reviewed)
            result = await call(
                execute_provider_configuration,
                owner_id=security.instance_id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_configuration_review,
            )
            return await respond(request, dto.CommandReceipt, result)
        if provider_command:
            from row_bot.application.provider_settings_commands import (
                execute_provider_settings_command,
            )

            if body.type.startswith("provider.custom_credential."):
                from row_bot.application.provider_custom_credentials import (
                    execute_custom_provider_credentials,
                )

                execute_provider_settings_command = execute_custom_provider_credentials

            def validate_provider_review(review: dict) -> None:
                validate_access()
                security.consume_nonce(
                    current,
                    review["provider_id"],
                    review["provider_revision"],
                    review["action_digest"],
                    body.payload["nonce"],
                    str(body.command_id),
                )

            from row_bot.runtime.admissions import keyed_digest

            intent = {
                "provider_id": body.payload["provider_id"],
                "provider_revision": body.payload["provider_revision"],
                "operation": body.type.rsplit(".", 1)[1],
                "value": body.payload.get("value"),
            }
            await call(
                validate_provider_review,
                {**intent, "action_digest": await call(keyed_digest, intent)},
            )
            result = await call(
                execute_provider_settings_command,
                owner_id=security.instance_id,
                key=key,
                command=wire,
                validate=validate_access,
                validate_review=validate_provider_review,
            )
            if "credential" in result:
                result = {
                    **result,
                    "credential": {
                        name: value
                        for name, value in result["credential"].items()
                        if name not in {"display_name", "kept_keys"}
                    },
                }
            return await respond(request, dto.CommandReceipt, result)

        def validate_preset_confirmation(review: dict) -> None:
            from row_bot.runtime.admissions import keyed_digest

            validate_access()
            digest = keyed_digest(
                {"command_id": review["command_id"], "payload": review["payload"]}
            )
            identity = review["payload"]["target"]
            security.consume_nonce(
                current,
                identity["resource_id"],
                identity["resource_revision"],
                digest,
                body.payload["nonce"],
                str(body.command_id),
            )

        def resolve_asset_upload(upload_id: str) -> bytes:
            return uploads.read_staged(
                current.id,
                upload_id,
                conversation_id=target,
                name=body.payload["filename"],
                validate=validate_access,
            )

        if body.type == "artifact.preset.mutate":
            # Reject forged review material before claiming its command identity;
            # the canonical owner repeats this check under the project lock.
            await call(validate_preset_confirmation, wire)
        result = await call(
            service.execute,
            owner_id=security.instance_id,
            idempotency_key=key,
            command=wire,
            target=target,
            validate=validate_dispatch,
            # Same authority either way; the label says whose screen the turn
            # is on, which Computer Use needs (it drives this computer's own).
            runtime_surface=(
                "normal_chat"
                if on_this_computer(await _context(request))
                else "remote_client"
            ),
            **(
                {"validate_approval": validate_process_approval}
                if body.type == "workspace.process.start"
                else {}
            ),
            **(
                {"validate_approval": validate_preset_confirmation}
                if body.type == "artifact.preset.mutate"
                else {}
            ),
            **(
                {"resolve_upload": resolve_asset_upload}
                if body.type in {"artifact.asset.upload", "artifact.document.import"}
                else {}
            ),
            **({"authorized_folder": folder} if folder is not None else {}),
        )
        accepted = result.get("status") == "accepted"
        return await respond(
            request, dto.CommandReceipt, result, status_code=202 if accepted else 200
        )

    @router.post("/conversations/commands")
    async def create_conversation(request: Request) -> JSONResponse:
        return await command("conversations", request, create=True)

    @router.post("/conversations/{conversation_id}/commands")
    async def conversation_command(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        return await command(conversation_id, request)

    @router.post("/resources/commands")
    async def setup_resource(request: Request) -> JSONResponse:
        return await command("resources", request, resource_setup=True)

    @router.post("/tasks/commands")
    async def task_mutation(request: Request) -> JSONResponse:
        return await command("tasks", request, task_command=True)

    @router.get("/tasks/delivery-defaults")
    async def task_delivery_defaults(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.task_delivery_controls import (
            read_task_delivery_defaults,
        )

        result = await call(
            read_task_delivery_defaults,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.TaskDeliverySnapshot, result)

    @router.get("/tasks/{task_id}/editing")
    async def task_editing(task_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.task_controls import TaskControlError, get_task_editor

        try:
            result = await call(get_task_editor, task_id)
        except TaskControlError as exc:
            raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from exc
        return await respond(request, dto.TaskEditorSnapshot, asdict(result))

    async def settings_query(
        request: Request, task_id: str, *, review: bool = False, lane: str = "query"
    ) -> JSONResponse:
        await session(request, lane=lane)
        from row_bot.application.task_settings_controls import (
            TaskSettingsError,
            TaskSettingsFields,
            get_task_settings,
            review_task_settings,
        )

        fields = await _body(request, dto.TaskSettingsFields) if review else None
        try:
            result = (
                await call(
                    review_task_settings,
                    task_id,
                    TaskSettingsFields(**fields.model_dump()),
                )
                if fields
                else await call(get_task_settings, task_id)
            )
        except TaskSettingsError as exc:
            raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from exc
        return await respond(request, dto.TaskSettingsSnapshot, asdict(result))

    @router.get("/tasks/{task_id}/settings")
    async def task_settings(task_id: str, request: Request) -> JSONResponse:
        return await settings_query(request, task_id, lane="view")

    @router.post("/tasks/{task_id}/settings-review")
    async def task_settings_review(task_id: str, request: Request) -> JSONResponse:
        return await settings_query(request, task_id, review=True)

    @router.get("/tasks/{task_id}/webhook-configuration")
    async def task_webhook_configuration(
        task_id: str, revision: str, request: Request
    ) -> Response:
        current = await session(request, lane="view")
        from row_bot.application.task_settings_controls import (
            TaskSettingsError,
            export_webhook_configuration,
        )

        validate = dispatch_validation(request, current)
        try:
            payload = await call(
                export_webhook_configuration,
                task_id,
                expected_revision=revision,
                validate=validate,
            )
        except TaskSettingsError as exc:
            raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from exc
        await call(validate)
        return Response(
            payload,
            media_type="application/octet-stream",
            headers={
                **HEADERS,
                "Content-Disposition": 'attachment; filename="workflow-webhook.json"',
                "Content-Security-Policy": "sandbox; default-src 'none'",
            },
        )

    async def task_query(
        request: Request, model: Any, operation: Callable, *args: Any, lane: str = "query", **kwargs: Any
    ) -> JSONResponse:
        await session(request, lane=lane)
        from row_bot.application.task_execution import TaskExecutionError

        try:
            result = await call(operation, *args, **kwargs)
        except TaskExecutionError as exc:
            raise ProtocolError(exc.code, _STATUS.get(exc.code, 409)) from exc
        return await respond(request, model, asdict(result))

    @router.get("/tasks/{task_id}/run-review")
    async def task_run_review(task_id: str, request: Request) -> JSONResponse:
        from row_bot.application.task_execution import (
            TaskRunReview,
            get_task_run_review,
        )
        from row_bot.tools.registry import get_enabled_tools

        def read() -> TaskRunReview:
            return get_task_run_review(
                task_id, enabled_tool_names=[tool.name for tool in get_enabled_tools()]
            )

        return await task_query(request, dto.TaskRunReview, read, lane="view")

    @router.get("/tasks/{task_id}/runs")
    async def task_runs(
        task_id: str, request: Request, cursor: str | None = None, limit: int = 50
    ) -> JSONResponse:
        from row_bot.application.task_execution import list_task_runs

        return await task_query(
            request,
            dto.TaskRunPage,
            list_task_runs,
            task_id,
            cursor=cursor,
            limit=limit,
            lane="view",
        )

    @router.get("/tasks/{task_id}/runs/{run_id}")
    async def task_run(task_id: str, run_id: str, request: Request) -> JSONResponse:
        from row_bot.application.task_execution import get_task_run

        return await task_query(
            request, dto.TaskRunSummary, get_task_run, task_id, run_id
        )

    @router.post("/resources/folder-selection")
    async def select_folder(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        # The system's folder picker opens on this computer's screen.
        require_this_computer(await _context(request))
        result = await call(
            folder_selections.pick, current.id, dispatch_validation(request, current)
        )
        return await respond(request, dto.FolderGrantView, result)

    @router.post("/resources/folder-selection/claim")
    async def claim_folder(request: Request) -> JSONResponse:
        # The desktop server has no window, so a setting's folder is picked in
        # the desktop window and its one-use reference claimed here (B280).
        current = await session(request, lane="mutation")
        require_native_local(request, await _context(request))
        body = await _body(request, dto.FolderGrantClaim, 1024)

        def validate_native_folder(scope: Any) -> None:
            if not security.authorize_native_grant(
                scope.authority_grant,
                session_id=scope.session_id,
                policy_revision=scope.policy_revision,
                instance_id=scope.instance_id,
                window_id=scope.window_id,
                window_epoch=scope.window_epoch,
            ):
                raise ProtocolError("action_denied", 403)

        result = await call(
            folder_selections.claim_exact,
            body.reference,
            current.id,
            validate_native_folder,
            intent="settings_folder",
            destination="settings",
        )
        if result is None:
            raise ProtocolError("capability_revoked", 409)
        return await respond(request, dto.FolderGrantView, result)

    async def wiki_scope(
        request: Request, current: Any, grant_id: str
    ) -> tuple[Any, Callable[[], None]]:
        context = await _context(request)
        if not on_this_computer(context):
            raise ProtocolError("action_denied", 403)  # a pick in the desktop app's own picker
        folder = await call(folder_selections.resolve, grant_id, current.id)
        from row_bot.application.wiki_commands import WikiScope
        from row_bot.file_ownership import directory_identity
        import hashlib
        import os

        identity = await call(directory_identity, folder.path, parent=True)
        scope_id = hashlib.sha256(
            f"{os.path.normcase(str(folder.path))}\0{identity}".encode("utf-8")
        ).hexdigest()
        scope = WikiScope(scope_id, folder.path, identity)
        validate_access = dispatch_validation(request, current)

        def validate() -> None:
            validate_access()
            selected = folder_selections.resolve(grant_id, current.id)
            if (
                selected.path != scope.vault
                or directory_identity(selected.path, parent=True) != scope.identity
            ):
                raise ProtocolError("capability_revoked", 403)

        return scope, validate

    @router.get("/settings/wiki")
    async def wiki_status(
        request: Request, folder_grant: str | None = None
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.wiki_commands import read_wiki_status

        if folder_grant:
            scope, validate = await wiki_scope(request, current, folder_grant)
        else:
            scope, validate = None, dispatch_validation(request, current)
        # At this computer Row-Bot checks its own saved folder; another device is told to look there.
        result = await call(read_wiki_status, scope=scope, validate=validate,
                            saved=on_this_computer(await _context(request)))
        return await respond(request, dto.WikiStatus, result)

    @router.post("/settings/wiki/open-folder")
    async def wiki_open_folder(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        # The file manager opens on this computer's screen.
        require_this_computer(await _context(request))
        from row_bot.application.wiki_commands import open_configured_wiki_folder

        result = await call(
            open_configured_wiki_folder,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.WikiOpenFolderResult, result)

    @router.get("/settings/wiki/copies")
    async def wiki_copies(request: Request) -> JSONResponse:
        """Where older copies with the person's own notes are. Slow the first time, so no other page asks."""
        current = await session(request)
        from row_bot.application.settings_snapshot import read_wiki_copies

        result = await call(read_wiki_copies, validate=dispatch_validation(request, current))
        return await respond(request, dto.WikiCopies, result)

    @router.delete("/settings/wiki/kept-notes/{note_id}")
    async def wiki_kept_note_delete(note_id: str, request: Request) -> JSONResponse:
        """Delete one file of the person's own notes from a deleted memory's article."""
        current = await session(request, lane="mutation")
        from row_bot.application.wiki_commands import delete_kept_note

        result = await call(delete_kept_note, note_id, validate=dispatch_validation(request, current))
        return await respond(request, dto.WikiKeptNoteDeleted, result)

    @router.get("/settings/wiki/articles")
    async def wiki_articles(
        request: Request, folder_grant: str, cursor: str | None = None, limit: int = 50
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.wiki_commands import read_wiki_articles

        scope, validate = await wiki_scope(request, current, folder_grant)
        result = await call(
            read_wiki_articles,
            scope=scope,
            cursor=cursor,
            limit=limit,
            validate=validate,
        )
        return await respond(request, dto.WikiArticlePage, result)

    @router.get("/settings/wiki/articles/{article_id}")
    async def wiki_article(
        article_id: str, request: Request, folder_grant: str
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.wiki_commands import read_wiki_article

        scope, validate = await wiki_scope(request, current, folder_grant)
        result = await call(
            read_wiki_article, scope=scope, article_id=article_id, validate=validate
        )
        return await respond(request, dto.WikiArticle, result)

    @router.post("/settings/wiki/review")
    async def wiki_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.WikiReviewRequest, 256 * 1024)
        from row_bot.application.wiki_commands import review_wiki_command

        scope, validate = await wiki_scope(request, current, body.folder_grant)
        payload = body.payload.model_dump(mode="json")
        result = await call(
            review_wiki_command, body.action, payload, scope=scope, validate=validate
        )
        result["review_id"] = security.approval_nonce(
            current,
            "wiki:" + result["scope_id"],
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.WikiReview, result)

    @router.get("/settings/wiki/commands/{command_id}")
    async def wiki_receipt(
        command_id: UUID, request: Request, folder_grant: str
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.wiki_commands import read_wiki_receipt

        scope, validate = await wiki_scope(request, current, folder_grant)
        result = await call(
            read_wiki_receipt,
            owner_id=current.id,
            authority_id=current.id,
            command_id=str(command_id),
            scope=scope,
            validate=validate,
        )
        return await respond(request, dto.WikiReceipt, result)

    @router.post("/settings/wiki/commands")
    async def wiki_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 256 * 1024)
        kinds = {
            "wiki.configure",
            "wiki.publish",
            "wiki.rebuild",
            "wiki.import",
            "wiki.sync",
        }
        if body.type not in kinds or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        grant_id = body.payload["folder_grant"]
        scope, validate = await wiki_scope(request, current, grant_id)
        wire = body.model_dump(mode="json")
        wire["payload"] = {
            name: value
            for name, value in wire["payload"].items()
            if name != "folder_grant"
        }
        from row_bot.application.wiki_commands import execute_wiki_command

        def validate_review(original: dict, review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "wiki:" + review["scope_id"],
                review["revision"],
                review["action_digest"],
                original["payload"]["review_id"],
                original["command_id"],
            )

        def validate_action(kind: str) -> None:
            validate()
            if kind not in kinds:
                raise ProtocolError("action_denied", 403)

        result = await call(
            execute_wiki_command,
            wire,
            owner_id=current.id,
            authority_id=current.id,
            key=key,
            scope=scope,
            validate=validate,
            validate_action=validate_action,
            validate_review=validate_review,
        )
        return await respond(request, dto.WikiReceipt, result)

    @router.get("/settings/channels")
    async def channels(
        request: Request, query: str = "", limit: int = 50
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.channel_controls import read_channels

        result = await call(
            read_channels,
            query=query,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.ChannelPage, result)

    @router.post("/settings/channels/review")
    async def channel_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ChannelActionRequest, 64 * 1024)
        from row_bot.application.channel_controls import review_channel_command

        result = await call(
            review_channel_command,
            body.channel_id,
            body.revision,
            body.operation,
            field_key=body.field_key,
            value=body.value,
            identity_id=body.identity_id,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "channel:" + result["channel_id"],
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.ChannelActionReview, result)

    @router.get("/settings/channels/{channel_id}/commands/{command_id}")
    async def channel_receipt(
        channel_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.channel_controls import read_channel_receipt

        result = await call(
            read_channel_receipt,
            channel_id,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.ChannelReceipt, result)

    @router.get("/settings/channels/{channel_id}/link")
    async def channel_link(channel_id: str, request: Request) -> JSONResponse:
        # The code links a phone to Row-Bot (WhatsApp's QR, B139). Any of the
        # owner's devices may show it, to be scanned from another one.
        current = await session(request)
        from row_bot.application.channel_controls import read_channel_link

        result = await call(
            read_channel_link,
            channel_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.ChannelLink, result)

    @router.post("/settings/channels/commands")
    async def channel_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 64 * 1024)
        if body.type != "channel.control" or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        accepted = body.model_dump(mode="json")
        review_id = accepted["payload"].pop("review_id")
        wire = {
            "command_id": accepted["command_id"],
            "type": accepted["type"],
            "payload": accepted["payload"],
        }
        from row_bot.application.channel_controls import execute_channel_command

        validate = dispatch_validation(request, current)

        def validate_review(review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "channel:" + review["channel_id"],
                review["revision"],
                review["action_digest"],
                review_id,
                wire["command_id"],
            )

        result = await call(
            lambda: asyncio.run(
                execute_channel_command(
                    owner_id=current.id,
                    key=key,
                    command=wire,
                    validate=validate,
                    validate_review=validate_review,
                )
            )
        )
        return await respond(request, dto.ChannelReceipt, result)

    @router.get("/settings/plugins")
    async def plugins(
        request: Request,
        query: str = "",
        source: str = "all",
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.plugin_commands import read_plugin_catalog

        result = await call(
            read_plugin_catalog,
            query=query,
            source=source,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.PluginCatalogPage, result)

    async def oauth_callback(request: Request) -> str:
        """The loopback (desktop app) or single approved public origin for MCP sign-in."""
        from row_bot.application.client_mcp_auth import callback_uri
        context = await _context(request)
        server_address = request.scope.get("server")
        local_origin = None
        if on_this_computer(context) and server_address:
            host, port = server_address
            if host in {"127.0.0.1", "::1", "localhost", "0.0.0.0", "::"} and isinstance(port, int) and 0 < port <= 65535:
                local_origin = f"{request.scope.get('scheme', 'http')}://127.0.0.1:{port}"
        return callback_uri(local_origin=local_origin, public_origins=tuple(request.scope.get("row_bot_public_origins", ())))

    async def plan_context(request: Request, current: Any, **fields: Any) -> Any:
        from row_bot.integrations.plans import Context
        try:
            redirect = await oauth_callback(request)
        except ValueError:
            redirect = ""
        return Context(owner_id=await integration_owner(request), mcp_owner_id=security.instance_id,
            validate=dispatch_validation(request, current), remote=not on_this_computer(await _context(request)),
            redirect_uri=redirect, runtimes=runtime_installations, read_policy=installation_policy, **fields)

    @router.get("/integrations/sources")
    async def integration_sources(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_integrations import list_sources
        return await respond(request, dto.IntegrationSourceList, list_sources())

    @router.post("/integrations/sources/{source_id}/update")
    async def integration_source_update(source_id: str, request: Request) -> JSONResponse:
        """An explicit catalog update; it runs in the background and the source list reports it."""
        await session(request, lane="mutation")
        from row_bot.application.client_integrations import update_source
        return await respond(request, dto.IntegrationSourceView, await call(update_source, source_id), status_code=202)

    @router.get("/integrations/workflow-templates")
    async def integration_workflow_templates(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_integrations import workflow_templates
        return await respond(request, dto.WorkflowTemplateList, await call(workflow_templates))

    @router.post("/integrations/workflow-templates/{template_id}/use")
    async def integration_workflow_template_use(template_id: str, request: Request) -> JSONResponse:
        """Create a template's workflow, switched off and scheduled; it never sets a webhook."""
        await session(request, lane="mutation")
        from row_bot.application.client_integrations import use_workflow_template
        return await respond(request, dto.WorkflowTemplateCreated, await call(use_workflow_template, template_id),
                             status_code=201)

    @router.put("/integrations/sources/{source_id}/opt-in")
    async def integration_source_opt_in(source_id: str, request: Request) -> JSONResponse:
        """Turn a catalog the person chooses (a hosted broker) on or off; on only after its disclosure."""
        await session(request, lane="mutation")
        body = await _body(request, dto.SourceOptInChange, 256)
        from row_bot.application.client_integrations import set_source_opt_in
        return await respond(request, dto.IntegrationSourceView, await call(set_source_opt_in, source_id, body.on))

    @router.get("/integrations/catalog-schedule")
    async def integration_catalog_schedule(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_integrations import catalog_schedule
        return await respond(request, dto.CatalogSchedule, await call(catalog_schedule))

    @router.put("/integrations/catalog-schedule")
    async def integration_catalog_schedule_change(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.CatalogSchedule, 1024)
        from row_bot.application.client_integrations import catalog_schedule
        return await respond(request, dto.CatalogSchedule, await call(catalog_schedule, body.model_dump(mode="json")))

    @router.get("/integrations/apps")
    async def integration_apps(request: Request, query: str = "") -> JSONResponse:
        await session(request)
        from row_bot.application.client_integrations import list_apps
        return await respond(request, dto.AppList, await call(list_apps, query))

    @router.get("/integrations/icons")
    async def integration_icons(request: Request, ids: str = "") -> JSONResponse:
        """Many local icons in one read (bundled marks, letter avatars, rasters cached by an update)."""
        await session(request, lane="view")
        try:
            wanted = dto.ICON_IDS.validate_python(ids.split(",") if ids else [])
        except ValidationError:
            raise ProtocolError("invalid_command", 422) from None
        from row_bot.application.client_integrations import read_icons
        return await respond(request, dto.IconBatch, await call(read_icons, list(wanted)))

    def view_problem(error: Exception) -> ProtocolError:
        status = {"not_found": 404, "invalid_command": 422}.get(str(error)) or _STATUS.get(str(error), 409)
        return ProtocolError(str(error), status)

    @router.post("/conversations/{conversation_id}/views")
    async def app_view_render(conversation_id: str, request: Request) -> JSONResponse:
        """Show one finished tool step's view (MCP Apps); the client loads its frame once."""
        await session(request, lane="mutation")
        body = await _body(request, dto.AppViewRenderRequest, 1024)
        await readable_conversation(conversation_id)
        from row_bot.integrations import views
        try:
            result = await call(views.render, conversation_id, body.call_id)
        except views.ViewError as error:
            raise view_problem(error) from None
        return await respond(request, dto.AppViewRender, result)

    @router.post("/views/{render_id}/tools/call")
    async def app_view_tool_call(render_id: str, request: Request) -> JSONResponse:
        """A view calling its own app; approvals apply as for any call, and may make this wait."""
        await session(request, lane="mutation")
        body = await _body(request, dto.AppViewToolCall, 96 * 1024)
        from row_bot.integrations import views
        record = views._RENDERS.get(render_id)
        if record is None:
            raise ProtocolError("not_found", 404)
        await readable_conversation(record["conversation_id"])
        try:
            result = await views.call(render_id, body.name, body.arguments)
        except views.ViewError as error:
            raise view_problem(error) from None
        return await respond(request, dto.AppViewToolResult, result)

    @router.get("/integrations/views")
    async def app_view_settings(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.integrations import views
        return await respond(request, dto.AppViewSettings, await call(views.settings))

    @router.put("/integrations/views")
    async def app_view_settings_change(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.AppViewSettings, 64 * 1024)
        from row_bot.integrations import views
        return await respond(request, dto.AppViewSettings, await call(views.set_enabled, body.enabled))

    @router.put("/integrations/views/apps")
    async def app_view_app_setting(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.AppViewAppSetting, 1024)
        from row_bot.integrations import views
        try:
            result = await call(views.set_app, body.item_id, body.enabled)
        except views.ViewError as error:
            raise view_problem(error) from None
        return await respond(request, dto.AppViewSettings, result)

    @router.get("/integrations/items")
    async def integration_items(request: Request, query: str = "", kind: str = "all", scope: str = "installed",
                                cursor: str | None = None, limit: int = 50, all: bool = False, labels: str = "",
                                runs: str = "anywhere", no_sign_in: bool = False) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_integrations import read_items
        result = await call(read_items, owner_id=await integration_owner(request), query=query, kind=kind, scope=scope,
            cursor=cursor, limit=limit, everything=all, labels=labels.split(",") if labels else None, runs=runs,
            no_sign_in=no_sign_in, validate=dispatch_validation(request, current))
        return await respond(request, dto.IntegrationEntryPage, result)

    @router.post("/integrations/items/search")
    async def integration_item_search(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.IntegrationSearchRequest, 4096)
        from row_bot.application.client_integrations import search_items
        import threading
        stopped = threading.Event()
        owner = await integration_owner(request)

        async def watch_disconnect() -> None:
            while not stopped.is_set():
                if await request.is_disconnected():
                    stopped.set()
                    return
                await asyncio.sleep(0.05)
        watcher = asyncio.create_task(watch_disconnect())
        try:
            result = await call(search_items, owner_id=owner, **body.model_dump(mode="json"),
                cancelled=stopped.is_set, validate=dispatch_validation(request, current))
            return await respond(request, dto.IntegrationEntryPage, result)
        finally:
            stopped.set()
            watcher.cancel()

    @router.post("/integrations/items/resolve")
    async def integration_item_resolve(request: Request) -> JSONResponse:
        """What a pasted link is; read locally, nothing is fetched until a plan is agreed."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.IntegrationResolveRequest, 4096)
        from row_bot.application.client_integrations import resolve_reference
        result = await call(resolve_reference, owner_id=await integration_owner(request), reference=body.reference,
            kind=body.kind, validate=dispatch_validation(request, current))
        return await respond(request, dto.IntegrationEntryPage, result)

    @router.post("/integrations/items/settle")
    async def integration_item_settle(request: Request) -> JSONResponse:
        """Retry on an unfinished change: each settles only when its owner proves how it ended."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.IntegrationSettleRequest, 1024)
        from row_bot.application.client_integrations import settle_item
        result = await call(settle_item, await plan_context(request, current), item_id=body.item_id)
        return await respond(request, dto.IntegrationDetail, result)

    @router.post("/integrations/items/stop")
    async def integration_item_stop(request: Request) -> JSONResponse:
        """Stop an app that is still starting (its files are being checked)."""
        current = await session(request, lane="control")
        body = await _body(request, dto.IntegrationSettleRequest, 1024)
        from row_bot.application.client_integrations import stop_item
        result = await call(stop_item, await plan_context(request, current), item_id=body.item_id)
        return await respond(request, dto.IntegrationDetail, result)

    @router.post("/integrations/uploads")
    async def integration_upload(request: Request) -> JSONResponse:
        """A picked .zip, .skill or .mcpb file, kept privately and only read."""
        current = await session(request, lane="mutation")
        from row_bot.application.client_integrations import upload_file
        from row_bot.integrations.uploads import MAX_BYTES
        from urllib.parse import unquote
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/octet-stream":
            raise ProtocolError("invalid_command", 422)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                raise ProtocolError("payload_too_large", 413)
            data.extend(chunk)
        result = await call(upload_file, owner_id=await integration_owner(request), data=bytes(data),
            filename=unquote(request.headers.get("x-file-name", ""))[:256], validate=dispatch_validation(request, current))
        return await respond(request, dto.IntegrationEntryPage, result)

    @router.get("/integrations/detail")
    async def integration_detail_v2(request: Request, item_id: str, revision: str = "") -> JSONResponse:
        current = await session(request, lane="view")  # An app's card in a chat, and its page, as they show.
        from row_bot.application.client_integrations import read_item
        detail, _plan = await call(read_item, owner_id=await integration_owner(request), item_id=item_id, revision=revision,
            validate=dispatch_validation(request, current), context=await plan_context(request, current))
        return await respond(request, dto.IntegrationDetail, detail)

    @router.post("/integrations/plans/review")
    async def integration_plan_review(request: Request) -> JSONResponse:
        """The plan to consent to, with a token bound to this session and the plan digest."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.PlanReviewRequest, 4096)
        from row_bot.application.client_integrations import read_item
        detail, plan = await call(read_item, owner_id=await integration_owner(request), item_id=body.item_id,
            revision=body.revision, intent=body.intent, cleanup=body.cleanup, validate=dispatch_validation(request, current),
            context=await plan_context(request, current))
        if detail["plan"] is not None and detail["plan"]["plan_id"]:
            return await respond(request, dto.InstallPlan, detail["plan"])  # Continue or cancel the unfinished plan.
        if plan is None:
            raise ProtocolError("plan_unsupported", 409)
        if plan["supported"]:
            detail["plan"]["consent_token"] = security.approval_nonce(current, "integrations:plan:" + body.item_id,
                plan["digest"], plan["digest"])
        return await respond(request, dto.InstallPlan, detail["plan"])

    @router.post("/integrations/plans")
    async def integration_plan_start(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.PlanStartRequest, 131072)
        if request.headers.get("idempotency-key", "") != str(body.plan_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_integrations import existing_plan, start_plan
        context = await plan_context(request, current, inputs=dict(body.inputs), tools_digest=body.tools_digest)
        existing = await call(existing_plan, context, str(body.plan_id))
        if existing is not None:
            return await respond(request, dto.InstallPlan, existing)
        # Consent: nothing runs unless this session agreed to exactly this plan.
        security.consume_nonce(current, "integrations:plan:" + body.item_id, body.digest, body.digest,
            body.consent_token, str(body.plan_id))
        result = await call(start_plan, context, plan_id=str(body.plan_id), item_id=body.item_id, revision=body.revision,
            intent=body.intent, digest=body.digest, preset=body.preset, overrides=dict(body.overrides), spends=list(body.spends), cleanup=body.cleanup,
            background=True)
        return await respond(request, dto.InstallPlan, result)

    @router.get("/integrations/plans/{plan_id}")
    async def integration_plan(plan_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.integrations.plans import read_plan
        result = await call(read_plan, await plan_context(request, current), str(plan_id))
        return await respond(request, dto.InstallPlan, result)

    @router.post("/integrations/plans/{plan_id}/continue")
    async def integration_plan_continue(plan_id: UUID, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.PlanContinueRequest, 131072)
        from row_bot.integrations.plans import resume
        context = await plan_context(request, current, inputs=dict(body.inputs), tools_digest=body.tools_digest,
                                     review_digest=body.review_digest)
        result = await call(resume, context, str(plan_id), preset=body.preset,
            overrides=None if body.overrides is None else dict(body.overrides), background=True)
        return await respond(request, dto.InstallPlan, result)

    @router.post("/integrations/plans/{plan_id}/sign-in")
    async def integration_plan_sign_in(plan_id: UUID, request: Request) -> JSONResponse:
        """Finish this plan's sign-in from another device with the address its browser ended on. The address is
        only read (its state and code), never fetched; the session that sends it must be signed in."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.PlanSignInRequest, 16384)
        from row_bot.integrations.plans import finish_sign_in
        result = await call(finish_sign_in, await plan_context(request, current), str(plan_id), body.address)
        return await respond(request, dto.InstallPlan, result)

    @router.post("/integrations/plans/{plan_id}/cancel")
    async def integration_plan_cancel(plan_id: UUID, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        from row_bot.integrations.plans import cancel
        result = await call(cancel, await plan_context(request, current), str(plan_id))
        return await respond(request, dto.InstallPlan, result)

    @router.get("/settings/plugins/{plugin_id}")
    async def plugin_detail(plugin_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.plugin_commands import read_plugin_detail

        result = await call(
            read_plugin_detail,
            plugin_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.PluginDetail, result)

    @router.post("/settings/plugins/{plugin_id}/review")
    async def plugin_review(plugin_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.PluginReviewRequest, 128 * 1024)
        if body.payload.get("plugin_id") != plugin_id:
            raise ProtocolError("invalid_plugin_command", 422)
        from row_bot.application.plugin_commands import review_plugin_command

        result = await call(
            review_plugin_command,
            body.action,
            body.payload,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "plugin:" + result["plugin_id"],
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.PluginReview, result)

    @router.post("/settings/plugins/{plugin_id}/commands")
    async def plugin_command(plugin_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 128 * 1024)
        kinds = {"plugin.enable", "plugin.disable", "plugin.configure", "plugin.test"}
        if (
            body.type not in kinds
            or str(body.client_session_id) != current.id
            or body.payload.get("plugin_id") != plugin_id
        ):
            raise ProtocolError("invalid_plugin_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        wire = body.model_dump(mode="json")
        review_id = wire["payload"].pop("review_id")
        from row_bot.application.plugin_commands import execute_plugin_command

        def validate_review(review: dict) -> None:
            security.consume_nonce(
                current,
                "plugin:" + review["plugin_id"],
                review["revision"],
                review["action_digest"],
                review_id,
                wire["command_id"],
            )

        result = await call(
            execute_plugin_command,
            owner_id=current.id,
            key=key,
            command=wire,
            validate=dispatch_validation(request, current),
            validate_review=validate_review,
        )
        return await respond(request, dto.PluginReceipt, result)

    @router.get("/settings/skills")
    async def skill_library(
        request: Request,
        query: str = "",
        source: str | None = None,
        filter: str = "all",
        sort: str = "name",
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.skill_commands import read_skill_library

        result = await call(
            read_skill_library,
            query=query,
            source=source,
            filter=filter,
            sort=sort,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.SkillPage, result)

    @router.get("/settings/skills/items/{skill_id}")
    async def skill_detail(skill_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.skill_commands import read_skill_detail

        result = await call(
            read_skill_detail, skill_id, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.SkillDetail, result)

    @router.get("/settings/skill-proposals")
    async def skill_proposals(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.skill_commands import read_skill_proposals

        result = await call(
            read_skill_proposals, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.SkillProposalPage, result)

    @router.post("/settings/skills/review")
    async def skill_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SkillReviewRequest, 256 * 1024)
        from row_bot.application.skill_commands import review_skill_command

        result = await call(
            review_skill_command,
            body.action,
            body.payload,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "skills:" + result["target"],
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.SkillReview, result)

    @router.get("/settings/skills/commands/{command_id}")
    async def skill_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.skill_commands import read_skill_command

        result = await call(
            read_skill_command,
            owner_id=current.id,
            authority_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.SkillReceipt, result)

    @router.post("/settings/skills/commands")
    async def skill_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 256 * 1024)
        kinds = {
            "skill.preference",
            "skill.create",
            "skill.import",
            "skill.edit",
            "skill.duplicate",
            "skill.delete",
            "skill.proposal.apply",
            "skill.proposal.reject",
            "skill.proposal.edit",
        }
        if body.type not in kinds or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_skill_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        wire = body.model_dump(mode="json")
        from row_bot.application.skill_commands import execute_skill_command

        validate = dispatch_validation(request, current)

        def validate_action(kind: str) -> None:
            if kind not in kinds:
                raise ProtocolError("action_denied", 403)
            validate()

        def validate_review(original: dict, review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "skills:" + review["target"],
                review["revision"],
                review["action_digest"],
                original["payload"]["review_id"],
                original["command_id"],
            )

        result = await call(
            execute_skill_command,
            wire,
            owner_id=current.id,
            authority_id=current.id,
            key=key,
            validate=validate,
            validate_action=validate_action,
            validate_review=validate_review,
        )
        return await respond(request, dto.SkillReceipt, result)

    @router.get("/conversations/{conversation_id}/goals")
    async def goal_page(
        conversation_id: str,
        request: Request,
        query: str = "",
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        current = await session(request, lane="view")
        await call(service._metadata, conversation_id)
        from row_bot.application.client_goal_profile_commands import read_goals

        result = await call(
            read_goals,
            conversation_id,
            query=query,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.GoalPage, result)

    @router.get("/conversations/{conversation_id}/goals/items/{goal_id}")
    async def goal_detail(
        conversation_id: str, goal_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        await call(service._metadata, conversation_id)
        from row_bot.application.client_goal_profile_commands import read_goal

        result = await call(
            read_goal,
            conversation_id,
            goal_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.GoalDetail, result)

    @router.post("/conversations/{conversation_id}/goals/review")
    async def goal_review(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        await call(service._metadata, conversation_id)
        body = await _body(request, dto.GoalCommandPayload, 16 * 1024)
        if body.conversation_id != conversation_id:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_goal_profile_commands import review_goal_command

        result = await call(
            review_goal_command,
            body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "settings:goal:" + conversation_id,
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.GoalReview, result)

    @router.get("/conversations/{conversation_id}/goals/commands/{command_id}")
    async def goal_receipt(
        conversation_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        await call(service._metadata, conversation_id)
        from row_bot.application.client_goal_profile_commands import read_goal_receipt

        result = await call(
            read_goal_receipt,
            conversation_id,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.GoalReceipt, result)

    @router.post("/conversations/{conversation_id}/goals/commands")
    async def goal_command(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        await call(service._metadata, conversation_id)
        body = await _body(request, dto.Command, 32 * 1024)
        if (
            body.type != "goal.control"
            or str(body.client_session_id) != current.id
            or body.payload.get("conversation_id") != conversation_id
        ):
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        accepted = body.model_dump(mode="json")
        review_id = accepted["payload"].pop("review_id")
        wire = {
            "command_id": accepted["command_id"],
            "type": accepted["type"],
            "payload": accepted["payload"],
        }
        validate = dispatch_validation(request, current)

        def validate_review(review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "settings:goal:" + conversation_id,
                review["revision"],
                review["action_digest"],
                review_id,
                str(body.command_id),
            )

        from row_bot.application.client_goal_profile_commands import (
            execute_goal_command,
        )
        from row_bot.application.conversation_followups import after_goal_change

        result = await call(
            execute_goal_command,
            owner_id=current.id,
            key=key,
            command=wire,
            validate=validate,
            validate_review=validate_review,
            on_change=lambda operation, target, goal: after_goal_change(
                service, target, operation, goal
            ),
        )
        return await respond(request, dto.GoalReceipt, result)

    @router.get("/settings/profiles")
    async def profile_page(
        request: Request,
        query: str = "",
        scope: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.client_goal_profile_commands import read_profiles

        result = await call(
            read_profiles,
            query=query,
            scope=scope,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.ProfilePage, result)

    @router.get("/settings/profiles/items/{profile_id}")
    async def profile_detail(profile_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.client_goal_profile_commands import read_profile

        result = await call(
            read_profile, profile_id, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.ProfileDetail, result)

    @router.get("/settings/profiles/items/{profile_id}/instructions")
    async def profile_instructions(profile_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.client_goal_profile_commands import (
            read_profile_instructions,
        )

        result = await call(
            read_profile_instructions,
            profile_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.ProfileInstructions, result)

    @router.post("/settings/profiles/review")
    async def profile_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ProfileCommandPayload, 128 * 1024)
        from row_bot.application.client_goal_profile_commands import (
            review_profile_command,
        )

        result = await call(
            review_profile_command,
            body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        target = result.get("profile_id") or result.get("target_slug")
        if target is None and isinstance(result.get("fields"), dict):
            target = result["fields"].get("slug")
        if not isinstance(target, str) or not target:
            raise ProtocolError("invalid_command", 422)
        result["review_id"] = security.approval_nonce(
            current,
            "settings:profile:" + target,
            result["revision"],
            result["action_digest"],
        )
        return await respond(request, dto.ProfileReview, result)

    @router.get("/settings/profiles/{profile_ref}/receipts/{command_id}")
    async def profile_receipt(
        profile_ref: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.client_goal_profile_commands import (
            read_profile_receipt,
        )

        result = await call(
            read_profile_receipt,
            profile_ref,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.ProfileReceipt, result)

    @router.post("/settings/profiles/commands")
    async def profile_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 128 * 1024)
        if body.type != "profile.mutate" or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        accepted = body.model_dump(mode="json")
        review_id = accepted["payload"].pop("review_id")
        wire = {
            "command_id": accepted["command_id"],
            "type": accepted["type"],
            "payload": accepted["payload"],
        }
        payload = wire["payload"]
        target = payload.get("profile_id") or payload.get("target_slug")
        if target is None and isinstance(payload.get("fields"), dict):
            target = payload["fields"].get("slug")
        if not isinstance(target, str) or not target:
            raise ProtocolError("invalid_command", 422)
        validate = dispatch_validation(request, current)

        def validate_review(review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "settings:profile:" + target,
                review["revision"],
                review["action_digest"],
                review_id,
                str(body.command_id),
            )

        from row_bot.application.client_goal_profile_commands import (
            execute_profile_command,
        )

        result = await call(
            execute_profile_command,
            owner_id=current.id,
            key=key,
            command=wire,
            validate=validate,
            validate_review=validate_review,
        )
        return await respond(request, dto.ProfileReceipt, result)

    @router.get("/knowledge/graph")
    async def knowledge_graph(request: Request, limit: int = 250, project: str = "") -> JSONResponse:
        await session(request)
        from row_bot.knowledge_views import read_knowledge_graph

        result = await call(
            read_knowledge_graph,
            limit=limit,
            project=project,
        )
        return await respond(request, dto.KnowledgeGraphSnapshot, asdict(result))

    @router.get("/monitor")
    async def monitor_snapshot(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_monitor import read_monitor_snapshot

        result = await call(read_monitor_snapshot, include_logs=True)
        return await respond(request, dto.MonitorSnapshot, result)

    @router.get("/monitor/attention")
    async def monitor_attention(request: Request) -> JSONResponse:
        # The sidebar's one indicator (parity rows 12, 13), updates included:
        # every signed-in device can install one.
        await session(request)
        from row_bot.application.client_monitor import read_attention

        result = await call(read_attention, include_update=True)
        return await respond(request, dto.AttentionSnapshot, result)

    @router.delete("/monitor/memory-notice")
    async def monitor_dismiss_memory_notice(request: Request) -> JSONResponse:
        # The person read "Row-Bot restarted because the server ran out of memory" (U8): it stays away
        # until the next such restart.
        await session(request, lane="mutation")
        from row_bot.server_memory import dismiss

        return await respond(request, dto.MemoryNoticeDismissed, {"dismissed": await call(dismiss)})

    @router.delete("/monitor/workflow-failures/{task_id}")
    async def monitor_dismiss_workflow_failure(task_id: str, request: Request) -> JSONResponse:
        # The person dismissed a workflow's failed run from Needs you: it stays in the run history, and comes
        # back only when a newer run needs them.
        await session(request, lane="mutation")
        from row_bot.tasks import settle_failed_run

        dismissed = await call(settle_failed_run, task_id=task_id)
        return await respond(request, dto.WorkflowFailureDismissed, {"dismissed": dismissed})

    @router.get("/monitor/approvals")
    async def monitor_approvals(request: Request) -> JSONResponse:
        # Every pending approval, wherever it was raised (B255). Each one is
        # answered through /approvals/{id}, like an approval card.
        await session(request)
        from row_bot.application.client_monitor import read_pending_approvals

        result = await call(read_pending_approvals)
        return await respond(request, dto.PendingApprovalPage, result)

    @router.get("/monitor/scheduled-posts")
    async def monitor_scheduled_posts(request: Request) -> JSONResponse:
        # Posts approved for a time slot, waiting for it (G3): Home's Review lists them with Cancel. On screen,
        # so it doesn't wait behind background reads.
        await session(request, lane="view")
        from row_bot.tools import x_posting

        result = await call(x_posting.scheduled_posts)
        return await respond(request, dto.ScheduledPostPage, {"schema_version": 1, "items": result})

    @router.delete("/monitor/scheduled-posts/{post_id}")
    async def monitor_cancel_scheduled_post(post_id: str, request: Request) -> JSONResponse:
        await session(request, lane="control")
        from row_bot.tools import x_posting

        if not await call(x_posting.cancel_scheduled, post_id):
            raise ProtocolError("scheduled_post_unavailable", 404)
        return await respond(request, dto.ScheduledPostCancelled, {"cancelled": True})

    @router.post("/monitor/scheduled-posts/{post_id}/edit")
    async def monitor_edit_scheduled_post(post_id: str, request: Request) -> JSONResponse:
        # The person's Edit on a post waiting for its time (5.3.1): its text and which files go; it keeps its time.
        await session(request, lane="mutation")
        body = await _body(request, dto.XPostEdit, 128 * 1024)
        from row_bot.tools import x_posting

        try:
            edited = await call(x_posting.edit_scheduled, post_id, body.text, list(body.media))
        except x_posting.XPostError:
            raise ProtocolError("scheduled_post_invalid", 422) from None
        if not edited:
            raise ProtocolError("scheduled_post_unavailable", 404)
        return await respond(request, dto.ScheduledPostEdited, {"edited": True})

    @router.post("/monitor/scheduled-posts/{post_id}/retry")
    async def monitor_retry_scheduled_post(post_id: str, request: Request) -> JSONResponse:
        # The person's Try again on a post that didn't go out (5.3.1): it goes now, as approved or without media.
        await session(request, lane="mutation")
        body = await _body(request, dto.ScheduledPostRetry, 1024)
        from row_bot.tools import x_posting

        if not await call(x_posting.retry_scheduled, post_id, without_media=body.without_media):
            raise ProtocolError("scheduled_post_unavailable", 404)
        # It goes now, not at the scheduler's next minute; X's answer can take a while, so not on this request.
        threading.Thread(target=x_posting.send_due, name="x-post-retry", daemon=True).start()
        return await respond(request, dto.ScheduledPostRetried, {"retried": True})

    @router.get("/monitor/logs")
    async def monitor_logs(request: Request, limit: int = 200) -> JSONResponse:
        await session(request)
        from row_bot.application.client_monitor import read_monitor_logs

        result = await call(read_monitor_logs, limit=limit)
        return await respond(request, dto.MonitorLogs, result)

    # Background processes (F1, F6): a person sees and stops every one, whichever
    # conversation started it; stopping one Row-Bot started needs no approval.
    def _process_id(value: str) -> str:
        from row_bot.background_processes import PROCESS_ID

        if not PROCESS_ID.fullmatch(str(value or "")):
            raise ProtocolError("process_unavailable", 404)
        return value

    @router.get("/processes")
    async def list_background_processes(request: Request, conversation_id: str | None = None) -> JSONResponse:
        await session(request)
        from row_bot.application.background_process_views import read_background_processes

        result = await call(read_background_processes, (conversation_id or "")[:256] or None)
        return await respond(request, dto.BackgroundProcessPage, result)

    @router.get("/processes/{process_id}")
    async def background_process(request: Request, process_id: str) -> JSONResponse:
        await session(request)
        from row_bot.application.background_process_views import read_background_process

        result = await call(read_background_process, _process_id(process_id))
        if result is None:
            raise ProtocolError("process_unavailable", 404)
        return await respond(request, dto.BackgroundProcessView, result)

    @router.get("/processes/{process_id}/output")
    async def background_process_output(
        request: Request, process_id: str, after: int = 0, limit: int = 65536
    ) -> JSONResponse:
        await session(request)
        from row_bot.application.background_process_views import read_background_process_output

        if after < 0 or not 1 <= limit <= 65536:
            raise ProtocolError("process_cursor_invalid", 422)
        result = await call(read_background_process_output, _process_id(process_id), after, limit)
        if result is None:
            raise ProtocolError("process_unavailable", 404)
        return await respond(request, dto.BackgroundProcessOutput, result)

    @router.post("/processes/{process_id}/stop")
    async def stop_background_process_route(request: Request, process_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.background_process_views import stop_background_process

        result = await call(stop_background_process, _process_id(process_id))
        if result is None:
            raise ProtocolError("process_unavailable", 404)
        return await respond(request, dto.BackgroundProcessView, result)

    # Recordings (F2): a person sees and stops every one; stopping needs no approval.
    def _recording_id(value: str) -> str:
        from row_bot.recordings import RECORDING_ID

        if not RECORDING_ID.fullmatch(str(value or "")):
            raise ProtocolError("recording_unavailable", 404)
        return value

    @router.get("/recordings")
    async def list_recordings(request: Request, conversation_id: str | None = None) -> JSONResponse:
        await session(request)
        from row_bot.application.recording_views import read_recordings

        result = await call(read_recordings, (conversation_id or "")[:256] or None)
        here = on_this_computer(await _context(request))
        return await respond(request, dto.RecordingPage, {**result, "on_this_computer": here})

    @router.get("/recordings/{recording_id}")
    async def recording(request: Request, recording_id: str) -> JSONResponse:
        await session(request)
        from row_bot.application.recording_views import read_recording

        result = await call(read_recording, _recording_id(recording_id))
        if result is None:
            raise ProtocolError("recording_unavailable", 404)
        return await respond(request, dto.RecordingView, result)

    @router.post("/recordings/{recording_id}/stop")
    async def stop_recording_route(request: Request, recording_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.recording_views import stop_recording

        result = await call(stop_recording, _recording_id(recording_id))
        if result is None:
            raise ProtocolError("recording_unavailable", 404)
        return await respond(request, dto.RecordingView, result)

    @router.post("/recordings/{recording_id}/save")
    async def save_recording_route(request: Request, recording_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.recording_views import save_recording
        from row_bot.recordings import SaveAgainError

        try:
            result = await call(save_recording, _recording_id(recording_id))
        except SaveAgainError as error:
            code = f"recording_{error.code}"
            raise ProtocolError(code, _STATUS[code]) from None
        if result is None:
            raise ProtocolError("recording_unavailable", 404)
        return await respond(request, dto.RecordingView, result)

    @router.post("/recordings/{recording_id}/reveal")
    async def reveal_recording_route(request: Request, recording_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        # Show in folder opens the file manager on this computer's screen.
        require_this_computer(await _context(request))
        from row_bot.application.recording_views import reveal_recording

        result = await call(reveal_recording, _recording_id(recording_id))
        return await respond(request, dto.ArtifactExportRevealResult, result)

    # Video edits (F3): a person sees and stops every one; stopping needs no approval.
    def _edit_id(value: str) -> str:
        from row_bot.video_edits import EDIT_ID

        if not EDIT_ID.fullmatch(str(value or "")):
            raise ProtocolError("video_edit_unavailable", 404)
        return value

    # The Developer workspace root's folders (F19): folders only, for attaching a code folder
    # from a device with no folder picker. Every path is checked against the root.
    @router.get("/workspace-folders")
    async def workspace_folder_page(request: Request, path: str = "") -> JSONResponse:
        await session(request, lane="view")
        from row_bot.developer import workspace_folders

        try:
            result = await call(workspace_folders.browse, path[:1025])
        except workspace_folders.FolderRefused as exc:
            raise ProtocolError(exc.code, _STATUS[exc.code]) from None
        return await respond(request, dto.WorkspaceFolderPage, result)

    # Prepare sandbox and the sandbox image (F18). The person's own start is confirmed in the app;
    # Block refuses it. A person sees and stops every job; stopping needs no approval.
    def _sandbox_failure(exc: Exception) -> ProtocolError:
        code = getattr(exc, "code", "sandbox_unavailable")
        return ProtocolError(code, _STATUS.get(code, 409))

    def _sandbox_job_id(value: str) -> str:
        from row_bot.developer.sandbox_prepare import JOB_ID

        if not JOB_ID.fullmatch(str(value or "")):
            raise ProtocolError("sandbox_job_unavailable", 404)
        return value

    @router.get("/conversations/{conversation_id}/sandbox")
    async def conversation_sandbox(request: Request, conversation_id: str) -> JSONResponse:
        await session(request)
        await readable_conversation(conversation_id)
        from row_bot.application.sandbox_views import SandboxViewError, read_status

        try:
            result = await call(read_status, conversation_id)
        except SandboxViewError as exc:
            raise _sandbox_failure(exc) from None
        return await respond(request, dto.SandboxStatusView, result)

    async def _start_sandbox_job(request: Request, conversation_id: str, kind: str) -> JSONResponse:
        await session(request, lane="mutation")
        await readable_conversation(conversation_id)
        await _body(request, dto.SandboxStartPayload, 1024)
        from row_bot.application.sandbox_views import SandboxViewError, start_job

        try:
            result = await call(start_job, conversation_id, kind)
        except SandboxViewError as exc:
            raise _sandbox_failure(exc) from None
        return await respond(request, dto.SandboxJobView, result)

    @router.post("/conversations/{conversation_id}/sandbox/prepare")
    async def prepare_conversation_sandbox(request: Request, conversation_id: str) -> JSONResponse:
        return await _start_sandbox_job(request, conversation_id, "prepare")

    @router.post("/conversations/{conversation_id}/sandbox/pull")
    async def pull_conversation_sandbox_image(request: Request, conversation_id: str) -> JSONResponse:
        return await _start_sandbox_job(request, conversation_id, "pull")

    @router.get("/sandbox-jobs")
    async def list_sandbox_jobs(request: Request, conversation_id: str | None = None) -> JSONResponse:
        await session(request)
        from row_bot.application.sandbox_views import read_jobs

        result = await call(read_jobs, (conversation_id or "")[:256] or None)
        return await respond(request, dto.SandboxJobPage, result)

    @router.get("/sandbox-jobs/{job_id}")
    async def sandbox_job(request: Request, job_id: str) -> JSONResponse:
        await session(request)
        from row_bot.application.sandbox_views import read_job

        result = await call(read_job, _sandbox_job_id(job_id))
        if result is None:
            raise ProtocolError("sandbox_job_unavailable", 404)
        return await respond(request, dto.SandboxJobView, result)

    @router.post("/sandbox-jobs/{job_id}/stop")
    async def stop_sandbox_job(request: Request, job_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.sandbox_views import stop_job

        result = await call(stop_job, _sandbox_job_id(job_id))
        if result is None:
            raise ProtocolError("sandbox_job_unavailable", 404)
        return await respond(request, dto.SandboxJobView, result)

    # A video edit card reads its edit every second while it runs: the person is looking at it, so it
    # reads in the view lane and never waits behind background reads (as an approval card does).
    @router.get("/video-edits")
    async def list_video_edits(request: Request, conversation_id: str | None = None) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.video_edit_views import read_video_edits

        result = await call(read_video_edits, (conversation_id or "")[:256] or None)
        return await respond(request, dto.VideoEditPage, result)

    @router.get("/video-edits/{edit_id}")
    async def video_edit(request: Request, edit_id: str) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.video_edit_views import read_video_edit

        result = await call(read_video_edit, _edit_id(edit_id))
        if result is None:
            raise ProtocolError("video_edit_unavailable", 404)
        return await respond(request, dto.VideoEditView, result)

    @router.post("/video-edits/{edit_id}/stop")
    async def stop_video_edit_route(request: Request, edit_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_edit_views import stop_video_edit

        result = await call(stop_video_edit, _edit_id(edit_id))
        if result is None:
            raise ProtocolError("video_edit_unavailable", 404)
        return await respond(request, dto.VideoEditView, result)

    # Video projects (5.3.1 B3): the Video panel reads a project and adds the person's versions.
    def _project_id(value: str) -> str:
        from row_bot.video_projects import PROJECT_ID

        if not PROJECT_ID.fullmatch(str(value or "")):
            raise ProtocolError("video_project_unavailable", 404)
        return value

    async def _project_call(function: Any, *args: Any) -> Any:
        from row_bot.application.video_project_views import ProjectRefused

        try:
            result = await call(function, *args)
        except ProjectRefused as error:
            raise ProtocolError(str(error), _STATUS[str(error)]) from None
        if result is None:
            raise ProtocolError("video_project_unavailable", 404)
        return result

    @router.get("/video-projects/{project_id}")
    async def video_project(request: Request, project_id: str, version: int | None = None) -> JSONResponse:
        await session(request, lane="view")  # Its card and panel are on screen: never behind background reads.
        from row_bot.application.video_project_views import read_video_project

        result = await _project_call(read_video_project, _project_id(project_id), version)
        return await respond(request, dto.VideoProjectView, result)

    @router.put("/video-projects/{project_id}")
    async def change_video_project_route(request: Request, project_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_project_views import change_video_project

        body = await _body(request, dto.VideoProjectChange, 256 * 1024)
        result = await _project_call(change_video_project, _project_id(project_id), body.model_dump())
        return await respond(request, dto.VideoProjectView, result)

    @router.post("/video-projects/{project_id}/restore")
    async def restore_video_project_route(request: Request, project_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_project_views import restore_video_project

        body = await _body(request, dto.VideoProjectRestore, 4 * 1024)
        result = await _project_call(restore_video_project, _project_id(project_id), body.number)
        return await respond(request, dto.VideoProjectView, result)

    @router.post("/video-projects/{project_id}/approve")
    async def approve_video_scenes_route(request: Request, project_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_project_views import approve_video_scenes

        body = await _body(request, dto.VideoSceneApproval, 16 * 1024)
        result = await _project_call(approve_video_scenes, _project_id(project_id), body.model_dump())
        return await respond(request, dto.VideoProjectView, result)

    @router.get("/video-projects/{project_id}/scenes/{scene_id}/frame")
    async def video_scene_frame_route(request: Request, project_id: str, scene_id: str,
                                      version: int | None = None) -> Response:
        """A storyboard card's frame (C1): a still of the scene's footage, read here, loaded as the card shows."""
        current = await session(request, lane="media")
        from row_bot.application.video_project_views import video_scene_frame
        from row_bot.video_projects import SCENE_ID

        if not SCENE_ID.fullmatch(str(scene_id or "")):
            raise ProtocolError("video_project_unavailable", 404)
        data = await _project_call(video_scene_frame, _project_id(project_id), scene_id, version)
        security.session(await _context(request), current.id, current.csrf)
        return Response(data, media_type="image/jpeg", headers={
            **HEADERS, "Content-Disposition": "inline", "Content-Security-Policy": "default-src 'none'; sandbox"})

    # Sandboxes (5.3.1 B4): second Row-Bots on made-up data, started, stopped and opened from Settings › Data.
    def _row_bot_sandbox_id(value: str) -> str:
        from row_bot.sandboxes import SANDBOX_ID

        if not SANDBOX_ID.fullmatch(str(value or "")):
            raise ProtocolError("row_bot_sandbox_unavailable", 404)
        return value

    async def _sandbox_call(function: Any, *args: Any) -> Any:
        from row_bot import sandboxes

        if sandboxes.is_sandbox():
            raise ProtocolError("row_bot_sandbox_refused", 409)
        try:
            return await call(function, *args)
        except sandboxes.SandboxError as error:
            gone = "no longer here" in str(error)
            raise ProtocolError("row_bot_sandbox_unavailable" if gone else "row_bot_sandbox_refused",
                                404 if gone else 409) from None

    def _sandbox_page() -> dict[str, Any]:
        from row_bot import sandboxes

        inside = sandboxes.is_sandbox()
        return {"items": [] if inside else [sandboxes.view(item) for item in sandboxes.list_sandboxes()],
                "available": not inside,
                "sign_ins": [] if inside else sandboxes.offered_sign_ins()}

    def _wait_page() -> dict:
        from row_bot import waits
        from row_bot.application.client_platform import ClientPlatformError

        items = []
        # A watch that ran out or reached its change cap keeps its card until the person puts it away (B4).
        for record in [*waits.waiting(), *waits.ended_watches()]:
            try:
                meta = service._metadata(record["conversation_id"])
            except ClientPlatformError:
                continue  # Its conversation is gone: nothing will start there.
            items.append({**waits.view(record), "conversation_title": str(meta.get("name") or "")[:160]})
        return {"schema_version": 1, "items": items[:500]}

    def _wait_id(wait_id: str) -> str:
        if len(wait_id) != 12 or any(char not in "0123456789abcdef" for char in wait_id):
            raise ProtocolError("wait_unavailable", 404)
        return wait_id

    def _set_watch(conversation_id: str, body: Any) -> dict:
        """``/watch`` with no model call (B4): a public page, or a command that only reads. A command that doesn't
        is refused (``watch_needs_approval``): it goes to the model, whose wait_for shows the approval card."""
        from row_bot import goal_checks, waits
        from row_bot.application.client_platform import ClientPlatformError

        try:
            service._metadata(conversation_id)
        except ClientPlatformError:
            raise ProtocolError("not_found", 404) from None
        target = body.target.strip()
        if body.mode == "page":
            if waits.page_refusal(target):
                raise ProtocolError("watch_page_refused", 422)
            spec = {"mode": "page", "url": target}
        else:
            try:
                approval = waits.command_approval(conversation_id, target, "read_only")
            except goal_checks.CheckRefused as refused:
                raise ProtocolError(refused.code, 422) from None
            if not approval["classification"].get("read_only"):
                raise ProtocolError("watch_needs_approval", 409)
            spec = {"mode": "command", "command": target, "approval": approval}
        label = target if len(target) <= 60 else target[:59] + "…"
        try:
            waits.create(conversation_id, "watch", label, spec={**spec, "then": "", "focus": "", "ends_when": ""},
                         every_minutes=body.every_minutes)
        except waits.WaitError as error:
            raise ProtocolError("watch_limit" if "already" in str(error) else "watch_invalid",
                                409 if "already" in str(error) else 422) from None
        return _wait_page()

    def _control_watch(wait_id: str, action: str) -> dict:
        from row_bot import waits

        refused = waits.control(wait_id, action)
        if refused:
            raise ProtocolError(refused, {"wait_unavailable": 404, "invalid_command": 422}.get(refused, 409))
        return _wait_page()

    @router.post("/conversations/{conversation_id}/watches")
    async def set_watch(request: Request, conversation_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.WatchCreate, 4 * 1024)
        return await respond(request, dto.WaitPage, await call(_set_watch, conversation_id, body))

    @router.post("/waits/{wait_id}/control")
    async def control_watch(request: Request, wait_id: str) -> JSONResponse:
        """The watch card's Pause, Resume, Check now and Extend (B4)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.WatchControl, 1024)
        return await respond(request, dto.WaitPage, await call(_control_watch, _wait_id(wait_id), body.action))

    @router.get("/waits")
    async def waits_page(request: Request) -> JSONResponse:
        """What conversations wait for (5.3.1): the composer, the sidebar and Home show them."""
        await session(request, lane="view")
        return await respond(request, dto.WaitPage, await call(_wait_page))

    @router.post("/waits/{wait_id}/stop")
    async def stop_wait(request: Request, wait_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        if len(wait_id) != 12 or any(char not in "0123456789abcdef" for char in wait_id):
            raise ProtocolError("wait_unavailable", 404)
        from row_bot import waits

        if not await call(waits.stop, wait_id):
            raise ProtocolError("wait_unavailable", 404)
        return await respond(request, dto.WaitPage, await call(_wait_page))

    # --- The activity log (D1): every tool action, its outcome and who decided ------------------------
    # Read by the person's own app only; no tool reads, writes or clears it.

    _ACTIVITY_SURFACES = {"", "chat", "workflow", "agent", "goal", "channel", "proactive", "developer"}
    _ACTIVITY_OUTCOMES = {"", "needed", "denied", "blocked", "payments"}

    @router.get("/activity")
    async def activity_page(request: Request, before: int = 0, limit: int = 50, surface: str = "",
                            outcome: str = "", conversation: str = "", q: str = "") -> JSONResponse:
        """Every tool action Row-Bot took, newest first, with its outcome and who decided (Settings › Activity)."""
        await session(request)
        if (before < 0 or not 1 <= limit <= 200 or surface not in _ACTIVITY_SURFACES
                or outcome not in _ACTIVITY_OUTCOMES or len(conversation) > 256 or len(q) > 200):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_activity import read_activity

        result = await call(read_activity, before=before, limit=limit, surface=surface, outcome=outcome,
                            conversation=conversation, q=q)
        return await respond(request, dto.ActivityPage, result)

    @router.get("/activity/summary")
    async def activity_summary(request: Request, since: float = 0) -> JSONResponse:
        """Monitor's line: actions since the person's midnight, how many asked them, how many they refused."""
        await session(request)
        if not 0 <= since <= 2**33:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_activity import read_summary

        return await respond(request, dto.ActivitySummary, await call(read_summary, since=since))

    @router.post("/activity/export")
    async def activity_export(request: Request) -> JSONResponse:
        """The filtered log as a CSV to save (the one save path): the Save dialog, a download or Exports."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ActivityExportRequest, 4 * 1024)
        from row_bot.application import client_activity, save_offers

        data = await call(client_activity.export_csv, surface=body.surface, outcome=body.outcome, q=body.q)
        await call(dispatch_validation(request, current))
        result = await call(save_offers.offer, current.id, client_activity.export_name(), data)
        return await respond(request, dto.SaveOffer, result)

    @router.delete("/activity")
    async def activity_clear(request: Request) -> JSONResponse:
        """The person's "Clear activity": every row goes (their rules, when there are any, stay)."""
        await session(request, lane="mutation")
        from row_bot.application.client_activity import clear_activity

        return await respond(request, dto.ActivityCleared, await call(clear_activity))

    # --- Always allow (D1): the person's standing rules, made only from a real card ----------------------
    # Person-only: no tool reaches these routes, and a rule's scope always comes from the stored approval.

    def _approval_rule_id(rule_id: str) -> str:
        if len(rule_id) != 16 or any(char not in "0123456789abcdef" for char in rule_id):
            raise ProtocolError("not_found", 404)
        return rule_id

    async def _rules(operation: Callable, *args: Any, **kwargs: Any) -> Any:
        import sqlite3

        from row_bot.approval_rules import RuleError

        try:
            return await call(operation, *args, **kwargs)
        except RuleError as exc:
            raise ProtocolError(exc.code, _STATUS.get(exc.code, 409)) from None
        except sqlite3.Error:
            raise ProtocolError("rules_unavailable", 503) from None

    @router.get("/approval-rules")
    async def approval_rules_page(request: Request) -> JSONResponse:
        """Every Always allow rule, with its words, last use and count (Settings › Activity)."""
        await session(request)
        from row_bot.application.client_approval_rules import read_rules

        return await respond(request, dto.ApprovalRulePage, await _rules(read_rules))

    @router.post("/approval-rules")
    async def approval_rule_create(request: Request) -> JSONResponse:
        """Always allow… on a card the person is looking at: the rule its stored approval offers."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ApprovalRuleCreate, 4 * 1024)
        view = await call(service.get_approval, body.approval_id)
        if view.get("status") != "pending":
            raise ProtocolError("approval_already_resolved", 409)
        # The nonce of the card they saw, bound to the command that then approves it.
        security.consume_nonce(current, body.approval_id, str(view["revision"]), str(view["action_digest"]),
                               body.nonce, str(body.command_id))
        await call(dispatch_validation(request, current))
        from row_bot.application.client_approval_rules import create_from_approval

        return await respond(request, dto.ApprovalRuleView, await _rules(create_from_approval, body.approval_id))

    @router.put("/approval-rules/{rule_id}")
    async def approval_rule_update(request: Request, rule_id: str) -> JSONResponse:
        """Switch a rule on or off, or change a command rule's exact command (checked again)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.ApprovalRuleUpdate, 4 * 1024)
        if body.enabled is None and body.command is None:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_approval_rules import update_rule

        result = await _rules(update_rule, _approval_rule_id(rule_id), enabled=body.enabled, command=body.command)
        return await respond(request, dto.ApprovalRuleView, result)

    @router.delete("/approval-rules/{rule_id}")
    async def approval_rule_delete(request: Request, rule_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_approval_rules import delete_rule

        return await respond(request, dto.ApprovalRulePage, await _rules(delete_rule, _approval_rule_id(rule_id)))

    @router.post("/approval-rules/dry-run")
    async def approval_rule_dry_run(request: Request) -> JSONResponse:
        """Would this have asked? What a draft rule would have allowed in the last 30 days; reads the log only."""
        await session(request)
        body = await _body(request, dto.ApprovalRuleDryRunRequest, 4 * 1024)
        if bool(body.approval_id) == bool(body.rule_id) or (body.approval_id and body.command is not None):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_approval_rules import dry_run

        result = await _rules(dry_run, approval_id=body.approval_id, rule_id=body.rule_id, command=body.command)
        return await respond(request, dto.ApprovalRuleDryRun, result)

    # --- Proactive Row-Bot (5.3.4): For you, "Why this?", feedback, the Activity log and settings ---------

    def _moment_id(moment_id: str) -> str:
        if len(moment_id) != 16 or any(char not in "0123456789abcdef" for char in moment_id):
            raise ProtocolError("not_found", 404)
        return moment_id

    def _rule_id(rule_id: str) -> str:
        if len(rule_id) != 12 or any(char not in "0123456789abcdef" for char in rule_id):
            raise ProtocolError("not_found", 404)
        return rule_id

    def _allowance_id(allowance_id: str) -> str:
        if len(allowance_id) != 32 or any(char not in "0123456789abcdef" for char in allowance_id):
            raise ProtocolError("not_found", 404)
        return allowance_id

    @router.get("/payments")
    async def payments_view(request: Request) -> JSONResponse:
        """Settings › Payments (preview): the switch, limit, Link, allowances and the latest payments."""
        await session(request)
        from row_bot.application.client_payments import read_payments

        return await respond(request, dto.PaymentsView, await call(read_payments))

    @router.put("/payments/settings")
    async def payments_settings(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.PaymentsSettingsChange, 8 * 1024)
        from row_bot.application.client_payments import update_settings

        return await respond(request, dto.PaymentsView, await call(update_settings, body.model_dump(exclude_none=True)))

    @router.post("/payments/pause")
    async def payments_pause(request: Request) -> JSONResponse:
        """Pause (every payment not yet sent stops) or Resume."""
        await session(request, lane="mutation")
        body = await _body(request, dto.PaymentsPause, 256)
        from row_bot.application.client_payments import set_paused

        return await respond(request, dto.PaymentsView, await call(set_paused, body.paused))

    @router.post("/payments/allowances")
    async def payments_add_allowance(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.PaymentsAllowanceWrite, 1024)
        from row_bot.application.client_payments import add_allowance

        return await respond(request, dto.PaymentsView, await call(add_allowance, body.model_dump()))

    @router.post("/payments/allowances/{allowance_id}/pause")
    async def payments_pause_allowance(request: Request, allowance_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.PaymentsPause, 256)
        from row_bot.application.client_payments import pause_allowance

        return await respond(request, dto.PaymentsView,
                             await call(pause_allowance, _allowance_id(allowance_id), body.paused))

    @router.delete("/payments/allowances/{allowance_id}")
    async def payments_delete_allowance(request: Request, allowance_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_payments import delete_allowance

        return await respond(request, dto.PaymentsView, await call(delete_allowance, _allowance_id(allowance_id)))

    @router.post("/payments/link/sign-in")
    async def payments_link_sign_in(request: Request) -> JSONResponse:
        """Start Link's own sign-in: the person opens its page and checks the phrase there."""
        await session(request, lane="mutation")
        from row_bot.application.client_payments import link_sign_in

        return await respond(request, dto.PaymentsLinkSignIn, await call(link_sign_in))

    @router.post("/payments/link/sign-out")
    async def payments_link_sign_out(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_payments import link_sign_out

        return await respond(request, dto.PaymentsView, await call(link_sign_out))

    @router.get("/proactive/moments")
    async def proactive_moments(request: Request) -> JSONResponse:
        """For you: the open moments, urgent first."""
        await session(request)
        from row_bot.application.client_proactive import for_you

        return await respond(request, dto.ProactiveMomentPage, await call(for_you))

    @router.get("/proactive/moments/{moment_id}")
    async def proactive_moment(request: Request, moment_id: str) -> JSONResponse:
        """"Why this?": the moment's evidence, why it got through, and its history."""
        await session(request, lane="view")
        from row_bot.application.client_proactive import read_moment

        return await respond(request, dto.ProactiveMomentDetail, await call(read_moment, _moment_id(moment_id)))

    @router.post("/proactive/moments/{moment_id}/feedback")
    async def proactive_moment_feedback(request: Request, moment_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveFeedback, 1024)
        from row_bot.application.client_proactive import moment_feedback

        result = await call(moment_feedback, _moment_id(moment_id), body.action, scope=body.scope,
                            action_id=body.action_id)
        return await respond(request, dto.ProactiveMomentDetail, result)

    @router.get("/proactive/activity")
    async def proactive_activity(request: Request, before: int = 0, limit: int = 100) -> JSONResponse:
        """Every proactive pass, silent ones too, and each moment's steps, newest first."""
        await session(request)
        if before < 0 or not 1 <= limit <= 200:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.client_proactive import read_activity

        return await respond(request, dto.ProactiveActivityPage, await call(read_activity, before=before, limit=limit))

    @router.get("/proactive/settings")
    async def proactive_settings(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_proactive import read_settings

        return await respond(request, dto.ProactiveSettingsView, await call(read_settings))

    @router.put("/proactive/settings")
    async def update_proactive_settings(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveSettingsChange, 4 * 1024)
        from row_bot.application.client_proactive import update_settings

        changes = body.model_dump(exclude_none=True)
        return await respond(request, dto.ProactiveSettingsView, await call(update_settings, changes))

    @router.post("/proactive/rules")
    async def create_proactive_rule(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveRuleWrite, 1024)
        from row_bot.application.client_proactive import save_rule

        return await respond(request, dto.ProactiveSettingsView, await call(save_rule, body.model_dump()))

    @router.put("/proactive/rules/{rule_id}")
    async def update_proactive_rule(request: Request, rule_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveRuleWrite, 1024)
        from row_bot.application.client_proactive import save_rule

        result = await call(save_rule, body.model_dump(), rule_id=_rule_id(rule_id))
        return await respond(request, dto.ProactiveSettingsView, result)

    @router.delete("/proactive/rules/{rule_id}")
    async def delete_proactive_rule(request: Request, rule_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_proactive import delete_rule

        return await respond(request, dto.ProactiveSettingsView, await call(delete_rule, _rule_id(rule_id)))

    @router.get("/proactive/drafts")
    async def proactive_drafts(request: Request) -> JSONResponse:
        """Drafts: what Row-Bot prepared (meeting briefs, drafted replies), newest first. None was sent."""
        await session(request)
        from row_bot.application.client_proactive import list_drafts

        return await respond(request, dto.ProactiveDraftPage, await call(list_drafts))

    @router.get("/proactive/drafts/{draft_id}")
    async def proactive_draft(request: Request, draft_id: str) -> JSONResponse:
        await session(request)
        from row_bot.application.client_proactive import read_draft

        return await respond(request, dto.ProactiveDraftView, await call(read_draft, _moment_id(draft_id)))

    @router.put("/proactive/drafts/{draft_id}")
    async def save_proactive_draft(request: Request, draft_id: str) -> JSONResponse:
        """The person's edits to a drafted reply, saved in Row-Bot (never to the mail account)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveDraftEdit, 64 * 1024)
        from row_bot.application.client_proactive import save_draft

        result = await call(save_draft, _moment_id(draft_id), body=body.body, to=body.to, subject=body.subject)
        return await respond(request, dto.ProactiveDraftView, result)

    @router.post("/proactive/drafts/{draft_id}/send")
    async def send_proactive_draft(request: Request, draft_id: str) -> JSONResponse:
        """Send a drafted reply: shows its approval card, under every approval level, and sends nothing yet."""
        await session(request, lane="mutation")
        from row_bot.application.client_proactive import ask_to_send

        return await respond(request, dto.ProactiveDraftView, await call(ask_to_send, _moment_id(draft_id)))

    @router.post("/proactive/drafts/{draft_id}/send/answer")
    async def answer_proactive_draft_send(request: Request, draft_id: str) -> JSONResponse:
        """The person's answer on that card: only their approval of exactly what it showed sends it."""
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveDraftSendAnswer, 1024)
        from row_bot.application.client_proactive import answer_send

        result = await call(answer_send, _moment_id(draft_id), binding=body.binding, approved=body.approved)
        return await respond(request, dto.ProactiveDraftSendOutcome, result)

    @router.get("/proactive/preview")
    async def proactive_preview(request: Request) -> JSONResponse:
        """What each level would have brought up today, from today's moments."""
        await session(request)
        from row_bot.application.client_proactive import read_preview

        return await respond(request, dto.ProactivePreview, await call(read_preview))

    @router.post("/proactive/boundaries")
    async def proactive_boundary(request: Request) -> JSONResponse:
        """The app just opened: moments batched for a natural break may go out."""
        await session(request, lane="mutation")
        body = await _body(request, dto.ProactiveBoundary, 256)
        from row_bot.application.client_proactive import note_boundary

        return await respond(request, dto.ProactiveBoundaryNoted, await call(note_boundary, body.kind))

    @router.get("/row-bot-sandboxes")
    async def row_bot_sandboxes(request: Request) -> JSONResponse:
        # Read as a sandbox's card in a chat shows, and again while it starts: never behind background reads.
        await session(request, lane="view")
        return await respond(request, dto.RowBotSandboxPage, await call(_sandbox_page))

    @router.post("/row-bot-sandboxes")
    async def create_row_bot_sandbox(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot import sandboxes

        body = await _body(request, dto.RowBotSandboxCreate, 8 * 1024)

        def made() -> Any:
            from row_bot.models import get_current_model

            # Its chats answer with this Row-Bot's model when its sign-in was lent.
            return sandboxes.create(body.name, body.pack, model=get_current_model(), sign_ins=body.sign_ins)

        created = await _sandbox_call(made)
        return await respond(request, dto.RowBotSandboxView, sandboxes.view(created))

    @router.post("/row-bot-sandboxes/{sandbox_id}/link")
    async def row_bot_sandbox_link(request: Request, sandbox_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot import sandboxes

        url = await _sandbox_call(sandboxes.sign_in_url, _row_bot_sandbox_id(sandbox_id))
        return await respond(request, dto.RowBotSandboxLink, {"url": url})

    @router.get("/sandbox-standing")
    async def sandbox_standing(request: Request) -> JSONResponse:
        """In a sandbox: what it's connected to and waits on, for the Row-Bot that made it (``sandbox_use``)."""
        await session(request, lane="view")
        from row_bot import sandbox_use, sandboxes

        if not sandboxes.is_sandbox():
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.SandboxStanding, await call(sandbox_use.standing_here))

    @router.get("/row-bot-sandboxes/{sandbox_id}/diagnostics")
    async def row_bot_sandbox_diagnostics(request: Request, sandbox_id: str) -> JSONResponse:
        """What Copy diagnostics copies (X8): its logs and settings, never a key."""
        await session(request)
        from row_bot import sandboxes

        found = await _sandbox_call(sandboxes.diagnostics, _row_bot_sandbox_id(sandbox_id))
        return await respond(request, dto.RowBotSandboxDiagnostics, found)

    @router.get("/row-bot-sandboxes/{sandbox_id}/items")
    async def row_bot_sandbox_items(request: Request, sandbox_id: str) -> JSONResponse:
        """What Bring in and "Use in my Row-Bot" offer (X2); the sandbox's own only while it runs."""
        await session(request, lane="view")
        from row_bot import sandbox_chat, sandbox_items, sandboxes

        def offered(sandbox_id: str) -> dict[str, Any]:
            item = sandboxes.get(sandbox_id)
            if item is None:
                raise sandboxes.SandboxError("That sandbox is no longer here.")
            there: list[Any] = []
            if item.status == "running":
                try:
                    there = sandbox_chat.signed_in(sandbox_id, sandbox_items.offered_there)
                except sandbox_chat.SandboxChatError:
                    logger.warning("A sandbox's items couldn't be read", exc_info=True)
            return {"here": [asdict(found) for found in sandbox_items.offered_here()],
                    "there": [asdict(found) for found in there]}

        found = await _sandbox_call(offered, _row_bot_sandbox_id(sandbox_id))
        return await respond(request, dto.RowBotSandboxItems, found)

    @router.post("/row-bot-sandboxes/{sandbox_id}/bring")
    async def bring_into_row_bot_sandbox(request: Request, sandbox_id: str) -> JSONResponse:
        """This Row-Bot's items copied into the running sandbox (X2): never keys, chats or memory."""
        await session(request, lane="mutation")
        body = await _body(request, dto.RowBotSandboxBring, 16 * 1024)
        from row_bot import sandbox_chat, sandbox_items, sandboxes

        def brought(sandbox_id: str) -> dict[str, Any]:
            item = sandboxes.get(sandbox_id)
            if item is None:
                raise sandboxes.SandboxError("That sandbox is no longer here.")
            if item.status != "running":
                raise sandboxes.SandboxError("Start the sandbox first.")
            return {"lines": sandbox_items.bring(sandbox_id, body.refs, sandbox_chat.signed_in)}

        return await respond(request, dto.RowBotSandboxBrought,
                             await _sandbox_call(brought, _row_bot_sandbox_id(sandbox_id)))

    @router.post("/row-bot-sandboxes/{sandbox_id}/keep")
    async def keep_from_row_bot_sandbox(request: Request, sandbox_id: str) -> JSONResponse:
        """One of the sandbox's workflows, skills or agents in this Row-Bot (X2). Without a binding, the card: what
        would change here. With the binding of the card the person saw, Use it: written exactly so, or refused when
        it changed since."""
        await session(request, lane="mutation")
        body = await _body(request, dto.RowBotSandboxKeepRequest, 4 * 1024)
        from row_bot import sandbox_chat, sandbox_items, sandboxes

        def kept(sandbox_id: str) -> dict[str, Any]:
            item = sandboxes.get(sandbox_id)
            if item is None:
                raise sandboxes.SandboxError("That sandbox is no longer here.")
            if item.status != "running":
                raise sandboxes.SandboxError("Start the sandbox first.")
            try:
                keep = sandbox_items.keep_preview(sandbox_id, body.ref, sandbox_chat.signed_in)
                what = f'{keep.kind} "{keep.name}"'
                if not keep.changes:
                    return {"said": f"Your Row-Bot's {what} is the same already."}
                binding = keep.binding(sandbox_id)
                if not body.binding:
                    changes = [asdict(change) for change in keep.changes]
                    return {"binding": binding, "keep": {
                        "name": item.name, "kind": keep.kind, "item": keep.name, "new": keep.new,
                        "changes": changes, "notes": list(keep.notes)}}
                if not secrets.compare_digest(binding, body.binding):
                    return {"said": "It changed since you looked, so nothing was kept. Look again."}
                sandbox_items.write(keep)
            except sandbox_chat.SandboxChatError as error:
                return {"said": str(error)[:600]}
            return {"said": f"Kept {what} in your Row-Bot."}

        return await respond(request, dto.RowBotSandboxKeepView,
                             await _sandbox_call(kept, _row_bot_sandbox_id(sandbox_id)))

    @router.post("/row-bot-sandboxes/{sandbox_id}/{action}")
    async def act_on_row_bot_sandbox(request: Request, sandbox_id: str, action: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot import sandboxes

        def save_unless_busy(sandbox_id: str) -> Any:
            from row_bot import sandbox_chat

            item = sandboxes.get(sandbox_id)
            if item is not None and item.status == "running" and sandbox_chat.busy(sandbox_id):
                raise ProtocolError("row_bot_sandbox_busy", 409)
            return sandboxes.save_starting_point(sandbox_id)

        def stop_use(sandbox_id: str) -> Any:
            """The person's yes to Row-Bot using it, taken back in every chat: it asks when it's next needed."""
            from row_bot import sandbox_use

            item = sandboxes.get(sandbox_id)
            if item is None:
                raise sandboxes.SandboxError("That sandbox is no longer here.")
            sandbox_use.forget(sandbox_id=sandbox_id)
            return item

        run = {"start": sandboxes.start, "stop": sandboxes.stop, "reset": sandboxes.reset, "stop-use": stop_use,
               "lend-github": lambda sandbox_id: sandboxes.lend_github(sandbox_id, True),
               "stop-github": lambda sandbox_id: sandboxes.lend_github(sandbox_id, False),
               "reset-to-pack": lambda sandbox_id: sandboxes.reset(sandbox_id, to_pack=True),
               "save": save_unless_busy, "save-restart": sandboxes.save_starting_point}.get(action)
        if run is None:
            raise ProtocolError("row_bot_sandbox_unavailable", 404)
        result = await _sandbox_call(run, _row_bot_sandbox_id(sandbox_id))
        return await respond(request, dto.RowBotSandboxView, sandboxes.view(result))

    @router.delete("/row-bot-sandboxes/{sandbox_id}")
    async def delete_row_bot_sandbox(request: Request, sandbox_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot import sandboxes

        box = _row_bot_sandbox_id(sandbox_id)
        left, keys = await _sandbox_call(sandboxes.delete, box)
        return await respond(request, dto.RowBotSandboxPage,
                             {**await call(_sandbox_page), "stayed": sandboxes.stayed(box, left, keys)})

    @router.get("/appearance")
    async def appearance_route(request: Request) -> JSONResponse:
        """The saved appearance, read again when the ``appearance`` topic moves on; not_found before one is saved."""
        await session(request)
        from row_bot import appearance

        saved = await call(appearance.load)
        if saved is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.AppearancePreference, saved)

    @router.put("/appearance")
    async def save_appearance(request: Request) -> JSONResponse:
        """The person's appearance, kept here so every address and browser shows it (SB2)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.AppearancePreference, 1024)
        from row_bot import appearance

        return await respond(request, dto.AppearancePreference, await call(appearance.save, body.model_dump()))

    @router.get("/video-brand")
    async def video_brand_route(request: Request) -> JSONResponse:
        await session(request)
        from dataclasses import asdict

        from row_bot import video_brand

        return await respond(request, dto.VideoBrand, asdict(await call(video_brand.load)))

    @router.put("/video-brand")
    async def save_video_brand(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from dataclasses import asdict

        from row_bot import video_brand

        body = await _body(request, dto.VideoBrand, 8 * 1024)
        try:
            saved = await call(video_brand.save, body.model_dump())
        except video_brand.BrandError:
            raise ProtocolError("video_brand_invalid", 422) from None
        return await respond(request, dto.VideoBrand, asdict(saved))

    @router.post("/video-projects/{project_id}/export")
    async def export_video_project_route(request: Request, project_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_project_views import export_video_project

        body = await _body(request, dto.VideoProjectExport, 4 * 1024)
        result = await _project_call(export_video_project, _project_id(project_id), body.shape)
        return await respond(request, dto.VideoProjectView, result)

    @router.post("/video-projects/{project_id}/make")
    async def make_video_project_route(request: Request, project_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_project_views import make_video_project

        # A page opened before 5.6 sends no body: nothing was asked, so nothing is agreed.
        body = (await _body(request, dto.VideoProjectMake, 4 * 1024) if request.headers.get("content-type")
                else dto.VideoProjectMake())
        result = await _project_call(lambda: make_video_project(_project_id(project_id), voice=body.voice,
                                                                characters=body.characters))
        return await respond(request, dto.VideoProjectView, result)

    @router.post("/video-projects/{project_id}/stop")
    async def stop_video_project_route(request: Request, project_id: str) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.video_project_views import stop_video_project

        body = await _body(request, dto.VideoProjectStop, 4 * 1024)
        result = await _project_call(stop_video_project, _project_id(project_id), body.number)
        return await respond(request, dto.VideoProjectView, result)

    # Files sent to the person's devices or a chat app (F7). Every signed-in device is the owner's,
    # so each sees every delivery; a download needs the session and ends when its copy expires.
    def _delivery(value: str, index: str | None = None) -> tuple[str, int]:
        from row_bot.file_deliveries import DELIVERY_ID

        if not DELIVERY_ID.fullmatch(str(value or "")):
            raise ProtocolError("sent_file_unavailable", 404)
        if index is None:
            return value, -1
        if not str(index).isdigit() or len(str(index)) > 2:
            raise ProtocolError("sent_file_unavailable", 404)
        return value, int(index)

    def _delivery_failure(exc: Exception) -> ProtocolError:
        code = getattr(exc, "code", "sent_file_unavailable")
        return ProtocolError(code, _STATUS.get(code, 404))

    @router.get("/deliveries")
    async def list_deliveries(request: Request, conversation_id: str | None = None) -> JSONResponse:
        await session(request)
        from row_bot.application.delivery_views import read_deliveries

        result = await call(read_deliveries, (conversation_id or "")[:256] or None)
        return await respond(request, dto.DeliveryPage, result)

    @router.get("/deliveries/{delivery_id}")
    async def delivery(request: Request, delivery_id: str) -> JSONResponse:
        # The sent-files card in the transcript, like an approval card: the view lane.
        await session(request, lane="view")
        from row_bot.application.delivery_views import read_delivery

        result = await call(read_delivery, _delivery(delivery_id)[0])
        if result is None:
            raise ProtocolError("sent_file_unavailable", 404)
        return await respond(request, dto.DeliveryView, result)

    @router.post("/deliveries/{delivery_id}/to-devices")
    async def delivery_to_devices(request: Request, delivery_id: str) -> JSONResponse:
        """The person's own "Send to your devices instead": no approval (their own devices)."""
        await session(request, lane="mutation")
        from row_bot.application.delivery_views import send_to_devices_instead
        from row_bot.file_deliveries import DeliveryError

        try:
            result = await call(send_to_devices_instead, _delivery(delivery_id)[0])
        except DeliveryError as exc:
            raise _delivery_failure(exc) from None
        return await respond(request, dto.DeliveryView, result)

    # Pages the agent made (N5). Every signed-in device is the owner's, so each sees every page. A page's
    # frame is served once, sandboxed; its state and decisions come from its bridge, checked again here.
    def _page_id(value: str) -> str:
        from row_bot.pages import PAGE_ID

        if not PAGE_ID.fullmatch(str(value or "")):
            raise ProtocolError("chat_page_unavailable", 404)
        return value

    def _page_failure(exc: Exception) -> ProtocolError:
        code = getattr(exc, "code", "chat_page_unavailable")
        return ProtocolError(code, _STATUS.get(code, 404))

    async def _page_call(method: Callable, *args: Any) -> Any:
        from row_bot.pages import PageError

        try:
            return await call(method, *args)
        except PageError as exc:
            raise _page_failure(exc) from None

    @router.get("/pages")
    async def pages_list(request: Request, conversation_id: str | None = None) -> JSONResponse:
        await session(request)
        from row_bot.pages import views

        return await respond(request, dto.PagePage, await call(views, (conversation_id or "")[:256] or None))

    @router.get("/media")
    async def media_list(request: Request, query: str = "", kind: str = "") -> JSONResponse:
        # Library › Media (5.3.1 B3): every picture, video and sound in the chats, newest first.
        await session(request)
        from row_bot import media_library

        items = await call(media_library.items, query=query[:200],
                           kind=kind if kind in {"image", "video", "audio"} else "", limit=500)
        return await respond(request, dto.MediaPage, {"items": items})

    @router.get("/outputs")
    async def outputs_list(request: Request, conversation_id: str = "", show: str = "made", query: str = "",
                           kind: str = "", before: str = "") -> JSONResponse:
        # The outputs list (W3): a chat's Outputs pane, or Library › Media and the phone's Files across chats.
        await session(request, lane="view")
        from row_bot import media_library

        if (show not in media_library.SHOWS or (kind and kind not in media_library.OUTPUT_KINDS)
                or (before and not media_library.CURSOR.fullmatch(before))):
            raise ProtocolError("invalid_command", 422)
        try:
            # One chat's outputs come whole; across chats a page at a time, so Library › Media opens fast.
            page = await call(media_library.outputs, conversation_id=conversation_id[:256], show=show,
                              query=query[:200], kind=kind, before=before[:64],
                              limit=500 if conversation_id else media_library.PAGE)
        except media_library.MediaError:
            raise ProtocolError("not_found", 404) from None
        return await respond(request, dto.OutputPage, page)

    @router.post("/conversations/{conversation_id}/files/delete-plan")
    async def chat_file_delete_plan(conversation_id: str, request: Request) -> JSONResponse:
        """What Delete on one tile of the chat's Files takes, or what uses it: read before the person is asked."""
        await session(request, lane="view")
        body = await _body(request, dto.ChatFileRef, 1024)
        await readable_conversation(conversation_id)
        from row_bot.chat_file_delete import DeleteError, in_use, item

        def plan() -> dict | None:
            try:
                found = item(body.ref, conversation_id)
            except DeleteError:
                return None
            return {"title": found.title[:240], "parts": found.parts, "versions": found.versions,
                    "size_bytes": found.size_bytes, "why": in_use(found)[:600]}

        planned = await call(plan)
        if planned is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.ChatFileDeletePlan, planned)

    async def _file_delete_call(method: Callable, *args: Any) -> dict:
        from row_bot.chat_file_delete import DeleteError

        def run() -> dict:
            try:
                return {"item": method(*args), "why": ""}
            except DeleteError as exc:
                return {"item": None, "why": str(exc)[:600]}

        return await call(run)

    @router.post("/conversations/{conversation_id}/files/delete")
    async def chat_file_delete(conversation_id: str, request: Request) -> JSONResponse:
        """The person deletes one tile of the chat's Files: gone in ten minutes, Undo until then."""
        await session(request, lane="mutation")
        body = await _body(request, dto.ChatFileRef, 1024)
        await readable_conversation(conversation_id)
        from row_bot.chat_file_delete import delete

        return await respond(request, dto.ChatFileDeleteResult,
                             await _file_delete_call(delete, body.ref, conversation_id))

    @router.get("/deleted-files/{hold_id}")
    async def deleted_file(hold_id: str, request: Request) -> JSONResponse:
        """What a step deleted, for its card: no item once it can't be undone any more."""
        await session(request, lane="view")
        from row_bot.chat_file_delete import find, undone

        item = await call(find, hold_id[:32])
        return await respond(request, dto.ChatFileDeleteResult, {
            "item": item, "why": "", "back": item is None and await call(undone, hold_id[:32])})

    @router.post("/conversations/{conversation_id}/files/undo-delete")
    async def chat_file_undo_delete(conversation_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ChatFileUndo, 1024)
        await readable_conversation(conversation_id)
        from row_bot.chat_file_delete import undo

        return await respond(request, dto.ChatFileDeleteResult,
                             await _file_delete_call(undo, body.hold_id, conversation_id))

    @router.put("/media/tags")
    async def media_tags(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.MediaTagsWrite, 16 * 1024)
        from row_bot import media_library

        try:
            tags = await call(media_library.set_tags, body.ref, body.tags)
        except media_library.MediaError:
            raise ProtocolError("media_unavailable", 404) from None
        return await respond(request, dto.MediaTags, {"ref": body.ref, "tags": tags})

    @router.get("/pages/{page_id}")
    async def page_read(request: Request, page_id: str) -> JSONResponse:
        # A page card in the chat reads its page's title: on screen, so it doesn't wait behind background reads.
        await session(request, lane="view")
        from row_bot.pages import require, view

        found = await _page_call(require, _page_id(page_id))
        return await respond(request, dto.PageView, await call(view, found))

    @router.post("/pages/{page_id}/frame")
    async def page_frame(request: Request, page_id: str) -> JSONResponse:
        """One frame address for the page, in the theme the client shows: loaded once, sandboxed."""
        await session(request, lane="mutation")
        body = await _body(request, dto.PageFrameRequest, 16 * 1024)
        from row_bot.pages import render_frame, require, view

        identifier = _page_id(page_id)
        frame_url = await _page_call(render_frame, identifier, body.theme.model_dump())
        found = await _page_call(require, identifier)
        return await respond(request, dto.PageFrame, {"frame_url": frame_url, "page": await call(view, found)})

    @router.put("/pages/{page_id}/state")
    async def page_state(request: Request, page_id: str) -> JSONResponse:
        """The page's own state, from its bridge (at most 256 KB)."""
        await session(request, lane="mutation")
        body = await _body(request, dto.PageStateWrite, 320 * 1024)
        from row_bot.pages import set_state, view

        found = await _page_call(set_state, _page_id(page_id), body.state)
        return await respond(request, dto.PageView, await call(view, found))

    @router.post("/pages/{page_id}/decisions")
    async def page_decision(request: Request, page_id: str) -> JSONResponse:
        """One decision from the page's bridge. It only gathers: the person's Send posts them."""
        await session(request, lane="mutation")
        body = await _body(request, dto.PageDecisionWrite, 8 * 1024)
        from row_bot.pages import decide, view

        found = await _page_call(decide, _page_id(page_id), body.id, body.choice, body.note, body.label)
        return await respond(request, dto.PageView, await call(view, found))

    @router.post("/conversations/{conversation_id}/surface-data")
    async def surface_data(conversation_id: str, request: Request) -> JSONResponse:
        """The values of a surface's sources (generative UI, private bindings): read here, on this computer,
        for this client only. They never enter the conversation, so the model never sees them."""
        await session(request, lane="view")
        body = await _body(request, dto.SurfaceDataRequest, 1024)
        from row_bot.application.surface_sources import surface_data as read

        result = await call(read, service, conversation_id, body.message_id, body.surface_id, body.refresh)
        return await respond(request, dto.SurfaceData, result)

    @router.get("/conversations/{conversation_id}/products/{product_id}")
    async def product_view(conversation_id: str, product_id: str, request: Request) -> JSONResponse:
        """A product Row-Bot read in this chat (J3), for its card: the facts and how many photos it has."""
        await session(request, lane="view")
        await readable_conversation(conversation_id)
        from row_bot import product_reader

        found = await call(product_reader.view, conversation_id, product_id)
        if found is None:
            raise ProtocolError("resource_unavailable", 404)
        return await respond(request, dto.ProductView, found)

    @router.get("/conversations/{conversation_id}/products/{product_id}/images/{number}")
    async def product_image(conversation_id: str, product_id: str, number: int, request: Request) -> Response:
        """A photo of a product Row-Bot read in this chat (J3): fetched through the safe fetcher as a card shows
        it, for this chat only, and served only as PNG, JPEG, WebP or GIF."""
        current = await session(request, lane="media")
        await readable_conversation(conversation_id)
        from row_bot import product_reader

        found = await call(product_reader.image, conversation_id, product_id, number)
        if found is None:
            raise ProtocolError("resource_unavailable", 404)
        security.session(await _context(request), current.id, current.csrf)
        data, kind = found
        return Response(data, media_type=kind, headers={
            **HEADERS, "Content-Disposition": "inline", "Content-Security-Policy": "default-src 'none'; sandbox"})

    @router.get("/boards")
    async def board_view(request: Request) -> JSONResponse:
        """The Home Board (generative UI): pinned surfaces, each the latest drawing in its chat."""
        await session(request, lane="view")
        from row_bot.application.boards import board

        return await respond(request, dto.BoardView, await call(board, service))

    @router.post("/boards/pins")
    async def board_pin(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.BoardPinRequest, 1024)
        from row_bot.application.boards import pin

        return await respond(request, dto.BoardView,
                             await call(pin, service, body.conversation_id, body.message_id, body.surface_id))

    @router.delete("/boards/pins/{pin_id}")
    async def board_unpin(pin_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.boards import unpin

        return await respond(request, dto.BoardView, await call(unpin, service, pin_id[:64]))

    @router.get("/projects")
    async def project_list(request: Request, archived: bool = False) -> JSONResponse:
        """The projects (5.6), most recently used first; archived ones too when asked."""
        await session(request)
        from row_bot.chat_projects import list_projects

        items = await call(list_projects, include_archived=archived)
        return await respond(request, dto.ProjectList, {"items": items})

    @router.post("/projects")
    async def project_create(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProjectCreateRequest, 64 * 1024)
        from row_bot.chat_projects import create_project

        fields = body.model_dump(exclude_none=True)
        return await respond(request, dto.ProjectView, await call(create_project, fields.pop("name"), **fields))

    @router.post("/projects/moves")
    async def project_move(request: Request) -> JSONResponse:
        """Move chats into a project or out of any, in one write."""
        await session(request, lane="mutation")
        body = await _body(request, dto.ProjectMoveRequest, 160 * 1024)
        from row_bot.chat_projects import move_conversations

        was = await call(move_conversations, body.conversation_ids, body.project_id)
        moved = sum(before != body.project_id for before in was.values())
        return await respond(request, dto.ProjectMoveResult, {"moved": moved, "was": was})

    @router.post("/projects/{project_id}")
    async def project_update(project_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProjectUpdateRequest, 64 * 1024)
        from row_bot.chat_projects import update_project

        fields = body.model_dump(exclude_none=True)
        source = fields.pop("defaults_from_conversation", None)
        if source:
            from row_bot.application.chat_project_commands import defaults_of_conversation

            fields["defaults"] = await call(defaults_of_conversation, source)
        elif "defaults" in fields:
            from row_bot.application.chat_project_commands import chosen_defaults

            fields["defaults"] = await call(chosen_defaults, project_id[:128], fields["defaults"])
        return await respond(request, dto.ProjectView,
                             await call(update_project, project_id[:128], **fields))

    @router.post("/projects/{project_id}/delete")
    async def project_delete(project_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProjectDeleteRequest, 1024)
        from row_bot.application.chat_project_commands import delete_project

        return await respond(request, dto.ProjectDeleteResult,
                             await call(delete_project, service, project_id[:128], delete_chats=body.delete_chats))

    @router.get("/projects/{project_id}/documents")
    async def project_documents_view(project_id: str, request: Request) -> JSONResponse:
        """A project's documents from Knowledge (5.6 P4); removed ones are left out."""
        await session(request)
        from row_bot.project_documents import view

        return await respond(request, dto.ProjectDocumentList, await call(view, project_id[:128]))

    @router.post("/projects/{project_id}/documents")
    async def project_documents_add(project_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProjectDocumentsAddRequest, 16 * 1024)
        from row_bot.project_documents import add, view

        await call(add, project_id[:128], body.document_ids)
        return await respond(request, dto.ProjectDocumentList, await call(view, project_id[:128]))

    @router.post("/projects/{project_id}/documents/{document_id}")
    async def project_document_update(project_id: str, document_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ProjectDocumentUpdateRequest, 1024)
        from row_bot.chat_projects import set_always_include
        from row_bot.project_documents import view

        await call(set_always_include, project_id[:128], document_id[:128], body.always_include)
        return await respond(request, dto.ProjectDocumentList, await call(view, project_id[:128]))

    @router.delete("/projects/{project_id}/documents/{document_id}")
    async def project_document_remove(project_id: str, document_id: str, request: Request) -> JSONResponse:
        """Take a document out of a project; it stays in Knowledge."""
        await session(request, lane="mutation")
        from row_bot.chat_projects import unlink_document
        from row_bot.project_documents import view

        await call(unlink_document, project_id[:128], document_id[:128])
        return await respond(request, dto.ProjectDocumentList, await call(view, project_id[:128]))

    @router.post("/projects/{project_id}/restore")
    async def project_restore(project_id: str, request: Request) -> JSONResponse:
        """Undo a project's deletion, with the chats deleted with it."""
        await session(request, lane="mutation")
        from row_bot.application.chat_project_commands import restore_project

        return await respond(request, dto.ProjectRestoreResult, await call(restore_project, project_id[:128]))

    @router.post("/conversations/{conversation_id}/visual-frame")
    async def visual_frame(conversation_id: str, request: Request) -> JSONResponse:
        """One frame address for a visual in a reply (F3): served once, sandboxed, with no network."""
        await session(request, lane="mutation")
        body = await _body(request, dto.VisualFrameRequest, 256 * 1024)
        from row_bot.application.answer_components import visual_frame as make

        frame_url = await _page_call(make, service, conversation_id, body.html, body.theme.model_dump())
        return await respond(request, dto.VisualFrame, {"frame_url": frame_url})

    @router.post("/conversations/{conversation_id}/visual-page")
    async def visual_page(conversation_id: str, request: Request) -> JSONResponse:
        """The person's "Open as page" on a visual in a reply (F3): the same HTML as a page in that chat."""
        await session(request, lane="mutation")
        body = await _body(request, dto.VisualPageRequest, 256 * 1024)
        from row_bot.application.answer_components import visual_page as make

        made = await _page_call(make, service, conversation_id, body.title, body.html)
        return await respond(request, dto.PageView, made)

    def _standalone(page_id: str, theme: dict) -> tuple[str, str]:
        from row_bot.pages import document, download_name, require

        found = require(page_id)
        return download_name(found), document(found, theme, standalone=True)

    @router.post("/monitor/diagnosis")
    async def monitor_diagnosis(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_diagnosis import run_system_diagnosis

        result = await call(run_system_diagnosis)
        return await respond(request, dto.SystemDiagnosis, result)

    @router.get("/monitor/diagnosis")
    async def monitor_kept_diagnosis(request: Request) -> JSONResponse:
        # The last result of every check (B252): a file read, nothing runs.
        await session(request)
        from row_bot.application.client_diagnosis import read_system_health

        return await respond(request, dto.SystemDiagnosis, await call(read_system_health))

    @router.post("/monitor/diagnosis/settings")
    async def monitor_diagnosis_settings(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.SystemDiagnosisSettings, 256)
        from row_bot.application.client_diagnosis import set_hourly_network_checks

        result = await call(set_hourly_network_checks, body.hourly_network_checks)
        return await respond(request, dto.SystemDiagnosis, result)

    # Copy diagnostics (P2-10): Settings › System › Logs shows this text first; only the person copies it.
    @router.get("/system/diagnostics")
    async def system_diagnostics(request: Request) -> JSONResponse:
        await session(request)
        from row_bot import diagnostics_copy

        return await respond(request, dto.DiagnosticsCopy, await call(diagnostics_copy.build))

    # Install stats (N6): Settings › System › Privacy.
    @router.get("/system/install-count")
    async def install_count_snapshot(request: Request) -> JSONResponse:
        await session(request)
        from row_bot import install_count

        return await respond(request, dto.InstallCountSnapshot, await call(install_count.view))

    @router.put("/system/install-count")
    async def install_count_choice(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.InstallCountChoice, 256)
        from row_bot import install_count

        return await respond(request, dto.InstallCountSnapshot, await call(install_count.choose, body.enabled))

    @router.post("/system/install-count/delete")
    async def install_count_delete(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot import install_count

        return await respond(request, dto.InstallCountDeletion, await call(install_count.delete_counted))

    @router.get("/system/updates")
    async def update_snapshot(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_updates import read_updates

        return await respond(request, dto.UpdateSnapshot, await call(read_updates))

    @router.post("/system/updates/commands")
    async def update_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.UpdateCommand, 4096)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        if body.action == "remove_legacy":
            # Windows shows its administrator prompt on this computer's screen.
            require_this_computer(await _context(request))
        from row_bot.application.client_updates import execute_update_choice

        # Restarting into a ready update stops this server; the snapshot in the
        # receipt is read before that happens.
        result = await call(
            execute_update_choice,
            owner_id=current.id,
            command_id=str(body.command_id),
            expected_revision=body.expected_revision,
            action=body.action,
            version=body.version,
            when=body.when,
            force=body.force,
            enabled=body.enabled,
        )
        return await respond(request, dto.UpdateReceipt, result)

    @router.get("/accounts/github/access")
    async def github_access(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_accounts import read_github_access

        result = await call(read_github_access, owner_id=current.id)
        return await respond(request, dto.GitHubAccessSnapshot, result)

    @router.post("/accounts/github/access/commands")
    async def github_access_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.GitHubAccessCommand, 4096)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        if body.action in {"cli_login", "cli_refresh"}:
            # GitHub CLI sign-in opens a console window on this computer.
            require_this_computer(await _context(request))
        from row_bot.application.client_accounts import execute_github_access

        result = await call(
            execute_github_access,
            owner_id=current.id,
            command_id=str(body.command_id),
            expected_revision=body.expected_revision,
            action=body.action,
        )
        return await respond(request, dto.GitHubAccessReceipt, result)

    @router.get("/accounts/github/access/commands/{command_id}")
    async def github_access_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_accounts import read_github_receipt

        result = await call(
            read_github_receipt, owner_id=current.id, command_id=str(command_id)
        )
        return await respond(request, dto.GitHubAccessReceipt, result)

    async def account_device(request: Request) -> Any:
        """Where an account action comes from, which decides how its sign-in runs:
        the desktop app here (this computer's browser, a loopback address) or
        another device (its own browser, Row-Bot's one public HTTPS address)."""
        from row_bot.application.client_account_oauth import Device

        return Device(
            on_this_computer=on_this_computer(await _context(request)),
            public_origins=tuple(request.scope.get("row_bot_public_origins", ())),
        )

    @router.get("/accounts/{account}/auth")
    async def account_auth_snapshot(account: str, request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_account_oauth import read_account_auth

        result = await call(
            read_account_auth, account=account, device=await account_device(request)
        )
        return await respond(request, dto.AccountAuthSnapshot, result)

    @router.post("/accounts/{account}/auth/commands")
    async def account_auth_command(account: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.AccountAuthCommand, 80000)
        if body.account != account or request.headers.get("idempotency-key", "") != str(
            body.command_id
        ):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_account_oauth import execute_account_auth

        result = await call(
            execute_account_auth,
            owner_id=current.id,
            command_id=str(body.command_id),
            account=account,
            action=body.action,
            expected_revision=body.expected_revision,
            confirmed=body.confirmed,
            credentials_json=body.credentials_json,
            validate=dispatch_validation(request, current),
            device=await account_device(request),
            x_account=body.x_account,
            products=body.products,
            keep_memories=body.keep_memories,
            add_account=body.add_account,
            google_account=body.google_account,
        )
        return await respond(request, dto.AccountAuthReceipt, result)

    @router.get("/accounts/{account}/auth/callback")
    async def account_auth_callback(account: str, request: Request) -> Response:
        """Google or X returns a browser here after a sign-in through Row-Bot's
        public address. No session: only a waiting sign-in's one-time state is accepted."""
        from row_bot.application.client_account_oauth import accept_callback
        from row_bot.application.client_platform import ClientPlatformError

        values = request.query_params
        name = {"google": "Google", "x": "X"}.get(account, "the account")
        try:
            if any(len(values.getlist(key)) > 1 for key in ("state", "code", "error")):
                raise ClientPlatformError("account_callback_invalid")
            phase = await call(
                accept_callback,
                account=account,
                state=values.get("state", ""),
                code=values.get("code", ""),
                error=values.get("error", ""),
            )
        except ClientPlatformError:
            phase = "invalid"
        message, status = {
            "completed": (f"You're signed in to {name}. Return to Row-Bot; you can close this tab.", 200),
            "cancelled": ("This sign-in was cancelled in Row-Bot. Start it again there if you need it.", 400),
            "failed": (f"Signing in to {name} didn't finish. Your existing sign-in was kept. Return to Row-Bot and try again.", 400),
        }.get(phase, ("This sign-in has expired or isn't valid. Return to Row-Bot and sign in again.", 400))
        return Response(message, status_code=status, media_type="text/plain",
            headers={**HEADERS, "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})

    @router.get("/accounts/{account}/auth/commands/{command_id}")
    async def account_auth_receipt(
        account: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_account_oauth import read_account_auth_receipt

        result = await call(
            read_account_auth_receipt, owner_id=current.id, command_id=str(command_id)
        )
        if result["account"] != account:
            raise ProtocolError("action_denied", 403)
        return await respond(request, dto.AccountAuthReceipt, result)

    @router.post("/accounts/{account}/auth/commands/{command_id}/cancel")
    async def account_auth_cancel(
        account: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        from row_bot.application.client_account_oauth import cancel_account_auth

        result = await call(
            cancel_account_auth, owner_id=current.id, command_id=str(command_id)
        )
        if result["account"] != account:
            raise ProtocolError("action_denied", 403)
        return await respond(request, dto.AccountAuthReceipt, result)

    @router.post("/accounts/{account}/auth/commands/{command_id}/address")
    async def account_auth_address(
        account: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        """Finish a Google sign-in from another device with the address its browser ended on (EC-G3). The address
        is only read (its state and code), never fetched; the session that sends it must be signed in."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.PlanSignInRequest, 16384)
        from row_bot.application.client_account_oauth import accept_pasted_address

        result = await call(
            accept_pasted_address, owner_id=current.id, command_id=str(command_id), account=account,
            address=body.address, validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.AccountAuthReceipt, result)

    @router.get("/system/migration/sources")
    async def migration_sources(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_migration import detect_sources

        return await respond(request, dto.MigrationSources, await call(detect_sources))

    @router.post("/system/migration/scan")
    async def migration_scan(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MigrationScanRequest, 8192)
        from row_bot.application.client_migration import scan_migration

        source = body.source
        if body.source_grant:
            if body.source or body.same_source_as:
                raise ProtocolError("invalid_migration_selection", 422)

            def validate_native_folder(scope: Any) -> None:
                if not security.authorize_native_grant(
                    scope.authority_grant,
                    session_id=scope.session_id,
                    policy_revision=scope.policy_revision,
                    instance_id=scope.instance_id,
                    window_id=scope.window_id,
                    window_epoch=scope.window_epoch,
                ):
                    raise ProtocolError("action_denied", 403)

            picked = await call(
                folder_selections.consume_exact_path,
                body.source_grant,
                current.id,
                validate_native_folder,
                intent="migration_source",
                destination="migration",
                kind="folder",
            )
            if picked is None:
                raise ProtocolError("capability_revoked", 409)
            source = str(picked)
        result = await call(
            scan_migration,
            owner_id=current.id,
            provider=body.provider,
            source=source,
            target=body.target,
            include_secrets=body.include_secrets,
            same_source_as=str(body.same_source_as) if body.same_source_as and not body.source_grant else None,
        )
        return await respond(request, dto.MigrationPreview, result)

    @router.post("/system/migration/review")
    async def migration_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MigrationApplyReviewRequest, 524288)
        from row_bot.application.client_migration import review_migration_apply

        result = await call(
            review_migration_apply,
            owner_id=current.id,
            plan_id=str(body.plan_id),
            revision=body.revision,
            selected_ids=body.selected_ids,
            overwrite=body.overwrite,
        )
        return await respond(request, dto.MigrationApplyReview, result)

    @router.post("/system/migration/apply")
    async def migration_apply(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MigrationApplyCommand, 524288)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_migration import apply_selected_migration

        result = await call(
            apply_selected_migration,
            owner_id=current.id,
            command_id=str(body.command_id),
            plan_id=str(body.plan_id),
            revision=body.revision,
            review_digest=body.review_digest,
            selected_ids=body.selected_ids,
            overwrite=body.overwrite,
            confirmed=body.confirmed,
        )
        return await respond(request, dto.MigrationApplyReceipt, result)

    @router.post("/system/migration/apply/{command_id}/restore-key")
    async def migration_restore_key(command_id: UUID, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.MigrationKeyRestoreRequest, 4096)
        from row_bot.application.client_migration import restore_migration_key

        result = await call(
            restore_migration_key, command_id=str(command_id), item_id=body.item_id
        )
        return await respond(request, dto.MigrationApplyReceipt, result)

    @router.post("/system/migration/kept-keys")
    async def change_kept_key(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.KeptKeyRequest, 4096)
        from row_bot.application import client_migration

        result = await call(client_migration.change_kept_key, kept_as=body.kept_as, operation=body.operation)
        return await respond(request, dto.KeptKeys, result)

    @router.get("/system/migration/apply/{command_id}")
    async def migration_receipt(command_id: UUID, request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_migration import read_migration_receipt

        result = await call(read_migration_receipt, command_id=str(command_id))
        return await respond(request, dto.MigrationApplyReceipt, result)

    @router.get("/setup/onboarding")
    async def onboarding_snapshot(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_onboarding import read_onboarding

        return await respond(
            request, dto.OnboardingSnapshot, await call(read_onboarding)
        )

    @router.post("/setup/onboarding/commands")
    async def onboarding_command(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.OnboardingCommand, 4096)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_onboarding import execute_onboarding

        result = await call(
            execute_onboarding,
            command_id=str(body.command_id),
            expected_revision=body.expected_revision,
            action=body.action,
            profile=body.profile,
            step=body.step,
            model_ref=body.model_ref,
            provider_id=body.provider_id,
            conversation_id=body.conversation_id,
        )
        return await respond(request, dto.OnboardingReceipt, result)

    @router.get("/setup/local-runtime")
    async def setup_local_runtime(request: Request) -> JSONResponse:
        # Loopback-only detection; Setup polls it while the local choice is open.
        await session(request)
        from row_bot.application.client_first_run import detect_local_runtime

        snapshot = await call(detect_local_runtime)
        on_machine = on_this_computer(await _context(request))
        return await respond(
            request, dto.LocalRuntimeSnapshot, {**snapshot, "on_this_computer": on_machine}
        )

    @router.get("/setup/local-servers")
    async def setup_local_servers(request: Request) -> JSONResponse:
        # Asked only when "On this computer" opens: each runtime's usual port on 127.0.0.1 (in Docker,
        # on the computer that runs Docker), nowhere else.
        await session(request)
        from row_bot.application.client_local_servers import detect

        return await respond(request, dto.LocalServersSnapshot, await call(detect))

    @router.post("/setup/local-servers/connect")
    async def setup_local_server_connect(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.LocalServerConnectRequest, 1024)
        from row_bot.application.client_local_servers import connect

        return await respond(request, dto.LocalServerConnection, await call(connect, body.kind, body.port, body.model))

    # Run on this computer (E1): the pinned llama.cpp build and models Row-Bot downloads and runs.
    async def local_model_runtime(request: Request, result: dict) -> JSONResponse:
        on_machine = on_this_computer(await _context(request))
        return await respond(
            request, dto.LocalModelRuntimeView, {**result, "on_this_computer": on_machine}
        )

    @router.get("/local-runtime")
    async def local_runtime_view(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_local_runtime import snapshot

        return await local_model_runtime(request, await call(snapshot))

    @router.post("/local-runtime/install")
    async def local_runtime_install(request: Request) -> JSONResponse:
        # The person pressed Download (the button named the size). A download lands on the computer
        # Row-Bot runs on, so only its own desktop app starts one.
        await session(request, lane="mutation")
        require_this_computer(await _context(request))
        body = await _body(request, dto.LocalModelInstallRequest, 1024)
        from row_bot.application.client_local_runtime import install_model

        return await local_model_runtime(
            request, await call(install_model, body.model_id, body.download_bytes)
        )

    @router.post("/local-runtime/stop")
    async def local_runtime_stop(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_local_runtime import stop

        return await local_model_runtime(request, await call(stop))

    @router.post("/local-runtime/remove")
    async def local_runtime_remove(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        require_this_computer(await _context(request))
        body = await _body(request, dto.LocalModelRemoveRequest, 1024)
        from row_bot.application.client_local_runtime import remove

        return await local_model_runtime(request, await call(remove, body.model_id))

    @router.post("/local-runtime/repair")
    async def local_runtime_repair(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_local_runtime import repair

        return await local_model_runtime(request, await call(repair))

    # Row-Bot Voice's streaming speech models (VD3): picked for this computer, downloaded only on Download.
    @router.get("/voice/speech-models")
    async def speech_models_view(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.client_speech_models import snapshot

        return await respond(request, dto.SpeechModelsView, await call(snapshot))

    @router.get("/settings/downloads")
    async def settings_downloads_view(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.settings_downloads import snapshot

        return await respond(request, dto.SettingsDownloadsView, await call(snapshot))

    @router.post("/voice/speech-models/install")
    async def speech_models_install(request: Request) -> JSONResponse:
        # The person pressed Download (the button named the size).
        await session(request, lane="mutation")
        body = await _body(request, dto.SpeechModelInstallRequest, 1024)
        from row_bot.application.client_speech_models import install

        return await respond(request, dto.SpeechModelsView, await call(install, body.model_id, body.download_bytes))

    @router.post("/voice/speech-models/stop")
    async def speech_models_stop(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        from row_bot.application.client_speech_models import stop

        return await respond(request, dto.SpeechModelsView, await call(stop))

    @router.post("/voice/speech-models/remove")
    async def speech_models_remove(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.SpeechModelRemoveRequest, 1024)
        from row_bot.application.client_speech_models import remove

        return await respond(request, dto.SpeechModelsView, await call(remove, body.model_id))

    @router.post("/setup/model-test")
    async def setup_model_test(request: Request) -> JSONResponse:
        # One short message to the model the person just chose (its provider is
        # contacted, like any message); the result is words, never an error.
        await session(request, lane="mutation")
        from row_bot.application.client_first_run import run_model_test

        return await respond(request, dto.ModelTestResult, await call(run_model_test))

    @router.post("/setup/provider-key/check")
    async def setup_provider_key_check(request: Request) -> JSONResponse:
        # Asks the provider whether a key works before it is saved; the key is
        # neither stored nor logged here.
        await session(request, lane="mutation")
        body = await _body(request, dto.ProviderKeyCheckRequest, 20000)
        from row_bot.application.client_first_run import check_provider_key

        result = await call(check_provider_key, body.provider_id, body.value)
        return await respond(request, dto.ProviderKeyCheck, result)

    @router.post("/monitor/dream/review")
    async def monitor_dream_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DreamRunRequest, 4096)
        from row_bot.application.client_monitor import review_dream_run

        result = await call(
            review_dream_run,
            body.snapshot_revision,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "monitor:dream",
            result["snapshot_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.DreamRunReview, result)

    @router.get("/monitor/dream/commands/{command_id}")
    async def monitor_dream_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_monitor import read_dream_command

        result = await call(
            read_dream_command,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.DreamRunReceipt, result)

    @router.post("/monitor/dream/commands")
    async def monitor_dream_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DreamRunCommand, 8192)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_dream_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_monitor import execute_dream_command

        validate_access = dispatch_validation(request, current)

        def validate_review(command: dict, review: dict) -> None:
            validate_access()
            security.consume_nonce(
                current,
                "monitor:dream",
                review["snapshot_revision"],
                review["action_digest"],
                command["payload"]["review_id"],
                command["command_id"],
            )

        result = await call(
            execute_dream_command,
            body.model_dump(mode="json"),
            owner_id=current.id,
            key=key,
            validate=validate_access,
            validate_review=validate_review,
        )
        return await respond(request, dto.DreamRunReceipt, result)

    @router.get("/knowledge/search-health")
    async def knowledge_search_health(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.search_health import read_search_health

        return await respond(request, dto.SearchHealthView, await call(read_search_health))

    @router.get("/knowledge/at-a-glance")
    async def knowledge_at_a_glance(request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application.knowledge_glance import read_at_a_glance

        return await respond(request, dto.KnowledgeAtAGlance, await call(read_at_a_glance))

    @router.get("/knowledge/entities/editor")
    async def knowledge_editor(
        request: Request, entity_id: str | None = None
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.knowledge_commands import read_entity_editor

        result = await call(
            read_entity_editor,
            entity_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeEditorState, result)

    @router.post("/knowledge/entities/review")
    async def knowledge_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.KnowledgeReviewRequest, 256 * 1024)
        from row_bot.application.knowledge_commands import read_knowledge_review
        from row_bot.runtime.admissions import keyed_digest

        payload = body.payload.model_dump(mode="json", exclude_none=True)
        payload["entity_id"] = body.payload.entity_id
        result = await call(
            read_knowledge_review,
            body.action,
            payload,
            validate=dispatch_validation(request, current),
        )
        digest = await call(keyed_digest, result)
        result["review_id"] = security.approval_nonce(
            current,
            "knowledge:" + (result["entity_id"] or "new"),
            result["revision"],
            digest,
        )
        return await respond(request, dto.KnowledgeReview, result)

    @router.get("/knowledge/entities/commands/{command_id}")
    async def knowledge_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.knowledge_commands import read_knowledge_command

        result = await call(
            read_knowledge_command,
            owner_id=current.id,
            authority_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeReceipt, result)

    @router.post("/knowledge/entities/commands")
    async def knowledge_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 256 * 1024)
        kinds = {
            "knowledge.create",
            "knowledge.edit",
            "knowledge.archive",
            "knowledge.restore",
            "knowledge.resolve",
            "knowledge.make_general",
        }
        if body.type not in kinds or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.knowledge_commands import execute_knowledge_command
        from row_bot.runtime.admissions import keyed_digest

        validate_access = dispatch_validation(request, current)

        def validate_review(original: dict, review: dict) -> None:
            validate_access()
            security.consume_nonce(
                current,
                "knowledge:" + (review["entity_id"] or "new"),
                review["revision"],
                keyed_digest(review),
                original["payload"]["review_id"],
                original["command_id"],
            )

        def validate_action(kind: str) -> None:
            validate_access()
            if kind not in kinds:
                raise ProtocolError("action_denied", 403)

        result = await call(
            execute_knowledge_command,
            body.model_dump(mode="json"),
            owner_id=current.id,
            authority_id=current.id,
            key=key,
            validate=validate_access,
            validate_action=validate_action,
            validate_review=validate_review,
        )
        return await respond(request, dto.KnowledgeReceipt, result)

    @router.post("/knowledge/maintenance/review")
    async def knowledge_maintenance_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.KnowledgeMaintenanceRequest, 64 * 1024)
        from row_bot.application.knowledge_commands import (
            read_knowledge_maintenance_review,
        )

        payload = {
            "catalog_revision": body.catalog_revision,
            "targets": [item.model_dump(mode="json") for item in body.targets],
        }
        if body.source is not None:
            payload["source"] = body.source.model_dump(mode="json")
        result = await call(
            read_knowledge_maintenance_review,
            body.action,
            payload,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "knowledge:maintenance",
            result["catalog_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.KnowledgeMaintenanceReview, result)

    @router.get("/knowledge/maintenance/commands/{command_id}")
    async def knowledge_maintenance_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.knowledge_commands import (
            read_knowledge_maintenance_command,
        )

        result = await call(
            read_knowledge_maintenance_command,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeMaintenanceReceipt, result)

    @router.post("/knowledge/maintenance/commands")
    async def knowledge_maintenance_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.KnowledgeMaintenanceCommand, 64 * 1024)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.knowledge_commands import (
            execute_knowledge_maintenance_command,
        )

        validate_access = dispatch_validation(request, current)

        def validate_review(_command: dict, review: dict) -> None:
            validate_access()
            security.consume_nonce(
                current,
                "knowledge:maintenance",
                review["catalog_revision"],
                review["action_digest"],
                body.payload.review_id,
                str(body.command_id),
            )

        command = body.model_dump(mode="json")
        if command["payload"].get("source") is None:
            command["payload"].pop("source", None)
        result = await call(
            execute_knowledge_maintenance_command,
            command,
            owner_id=current.id,
            key=key,
            validate=validate_access,
            validate_review=validate_review,
        )
        return await respond(request, dto.KnowledgeMaintenanceReceipt, result)

    @router.post("/knowledge/maintenance/commands/{command_id}/undo")
    async def knowledge_forget_undo(command_id: UUID, request: Request) -> JSONResponse:
        """Undo a forget-by-source (5.6 F2): put back exactly what it kept, for 30 days."""
        current = await session(request, lane="mutation")
        from row_bot.application.knowledge_commands import undo_forget_source

        result = await call(
            undo_forget_source,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeForgetUndoReceipt, result)

    @router.get("/knowledge/forget-copies")
    async def knowledge_forget_copies(request: Request, kind: str, source_id: str) -> JSONResponse:
        """What can still be brought back from one chat's or document's forgets (5.6 F2)."""
        current = await session(request, lane="view")
        from row_bot.application.knowledge_commands import read_forget_copies

        result = await call(
            read_forget_copies,
            kind=kind,
            source_id=source_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeForgetCopies, result)

    @router.get("/knowledge/maintenance/commands/{command_id}/copy")
    async def knowledge_forget_copy(command_id: UUID, request: Request) -> JSONResponse:
        """What stays in the wiki vault when a forget's kept copy is deleted now."""
        current = await session(request, lane="view")
        from row_bot.application.knowledge_commands import read_forget_copy

        result = await call(
            read_forget_copy,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeForgetCopyReview, result)

    @router.delete("/knowledge/maintenance/commands/{command_id}/copy")
    async def knowledge_forget_copy_delete(command_id: UUID, request: Request) -> JSONResponse:
        """Delete a forget's kept copy now, before its 30 days (5.6 F2)."""
        current = await session(request, lane="mutation")
        from row_bot.application.knowledge_commands import delete_forget_copy

        result = await call(
            delete_forget_copy,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeForgetCopyDeleted, result)

    @router.get("/knowledge/relations")
    async def knowledge_relations(
        request: Request, entity_id: str, cursor: str | None = None, limit: int = 50
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.knowledge_relations import read_entity_relations

        result = await call(
            read_entity_relations,
            entity_id,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeRelationPage, asdict(result))

    @router.post("/knowledge/relations/review")
    async def knowledge_relation_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.KnowledgeRelationReviewRequest, 16 * 1024)
        from row_bot.application.knowledge_relations import read_relation_review
        from row_bot.runtime.admissions import keyed_digest

        result = await call(
            read_relation_review,
            body.action,
            body.payload.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "knowledge-relations",
            result["intent_digest"],
            await call(keyed_digest, result),
        )
        return await respond(request, dto.KnowledgeRelationReview, result)

    @router.get("/knowledge/relations/commands/{command_id}")
    async def knowledge_relation_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.knowledge_relations import read_relation_command

        result = await call(
            read_relation_command,
            command_id=str(command_id),
            owner_id=current.id,
            authority_id=current.id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeRelationReceipt, result)

    @router.post("/knowledge/relations/commands")
    async def knowledge_relation_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 16 * 1024)
        kinds = {
            "knowledge.relation.add",
            "knowledge.relation.remove",
            "knowledge.supersede",
        }
        if body.type not in kinds or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.knowledge_relations import execute_relation_command
        from row_bot.runtime.admissions import keyed_digest

        validate_access = dispatch_validation(request, current)

        def validate_review(original: dict, review: dict) -> None:
            validate_access()
            security.consume_nonce(
                current,
                "knowledge-relations",
                review["intent_digest"],
                keyed_digest(review),
                original["payload"]["review_id"],
                original["command_id"],
            )

        def validate_action(kind: str) -> None:
            validate_access()
            if kind not in kinds:
                raise ProtocolError("action_denied", 403)

        result = await call(
            execute_relation_command,
            body.model_dump(mode="json"),
            owner_id=current.id,
            authority_id=current.id,
            key=key,
            validate=validate_access,
            validate_action=validate_action,
            validate_review=validate_review,
        )
        return await respond(request, dto.KnowledgeRelationReceipt, result)

    @router.get("/knowledge/entities")
    async def saved_entities(
        request: Request,
        query: str = "",
        entity_type: str | None = None,
        status: str | None = None,
        source: str | None = None,
        tier: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        project: str = "",
    ) -> JSONResponse:
        await session(request)
        from row_bot.knowledge_views import list_saved_entities

        return await respond(
            request,
            dto.EntitySummaryPage,
            asdict(
                await call(
                    list_saved_entities,
                    query=query,
                    entity_type=entity_type,
                    status=status,
                    source=source,
                    tier=tier,
                    cursor=cursor,
                    limit=limit,
                    project=project,
                )
            ),
        )

    @router.get("/knowledge/entities/{entity_id}")
    async def saved_entity_detail(entity_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.knowledge_views import read_saved_entity_detail

        return await respond(
            request,
            dto.KnowledgeEntityDetail,
            asdict(await call(read_saved_entity_detail, entity_id)),
        )

    @router.get("/knowledge/entities/{entity_id}/provenance")
    async def saved_entity_provenance(entity_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.knowledge_views import read_memory_provenance

        return await respond(
            request,
            dto.KnowledgeMemoryProvenance,
            asdict(await call(read_memory_provenance, entity_id)),
        )

    @router.get("/knowledge/entities/{entity_id}/earlier")
    async def earlier_memory_text(entity_id: str, request: Request) -> JSONResponse:
        """What a copy on this computer says of a memory and the memory doesn't say any more (U50)."""
        await session(request, lane="view")
        from row_bot.earlier_texts import read_view

        return await respond(request, dto.KnowledgeEarlierText, await call(read_view, entity_id))

    @router.post("/knowledge/entities/{entity_id}/earlier")
    async def change_earlier_memory_text(entity_id: str, request: Request) -> JSONResponse:
        """Add the picked sentences back, take them out again, or stop saying so. The person's own press."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.KnowledgeEarlierRequest, 8 * 1024)
        from row_bot.earlier_texts import act

        result = await call(
            act,
            entity_id,
            body.action,
            list(body.sentence_ids),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.KnowledgeEarlierResult, result)

    @router.get("/knowledge/entities/{entity_id}/unasked")
    async def unasked_memory_changes(entity_id: str, request: Request) -> JSONResponse:
        """What a chat's last update of a memory changed though the person said nothing of it (U92)."""
        await session(request, lane="view")
        from row_bot.unasked_changes import read_view

        return await respond(request, dto.KnowledgeUnaskedChanges, await call(read_view, entity_id))

    @router.post("/knowledge/entities/{entity_id}/unasked")
    async def put_back_memory_change(entity_id: str, request: Request) -> JSONResponse:
        """Put one of them back, or undo that. The person's own press."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.KnowledgeUnaskedRequest, 1024)
        from row_bot.unasked_changes import act

        result = await call(act, entity_id, body.action, body.change_id,
                            validate=dispatch_validation(request, current))
        return await respond(request, dto.KnowledgeUnaskedResult, result)

    @router.get("/knowledge/recalls")
    async def knowledge_recalls(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.knowledge_views import read_recent_recall_decisions

        return await respond(
            request,
            dto.KnowledgeRecallPage,
            asdict(await call(read_recent_recall_decisions)),
        )

    @router.get("/knowledge/change-log")
    async def knowledge_change_log(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.knowledge_views import read_memory_change_log

        return await respond(
            request,
            dto.KnowledgeMemoryChangePage,
            asdict(await call(read_memory_change_log)),
        )

    @router.get("/knowledge/documents")
    async def saved_documents(
        request: Request,
        query: str = "",
        status: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        project: str = "",
    ) -> JSONResponse:
        await session(request)
        from row_bot.chat_projects import document_projects
        from row_bot.knowledge_views import GENERAL, list_saved_documents

        # As the memories learned from them: an archived project keeps its documents, so they aren't general. When
        # the projects can't be read, the list can't be read either, rather than say a document is in none.
        belongs = await call(document_projects) if project else {}
        linked = [item for item, projects in belongs.items() if project == GENERAL or project in projects]
        page = asdict(
            await call(
                list_saved_documents,
                query=query,
                status=status,
                cursor=cursor,
                limit=limit,
                project=project,
                linked=linked,
            )
        )
        try:
            from row_bot.chat_projects import projects_using

            using = await call(projects_using, [item["id"] for item in page["items"]])
        except Exception:
            logger.debug("Projects using documents unavailable", exc_info=True)
            using = {}
        for item in page["items"]:
            item["projects"] = using.get(item["id"], [])
        return await respond(request, dto.DocumentSummaryPage, page)

    @router.get("/knowledge/documents/{document_id}/passage")
    async def saved_document_passage(
        document_id: str,
        request: Request,
        page: int | None = None,
        part: int | None = None,
    ) -> JSONResponse:
        """The words an answer's citation points at (H5)."""
        await session(request, lane="view")
        from row_bot.document_citations import read_passage
        from row_bot.document_index import DocumentSearchUnavailable

        try:
            passage = await call(read_passage, document_id[:128], page=page if page and page > 0 else None,
                                 part=part if part is not None and part >= 0 else None)
        except DocumentSearchUnavailable:
            raise ProtocolError("dependency_unavailable", 503) from None
        return await respond(request, dto.DocumentPassage, asdict(passage))

    @router.get("/knowledge/documents/{document_id}")
    async def saved_document_detail(
        document_id: str,
        request: Request,
        sections_cursor: str | None = None,
        facts_cursor: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.knowledge_views import read_document_detail

        detail = asdict(
            await call(
                read_document_detail,
                document_id,
                sections_cursor=sections_cursor,
                facts_cursor=facts_cursor,
            )
        )
        if detail["document"] is not None:
            try:
                from row_bot.chat_projects import projects_using

                using = await call(projects_using, [detail["document"]["id"]])
            except Exception:
                logger.debug("Projects using the document unavailable", exc_info=True)
                using = {}
            detail["document"]["projects"] = using.get(detail["document"]["id"], [])
        return await respond(request, dto.DocumentDetail, detail)

    @router.post("/knowledge/documents/removal-review")
    async def document_removal_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DocumentRemovalReviewRequest, 2048)
        from row_bot.application.document_commands import read_document_removal_review
        from row_bot.runtime.admissions import keyed_digest

        result = await call(
            read_document_removal_review,
            body.document_id,
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "documents:" + (result["document_id"] or "all"),
            result["source_revision"],
            await call(keyed_digest, result),
        )
        return await respond(request, dto.DocumentRemovalReview, result)

    @router.post("/knowledge/documents/removals/{command_id}/retry-review")
    async def document_retry_review(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        await _body(request, dto.EmptyPayload, 2048)
        from row_bot.application.document_commands import read_document_retry_review
        from row_bot.runtime.admissions import keyed_digest

        result = await call(
            read_document_retry_review,
            owner_id=current.id,
            authority_id=current.id,
            source_command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        result["review_id"] = security.approval_nonce(
            current,
            "documents:" + (result["document_id"] or "all"),
            result["source_revision"],
            await call(keyed_digest, result),
        )
        return await respond(request, dto.DocumentRemovalReview, result)

    @router.get("/knowledge/documents/removals/{command_id}")
    async def document_removal_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.document_commands import read_document_command

        result = await call(
            read_document_command,
            owner_id=current.id,
            authority_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.DocumentRemovalReceipt, result)

    @router.post("/knowledge/documents/commands")
    async def document_commands(request: Request) -> JSONResponse:
        return await command("documents", request, document_command=True)

    @router.get("/settings/tools")
    async def cached_tools(
        request: Request,
        source: str | None = None,
        query: str = "",
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        await session(request)
        from row_bot.agent_tool_catalog import list_cached_tools

        return await respond(
            request,
            dto.ToolCatalogPage,
            asdict(
                await call(
                    list_cached_tools,
                    source=source,
                    query=query,
                    cursor=cursor,
                    limit=limit,
                )
            ),
        )

    @router.get("/settings/snapshot")
    async def settings_snapshot(request: Request) -> JSONResponse:
        # Read when a screen the person opened shows (Settings, a setup card): a view read, never behind
        # background reads.
        current = await session(request, lane="view")
        from row_bot.application.settings_snapshot import read_settings_snapshot

        result = await call(
            read_settings_snapshot,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.SettingsSnapshot, await for_this_device(request, result))

    async def for_this_device(request: Request, snapshot: dict) -> dict:
        # The same settings on every device; only the screen actions say where
        # they can run, and the sign-in callbacks where this device's sign-in
        # returns. A copy: a kept receipt is never changed.
        accounts = snapshot.get("accounts")
        if isinstance(accounts, dict):
            from row_bot.application.client_account_oauth import sign_in_routes

            routes = await call(sign_in_routes, await account_device(request))
            accounts = dict(accounts)
            for key, account in (("gmail", "google"), ("calendar", "google"), ("x", "x")):
                callback = routes[account]["callback_url"]
                # X keeps its loopback callback unless this device signs in through the public address.
                if isinstance(accounts.get(key), dict) and (callback or account == "google"):
                    accounts[key] = {**accounts[key], "callback_url": callback}
            snapshot = {**snapshot, "accounts": accounts}
        system = snapshot.get("system")
        if on_this_computer(await _context(request)) or not isinstance(system, dict):
            return snapshot
        computer_use = system.get("computer_use")
        if not isinstance(computer_use, dict):
            return snapshot
        return {**snapshot, "system": {**system, "computer_use": {**computer_use, "screen_actions_available": False}}}

    async def receipt_for_this_device(request: Request, receipt: dict) -> dict:
        if isinstance(receipt.get("snapshot"), dict):
            receipt = {**receipt, "snapshot": await for_this_device(request, receipt["snapshot"])}
        return receipt

    @router.get("/settings/tracker/{tracker_id}/entries")
    async def tracker_entries(tracker_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.settings_snapshot import read_tracker_entries

        result = await call(
            read_tracker_entries,
            tracker_id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.TrackerEntryPage, result)

    @router.post("/settings/snapshot/review")
    async def settings_snapshot_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SettingsMutationRequest, 32768)
        if (body.page, body.field) in _SCREEN_SETTINGS_ACTIONS:
            require_this_computer(await _context(request))
        from row_bot.application.settings_commands import review_settings_update

        result = await call(
            review_settings_update,
            body.settings_revision,
            body.page,
            body.field,
            body.value,
            validate=dispatch_validation(request, current),
            resolve_folder_grant=lambda grant_id: str(
                folder_selections.resolve(grant_id, current.id).path
            ),
        )
        result["review_id"] = security.approval_nonce(
            current,
            f"settings:snapshot:{result['page']}:{result['field']}",
            result["settings_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.SettingsMutationReview, result)

    @router.get("/settings/snapshot/commands/{command_id}")
    async def settings_snapshot_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.settings_commands import read_settings_receipt

        result = await call(
            read_settings_receipt,
            str(command_id),
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.SettingsMutationReceipt, await receipt_for_this_device(request, result))

    @router.post("/settings/snapshot/commands")
    async def settings_snapshot_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SettingsMutationCommand, 32768)
        if (body.payload.page, body.payload.field) in _SCREEN_SETTINGS_ACTIONS:
            require_this_computer(await _context(request))
        if request.headers.get("idempotency-key") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        from row_bot.application.settings_commands import execute_settings_update

        wire = body.model_dump(mode="json")
        validate = dispatch_validation(request, current)

        def validate_review(review: dict[str, Any]) -> None:
            validate()
            security.consume_nonce(
                current,
                f"settings:snapshot:{review['page']}:{review['field']}",
                review["settings_revision"],
                review["action_digest"],
                body.payload.review_id,
                str(body.command_id),
            )

        result = await call(
            execute_settings_update,
            owner_id=current.id,
            key=str(body.command_id),
            command=wire,
            validate=validate,
            validate_review=validate_review,
            resolve_folder_grant=lambda grant_id: str(
                folder_selections.resolve(grant_id, current.id).path
            ),
        )
        return await respond(request, dto.SettingsMutationReceipt, await receipt_for_this_device(request, result))

    @router.get("/tasks")
    async def saved_tasks(
        request: Request,
        query: str = "",
        enabled: bool | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        await session(request)
        from row_bot.task_views import list_saved_tasks

        return await respond(
            request,
            dto.TaskSummaryPage,
            asdict(
                await call(
                    list_saved_tasks,
                    query=query,
                    enabled=enabled,
                    cursor=cursor,
                    limit=limit,
                )
            ),
        )

    @router.get("/settings/providers")
    async def provider_status(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.providers.client_status import read_provider_snapshot

        return await respond(
            request,
            dto.ProviderStatusSnapshot,
            asdict(await call(read_provider_snapshot)),
        )

    @router.get("/settings/providers/live")
    async def live_provider_status(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.providers.live_settings import read_live_provider_cards

        result = await call(read_live_provider_cards)
        await call(dispatch_validation(request, current))
        return await respond(request, dto.ProviderLiveSnapshot, result)

    @router.post("/settings/providers/live/{provider_id}/refresh")
    async def refresh_live_provider(provider_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        from row_bot.providers.catalog import get_provider_definition
        from row_bot.providers.custom import get_custom_endpoint
        from row_bot.providers.model_catalog_cache import (
            start_model_catalog_refresh_background,
        )

        if (
            get_provider_definition(provider_id) is None
            and get_custom_endpoint(provider_id) is None
        ):
            raise ProtocolError("not_found", 404)
        await call(dispatch_validation(request, current))
        started = await call(
            start_model_catalog_refresh_background,
            reason="manual",
            provider_id=provider_id,
            force=True,
        )
        return await respond(
            request,
            dto.ProviderCatalogRefresh,
            {
                "running": True,
                "started": started,
                "provider_id": provider_id if started else "",
            },
        )

    @router.get("/settings/providers/live/refresh")
    async def live_provider_refresh_state(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.providers.model_catalog_cache import model_catalog_refresh_state

        state = await call(model_catalog_refresh_state)
        result = (
            state.get("last_result")
            if isinstance(state.get("last_result"), dict)
            else {}
        )
        provider_id = str(result.get("provider_id") or "")
        provider_statuses = (
            result.get("provider_status")
            if isinstance(result.get("provider_status"), dict)
            else {}
        )
        provider = (
            provider_statuses.get(provider_id)
            if isinstance(provider_statuses.get(provider_id), dict)
            else {}
        )
        count = provider.get("count")
        await call(dispatch_validation(request, current))
        return await respond(
            request,
            dto.ProviderCatalogRefresh,
            {
                "running": bool(state.get("running")),
                "started": False,
                "provider_id": provider_id,
                "ok": bool(result.get("ok")) if result else None,
                "model_count": count if type(count) is int and count >= 0 else None,
                "message": "",
            },
        )

    @router.post("/settings/providers/live/{provider_id}/runtime-test")
    async def live_provider_runtime_test(
        provider_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        if provider_id != "xai_oauth":
            raise ProtocolError("not_found", 404)
        from row_bot.providers.xai_oauth import XAI_OAUTH_USED_UP, run_xai_oauth_runtime_probe as probe
        await call(dispatch_validation(request, current))
        try:
            result = await call(probe)
        except Exception:
            result = {"ok": False}
        await call(dispatch_validation(request, current))
        ok = bool(result.get("ok")) if isinstance(result, dict) else False
        return await respond(
            request,
            dto.ProviderRuntimeProbe,
            {
                "provider_id": provider_id,
                "ok": ok,
                "detail": "Runtime and tool calls work"
                if ok
                else XAI_OAUTH_USED_UP
                if XAI_OAUTH_USED_UP in (result.get("errors") or ())
                else "Runtime test failed",
            },
        )

    # ── The Claude plan: Claude Code on request (H14) and Claude's own sign-in (H15) ──

    @router.get("/settings/providers/claude-plan/install")
    async def claude_code_install_state(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.providers.claude_install import claude_code_installer

        state = (await call(claude_code_installer().state)).to_json()
        await call(dispatch_validation(request, current))
        return await respond(request, dto.ClaudeCodeInstallState, state)

    @router.post("/settings/providers/claude-plan/install")
    async def claude_code_install(request: Request) -> JSONResponse:
        """Install the newest Claude Code from Anthropic, only when the person asks (never at start-up)."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ClaudeCodeInstallRequest, 1024)
        from row_bot.providers.claude_install import claude_code_installer
        from row_bot.providers.claude_sign_in import claude_sign_ins
        from row_bot.providers.claude_subscription import claude_plan_offered, find_claude_code

        await call(dispatch_validation(request, current))
        if not claude_plan_offered():  # a sandbox made without the Claude plan (SB4)
            raise ProtocolError("claude_sign_in_unavailable", 409)
        if not body.update and await call(find_claude_code):
            raise ProtocolError("claude_code_present", 409)
        # A sign-in left open (a closed tab, another device) never holds an install or update back.
        await call(claude_sign_ins().close_running)
        state = (await call(claude_code_installer().start)).to_json()
        return await respond(request, dto.ClaudeCodeInstallState, state)

    def claude_sign_in_problem(exc: Exception) -> ProtocolError:
        code = getattr(exc, "code", "")
        if code == "not_found":
            return ProtocolError("not_found", 404)
        if code == "sign_in_ended":
            return ProtocolError("claude_sign_in_ended", 409)
        if code in {"claude_code_missing", "claude_code_installing"}:
            return ProtocolError(code, 409)
        if code == "sign_out_failed":
            return ProtocolError("claude_sign_out_failed", 409)
        if isinstance(exc, ValueError):
            return ProtocolError("invalid_command", 422)
        return ProtocolError("claude_sign_in_unavailable", 409)

    @router.post("/settings/providers/claude-plan/sign-in")
    async def claude_sign_in_open(request: Request) -> JSONResponse:
        """Start Claude's own sign-in: ``claude auth login`` and nothing else, for this device session.

        ``switch_account``: Claude Code's own ``claude auth logout`` first, to sign in to another account.
        """
        current = await session(request, lane="mutation")
        context = await _context(request)
        body = await _body(request, dto.ClaudeSignInOpenRequest, 1024)
        from row_bot.providers.claude_install import claude_code_installer
        from row_bot.providers.claude_sign_in import claude_sign_ins

        await call(dispatch_validation(request, current))
        try:
            sign_in = await call(
                claude_sign_ins().open,
                current.id,
                cols=body.cols,
                rows=body.rows,
                busy=claude_code_installer().running,
                switch_account=body.switch_account,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            if not getattr(exc, "code", ""):
                logger.info("Claude's sign-in didn't start", exc_info=True)
            raise claude_sign_in_problem(exc) from None
        return await respond(
            request,
            dto.ClaudeSignInView,
            {"sign_in_id": sign_in.id, "browser_opens": on_this_computer(context)},
        )

    @router.get("/settings/providers/claude-plan/sign-in/{sign_in_id}")
    async def claude_sign_in_read(
        sign_in_id: str, request: Request, cursor: int = 0
    ) -> JSONResponse:
        current = await session(request, lane="terminal")
        from row_bot.providers.claude_sign_in import claude_sign_ins

        try:
            value = await call(claude_sign_ins().read, sign_in_id, current.id, cursor)
        except (RuntimeError, ValueError) as exc:
            raise claude_sign_in_problem(exc) from None
        return await respond(request, dto.ClaudeSignInOutput, value)

    @router.post("/settings/providers/claude-plan/sign-in/{sign_in_id}/input")
    async def claude_sign_in_input(sign_in_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="terminal")
        body = await _body(request, dto.NativeTerminalInput, 32768)
        from row_bot.providers.claude_sign_in import claude_sign_ins

        try:
            await call(claude_sign_ins().input, sign_in_id, current.id, body.data)
        except (OSError, RuntimeError, ValueError) as exc:
            raise claude_sign_in_problem(exc) from None
        return await respond(request, dto.NativeTerminalChanged, {"ok": True})

    @router.post("/settings/providers/claude-plan/sign-in/{sign_in_id}/resize")
    async def claude_sign_in_resize(sign_in_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="terminal")
        body = await _body(request, dto.NativeTerminalResize, 4096)
        from row_bot.providers.claude_sign_in import claude_sign_ins

        try:
            await call(claude_sign_ins().resize, sign_in_id, current.id, body.cols, body.rows)
        except (RuntimeError, ValueError) as exc:
            raise claude_sign_in_problem(exc) from None
        return await respond(request, dto.NativeTerminalChanged, {"ok": True})

    @router.delete("/settings/providers/claude-plan/sign-in/{sign_in_id}")
    async def claude_sign_in_close(sign_in_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        from row_bot.providers.claude_sign_in import claude_sign_ins

        try:
            await call(claude_sign_ins().close, sign_in_id, current.id)
        except (RuntimeError, ValueError) as exc:
            raise claude_sign_in_problem(exc) from None
        return await respond(request, dto.NativeTerminalClosed, {"disconnected": True})

    @router.post("/settings/providers/commands")
    async def provider_mutation(request: Request) -> JSONResponse:
        return await command("providers", request, provider_command=True)

    @router.get("/settings/providers/configuration")
    async def provider_configuration(
        request: Request, query: str = "", cursor: str | None = None
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.provider_configuration_controls import (
            read_provider_configuration,
        )

        validate = dispatch_validation(request, current)
        result = await call(read_provider_configuration, query=query, cursor=cursor)
        await call(validate)
        return await respond(request, dto.ProviderConfigurationPage, asdict(result))

    @router.post("/settings/providers/configuration/review")
    async def provider_configuration_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ProviderConfigurationReviewRequest, 32768)
        from row_bot.application.provider_configuration_controls import (
            review_provider_configuration,
        )

        result = await call(
            review_provider_configuration,
            body.operation,
            body.configuration_revision,
            body.fields.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "provider_configuration",
            result["configuration_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.ProviderConfigurationReview, result)

    @router.get("/settings/providers/configuration/receipts/{command_id}")
    async def provider_configuration_receipt(
        command_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        try:
            identity = str(UUID(command_id))
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        from row_bot.application.provider_configuration_controls import (
            read_provider_configuration_receipt,
        )

        result = await call(
            read_provider_configuration_receipt,
            owner_id=security.instance_id,
            command_id=identity,
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.ProviderConfigurationReceipt, result)

    def document_service() -> Any:
        from row_bot import document_jobs

        # Mutations borrow the existing worker's service; passive reads never
        # initialize it or start a supervisor.
        supervisor = document_jobs._supervisor
        return (
            supervisor.service
            if supervisor is not None
            else document_jobs.get_document_job_service()
        )

    def processing_policy(owner: str, conversation: str) -> Any:
        from row_bot.application.document_processing import (
            SETTINGS_PROCESSING_SCOPE,
            DocumentProcessingPolicy,
        )
        from row_bot.application.profile_controls import freeze_profile
        from row_bot.application.reasoning_controls import freeze_reasoning
        from row_bot.runtime import admissions
        from row_bot.approval_policy import normalize_approval_mode

        # Knowledge › Documents processes without a conversation: the default
        # approvals (Ask: the reviewed confirmation is the approval), no agent
        # profile, and the documents model or the default model.
        settings_scope = conversation == SETTINGS_PROCESSING_SCOPE

        def validate() -> None:
            security.validate_worker(owner)
            if settings_scope:
                return
            service._metadata(conversation)
            if admissions.deletion_state(conversation) != "active":
                raise ProtocolError("conversation_deleting", 409)

        def context() -> dict:
            validate()
            row = {} if settings_scope else service._metadata(conversation)
            from row_bot.application.settings_snapshot import (
                read_document_processing_model,
            )

            # The model picked in the queue, else the conversation's (U45).
            selection = read_document_processing_model() or row.get("model_override")
            if not selection:
                from row_bot.application.provider_default_model import (
                    read_default_model,
                )

                selection = read_default_model(validate=validate).selection_ref
            if not isinstance(selection, str) or not selection.startswith("model:"):
                raise ProtocolError("document_processing_model_unavailable", 409)
            value = {
                "thread_id": conversation,
                "model_override": selection,
                "approval_mode": normalize_approval_mode(row.get("approval_mode")),
                "agent_profile_id": row.get("agent_profile_id") or "",
                "policy_revision": security.policy_but_memory,
            }
            freeze_profile(value)
            freeze_reasoning(value, "" if settings_scope else conversation)
            return value

        def action(kind: str) -> None:
            if kind != "document.batch.process":
                raise ProtocolError("action_denied", 403)
            from row_bot.tools.profile_policy import dispatch_refusal

            current = context()
            allowed = current.get("tool_allowlist")
            refusal = dispatch_refusal(
                current["agent_profile_snapshot"],
                kind,
                {},
                source="core",
                parent="documents",
                allowlist=tuple(allowed) if allowed is not None else None,
            )
            if refusal:
                raise ProtocolError("document_processing_denied", 403)

        authority = admissions.keyed_digest(
            {
                "session": owner,
                "conversation": conversation,
                "server_epoch": service.server_epoch,
            },
            read_only=True,
        )
        return DocumentProcessingPolicy(
            read_context=context,
            validate=validate,
            validate_action=action,
            owner_id=owner,
            authority_id=authority,
            conversation_id=conversation,
        )

    def resolve_processing_policy(proof: dict) -> Any:
        policy = processing_policy(
            proof["processing_owner_id"], proof["conversation_id"]
        )
        policy.validate_admission(proof)
        return policy

    @router.get("/conversations/{conversation_id}/documents")
    async def conversation_documents_view(conversation_id: str, request: Request) -> JSONResponse:
        """The documents this chat is pointed at (5.6 H3); removed ones are left out."""
        await session(request, lane="view")
        await readable_conversation(conversation_id)
        from row_bot.conversation_documents import view

        return await respond(request, dto.ConversationDocuments, await call(view, conversation_id))

    @router.post("/conversations/{conversation_id}/documents")
    async def conversation_documents_point(conversation_id: str, request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        body = await _body(request, dto.ConversationDocumentsRequest, 4 * 1024)
        await readable_conversation(conversation_id)
        from row_bot.conversation_documents import point_at, view

        await call(lambda: point_at(conversation_id, body.document_ids, all_documents=body.all))
        return await respond(request, dto.ConversationDocuments, await call(view, conversation_id))

    @router.post("/conversations/{conversation_id}/documents/processing/review")
    async def document_processing_review(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DocumentProcessingReviewRequest, 4096)
        security.bind_worker_validation(current, dispatch_validation(request, current))
        from row_bot.application.document_job_commands import _snapshot, common
        from row_bot.runtime.admissions import keyed_digest

        def review() -> dict:
            policy = processing_policy(current.id, conversation_id)
            policy.validate()
            snapshot = _snapshot([body.batch_id])
            if not any(
                row["id"] == body.batch_id and common._digest(row) == body.revision
                for row in snapshot["batches"]
            ):
                raise ProtocolError("document_queue_changed", 409)
            return policy.review(body.batch_id, common._digest(snapshot), body.depth)

        value = await call(review)
        value["review_id"] = security.approval_nonce(
            current,
            "document-processing:" + conversation_id,
            value["revision"],
            keyed_digest(value),
        )
        return await respond(request, dto.DocumentProcessingReview, value)

    @router.get(
        "/conversations/{conversation_id}/documents/processing/commands/{command_id}"
    )
    async def document_processing_receipt(
        conversation_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        security.bind_worker_validation(current, dispatch_validation(request, current))
        from row_bot.application.document_processing import (
            read_document_processing_command,
        )

        def read() -> dict:
            return read_document_processing_command(
                command_id=str(command_id),
                policy=processing_policy(current.id, conversation_id),
            )

        return await respond(request, dto.DocumentProcessingReceipt, await call(read))

    @router.post("/conversations/{conversation_id}/documents/processing/commands")
    async def document_processing_command(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, Command, 4096)
        if (
            body.type != "document.batch.process"
            or body.payload.get("conversation_id") != conversation_id
            or request.headers.get("idempotency-key") != str(body.command_id)
        ):
            raise ProtocolError("invalid_command", 422)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        security.bind_worker_validation(current, dispatch_validation(request, current))
        from row_bot.application.document_processing import execute_document_processing
        from row_bot.runtime.admissions import keyed_digest, read_command_metadata

        wire = body.model_dump(mode="json")

        def execute() -> dict:
            policy = processing_policy(current.id, conversation_id)

            def validate_review(original: dict, review: dict) -> None:
                policy.validate()
                security.consume_nonce(
                    current,
                    "document-processing:" + conversation_id,
                    review["revision"],
                    keyed_digest(review),
                    original["payload"]["review_id"],
                    original["command_id"],
                )

            previous = read_command_metadata(current.id, str(body.command_id))
            jobs = None
            if previous is None:
                reviewed = policy.review(
                    body.payload["batch_id"],
                    body.payload["revision"],
                    body.payload.get("depth", "read"),
                )
                validate_review(wire, reviewed)
                jobs = document_service()
                jobs.processing_policy_resolver = resolve_processing_policy
            value = execute_document_processing(
                wire,
                service=jobs,
                key=str(body.command_id),
                policy=policy,
                validate_review=validate_review,
            )
            if previous is None and value.get("processing") == "admitted":
                from row_bot.document_jobs import ensure_document_supervisor

                ensure_document_supervisor(jobs)
            return value

        return await respond(
            request, dto.DocumentProcessingReceipt, await call(execute)
        )

    @router.post("/conversations/{conversation_id}/documents/keep/review")
    async def document_keep_review(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        """What keeping this chat's file in Knowledge would do (H2). Read only."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DocumentKeepReviewRequest, 1024)
        await readable_conversation(conversation_id)
        validate = dispatch_validation(request, current)
        security.bind_worker_validation(current, validate)
        from row_bot.application.attachment_documents import read_keep_review
        from row_bot.runtime.admissions import keyed_digest

        value = await call(
            lambda: read_keep_review(
                conversation_id,
                body.attachment_ref,
                policy=processing_policy(current.id, conversation_id),
                validate=validate,
            )
        )
        view = {
            **{
                key: value[key]
                for key in dto.DocumentKeepReview.model_fields
                if key in value
            },
            **value["files"][0],
            "review_id": None,
        }
        if value["state"] == "ready":
            view["review_id"] = security.approval_nonce(
                current,
                "document-keep:" + conversation_id,
                value["intent_digest"],
                keyed_digest(value),
            )
        return await respond(request, dto.DocumentKeepReview, view)

    @router.get("/conversations/{conversation_id}/documents/keep/commands/{command_id}")
    async def document_keep_receipt(
        conversation_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        validate = dispatch_validation(request, current)
        security.bind_worker_validation(current, validate)
        from row_bot.application.attachment_documents import read_keep_command

        value = await call(
            lambda: read_keep_command(
                command_id=str(command_id),
                policy=processing_policy(current.id, conversation_id),
                validate=validate,
            )
        )
        return await respond(request, dto.DocumentKeepReceipt, value)

    @router.post("/conversations/{conversation_id}/documents/keep/commands")
    async def document_keep_command(
        conversation_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, Command, 4096)
        if (
            body.type != "document.keep"
            or body.payload.get("conversation_id") != conversation_id
            or request.headers.get("idempotency-key") != str(body.command_id)
        ):
            raise ProtocolError("invalid_command", 422)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        validate = dispatch_validation(request, current)
        security.bind_worker_validation(current, validate)
        from row_bot.application.attachment_documents import execute_keep
        from row_bot.runtime.admissions import keyed_digest, read_command_metadata

        wire = body.model_dump(mode="json")

        def validate_action(kind: str) -> None:
            validate()
            if kind != "document.keep":
                raise ProtocolError("action_denied", 403)

        def validate_review(original: dict, review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "document-keep:" + conversation_id,
                review["intent_digest"],
                keyed_digest(review),
                original["payload"]["review_id"],
                original["command_id"],
            )

        def execute() -> dict:
            jobs = None
            if read_command_metadata(current.id, str(body.command_id)) is None:
                jobs = document_service()
                jobs.processing_policy_resolver = resolve_processing_policy
            value = asyncio.run(
                execute_keep(
                    wire,
                    service=jobs,
                    key=str(body.command_id),
                    policy=processing_policy(current.id, conversation_id),
                    validate=validate,
                    validate_action=validate_action,
                    validate_review=validate_review,
                )
            )
            if jobs is not None and value.get("processing") == "admitted":
                from row_bot.document_jobs import ensure_document_supervisor

                ensure_document_supervisor(jobs)
            return value

        return await respond(request, dto.DocumentKeepReceipt, await call(execute))

    @router.post("/documents/uploads/review")
    async def document_upload_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DocumentUploadReviewRequest, 16384)
        from row_bot.application.document_upload_commands import (
            read_document_upload_review,
        )
        from row_bot.runtime.admissions import keyed_digest

        value = await call(
            read_document_upload_review,
            body.model_dump(mode="json")["files"],
            validate=dispatch_validation(request, current),
        )
        value["review_id"] = security.approval_nonce(
            current, "document-uploads", value["intent_digest"], keyed_digest(value)
        )
        return await respond(request, dto.DocumentUploadReview, value)

    @router.post("/documents/uploads/commands")
    async def document_upload_command(request: Request) -> JSONResponse:
        if (
            request.headers.get("content-type")
            != "application/vnd.row-bot.document-upload-v1"
        ):
            raise ProtocolError("invalid_document_upload", 422)
        current = await session(request, lane="mutation")
        from row_bot.api.v1.document_upload_stream import DocumentUploadStream
        from row_bot.application.document_upload_commands import (
            execute_document_upload,
            read_document_upload_review,
        )
        from row_bot.runtime.admissions import keyed_digest, read_command_metadata

        uploads.enter_transfer(current.id)
        reader = DocumentUploadStream(request.stream())
        handed_off = False
        try:
            body = Command.model_validate_json(json.dumps(await reader.read_command()))
            if body.type != "document.upload":
                raise ProtocolError("invalid_command", 422)
            if str(body.client_session_id) != current.id:
                raise ProtocolError("action_denied", 403)
            if request.headers.get("idempotency-key") != str(body.command_id):
                raise ProtocolError("invalid_command", 422)
            validate = dispatch_validation(request, current)

            def validate_action(kind: str) -> None:
                validate()
                if kind != "document.upload":
                    raise ProtocolError("action_denied", 403)

            def validate_review(original: dict, review: dict) -> None:
                validate()
                security.consume_nonce(
                    current,
                    "document-uploads",
                    review["intent_digest"],
                    keyed_digest(review),
                    original["payload"]["review_id"],
                    original["command_id"],
                )

            wire = body.model_dump(mode="json")
            previous = await call(
                read_command_metadata, current.id, str(body.command_id)
            )
            jobs, streams = None, ()
            if previous is None:
                reviewed = await call(
                    read_document_upload_review,
                    body.payload["files"],
                    validate=validate,
                )
                await call(validate_review, wire, reviewed)
                streams = reader.files(body.payload["files"])
                jobs = await call(document_service)

            async def run() -> dict:
                try:

                    def execute() -> dict:
                        return asyncio.run(
                            execute_document_upload(
                                wire,
                                streams,
                                service=jobs,
                                owner_id=current.id,
                                authority_id=current.id,
                                key=str(body.command_id),
                                validate=validate,
                                validate_action=validate_action,
                                validate_review=validate_review,
                            )
                        )

                    return await call(execute)
                finally:
                    try:
                        await reader.close()
                    finally:
                        uploads.leave_chunk(current.id)

            worker = asyncio.create_task(run(), name="reviewed-document-upload")
            document_workers.add(worker)
            handed_off = True

            def finished(task: asyncio.Task) -> None:
                document_workers.discard(task)
                try:
                    task.result()
                except BaseException:
                    pass  # Request/receipt owns a content-free error response.

            worker.add_done_callback(finished)
            result = await asyncio.shield(worker)
            return await respond(request, dto.DocumentUploadReceipt, result)
        finally:
            if not handed_off:
                try:
                    await reader.close()
                finally:
                    uploads.leave_chunk(current.id)

    @router.get("/documents/uploads/commands/{command_id}")
    async def document_upload_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.document_upload_commands import (
            read_document_upload_command,
        )

        value = await call(
            read_document_upload_command,
            owner_id=current.id,
            authority_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.DocumentUploadReceipt, value)

    @router.get("/documents/queue")
    async def document_queue(
        request: Request,
        kind: str = "batches",
        batch_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.document_job_commands import read_document_queue

        value = await call(
            read_document_queue,
            kind=kind,
            batch_id=batch_id,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.DocumentQueuePage, asdict(value))

    @router.post("/documents/queue/review")
    async def document_control_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DocumentControlReviewRequest, 16384)
        from row_bot.application.document_job_commands import (
            read_document_control_review,
        )
        from row_bot.runtime.admissions import keyed_digest

        value = await call(
            read_document_control_review,
            body.action,
            body.payload.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        value["review_id"] = security.approval_nonce(
            current, "document-queue", value["revision"], keyed_digest(value)
        )
        return await respond(request, dto.DocumentControlReview, value)

    @router.get("/documents/queue/commands/{command_id}")
    async def document_control_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.document_job_commands import (
            read_document_control_command,
        )

        value = await call(
            read_document_control_command,
            owner_id=current.id,
            authority_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.DocumentControlReceipt, value)

    @router.post("/documents/queue/commands")
    async def document_control_command(request: Request) -> JSONResponse:
        body = await _body(request, Command, 16384)
        actions = {
            "document.batch.pause",
            "document.batch.resume",
            "document.batch.cancel",
            "document.job.cancel",
            "document.job.retry",
            "document.jobs.clear_finished",
        }
        if body.type not in actions:
            raise ProtocolError("invalid_command", 422)
        current = await session(
            request,
            lane="control"
            if body.type
            in {"document.batch.pause", "document.batch.cancel", "document.job.cancel"}
            else "mutation",
        )
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        if request.headers.get("idempotency-key") != str(body.command_id):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.document_job_commands import execute_document_control
        from row_bot.runtime.admissions import keyed_digest

        validate = dispatch_validation(request, current)

        def validate_action(kind: str) -> None:
            validate()
            if kind not in actions:
                raise ProtocolError("action_denied", 403)

        def validate_review(original: dict, review: dict) -> None:
            validate()
            security.consume_nonce(
                current,
                "document-queue",
                review["revision"],
                keyed_digest(review),
                original["payload"]["review_id"],
                original["command_id"],
            )

        from row_bot.application.document_job_commands import (
            read_document_control_review,
        )
        from row_bot.runtime.admissions import read_command_metadata

        wire = body.model_dump(mode="json")
        previous = await call(read_command_metadata, current.id, str(body.command_id))
        jobs = None
        if previous is None:
            reviewed = await call(
                read_document_control_review, body.type, body.payload, validate=validate
            )
            await call(validate_review, wire, reviewed)
            jobs = await call(document_service)
        value = await call(
            execute_document_control,
            wire,
            service=jobs,
            owner_id=current.id,
            authority_id=current.id,
            key=str(body.command_id),
            validate=validate,
            validate_action=validate_action,
            validate_review=validate_review,
        )
        return await respond(request, dto.DocumentControlReceipt, value)

    def installation_policy(operation: str) -> dict:
        if operation not in {"resolve", "install"}:
            raise ProtocolError("action_denied", 403)
        return {
            "operation": operation,
            "policy_revision": security.policy_revision,
            "policy": current_policy_snapshot(),
        }

    @router.get("/settings/mcp/installations/{runtime_id}")
    async def runtime_installation_snapshot(
        runtime_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        result = await call(
            runtime_installations.snapshot,
            runtime_id,
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.RuntimeInstallationSnapshot, asdict(result))

    @router.post("/settings/mcp/installations/review")
    async def runtime_installation_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.RuntimeInstallationReviewRequest, 4096)
        result = asdict(
            await call(
                runtime_installations.review,
                owner_id=current.id,
                **body.model_dump(mode="json"),
                validate=dispatch_validation(request, current),
                read_policy=installation_policy,
            )
        )
        result["nonce"] = security.approval_nonce(
            current,
            "settings:mcp-runtime:" + result["runtime_id"],
            result["resource_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.RuntimeInstallationReview, result)

    @router.get("/settings/mcp/installations/{runtime_id}/commands/{command_id}")
    async def runtime_installation_receipt(
        runtime_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        result = await call(
            runtime_installations.receipt,
            owner_id=current.id,
            runtime_id=runtime_id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.RuntimeInstallationReceipt, result)

    @router.post("/settings/mcp/installations/commands")
    async def runtime_installation_command(request: Request) -> JSONResponse:
        body = await _body(request, Command, 8192)
        if body.type not in {
            "mcp.runtime.resolve",
            "mcp.runtime.install",
            "mcp.runtime.install.cancel",
        }:
            raise ProtocolError("invalid_command", 422)
        current = await session(
            request, lane="control" if body.type.endswith(".cancel") else "mutation"
        )
        if str(body.client_session_id) != current.id:
            raise ProtocolError("action_denied", 403)
        if request.headers.get("idempotency-key") != str(body.command_id):
            raise ProtocolError("invalid_command", 422)
        validate = dispatch_validation(request, current)

        def validate_review(review: Any) -> None:
            validate()
            security.consume_nonce(
                current,
                "settings:mcp-runtime:" + review.runtime_id,
                review.resource_revision,
                review.action_digest,
                body.payload["nonce"],
                str(body.command_id),
            )

        wire = body.model_dump(mode="json")
        wire["payload"].pop("nonce", None)
        result = await call(
            runtime_installations.execute,
            wire,
            owner_id=current.id,
            key=str(body.command_id),
            validate=validate,
            read_policy=installation_policy,
            validate_review=validate_review,
        )
        return await respond(request, dto.RuntimeInstallationReceipt, result)

    @router.get("/settings/mcp/configuration")
    async def mcp_configuration(
        request: Request,
        *,
        plugin_id: str | None = None,
        server_key: str | None = None, query: str = "", cursor: str | None = None, limit: int = 25
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.capability_configuration_controls import (
            read_mcp_configuration,
        )

        result = await call(
            read_mcp_configuration,
            query=query,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
            **({"target": {"kind": "plugin", "plugin_id": plugin_id, "server_key": server_key}} if plugin_id or server_key else {}),
        )
        return await respond(request, dto.McpConfigurationPage, asdict(result))

    @router.get("/settings/mcp/auth/callback")
    async def mcp_auth_callback(request: Request) -> Response:
        from row_bot.application.client_mcp_auth import accept_callback
        from row_bot.mcp_client.auth import McpAuthError
        values = request.query_params
        try:
            if any(len(values.getlist(key)) > 1 for key in ("state", "code", "error")):
                raise McpAuthError("mcp_auth_callback_invalid")
            await call(accept_callback, state=values.get("state", ""), code=values.get("code", ""), error=values.get("error", ""))
            message, status = "You're signed in. Return to Row-Bot to finish.", 200
        except McpAuthError:
            message, status = "This sign-in has expired or isn't valid. Return to Row-Bot and sign in again.", 400
        return Response(message, status_code=status, media_type="text/plain",
            headers={**HEADERS, "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})

    @router.get("/settings/mcp/policy")
    async def mcp_policy(
        request: Request,
        *,
        plugin_id: str | None = None,
        server_key: str | None = None,
        server_id: str | None = None,
        query: str = "",
        cursor: str | None = None,
        limit: int = 25,
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.capability_policy_controls import read_mcp_policy

        result = await call(
            read_mcp_policy,
            server_id=server_id,
            query=query,
            cursor=cursor,
            limit=limit,
            validate=dispatch_validation(request, current),
            **({"target": {"kind": "plugin", "plugin_id": plugin_id, "server_key": server_key}} if plugin_id or server_key else {}),
        )
        return await respond(request, dto.McpPolicyPage, asdict(result))

    @router.post("/settings/mcp/policy/review")
    async def mcp_policy_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.McpPolicyRequest, 4096)
        from row_bot.application.capability_policy_controls import (
            review_mcp_policy_command,
        )

        result = await call(
            review_mcp_policy_command,
            **body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "settings:mcp",
            result["configuration_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.McpPolicyReview, result)

    @router.post("/settings/mcp/configuration/review")
    async def mcp_configuration_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.McpConfigurationReviewRequest, 135168)
        from row_bot.application.capability_configuration_controls import (
            review_mcp_configuration_command,
        )

        result = await call(
            review_mcp_configuration_command,
            body.configuration_revision,
            body.intent.model_dump(mode="json", exclude_unset=True),
            validate=dispatch_validation(request, current),
            target=body.target.model_dump() if body.target else None,
        )
        result["nonce"] = security.approval_nonce(
            current,
            "settings:mcp",
            result["configuration_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.McpConfigurationReview, result)

    @router.post("/settings/mcp/commands")
    async def mcp_mutation(request: Request) -> JSONResponse:
        return await command("settings:mcp", request, mcp_command=True)

    @router.get("/settings/mcp/chat")
    async def mcp_chat_state(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.native_mcp_controls import read_native_mcp_state

        result = await call(
            read_native_mcp_state, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.McpChatState, asdict(result))

    @router.post("/settings/mcp/chat/review")
    async def mcp_chat_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.McpChatReviewRequest, 4096)
        from row_bot.application.native_mcp_controls import review_native_mcp_command

        result = await call(
            review_native_mcp_command,
            body.resource_revision,
            body.enabled,
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "settings:mcp-chat",
            result["resource_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.McpChatReview, result)

    @router.post("/settings/mcp/runtime/review")
    async def mcp_runtime_review(request: Request) -> JSONResponse:
        body = await _body(request, dto.McpRuntimeReviewRequest, 4096)
        current = await session(
            request, lane="control" if body.operation == "disconnect" else "mutation"
        )
        from row_bot.application.capability_runtime_controls import (
            review_mcp_runtime_command,
        )

        result = await call(
            review_mcp_runtime_command,
            **body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "settings:mcp-runtime:" + result["server_id"],
            result["resource_revision"],
            result["action_digest"],
            mcp_server_id=result["server_id"]
            if result["operation"] != "disconnect"
            else None,
        )
        return await respond(request, dto.McpRuntimeReview, result)

    @router.get("/settings/providers/default-model")
    async def default_model(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.provider_default_model import read_default_model

        return await respond(
            request,
            dto.DefaultModelSnapshot,
            asdict(
                await call(
                    read_default_model, validate=dispatch_validation(request, current)
                )
            ),
        )

    @router.post("/settings/providers/default-model/review")
    async def default_model_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DefaultModelReviewRequest, 2048)
        from row_bot.application.provider_default_model import review_default_model

        result = await call(
            review_default_model,
            body.settings_revision,
            body.provider_id,
            body.model_id,
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "default_model",
            result["settings_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.DefaultModelReview, result)

    @router.get("/settings/providers/default-model/receipts/{command_id}")
    async def default_model_receipt(command_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        try:
            identity = str(UUID(command_id))
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        from row_bot.application.provider_default_model import (
            read_default_model_receipt,
        )

        result = await call(
            read_default_model_receipt,
            owner_id=security.instance_id,
            command_id=identity,
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.DefaultModelReceipt, result)

    def buddy_policy(
        request: Request, current: Any, conversation_id: str, confirmation: Callable
    ) -> Any:
        from row_bot.application.buddy_policy import create_buddy_policy
        from row_bot.application.profile_controls import freeze_profile

        validate = dictation_validation(request, current, conversation_id)

        def read_context() -> dict:
            row = service._metadata(conversation_id)
            context = {
                "thread_id": conversation_id,
                "approval_mode": row.get("approval_mode"),
                "agent_profile_id": row.get("agent_profile_id") or "",
            }
            freeze_profile(context)
            return context

        return create_buddy_policy(
            read_context=read_context,
            validate=validate,
            validate_confirmation=confirmation,
        )

    @router.get("/buddy")
    async def global_buddy_snapshot(request: Request) -> JSONResponse:
        """Return passive shell Buddy state without choosing a conversation."""
        current = await session(request, lane="view")
        from row_bot.buddy.client_service import read_buddy

        result = await call(
            read_buddy,
            validate=dispatch_validation(request, current),
        )
        value = asdict(result)
        value.update(conversation_id=None, activity="idle")
        return await respond(request, dto.BuddySnapshot, value)

    @router.get("/buddy/packs")
    async def global_buddy_packs(
        request: Request, cursor: str | None = None
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.buddy.client_service import list_buddy_packs

        result = await call(
            list_buddy_packs,
            cursor=cursor,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.BuddyPackPage, asdict(result))

    @router.get("/buddy/packs/{pack_id}")
    async def global_buddy_pack(pack_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.buddy.client_service import _pack

        validate = dispatch_validation(request, current)

        def read() -> dict:
            validate()
            result = asdict(_pack(pack_id)[0])
            validate()
            return result

        return await respond(request, dto.BuddyPack, await call(read))

    @router.get("/buddy/packs/{pack_id}/media/{asset_id}")
    async def global_buddy_media(
        pack_id: str,
        asset_id: str,
        revision: str,
        request: Request,
    ) -> Response:
        current = await session(request, lane="media")
        from row_bot.buddy.client_service import read_buddy_media

        validate = dispatch_validation(request, current)
        data, content_type = await call(
            read_buddy_media,
            pack_id,
            asset_id,
            expected_revision=revision,
            validate=validate,
        )
        # A session gone during the read is refused here (401), before a byte. Inside the body it was a 500:
        # compression holds the headers back until the first chunk. Each later chunk checks again.
        security.session(await _context(request), current.id, current.csrf)

        async def chunks() -> Any:
            for offset in range(0, len(data), EVENT_LIMIT):
                if offset:
                    security.session(await _context(request), current.id, current.csrf)
                yield data[offset : offset + EVENT_LIMIT]

        return StreamingResponse(
            chunks(),
            media_type=content_type,
            headers={
                **HEADERS,
                "Content-Disposition": "inline",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )

    @router.get("/conversations/{conversation_id}/buddy")
    async def buddy_snapshot(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.buddy.client_service import read_buddy

        result = await call(
            read_buddy, validate=dictation_validation(request, current, conversation_id)
        )
        value = asdict(result)
        snapshot = service.projection.snapshot(conversation_id)
        generation = snapshot.get("generation") or {}
        status = generation.get("status")
        if status == "waiting_approval":
            activity = "approval"
        elif status == "stopping":
            activity = "stopping"
        elif status in {"stopped", "interrupted"}:
            activity = "stopped"
        elif status == "completed":
            activity = "completed"
        elif status == "running":
            cursor = str(max(0, int(snapshot.get("projection_revision") or 0) - 8))
            recent = service.projection.events_since(conversation_id, cursor).get(
                "events", []
            )
            event_type = recent[-1]["type"] if recent else ""
            activity = {
                "tool.activity": "tool",
                "transcript.delta": "streaming",
                "generation.error": "error",
            }.get(event_type, "thinking")
        else:
            activity = "idle"
        value.update(conversation_id=conversation_id, activity=activity)
        return await respond(request, dto.BuddySnapshot, value)

    @router.get("/conversations/{conversation_id}/buddy/packs")
    async def buddy_packs(
        conversation_id: str, request: Request, cursor: str | None = None
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.buddy.client_service import list_buddy_packs

        result = await call(
            list_buddy_packs,
            cursor=cursor,
            validate=dictation_validation(request, current, conversation_id),
        )
        return await respond(request, dto.BuddyPackPage, asdict(result))

    @router.get("/conversations/{conversation_id}/buddy/packs/{pack_id}")
    async def buddy_pack(
        conversation_id: str, pack_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.buddy.client_service import _pack

        validate = dictation_validation(request, current, conversation_id)

        def read() -> dict:
            validate()
            result = asdict(_pack(pack_id)[0])
            validate()
            return result

        return await respond(request, dto.BuddyPack, await call(read))

    @router.get(
        "/conversations/{conversation_id}/buddy/packs/{pack_id}/media/{asset_id}"
    )
    async def buddy_media(
        conversation_id: str,
        pack_id: str,
        asset_id: str,
        revision: str,
        request: Request,
    ) -> Response:
        current = await session(request, lane="media")
        from row_bot.buddy.client_service import read_buddy_media

        data, content_type = await call(
            read_buddy_media,
            pack_id,
            asset_id,
            expected_revision=revision,
            validate=dictation_validation(request, current, conversation_id),
        )

        async def allowed() -> None:
            security.session(await _context(request), current.id, current.csrf)
            await readable_conversation(conversation_id)

        await allowed()  # Before a byte, as global_buddy_media does; then each later chunk.

        async def chunks() -> Any:
            for offset in range(0, len(data), EVENT_LIMIT):
                if offset:
                    await allowed()
                yield data[offset : offset + EVENT_LIMIT]

        return StreamingResponse(
            chunks(),
            media_type=content_type,
            headers={
                **HEADERS,
                "Content-Disposition": "inline",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )

    @router.post("/conversations/{conversation_id}/buddy/review")
    async def buddy_review(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.BuddyHatchRequest, 16384)
        from row_bot.application.buddy_commands import review_buddy_action

        policy = buddy_policy(request, current, conversation_id, lambda *_: None)
        result = await call(
            review_buddy_action,
            owner_id=current.id,
            authority_id=conversation_id,
            request=body.model_dump(mode="json", exclude_none=True),
            validate=dictation_validation(request, current, conversation_id),
            capture_provider_policy=policy.capture_provider_policy,
        )
        result["nonce"] = security.approval_nonce(
            current,
            "buddy:" + conversation_id,
            result["config_revision"],
            result["review_id"],
        )
        return await respond(request, dto.BuddyHatchReview, result)

    @router.get("/conversations/{conversation_id}/buddy/commands/{command_id}")
    async def buddy_receipt(
        conversation_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.buddy_commands import read_buddy_command

        result = await call(
            read_buddy_command,
            owner_id=current.id,
            authority_id=conversation_id,
            command_id=str(command_id),
            validate=dictation_validation(request, current, conversation_id),
        )
        return await respond(request, dto.BuddyReceipt, result)

    @router.post("/conversations/{conversation_id}/buddy/commands")
    async def buddy_command(conversation_id: str, request: Request) -> JSONResponse:
        # Cancellation keeps its reserved control lane, independent of ordinary edits.
        body = await _body(request, dto.Command, 65536)
        current = await session(
            request, lane="control" if body.type == "buddy.cancel" else "mutation"
        )
        if (
            body.type
            not in {"buddy.update", "buddy.hatch", "buddy.remove", "buddy.cancel"}
            or str(body.client_session_id) != current.id
        ):
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.buddy_commands import execute_buddy_command
        from row_bot.runtime.admissions import read_command_metadata

        validate = dictation_validation(request, current, conversation_id)
        wire = body.model_dump(mode="json")
        wire["payload"].pop("nonce", None)
        if body.type == "buddy.update":
            wire["payload"]["changes"] = {
                k: v for k, v in body.payload["changes"].items() if v is not None
            }
        if body.type in {"buddy.hatch", "buddy.remove"}:
            wire["payload"]["request"] = {
                k: v for k, v in body.payload["request"].items() if v is not None
            }

        def confirmation(*_args: Any) -> None:
            validate()
            if body.type not in {"buddy.hatch", "buddy.remove"}:
                raise ProtocolError("approval_expired", 409)
            security.consume_nonce(
                current,
                "buddy:" + conversation_id,
                body.payload["request"]["config_revision"],
                body.payload["review_id"],
                body.payload["nonce"],
                str(body.command_id),
            )

        original = await call(read_command_metadata, current.id, str(body.command_id))
        if original is None and body.type in {"buddy.hatch", "buddy.remove"}:
            await call(confirmation)
        policy = buddy_policy(request, current, conversation_id, confirmation)
        result = await call(
            execute_buddy_command,
            wire,
            owner_id=current.id,
            authority_id=conversation_id,
            key=key,
            validate=validate,
            capture_provider_policy=policy.capture_provider_policy,
            validate_action=policy.validate_action,
            validate_provider=policy.validate_provider,
        )
        return await respond(request, dto.BuddyReceipt, result)

    @router.get("/settings/providers/subscriptions/probes")
    async def subscription_probes(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.subscription_probes import read_probes

        result = await call(read_probes, validate=dispatch_validation(request, current))
        return await respond(request, dto.SubscriptionProbeSnapshot, asdict(result))

    @router.post("/settings/providers/subscriptions/probes/review")
    async def subscription_probe_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SubscriptionProbeRequest, 4096)
        from row_bot.application.subscription_probes import review_probe

        result = await call(
            review_probe,
            **body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "subscription-probe:" + result["provider_id"],
            result["provider_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.SubscriptionProbeReview, result)

    @router.get("/settings/providers/subscriptions/probes/{command_id}/status")
    async def subscription_probe_status(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        result = await call(
            service.subscription_flows.probe_status,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(
            request, dto.SubscriptionProbeStatus, {"operation": result}
        )

    @router.post("/settings/providers/subscriptions/probes/{command_id}/cancel")
    async def subscription_probe_cancel(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="control")
        await _body(request, dto.EmptyPayload, 2048)
        result = await call(
            service.subscription_flows.cancel_probe,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.SubscriptionProbeState, result)

    @router.get("/settings/providers/subscriptions/probes/{command_id}/receipt")
    async def subscription_probe_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.subscription_probes import read_probe_receipt

        result = await call(
            read_probe_receipt,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.SubscriptionProbeReceipt, result)

    @router.get("/settings/providers/subscriptions/options")
    async def subscription_options(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.subscription_options import read_options

        result = await call(
            read_options, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.SubscriptionOptionsSnapshot, asdict(result))

    @router.post("/settings/providers/subscriptions/options/review")
    async def subscription_options_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SubscriptionOptionsRequest, 4096)
        from row_bot.application.subscription_options import review_options

        result = await call(
            review_options,
            **body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "subscription-options:" + result["provider_id"],
            result["provider_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.SubscriptionOptionsReview, result)

    @router.get("/settings/providers/subscriptions/options/receipts/{command_id}")
    async def subscription_options_receipt(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.subscription_options import read_options_receipt

        result = await call(
            read_options_receipt,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.SubscriptionOptionsReceipt, result)

    @router.get("/settings/providers/subscriptions")
    async def subscription_accounts(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.subscription_controls import read_accounts

        result = await call(
            read_accounts, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.SubscriptionAccountsSnapshot, asdict(result))

    @router.post("/settings/providers/subscriptions/review")
    async def subscription_review(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SubscriptionActionRequest, 24576)
        from row_bot.application.subscription_controls import review_action

        result = await call(
            review_action,
            **body.model_dump(mode="json"),
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current,
            "subscription:" + result["provider_id"],
            result["provider_revision"],
            result["action_digest"],
        )
        return await respond(request, dto.SubscriptionActionReview, result)

    @router.get("/settings/providers/subscriptions/flows/{flow_id}")
    async def subscription_flow(
        flow_id: str, request: Request, server_epoch: str
    ) -> JSONResponse:
        current = await session(request)
        if len(flow_id) != 36 or len(server_epoch) != 36:
            raise ProtocolError("invalid_command", 422)
        result = await call(
            service.subscription_flows.read,
            owner_id=current.id,
            flow_id=flow_id,
            server_epoch=server_epoch,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.SubscriptionFlowSnapshot, asdict(result))

    @router.get("/settings/providers/subscriptions/{provider_id}/receipts/{command_id}")
    async def subscription_receipt(
        provider_id: str, command_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.subscription_controls import read_receipt

        result = await call(
            read_receipt,
            provider_id=provider_id,
            owner_id=current.id,
            command_id=command_id,
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        return await respond(request, dto.SubscriptionActionReceipt, result)

    @router.delete("/settings/providers/subscriptions/flows")
    async def subscription_revoke(request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        quiescent = await call(service.subscription_flows.revoke_owner, current.id)
        return await respond(
            request, dto.SubscriptionQuiescence, {"quiescent": quiescent}
        )

    @router.post("/settings/providers/openrouter/sign-in")
    async def openrouter_sign_in_start(request: Request) -> JSONResponse:
        """Try Row-Bot free: start an OpenRouter sign-in (openrouter_sign_in)."""
        current = await session(request, lane="control")
        await _body(request, dto.EmptyPayload, 1024)
        from row_bot.application import openrouter_sign_in

        result = await call(openrouter_sign_in.start, owner_id=current.id, device=await account_device(request))
        return await respond(request, dto.OpenRouterSignIn, result)

    @router.get("/settings/providers/openrouter/sign-in/callback")
    async def openrouter_sign_in_callback(request: Request) -> Response:
        """OpenRouter returns a browser here from another device. No session: only a
        waiting sign-in's one-time state is accepted."""
        from row_bot.application import openrouter_sign_in

        values = request.query_params
        if any(len(values.getlist(key)) > 1 for key in ("state", "code")):
            phase = "invalid"
        else:
            phase = await call(openrouter_sign_in.accept_callback, state=values.get("state", ""),
                               code=values.get("code", ""))
        message, status = {
            "done": ("Row-Bot is signed in to OpenRouter. Return to Row-Bot; you can close this tab.", 200),
            "failed": ("Signing in to OpenRouter didn't finish. Return to Row-Bot and try again.", 400),
        }.get(phase, ("This sign-in has expired or isn't valid. Return to Row-Bot and sign in again.", 400))
        return Response(message, status_code=status, media_type="text/plain",
            headers={**HEADERS, "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})

    @router.get("/settings/providers/openrouter/sign-in/{flow_id}")
    async def openrouter_sign_in_read(flow_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        if len(flow_id) != 36:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application import openrouter_sign_in

        result = await call(openrouter_sign_in.read, owner_id=current.id, flow_id=flow_id)
        return await respond(request, dto.OpenRouterSignIn, result)

    @router.post("/settings/providers/openrouter/sign-in/{flow_id}/cancel")
    async def openrouter_sign_in_cancel(flow_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        await _body(request, dto.EmptyPayload, 1024)
        if len(flow_id) != 36:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application import openrouter_sign_in

        result = await call(openrouter_sign_in.cancel, owner_id=current.id, flow_id=flow_id)
        return await respond(request, dto.OpenRouterSignIn, result)

    @router.post("/settings/providers/trace-engine/sign-in")
    async def trace_engine_sign_in_start(request: Request) -> JSONResponse:
        """Connect Trace Engine (trace_engine_sign_in): approved in its app, so only on this computer."""
        from row_bot import hosting
        from row_bot.runtime_paths import is_containerized_runtime

        current = await session(request, lane="control")
        require_this_computer(await _context(request))
        if is_containerized_runtime() or hosting.hosted_by() is not None:  # 127.0.0.1 there isn't the person's.
            raise ProtocolError("desktop_only", 409)
        await _body(request, dto.EmptyPayload, 1024)
        from row_bot.application import trace_engine_sign_in

        result = await call(trace_engine_sign_in.start, owner_id=current.id)
        return await respond(request, dto.TraceEngineSignIn, result)

    @router.get("/settings/providers/trace-engine/sign-in/{flow_id}")
    async def trace_engine_sign_in_read(flow_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        if len(flow_id) != 36:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application import trace_engine_sign_in

        result = await call(trace_engine_sign_in.read, owner_id=current.id, flow_id=flow_id)
        return await respond(request, dto.TraceEngineSignIn, result)

    @router.post("/settings/providers/trace-engine/sign-in/{flow_id}/cancel")
    async def trace_engine_sign_in_cancel(flow_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        await _body(request, dto.EmptyPayload, 1024)
        if len(flow_id) != 36:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application import trace_engine_sign_in

        result = await call(trace_engine_sign_in.cancel, owner_id=current.id, flow_id=flow_id)
        return await respond(request, dto.TraceEngineSignIn, result)

    @router.post("/settings/providers/subscriptions/starts/{command_id}/cancel")
    async def subscription_cancel_start(
        command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="control")
        await _body(request, dto.EmptyPayload, 1024)
        result = await call(
            service.subscription_flows.cancel_start,
            owner_id=current.id,
            command_id=str(command_id),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.SubscriptionFlowSnapshot, asdict(result))

    @router.get("/settings/providers/{provider_id}/credential")
    async def provider_credential(provider_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.provider_settings_controls import (
            read_provider_settings,
        )

        validate = dispatch_validation(request, current)
        if provider_id.startswith("custom_openai_"):
            from row_bot.application.provider_custom_credentials import (
                read_custom_provider_credentials,
            )

            result = await call(
                read_custom_provider_credentials, provider_id, validate=validate
            )
        else:
            result = await call(read_provider_settings, provider_id)
        await call(validate)
        return await respond(request, dto.ProviderSettingsSnapshot, asdict(result))

    @router.post("/settings/providers/{provider_id}/credential-review")
    async def provider_credential_review(
        provider_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ProviderSettingsReviewRequest, 20000)
        from row_bot.application.provider_settings_commands import (
            review_provider_settings_command,
        )

        if provider_id.startswith("custom_openai_"):
            from row_bot.application.provider_custom_credentials import (
                review_custom_provider_credentials,
            )

            review_provider_settings_command = review_custom_provider_credentials
        result = await call(
            review_provider_settings_command,
            provider_id,
            body.provider_revision,
            body.operation,
            body.value,
            validate=dispatch_validation(request, current),
        )
        result["nonce"] = security.approval_nonce(
            current, provider_id, result["provider_revision"], result["action_digest"]
        )
        return await respond(request, dto.ProviderSettingsReview, result)

    @router.get("/settings/providers/{provider_id}/receipts/{command_id}")
    async def provider_credential_receipt(
        provider_id: str, command_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        try:
            identity = str(UUID(command_id))
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        from row_bot.application.provider_settings_commands import (
            read_provider_settings_receipt,
        )
        from row_bot.providers.catalog import PROVIDER_DEFINITIONS

        if provider_id.startswith("custom_openai_"):
            from row_bot.application.provider_custom_credentials import (
                read_custom_provider_credentials_receipt,
            )

            read_provider_settings_receipt = read_custom_provider_credentials_receipt
        result = await call(
            read_provider_settings_receipt,
            provider_id,
            owner_id=security.instance_id,
            command_id=identity,
            validate=dispatch_validation(request, current),
        )
        if result is None:
            raise ProtocolError("not_found", 404)
        definition = PROVIDER_DEFINITIONS.get(provider_id)
        result["credential"] = {
            **result["credential"],
            "display_name": result["credential"].get(
                "display_name", definition.display_name if definition else provider_id
            ),
        }
        return await respond(request, dto.ProviderSettingsReceipt, result)

    @router.get("/settings/models/state")
    async def models_settings_state(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_models_settings import read_models_settings

        return await respond(
            request,
            dto.ModelsSettingsState,
            await call(
                read_models_settings, validate=dispatch_validation(request, current)
            ),
        )

    @router.post("/settings/models/surface")
    async def models_surface_update(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ModelSurfaceMutation, 2048)
        from row_bot.application.client_models_settings import update_model_surface

        try:
            result = await call(
                update_model_surface,
                body.surface,
                body.action,
                selection_ref=body.selection_ref,
                enabled=body.enabled,
                camera_index=body.camera_index,
                route=body.route,
                validate=dispatch_validation(request, current),
            )
        except ValueError as exc:
            raise ProtocolError(str(exc), 422) from None
        return await respond(request, dto.ModelsSettingsState, result)

    @router.post("/settings/models/context")
    async def models_context_update(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ModelContextMutation, 2048)
        from row_bot.application.client_models_settings import update_model_context

        try:
            result = await call(
                update_model_context,
                body.cap,
                validate=dispatch_validation(request, current),
            )
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        return await respond(request, dto.ModelsSettingsState, result)

    def _local_model_problem(error: ValueError) -> ProtocolError:
        # Not a local model the person may set (a cloud one, Learning's), or a value its sheet doesn't offer.
        code = str(error)
        if code == "model_configuration_unavailable":
            return ProtocolError(code, 409)
        return ProtocolError("invalid_command", 422)

    @router.get("/settings/models/local-model")
    async def local_model_settings_view(request: Request, model_ref: str = "") -> JSONResponse:
        current = await session(request, lane="view")
        from row_bot.application.client_local_model_settings import read_local_model_settings

        try:
            result = await call(
                read_local_model_settings,
                model_ref[:647],
                validate=dispatch_validation(request, current),
            )
        except ValueError as exc:
            raise _local_model_problem(exc) from None
        return await respond(request, dto.LocalModelSettingsView, result)

    @router.post("/settings/models/local-model")
    async def local_model_settings_save(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.LocalModelSettingsMutation, 2048)
        from row_bot.application.client_local_model_settings import save_local_model_settings

        try:
            result = await call(
                save_local_model_settings,
                body.model_ref,
                context=body.context,
                thinking=body.thinking,
                reply_limit=body.reply_limit,
                sampling=body.sampling or "keep",
                sampling_values=body.sampling_values.model_dump() if body.sampling_values else None,
                validate=dispatch_validation(request, current),
            )
        except ValueError as exc:
            raise _local_model_problem(exc) from None
        return await respond(request, dto.LocalModelSettingsView, result)

    @router.post("/settings/models/local-model/reload")
    async def local_model_reload(request: Request) -> JSONResponse:
        # The person pressed "Reload in LM Studio": one request to their own LM Studio on this computer.
        current = await session(request, lane="mutation")
        body = await _body(request, dto.LocalModelReloadRequest, 2048)
        from row_bot.application.client_local_model_settings import reload_in_lm_studio

        try:
            result = await call(
                reload_in_lm_studio,
                body.model_ref,
                body.context,
                validate=dispatch_validation(request, current),
            )
        except ValueError as exc:
            raise _local_model_problem(exc) from None
        return await respond(request, dto.LocalModelSettingsView, result)

    @router.post("/settings/models/visibility")
    async def models_visibility_update(request: Request) -> JSONResponse:
        # A display preference (F10): favourites first, hidden models under
        # "More models". It never changes which model a chat uses.
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ModelVisibilityMutation, 2048)
        from row_bot.providers.config import ProviderConfigError
        from row_bot.providers.model_visibility import update_model_visibility

        try:
            result = await call(
                update_model_visibility,
                body.action,
                body.model_ref,
                validate=dispatch_validation(request, current),
            )
        except ProviderConfigError as exc:
            # The settings file can't be read or written right now.
            raise ProtocolError(exc.code, 503) from None
        except ValueError as exc:
            raise ProtocolError(str(exc), 422) from None
        return await respond(request, dto.ModelVisibilityState, result.as_dict())

    @router.post("/settings/models/check")
    async def models_check(request: Request) -> JSONResponse:
        # The person pressed Check on one model of a server they added. It runs in the background, and the
        # models topic tells every open page when it ended.
        current = await session(request, lane="mutation")
        body = await _body(request, dto.ModelCheckRequest, 2048)
        from row_bot.providers.custom import start_check

        await call(dispatch_validation(request, current))
        if not await call(start_check, body.model_ref):
            raise ProtocolError("model_configuration_unavailable", 409)
        return await respond(
            request, dto.ModelCheckState, {"model_ref": body.model_ref}
        )

    @router.get("/settings/models/agents")
    async def models_agent_settings(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_models_settings import read_agent_settings

        return await respond(
            request,
            dto.AgentRuntimeSettingsState,
            await call(
                read_agent_settings, validate=dispatch_validation(request, current)
            ),
        )

    @router.post("/settings/models/agents")
    async def models_agent_settings_save(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.AgentRuntimeSettingsState, 2048)
        from row_bot.application.client_models_settings import save_agent_settings

        try:
            result = await call(
                save_agent_settings,
                body.model_dump(mode="json"),
                validate=dispatch_validation(request, current),
            )
        except ValueError as exc:
            raise ProtocolError("invalid_agent_settings", 422) from exc
        return await respond(request, dto.AgentRuntimeSettingsState, result)

    @router.post("/settings/models/agents/reset")
    async def models_agent_settings_reset(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        from row_bot.application.client_models_settings import save_agent_settings

        result = await call(
            save_agent_settings, None, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.AgentRuntimeSettingsState, result)

    @router.get("/settings/models/catalog-summary")
    async def models_catalog_summary(
        request: Request, surface: str = "chat"
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_models_settings import catalog_provider_summary

        try:
            result = await call(
                catalog_provider_summary,
                surface,
                validate=dispatch_validation(request, current),
            )
        except ValueError:
            raise ProtocolError("invalid_model_surface", 422) from None
        return await respond(request, dto.ModelCatalogSummary, result)

    @router.post("/settings/models/refresh")
    async def models_catalog_refresh(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        from row_bot.providers.model_catalog_cache import (
            start_model_catalog_refresh_background,
        )

        await call(dispatch_validation(request, current))
        started = await call(
            start_model_catalog_refresh_background, reason="manual", force=True
        )
        return await respond(
            request,
            dto.ProviderCatalogRefresh,
            {"running": True, "started": started, "provider_id": ""},
        )

    @router.post("/settings/models/cameras/refresh")
    async def models_cameras_refresh(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        from row_bot.vision import list_cameras

        result = await call(list_cameras)
        await call(dispatch_validation(request, current))
        return await respond(
            request,
            dto.ModelCameraList,
            {
                "cameras": [
                    camera
                    for camera in result
                    if type(camera) is int and 0 <= camera <= 64
                ][:65]
            },
        )

    @router.get("/settings/models/catalog")
    async def models_catalog_page(
        request: Request,
        surface: str = "chat",
        provider_id: str | None = None,
        query: str = "",
        cursor: str | None = None,
    ) -> JSONResponse:
        current = await session(request)
        from row_bot.providers.client_status import (
            ProviderStatusError,
            list_cached_models,
        )

        try:
            result = await call(
                list_cached_models,
                surface=surface,
                provider_id=provider_id,
                query=query,
                cursor=cursor,
                limit=80,
                readiness=True,
            )
        except ProviderStatusError as exc:
            raise ProtocolError(
                exc.code, 410 if exc.code == "cursor_expired" else 422
            ) from None
        await call(dispatch_validation(request, current))
        return await respond(request, dto.CachedModelPage, asdict(result))

    @router.get("/settings/models")
    async def cached_models(
        request: Request,
        provider_id: str | None = None,
        query: str = "",
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        await session(request)
        if (
            not 1 <= limit <= 100
            or len(query) > 256
            or (provider_id and len(provider_id) > 160)
            or (cursor and len(cursor) > 2048)
        ):
            raise ProtocolError("invalid_catalog_query", 422)
        from row_bot.providers.client_status import list_cached_models

        return await respond(
            request,
            dto.CachedModelPage,
            asdict(
                await call(
                    list_cached_models,
                    provider_id=provider_id,
                    query=query,
                    cursor=cursor,
                    limit=limit,
                )
            ),
        )

    @router.get("/resources/setup/deck")
    async def deck_options(request: Request) -> JSONResponse:
        await session(request)
        from row_bot.designer.client_service import deck_setup_options

        return await respond(
            request, dto.DeckSetupOptions, asdict(await call(deck_setup_options))
        )

    @router.get("/resources/setup/artifact/{mode}")
    async def artifact_options(mode: str, request: Request) -> JSONResponse:
        await session(request)
        from row_bot.designer.client_service import artifact_setup_options

        return await respond(
            request,
            dto.ArtifactSetupOptions,
            asdict(await call(artifact_setup_options, mode)),
        )

    @router.get("/resources/library/{kind}")
    async def resource_library(
        kind: str, request: Request, cursor: str | None = None, limit: int = 50
    ) -> JSONResponse:
        await session(request)
        if (
            kind not in {"artifact", "workspace"}
            or not 1 <= limit <= 100
            or (cursor and len(cursor) > 2048)
        ):
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.workspace_setup import resource_choice

        if kind == "artifact":
            from row_bot.designer.client_service import list_artifacts

            page = await call(list_artifacts, cursor=cursor, limit=limit)
            items = [
                {
                    "resource_id": item.id,
                    "kind": kind,
                    "name": item.name,
                    "revision": item.resource_revision,
                    "origin_conversation_id": item.origin_conversation_id,
                    "origin_status": "repair_required"
                    if item.origin_missing
                    else "available"
                    if item.origin_conversation_id
                    else "unassociated",
                    "available": item.available,
                }
                for item in page.items
            ]
        else:
            from row_bot.developer.client_workspace import list_workspace_choices

            page = await call(list_workspace_choices, cursor=cursor, limit=limit)
            items = [
                await call(resource_choice, kind, item.resource_id, item.revision)
                for item in page.items
            ]
        return await respond(
            request,
            dto.ResourceChoicePage,
            {"items": items, "next_cursor": page.next_cursor},
        )

    def bound_resource(conversation_id: str, binding_id: str, kind: str) -> str:
        from row_bot.conversation_resources import list_bindings
        from row_bot.runtime import admissions

        if admissions.deletion_state(conversation_id) != "active":
            raise ProtocolError("conversation_deleting", 409)
        service._metadata(conversation_id)
        binding = next(
            (
                b
                for b in list_bindings(conversation_id).bindings
                if b.binding_id == binding_id and b.kind == kind
            ),
            None,
        )
        if binding is None:
            raise ProtocolError("resource_binding_revoked", 403)
        return binding.resource_id

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/preview")
    async def artifact_preview(
        conversation_id: str,
        binding_id: str,
        request: Request,
        page_id: str | None = None,
        known_revision: str | None = None,
        authoring: bool = False,
        preview_id: str = "",
        capability: str = "",
        static_page: bool = False,
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        if (
            (page_id and len(page_id) > 128)
            or (known_revision and len(known_revision) > 128)
            or len(preview_id) > 128
            or len(capability) > 128
        ):
            raise ProtocolError("invalid_command", 422)
        from row_bot.designer.client_service import read_preview

        result = await call(
            read_preview,
            identity,
            page_id=page_id,
            known_revision=known_revision,
            authoring=authoring,
            preview_id=preview_id,
            capability=capability,
            static_page=static_page,
        )
        await call(bound_resource, conversation_id, binding_id, "artifact")
        return await respond(request, dto.ArtifactPreview, asdict(result))

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/editing")
    async def artifact_editing(
        conversation_id: str,
        binding_id: str,
        request: Request,
        page_id: str | None = None,
        page_cursor: str | None = None,
        element_cursor: str | None = None,
        history_cursor: str | None = None,
        limit: int = 25,
        element_id: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        if (
            not 1 <= limit <= 50
            or (page_id and len(page_id) > 128)
            or any(
                value and len(value) > 2048
                for value in (page_cursor, element_cursor, history_cursor)
            )
            or (element_id and len(element_id) > 256)
        ):
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.designer.client_editing import read_editing

        result = await call(
            read_editing,
            identity,
            page_id=page_id,
            page_cursor=page_cursor,
            element_cursor=element_cursor,
            history_cursor=history_cursor,
            limit=limit,
            element_id=element_id,
        )
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.ArtifactEditingState, asdict(result))

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/palette")
    async def artifact_palette(
        conversation_id: str,
        binding_id: str,
        request: Request,
        expected_revision: str,
        query: str = "",
    ) -> JSONResponse:
        await session(request, lane="view")
        if not 1 <= len(expected_revision) <= 128 or len(query) > 128:
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.designer.client_palette import read_palette

        result = await call(
            read_palette,
            identity,
            expected_revision=expected_revision,
            query=query,
        )
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.DesignerPalette, result)

    @router.post("/conversations/{conversation_id}/artifacts/{binding_id}/document-import-preview")
    async def artifact_document_import_preview(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.ArtifactDocumentImportPreviewRequest, 4096)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        validate = dispatch_validation(request, current)
        data = await call(
            uploads.read_staged, current.id, str(body.upload_id),
            conversation_id=conversation_id, name=body.filename, validate=validate,
        )
        if len(data) != body.size_bytes or hashlib.sha256(data).hexdigest() != body.sha256:
            raise ProtocolError("upload_identity_conflict", 409)
        from row_bot.designer.client_import import preview_document

        result = await call(
            preview_document, identity, expected_revision=body.expected_revision,
            filename=body.filename, data=data,
        )
        await call(validate)
        if await call(bound_resource, conversation_id, binding_id, "artifact") != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.ArtifactDocumentImportPreview, asdict(result))

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/lifecycle")
    async def artifact_lifecycle(
        conversation_id: str,
        binding_id: str,
        request: Request,
        expected_revision: str,
    ) -> JSONResponse:
        await session(request, lane="view")
        if not 1 <= len(expected_revision) <= 128:
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.application.artifact_lifecycle_commands import (
            read_artifact_lifecycle,
        )

        result = await call(
            read_artifact_lifecycle,
            identity,
            expected_revision=expected_revision,
        )
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.ArtifactLifecycleState, asdict(result))

    async def design_view(
        conversation_id: str,
        binding_id: str,
        request: Request,
        reader: Callable,
        model: Any,
        **options: Any,
    ) -> JSONResponse:
        await session(request, lane="view")
        if not 1 <= options.get("limit", 25) <= 50 or any(
            value is not None and len(value) > maximum
            for value, maximum in (
                (options.get("page_id"), 128),
                (options.get("element_id"), 256),
                (options.get("cursor"), 2048),
            )
        ):
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        result = await call(reader, identity, **options)
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, model, asdict(result))

    @router.get(
        "/conversations/{conversation_id}/artifacts/{binding_id}/design-controls"
    )
    async def design_controls(
        conversation_id: str,
        binding_id: str,
        request: Request,
        page_id: str | None = None,
        element_id: str | None = None,
        section: str = "elements",
        cursor: str | None = None,
        limit: int = 25,
    ) -> JSONResponse:
        from row_bot.designer.client_design_controls import read_controls

        if section not in {"elements", "assets", "fonts", "presets", "interactions", "blocks"}:
            raise ProtocolError("invalid_design_control", 422)
        return await design_view(
            conversation_id,
            binding_id,
            request,
            read_controls,
            dto.DesignControlsState,
            page_id=page_id,
            element_id=element_id,
            section=section,
            cursor=cursor,
            limit=limit,
        )

    @router.get(
        "/conversations/{conversation_id}/artifacts/{binding_id}/assets/{asset_id}/thumbnail"
    )
    async def design_asset_thumbnail(
        conversation_id: str,
        binding_id: str,
        asset_id: str,
        request: Request,
    ) -> Response:
        """A small picture of one of the design's images, for the panel's pickers."""
        await session(request, lane="media")
        if len(asset_id) > 128:
            raise ProtocolError("invalid_command", 422)
        from row_bot.designer.client_design_controls import read_asset_thumbnail

        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        data, content_type = await call(read_asset_thumbnail, identity, asset_id=asset_id)
        if await call(bound_resource, conversation_id, binding_id, "artifact") != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        return Response(
            data,
            media_type=content_type,
            headers={
                **HEADERS,
                "Content-Disposition": "inline",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/design-review")
    async def design_review(
        conversation_id: str,
        binding_id: str,
        request: Request,
        page_id: str | None = None,
        scope: str = "page",
        cursor: str | None = None,
        limit: int = 25,
    ) -> JSONResponse:
        from row_bot.designer.client_design_controls import read_review

        if scope not in {"page", "project"}:
            raise ProtocolError("invalid_design_control", 422)
        return await design_view(
            conversation_id,
            binding_id,
            request,
            read_review,
            dto.DesignReviewState,
            page_id=page_id,
            scope=scope,
            cursor=cursor,
            limit=limit,
        )

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/presentation")
    async def design_presentation(
        conversation_id: str,
        binding_id: str,
        request: Request,
        page_index: int | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> JSONResponse:
        from row_bot.designer.client_design_controls import read_presentation

        return await design_view(
            conversation_id,
            binding_id,
            request,
            read_presentation,
            dto.DesignPresentationState,
            page_index=page_index,
            cursor=cursor,
            limit=limit,
        )

    @router.post("/conversations/{conversation_id}/artifacts/{binding_id}/review-draft")
    async def artifact_review_draft(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.ArtifactReviewDraftRequest, 4096)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.designer.client_design_controls import draft_review_fix

        text = await call(draft_review_fix, identity, **body.model_dump())
        await call(dispatch_validation(request, current))
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.ArtifactReviewDraft, {"text": text})

    @router.post(
        "/conversations/{conversation_id}/artifacts/{binding_id}/preset-review"
    )
    async def artifact_preset_review(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.ArtifactPresetReviewRequest, 8192)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.conversation_resources import list_bindings
        from row_bot.designer.client_service import read_artifact
        from row_bot.runtime.admissions import keyed_digest

        def reviewed() -> str:
            dispatch = dispatch_validation_value
            dispatch()
            binding = next(
                (
                    item
                    for item in list_bindings(conversation_id).bindings
                    if item.binding_id == binding_id
                ),
                None,
            )
            if (
                body.target.kind != "artifact"
                or body.target.resource_id != identity
                or body.target.binding_id != binding_id
                or binding is None
                or binding.revision != body.target.binding_revision
            ):
                raise ProtocolError("resource_binding_revoked", 403)
            if read_artifact(identity).updated_at != body.target.resource_revision:
                raise ProtocolError("resource_revision_conflict", 409)
            dispatch()
            return keyed_digest(
                {
                    "command_id": str(body.command_id),
                    "payload": body.model_dump(mode="json", exclude={"command_id"}),
                }
            )

        dispatch_validation_value = dispatch_validation(request, current)
        digest = await call(reviewed)
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(
            request,
            dto.ArtifactPresetReview,
            {
                "nonce": security.approval_nonce(
                    current, identity, body.target.resource_revision, digest
                )
            },
        )

    @router.post(
        "/conversations/{conversation_id}/artifacts/{binding_id}/sharing-review"
    )
    async def artifact_share_review(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        options = await _body(request, dto.ArtifactShareOptions)
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.designer.client_sharing import prepare_share

        review = await call(prepare_share, identity, **options.model_dump())
        if (
            await call(bound_resource, conversation_id, binding_id, "artifact")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        result = asdict(review)
        result["nonce"] = security.approval_nonce(
            current, identity, review.resource_revision, review.review_id
        )
        return await respond(request, dto.ArtifactShareReview, result)

    @router.get("/conversations/{conversation_id}/artifacts/{binding_id}/publication")
    async def artifact_publication(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.designer.client_sharing import read_publication

        value = await call(read_publication, identity)
        return await respond(request, dto.ArtifactPublication, asdict(value))

    @router.get("/sharing/channels")
    async def share_channels(
        request: Request, cursor: str | None = None
    ) -> JSONResponse:
        await session(request, lane="view")
        if cursor and len(cursor) > 256:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application.artifact_sharing import sharing_channels

        return await respond(
            request, dto.ArtifactShareChannels, await call(sharing_channels, cursor)
        )

    async def bound_export(
        conversation_id: str,
        binding_id: str,
        export_id: str,
        request: Request,
    ) -> Response:
        current = await session(request, lane="view")
        try:
            if str(UUID(export_id)) != export_id:
                raise ValueError
        except ValueError:
            raise ProtocolError("invalid_export", 422) from None
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        auth = dispatch_validation(request, current)

        def validate() -> None:
            auth()
            if bound_resource(conversation_id, binding_id, "artifact") != identity:
                raise ProtocolError("resource_binding_revoked", 403)

        from row_bot.designer.client_exports import read_export

        result = await call(read_export, identity, export_id, binding_id=binding_id, validate=validate)
        return await respond(request, dto.ArtifactExport, asdict(result))

    @router.get(
        "/conversations/{conversation_id}/artifacts/{binding_id}/exports/{export_id}"
    )
    async def artifact_export(
        conversation_id: str, binding_id: str, export_id: str, request: Request
    ) -> Response:
        return await bound_export(conversation_id, binding_id, export_id, request)

    @router.post(
        "/conversations/{conversation_id}/artifacts/{binding_id}/brand-suggestion"
    )
    async def artifact_brand_suggestion(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        # One explicitly asked-for, guarded read of a public page (Brand › From
        # a website); the panel applies the result through the brand control.
        await session(request, lane="mutation")
        body = await _body(request, dto.ArtifactBrandSuggestionRequest)
        await call(bound_resource, conversation_id, binding_id, "artifact")
        from row_bot.designer.brand_fetch import brand_suggestion

        result = await call(brand_suggestion, body.url)
        return await respond(request, dto.ArtifactBrandSuggestion, result)

    async def local_export(
        conversation_id: str, binding_id: str, export_id: str, request: Request
    ) -> tuple[str, Callable[[], None]]:
        """A design's export, checked against its binding for a save offer (5.3.3)."""
        current = await session(request, lane="mutation")
        try:
            if str(UUID(export_id)) != export_id:
                raise ValueError
        except ValueError:
            raise ProtocolError("invalid_export", 422) from None
        identity = await call(bound_resource, conversation_id, binding_id, "artifact")
        auth = dispatch_validation(request, current)

        def validate() -> None:
            auth()
            if bound_resource(conversation_id, binding_id, "artifact") != identity:
                raise ProtocolError("resource_binding_revoked", 403)

        return identity, validate

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/inspector")
    async def workspace_inspector(
        conversation_id: str, binding_id: str, request: Request, refresh: bool = False
    ) -> JSONResponse:
        await session(request)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        from row_bot.developer.client_workspace import get_workspace_inspector

        result = await get_workspace_inspector(
            identity, conversation_id, refresh=refresh
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceInspector, asdict(result))

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/processes")
    async def workspace_processes(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        from row_bot.developer.client_processes import list_workspace_processes

        result = await call(list_workspace_processes, identity, conversation_id)
        if (
            await call(bound_resource, conversation_id, binding_id, "workspace")
            != identity
            or result.binding_id != binding_id
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.WorkspaceProcessSnapshot, asdict(result))

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/processes/recovery"
    )
    async def workspace_process_recovery(
        conversation_id: str,
        binding_id: str,
        request: Request,
        cursor: str | None = None,
    ) -> JSONResponse:
        current = await session(request, lane="view")
        if cursor and len(cursor) > 64:
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        from row_bot.application.workspace_process_commands import (
            list_durable_workspace_processes,
        )
        from row_bot.developer.client_processes import list_workspace_processes

        snapshot = await call(list_workspace_processes, identity, conversation_id)
        result = await call(
            list_durable_workspace_processes,
            identity,
            conversation_id,
            binding_id=binding_id,
            binding_revision=snapshot.binding_revision,
            validate=dispatch_validation(request, current),
            cursor=cursor,
        )
        return await respond(request, dto.WorkspaceProcessRecoveryPage, result)

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/processes/{process_id}/output"
    )
    async def workspace_process_output(
        conversation_id: str,
        binding_id: str,
        process_id: str,
        request: Request,
        cursor: int = 0,
    ) -> JSONResponse:
        await session(request, lane="view")
        if not 0 <= cursor <= 2**53 - 1 or len(process_id) > 36:
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        from row_bot.developer.client_processes import get_workspace_process_output

        result = await call(
            get_workspace_process_output, identity, conversation_id, process_id, cursor
        )
        if (
            await call(bound_resource, conversation_id, binding_id, "workspace")
            != identity
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.WorkspaceProcessOutput, asdict(result))

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/processes/review"
    )
    async def workspace_process_review(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.WorkspaceProcessReviewRequest, 16384)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        from row_bot.application.workspace_process_commands import (
            get_workspace_process_review,
        )

        result = await call(
            get_workspace_process_review,
            identity,
            conversation_id,
            str(body.command_id),
            body.command,
            validate=dispatch_validation(request, current),
        )
        if result["binding_id"] != binding_id:
            raise ProtocolError("resource_binding_revoked", 403)
        result["nonce"] = security.approval_nonce(
            current, identity, result["resource_revision"], result["action_digest"]
        )
        return await respond(request, dto.WorkspaceProcessReview, result)

    async def import_authority(
        conversation_id: str, binding_id: str, request: Request, current: Any
    ) -> tuple[str, Callable[[], None]]:
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        access = dispatch_validation(request, current)

        def validate() -> None:
            access()
            if bound_resource(conversation_id, binding_id, "workspace") != identity:
                raise ProtocolError("resource_binding_revoked", 403)

        return identity, validate

    async def developer_repository_authority(
        conversation_id: str, binding_id: str, request: Request, current: Any
    ) -> tuple[str, Callable[[], None], Callable[[str], None], str]:
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        access = dispatch_validation(request, current)

        def validate() -> None:
            access()
            if bound_resource(conversation_id, binding_id, "workspace") != identity:
                raise ProtocolError("resource_binding_revoked", 403)

        def validate_action(kind: str) -> None:
            from row_bot.application.profile_controls import freeze_profile
            from row_bot.tools.profile_policy import dispatch_refusal

            validate()
            row = service._metadata(conversation_id)
            context = {
                "thread_id": conversation_id,
                "approval_mode": row.get("approval_mode"),
                "agent_profile_id": row.get("agent_profile_id") or "",
            }
            if "tool_allowlist" in row:
                context["tool_allowlist"] = row.get("tool_allowlist")
            freeze_profile(context)
            allowed = context.get("tool_allowlist")
            refusal = dispatch_refusal(
                context["agent_profile_snapshot"],
                kind,
                {},
                source="core",
                parent="developer",
                allowlist=tuple(allowed) if allowed is not None else None,
            )
            if refusal:
                raise ProtocolError("developer_repository_action_denied", 403)

        from row_bot.runtime import admissions

        authority_id = admissions.keyed_digest(
            {
                "session": current.id,
                "conversation": conversation_id,
                "binding": binding_id,
                "resource": identity,
                "server_epoch": service.server_epoch,
            },
            read_only=True,
        )
        return identity, validate, validate_action, authority_id

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/repository")
    async def developer_repository_snapshot(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        (
            identity,
            validate,
            _validate_action,
            _authority,
        ) = await developer_repository_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.developer_repository_commands import (
            read_developer_repository,
        )

        result = await call(
            read_developer_repository,
            identity,
            conversation_id,
            validate=validate,
        )
        if result["binding_id"] != binding_id:
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.DeveloperRepositorySnapshot, result)

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/repository/review"
    )
    async def developer_repository_review(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DeveloperRepositoryReviewRequest, 32 * 1024)
        (
            identity,
            validate,
            _validate_action,
            _authority,
        ) = await developer_repository_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.developer_repository_commands import (
            review_developer_repository_command,
        )

        result = await call(
            review_developer_repository_command,
            body.action,
            body.payload.model_dump(mode="json"),
            identity,
            conversation_id,
            validate=validate,
        )
        if result["binding_id"] != binding_id:
            raise ProtocolError("resource_binding_revoked", 403)
        result["review_id"] = security.approval_nonce(
            current, identity, result["revision"], result["action_digest"]
        )
        return await respond(request, dto.DeveloperRepositoryReview, result)

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/repository/commands/{command_id}"
    )
    async def developer_repository_receipt(
        conversation_id: str, binding_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        (
            identity,
            validate,
            _validate_action,
            authority_id,
        ) = await developer_repository_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.developer_repository_commands import (
            read_developer_repository_receipt,
        )

        result = await call(
            read_developer_repository_receipt,
            owner_id=current.id,
            authority_id=authority_id,
            resource_id=identity,
            conversation_id=conversation_id,
            command_id=str(command_id),
            validate=validate,
        )
        return await respond(request, dto.DeveloperRepositoryReceipt, result)

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/repository/commands"
    )
    async def developer_repository_command(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 64 * 1024)
        if (
            not body.type.startswith("developer.repository.")
            or str(body.client_session_id) != current.id
        ):
            raise ProtocolError("invalid_command", 422)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        (
            identity,
            validate,
            validate_action,
            authority_id,
        ) = await developer_repository_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.developer_repository_commands import (
            execute_developer_repository_command,
        )

        command = body.model_dump(mode="json")

        def validate_review(wire_command: dict, review: dict) -> None:
            validate()
            if (
                review["resource_id"] != identity
                or review["conversation_id"] != conversation_id
                or review["binding_id"] != binding_id
            ):
                raise ProtocolError("resource_binding_revoked", 403)
            security.consume_nonce(
                current,
                identity,
                review["revision"],
                review["action_digest"],
                wire_command["payload"]["nonce"],
                wire_command["command_id"],
            )

        result = await call(
            execute_developer_repository_command,
            command,
            identity,
            conversation_id,
            owner_id=current.id,
            authority_id=authority_id,
            key=key,
            validate=validate,
            validate_action=validate_action,
            validate_review=validate_review,
        )
        return await respond(request, dto.DeveloperRepositoryReceipt, result)

    @router.get("/insights")
    async def insights_snapshot(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_insights import read_insights

        return await respond(
            request,
            dto.InsightsSnapshot,
            await call(read_insights, validate=dispatch_validation(request, current)),
        )

    @router.get("/insights/commands/{command_id}")
    async def insight_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_insights import read_insight_receipt

        result = await call(
            read_insight_receipt,
            str(command_id),
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.InsightReceipt, result)

    @router.post("/insights/commands")
    async def insight_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.InsightCommand, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_insights import execute_insight

        result = await call(
            execute_insight,
            body.model_dump(mode="json"),
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.InsightReceipt, result)

    # Learning (preview).
    @router.get("/learning")
    async def learning_snapshot(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning

        return await respond(
            request,
            dto.LearningSnapshot,
            await call(read_learning, validate=dispatch_validation(request, current)),
        )

    @router.get("/learning/training")
    async def learning_training(request: Request) -> JSONResponse:
        # Polled by Monitor's row and the Personal model view while a run is live.
        current = await session(request)
        from row_bot.application.client_learning import read_learning_training

        return await respond(
            request,
            dto.LearningTraining,
            await call(read_learning_training, validate=dispatch_validation(request, current)),
        )

    @router.get("/learning/download")
    async def learning_download(request: Request) -> JSONResponse:
        # Polled by Monitor's row and the Personal model view while the download runs.
        current = await session(request)
        from row_bot.application.client_learning import read_learning_download

        return await respond(
            request,
            dto.LearningDownload,
            await call(read_learning_download, validate=dispatch_validation(request, current)),
        )

    @router.get("/learning/hardware")
    async def learning_hardware(request: Request, refresh: bool = False) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning_hardware

        return await respond(
            request,
            dto.LearningHardware,
            await call(
                read_learning_hardware,
                validate=dispatch_validation(request, current),
                refresh=refresh,
            ),
        )

    @router.get("/learning/models")
    async def learning_models(request: Request, query: str = "") -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning_models

        return await respond(
            request,
            dto.LearningModelSearch,
            await call(read_learning_models, validate=dispatch_validation(request, current), query=query[:80]),
        )

    @router.get("/learning/conversations/{conversation_id}")
    async def learning_conversation(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning_conversation

        return await respond(
            request,
            dto.LearningConversation,
            await call(
                read_learning_conversation,
                conversation_id,
                validate=dispatch_validation(request, current),
            ),
        )

    @router.get("/learning/lessons")
    async def learning_lessons(request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning_lessons

        return await respond(
            request,
            dto.LearningLessonPage,
            await call(read_learning_lessons, validate=dispatch_validation(request, current)),
        )

    @router.get("/learning/versions/{version}")
    async def learning_version(version: int, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning_version

        return await respond(
            request,
            dto.LearningVersionDetails,
            await call(read_learning_version, version, validate=dispatch_validation(request, current)),
        )

    @router.get("/learning/commands/{command_id}")
    async def learning_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application.client_learning import read_learning_receipt

        result = await call(
            read_learning_receipt,
            str(command_id),
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.LearningReceipt, result)

    @router.post("/learning/commands")
    async def learning_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.LearningCommand, 8192)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.client_learning import execute_learning

        result = await call(
            execute_learning,
            body.model_dump(mode="json"),
            owner_id=current.id,
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.LearningReceipt, result)

    # Settings › Data (decision 21), from any signed-in device.
    _DATA_RECEIPTS: dict[str, dict] = {}

    async def data_backup_state(request: Request) -> dict:
        from row_bot.application.client_data_backup import read_state

        return {**await call(read_state), "reveal_available": on_this_computer(await _context(request))}

    @router.get("/data/backup")
    async def data_backup(request: Request) -> JSONResponse:
        await session(request)
        return await respond(request, dto.DataBackupState, await data_backup_state(request))

    @router.post("/data/backup/commands")
    async def data_backup_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DataBackupCommand, 8192)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        validate = dispatch_validation(request, current)
        if body.action == "reveal":
            # Show in folder opens the file manager on this computer's screen.
            require_this_computer(await _context(request))
        key = f"{current.id}:{body.command_id}"
        if key in _DATA_RECEIPTS:
            receipt = dict(_DATA_RECEIPTS[key])
            receipt["state"] = await data_backup_state(request)
            return await respond(request, dto.DataBackupReceipt, receipt)
        from row_bot.application import client_data_backup as data

        review = None
        status = "completed"
        # The session check waits on the event loop, so it runs in a worker.
        await call(validate)
        if body.action == "backup":
            await call(data.backup)
            status = "accepted"
        elif body.action == "inspect_restore":
            # One archive: the desktop app's pick, or one this session uploaded.
            if bool(body.file_grant) == bool(body.upload_id):
                raise ProtocolError("invalid_command", 422)
            from row_bot.application.profile_backup import BackupError

            if body.upload_id:
                try:
                    review = await call(
                        data.inspect_upload, current.id, str(body.upload_id)
                    )
                except BackupError as exc:
                    raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from None
            else:

                def validate_native_file(scope: Any) -> None:
                    if not security.authorize_native_grant(
                        scope.authority_grant,
                        session_id=scope.session_id,
                        policy_revision=scope.policy_revision,
                        instance_id=scope.instance_id,
                        window_id=scope.window_id,
                        window_epoch=scope.window_epoch,
                    ):
                        raise ProtocolError("action_denied", 403)

                path = await call(
                    folder_selections.consume_exact_backup_file,
                    body.file_grant,
                    current.id,
                    validate_native_file,
                )
                if path is None:
                    raise ProtocolError("capability_revoked", 409)
                try:
                    review = await call(data.inspect_restore, path)
                except BackupError as exc:
                    raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from None
        elif body.action == "restore":
            if not body.review_id:
                raise ProtocolError("invalid_command", 422)
            from row_bot.application.profile_backup import BackupError

            try:
                await call(data.restore, body.review_id)
            except BackupError as exc:
                raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from None
            status = "accepted"
        elif body.action == "cancel_restore":
            await call(data.cancel_restore)
        elif body.action == "dismiss_result":
            await call(data.dismiss_result)
        else:  # reveal
            await call(data.reveal_last)
        receipt = {"command_id": str(body.command_id), "status": status, "review": review}
        if body.action != "inspect_restore":
            if len(_DATA_RECEIPTS) > 256:
                _DATA_RECEIPTS.clear()
            _DATA_RECEIPTS[key] = receipt
        receipt = {**receipt, "state": await data_backup_state(request)}
        return await respond(request, dto.DataBackupReceipt, receipt)

    # Settings › Storage: the models-and-runtimes location (SB1, S8), from any signed-in device; a new folder is
    # the desktop app's pick on this computer.
    async def downloads_location_view(request: Request) -> dict:
        from row_bot import downloads_location

        view = await call(downloads_location.view)
        return {**view, "move_available": on_this_computer(await _context(request))}

    async def downloads_target(request: Request, current: Any, grant: str | None) -> Any:
        if grant is None:
            return None
        if not on_this_computer(await _context(request)):
            raise ProtocolError("action_denied", 403)  # a pick in the desktop app's own picker
        return (await call(folder_selections.resolve, grant, current.id)).path

    def downloads_plan(plan: Any, started: bool) -> dict:
        from row_bot.data_paths import display_path

        return {"target": display_path(plan.target), "size_bytes": plan.size_bytes, "free_bytes": plan.free_bytes,
                "drive": plan.drive, "problem": plan.problem, "started": started}

    @router.get("/storage/downloads")
    async def storage_downloads(request: Request) -> JSONResponse:
        await session(request)
        return await respond(request, dto.DownloadsLocationView, await downloads_location_view(request))

    @router.post("/storage/downloads/plan")
    async def storage_downloads_plan(request: Request) -> JSONResponse:
        current = await session(request)
        body = await _body(request, dto.DownloadsMoveRequest, 1024)
        from row_bot import downloads_location

        plan = await call(downloads_location.plan, await downloads_target(request, current, body.folder_grant))
        return await respond(request, dto.DownloadsMovePlan, downloads_plan(plan, False))

    @router.post("/storage/downloads/move")
    async def storage_downloads_move(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DownloadsMoveRequest, 1024)
        target = await downloads_target(request, current, body.folder_grant)
        await call(dispatch_validation(request, current))
        from row_bot import downloads_location

        plan = await call(downloads_location.start, target)
        return await respond(request, dto.DownloadsMovePlan, downloads_plan(plan, plan.ok))

    @router.post("/storage/downloads/move/cancel")
    async def storage_downloads_cancel(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        await call(dispatch_validation(request, current))
        from row_bot import downloads_location

        await call(downloads_location.cancel)
        return await respond(request, dto.DownloadsLocationView, await downloads_location_view(request))

    def storage_area(area_id: str, *, free_up: bool = False) -> str:
        from row_bot import storage_areas

        if storage_areas.area(area_id) is None or (free_up and area_id not in storage_areas.FREE_UP_AREAS):
            raise ProtocolError("not_found", 404)
        return area_id

    async def storage_state(request: Request) -> JSONResponse:
        from row_bot import restored_data, storage_areas

        view = await call(storage_areas.view)
        return await respond(request, dto.StorageView, {
            **view, "open_available": on_this_computer(await _context(request)),
            "restored_damage": await call(restored_data.found)})

    @router.get("/storage")
    async def storage_view(request: Request) -> JSONResponse:
        await session(request)
        return await storage_state(request)

    @router.delete("/storage/restored-damage")
    async def storage_dismiss_restored_damage(request: Request) -> JSONResponse:
        # The person read what an earlier restore damaged (U108): it stays away until another restore does.
        current = await session(request, lane="mutation")
        await call(dispatch_validation(request, current))
        from row_bot.application.client_diagnosis import dismiss_restored_data

        await call(dismiss_restored_data)
        return await storage_state(request)

    @router.get("/storage/areas/{area_id}/free-up")
    async def storage_free_up_plan(area_id: str, request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot import storage_areas

        plan = await call(storage_areas.free_up_plan, storage_area(area_id, free_up=True))
        return await respond(request, dto.StorageFreeUp, plan)

    @router.post("/storage/areas/{area_id}/free-up")
    async def storage_free_up(area_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        chosen = storage_area(area_id, free_up=True)
        await call(dispatch_validation(request, current))
        from row_bot import storage_areas

        return await respond(request, dto.StorageFreeUp, await call(storage_areas.free_up, chosen))

    def documents_area(area_id: str) -> None:
        from row_bot import storage_areas

        if area_id != storage_areas.DOCUMENTS:
            raise ProtocolError("not_found", 404)

    @router.post("/storage/areas/{area_id}/held/put-back")
    async def storage_put_back(area_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        documents_area(area_id)
        body = await _body(request, dto.StorageHeldRequest, 1024)
        await call(dispatch_validation(request, current))
        from row_bot import storage_areas

        return await respond(request, dto.StorageFreeUp, await call(storage_areas.put_back, body.hold_id))

    @router.post("/storage/areas/{area_id}/held/delete")
    async def storage_delete_held(area_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        documents_area(area_id)
        await call(dispatch_validation(request, current))
        from row_bot import storage_areas

        return await respond(request, dto.StorageFreeUp, await call(storage_areas.delete_held))

    @router.post("/storage/areas/{area_id}/removed/delete")
    async def storage_delete_removed(area_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        documents_area(area_id)
        body = await _body(request, dto.StorageRemovedRequest, 1024)
        await call(dispatch_validation(request, current))
        from row_bot import storage_areas

        return await respond(request, dto.StorageFreeUp,
                             await call(storage_areas.delete_removed, body.copy_id, last_text=body.last_text))

    @router.post("/storage/areas/{area_id}/open")
    async def storage_open(area_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        # The file manager opens on this computer's screen.
        require_this_computer(await _context(request))
        chosen = storage_area(area_id)
        await call(dispatch_validation(request, current))
        from row_bot import storage_areas
        from row_bot.application.wiki_commands import _open_directory

        return await respond(request, dto.StorageOpenResult, await call(storage_areas.open_folder, chosen,
                                                                         _open_directory))
    @router.post("/storage/downloads/python/remove")
    async def storage_downloads_python_remove(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        await call(dispatch_validation(request, current))
        import os

        from row_bot import python_runtime
        from row_bot.data_paths import DOWNLOADS_DIR_ENV

        if str(os.environ.get(DOWNLOADS_DIR_ENV) or "").strip():
            raise ProtocolError("action_denied", 403)  # a sandbox's runtimes are its host's
        try:
            await call(python_runtime.remove)
        except python_runtime.PythonRuntimeError as error:
            raise ProtocolError("projects_python_in_use") from error
        return await respond(request, dto.DownloadsLocationView, await downloads_location_view(request))

    @router.get("/data/backup/download")
    async def data_backup_download(request: Request, name: str | None = None) -> Response:
        """The last backup, for a device that can't open the Backups folder.

        Bounded chunks, with the session checked before each one: a device
        signed out mid-download is sent no more of the archive.
        """
        current = await session(request)
        await call(dispatch_validation(request, current))
        from urllib.parse import quote
        from starlette.background import BackgroundTask
        from row_bot.application import client_data_backup as data

        source, size, filename = await call(data.open_last_backup, name)

        async def chunks() -> Any:
            try:
                while True:
                    security.session(await _context(request), current.id, current.csrf)
                    part = await asyncio.to_thread(source.read, data.CHUNK_BYTES)
                    if not part:
                        return
                    yield part
            except ProtocolError:
                return
            finally:
                source.close()

        fallback = "".join(
            char if " " <= char <= "~" and char not in '"\\' else "_" for char in filename
        )
        return StreamingResponse(
            chunks(),
            media_type="application/zip",
            headers={
                **HEADERS,
                "Content-Length": str(size),
                # Already compressed: the app's gzip leaves an encoded response as it is.
                "Content-Encoding": "identity",
                "Content-Disposition": f'attachment; filename="{fallback}"; '
                f"filename*=UTF-8''{quote(filename, safe='')}",
            },
            background=BackgroundTask(source.close),
        )

    # Restore from another device: the archive comes in chunks, then the same
    # check and confirmed restore as a desktop pick (inspect_restore, restore).
    @router.post("/data/backup/uploads")
    async def data_backup_upload(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.DataBackupUploadRequest, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        await call(dispatch_validation(request, current))
        from row_bot.application import client_data_backup as data

        view = await call(
            data.begin_upload, current.id, name=body.name, size_bytes=body.size_bytes
        )
        return await respond(request, dto.DataBackupUploadView, view)

    @router.get("/data/backup/uploads/{upload_id}")
    async def data_backup_upload_status(upload_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import client_data_backup as data

        view = await call(data.upload_status, current.id, upload_id)
        return await respond(request, dto.DataBackupUploadView, view)

    @router.put("/data/backup/uploads/{upload_id}/chunks")
    async def data_backup_upload_chunk(
        upload_id: str, request: Request, offset: int
    ) -> JSONResponse:
        # Thousands of chunks: the bounded transfer admission paces them, as it
        # does attachment chunks, instead of the token lanes.
        current = security.session(
            await _context(request),
            request.headers.get("x-client-session", ""),
            request.headers.get("x-csrf-token", ""),
        )
        from row_bot.application import client_data_backup as data

        uploads.enter_transfer(current.id)
        try:
            chunk = bytearray()
            async for part in request.stream():
                if len(chunk) + len(part) > data.CHUNK_BYTES:
                    raise ProtocolError("payload_too_large", 413)
                security.session(await _context(request), current.id, current.csrf)
                chunk.extend(part)
            security.session(await _context(request), current.id, current.csrf)
            view = await call(data.write_upload, current.id, upload_id, offset, bytes(chunk))
        finally:
            uploads.leave_chunk(current.id)
        return await respond(request, dto.DataBackupUploadView, view)

    @router.delete("/data/backup/uploads/{upload_id}")
    async def data_backup_upload_cancel(upload_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        from row_bot.application import client_data_backup as data

        await call(data.cancel_upload, current.id, upload_id)
        return await respond(request, dto.UploadCancelled, {"cancelled": True})

    # Import memory: export files arrive in chunks, a scan finds candidate memories, an
    # optional look through the person's own past messages adds more, a preview decides
    # what each would do, and only Apply writes (with a receipt Undo reverses).
    async def memory_import_mutation(request: Request, model: Any, maximum: int = 4096) -> tuple[Any, Any]:
        current = await session(request, lane="mutation")
        body = await _body(request, model, maximum)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        await call(dispatch_validation(request, current))
        return current, body

    @router.get("/knowledge/import/sources")
    async def memory_import_sources(request: Request) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application import memory_import

        return await respond(request, dto.MemoryImportSources, await call(memory_import.sources))

    @router.post("/knowledge/import/batches")
    async def memory_import_begin(request: Request) -> JSONResponse:
        current, _body_value = await memory_import_mutation(request, dto.MemoryImportRequest)
        from row_bot.application import memory_import

        view = await call(memory_import.begin, current.id)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.get("/knowledge/import/batches/{batch_id}")
    async def memory_import_status(batch_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import memory_import

        view = await call(memory_import.status, current.id, batch_id)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.delete("/knowledge/import/batches/{batch_id}")
    async def memory_import_discard(batch_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        from row_bot.application import memory_import

        await call(memory_import.discard, current.id, batch_id)
        return await respond(request, dto.UploadCancelled, {"cancelled": True})

    @router.post("/knowledge/import/batches/{batch_id}/files")
    async def memory_import_file(batch_id: str, request: Request) -> JSONResponse:
        current, body = await memory_import_mutation(request, dto.MemoryImportFileRequest)
        from row_bot.application import memory_import

        view = await call(
            memory_import.add_file, current.id, batch_id, name=body.name, size_bytes=body.size_bytes
        )
        return await respond(request, dto.MemoryImportFileView, view)

    @router.get("/knowledge/import/batches/{batch_id}/files/{file_id}")
    async def memory_import_file_status(batch_id: str, file_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import memory_import

        view = await call(memory_import.file_status, current.id, batch_id, file_id)
        return await respond(request, dto.MemoryImportFileView, view)

    @router.put("/knowledge/import/batches/{batch_id}/files/{file_id}/chunks")
    async def memory_import_chunk(
        batch_id: str, file_id: str, request: Request, offset: int
    ) -> JSONResponse:
        # An export of several GB is thousands of chunks: the bounded transfer
        # admission paces them, as it does backup chunks.
        current = security.session(
            await _context(request),
            request.headers.get("x-client-session", ""),
            request.headers.get("x-csrf-token", ""),
        )
        from row_bot.application import memory_import

        uploads.enter_transfer(current.id)
        try:
            chunk = bytearray()
            async for part in request.stream():
                if len(chunk) + len(part) > memory_import.CHUNK_BYTES:
                    raise ProtocolError("payload_too_large", 413)
                security.session(await _context(request), current.id, current.csrf)
                chunk.extend(part)
            security.session(await _context(request), current.id, current.csrf)
            view = await call(
                memory_import.write_chunk, current.id, batch_id, file_id, offset, bytes(chunk)
            )
        finally:
            uploads.leave_chunk(current.id)
        return await respond(request, dto.MemoryImportFileView, view)

    @router.delete("/knowledge/import/batches/{batch_id}/files/{file_id}")
    async def memory_import_file_remove(batch_id: str, file_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        from row_bot.application import memory_import

        await call(memory_import.remove_file, current.id, batch_id, file_id)
        return await respond(request, dto.UploadCancelled, {"cancelled": True})

    @router.post("/knowledge/import/batches/{batch_id}/text")
    async def memory_import_text(batch_id: str, request: Request) -> JSONResponse:
        current, body = await memory_import_mutation(request, dto.MemoryImportText, 4 * 1024 * 1024)
        from row_bot.application import memory_import

        view = await call(memory_import.add_text, current.id, batch_id, body.text)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.post("/knowledge/import/batches/{batch_id}/scan")
    async def memory_import_scan(batch_id: str, request: Request) -> JSONResponse:
        current, _body_value = await memory_import_mutation(request, dto.MemoryImportRequest)
        from row_bot.application import memory_import

        view = await call(memory_import.scan, current.id, batch_id)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.post("/knowledge/import/batches/{batch_id}/conversations")
    async def memory_import_conversations(batch_id: str, request: Request) -> JSONResponse:
        current, _body_value = await memory_import_mutation(request, dto.MemoryImportRequest)
        from row_bot.application import memory_import

        view = await call(memory_import.find_in_conversations, current.id, batch_id)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.post("/knowledge/import/batches/{batch_id}/cancel")
    async def memory_import_cancel(batch_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        body = await _body(request, dto.MemoryImportRequest, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application import memory_import

        view = await call(memory_import.cancel_job, current.id, batch_id)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.get("/knowledge/import/batches/{batch_id}/candidates")
    async def memory_import_candidates(batch_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import memory_import

        page = await call(memory_import.candidates, current.id, batch_id)
        return await respond(request, dto.MemoryImportCandidatePage, page)

    @router.post("/knowledge/import/batches/{batch_id}/preview")
    async def memory_import_preview(batch_id: str, request: Request) -> JSONResponse:
        current, body = await memory_import_mutation(
            request, dto.MemoryImportPreviewRequest, 16 * 1024 * 1024
        )
        from row_bot.application import memory_import

        items = [item.model_dump(mode="json", exclude_none=True) for item in body.items]
        view = await call(memory_import.preview, current.id, batch_id, items)
        return await respond(request, dto.MemoryImportBatch, view)

    @router.get("/knowledge/import/batches/{batch_id}/preview")
    async def memory_import_read_preview(batch_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import memory_import

        result = await call(memory_import.read_preview, current.id, batch_id)
        return await respond(request, dto.MemoryImportPreview, result)

    @router.post("/knowledge/import/batches/{batch_id}/apply")
    async def memory_import_apply(batch_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MemoryImportApply, 512 * 1024)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application import memory_import

        receipt = await call(
            memory_import.apply,
            current.id,
            batch_id,
            command_id=str(body.command_id),
            revision=body.preview_revision,
            exclude=list(body.exclude),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.MemoryImportReceipt, receipt)

    @router.post("/knowledge/import/batches/{batch_id}/undo")
    async def memory_import_undo(batch_id: str, request: Request) -> JSONResponse:
        # One owner: an import applied from one device can be undone from another.
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MemoryImportUndo, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application import memory_import

        receipt = await call(
            memory_import.undo, batch_id, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.MemoryImportReceipt, receipt)

    # Review memory: a background run proposes one change per memory, the person
    # approves in a list, Apply backs memory up first, and Undo puts back exactly
    # what was. A run belongs to the window that started it; Undo works from any.
    @router.get("/knowledge/review/overview")
    async def memory_review_overview(request: Request, import_batch: str | None = None) -> JSONResponse:
        await session(request, lane="view")
        from row_bot.application import memory_review

        result = await call(memory_review.overview, import_batch)
        return await respond(request, dto.MemoryReviewOverview, result)

    @router.post("/knowledge/review/runs")
    async def memory_review_begin(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MemoryReviewRequest, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        await call(dispatch_validation(request, current))
        from row_bot.application import memory_review

        view = await call(memory_review.begin, current.id, import_batch=body.import_batch)
        return await respond(request, dto.MemoryReviewRun, view)

    @router.get("/knowledge/review/runs/{run_id}")
    async def memory_review_status(run_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import memory_review

        view = await call(memory_review.status, current.id, run_id)
        return await respond(request, dto.MemoryReviewRun, view)

    @router.delete("/knowledge/review/runs/{run_id}")
    async def memory_review_discard(run_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        from row_bot.application import memory_review

        await call(memory_review.discard, current.id, run_id)
        return await respond(request, dto.UploadCancelled, {"cancelled": True})

    @router.post("/knowledge/review/runs/{run_id}/cancel")
    async def memory_review_cancel(run_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        body = await _body(request, dto.MemoryReviewCancel, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        from row_bot.application import memory_review

        view = await call(memory_review.cancel_job, current.id, run_id)
        return await respond(request, dto.MemoryReviewRun, view)

    @router.get("/knowledge/review/runs/{run_id}/proposals")
    async def memory_review_proposals(run_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        from row_bot.application import memory_review

        page = await call(memory_review.proposals, current.id, run_id)
        return await respond(request, dto.MemoryReviewProposals, page)

    @router.post("/knowledge/review/runs/{run_id}/apply")
    async def memory_review_apply(run_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MemoryReviewApply, 8 * 1024 * 1024)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application import memory_review

        receipt = await call(
            memory_review.apply,
            current.id,
            run_id,
            command_id=str(body.command_id),
            revision=body.revision,
            choices=[choice.model_dump(mode="json") for choice in body.choices],
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.MemoryReviewReceipt, receipt)

    @router.post("/knowledge/review/runs/{run_id}/undo")
    async def memory_review_undo(run_id: str, request: Request) -> JSONResponse:
        # One owner: a review applied from one device can be undone from another.
        current = await session(request, lane="mutation")
        body = await _body(request, dto.MemoryReviewUndo, 4096)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application import memory_review

        receipt = await call(
            memory_review.undo, run_id, validate=dispatch_validation(request, current)
        )
        return await respond(request, dto.MemoryReviewReceipt, receipt)

    @router.get("/custom-tools")
    async def custom_tool_library(request: Request) -> JSONResponse:
        current = await session(request)
        validate = dispatch_validation(request, current)
        from row_bot.developer.client_custom_tool_library import read_custom_tool_library

        result = await call(read_custom_tool_library, validate=validate)
        return await respond(request, dto.CustomToolLibrary, result)

    @router.get("/custom-tools/commands/{command_id}")
    async def custom_tool_library_receipt(command_id: UUID, request: Request) -> JSONResponse:
        current = await session(request)
        validate = dispatch_validation(request, current)
        from row_bot.developer.client_custom_tool_library import read_custom_tool_library_receipt

        result = await call(
            read_custom_tool_library_receipt, str(command_id), owner_id=current.id, validate=validate
        )
        return await respond(request, dto.CustomToolLibraryReceipt, result)

    @router.post("/custom-tools/commands")
    async def custom_tool_library_command(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.CustomToolLibraryCommand, 64 * 1024)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        validate = dispatch_validation(request, current)
        folder = None
        if body.folder_grant:
            if body.action != "inspect":
                raise ProtocolError("invalid_custom_tool_command", 422)

            def validate_native_folder(scope: Any) -> None:
                if not security.authorize_native_grant(
                    scope.authority_grant,
                    session_id=scope.session_id,
                    policy_revision=scope.policy_revision,
                    instance_id=scope.instance_id,
                    window_id=scope.window_id,
                    window_epoch=scope.window_epoch,
                ):
                    raise ProtocolError("action_denied", 403)

            # The desktop app's pick is an exact grant; the older picker's
            # grants are resolved as before.
            selected = await call(
                folder_selections.consume_exact_custom_tool,
                body.folder_grant,
                current.id,
                validate_native_folder,
            )
            if selected is None:
                selected = await call(folder_selections.resolve, body.folder_grant, current.id)
            folder = selected.path
        from row_bot.developer.client_custom_tool_library import execute_custom_tool_library

        command = body.model_dump(mode="json", exclude={"folder_grant", "client_session_id"})
        result = await call(
            execute_custom_tool_library, command, owner_id=current.id, validate=validate, folder=folder
        )
        return await respond(request, dto.CustomToolLibraryReceipt, result)

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/custom-tools")
    async def custom_tool_snapshot(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_custom_tools import read_custom_tools

        result = await call(read_custom_tools, identity, conversation_id, validate=validate)
        return await respond(request, dto.CustomToolSnapshot, result)

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/custom-tools/commands/{command_id}"
    )
    async def custom_tool_receipt(
        conversation_id: str, binding_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_custom_tools import read_custom_tool_receipt

        result = await call(
            read_custom_tool_receipt,
            identity,
            conversation_id,
            str(command_id),
            owner_id=current.id,
            validate=validate,
        )
        return await respond(request, dto.CustomToolReceipt, result)

    @router.post("/conversations/{conversation_id}/workspaces/{binding_id}/custom-tools/commands")
    async def custom_tool_command(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.CustomToolCommand, 64 * 1024)
        if str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        if request.headers.get("idempotency-key", "") != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_custom_tools import execute_custom_tool

        result = await call(
            execute_custom_tool,
            identity,
            conversation_id,
            body.model_dump(mode="json"),
            owner_id=current.id,
            validate=validate,
        )
        return await respond(request, dto.CustomToolReceipt, result)

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/imports")
    async def workspace_imports(
        conversation_id: str,
        binding_id: str,
        request: Request,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        current = await session(request)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_imports import list_workspace_imports

        result = await call(
            list_workspace_imports,
            identity,
            conversation_id,
            cursor=cursor,
            limit=limit,
            validate=validate,
        )
        return await respond(request, dto.WorkspaceImportPage, asdict(result))

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/imports/patch"
    )
    async def workspace_import_patch(
        conversation_id: str,
        binding_id: str,
        request: Request,
        pending_change_id: str,
        revision: str,
        offset: int = 0,
    ) -> JSONResponse:
        current = await session(request)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_imports import read_workspace_import_patch

        if len(pending_change_id) > 128 or len(revision) > 128:
            raise ProtocolError("invalid_command", 422)
        result = await call(
            read_workspace_import_patch,
            identity,
            conversation_id,
            pending_change_id,
            expected_revision=revision,
            offset=offset,
            validate=validate,
        )
        return await respond(request, dto.WorkspaceImportPatch, asdict(result))

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/imports/discard"
    )
    async def workspace_import_discard(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.WorkspaceImportDiscardRequest, 4096)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_imports import discard_workspace_import

        result = await call(
            discard_workspace_import,
            identity,
            conversation_id,
            body.pending_change_id,
            expected_revision=body.expected_revision,
            validate=validate,
        )
        return await respond(request, dto.WorkspaceImportPage, asdict(result))

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/imports/review"
    )
    async def workspace_import_review(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.WorkspaceImportReviewRequest, 4096)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_imports import review_workspace_import

        result = asdict(
            await call(
                review_workspace_import,
                identity,
                conversation_id,
                body.pending_change_id,
                validate=validate,
            )
        )
        result["nonce"] = security.approval_nonce(
            current, identity, result["resource_revision"], result["action_digest"]
        )
        return await respond(request, dto.WorkspaceImportReview, result)

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands/{command_id}"
    )
    async def workspace_import_receipt(
        conversation_id: str, binding_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.workspace_import_commands import (
            read_workspace_import_command,
        )

        result = await call(
            read_workspace_import_command,
            current.id,
            str(command_id),
            conversation_id,
            binding_id,
            validate=validate,
        )
        if result["resource_id"] != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.WorkspaceImportResult, result)

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands/{command_id}/review"
    )
    async def workspace_import_recovery_review(
        conversation_id: str, binding_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        await _body(request, dto.EmptyPayload, 1024)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.workspace_import_commands import (
            review_workspace_import_recovery,
        )

        result = await call(
            review_workspace_import_recovery,
            current.id,
            str(command_id),
            conversation_id,
            binding_id,
            validate=validate,
        )
        if result["resource_id"] != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        result["nonce"] = security.approval_nonce(
            current, identity, result["resource_revision"], result["action_digest"]
        )
        return await respond(request, dto.WorkspaceImportReview, result)

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands"
    )
    async def workspace_import_command(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 64 * 1024)
        if body.type != "workspace.import" or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        if body.payload["review"]["resource_id"] != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.workspace_import_commands import (
            execute_workspace_import,
        )

        def approval(review: dict, nonce: str, command_id: str) -> None:
            validate()
            security.consume_nonce(
                current,
                identity,
                review["resource_revision"],
                review["action_digest"],
                nonce,
                command_id,
            )

        result = await call(
            execute_workspace_import,
            body.model_dump(mode="json"),
            conversation_id,
            binding_id,
            owner=current.id,
            key=key,
            validate=validate,
            validate_review=approval,
        )
        return await respond(request, dto.WorkspaceImportResult, result)

    @router.post("/conversations/{conversation_id}/workspaces/{binding_id}/undo/review")
    async def workspace_undo_review(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        body = await _body(request, dto.WorkspaceUndoReviewRequest, 4096)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.developer.client_undo import review_workspace_undo

        result = asdict(
            await call(
                review_workspace_undo,
                identity,
                conversation_id,
                body.change_set_id,
                validate=validate,
            )
        )
        result["nonce"] = security.approval_nonce(
            current, identity, result["resource_revision"], result["action_digest"]
        )
        return await respond(request, dto.WorkspaceUndoReview, result)

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands/{command_id}"
    )
    async def workspace_undo_receipt(
        conversation_id: str, binding_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.workspace_undo_commands import (
            read_workspace_undo_command,
        )

        result = await call(
            read_workspace_undo_command,
            current.id,
            str(command_id),
            conversation_id,
            binding_id,
            validate=validate,
        )
        if result["resource_id"] != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.WorkspaceUndoResult, result)

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands/{command_id}/review"
    )
    async def workspace_undo_recovery_review(
        conversation_id: str, binding_id: str, command_id: UUID, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="view")
        await _body(request, dto.EmptyPayload, 1024)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        from row_bot.application.workspace_undo_commands import (
            review_workspace_undo_recovery,
        )

        result = await call(
            review_workspace_undo_recovery,
            current.id,
            str(command_id),
            conversation_id,
            binding_id,
            validate=validate,
        )
        if result["resource_id"] != identity:
            raise ProtocolError("resource_binding_revoked", 403)
        result["nonce"] = security.approval_nonce(
            current, identity, result["resource_revision"], result["action_digest"]
        )
        return await respond(request, dto.WorkspaceUndoReview, result)

    @router.post(
        "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands"
    )
    async def workspace_undo_command(
        conversation_id: str, binding_id: str, request: Request
    ) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.Command, 64 * 1024)
        if body.type != "workspace.undo" or str(body.client_session_id) != current.id:
            raise ProtocolError("invalid_command", 422)
        identity, validate = await import_authority(
            conversation_id, binding_id, request, current
        )
        review = body.payload["review"]
        if (
            review["resource_id"] != identity
            or review["conversation_id"] != conversation_id
            or review["binding_id"] != binding_id
        ):
            raise ProtocolError("resource_binding_revoked", 403)
        key = request.headers.get("idempotency-key", "")
        if key != str(body.command_id):
            raise ProtocolError("idempotency_mismatch", 409)
        from row_bot.application.workspace_undo_commands import execute_workspace_undo

        def approval(review: dict, nonce: str, command_id: str) -> None:
            validate()
            security.consume_nonce(
                current,
                identity,
                review["resource_revision"],
                review["action_digest"],
                nonce,
                command_id,
            )

        result = await call(
            execute_workspace_undo,
            body.model_dump(mode="json"),
            conversation_id,
            binding_id,
            owner=current.id,
            key=key,
            validate=validate,
            validate_review=approval,
        )
        return await respond(request, dto.WorkspaceUndoResult, result)

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/editing")
    async def workspace_editing(
        conversation_id: str, binding_id: str, request: Request, path: str
    ) -> JSONResponse:
        await session(request)
        if not 1 <= len(path) <= 4096:
            raise ProtocolError("invalid_command", 422)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        from row_bot.developer.client_edits import get_workspace_editable_file

        result = await call(
            get_workspace_editable_file, identity, conversation_id, path
        )
        latest = await call(bound_resource, conversation_id, binding_id, "workspace")
        if latest != identity or result.binding_id != binding_id:
            raise ProtocolError("resource_binding_revoked", 403)
        return await respond(request, dto.WorkspaceEditableFile, asdict(result))

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/changes")
    async def workspace_changes(
        conversation_id: str,
        binding_id: str,
        request: Request,
        cursor: str | None = None,
        revision: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        await session(request)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        if not 1 <= limit <= 100 or (cursor and len(cursor) > 2048):
            raise ProtocolError("invalid_command", 422)
        from row_bot.developer.client_workspace import list_inspector_changes

        result = await call(
            list_inspector_changes, identity, conversation_id, cursor, limit, revision
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceChanges, asdict(result))

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/directory")
    async def workspace_directory(
        conversation_id: str,
        binding_id: str,
        request: Request,
        directory: str = "",
        cursor: str | None = None,
        revision: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        if len(directory) > 4096 or (cursor and len(cursor) > 2048):
            raise ProtocolError("invalid_command", 422)
        from row_bot.developer.client_workspace import list_workspace_directory

        result = await call(
            list_workspace_directory, identity, directory, cursor, 50, revision
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceDirectory, asdict(result))

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/file")
    async def workspace_file(
        conversation_id: str,
        binding_id: str,
        request: Request,
        path: str,
        offset: int = 0,
        revision: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        if len(path) > 4096 or offset < 0:
            raise ProtocolError("invalid_command", 422)
        from row_bot.developer.client_workspace import read_workspace_file

        result = await call(
            read_workspace_file, identity, path, offset, 32768, revision
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceFile, asdict(result))

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/diff")
    async def workspace_diff(
        conversation_id: str,
        binding_id: str,
        request: Request,
        path: str,
        snapshot_revision: str,
        offset: int = 0,
        revision: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        if len(path) > 4096 or offset < 0 or len(snapshot_revision) > 128:
            raise ProtocolError("invalid_command", 422)
        from row_bot.developer.client_workspace import read_workspace_diff

        result = await call(
            read_workspace_diff,
            identity,
            conversation_id,
            path,
            snapshot_revision,
            offset,
            32768,
            revision,
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceDiff, asdict(result))

    @router.get("/conversations/{conversation_id}/workspaces/{binding_id}/change-sets")
    async def workspace_change_sets(
        conversation_id: str,
        binding_id: str,
        request: Request,
        revision: str | None = None,
        cursor: str | None = None,
    ) -> JSONResponse:
        await session(request)
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        if (cursor and len(cursor) > 2048) or (revision and len(revision) > 128):
            raise ProtocolError("invalid_command", 422)
        from row_bot.developer.client_workspace import list_inspector_change_sets

        result = await call(
            list_inspector_change_sets, identity, conversation_id, cursor, 50, revision
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceChangeSetPage, asdict(result))

    @router.get(
        "/conversations/{conversation_id}/workspaces/{binding_id}/change-sets/{change_set_id}"
    )
    async def workspace_change_set_files(
        conversation_id: str,
        binding_id: str,
        change_set_id: str,
        request: Request,
        revision: str | None = None,
        cursor: str | None = None,
    ) -> JSONResponse:
        await session(request, lane="view")
        identity = await call(bound_resource, conversation_id, binding_id, "workspace")
        if (
            len(change_set_id) > 256
            or (cursor and len(cursor) > 2048)
            or (revision and len(revision) > 128)
        ):
            raise ProtocolError("invalid_command", 422)
        from row_bot.developer.client_workspace import list_inspector_change_set_files

        result = await call(
            list_inspector_change_set_files,
            identity,
            conversation_id,
            change_set_id,
            cursor,
            50,
            revision,
        )
        await call(bound_resource, conversation_id, binding_id, "workspace")
        return await respond(request, dto.WorkspaceChangeSetFiles, asdict(result))

    @router.get("/commands/{command_id}")
    async def receipt(command_id: str, request: Request) -> JSONResponse:
        await session(request)
        return await respond(
            request,
            dto.CommandReceipt,
            await call(service.receipt, security.instance_id, command_id),
        )

    @router.get("/approvals/{approval_id}")
    async def approval_view(
        approval_id: str, request: Request, include_summary: bool = False, whole: bool = False, covers: bool = False
    ) -> JSONResponse:
        # The card the person is looking at, like a conversation view: it does
        # not wait behind the background reads that a reply sets off.
        current = await session(request, lane="view")
        view = await call(service.get_approval, approval_id, whole=whole, covers=covers)
        ttl = 300.0
        if view.get("expires_at"):
            expiry = datetime.fromisoformat(view["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            ttl = min(ttl, (expiry - datetime.now(timezone.utc)).total_seconds())
        if view.get("status") != "pending" or ttl <= 0:
            raise ProtocolError("approval_expired", 409)
        nonce = security.approval_nonce(
            current, approval_id, view["revision"], view["action_digest"], ttl=ttl
        )
        public = {
            k: view[k]
            for k in (
                "id",
                "status",
                "revision",
                "requested_at",
                "expires_at",
                "summary",
                "action_label",
                "reason",
                "actions",
                "changed",
                "file_changes",
                "changes",
                "cut",
                "risk_class",
                "scope",
                "safe_argument_summary",
                "requesting_trace_id",
                "setup",
                "app",
                "repeatable",
                "covers",
                "rule_eligible",
                "reviewer_reason",
                "question",
                "approve_verb",
                "questions",
                "memory_text",
                "folder",
                "x_post",
                "setting_change",
                "price",
                "payment",
                "app_only",
                "sandbox",
                "sandbox_keep",
                "policy_revision",
                "action_digest",
            )
            if k in view
        }
        if not include_summary:
            public.pop("summary", None)
        public["policy_revision"] = security.policy_revision
        return await respond(request, dto.ApprovalView, {**public, "nonce": nonce})

    @router.post("/approvals/{approval_id}/commands")
    async def approval_command(approval_id: str, request: Request) -> JSONResponse:
        return await command(approval_id, request, approval=True)

    @router.post("/conversations/{conversation_id}/subscriptions")
    async def subscribe(conversation_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="observation")
        snap = await call(service.snapshot, conversation_id)
        await call(add_media_sizes, conversation_id, snap["rows"])
        sub = security.subscribe(current, conversation_id, snap["server_epoch"])
        # The exact snapshot cut is signed. A later event remains in the suffix.
        cursor = security.cursor(sub, snap["cursor"])
        return await respond(
            request,
            dto.SubscriptionView,
            {
                "subscription_id": sub.id,
                "snapshot": {**snap, "cursor": cursor},
                "cursor": cursor,
            },
        )

    async def replay(sub: Any, cursor: str) -> dict:
        revision = security.decode_cursor(sub, cursor)
        result = await call(service.events_since, sub.conversation_id, revision)
        if result["server_epoch"] != sub.epoch or result["snapshot_required"]:
            snap = await call(service.snapshot, sub.conversation_id)
            await call(add_media_sizes, sub.conversation_id, snap["rows"])
            sub.epoch = snap["server_epoch"]
            sub.delivered = sub.acknowledged = 0
            cut = security.cursor(sub, snap["cursor"])
            return {
                "snapshot_required": True,
                "snapshot": {**snap, "cursor": cut},
                "events": [],
                "cursor": cut,
            }
        events = []
        encoded_bytes = 0
        delivered_revision = revision
        for item in result["events"]:
            event = Event.model_validate(
                {"topic": f"conversation.{sub.conversation_id}", **item}
            ).model_dump(mode="json")
            encoded = json.dumps(
                event, ensure_ascii=False, separators=(",", ":")
            ).encode()
            if len(encoded) > EVENT_LIMIT:
                raise ProtocolError("payload_too_large", 413)
            record = {
                "cursor": security.cursor(sub, event["projection_revision"]),
                "event": event,
            }
            size = len(
                json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()
            )
            if events and encoded_bytes + size > JSON_LIMIT - 4096:
                break
            events.append(record)
            encoded_bytes += size
            delivered_revision = event["projection_revision"]
        # Remaining retained events stay after this exact delivered cut. Polling
        # and SSE share this bound and never skip a suffix when paginating.
        return {
            "snapshot_required": False,
            "events": events,
            "cursor": security.cursor(sub, delivered_revision),
        }

    def _notices_after(after: int, epoch: str) -> int:
        # A new server numbers its notices from 1 again.
        from row_bot.application.app_notices import app_notices

        return after if epoch == app_notices.epoch and after >= 0 else 0

    @router.get("/events/poll")
    async def poll(
        request: Request,
        subscription_id: str,
        cursor: str,
        notices_after: int = 0,
        notices_epoch: str | None = None,
    ) -> JSONResponse:
        current = await session(request, lane="observation")
        sub = security.subscription(current, subscription_id)
        if sub.streaming:
            raise ProtocolError("subscription_in_use", 409)
        result = await replay(sub, cursor)
        await _context(request)
        if notices_epoch is not None:
            # Only a client that asks for notices (by sending its position,
            # empty at first) receives them.
            from row_bot.application.app_notices import app_notices

            result["notices"] = [
                notice.view()
                for notice in app_notices.since(
                    _notices_after(notices_after, notices_epoch)
                )
            ]
            result["notices_epoch"] = app_notices.epoch
        return await respond(request, dto.EventPage, result)

    @router.get("/notices")
    async def notices(request: Request, after: int = 0, epoch: str = "") -> JSONResponse:
        """Background notices and start-up warnings, for a client with no
        conversation stream open (Home, Settings) and for Monitor."""
        await session(request)
        from row_bot.application.app_notices import app_notices

        return await respond(
            request, dto.NoticePage, app_notices.page(_notices_after(after, epoch))
        )

    @router.put("/subscriptions/{subscription_id}/ack")
    async def acknowledge(subscription_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="acknowledgement")
        body = await _body(request, Acknowledgement, 4096)
        sub = security.subscription(current, subscription_id)
        security.acknowledge(sub, body.cursor)
        return await respond(request, dto.Acknowledged, {"acknowledged": True})

    @router.delete("/subscriptions/{subscription_id}")
    async def unsubscribe(subscription_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="observation")
        sub = security.subscription(current, subscription_id)
        security.unsubscribe(sub)
        return await respond(request, dto.Unsubscribed, {"unsubscribed": True})

    @router.get("/events")
    async def events(
        request: Request,
        subscription_id: str,
        cursor: str,
        notices_after: int = 0,
        notices_epoch: str | None = None,
        live: bool = False,
    ) -> StreamingResponse:
        """A conversation's events and the background notices; with ``live``, the app-wide revisions too.

        A browser allows six connections to one address, its windows counted together, so a window showing a
        conversation hears everything on this one and opens no ``/live`` beside it.
        """
        current = await session(request, lane="observation")
        sub = security.subscription(current, subscription_id)
        security.decode_cursor(sub, cursor)
        security.enter_stream(sub)
        from row_bot.application import live_updates
        from row_bot.application.app_notices import app_notices

        async def stream() -> Any:
            position = cursor
            live_sent: tuple[str, int] | None = None
            notice_position = (
                _notices_after(notices_after, notices_epoch)
                if notices_epoch is not None
                else None
            )
            heartbeat = started = checked = security.clock()
            # How it ended, for the log (#568): a dropped window left no trace before.
            ended = "the window went away, or Row-Bot is stopping"
            logger.info("Event stream opened (session %s)", current.id[:8])
            try:
                # Flush the accepted stream even when replay is empty; an idle
                # connection need not wait for the periodic heartbeat.
                yield ": connected\n\n"
                while sub.streaming and not await request.is_disconnected():
                    result = await replay(sub, position)
                    notices = (
                        app_notices.since(notice_position)
                        if notice_position is not None
                        else []
                    )
                    frame = live_updates.live_updates.frame() if live else None
                    if frame and live_sent == (frame["epoch"], frame["revision"]):
                        frame = None
                    # Access is checked before anything is sent, and every half second while nothing
                    # is: a revoked session's stream still ends well within a second, and an open page
                    # no longer reads the access store eight times a second (5.3.1).
                    if (
                        result["snapshot_required"]
                        or result["events"]
                        or notices
                        or frame
                        or security.clock() - checked >= 0.5
                    ):
                        security.session(
                            await _context(request), current.id, current.csrf
                        )
                        checked = security.clock()
                    if result["snapshot_required"]:
                        await _context(request)
                        # A snapshot may exceed one event's limit. Transfer the new
                        # atomic snapshot/cut through subscription JSON, never an
                        # oversized SSE event or a silently advanced client cursor.
                        yield (
                            "event: snapshot_required\ndata: "
                            + dto.StreamReset().model_dump_json()
                            + "\n\n"
                        )
                        ended = "the window needs a fresh snapshot"
                        return
                    else:
                        for item in result["events"]:
                            await _context(request)
                            yield (
                                f"id: {item['cursor']}\nevent: domain\ndata: "
                                + json.dumps(item["event"], separators=(",", ":"))
                                + "\n\n"
                            )
                    # Background notices ride the same stream as their own
                    # frames; they never move the conversation cursor.
                    for notice in notices:
                        notice_frame = dto.NoticeFrame(
                            notices_epoch=app_notices.epoch, notice=notice.view()
                        )
                        yield "event: notice\ndata: " + notice_frame.model_dump_json() + "\n\n"
                        notice_position = notice.id
                    if frame:
                        yield _live_event(frame if live_sent else _with_baseline(frame, current))
                        live_sent = (frame["epoch"], frame["revision"])
                    position = result["cursor"]
                    if security.clock() - heartbeat >= 15:
                        yield ": heartbeat\n\n"
                        heartbeat = security.clock()
                    await asyncio.sleep(0.25)
                if not sub.streaming:
                    ended = RELEASED
            except ProtocolError as error:
                ended = f"refused ({error.code})"
                return
            except Exception as error:
                # The error's kind only, never its words (S10): "went away" no longer hides a failure.
                ended = f"failed ({type(error).__name__})"
                raise
            finally:
                if sub.released:
                    # A window that follows something new releases its stream at the
                    # same moment it drops the request: not a lost window (S10).
                    ended = RELEASED
                security.leave_stream(sub)
                logger.info("Event stream ended after %.0f s: %s (session %s)",
                            security.clock() - started, ended, current.id[:8])

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers=HEADERS
        )

    # App-wide live updates (B407): which background state changed, as topic
    # names and revisions only; clients read the state itself through the
    # APIs above. One stream per window showing no conversation (a conversation's
    # own stream carries them), a long poll where a proxy holds the stream back.
    # Bursts within a tick reach a client as one frame.
    def _live_event(frame: dict) -> str:
        return "event: live\ndata: " + dto.LiveFrame.model_validate(frame).model_dump_json(exclude_unset=True) + "\n\n"

    def _with_baseline(frame: dict, current: Any) -> dict:
        """A window's first frame, with where things stood as it signed in (same server process only)."""
        baseline = current.live_baseline
        if not baseline or baseline["epoch"] != frame["epoch"]:
            return frame
        return {**frame, "baseline": {"revision": baseline["revision"], "topics": baseline["topics"]}}

    @router.get("/live")
    async def live(request: Request, baseline: bool = False) -> StreamingResponse:
        current = await session(request, lane="observation")
        security.enter_live(current)
        from row_bot.application import live_updates

        async def stream() -> Any:
            sent: tuple[str, int] | None = None
            heartbeat = started = security.clock()
            ended = "the window went away, or Row-Bot is stopping"
            logger.info("Live stream opened (session %s)", current.id[:8])
            try:
                yield ": connected\n\n"
                while not await request.is_disconnected():
                    # Topic names and numbers only: a check under a second old serves (P9).
                    security.session(await _context(request, reuse=True), current.id, current.csrf)
                    frame = live_updates.live_updates.frame()
                    if sent != (frame["epoch"], frame["revision"]):
                        if baseline and sent is None:
                            frame = _with_baseline(frame, current)
                        sent = (frame["epoch"], frame["revision"])
                        yield _live_event(frame)
                        heartbeat = security.clock()
                    elif security.clock() - heartbeat >= 15:
                        yield ": heartbeat\n\n"
                        heartbeat = security.clock()
                    await asyncio.sleep(0.25)
            except ProtocolError as error:
                ended = f"refused ({error.code})"
                return
            except Exception as error:
                ended = f"failed ({type(error).__name__})"
                raise
            finally:
                security.leave_live(current)
                logger.info("Live stream ended after %.0f s: %s (session %s)",
                            security.clock() - started, ended, current.id[:8])

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers=HEADERS
        )

    @router.get("/live/poll")
    async def live_poll(request: Request, after: int = 0, epoch: str = "", baseline: bool = False) -> JSONResponse:
        current = await session(request, lane="observation")
        if after < 0 or len(epoch) > 128:
            raise ProtocolError("invalid_command", 422)
        security.enter_live(current)
        from row_bot.application import live_updates

        try:
            # Answer as soon as anything moved on since the client's revision
            # (at once for another server process), or after 25 s regardless.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 25
            while True:
                frame = live_updates.live_updates.frame()
                if (frame["epoch"] != epoch or frame["revision"] > after or loop.time() >= deadline
                        or await request.is_disconnected()):
                    break
                await asyncio.sleep(0.25)
            security.session(await _context(request), current.id, current.csrf)
        finally:
            security.leave_live(current)
        return await respond(request, dto.LiveFrame, _with_baseline(frame, current) if baseline else frame)

    @router.get("/choices")
    async def model_choices(request: Request) -> JSONResponse:
        await session(request)
        return await respond(request, dto.Choices, await call(choices))

    @router.get("/resources/{reference}")
    async def resource(reference: str, request: Request) -> JSONResponse:
        await session(request)
        from row_bot.conversation_resources import list_bindings, describe

        try:
            conversation_id, binding_id = reference.rsplit(":", 1)
        except ValueError:
            raise ProtocolError("not_found", 404) from None
        snapshot = await call(list_bindings, conversation_id)
        binding = next(
            (item for item in snapshot.bindings if item.binding_id == binding_id), None
        )
        if binding is None:
            raise ProtocolError("not_found", 404)
        descriptor = await call(describe, binding)
        return await respond(
            request,
            dto.ResourceView,
            {
                "resource_ref": reference,
                "conversation_revision": snapshot.revision,
                **asdict(descriptor),
            },
        )

    @router.post("/uploads")
    async def upload(request: Request, conversation_id: str, name: str) -> JSONResponse:
        current = await session(request, lane="mutation")
        from row_bot.application.attachments import UPLOAD_CHUNK_BYTES
        import hashlib

        try:
            key = str(UUID(request.headers.get("idempotency-key", "")))
            command_id = str(UUID(request.headers.get("x-command-id", "")))
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        await call(service.get_conversation, conversation_id)
        # The convenience atomic upload is one chunk. Larger files use the
        # resumable session surface, with the same bounded transfer admission.
        uploads.enter_transfer(current.id)
        try:
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > UPLOAD_CHUNK_BYTES:
                    raise ProtocolError("payload_too_large", 413)
                await _context(request)
                data.extend(chunk)
        finally:
            uploads.leave_chunk(current.id)
        digest = hashlib.sha256(data).hexdigest()
        expected = request.headers.get("x-content-sha256")
        if expected is not None and expected != digest:
            raise ProtocolError("invalid_command", 422)
        await _context(request)
        result = await call(
            service.register_attachment,
            owner_id=security.instance_id,
            idempotency_key=key,
            command_id=command_id,
            client_session_id=current.id,
            conversation_id=conversation_id,
            name=name,
            data=bytes(data),
            mime_type=request.headers.get("content-type", "application/octet-stream"),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.AttachmentView, result)

    @router.post("/uploads/sessions")
    async def begin_upload(request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.UploadRequest, 4096)
        return await respond(
            request,
            dto.UploadView,
            await call(uploads.create, current.id, **body.model_dump(mode="json")),
        )

    @router.get("/uploads/{upload_id}")
    async def upload_status(upload_id: str, request: Request) -> JSONResponse:
        current = await session(request)
        return await respond(
            request, dto.UploadView, await call(uploads.status, current.id, upload_id)
        )

    @router.put("/uploads/{upload_id}/chunks")
    async def upload_chunk(
        upload_id: str, request: Request, offset: int
    ) -> JSONResponse:
        # Chunk flow has its own four-request admission bound; token rate limits
        # would otherwise prevent completion of a legitimate 25-chunk file.
        current = security.session(
            await _context(request),
            request.headers.get("x-client-session", ""),
            request.headers.get("x-csrf-token", ""),
        )
        from row_bot.application.attachments import UPLOAD_CHUNK_BYTES

        await call(uploads.enter_chunk, current.id, upload_id)
        try:
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > UPLOAD_CHUNK_BYTES:
                    raise ProtocolError("payload_too_large", 413)
                security.session(await _context(request), current.id, current.csrf)
                data.extend(chunk)
            return await respond(
                request,
                dto.UploadView,
                await call(uploads.write, current.id, upload_id, offset, bytes(data)),
            )
        finally:
            uploads.leave_chunk(current.id)

    @router.post("/uploads/{upload_id}/complete")
    async def complete_upload(upload_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="mutation")
        body = await _body(request, dto.UploadCompletion, 4096)
        try:
            key = str(UUID(request.headers.get("idempotency-key", "")))
        except ValueError:
            raise ProtocolError("invalid_command", 422) from None
        validate = dispatch_validation(request, current)

        def commit(**kwargs: Any) -> dict:
            return service.register_attachment(
                owner_id=security.instance_id,
                idempotency_key=key,
                command_id=str(body.command_id),
                client_session_id=current.id,
                validate=validate,
                **kwargs,
            )

        result = await call(uploads.complete, current.id, upload_id, commit)
        return await respond(request, dto.AttachmentView, result)

    @router.delete("/uploads/{upload_id}")
    async def cancel_upload(upload_id: str, request: Request) -> JSONResponse:
        current = await session(request, lane="control")
        await call(uploads.cancel, current.id, upload_id)
        return await respond(request, dto.UploadCancelled, {"cancelled": True})

    @router.get("/attachments/{reference}/metadata")
    async def attachment_metadata(reference: str, request: Request) -> JSONResponse:
        await session(request)
        from row_bot.application.attachments import inspect_attachment

        return await respond(
            request,
            dto.AttachmentView,
            await call(inspect_attachment, reference),
        )

    @router.get("/attachments/{reference}/thumbnail")
    async def attachment_thumbnail(reference: str, request: Request) -> Response:
        """A small picture of an image attachment, for the composer's tiles (B232)."""
        current = await session(request, lane="media")
        from row_bot.application.attachments import attachment_thumbnail as thumbnail

        data, tag = await call(thumbnail, reference)
        return await picture(request, current, data, "image/png", tag)

    async def picture(request: Request, current: Any, data: Any, media_type: str, tag: str) -> Response:
        """A copy of a picture, or the stored file itself where that is what a chat shows."""
        security.session(await _context(request), current.id, current.csrf)
        # This person's browser keeps the picture for a day (no shared cache does), and no longer uses it once
        # their sign-in changes; then it asks whether it is still the same.
        headers = {
            "Cache-Control": "private, max-age=86400",
            "ETag": f'"{tag}"',
            "Vary": "Cookie",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        }
        if request.headers.get("if-none-match") == f'"{tag}"':
            return Response(status_code=304, headers=headers)
        if isinstance(data, bytes):
            return Response(data, media_type=media_type, headers=headers)
        from row_bot.api.v1.file_stream import send_file

        return await send_file(request, data, check=still(request, current), media_type=media_type, headers=headers)

    @router.get("/attachments/{reference}/display")
    async def attachment_display(reference: str, request: Request) -> Response:
        """A picture attachment at the size a chat shows it; the original has its own address, below."""
        current = await session(request, lane="media")
        from row_bot.application.attachments import attachment_display as display

        return await picture(request, current, *await call(display, reference))

    @router.post("/saves")
    async def save_offer(request: Request) -> JSONResponse:
        """One file to save, the one way every Download and Export button saves (5.3.3): its reference
        then goes to the desktop app's Save dialog, a browser download, or Exports while reconnecting."""
        current = await session(request, lane="mutation")
        body = await _body(request, dto.SaveOfferRequest, 16 * 1024 * 1024)
        source = body.source
        validate = dispatch_validation(request, current)
        if source.kind == "page":
            name, html = await _page_call(_standalone, _page_id(source.page_id), source.theme.model_dump())
            data = html.encode("utf-8")
        elif source.kind == "delivery":
            from row_bot.file_deliveries import DeliveryError, read_file

            identifier, number = _delivery(source.delivery_id, str(source.index))
            try:
                name, data = await call(read_file, identifier, number)
            except DeliveryError as exc:
                raise _delivery_failure(exc) from None
        elif source.kind == "design_export":
            identity, check = await local_export(source.conversation_id, source.binding_id, source.export_id, request)
            from row_bot.designer.client_exports import read_export_payload

            descriptor, data = await call(
                read_export_payload, identity, source.export_id, binding_id=source.binding_id, validate=check)
            # Closed metadata and current access are checked again before the bytes are offered.
            dto.ArtifactExport.model_validate_json(json.dumps(asdict(descriptor)))
            await call(check)
            name = descriptor.filename
        elif source.kind == "workflow_webhook":
            from row_bot.application.task_settings_controls import TaskSettingsError, export_webhook_configuration

            try:
                data = await call(export_webhook_configuration, source.task_id,
                                  expected_revision=source.revision, validate=validate)
            except TaskSettingsError as exc:
                raise ProtocolError(exc.code, _STATUS.get(exc.code, 422)) from exc
            name = "workflow-webhook.json"
        elif source.kind == "memory_export":
            from row_bot.application.memory_export import MemoryExportError, build_memory_export

            try:
                exported = await call(build_memory_export, scope=source.scope, validate=validate)
            except MemoryExportError as exc:
                raise ProtocolError(exc.code, _STATUS.get(exc.code, 503)) from exc
            name, data = exported.file_name, exported.data
        else:
            try:
                data = base64.b64decode(source.content_base64, validate=True)
            except (ValueError, binascii.Error):
                raise ProtocolError("invalid_command", 422) from None
            name = source.name
        from row_bot.application import save_offers

        await call(validate)
        result = await call(save_offers.offer, current.id, save_offers.plain_name(name), data)
        return await respond(request, dto.SaveOffer, result)

    def still(request: Request, current: Any) -> Callable[[], Any]:
        """Whether the reader of a file being sent may still read it: their sign-in is looked up again once the
        last look is a second old, however many pieces left meanwhile."""

        async def check() -> None:
            security.session(await _context(request, reuse=True), current.id, current.csrf)

        return check

    def _saveable(reference: str, session_id: str) -> tuple[dict, Any, str]:
        """A conversation's file, or a file offered to this session to save (``save:…``): its name and type, what
        reads it, and its content's tag when parts of it can be asked for."""
        from row_bot.api.v1.file_stream import Held
        from row_bot.application import save_offers
        from row_bot.application.attachments import stored_file
        from row_bot.tools import x_posting

        if save_offers.is_offer(reference):
            metadata, data = save_offers.take(reference, session_id)
            return metadata, Held(data), ""
        if x_posting.is_post_file(reference):  # A waiting X post's file, to check before it goes.
            metadata, data = x_posting.read_post_file(reference)
            return metadata, Held(data), ""
        file = stored_file(reference)
        return file.metadata, file, file.tag

    @router.get("/attachments/{reference}")
    async def attachment(reference: str, request: Request) -> Response:
        current = await session(request, lane="media")
        from row_bot.api.v1.file_stream import send_file
        from urllib.parse import quote

        metadata, source, tag = await call(_saveable, reference, current.id)
        return await send_file(
            request,
            source,
            check=still(request, current),
            tag=tag,
            media_type=metadata["mime_type"],
            headers={
                **HEADERS,
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(metadata["name"], safe=""),
            },
        )

    @router.post("/attachments/{reference}/save")
    async def attachment_save(reference: str, request: Request) -> JSONResponse:
        """Save a conversation's file, or one offered to save, into Exports when the desktop
        window cannot show its Save dialog (B238)."""
        current = await session(request, lane="mutation")
        from row_bot.api.v1.file_stream import PIECE_BYTES
        from row_bot.application.export_folder import save_export

        metadata, source, _tag = await call(_saveable, reference, current.id)
        result = await call(
            save_export,
            metadata["name"],
            (source.read(at, PIECE_BYTES) for at in range(0, source.size, PIECE_BYTES)),
            validate=dispatch_validation(request, current),
        )
        return await respond(request, dto.ExportSaved, result)

    @router.post("/attachments/{reference}/frame")
    async def attachment_frame(reference: str, request: Request) -> JSONResponse:
        """An attachment's own address for a PDF's frame or a video or sound player (``?as=webm``: the video's
        WebM copy). A blob: frame inherits the client page's frame-ancestors 'none', which Safari applies, so a
        PDF is framed from this instead; a player reads only the parts it plays from it."""
        webm = request.query_params.get("as") == "webm"
        await session(request, lane="media")
        context = await _context(request)
        from row_bot.application import attachment_frames

        try:
            frame_url = await call(attachment_frames.issue, reference, (context.device_id, context.session_id),
                                   webm=webm)
        except attachment_frames.FrameError as error:
            raise ProtocolError(error.code, error.status) from None
        return await respond(request, dto.AttachmentFrame, {"frame_url": frame_url})

    @router.get("/attachment-frames/{token}")
    async def attachment_frame_document(token: str, request: Request) -> Response:
        """The PDF, video or sound, for a frame or player on Row-Bot's own pages only: neither sends the session's
        headers, so the address itself (a secret for this signed-in device's browser) is the proof."""
        context = await _context(request)
        from row_bot.api.v1.file_stream import PLAYED_BYTES, send_file
        from row_bot.application import attachment_frames

        try:
            file = await call(attachment_frames.read, token, (context.device_id, context.session_id))
        except attachment_frames.FrameError as error:
            raise ProtocolError(error.code, error.status) from None
        media = attachment_frames.is_media(file)
        headers = dict(attachment_frames.MEDIA_HEADERS if media else attachment_frames.FRAME_HEADERS)
        # The player's Download link: the browser's own download, under the name the link gives it.
        save = media and "save" in request.query_params
        if save:
            headers["Content-Disposition"] = "attachment"
        # A PDF is sent whole: its viewer would come back for parts after the address has expired.
        return await send_file(
            request,
            file,
            check=lambda: _context(request, reuse=True),
            tag=file.tag if media else "",
            rest=0 if save else PLAYED_BYTES,
            media_type=file.metadata["mime_type"],
            headers=headers,
        )

    @router.post("/exports/reveal")
    async def export_reveal(request: Request) -> JSONResponse:
        await session(request, lane="mutation")
        # Show in folder opens the file manager on this computer's screen.
        require_this_computer(await _context(request))
        body = await _body(request, dto.ExportRevealRequest)
        from row_bot.application.export_folder import reveal_export

        result = await call(reveal_export, body.file_name)
        return await respond(request, dto.ArtifactExportRevealResult, result)

    return router


def install_client_platform(
    app: FastAPI,
    service: Any,
    *,
    instance_id: str,
    security: ClientSecurity | None = None,
    choices: Callable[[], dict] = cached_choices,
    folder_selections: Any = None,
) -> ClientSecurity:
    security = security or ClientSecurity(instance_id, policy=current_policy_snapshot)
    app.include_router(
        create_router(
            service, security, choices=choices, folder_selections=folder_selections
        )
    )

    return security


def create_client_platform_app(
    service: Any,
    *,
    access_config: Any = None,
    session_authenticator: Any = None,
    instance_id: str | None = None,
    security: ClientSecurity | None = None,
    choices: Callable[[], dict] = cached_choices,
    folder_selections: Any = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> Any:
        lifecycle = None
        if hasattr(service, "registry"):
            from row_bot.application.lifecycle import ApplicationLifecycle

            lifecycle = ApplicationLifecycle(
                registry=service.registry,
                close_voice=getattr(service, "close_voice", lambda: True),
                close_settings=getattr(service, "close_settings", lambda: True),
            )
            await lifecycle.startup()
        try:
            yield
        finally:
            if lifecycle is not None:
                await lifecycle.shutdown()

    app = FastAPI(
        title="Row-Bot client protocol", version=PROTOCOL_VERSION, lifespan=lifespan
    )
    install_client_platform(
        app,
        service,
        instance_id=instance_id or service.instance_id,
        security=security,
        choices=choices,
        folder_selections=folder_selections,
    )
    app.add_middleware(
        AccessMiddleware,
        config=access_config,
        session_authenticator=session_authenticator,
    )
    return app
