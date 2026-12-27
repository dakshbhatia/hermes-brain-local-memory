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
        row = dict(role="user", content=text, platform_message_id=uuid4().hex, timestamp=time.time(),
                   display_metadata=data, **fields)
        turn = dict(session_id=SESSION, turn_id=uuid4().hex, platform="cli")
        self.hooks["pre_llm_call"](**turn, sender_id=OWNER, user_message=text, conversation_history=[row])
        request = dict(**turn, api_request_id="request", provider="custom", base_url="https://provider.example/v1",
                       api_mode="chat_completions", api_call_count=1)
        self.hooks["pre_api_request"](**request, retry_count=0)
        reply = dict(role="assistant", content="OK", tool_calls=[])
        self.hooks["post_api_request"](**request, finish_reason="stop", assistant_content_chars=2,
                                      assistant_tool_call_count=0,
                                      response=dict(finish_reason="stop", assistant_message=reply))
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

    def test_non_user_presentations_are_silent(self):
        with self.assertNoLogs():
            for presentation in ("notice", "other", None, False, ["user"]):
                self.turn(dict(METADATA, presentation=presentation))
                self.turn(dict(METADATA, presentation=presentation, unknown=True))
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)

    def test_ineligible_rows_are_silent(self):
        with self.assertNoLogs():
            self.turn(METADATA, display_kind="internal_notification")
            self.turn(dict(METADATA, presentation="user", gateway_input_owner=str(uuid4())))
            self.turn(dict(METADATA, presentation="user", submission_id=None))
            self.session.user_id = "somebody-else"
            self.turn(dict(METADATA, private_key=True))
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)

    def test_unrecognized_metadata_warns_once_without_saving(self):
        for data in (dict(METADATA, private_key="private value"), {"submission_id": METADATA["submission_id"]},
                     {"gateway_input_owner": METADATA["gateway_input_owner"]}):
            with self.subTest(data=data), patch.object(plugin, "_METADATA_WARNING", Lock()), self.assertLogs() as logs:
                self.turn(data)
                self.assertEqual([record.getMessage() for record in logs.records], [
                    "Brain saved nothing: this version of Hermes marks messages in a way that Brain does not know yet. "
                    "Update the Brain plugin."
                ])
                self.turn(dict(data, presentation="user"), "Second private message")
                self.assertEqual(len(logs.records), 1)
        self.assertFalse(self.storage.mock_calls or self.usage.mock_calls)
