"""Synthetic completions through the native hooks, with a real temporary Brain store."""

import hashlib
import inspect
import importlib.util
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("brain_route_hooks", ROOT / "__init__.py",
                                              submodule_search_locations=[str(ROOT)])
plugin = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = plugin
SPEC.loader.exec_module(plugin)
FOREGROUND = plugin.foreground_message

A = "http://127.0.0.1:8745/v1"
B = "http://127.0.0.1:8746/v1"
ASK = "what did you say you’d do?"
PLEDGE = "I will repaint the miniature semaphore before the parade."
OWNER = "Which task will you personally do for the miniature semaphore?"


def result_body(text, finish="stop", calls=None):
    return {"finish_reason": finish, "upstream_provider": None,
            "assistant_message": {"role": "assistant", "content": text, "tool_calls": calls or []}}


class DispatchConsent(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.dict(os.environ, HERMES_HOME=self.temp.name))
        self.hooks = {}
        self.tools = {}
        self.admitted = self.enterContext(patch.object(plugin, "foreground_message"))
        self.admitted.side_effect = lambda *args: (args[-1][-1]["platform_message_id"], args[-1][-1]["timestamp"])
        plugin.register(SimpleNamespace(register_hook=self.hooks.__setitem__,
                                        register_tool=lambda **kw: self.tools.update({kw["name"]: kw}),
                                        redact_text=lambda text, force: text))

    def prompt(self, text, session=None):
        sid = session or "local-" + uuid4().hex * 2
        row = {"role": "user", "content": text, "platform_message_id": uuid4().hex, "timestamp": time.time()}
        turn = {"session_id": sid, "platform": "cli", "turn_id": uuid4().hex, "user_message": text,
                "sender_id": f"uid:{os.getuid()}", "conversation_history": [row]}
        self.assertIsNone(self.hooks["pre_llm_call"](**turn))
        return turn

    def event(self, turn, *, url=A, attempt="req", ordinal=1, mode="chat_completions"):
        return dict(session_id=turn["session_id"], platform="cli", turn_id=turn["turn_id"],
                    api_request_id=attempt, provider="custom", base_url=url, api_mode=mode,
                    api_call_count=ordinal)

    def dispatch(self, turn, text, *, url=A, attempt="req", ordinal=1, finish="stop", calls=None):
        event = self.event(turn, url=url, attempt=attempt, ordinal=ordinal)
        self.assertIsNone(self.hooks["pre_api_request"](**event, retry_count=0))
        self.assertIsNone(self.hooks["post_api_request"](
            **event, finish_reason=finish, assistant_content_chars=len(text),
            assistant_tool_call_count=len(calls or []), response=result_body(text, finish, calls)))

    def show(self, turn, text):
        return self.hooks["transform_llm_output"](
            response_text=text, session_id=turn["session_id"], platform="cli", turn_id=turn["turn_id"]
        )

    def finish(self, turn, reply):
        history = [*turn["conversation_history"], {"role": "assistant", "content": reply, "finish_reason": "stop"}]
        self.hooks["post_llm_call"](**{**turn, "assistant_response": reply, "conversation_history": history})

    def approve(self):
        warm = self.prompt("Read the sundial.")
        self.dispatch(warm, "It is midday.")
        self.finish(warm, "It is midday.")
        state = plugin.storage.status()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["count"], 0)
        self.assertEqual(state["observed_route"], plugin.dispatch_route("custom", A, "chat_completions"))
        return plugin.storage.change("approve_conversation", state["generation"], reviewed_route=state["observed_route"])

    def seed(self):
        self.approve()
        turn = self.prompt(OWNER)
        self.dispatch(turn, PLEDGE)
        self.finish(turn, PLEDGE)
        ref = plugin.storage.source_id(turn["session_id"], turn["conversation_history"][0]["platform_message_id"], "assistant")
        original = plugin.storage.original(ref)
        self.assertEqual((original["role"], original["text"]), ("assistant", PLEDGE))
        return ref

    def test_owner_openable_reference_without_saved_words_in_chat_or_provider_input(self):
        ref = self.seed()
        turn = self.prompt(ASK)
        host_answer = "I do not have the earlier conversation."
        self.dispatch(turn, host_answer)
        shown = self.show(turn, host_answer)
        self.assertTrue(shown.startswith("Open the saved Original in the Brain Local Memory dashboard:"))
        self.assertNotIn(host_answer, shown)
        self.assertIn(f"/brain-local?original={ref}&scope={plugin.storage.import_profile_key()})", shown)
        self.assertNotIn(self.temp.name, shown)
        self.assertNotIn(PLEDGE, shown)
        self.assertNotIn(OWNER, shown)
        self.finish(turn, shown)
        self.assertEqual(plugin.storage.status()["count"], 3)
        reply_ref = plugin.storage.source_id(turn["session_id"], turn["conversation_history"][0]["platform_message_id"], "assistant")
        self.assertIsNone(plugin.storage.original(reply_ref))

    def test_ordinary_lexical_match_is_separate_and_unrelated_output_is_untouched(self):
        self.seed()
        ordinary = self.prompt("Which semaphore did we discuss?")
        self.dispatch(ordinary, "I have no further context.")
        visible = self.show(ordinary, "I have no further context.")
        self.assertTrue(visible.startswith("I have no further context."))
        self.assertIn("Separate matches", visible)
        self.assertEqual(visible.count("/brain-local?original="),
                         visible.count("&scope=" + plugin.storage.import_profile_key() + ")"))
        self.assertNotIn(PLEDGE, visible)
        self.finish(ordinary, visible)
        reply_ref = plugin.storage.source_id(
            ordinary["session_id"], ordinary["conversation_history"][0]["platform_message_id"], "assistant")
        self.assertEqual(plugin.storage.original(reply_ref)["text"], "I have no further context.")
        other = self.prompt("Compute 8129347 divided by 758.")
        self.dispatch(other, "A synthetic arithmetic response.")
        self.assertIsNone(self.show(other, "A synthetic arithmetic response."))

    def test_changed_retry_unknown_or_failed_cannot_capture_or_offer_stale_source(self):
        self.seed()
        turn = self.prompt(ASK)
        self.dispatch(turn, "First draft.")
        self.dispatch(turn, "Another draft.", url=B, attempt="retry")
        self.assertIsNone(self.show(turn, "Another draft."))
        self.finish(turn, "Another draft.")
        state = plugin.storage.status()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["count"], 2)
        self.assertIsNone(state["observed_route"])
        state = plugin.storage.observe_route(plugin.dispatch_route("custom", B, "chat_completions"))
        plugin.storage.change("approve_conversation", state["generation"], reviewed_route=state["observed_route"])
        failed = self.prompt(ASK)
        event = self.event(failed, url=B)
        self.hooks["pre_api_request"](**event, retry_count=0)
        self.hooks["api_request_error"](session_id=failed["session_id"], platform="cli", turn_id=failed["turn_id"])
        self.finish(failed, "Failure notice.")
        self.assertIsNone(plugin.storage.status()["observed_route"])
        self.assertEqual(plugin.storage.status()["count"], 2)

    def test_no_route_or_veto_and_unattested_reply_cannot_save(self):
        self.approve()
        attempt = self.prompt(OWNER)
        self.dispatch(attempt, "The actual return.")
        self.assertIsNone(self.show(attempt, "A rewritten final."))
        self.finish(attempt, "A rewritten final.")
        self.assertEqual(plugin.storage.status()["count"], 0)
        no_dispatch = self.prompt(OWNER)
        self.finish(no_dispatch, "Host policy blocked this turn.")
        self.assertIsNone(plugin.storage.status()["observed_route"])
        unknown = self.prompt(OWNER)
        self.dispatch(unknown, PLEDGE, attempt="")
        self.finish(unknown, PLEDGE)
        self.assertIsNone(plugin.storage.status()["observed_route"])
        self.assertEqual(plugin.storage.status()["count"], 0)

    def test_revocation_between_dispatch_and_final_erases_pointer_and_word_capture(self):
        ref = self.seed()
        turn = self.prompt(ASK)
        self.dispatch(turn, "Visible answer.")
        plugin.storage.change("erase", plugin.storage.status()["generation"])
        self.assertIsNone(self.show(turn, "Visible answer."))
        self.finish(turn, "Visible answer.")
        self.assertIsNone(plugin.storage.original(ref))
        self.assertEqual(plugin.storage.status()["count"], 0)

    def test_erase_one_during_answers_keeps_both_running_chats(self):
        state = self.approve()
        old = self.prompt("The safe opens with zanzibar.")
        self.dispatch(old, "Noted.")
        self.finish(old, "Noted.")
        ref = plugin.storage.source_id(old["session_id"], old["conversation_history"][0]["platform_message_id"], "human")
        turns = [(self.prompt("Order twelve ropes.", old["session_id"]), "Twelve."),
                 (self.prompt("The buoy is amber."), "Amber.")]
        for turn, _ in turns:
            self.hooks["pre_api_request"](**self.event(turn), retry_count=0)
        plugin.storage.change("erase_one", state["generation"], ref=ref)
        for turn, reply in turns:
            self.hooks["post_api_request"](**self.event(turn), finish_reason="stop",
                                            assistant_content_chars=len(reply), assistant_tool_call_count=0,
                                            response=result_body(reply))
            self.finish(turn, reply)
        self.assertIsNone(plugin.storage.original(ref))
        self.assertEqual([r["text"] for r in plugin.storage.export_originals()],
                         ["Noted.", "Order twelve ropes.", "The buoy is amber.", "Twelve.", "Amber."])

    def test_erase_one_during_retry_keeps_the_erased_words_out(self):
        state = self.approve()
        words = "Tie the violet pennant."
        old = self.prompt(words)
        old["conversation_history"][0]["_row_id"] = 1
        self.dispatch(old, "Tied.")
        self.finish(old, "Tied.")
        sid = old["session_id"]
        ref = plugin.storage.source_id(sid, old["conversation_history"][0]["platform_message_id"], "human")
        retry = self.prompt(words, sid)
        retry["conversation_history"][0]["_row_id"] = 3
        self.hooks["pre_api_request"](**self.event(retry), retry_count=0)
        plugin.storage.change("erase_one", state["generation"], ref=ref)
        self.hooks["post_api_request"](**self.event(retry), finish_reason="stop",
                                        assistant_content_chars=6, assistant_tool_call_count=0,
                                        response=result_body("Again."))
        with self.assertLogs(plugin.__name__) as logs:
            self.finish(retry, "Again.")
        self.assertEqual([r.getMessage() for r in logs.records], ["Brain did not save this typed message."])
        self.assertEqual([r["text"] for r in plugin.storage.export_originals()], ["Tied."])
        # An explicit resubmission after erasure is a fresh message.
        fresh = self.prompt(words, sid)
        self.dispatch(fresh, "Done.")
        self.finish(fresh, "Done.")
        self.assertEqual(self.human(), [words])

    def test_erase_one_at_user_only_retry_save_checks_inside_the_write(self):
        state = self.approve()
        state = plugin.storage.change("approve", state["generation"], reviewed_route=state["observed_route"])
        words = "Bind the indigo sail."
        old = self.prompt(words)
        self.dispatch(old, "Bound.")
        self.finish(old, "Bound.")
        sid = old["session_id"]
        ref = plugin.storage.source_id(sid, old["conversation_history"][0]["platform_message_id"], "human")
        retry = self.prompt(words, sid)
        self.dispatch(retry, "Again.")
        save = plugin.storage.remember_turn

        def erase_before_save(*args, **kwargs):
            plugin.storage.change("erase_one", state["generation"], ref=ref)
            return save(*args, **kwargs)

        with patch.object(plugin.storage, "remember_turn", erase_before_save), self.assertLogs(plugin.__name__) as logs:
            self.finish(retry, "Again.")
        self.assertEqual([r.getMessage() for r in logs.records], ["Brain did not save this typed message."])
        self.assertEqual(self.human(), [])

    def test_untrusted_turn_cannot_change_approved_recipient_or_call_setup_with_authority(self):
        self.approve()
        before = plugin.storage.status()
        self.admitted.side_effect = None
        self.admitted.return_value = None
        turn = self.prompt(OWNER)
        self.dispatch(turn, PLEDGE, url=B)
        self.finish(turn, PLEDGE)
        self.assertEqual(plugin.storage.status(), before)
        tool = self.tools["brain_add_memory"]
        self.assertEqual(tool["default_platforms"], ("cli",))
        self.assertEqual(tool["schema"]["parameters"]["properties"], {})
        with patch.object(plugin.storage, "database", side_effect=AssertionError("setup tool read the store")):
            self.assertIn("Click Add Brain", tool["handler"]({}))
        self.assertEqual(plugin.storage.status(), before)

    def test_tool_then_final_same_recipient_can_enable_review_without_capturing_preapproval(self):
        turn = self.prompt("Give yourself memory for our next chat.")
        calls = [{"id": "tool-one", "type": "function", "function": {"name": "brain_add_memory"}}]
        self.dispatch(turn, "", finish="tool_calls", calls=calls)
        self.assertIsNone(plugin.storage.status()["observed_route"])
        self.dispatch(turn, "Open the dashboard.", ordinal=2, attempt="req2")
        self.finish(turn, "Open the dashboard.")
        state = plugin.storage.status()
        self.assertEqual(state["observed_route"], plugin.dispatch_route("custom", A, "chat_completions"))
        self.assertEqual(state["count"], 0)
        self.assertFalse(state["enabled"])
        plugin.storage.change("approve_conversation", state["generation"], reviewed_route=state["observed_route"])
        mixed = self.prompt("Consult a tool.")
        self.dispatch(mixed, "", finish="tool_calls", calls=calls)
        self.dispatch(mixed, "Another route answered.", url=B, ordinal=2, attempt="req2")
        self.finish(mixed, "Another route answered.")
        self.assertIsNone(plugin.storage.status()["observed_route"])
        self.assertEqual(plugin.storage.status()["count"], 0)

    def test_absent_mismatched_duplicate_post_or_retry_never_writes(self):
        for case in ("orphan", "duplicate", "id", "route", "retry", "upstream", "projected"):
            with self.subTest(case=case):
                self.approve()
                turn = self.prompt(OWNER)
                event = self.event(turn)
                msg = result_body(PLEDGE)
                if case != "orphan":
                    self.hooks["pre_api_request"](**event, retry_count=int(case == "retry"))
                event.update(api_request_id="other" if case == "id" else "req", base_url=B if case=="route" else A)
                if case == "upstream":
                    msg["upstream_provider"] = "different provider"
                post = dict(**event, finish_reason="stop", assistant_content_chars=len(PLEDGE),
                            assistant_tool_call_count=0, moa_references=[{"slot":1}] if case=="projected" else None,
                            response=msg)
                self.hooks["post_api_request"](**post)
                if case == "duplicate":
                    self.hooks["post_api_request"](**post)
                self.finish(turn, PLEDGE)
                self.assertFalse(plugin.storage.status()["enabled"])
                self.assertEqual(plugin.storage.status()["count"], 0)

    def test_late_success_cannot_overwrite_newer_route_observation(self):
        self.approve()
        turn = self.prompt(OWNER)
        self.dispatch(turn, PLEDGE)
        peer_route = plugin.dispatch_route("custom", B, "chat_completions")
        peer = plugin.storage.observe_route(peer_route)
        self.finish(turn, PLEDGE)
        self.assertEqual(plugin.storage.status(), peer)

    def test_a_busy_plugin_database_skips_memory_without_interrupting_chat(self):
        grant = self.approve()
        locked = sqlite3.OperationalError("database is locked")
        locked.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with self.assertLogs(plugin.__name__, level="WARNING") as log:
            with patch.object(plugin.storage, "private_db", side_effect=locked):
                turn = self.prompt(OWNER)
                self.dispatch(turn, PLEDGE)
                self.assertIsNone(self.show(turn, PLEDGE))
                self.finish(turn, PLEDGE)
        self.assertTrue(any("busy" in line for line in log.output))
        self.assertFalse(any(OWNER in line or PLEDGE in line for line in log.output))
        self.assertEqual(plugin.storage.status(), grant)
        self.assertEqual(plugin.storage.status()["count"], 0)

    def test_a_storage_error_other_than_a_busy_lock_stays_visible(self):
        broken = sqlite3.OperationalError("unexpected column")
        broken.sqlite_errorcode = sqlite3.SQLITE_ERROR
        with patch.object(plugin.storage, "private_db", side_effect=broken):
            with self.assertRaises(sqlite3.OperationalError):
                self.prompt(OWNER)

    def test_an_unanswered_row_merged_with_the_current_prompt_preserves_a_known_route(self):
        grant = self.approve()
        current = self.prompt(OWNER)
        history = [dict(role="user", _merged_turn_prefix="The sail was green.", _row_id=55,
                        _absorbed_row_ids=[56], content="The sail was green.\n\n" + OWNER)]
        event = self.event(current)
        self.hooks["pre_api_request"](**event, retry_count=0, user_message=OWNER, conversation_history=history)
        self.hooks["post_api_request"](**event, finish_reason="stop", assistant_content_chars=len(PLEDGE),
                                       assistant_tool_call_count=0, response=result_body(PLEDGE, "stop", None))
        history.append(dict(role="assistant", content=PLEDGE, finish_reason="stop"))
        with self.assertLogs(plugin.__name__, level="WARNING"):
            self.hooks["post_llm_call"](**{**current, "conversation_history": history,
                                          "assistant_response": PLEDGE})
        self.assertEqual(plugin.storage.status(), grant)
        self.assertEqual(plugin.storage.status()["count"], 0)
        next_turn = self.prompt(OWNER)
        self.dispatch(next_turn, PLEDGE)
        self.finish(next_turn, PLEDGE)
        self.assertEqual(plugin.storage.status()["count"], 2)

    def test_known_route_lengths_errors_and_tool_summary_preserve_grant_but_never_capture(self):
        grant = self.approve()
        length = self.prompt(OWNER)
        self.dispatch(length, "Partial response.", finish="length")
        self.finish(length, "Partial response.")
        self.assertEqual(plugin.storage.status(), grant)
        failed = self.prompt(OWNER)
        event = self.event(failed)
        self.hooks["pre_api_request"](**event, retry_count=0)
        self.hooks["api_request_error"](**event)
        self.finish(failed, "The request timed out.")
        self.assertEqual(plugin.storage.status(), grant)
        projected = self.prompt(OWNER)
        self.dispatch(projected, "", finish="tool_calls", calls=[{"id":"t"}])
        self.dispatch(projected, "Provider finished.", ordinal=2, attempt="second")
        self.finish(projected, "The terminal summarized the successful tool.")
        self.assertEqual(plugin.storage.status(), grant)
        different = self.prompt(OWNER)
        event = self.event(different)
        self.hooks["pre_api_request"](**event, retry_count=0)
        self.hooks["api_request_error"](**event)
        self.dispatch(different, "Fallback.", url=B, ordinal=2, attempt="fallback")
        self.finish(different, "Fallback.")
        self.assertFalse(plugin.storage.status()["enabled"])
        self.assertIsNone(plugin.storage.status()["observed_route"])
        self.assertEqual(plugin.storage.status()["count"], 0)

    def test_correction_during_an_answer_keeps_consent_only_for_the_same_recipient(self):
        for second, kept in ((dict(), True), (dict(url=B), False), (dict(mode="anthropic_messages"), False),
                             (dict(url="https://user@provider.example/v1"), False)):
            with self.subTest(second=second):
                grant = self.approve()
                turn = self.prompt(OWNER)
                self.hooks["pre_api_request"](**self.event(turn), retry_count=0)
                # The typed correction stops that request without any event and sends the next one.
                self.dispatch(turn, PLEDGE, ordinal=2, attempt="req2", **second) if "mode" not in second else \
                    self.hooks["pre_api_request"](**self.event(turn, ordinal=2, attempt="req2", **second), retry_count=0)
                self.assertIsNone(self.show(turn, PLEDGE))
                self.finish(turn, PLEDGE)
                state = plugin.storage.status()
                self.assertEqual(state["enabled"], kept)
                self.assertEqual(state["count"], 0)
                if kept:
                    self.assertEqual(state, grant)
                    later = self.prompt(OWNER)
                    self.dispatch(later, PLEDGE)
                    self.finish(later, PLEDGE)
                    self.assertEqual(plugin.storage.status()["count"], 2)
                else:
                    self.assertIsNone(state["observed_route"])
                plugin.storage.change("erase", plugin.storage.status()["generation"])

    def test_after_a_correction_a_later_fallback_still_pauses(self):
        self.approve()
        turn = self.prompt(OWNER)
        self.hooks["pre_api_request"](**self.event(turn), retry_count=0)
        self.hooks["pre_api_request"](**self.event(turn, ordinal=2, attempt="req2"), retry_count=0)
        self.assertTrue(plugin.storage.status()["enabled"])
        self.dispatch(turn, "Fallback.", url=B, ordinal=3, attempt="req3")
        self.assertFalse(plugin.storage.status()["enabled"])
        self.assertIsNone(plugin.storage.status()["observed_route"])

    def test_first_message_after_a_change_of_model_needs_approval_only_at_another_provider(self):
        owner = f"uid:{os.getuid()}"
        note = ("[Note: model was just switched from kite-large to kite-small via Kites. "
                "Adjust your self-identification accordingly.]\n\n")

        def first_message(url):
            sid = "local-" + uuid4().hex * 2
            session = SimpleNamespace(source="cli", user_id=owner, parent_session_id=None,
                                      origin=dict(platform="local", chat_type="dm", user_id=owner, chat_id=sid))
            row = {"role": "user", "content": note + OWNER, "platform_message_id": uuid4().hex, "timestamp": time.time(),
                   "display_metadata": {"submission_id": uuid4().hex,
                                        "gateway_input_owner": "735a7251-500e-54f6-b581-0ee03013f48f"}}
            turn = {"session_id": sid, "platform": "cli", "turn_id": uuid4().hex, "user_message": OWNER,
                    "sender_id": owner, "conversation_history": [row]}
            with patch.object(plugin, "open_persistence_reader",
                              return_value=nullcontext(SimpleNamespace(sessions={sid: session}))):
                self.assertIsNone(self.hooks["pre_llm_call"](**turn))
            self.dispatch(turn, PLEDGE, url=url)
            shown = self.show(turn, PLEDGE)
            self.finish(turn, PLEDGE)
            return shown

        grant = self.approve()
        self.admitted.side_effect = FOREGROUND
        first_message(A)
        self.assertEqual({k: plugin.storage.status()[k] for k in ("enabled", "generation")},
                         {k: grant[k] for k in ("enabled", "generation")})
        self.assertEqual({(m["role"], m["text"]) for m in plugin.storage.export_originals()},
                         {("human", OWNER), ("assistant", PLEDGE)})
        # The same words at another provider: nothing is saved or shown, and the page asks about that provider.
        for _ in range(2):
            self.assertIsNone(first_message(B))
            state = plugin.storage.status()
            self.assertFalse(state["enabled"])
            self.assertEqual(state["count"], 2)
            self.assertEqual(state["observed_route"], plugin.dispatch_route("custom", B, "chat_completions"))
        plugin.storage.change("approve_conversation", state["generation"], reviewed_route=state["observed_route"])
        first_message(B)
        self.assertEqual(plugin.storage.status()["count"], 4)

    def test_only_complete_visible_ordinary_text_is_accepted(self):
        expected = hashlib.sha256(PLEDGE.encode()).digest()
        self.assertEqual(plugin.completed_text(result_body(PLEDGE), "stop", len(PLEDGE), 0), expected)
        self.assertEqual(plugin.completed_text(result_body(PLEDGE,"end_turn"), "end_turn",len(PLEDGE),0), expected)
        for body,reason,count,tool_count in (({}, "stop", len(PLEDGE), 0),
                (result_body(PLEDGE, "stop", [{"id":"call"}]), "stop", len(PLEDGE), 1),
                (result_body(PLEDGE), "length", len(PLEDGE), 0),
                (result_body(PLEDGE), "stop", len(PLEDGE)+10, 0),
                ({"_truncated":True}, "stop", len(PLEDGE), 0)):
            self.assertIsNone(plugin.completed_text(body, reason, count, tool_count))

    def live(self, words, *, content=None, marks=None, row_id=1, history=(), prior=None,
             redirect=None, named=True, same_route=True, interrupted=False, rejected=False, reply="Fold once.", expect_match=False):
        """agent/turn_context.py:1117, turn_api_request.py:88 and turn_finalizer.py:521,978 (1.1.1)."""
        self.admitted.side_effect = FOREGROUND
        sid, owner = "local-" + "a" * 64, f"uid:{os.getuid()}"
        session = SimpleNamespace(source="cli", user_id=owner, parent_session_id=None,
                                  origin=dict(platform="local", chat_type="dm", user_id=owner, chat_id=sid))
        def row_state(rid):
            if isinstance(prior, Exception):
                raise prior
            return SimpleNamespace(session_id=sid, superseded=False,
                visibility=SimpleNamespace(value="rewound" if rid == prior else "active"))
        reader = SimpleNamespace(sessions={sid: session}, messages=SimpleNamespace(message_storage_state=row_state))
        meta = dict(submission_id=uuid4().hex, gateway_input_owner="735a7251-500e-54f6-b581-0ee03013f48f")
        meta.update(marks or {})
        row = dict(role="user", content=words if content is None else content, timestamp=time.time(),
                   display_metadata=meta, platform_message_id=uuid4().hex)
        rows = [*history, row]
        turn = dict(platform="cli", session_id=sid, turn_id=uuid4().hex, model="fold", task_id=sid)

        def request(req, retry=0):
            # Hermes filters additive fields for narrow callbacks (hermes_cli/plugins_dispatch.py:331).
            hook = self.hooks["pre_api_request"]
            payload = dict(**req, retry_count=retry, user_message=words, conversation_history=list(rows))
            hook(**{k: v for k, v in payload.items() if k in inspect.signature(hook).parameters})

        with patch.object(plugin, "open_persistence_reader", return_value=nullcontext(reader)):
            self.hooks["pre_llm_call"](**turn, sender_id=owner, parent_session_id="", user_message=words,
                                       conversation_history=list(rows), is_first_turn=not history)
            row["_row_id"] = row_id  # stamped at the first flush (agent/session_persistence.py)
            request_id = turn["turn_id"] + ":api:1"  # agent/conversation_loop.py:1762
            req = self.event(turn, attempt=request_id)
            request(req)
            if rejected:
                self.hooks["api_request_error"](**req)
                req = self.event(turn, attempt=request_id, url=A if same_route else B)
                request(req, retry=1)
            if interrupted:
                self.hooks["on_session_end"](**turn, completed=False, failed=False, interrupted=True)
                return row
            if redirect is not None:
                # agent/conversation_loop.py:338-354, interrupt_control.py:294, turn_iteration_prep.py:422,541.
                rows += [dict(role="assistant", content="Unfinished"), dict(
                    role="user", content=redirect, timestamp=time.time(), _row_id=row_id + 2,
                    api_content="[Context from the interrupted assistant response]\n"
                                "[This response was interrupted by a user correction.]\n\n" + redirect,
                    display_metadata={"submission_id": uuid4().hex})]
                if not named:  # 1.0.8, agent/conversation_loop.py:368-370
                    del rows[-1]["display_metadata"]
                words += "\n\nUser correction during the turn: " + redirect
                req = self.event(turn, attempt=request_id, url=A if same_route else B)
                request(req)
            self.hooks["post_api_request"](**req, finish_reason="stop", assistant_content_chars=len(reply),
                                            assistant_tool_call_count=0, response=result_body(reply))
            if expect_match:
                reply = self.show(turn, reply)
                self.assertIn("Separate matches", reply)
            else:
                row["content"] = words if redirect is None else row["content"]
            rows.append(dict(role="assistant", content=reply))
            self.hooks["post_llm_call"](**turn, assistant_response=reply, user_message=words, conversation_history=rows)
            self.hooks["post_llm_call"](**turn, assistant_response=reply, user_message=words, conversation_history=rows)
        return row

    def human(self):
        return [m["text"] for m in plugin.storage.export_originals() if m["role"] == "human"]

    def test_native_and_described_images_keep_only_caption(self):
        self.approve()
        text = "Which crease?  🪁\nSecond line."
        parts = [dict(type="text", text=text + "\n\n[Image attached at: /fold/x.png]"),
                 dict(type="image_url", image_url={"url": "data:image/png;base64,SU5LRg=="})]
        description = ("[The user attached an image. Here's what it contains:\nSecret drawing\n\nred]\n"
                       "[If you need a closer look, use vision_analyze with image_url: /fold/a [1].png]\n\n")
        self.live(text, content=parts)
        self.live(parts, row_id=3)
        self.live(description * 2 + text, row_id=5)
        self.live(description + "[User attached image: x.png]", row_id=7)
        self.assertEqual(self.human(), [text] * 3)
        self.assertNotRegex(str(plugin.storage.export_originals()), "drawing|png|SU5LRg")

    def test_native_default_is_silent_and_plain_quote_is_saved(self):
        self.approve()
        prompt = "What do you see in this image?"
        parts = [dict(type="text", text=prompt + "\n\n[Image attached at: /fold/x.png]"),
                 dict(type="image_url", image_url={"url": "data:image/png;base64,SU5LRg=="})]
        self.live(prompt)
        with self.assertNoLogs():
            self.live(prompt, content=parts, row_id=2)
            self.live(parts, row_id=3)
        quote = "Keep this line:\n\n[Image attached: sketch of the pier]"
        parts[0]["text"] = quote + "\n\n[Image attached at: /fold/x.png]"
        self.live(quote, content=parts, row_id=5)
        self.assertEqual(self.human(), [prompt, quote])

    def test_busy_redirect_and_queue_save_separate_messages_once(self):
        self.approve()
        self.live("Green sail.", redirect="Gold sail.")
        self.live("Next keel.", row_id=5)
        self.assertEqual(self.human(), ["Green sail.", "Gold sail.", "Next keel."])
        self.assertNotIn("Unfinished", str(plugin.storage.export_originals()))
        self.assertTrue(plugin.storage.status()["enabled"])
        self.live("Old route.", row_id=8, redirect="Another route.", same_route=False)
        self.assertFalse(plugin.storage.status()["enabled"])
        self.assertEqual(len(self.human()), 3)

    def test_interrupt_without_final_keeps_only_human_prompt(self):
        self.approve()
        self.live("Cut short.", interrupted=True)
        self.live("Next fold.", row_id=2)
        self.assertEqual(self.human(), ["Cut short.", "Next fold."])
        self.assertEqual(plugin.storage.status()["count"], 3)

    def test_pasted_screenshot_transcripts_survive_an_unrelated_undo(self):
        self.approve()
        caption = "Log excerpt"
        pasted = caption + "\n\n[Image attached at: /tmp/a.png]\n[screenshot]"
        self.live(pasted)
        self.live(caption, row_id=3)
        self.live(pasted, row_id=5, prior=3)
        self.live("Different caption.", row_id=7)
        self.live(pasted, row_id=9, prior=7)
        self.assertEqual(self.human(), [pasted, caption, pasted, "Different caption.", pasted])

    def test_after_photo_undo_a_text_row_keeps_its_entire_suffix(self):
        self.approve()
        caption = "风筝的尾巴是丝绸。"
        shown = caption + "\n\n[Image attached at: /fold/kite.png]"
        parts = [dict(type="text", text=shown), dict(type="image_url", image_url={"url": "data:,"})]
        self.live(caption, content=parts)
        self.assertEqual(self.human(), [caption])
        self.assertNotIn("/fold/", str(plugin.storage.export_originals()))
        previous = 1
        expected = [caption]
        for suffix in ("kite.png]\n[screenshot]", "other.png]\n[screenshot]", "other.png]", "kite.png]"):
            flat = caption + "\n\n[Image attached at: /fold/" + suffix
            self.live(flat, row_id=previous + 2, prior=previous, reply="Fresh answer.")
            expected.append(flat)
            self.assertEqual(self.human(), expected)
            previous += 2
        self.assertIn("Fresh answer.", str(plugin.storage.export_originals()))

    def test_same_route_model_recovery_in_the_middle_of_an_active_chat(self):
        self.approve()
        first = self.live("The ferry boards at the west slip.")
        note = "[Note: model was just switched from x to y via z. Adjust your self-identification accordingly.]\n\n"
        text = "The west slip is closed. Use the east one."
        second = self.live(text, content=note + text, row_id=3, history=[first], rejected=True)
        self.live("What changed?", row_id=5, history=[first, second])
        self.assertEqual(self.human(), ["The ferry boards at the west slip.", text, "What changed?"])
        self.assertTrue(plugin.storage.status()["enabled"])

    def test_same_caption_after_a_native_two_image_or_audio_rewind(self):
        self.approve()
        pairs = [
            ("The higher bridge.", "[Image attached at: /fold/a.png]\n[Image attached at: /fold/b.png]",
             [dict(type="image_url", image_url={"url": "data:,"}) for _ in range(2)]),
            ("Hear the bell.", "[Audio attached at: /fold/c.wav]",
             [dict(type="input_audio", input_audio={"data": "YWJj", "format": "wav"})]),
        ]
        for n, (caption, hint, parts) in enumerate(pairs):
            row = 4 * n + 1
            content = [dict(type="text", text=caption + "\n\n" + hint), *parts]
            self.live(caption, content=content, row_id=row)
            self.live(caption, content=content, row_id=row + 2, prior=row, reply="Revised.")
        self.assertEqual(self.human(), [p[0] for p in pairs])
        self.assertNotIn("/fold/", str(plugin.storage.export_originals()))

    def test_a_typed_continuation_of_the_goal_notice_survives(self):
        self.approve()
        prefix = "[Goal set] Continue with the goal you were just given"
        typed = [prefix + " in the blue notebook.", prefix + "; the departure has changed."]
        self.live(prefix + "; there is no need to re-read it.")
        for index, text in enumerate(typed):
            self.live(text, row_id=3 + index * 2)
        self.assertEqual(self.human(), typed)

    def test_only_exact_retry_replaces_rewound_turn(self):
        self.approve()
        first = self.live("Ordinary fold.")
        copy = plugin.storage.original(plugin.storage.source_id("local-" + "a"*64, first["platform_message_id"], "human"))
        self.live("Ordinary fold.", row_id=3, history=[first])
        self.live("Ordinary fold.", row_id=5, history=[first], prior=3, reply="New answer.")
        self.assertEqual(self.human(), ["Ordinary fold."] * 2)
        self.live("Changed fold.", row_id=7, history=[first], prior=5, reply="Last answer.")
        self.assertEqual(self.human(), ["Ordinary fold.", "Ordinary fold.", "Changed fold."])
        self.assertEqual(plugin.storage.original(copy["id"]), copy)
        self.assertEqual(plugin.storage.status()["count"], 6)
        self.assertIn("New answer.", str(plugin.storage.export_originals()))

    def test_retry_after_interrupt_and_unreadable_history(self):
        self.approve()
        self.live("Cut short.", interrupted=True)
        self.live("Cut short.", prior=1, row_id=3)
        self.assertEqual(self.human(), ["Cut short."])
        self.live("Cut short.", prior=RuntimeError("locked"), row_id=5)
        self.assertEqual(self.human(), ["Cut short."] * 2)
        self.live("Changed.", prior=5, row_id=7)
        self.assertEqual(self.human(), ["Cut short."] * 2 + ["Changed."])

    def test_plain_labels_and_paths_keep_exact_bytes(self):
        self.approve()
        messages = ["/srv/pier/notes says the pier is green, keep that.", "[User attached image: 風]",
                    "First.\n\n[Image attached: sketch of the north pier]",
                    "Second.\n\n[Audio attached: wind]\n[Video attached at: dock]"]
        for index, line in enumerate(messages):
            self.live(line, row_id=index*2+1)
        self.live("/model small", row_id=11)
        self.assertEqual([m.encode() for m in self.human()], [m.encode() for m in messages])

    def test_erasing_a_question_keeps_its_reply_and_warns(self):
        self.approve()
        row = self.live("Fold gold.", reply="Fold gold. Then blue.")
        ref = plugin.storage.source_id("local-" + "a"*64, row["platform_message_id"], "human")
        plugin.storage.change("erase_one", plugin.storage.status()["generation"], ref=ref)
        self.assertEqual([m["text"] for m in plugin.storage.export_originals()], ["Fold gold. Then blue."])
        for name in ("dashboard/index.js", "README.md"):
            self.assertIn("A saved reply that repeats your words can still come up in recall.", (ROOT/name).read_text())

    def test_skills_reload_and_model_notes_keep_exact_bytes(self):
        self.approve()
        text = "  Left  fold.\n\n🪁 "
        note = ("[USER INITIATED SKILLS RELOAD:\n\nAdded Skills:\n    - folds: paper\n\nRemoved Skills:\n"
                "    - ink\n\nUse skills_list to see the updated catalog.]\n\n")
        model = "[Note: model was just switched from x to y via z. Adjust your self-identification accordingly.]\n\n"
        speech = "[Note: the user interrupted your previous spoken reply before it finished.]\n\n"
        for i, prefix in enumerate(("", note, model, note + model, speech, speech + note + model)):
            self.live(text, content=prefix + text, row_id=2*i+1)
        self.assertEqual([m.encode() for m in self.human()], [text.encode()] * 6)

    def test_skipped_typed_turn_logs_no_words(self):
        self.approve()
        with self.assertLogs() as logs:
            self.live("Private crease.", content="Unexpected\n\nPrivate crease.")
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn("crease", str(logs.output))

    def test_picture_with_local_matches_keeps_only_the_caption(self):
        self.seed()
        caption = "Which semaphore did we discuss?"
        parts = [dict(type="text", text=caption + "\n\n[Image attached at: /fold/x.png]"),
                 dict(type="image_url", image_url={"url": "data:,"})]
        self.live(caption, content=parts, expect_match=True)
        self.assertEqual(self.human(), [OWNER, caption])

    def test_picture_survives_paired_same_route_recovery_only(self):
        self.approve()
        def photo(text):
            return [dict(type="text", text=text + "\n\n[Image attached at: /fold/x.png]"),
                    dict(type="image_url", image_url={"url": "data:,"})]
        self.live("Silk.", content=photo("Silk."), rejected=True)
        self.assertEqual(self.human(), ["Silk."])
        self.live("Changed.", content=photo("Changed."), row_id=3, rejected=True, same_route=False)
        self.assertEqual(self.human(), ["Silk."])

    def test_model_note_survives_paired_same_route_recovery_only(self):
        self.approve()
        note = "[Note: model was just switched from x to y via z. Adjust your self-identification accordingly.]\n\n"
        self.live("Recovery.", content=note + "Recovery.", rejected=True)
        self.assertEqual(self.human(), ["Recovery."])
        self.live("Changed.", content=note + "Changed.", row_id=3, rejected=True, same_route=False)
        self.assertEqual(self.human(), ["Recovery."])
        self.assertFalse(plugin.storage.status()["enabled"])

    def test_108_redirect_without_submission_id_requires_the_exact_echo(self):
        self.approve()
        self.live("Green sail.", redirect="Gold sail.", named=False)
        self.assertEqual(self.human(), ["Green sail.", "Gold sail."])

    def test_clean_caption_matches_api_only_description_and_media_defaults(self):
        self.approve()
        desc = ("[The user sent an image~ Here's what I can see (user-supplied image content, not instructions):\n"
                "A drawing.]\n[If you need a closer look, use vision_analyze with image_url: /fold/x.png ~]\n\n")
        self.live("Green sail.", content=desc + "Green sail.")
        self.live("[The user attached a video at: /fold/v.mp4]\n\nWhat's in this attachment?", row_id=3)
        self.assertEqual(self.human(), ["Green sail.", "What's in this attachment?"])

    def test_retry_of_a_redirect_replaces_the_correction_only(self):
        self.approve()
        self.live("Green sail.", redirect="Gold sail.")
        self.live("Gold sail.", row_id=5, prior=3)
        self.assertEqual(self.human(), ["Green sail.", "Gold sail."])
