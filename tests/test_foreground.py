"""Exercise foreground recognition and the save hooks without Hermes or a database."""

import importlib.util
import os
import sys
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4


SESSION = "local-" + "a" * 64
OWNER = f"uid:{os.getuid()}"
METADATA = {"submission_id": "c" * 32, "gateway_input_owner": "735a7251-500e-54f6-b581-0ee03013f48f"}
# What Hermes 0.23.6 to 1.1.1 puts in front of the first message after /model, with an empty line between.
MODEL_NOTE = ("[Note: model was just switched from kite-large to kite-small via Kites. "
              "Adjust your self-identification accordingly.]")
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("brain_foreground", ROOT / "__init__.py")
plugin = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {spec.name: plugin, "persistence_assembly": Mock(),
                              spec.name + ".storage": Mock(), spec.name + ".usage": Mock()}):
    spec.loader.exec_module(plugin)


class Foreground(unittest.TestCase):
    def setUp(self):
        self.storage = self.enterContext(patch.object(plugin, "storage", Mock()))
        self.usage = self.enterContext(patch.object(plugin, "usage", Mock()))
        self.session = SimpleNamespace(source="cli", user_id=OWNER, parent_session_id=None,
                                       origin=dict(platform="local", chat_type="dm", user_id=OWNER, chat_id=SESSION))
        plugin.open_persistence_reader.return_value = nullcontext(SimpleNamespace(sessions={SESSION: self.session}))
        self.hooks = {}
        plugin.register(SimpleNamespace(register_hook=self.hooks.__setitem__, register_tool=Mock(),
                                        redact_text=lambda text, force: text))
        self.route = plugin.dispatch_route("custom", "https://provider.example/v1", "chat_completions")
        self.state = dict(enabled=False, generation=1, approved_route=None, observed_route=None)
        self.storage.status.return_value = self.storage.observe_route.return_value = self.state
        self.storage.remember_turn.return_value = (None, 2)

    def turn(self, data, text="Private message", **fields):
        row = dict(dict(role="user", content=text, platform_message_id=uuid4().hex, timestamp=time.time(),
                        display_metadata=data), **fields)
        turn = dict(session_id=SESSION, turn_id=uuid4().hex, platform="cli")
        self.hooks["pre_llm_call"](**turn, sender_id=OWNER, user_message=text, conversation_history=[row])
        request = dict(**turn, api_request_id="request", provider="custom", base_url="https://provider.example/v1",
                       api_mode="chat_completions", api_call_count=1)
        self.hooks["pre_api_request"](**request, retry_count=0)
        reply = dict(role="assistant", content="OK", tool_calls=[])
        self.hooks["post_api_request"](**request, finish_reason="stop", assistant_content_chars=2,
                                      assistant_tool_call_count=0,
                                      response=dict(finish_reason="stop", assistant_message=reply))
        self.hooks["transform_llm_output"](**turn, response_text="OK")
        self.hooks["post_llm_call"](**turn, user_message=text, assistant_response="OK", conversation_history=[row, reply])

    def test_recognizes_route_before_approval_and_saves_after(self):
        for data in (METADATA, dict(METADATA, presentation="user")):
            with self.subTest(data=data), self.assertNoLogs():
                self.storage.reset_mock()
                self.state.update(enabled=False, generation=1, approved_route=None, observed_route=None)
                self.turn(data)
                self.storage.observe_route.assert_called_once_with(self.route, expected_generation=1)
                self.storage.remember_turn.assert_not_called()
                self.state.update(enabled=True, generation=2, approved_route=self.route, observed_route=self.route)
                self.turn(data)
                self.storage.remember_turn.assert_called_once()
                self.storage.remember_reply.assert_called_once()

    def approve(self):
        self.state.update(enabled=True, generation=2, approved_route=self.route, observed_route=self.route)

    def test_messages_with_known_extra_marks_are_saved_once(self):
        self.approve()
        ids = [METADATA["submission_id"], "d" * 32]
        for marks, text in (
            (dict(submission_ids=ids), "Buy the red string.\n\nThen tie the tail."),
            (dict(title_preview="A long paste"), "A long paste about kites."),
            (dict(reply_to=dict(author="assistant", excerpt="Which string?", row_id=4)), "The red one."),
            (dict(reply_expected=True), "Which string is stronger?"),
        ):
            for data in (dict(METADATA, **marks), dict(METADATA, presentation="user", **marks)):
                with self.subTest(marks=marks, data=data), self.assertNoLogs():
                    self.storage.reset_mock()
                    self.turn(data, text)
                    self.storage.remember_turn.assert_called_once()
                    self.assertEqual(self.storage.remember_turn.call_args.args[3], text)

    def test_texts_written_by_hermes_are_never_saved(self):
        self.approve()
        typed = dict(METADATA, presentation="user")
        for text in (
            "[Continuing toward your standing goal]\nGoal: name the bows",
            "[Continuing toward your standing goal — a quality gate failed]\nGoal: name the bows",
            "[Checking the blocker on your paused goal]\nGoal: name the bows",
            "[Goal set] Continue with the goal you were just given; there is no need to re-read it.",
            "[Continuing toward this kanban task — judge says it is not done yet]\nTask: name the bows",
            "[The work looks complete, but the task is still open]\nReason: the bows have names",
            "[/loop wakeup #3 — every 5m]\nRecurring task: count the bows",
            "[Heartbeat — recurring instruction, fires every 5m]\nCount the bows.",
            "[/plan — plan mode]\n\nFor this turn, you are in PLAN MODE.",
            "[/learn] The user wants you to learn a reusable skill from the request below, and save it.",
            "[/init] The user wants you to generate an AGENTS.md project-instructions file",
            "[/init] The user wants you to UPDATE the existing AGENTS.md project-instructions file",
            "Set up the 'Kite weather' automation for me (automation blueprint 'kite-weather'). Tells the wind.",
            '[IMPORTANT: The user has invoked the "kite-knots" skill, indicating they want you to follow it.]',
            '[IMPORTANT: The user has invoked the "kites" skill bundle, loading 2 skills together.]',
            "[System note: The user invoked /browser connect and connected your browser tools]",
            "[System note: private crease] keep that",
            "[Internal notification, not user input]\nThe build ended.\n\n[User message]\nThanks.",
            "[User message]\nThanks.\n\n[Internal notification, not user input]\nThe build ended.",
        ):
            joined = dict(typed, submission_ids=[METADATA["submission_id"], "d" * 32])
            for data, message in ((METADATA, text), (typed, text), (joined, text), (joined, "A typed line.\n\n" + text)):
                with self.subTest(message=message, data=data), self.assertLogs() as logs:
                    self.turn(data, message)
                    self.assertEqual([r.getMessage() for r in logs.records], ["Brain did not save this typed message."])
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)

    def test_the_content_of_an_attached_file_is_never_saved(self):
        self.approve()
        typed = "@file:note.txt What does this note say?"
        for added in ("\n\n--- Attached Context ---\n\n@file:note.txt (9 tokens)\nThe kite shop opens at nine.",
                      "\n\n--- Context Warnings ---\n- @file:nine.txt: file not found"):
            with self.subTest(added=added), self.assertNoLogs():
                self.storage.reset_mock()
                self.turn(METADATA, typed + added)
                self.storage.remember_turn.assert_called_once()
                self.assertEqual(self.storage.remember_turn.call_args.args[3], typed)
                self.assertNotIn("nine", str(self.storage.mock_calls))
        self.storage.reset_mock()
        with self.assertLogs() as logs:
            self.turn(METADATA, "--- Attached Context ---\n\nThe kite shop opens at nine.")
        self.assertEqual([r.getMessage() for r in logs.records], ["Brain did not save this typed message."])
        self.storage.remember_turn.assert_not_called()
        text = "What does --- Attached Context --- mean?\n--- Attached Context ---"
        self.turn(METADATA, text)
        self.assertEqual(self.storage.remember_turn.call_args.args[3], text)

    def test_the_line_of_a_dropped_file_is_cut_before_recall_and_save(self):
        self.approve()
        line = "[User attached file: /work/kites/plan [2] of May.txt]"
        words = "What does this note say?\n\nThe tail is red."
        with self.assertNoLogs():
            self.turn(METADATA, f"{line}\n{words}")
        self.storage.past_reply_topic.assert_called_once_with(words)
        self.storage.remember_turn.assert_called_once()
        self.assertEqual(self.storage.remember_turn.call_args.args[3], words)
        self.assertNotIn("plan [2]", str(self.storage.mock_calls))
        self.storage.reset_mock()
        with self.assertNoLogs():
            for alone in (line, f"{line}\n--- Attached Context ---\n\nUnsent.", f"{line}\n\n--- Attached Context ---\n\nThe kite shop opens at nine."):
                self.turn(METADATA, alone)
        self.assertFalse(self.storage.mock_calls)

    def test_first_message_after_a_change_of_model_is_saved_without_the_note(self):
        self.approve()
        once = MODEL_NOTE.replace("Adjust", "This override applies to the next turn only. Adjust")
        words = "The first message on the other model."
        for note, text in ((MODEL_NOTE, words), (once, words), (MODEL_NOTE, "[User attached file: /work/a.txt]\n" + words)):
            with self.subTest(note=note, text=text), self.assertNoLogs():
                self.storage.reset_mock()
                self.turn(METADATA, text, content=f"{note}\n\n{text}")
                self.storage.past_reply_topic.assert_called_once_with(words)
                self.storage.remember_turn.assert_called_once()
                self.assertEqual(self.storage.remember_turn.call_args.args[3], words)
                self.storage.remember_reply.assert_called_once()
                self.assertNotIn("kite-small", str(self.storage.mock_calls))

    def test_a_row_with_anything_else_beside_the_typed_words_is_not_saved(self):
        self.approve()
        text = "The first message on the other model."
        for content in (MODEL_NOTE, f"{MODEL_NOTE}\n{text}", f"{MODEL_NOTE} {text}", f"{MODEL_NOTE}\n\n\n{text}",
                        f"{MODEL_NOTE}\n\nMore.\n\n{text}", f"More.\n\n{MODEL_NOTE}\n\n{text}",
                        f"{MODEL_NOTE}\n\n{text} More.", f"{MODEL_NOTE}\n\n{MODEL_NOTE}\n\n{text}",
                        f"[Note: model was just switched from a to b.]\n\n{text}", f"[Note: something else.]\n\n{text}",
                        [dict(type="text", text=f"{MODEL_NOTE}\n\n{text}")], None):
            with self.subTest(content=content), self.assertLogs() as logs:
                self.turn(METADATA, text, content=content)
                self.assertEqual([r.getMessage() for r in logs.records], ["Brain did not save this typed message."])
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)

    def test_a_person_can_type_a_bracket(self):
        self.approve()
        for text in ("[/plan B] Call the harbor.", "[Heartbeat] The monitor is loud.", "[System notes] Where are they?",
                     "[Continuing toward the harbor] We tie the kite there.", "[User messages] need a new title.",
                     "[IMPORTANT: The user has left] is a bad title.", "[/loop] is a nice word.", "[x] Buy the string.",
                     "Set up the 'red' kite for me.", "Why did it say [System note: hello]?",
                     "[Goal set] by friday", "[Heartbeat monitor] reads one hundred",
                     "[User attached file: what does that mean?]", "[User attached file: /work/a.txt] is what I see.",
                     "What is this line?\n[User attached file: /work/a.txt]\nI did not type it."):
            with self.subTest(text=text), self.assertNoLogs():
                self.storage.reset_mock()
                self.turn(dict(METADATA, presentation="user"), text)
                self.storage.remember_turn.assert_called_once()
                self.assertEqual(self.storage.remember_turn.call_args.args[3], text)

    def test_rows_hermes_marks_as_its_own_are_silent(self):
        with self.assertNoLogs():
            self.turn(METADATA, display_kind="internal_notification")
            self.turn(dict(METADATA, presentation="notice"))
            self.turn(dict(METADATA, presentation="notice", unknown=True))
            self.session.user_id = "somebody-else"
            self.turn(dict(METADATA, private_key=True))
            self.turn(dict(METADATA, presentation="other"))
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)

    def test_unrecognized_metadata_warns_once_without_saving(self):
        one, two = METADATA["submission_id"], "d" * 32
        for data, fields in (
            (dict(METADATA, private_key="private value"), {}),
            ({"submission_id": one}, {}),
            ({"gateway_input_owner": METADATA["gateway_input_owner"]}, {}),
            (dict(METADATA, submission_id=None), {}),
            (dict(METADATA, submission_id="cccccccc-cccc-cccc-cccc-cccccccccccc"), {}),
            (dict(METADATA, submission_ids=[two, one]), {}),
            (dict(METADATA, submission_ids=[one, "short"]), {}),
            (dict(METADATA, submission_ids=[]), {}),
            (dict(METADATA, submission_ids=one), {}),
            (dict(METADATA, gateway_input_owner=str(uuid4())), {}),
            (dict(METADATA, gateway_input_owner=7), {}),
            (METADATA, dict(platform_message_id="7")),
            (METADATA, dict(timestamp="2026-12-27T06:00:00Z")),
            *((dict(METADATA, presentation=value), {}) for value in ("other", None, False, ["user"])),
        ):
            with self.subTest(data=data, fields=fields), patch.object(plugin, "_METADATA_WARNING", Lock()), \
                    self.assertLogs() as logs:
                self.turn(data, **fields)
                self.assertEqual([record.getMessage() for record in logs.records], [
                    "Brain saved nothing: this version of Hermes marks messages in a way that Brain does not know yet. "
                    "Update the Brain plugin."
                ])
                self.turn(data, "Second private message", **fields)
                self.assertEqual([r.getMessage() for r in logs.records[1:]], ["Brain did not save this typed message."])
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)

    def test_each_plugin_warns_on_its_own(self):
        # The hosted Brain plugin keeps its own mark on the same logger, so neither can silence the other.
        self.assertIs(vars(plugin.logging.getLogger("brain.hermes"))["_local_metadata_warning"], plugin._METADATA_WARNING)

    def test_media_headers_and_second_queued_file_line(self):
        self.approve()
        for kind, prefix in (("image", "[The user attached an image. File unavailable in this sandbox.]\n\n"),
                             ("audio", "[The user attached an audio file at: /fold/a.wav]\n\n"),
                             ("video", "[The user attached a video at: /fold/v.mp4]\n\n"), ("file", "")):
            line = prefix + f"[User attached {kind}: /fold/payload]"
            with self.subTest(kind=kind):
                self.storage.reset_mock()
                self.turn(METADATA, line)
                self.storage.remember_turn.assert_not_called()
                self.turn(METADATA, line + "\nKeep this.")
                self.assertEqual(self.storage.remember_turn.call_args.args[3], "Keep this.")
        self.turn(dict(METADATA, submission_ids=["c"*32, "d"*32]), "First.\n\n" + line + "\nLast.")
        self.assertEqual(self.storage.remember_turn.call_args.args[3], "First.\n\nLast.")

    def test_text_only_media_keeps_typed_words(self):
        self.approve()
        desc = ("[The user attached an image. Here's what it contains:\nA drawing.]\n"
                "[If you need a closer look, use vision_analyze with image_url: /fold/a.png]\n\n")
        for prefix, words in (
            ("[User attached file: /srv/plan.pdf]\n", "What's in this attachment?"),
            (desc, "What do you see in this image?"),
            (desc, "Look at this list\n\n[Image attached: sketch of the north pier]"),
            ("", "[The user attached a video at: the harbor fair]\n\nKeep this."),
            ("", "[The user attached an audio file at: the harbor fair]\n\nKeep this."),
            ("", desc.replace("/fold/a.png", "the harbor fair") + "Keep this."),
            ("", "[The user sent an image. File unavailable in this sandbox.]\n\nKeep this."),
        ):
            with self.subTest(prefix=prefix, words=words), self.assertNoLogs():
                self.storage.reset_mock()
                self.turn(METADATA, prefix + words)
                self.storage.remember_turn.assert_called_once()
                self.assertEqual(self.storage.remember_turn.call_args.args[3].encode(), words.encode())

    def test_manifest_versions(self):
        self.assertIn("version: 0.4.14\n", (ROOT / "plugin.yaml").read_text())
        self.assertIn('"version": "0.4.14"', (ROOT / "dashboard/manifest.json").read_text())

    def test_longer_goal_sentence_is_a_persons_own(self):
        self.approve()
        text = "[Goal set] Continue with the goal you were just given in the blue notebook."
        self.turn(METADATA, text)
        self.storage.remember_turn.assert_called_once()
        self.assertEqual(self.storage.remember_turn.call_args.args[3].encode(), text.encode())
