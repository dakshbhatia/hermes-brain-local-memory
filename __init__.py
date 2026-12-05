"""Cited local memory from eligible foreground messages in the active Hermes profile."""
import math
import os
import re
import time
from uuid import UUID

from persistence_assembly import open_persistence_reader, profile_scope

from . import storage

LOCAL_SESSION = re.compile(r"local-[0-9a-f]{64}")
MESSAGE_ID = re.compile(r"[0-9a-f]{32}")
MAX_BYTES = 98_304


def foreground_message(session_id, sender_id, platform, parent_session_id, user_message, history):
    if not hasattr(os, "getuid"):
        return None
    owner = f"uid:{os.getuid()}"
    if (platform != "cli" or sender_id != owner or parent_session_id or not isinstance(session_id, str)
            or not LOCAL_SESSION.fullmatch(session_id) or not isinstance(history, list) or not history
            or not isinstance(user_message, str) or not user_message.strip() or "\x00" in user_message
            or user_message.lstrip().startswith("/") or len(user_message) > MAX_BYTES):
        return None
    try:
        if len(user_message.encode()) > MAX_BYTES:
            return None
    except UnicodeEncodeError:
        return None
    row = history[-1]
    if not isinstance(row, dict) or row.get("role") != "user" or row.get("content") != user_message:
        return None
    data = row.get("display_metadata")
    # Accepted direct submissions carry two distinct host-minted IDs and a viewer owner UUID.
    # System notices, attachments and worker deliveries carry different metadata or content.
    if not isinstance(data, dict) or set(data) != {"gateway_input_owner", "submission_id"}:
        return None
    native_id, submission = row.get("platform_message_id"), data.get("submission_id")
    if (not isinstance(native_id, str) or not MESSAGE_ID.fullmatch(native_id)
            or not isinstance(submission, str) or not MESSAGE_ID.fullmatch(submission)):
        return None
    try:
        viewer = UUID(data["gateway_input_owner"])
        timestamp = row["timestamp"]
        if (str(viewer) != data["gateway_input_owner"] or viewer.version != 5
                or type(timestamp) not in (float, int) or not math.isfinite(timestamp)
                or not 0 < timestamp <= time.time() + 2):
            return None
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    # Read exactly the current session metadata via Hermes's public storage interface.
    # One-shot sessions also advertise platform "cli", but have source "oneshot".
    with open_persistence_reader(profile_scope().profile_dir) as reader:
        current = reader.sessions.get(session_id)
    if current is None or current.source not in {"cli", "local"} or current.parent_session_id or current.user_id != owner:
        return None
    origin = current.origin or {}
    if (origin.get("platform") != "local" or origin.get("chat_type") != "dm"
            or origin.get("user_id") != owner or origin.get("chat_id") != session_id or origin.get("thread_id")):
        return None
    return native_id, timestamp


def register(ctx):
    def before_model(session_id="", sender_id="", platform="", parent_session_id=None,
                     user_message=None, conversation_history=None, **_):
        if platform != "cli" or parent_session_id or not hasattr(os, "getuid") or sender_id != f"uid:{os.getuid()}":
            return None
        if not storage.status()["enabled"]:
            return None
        admitted = foreground_message(session_id, sender_id, platform, parent_session_id,
                                      user_message, conversation_history)
        if admitted is None or ctx.redact_text(user_message, force=True) != user_message:
            return None
        saved_id, timestamp = admitted
        return storage.remember(session_id, saved_id, timestamp, user_message) or None
    ctx.register_hook("pre_llm_call", before_model)
