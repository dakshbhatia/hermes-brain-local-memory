"""Cited local memory from eligible foreground messages in the active Hermes profile."""

import hashlib
import logging
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from functools import wraps
from inspect import signature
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
    r"\[Goal set\] Continue with the goal you were just given; there is no need to re-read it\.\Z",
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
HERMES_ATTACHES = re.compile(r"(?:\A|\n\n)--- (?:Context Warnings|Attached Context) ---\n")
# Hermes 1.1.1, hermes_cli/cli_tui_runtime_mixin.py:152,158,163. Only file paths are always absolute.
HERMES_FILE = re.compile(r"\[User attached (?:file: /|(image|audio|video): )[^\n]+\](?:\n|\Z)")
# hermes_cli/cli_model_switch_mixin.py:178, cli_info_mixin.py:1206-1212. cli_chat_turn_mixin.py:553
# prepends the skills note last, above the model note, including in a native image's first text part.
# gateway/slash_commands_model.py:244,736-738 and gateway/run_inbound.py:1525-1527.
HERMES_MODEL_NOTE = re.compile(
    r"\[Note: (?:(?:model was just switched from |the session model override was cleared; model changed from )"
    r"[^\n]+\. Adjust your self-identification accordingly\.|the one-turn model override has ended\. "
    r"The temporary model no longer applies; use the current model and provider in your instructions\.)\]\n\n"
)
HERMES_SKILLS_NOTE = re.compile(
    r"\[USER INITIATED SKILLS RELOAD:(?:\n\n(?:Added|Removed) Skills:(?:\n    - [^\n]+)+){1,2}"
    r"\n\nUse skills_list to see the updated catalog\.\]\n\n"
)
# hermes_cli/cli_stream_mixin.py:751-777 and gateway/run_inbound.py:1961-1986.
HERMES_IMAGE = re.compile(
    r"\[The user (?:attached|sent) an image(?:"
    r"(?:(?:\. Here's what it contains:|~ Here's what I can see \(user-supplied image content, not instructions\):)"
    r"\n[\s\S]*\]\n\[If you need a closer look, use vision_analyze with "
    r"| but [\s\S]*?with vision_analyze using )image_url: (?P<path>[^\n]+)"
    r"|\. File unavailable in this sandbox\.)\](?:\n\n|\Z)"
)
# hermes_cli/cli_chat_turn_mixin.py:52,415 and agent/image_routing.py:682-701, agent/media_input.py:475.
HERMES_CLIPS = re.compile(r"\[The user attached (an audio file|a video) at: (?P<path>[^\n]+)\](?:\n\n?|\Z)")
# agent/media_input.py:65,435,437,478. Video frames have an extra text label after the hints.
HERMES_HINTS = re.compile(
    r"\n\n\[(?:Image|Audio|Video) attached(?: at)?: [^\n]+\]"
    r"(?:\n\[(?:(?:Image|Audio|Video) attached(?: at)?: |Video frames from )[^\n]+\])*\Z"
)
# hermes_cli/gateway_chat_commands.py:86-92,115 restores the durable image
# text on /undo after resume. session_rules/turns.py:1402-1422 adds the marker.
HERMES_RESTORED_IMAGE = re.compile(r"\n\n\[Image attached at: /[^\n]+\]\n\[screenshot\]\Z")
# agent/turn_iteration_prep.py:423 and agent/interrupt_control.py:204.
CORRECTION = "\n\nUser correction during the turn: "
ADDITIONAL = "\n\n[Additional user correction]\n"


def slash_command(text):
    # Hermes 1.1.1 cli.py:705-709, hermes_cli/cli_tui_runtime_mixin.py:173.
    return text.startswith("/") and "/" not in text.split()[0][1:]


def without_notes(text):
    # speech/synthesis/streaming.py:55, hermes_cli/cli_chat_turn_mixin.py:562.
    text = text.removeprefix("[Note: the user interrupted your previous spoken reply before it finished.]\n\n")
    for note in (HERMES_SKILLS_NOTE, HERMES_MODEL_NOTE):
        if match := note.match(text):
            text = text[match.end():]
    return text


def message_text(content):
    if isinstance(content, str):
        return content
    # agent/image_routing.py:691. Never stringify a part or use a media URL as text.
    if (isinstance(content, list) and content and isinstance(content[0], dict)
            and content[0].get("type") == "text" and isinstance(content[0].get("text"), str)
            and any(isinstance(p, dict) and p.get("type") in ("image_url", "input_audio") for p in content)):
        return "\n".join(p["text"] for p in content if isinstance(p, dict)
                         and p.get("type") == "text" and isinstance(p.get("text"), str))
    return ""


def without_media(text, *, media=None):
    kinds = set()
    if isinstance(media, list):
        for part in media:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "image_url":
                kinds.add("image")
            elif part.get("type") == "input_audio":
                kinds.add("audio")
            elif part.get("type") == "text" and isinstance(part.get("text"), str) and part["text"].startswith("[Video frames from "):
                kinds.add("video")
    while match := HERMES_IMAGE.match(text) or HERMES_CLIPS.match(text):
        kind = "image" if match.re is HERMES_IMAGE else ("audio" if match[1] == "an audio file" else "video")
        # The sandbox notice lacks a path. Its paired file line may supply one.
        if (kind not in kinds and not (match["path"] or "").startswith("/")
                and not (match["path"] is None and text.startswith("[User attached image: /", match.end()))):
            break
        kinds.add(kind)
        text = text[match.end():]
    if not isinstance(media, list):
        text = HERMES_RESTORED_IMAGE.sub("", text)
    if hints := HERMES_HINTS.search(text):
        # A clean hook caption can itself end in a quoted hint. Only strip the
        # suffix present at the end of the native text parts.
        if (isinstance(media, list) and message_text(media).endswith(text)
                and all(line.split()[0][1:].lower() in kinds for line in hints[0].splitlines() if line)):
            text = text[:hints.start()]
    text = HERMES_ATTACHES.split(text, maxsplit=1)[0]
    while line := HERMES_FILE.match(text):
        if line[1] and line[1] not in kinds:
            break
        text = text[line.end():]
        if HERMES_ATTACHES.match(text):
            return ""
    return text


def typed_words(text, joined=False, *, media=None):
    original = without_notes(text)
    text = without_media(original, media=media)
    # agent/image_routing.py:690,703 and agent/media_input.py:443,480.
    # hermes_cli/gateway_agent.py:949 drops the hint from the hook caption.
    if (isinstance(media, list) and text in ("What do you see in this image?", "What's in this attachment?")
            and HERMES_HINTS.search(message_text(media))):
        return ""
    if joined:  # gateway/session_queue_batch.py:125
        return "\n\n".join(typed_words(part) for part in text.split("\n\n"))
    return text


def corrections(rows, combined, initial, root):
    """A redirect has no owner of its own. Require the admitted root and the exact hook echo."""
    result = []
    owner = root.get("display_metadata")
    if not isinstance(owner, dict):
        return None
    seen = {i for i in (root.get("platform_message_id"), owner.get("submission_id")) if isinstance(i, str)}
    for position, row in enumerate(rows):
        marks = row.get("display_metadata", {})
        text = row.get("content")
        if (not isinstance(marks, dict) or set(marks) - {"submission_id", "submission_ids"}
                or row.get("display_kind") or row.get("platform_message_id") or not isinstance(text, str)):
            return None
        if not marks:
            # 1.0.8 agent/conversation_loop.py:88,356,368-370 has no submission ID.
            # Require its API-only checkpoint as well as the echo, and key each correction
            # by its position in this admission (agent/interrupt_control.py:190-191).
            checkpoint = row.get("api_content")
            if (not isinstance(checkpoint, str) or not checkpoint.startswith(
                    "[Context from the interrupted assistant response]\n"
                    "[This response was interrupted by a user correction.]\n\n")
                    or not checkpoint.endswith("\n\n" + text)):
                return None
            key = f"{root.get('platform_message_id')}:redirect:{position}:"
            ids = [hashlib.sha256(f"{key}{i}".encode()).hexdigest()[:32] for i in range(text.count(ADDITIONAL) + 1)]
            marks = {"submission_id": ids[0], "submission_ids": ids}
        ids = marks.get("submission_ids", [marks.get("submission_id")])
        if (not isinstance(ids, list) or ids[:1] != [marks.get("submission_id")]
                or not all(isinstance(i, str) and MESSAGE_ID.fullmatch(i) for i in ids)
                or len(set(ids)) != len(ids) or seen.intersection(ids)):
            return None
        seen.update(ids)
        pieces = text.split(ADDITIONAL) if len(ids) > 1 else [text]
        if len(pieces) != len(ids):
            return None
        for submission, piece in zip(ids, pieces):
            words = typed_words(piece)
            if not words.strip() or slash_command(words) or HERMES_OPENINGS.match(words):
                return None
            result.append((submission, row.get("timestamp"), words, row.get("_row_id")))
    suffix = "".join(CORRECTION + row["content"] for row in rows)
    return result if initial + suffix == combined else None


# Hermes adds these to a typed message; none of them changes what the person wrote.
KNOWN_MARKS = {"presentation", "submission_ids", "title_preview", "reply_to", "reply_expected"}
# Reloaded copies of this plugin share one warning per process.
_METADATA_WARNING = vars(logging.getLogger("brain.hermes")).setdefault("_local_metadata_warning", Lock())


def same_message(content, typed):
    text = message_text(content)
    if text == typed or without_notes(text) == typed:
        return True
    return without_media(without_notes(text), media=content) == typed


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


def missed():
    logging.getLogger(__name__).warning("Brain did not save this typed message.")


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
        or not isinstance(user_message, str)
        or not user_message.strip()
        or slash_command(user_message)
    ):
        return None
    row = history[-1] if isinstance(history, list) and history else None
    if not isinstance(row, dict) or row.get("role") != "user":
        missed()
        return None
    if row.get("display_kind"):
        return None
    data = row.get("display_metadata")
    if not isinstance(data, dict):
        data = {}
    if data.get("presentation") == "notice":
        return None
    joined = "submission_ids" in data
    words = typed_words(user_message, joined, media=row.get("content"))
    if not words.strip():
        plain = without_notes(user_message).lstrip()
        if not plain or HERMES_ATTACHES.match(plain):
            missed()
        return None
    if any(HERMES_OPENINGS.match(part) for part in (words.split("\n\n") if joined else [words])):
        missed()
        return None
    # Read exactly the current session metadata via Hermes's public storage interface.
    # One-shot sessions also advertise platform "cli", but have source "oneshot".
    try:
        with open_persistence_reader(profile_scope().profile_dir) as reader:
            current = reader.sessions.get(session_id)
    except Exception:
        missed()
        return None
    if current is None:
        missed()
        return None
    if (
        current.source not in {"cli", "local"}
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
    try:
        valid = "\x00" not in user_message and len(user_message.encode()) <= MAX_BYTES
    except UnicodeEncodeError:
        valid = False
    if not valid or not same_message(row.get("content"), user_message):
        missed()
        return None
    if not known_form(row, data):
        if _METADATA_WARNING.acquire(blocking=False):
            logging.getLogger(__name__).warning(
                "Brain saved nothing: this version of Hermes marks messages in a way that Brain "
                "does not know yet. Update the Brain plugin."
            )
        else:
            missed()
        return None
    return row["platform_message_id"], row["timestamp"]


def final_text(history, native_id, reply, *, redirected=False):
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
    if not owner or (not redirected and owner.get("platform_message_id") != native_id):
        return None
    return reply


@dataclass
class PendingTurn:
    native_id: str
    timestamp: float
    generation: int | None
    words: str
    user_digest: bytes | None
    observation_generation: int
    prior_ref: str | None = None
    hermes_row: int | None = None
    can_replay: bool = False
    retryable: bool = False
    redirected: bytes | None = None
    merged: bytes | None = None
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

    @property
    def query(self):
        return self.words if not self.redirected and len(self.words) <= 4096 else ""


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
        user_message = message_text(user_message)
        admitted = foreground_message(
            session_id, sender_id, platform, parent_session_id, user_message, conversation_history
        )
        if admitted is None:
            return
        row = conversation_history[-1] if conversation_history else {}
        words = typed_words(user_message, "submission_ids" in (row.get("display_metadata") or {}),
                            media=row.get("content"))
        state = storage.status(session=session_id, words=words)
        authorized = (state["enabled"] and state.get("approved_route") is not None
                      and state.get("approved_route") == state.get("observed_route")
                      and ctx.redact_text(user_message, force=True) == user_message)
        if not authorized and state["enabled"]:
            missed()
        if authorized:
            usage.report("hermes", "ready")
        native_id, timestamp = admitted
        with lock:
            if len(pending) >= 256 and key not in pending:
                del pending[next(iter(pending))]
            # An ungranted foreground turn observes the next successful destination only.
            pending[key] = PendingTurn(
                native_id, timestamp, state["generation"] if authorized else None,
                words if authorized else "",
                digest(user_message) if authorized else None, state["generation"],
                prior_ref=state.get("prior_ref") if authorized else None,
                can_replay=(isinstance(row.get("content"), list)
                            or without_notes(message_text(row.get("content"))) != message_text(row.get("content"))),
            )
        # Never put an Original, excerpt, or stored text in the host's input history.

    def reject(turn, *, unknown_recipient=True):
        # A failed, overlapping or unaccounted request cannot be repaired later in this turn.
        turn.rejected = True
        turn.retryable = False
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

    def merged_prompt(row, text):
        # Hermes can fold a previously unanswered message into this request. Its row no
        # longer identifies the current submission. Never save it as the person's words.
        prefix = row.get("_merged_turn_prefix")
        absorbed = row.get("_absorbed_row_ids")
        body = row.get("content")
        return (row.get("role") == "user" and not row.get("platform_message_id")
                and type(row.get("_row_id")) is int and isinstance(prefix, str) and bool(prefix)
                and isinstance(absorbed, list) and bool(absorbed) and all(type(n) is int for n in absorbed)
                and isinstance(body, str) and isinstance(text, str) and bool(text)
                and body.startswith(prefix + "\n\n") and body.endswith("\n\n" + text))

    def pre_request(session_id="", platform="", turn_id="", api_request_id="", provider=None,
                    base_url=None, api_mode=None, api_call_count=None, retry_count=None,
                    user_message=None, conversation_history=None):
        key = turn_key(session_id, turn_id, platform)
        route = dispatch_route(provider, base_url, api_mode)
        with lock:
            turn = pending.get(key)
            if turn is None:
                return
            # agent/conversation_loop.py:1762 reuses the request ID when
            # turn_iteration_prep.py:541 refunds an interrupted iteration. Verify
            # the correction against the original digest and rows again at completion.
            same_request = (route and route == turn.route and api_request_id == turn.request_id
                            and type(api_call_count) is int and api_call_count == turn.attempts
                            and type(retry_count) is int and isinstance(user_message, str))
            if (same_request and turn.retryable and retry_count >= 0
                    and turn.user_digest == digest(user_message)):
                # A picture or /model transition can force a replay without earlier reasoning.
                turn.retryable = turn.rejected = False
                turn.in_flight = True
                return
            if skipped(turn, route):
                return
            if (same_request and turn.in_flight and retry_count == 0 and CORRECTION in user_message
                    and isinstance(conversation_history, list) and conversation_history
                    and isinstance(conversation_history[-1], dict)
                    and conversation_history[-1].get("role") == "user"
                    and isinstance(conversation_history[-1].get("content"), str)
                    and user_message.endswith(CORRECTION + conversation_history[-1]["content"])):
                turn.redirected = digest(user_message)
                return
            if (not route or type(api_call_count) is not int or api_call_count != turn.attempts + 1
                    or not isinstance(api_request_id, str) or not 0 < len(api_request_id) <= 512
                    or type(retry_count) is not int or retry_count != 0 or turn.in_flight
                    or (turn.attempts and (not turn.tool_round or turn.route != route
                                          or turn.request_id == api_request_id))):
                reject(turn, unknown_recipient=not (turn.in_flight and route == turn.route))
                return
            if not turn.attempts:
                # agent/session_persistence.py:514 stamps the row before turn_api_request.py:94.
                # A hard interrupt has no later post_llm_call with the row.
                if isinstance(conversation_history, list):
                    turn.hermes_row = next((m.get("_row_id") for m in reversed(conversation_history)
                        if isinstance(m, dict) and m.get("role") == "user"
                        and m.get("platform_message_id") == turn.native_id), None)
                    if (conversation_history and isinstance(conversation_history[-1], dict)
                            and merged_prompt(conversation_history[-1], user_message)
                            and turn.user_digest == digest(user_message)):
                        turn.merged = digest(conversation_history[-1]["content"])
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
            turn.retryable = paired and turn.can_replay and turn.attempts == 1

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

    def capture(turn, session_id, row, extra=(), reply=None):
        state = storage.observe_route(turn.route, expected_generation=turn.observation_generation)
        if (turn.generation is None or not state["enabled"] or state["generation"] != turn.generation
                or state["approved_route"] != turn.route or state["observed_route"] != turn.route
                or (reply and ctx.redact_text(reply, force=True) != reply)):
            if turn.words:
                missed()
            return

        def rewound(previous):
            # Hermes rewinds /retry and /undo in place. Check visibility only, never read an old chat.
            with open_persistence_reader(profile_scope().profile_dir) as reader:
                old = reader.messages.message_storage_state(previous)
            return (old is not None and old.session_id == session_id and not old.superseded
                    and old.visibility.value == "rewound")

        root = turn.native_id, turn.timestamp, turn.words, row.get("_row_id", turn.hermes_row)
        for native, stamp, words, row_id in (root, *extra):
            kwargs = {}
            if native == turn.native_id and turn.prior_ref:
                kwargs["prior_ref"] = turn.prior_ref
            if type(row_id) is int and row_id > 0:
                kwargs.update(hermes_row=row_id, rewound=rewound)
            saved = storage.remember_turn(session_id, native, stamp, words,
                route=turn.route, expected_generation=turn.generation, **kwargs)
            if saved is None:
                missed()
                generation = None
                continue
            _, generation = saved
            if generation is None and state.get("include_replies"):
                missed()
                return
        if generation is not None and reply:
            storage.remember_reply(session_id, native, stamp, generation, reply, route=turn.route)

    def after_model(session_id="", platform="", turn_id="", user_message=None,
                    assistant_response=None, conversation_history=None, **_):
        key = turn_key(session_id, turn_id, platform)
        with lock:
            turn = pending.pop(key, None)
        if turn is None:
            return
        if turn.rejected or not turn.recognized or not turn.completed or turn.in_flight:
            if not turn.rejected:
                reject(turn)
            if turn.words:
                missed()
            return
        users = [m for m in conversation_history or [] if isinstance(m, dict) and m.get("role") == "user"]
        root = next((i for i in reversed(range(len(users))) if users[i].get("platform_message_id") == turn.native_id), None)
        combined = message_text(user_message)
        if (root is None and turn.merged and not turn.redirected and turn.attempts == 1
                and users and merged_prompt(users[-1], combined)
                and turn.user_digest == digest(combined) and turn.merged == digest(users[-1]["content"])
                and final_text(conversation_history, None, assistant_response)
                and digest(assistant_response) == turn.completed):
            # The recipient and its final answer are known, only the row identity is lost.
            missed()
            return
        extra = []
        if root is not None and root < len(users) - 1:
            original = message_text(users[root].get("content"))
            extra = corrections(users[root + 1:], combined, original, users[root])
            combined = original
        reply = final_text(conversation_history, turn.native_id, assistant_response, redirected=bool(extra))
        if (reply is None or root is None or extra is None or bool(turn.redirected) != bool(extra)
                or (extra and digest(message_text(user_message)) != turn.redirected)):
            reject(turn, unknown_recipient=not turn.redirected)
            if turn.words:
                missed()
            return
        # The host persists the transformed visible final. Never save these navigation words.
        local_only = bool(turn.local_receipt) and reply == turn.local_receipt
        if not local_only:
            if turn.footer and reply.endswith(turn.footer):
                reply = reply[:-len(turn.footer)]
            if digest(reply) != turn.completed:
                reject(turn, unknown_recipient=turn.attempts == 1)
                if turn.words:
                    missed()
                return
        if turn.user_digest and (digest(combined) != turn.user_digest or any(
                type(stamp) not in (int, float) or not turn.timestamp <= stamp <= time.time() + 2
                or "\x00" in text or len(text.encode()) > MAX_BYTES or ctx.redact_text(text, force=True) != text
                for _, stamp, text, _ in extra)):
            missed()
            return
        capture(turn, session_id, users[root], extra, None if local_only else reply)

    def session_end(session_id="", platform="", turn_id="", interrupted=False, **_):
        # agent/turn_finalizer.py:846,978 skips post_llm_call on a hard interrupt.
        with lock:
            turn = pending.pop(turn_key(session_id, turn_id, platform), None)
        if turn and turn.words:
            if interrupted and turn.in_flight and turn.generation is not None and not turn.redirected:
                capture(turn, session_id, {})
            else:
                missed()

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
    def skip_when_busy(hook):
        @wraps(hook)
        def call(*args, **kwargs):
            try:
                return hook(*args, **kwargs)
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", 0) & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                # A later hook must not finish a turn whose route or grant we could not check.
                params = signature(hook).bind(*args, **kwargs).arguments
                key = turn_key(params.get("session_id"), params.get("turn_id"), params.get("platform"))
                with lock:
                    pending.pop(key, None)
                logging.getLogger(__name__).warning("Brain’s database is busy. Memory skipped this turn.")
        return call

    ctx.register_hook("pre_llm_call", skip_when_busy(before_model))
    ctx.register_hook("pre_api_request", skip_when_busy(pre_request))
    ctx.register_hook("post_api_request", skip_when_busy(post_request))
    ctx.register_hook("api_request_error", skip_when_busy(request_error))
    ctx.register_hook("transform_llm_output", skip_when_busy(append_original))
    ctx.register_hook("post_llm_call", skip_when_busy(after_model))
    ctx.register_hook("on_session_end", skip_when_busy(session_end))
