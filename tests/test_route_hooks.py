"""Synthetic completions through the native hooks, with a real temporary Brain store."""

import hashlib
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("brain_route_hooks", ROOT / "__init__.py",
                                              submodule_search_locations=[str(ROOT)])
plugin = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = plugin
SPEC.loader.exec_module(plugin)

A = "http://127.0.0.1:8745/v1"
B = "http://127.0.0.1:8746/v1"
ASK = "what did you say you’d do?"
PLEDGE = "I will repaint the miniature semaphore before the parade."
OWNER = "Which task will you personally do for the miniature semaphore?"


def completion(text):
    return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}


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
                                        register_middleware=self.hooks.__setitem__,
                                        register_tool=lambda **kw: self.tools.update({kw["name"]: kw}),
                                        redact_text=lambda text, force: text))

    def prompt(self, text, session=None):
        sid = session or "local-" + uuid4().hex * 2
        row = {"role": "user", "content": text, "platform_message_id": uuid4().hex, "timestamp": time.time()}
        turn = {"session_id": sid, "platform": "cli", "turn_id": uuid4().hex, "user_message": text,
                "sender_id": f"uid:{os.getuid()}", "conversation_history": [row]}
        self.assertIsNone(self.hooks["pre_llm_call"](**turn))
        return turn

    def dispatch(self, turn, text, *, url=A, transport=None, mode="chat_completions", attempt="req"):
        response = completion(text) if transport is None else transport
        send = Mock(return_value=response)
        self.assertIs(self.hooks["llm_execution"](
            send, session_id=turn["session_id"], platform="cli", turn_id=turn["turn_id"],
            api_request_id=attempt, provider="custom", base_url=url, api_mode=mode), response)
        send.assert_called_once_with()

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
        self.assertEqual(state["observed_route"], plugin.dispatch_route("custom", B, "chat_completions"))
        plugin.storage.change("approve_conversation", state["generation"], reviewed_route=state["observed_route"])
        failed = self.prompt(ASK)
        send = Mock(side_effect=OSError("no completion"))
        with self.assertRaisesRegex(OSError, "no completion"):
            self.hooks["llm_execution"](send, session_id=failed["session_id"], turn_id=failed["turn_id"],
                                        platform="cli", api_request_id="genuine", provider="custom",
                                        base_url=B, api_mode="chat_completions")
        send.assert_called_once_with()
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

    def test_ambiguous_tool_and_reasoning_payloads_are_never_final_utterances(self):
        self.assertIsNone(plugin.final_completion({"choices": []}, "chat_completions"))
        reply = completion(PLEDGE)
        reply["choices"][0]["message"]["tool_calls"] = [{"id": "call"}]
        self.assertIsNone(plugin.final_completion(reply, "chat_completions"))
        a = {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": PLEDGE}]}
        self.assertEqual(plugin.final_completion(a, "anthropic_messages"), hashlib.sha256(PLEDGE.encode()).digest())
        a["content"].insert(0, {"type": "thinking", "thinking": "private scratch"})
        self.assertIsNone(plugin.final_completion(a, "anthropic_messages"))
