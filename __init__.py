"""Cited local memory from eligible foreground messages in the active Hermes profile."""

import hashlib
import logging
import math
import os
import re
import time
from dataclasses import dataclass
from threading import Lock
from uuid import UUID

from persistence_assembly import open_persistence_reader, profile_scope

from . import storage, usage
from .routes import dispatch_route

LOCAL_SESSION = re.compile(r"local-[0-9a-f]{64}")
MESSAGE_ID = re.compile(r"[0-9a-f]{32}")
MAX_BYTES = 98_304
# How the texts begin that Hermes writes itself and stores like a typed message, with its file and line in
# 1.1.1. The words are the same in 0.23.6, 1.0.8 and on main of December 26, 2026, where they exist.
# A person can type a bracket too, so every entry is a whole opening.
HERMES_OPENINGS = re.compile("|".join((
    r"\[Continuing toward your standing goal\]",  # /goal: hermes_cli/goals/manager.py:77 (0.23.6: hermes_cli/goals.py:61)
    r"\[Continuing toward your standing goal — a quality gate failed\]",  # /goal: hermes_cli/goals/manager.py:127
    r"\[Checking the blocker on your paused goal\]",  # /goal: hermes_cli/goals/manager.py:117, since 1.0.8
    # /goal with the text of the message before it: hermes_cli/goals/manager.py:1072 (0.23.6: hermes_cli/goals.py:965)
    r"\[Goal set\] Continue with the goal you were just given",
    r"\[Continuing toward this kanban task — judge says it is not done yet\]",  # hermes_cli/goals/kanban_loop.py:15
    r"\[The work looks complete, but the task is still open\]",  # hermes_cli/goals/kanban_loop.py:28
    r"\[/loop wakeup #",  # /loop: hermes_cli/loops.py:49
    r"\[Heartbeat — recurring instruction, fires every ",  # /heartbeat: hermes_cli/heartbeat.py:24
    r"\[/plan — plan mode\]",  # /plan: agent/plan_prompt.py:71
    r"\[/learn\] The user wants you to learn a reusable skill from ",  # /learn: agent/learn_prompt.py:157
    r"\[/init\] The user wants you to (?:generate an|UPDATE the existing) AGENTS\.md",  # /init: hermes_cli/init_command.py:36
    r"Set up the '[^\n]*' automation for me \(automation blueprint '",  # /blueprint: hermes_cli/blueprint_cmd.py:118
    r'\[IMPORTANT: The user has invoked the "',  # a skill's own command: agent/skill_commands.py:379 and 972
    r"\[System note: ",  # /browser: hermes_cli/cli_commands_mixin.py:314 and 337; resumed work: gateway/run.py:1067
    r"\[Internal notification, not user input\]",  # several waiting rows in one: gateway/session_queue_batch.py:122
    r"\[User message\]",  # the same line, in front of the typed part, since 1.0.8
)))
# Under the typed words Hermes writes the content of a file named with @file: and its own warnings, each below
# one of these whole lines: agent/context_references.py:359 and 362.
HERMES_ATTACHED = re.compile(r"(?:\A|\n\n)--- (?:Context Warnings|Attached Context) ---\n")
# When the typed text begins with the path of a file, Hermes writes this line in front of the other words. The path
# is always a full one: hermes_cli/cli_tui_runtime_mixin.py:163.
HERMES_FILE = re.compile(r"\A\[User attached file: /[^\n]*\](?:\n|\Z)")
# After /model Hermes writes this line and an empty line in front of the next message, only in the chat history:
# hermes_cli/cli_model_switch_mixin.py:178 and hermes_cli/cli_chat_turn_mixin.py:553.
HERMES_MODEL_NOTE = re.compile(
    r"\[Note: model was just switched from [^\n]*\. Adjust your self-identification accordingly\.\]\n\n"
)
# Hermes adds these to a typed message; none of them changes what the person wrote.
KNOWN_MARKS = {"presentation", "submission_ids", "title_preview", "reply_to", "reply_expected"}
# Reloaded copies of this plugin share one warning per process.
_METADATA_WARNING = vars(logging.getLogger("brain.hermes")).setdefault("_local_metadata_warning", Lock())


def typed_words(text):
    return HERMES_FILE.sub("", HERMES_ATTACHED.split(text, maxsplit=1)[0])


def same_message(content, typed):
    """Whether this row of the chat history holds exactly the typed message, or it behind the note about /model."""
    if content == typed:
        return True
    note = HERMES_MODEL_NOTE.match(content) if isinstance(content, str) else None
    return note is not None and content[note.end():] == typed


def known_form(row, data):
    """Whether Hermes marked this typed message in the way this version knows."""
    submission, timestamp = data.get("submission_id"), row.get("timestamp")
    # Hermes joins messages that waited together into one row, under the ID of the first and a list of all.
    joined = data.get("submission_ids", [submission])
    if (
        set(data) - KNOWN_MARKS != {"gateway_input_owner", "submission_id"}
        or data.get("presentation", "user") != "user"
        or not isinstance(joined, list)
        or joined[:1] != [submission]
        or not all(isinstance(x, str) and MESSAGE_ID.fullmatch(x) for x in (row.get("platform_message_id"), *joined))
        or type(timestamp) not in (float, int)
        or not math.isfinite(timestamp)
        or not 0 < timestamp <= time.time() + 2
    ):
        return False
    try:
        viewer = UUID(data["gateway_input_owner"])
    except (ValueError, TypeError, AttributeError):
        return False
    return str(viewer) == data["gateway_input_owner"] and viewer.version == 5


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
        or not typed_words(user_message).strip()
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
    if not isinstance(row, dict) or row.get("role") != "user" or not same_message(row.get("content"), user_message):
        return None
    data = row.get("display_metadata")
    # Accepted direct submissions carry two distinct host-minted IDs and a viewer owner UUID.
    # System notices, attachments and worker deliveries carry different metadata or content.
    if row.get("display_kind") or not isinstance(data, dict) or data.get("presentation") == "notice":
        return None
    # What Hermes writes itself is never the person's own words, also not as one part of a joined row.
    parts = user_message.split("\n\n") if "submission_ids" in data else [user_message]
    if any(HERMES_OPENINGS.match(part) for part in parts):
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
    if not known_form(row, data):
        if _METADATA_WARNING.acquire(blocking=False):
            logging.getLogger(__name__).warning(
                "Brain saved nothing: this version of Hermes marks messages in a way that Brain "
                "does not know yet. Update the Brain plugin."
            )
        return None
    return row["platform_message_id"], row["timestamp"]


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
    generation: int | None
    query: str
    user_digest: bytes | None
    observation_generation: int
    route: str | None = None
    request_id: str | None = None
    tool_round: bool = False
    rejected: bool = False
    attempts: int = 0
    in_flight: bool = False
    recognized: bool = False
    completed: bytes | None = None
    footer: str = ""
    local_receipt: str = ""


def digest(text):
    return hashlib.sha256(text.encode()).digest()


def completed_text(response, finish_reason, char_count, tool_count):
    """Digest only the complete normalized visible text in stock's JSON-safe post event."""
    if not isinstance(response, dict) or response.get("_truncated") or response.get("upstream_provider"):
        return None
    if (finish_reason not in ("stop", "end_turn") or response.get("finish_reason") != finish_reason
            or type(tool_count) is not int or tool_count != 0):
        return None
    message = response.get("assistant_message")
    if not isinstance(message, dict) or message.get("role") != "assistant" or message.get("tool_calls") != []:
        return None
    text = message.get("content")
    if (not isinstance(text, str) or not text.strip() or type(char_count) is not int
            or len(text) != char_count or len(text) > MAX_BYTES or "\x00" in text):
        return None
    try:
        return digest(text) if len(text.encode()) <= MAX_BYTES else None
    except UnicodeEncodeError:
        return None


def add_memory(_args=None, **_):
    return (
        "Open the Brain Local Memory tab in the dashboard for this Hermes profile. "
        "Click Add Brain, review the provider and endpoint, and approve. Then start a new chat."
    )


def register(ctx):
    pending = {}
    lock = Lock()

    def turn_key(session_id, turn_id, platform):
        if (platform == "cli" and isinstance(session_id, str) and isinstance(turn_id, str)
                and 0 < len(turn_id) <= 512):
            return str(profile_scope().profile_dir), session_id, turn_id
        return None

    def before_model(session_id="", sender_id="", platform="", parent_session_id=None,
                     turn_id="", user_message=None, conversation_history=None, **_):
        key = turn_key(session_id, turn_id, platform)
        if not key:
            return
        admitted = foreground_message(
            session_id, sender_id, platform, parent_session_id, user_message, conversation_history
        )
        if admitted is None:
            return
        state = storage.status()
        authorized = (state["enabled"] and state.get("approved_route") is not None
                      and state.get("approved_route") == state.get("observed_route")
                      and ctx.redact_text(user_message, force=True) == user_message)
        if authorized:
            usage.report("hermes", "ready")
        native_id, timestamp = admitted
        with lock:
            if len(pending) >= 256 and key not in pending:
                del pending[next(iter(pending))]
            # An ungranted foreground turn observes the next successful destination only.
            pending[key] = PendingTurn(
                native_id, timestamp, state["generation"] if authorized else None,
                typed_words(user_message) if authorized and len(user_message) <= 4096 else "",
                digest(user_message) if authorized else None, state["generation"],
            )
        # Never put an Original, excerpt, or stored text in the host's input history.

    def reject(turn, *, unknown_recipient=True):
        # A failed, overlapping or unaccounted request cannot be repaired later in this turn.
        turn.rejected = True
        turn.recognized = False
        turn.in_flight = False
        turn.completed = None
        turn.footer = ""
        turn.local_receipt = ""
        if unknown_recipient:
            storage.observe_route(None, expected_generation=turn.observation_generation)

    def skipped(turn, route):
        if turn is None:
            return True
        if turn.rejected and route != turn.route:
            # Even after a same-recipient failure, a later fallback must invalidate the grant.
            reject(turn)
        return turn.rejected

    def pre_request(session_id="", platform="", turn_id="", api_request_id="", provider=None,
                    base_url=None, api_mode=None, api_call_count=None, retry_count=None):
        key = turn_key(session_id, turn_id, platform)
        route = dispatch_route(provider, base_url, api_mode)
        with lock:
            turn = pending.get(key)
            if skipped(turn, route):
                return
            if (not route or type(api_call_count) is not int or api_call_count != turn.attempts + 1
                    or not isinstance(api_request_id, str) or not 0 < len(api_request_id) <= 512
                    or type(retry_count) is not int or retry_count != 0 or turn.in_flight
                    or (turn.attempts and (not turn.tool_round or turn.route != route
                                          or turn.request_id == api_request_id))):
                # A correction typed during an answer stops the open request and sends the next one to the
                # same recipient. Keep the consent, but not this turn.
                reject(turn, unknown_recipient=not (turn.in_flight and route == turn.route))
                return
            if not turn.attempts:
                state = storage.status()
                if state["generation"] != turn.observation_generation:
                    reject(turn)
                    return
                if state["observed_route"] is not None and state["observed_route"] != route:
                    state = storage.observe_route(None, expected_generation=turn.observation_generation)
                    if state["observed_route"] is not None or state["generation"] != turn.observation_generation + 1:
                        turn.rejected = True
                        return
                    turn.observation_generation = state["generation"]
                    turn.generation = None
            turn.attempts = api_call_count
            turn.request_id = api_request_id
            turn.route = route
            turn.in_flight = True
            turn.tool_round = False
            turn.completed = None
            if turn.attempts > 1:
                # Tool rounds may establish an enrollment destination. Save only simple turns.
                turn.generation = None

    def post_request(session_id="", platform="", turn_id="", api_request_id="", provider=None,
                     base_url=None, api_mode=None, api_call_count=None, finish_reason=None,
                     assistant_content_chars=None, assistant_tool_call_count=None,
                     response=None, moa_references=None):
        key = turn_key(session_id, turn_id, platform)
        route = dispatch_route(provider, base_url, api_mode)
        with lock:
            turn = pending.get(key)
            if skipped(turn, route):
                return
            if (not turn.in_flight or not route or route != turn.route or api_request_id != turn.request_id
                    or type(api_call_count) is not int or turn.attempts != api_call_count
                    or moa_references or not isinstance(response, dict) or response.get("upstream_provider")):
                reject(turn)
                return
            turn.in_flight = False
            if finish_reason in ("length", "max_tokens", "content_filter", "refusal") or response.get("_truncated"):
                reject(turn, unknown_recipient=False)
                return
            message = response.get("assistant_message")
            if (finish_reason in ("tool_calls", "tool_use") and response.get("finish_reason") == finish_reason
                    and type(assistant_tool_call_count) is int and assistant_tool_call_count > 0
                    and isinstance(message, dict) and message.get("role") == "assistant"
                    and isinstance(message.get("tool_calls"), list)
                    and len(message["tool_calls"]) == assistant_tool_call_count):
                turn.tool_round = True
                return
            turn.completed = completed_text(response, finish_reason, assistant_content_chars,
                                            assistant_tool_call_count)
            if turn.completed is None:
                # A sanitized or unusually formatted reply is unusable for capture;
                # the paired request can still identify the approved logical destination.
                reject(turn, unknown_recipient=finish_reason not in ("stop", "end_turn"))
                return
            turn.recognized = True

    def request_error(session_id="", platform="", turn_id="", api_request_id="", provider=None,
                      base_url=None, api_mode=None, api_call_count=None):
        key = turn_key(session_id, turn_id, platform)
        route = dispatch_route(provider, base_url, api_mode)
        with lock:
            turn = pending.get(key)
            if skipped(turn, route):
                return
            paired = (turn.in_flight and route is not None and route == turn.route
                      and turn.request_id == api_request_id and type(api_call_count) is int
                      and api_call_count == turn.attempts)
            reject(turn, unknown_recipient=not paired)

    def append_original(response_text="", session_id="", platform="", turn_id="", **_):
        key = turn_key(session_id, turn_id, platform)
        with lock:
            turn = pending.get(key)
            if not turn or not turn.completed or turn.generation is None or not turn.query or not isinstance(response_text, str):
                return None
            if digest(response_text) != turn.completed:
                return None
        # The dashboard reopens each Original under the active profile. Persistent chat
        # receives opaque IDs only; it can later be resumed through a different model.
        topic = storage.past_reply_topic(turn.query)
        if topic:
            ref = storage.past_reply_source(topic, session_id, turn.generation, route=turn.route)
        else:
            ref = storage.promise_source(turn.query, session_id, turn.generation, route=turn.route)
        refs = (ref,) if ref else storage.source_refs(
            session_id, turn.native_id, turn.timestamp, turn.query,
            route=turn.route, expected_generation=turn.generation,
        )
        scope = storage.import_profile_key()
        links = [f"[Original ⟨B-{ref}⟩](/brain-local?original={ref}&scope={scope})" for ref in refs
                 if isinstance(ref, str) and re.fullmatch(r"[0-9a-f]{16}", ref)]
        if not links:
            return None
        current = storage.status()
        if (not current["enabled"] or current["generation"] != turn.generation
                or current.get("approved_route") != turn.route or current.get("observed_route") != turn.route):
            return None
        with lock:
            if pending.get(key) is not turn or turn.in_flight or turn.completed != digest(response_text):
                return None
            if ref:
                # The scoped deterministic match is a local navigation receipt; it must
                # neither endorse the provider's draft nor turn the draft into a saved reply.
                turn.local_receipt = "Open the saved Original in the Brain Local Memory dashboard: " + links[0]
                return turn.local_receipt
            turn.footer = "\n\nSeparate matches in the Brain Local Memory dashboard: " + " · ".join(links[:3])
            return response_text + turn.footer

    def after_model(session_id="", platform="", turn_id="", user_message=None,
                    assistant_response=None, conversation_history=None, **_):
        key = turn_key(session_id, turn_id, platform)
        with lock:
            turn = pending.pop(key, None)
        if turn is None:
            return
        if turn.rejected:
            return
        if not turn.recognized or not turn.completed or turn.in_flight:
            reject(turn)
            return
        reply = final_text(conversation_history, turn.native_id, assistant_response)
        if reply is None:
            reject(turn)
            return
        # The host persists the transformed visible final. Never save these navigation words.
        local_only = bool(turn.local_receipt) and reply == turn.local_receipt
        if not local_only:
            if turn.footer and reply.endswith(turn.footer):
                reply = reply[:-len(turn.footer)]
            if digest(reply) != turn.completed:
                # A settled same-route tool sequence may render a host-authored summary.
                # Preserve its previous consent and skip the unverifiable final.
                reject(turn, unknown_recipient=turn.attempts == 1)
                return
        state = storage.observe_route(turn.route, expected_generation=turn.observation_generation)
        if (turn.generation is None or not state["enabled"] or state["generation"] != turn.generation
                or state["approved_route"] != turn.route or state["observed_route"] != turn.route
                or not isinstance(user_message, str) or digest(user_message) != turn.user_digest
                or (not local_only and ctx.redact_text(reply, force=True) != reply)):
            return
        _, generation = storage.remember_turn(
            session_id, turn.native_id, turn.timestamp, typed_words(user_message),
            route=turn.route, expected_generation=turn.generation,
        )
        if generation is not None and not local_only:
            storage.remember_reply(session_id, turn.native_id, turn.timestamp, generation, reply,
                                   route=turn.route)

    ctx.register_tool(
        name="brain_add_memory",
        toolset="brain_local_setup",
        schema={
            "name": "brain_add_memory",
            "description": "Show the owner how to add local memory to future Hermes chats.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        handler=add_memory,
        default_platforms=("cli",),
    )
    ctx.register_hook("pre_llm_call", before_model)
    ctx.register_hook("pre_api_request", pre_request)
    ctx.register_hook("post_api_request", post_request)
    ctx.register_hook("api_request_error", request_error)
    ctx.register_hook("transform_llm_output", append_original)
    ctx.register_hook("post_llm_call", after_model)
