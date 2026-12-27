"""Synthetic completions through the native hooks, with a real temporary Brain store."""

import hashlib
import importlib.util
import os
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
