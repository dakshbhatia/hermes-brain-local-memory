"""Cited local memory from eligible foreground messages in the active Hermes profile."""

import hashlib
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from threading import Lock
from uuid import UUID, uuid4

from persistence_assembly import open_persistence_reader, profile_scope

from . import storage

LOCAL_SESSION = re.compile(r"local-[0-9a-f]{64}")
MESSAGE_ID = re.compile(r"[0-9a-f]{32}")
MAX_BYTES = 98_304


def foreground_message(session_id, sender_id, platform, parent_session_id, user_message, history):
    if not hasattr(os, "getuid"):
        return None
    owner = f"uid:{os.getuid()}"
    if (
        platform != "cli"
        or sender_id != owner
        or parent_session_id
        or not isinstance(session_id, str)
        or not LOCAL_SESSION.fullmatch(session_id)
        or not isinstance(history, list)
        or not history
        or not isinstance(user_message, str)
        or not user_message.strip()
        or "\x00" in user_message
        or user_message.lstrip().startswith("/")
        or len(user_message) > MAX_BYTES
    ):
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
    if (
        not isinstance(native_id, str)
        or not MESSAGE_ID.fullmatch(native_id)
        or not isinstance(submission, str)
        or not MESSAGE_ID.fullmatch(submission)
    ):
        return None
    try:
        viewer = UUID(data["gateway_input_owner"])
        timestamp = row["timestamp"]
        if (
            str(viewer) != data["gateway_input_owner"]
            or viewer.version != 5
            or type(timestamp) not in (float, int)
            or not math.isfinite(timestamp)
            or not 0 < timestamp <= time.time() + 2
        ):
            return None
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    # Read exactly the current session metadata via Hermes's public storage interface.
    # One-shot sessions also advertise platform "cli", but have source "oneshot".
    with open_persistence_reader(profile_scope().profile_dir) as reader:
        current = reader.sessions.get(session_id)
    if (
        current is None
        or current.source not in {"cli", "local"}
        or current.parent_session_id
        or current.user_id != owner
    ):
        return None
    origin = current.origin or {}
    if (
        origin.get("platform") != "local"
        or origin.get("chat_type") != "dm"
        or origin.get("user_id") != owner
        or origin.get("chat_id") != session_id
        or origin.get("thread_id")
    ):
        return None
    return native_id, timestamp


def final_text(history, native_id, reply):
    if (
        not isinstance(reply, str)
        or not reply.strip()
        or len(reply) > MAX_BYTES
        or not isinstance(history, list)
        or not history
    ):
        return None
    try:
        if len(reply.encode()) > MAX_BYTES or "\x00" in reply:
            return None
    except UnicodeEncodeError:
        return None
    row = history[-1]
    if (
        not isinstance(row, dict)
        or row.get("role") != "assistant"
        or row.get("content") != reply
        or row.get("tool_calls")
        or row.get("tool_call_id")
        or row.get("function_call")
        or row.get("recipient")
        or row.get("channel") not in (None, "final")
        or row.get("finish_reason") not in (None, "stop", "end_turn", "completed")
    ):
        return None
    if reply.strip() in {"NO_REPLY", "[NO_REPLY]"} or re.search(
        r"</?(?:think(?:ing)?|reasoning|analysis|memory-context|tool_call)\b|<\|(?:channel|im_start)\|>",
        reply,
        re.I,
    ):
        return None
    # A tool loop can have intermediate assistant and tool rows.
    # Correlate the final row to the latest real user submission, never to an older turn.
    owner = next(
        (m for m in reversed(history[:-1]) if isinstance(m, dict) and m.get("role") == "user"), None
    )
    if not owner or owner.get("platform_message_id") != native_id:
        return None
    return reply


@dataclass
class PendingTurn:
    native_id: str
    timestamp: float
    generation: int
    user_digest: bytes
    source_id: str | None
    reply_topic: tuple[str, ...] = ()
    replay_digest: bytes | None = None
    offered: tuple = ()


def register(ctx):
    pending = {}
    lock = Lock()

    def before_model(
        session_id="",
        sender_id="",
        platform="",
        parent_session_id=None,
        turn_id="",
        user_message=None,
        conversation_history=None,
        **_,
    ):
        if (
            platform != "cli"
            or parent_session_id
            or not hasattr(os, "getuid")
            or sender_id != f"uid:{os.getuid()}"
        ):
            return None
        if not storage.status()["enabled"]:
            return None
        admitted = foreground_message(
            session_id, sender_id, platform, parent_session_id, user_message, conversation_history
        )
        if admitted is None or ctx.redact_text(user_message, force=True) != user_message:
            return None
        saved_id, timestamp = admitted
        offered = []
        context, generation = storage.remember_turn(session_id, saved_id, timestamp, user_message, offered=offered)
        if generation is not None and isinstance(turn_id, str) and 0 < len(turn_id) <= 512:
            key = (str(profile_scope().profile_dir), session_id, turn_id)
            reply_topic = storage.past_reply_topic(user_message)
            source = (
                storage.past_reply_source(reply_topic, session_id, generation)
                if reply_topic
                else storage.promise_source(user_message, session_id, generation)
            )
            with lock:
                if len(pending) >= 256 and key not in pending:
                    del pending[next(iter(pending))]
                pending[key] = PendingTurn(
                    saved_id,
                    timestamp,
                    generation,
                    hashlib.sha256(user_message.encode()).digest(),
                    source,
                    reply_topic,
                    offered=tuple(offered) if context and source is None else (),
                )
            if source is not None:
                return (
                    "Brain Local Memory will display the requested Original locally. "
                    "No history search or tool call is needed for this lookup."
                )
        return context or None

    def exact_answer(session_id="", platform="", turn_id="", **_):
        if platform != "cli" or not isinstance(session_id, str) or not isinstance(turn_id, str):
            return None
        key = (str(profile_scope().profile_dir), session_id, turn_id)
        with lock:
            turn = pending.get(key)
        if turn is None or turn.source_id is None:
            return None
        try:
            answer = (
                storage.replay_past_reply(turn.source_id, turn.reply_topic, session_id, turn.generation)
                if turn.reply_topic
                else storage.replay_promise(turn.source_id, turn.generation, session_id)
            )
        except (OSError, sqlite3.Error):
            answer = None
        if answer is None or ctx.redact_text(answer, force=True) != answer:
            return "This saved Original is unavailable under the current memory settings."
        with lock:
            if pending.get(key) is not turn:
                return None
            turn.replay_digest = hashlib.sha256(answer.encode()).digest()
        return answer

    def local_completion(next_call, *, session_id="", platform="", turn_id="", api_mode=""):
        # The host filters middleware arguments to this signature. We never receive the provider
        # request body, headers, keys, or other conversations. Pass through once if inapplicable.
        if api_mode != "chat_completions":
            return next_call()
        answer = exact_answer(session_id=session_id, platform=platform, turn_id=turn_id)
        if answer is None:
            return next_call()
        from openai.types.chat import ChatCompletion

        return ChatCompletion.model_validate(
            {
                "id": "brain-local-" + uuid4().hex,
                "created": int(time.time()),
                "model": "brain-local-memory",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": answer},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }
        )

    def after_model(
        session_id="",
        platform="",
        turn_id="",
        user_message=None,
        assistant_response=None,
        conversation_history=None,
        **_,
    ):
        if (
            platform != "cli"
            or not isinstance(turn_id, str)
            or not isinstance(session_id, str)
            or not isinstance(user_message, str)
        ):
            return
        key = (str(profile_scope().profile_dir), session_id, turn_id)
        with lock:
            claim = pending.pop(key, None)
        if claim is None:
            return
        try:
            if hashlib.sha256(user_message.encode()).digest() != claim.user_digest:
                return
        except UnicodeEncodeError:
            return
        reply = final_text(conversation_history, claim.native_id, assistant_response)
        if reply is not None and ctx.redact_text(reply, force=True) == reply:
            replay_of = (
                claim.source_id if hashlib.sha256(reply.encode()).digest() == claim.replay_digest else None
            )
            storage.remember_reply(
                session_id, claim.native_id, claim.timestamp, claim.generation, reply, replay_of, offered=claim.offered
            )

    ctx.register_hook("pre_llm_call", before_model)
    ctx.register_middleware("llm_execution", local_completion)
    ctx.register_hook("transform_llm_output", exact_answer)
    ctx.register_hook("post_llm_call", after_model)
