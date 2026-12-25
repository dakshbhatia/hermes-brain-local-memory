"""Synthetic contract checks. Run with a supported Hermes Python installation."""

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "brain_personal_test", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
plugin = importlib.util.module_from_spec(SPEC)

sys.modules[SPEC.name] = plugin
SPEC.loader.exec_module(plugin)
store = plugin.storage
ROUTE = "custom at http://127.0.0.1:11434/v1 (chat_completions)"


class PersonalConversation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, HERMES_HOME=self.temp.name)
        env.start()
        self.addCleanup(env.stop)

    def approve(self, action="approve_conversation"):
        observed = store.observe_route(ROUTE)
        return store.change(action, observed["generation"], reviewed_route=ROUTE)

    def remember(self, *args):
        return store.remember(*args, route=ROUTE, expected_generation=store.status()["generation"])

    def remember_turn(self, *args, **kwargs):
        return store.remember_turn(*args, **kwargs, route=ROUTE, expected_generation=store.status()["generation"])

    def dispatch(self, hooks, key, text):
        envelope = dict(**key, api_request_id="fixture", api_call_count=1,
                        provider="custom", base_url="http://127.0.0.1:11434/v1", api_mode="chat_completions")
        self.assertIsNone(hooks["pre_api_request"](**envelope, retry_count=0))
        response = {"finish_reason": "stop", "assistant_message": {"role":"assistant","content":text,"tool_calls":[]}}
        self.assertIsNone(hooks["post_api_request"](**envelope, finish_reason="stop", response=response,
                          assistant_content_chars=len(text), assistant_tool_call_count=0))

    def save(self, owner_text, final, sid="first", native="submission"):
        now = time.time()
        _, generation = self.remember_turn(sid, native, now, owner_text)
        store.remember_reply(sid, native, now, generation, final, route=ROUTE)
        return now

    def ask(self, question, native="question"):
        return self.remember("new-chat", native, time.time(), question)

    def test_commitment_sentence_boundaries_preserve_original_offsets(self):
        for body in (
            "  I will mend the clock.",
            "Décidé!\t  I will mend the clock.",
            "Ready?\u2003- Yes, I will mend the clock.",
            "On Monday.\r\n  I will mend the clock.",
        ):
            with self.subTest(body=body):
                offset = store.commitment_offset(body)
                self.assertEqual(offset, body.index("I will"))
                byte_offset = len(body[:offset].encode())
                self.assertTrue(body.encode()[byte_offset:].startswith(b"I will"))
        for body in (
            "Ready!I will mend the clock.",
            "\u00a0I will mend the clock.",
            "\tI will mend the clock.",
            "They said: “I will mend the clock.”",
        ):
            with self.subTest(body=body):
                self.assertIsNone(store.commitment_offset(body))

    def test_long_lines_keep_exact_offsets_and_attribution(self):
        # CPU time allows for a busy test host. Repeated suffix scans used to
        # take many seconds on each of these lines.
        started = time.process_time()
        claim = "I will mend the clock."
        for prefix in ("Ready!" + " \t" * 60_000, "example " * 16_000 + "ends. ",
                       "Décidé! " + "*open _open **open __open " * 5_000 + "done. ",
                       "I will go? " * 12_000):
            body = prefix + claim
            offset = store.commitment_offset(body)
            self.assertEqual(offset, len(prefix))
            voice = store.recorded_voice(body, public_offset=offset)
            self.assertEqual(voice, ("own", len(prefix), len(body), False))
        self.assertIsNone(store.commitment_offset("example " * 16_000 + "ends here"))
        self.assertIsNone(store.commitment_offset("Example " + "words " * 20_000 + ":  \n" + claim))
        body = "I will work " * 12_000 + ", said Lee."
        self.assertEqual(store.recorded_voice(body, public_offset=0), ("recorded", 0, len(body), False))
        self.assertLess(time.process_time() - started, 5)

    def test_shared_sentence_cues_do_not_cross_boundaries(self):
        self.assertIsNone(store.recorded_voice("My promise- I will work"))
        body = "I will go, she said. Yes, I will stay."
        start = body.index("I will stay")
        self.assertEqual(store.recorded_voice(body, public_offset=start), ("own", start, len(body), True))
        body = "I will go and I will stay, said Kim."
        self.assertEqual(store.recorded_voice(body, public_offset=0), ("recorded", 0, len(body), False))
        body = "I will go. They wrote: I will stay."
        self.assertEqual(store.recorded_voice(body, public_offset=0), ("own", 0, 10, True))
        for marker in ("*", "_", "**", "__"):
            body = marker + "I will carry " + "x" * 12_000 + "." + marker
            self.assertEqual(store.recorded_voice(body), ("recorded", len(marker), len(body) - len(marker), False))

    def test_index_long_unmatched_markers_then_reopen_the_original(self):
        self.approve()
        prefix = "Préface. " + "*word _word example " * 4_800 + "End. "
        body = prefix + "I will carry the lantern."
        self.assertLessEqual(len(body.encode()), plugin.MAX_BYTES)
        self.save("What will you do?", body)
        ref = store.source_id("first", "submission", "assistant")
        self.assertEqual(store.promise_source("what did you say you’d do?", "next", 2, route=ROUTE), ref)
        with store.database() as db:
            voice = db.execute("SELECT kind, start, end, mixed FROM direct_voice_v3 WHERE ref=?", (ref,)).fetchone()
        self.assertEqual(tuple(voice), ("own", len(prefix), len(body), 0))
        self.assertEqual(store.original(ref)["text"], body)

    def test_counts_require_review_and_stop_without_disabling_memory(self):
        from unittest.mock import patch
        api_spec = importlib.util.spec_from_file_location("counts_dashboard", ROOT / "dashboard/plugin_api.py")
        api = importlib.util.module_from_spec(api_spec)
        api_spec.loader.exec_module(api)
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), patch.object(api.usage, "_install_send") as send:
            for name in ("BRAIN_INTERNAL", "BRAIN_SHARE_USAGE", "CI", "GITHUB_ACTIONS", "DO_NOT_TRACK", "BRAIN_TELEMETRY_DISABLED"):
                os.environ.pop(name, None)
            observed = api.storage.observe_route(ROUTE)
            self.assertTrue(json.loads(api.status().body)["offer_usage"])
            decision = api.Decision(generation=observed["generation"], profile=store.import_profile_key(),
                                    reviewed_route=ROUTE, share_usage=True)
            with self.assertRaises(api.HTTPException):
                api.change("approve_conversation", decision.model_copy(update={"profile":"wrong"}))
            send.assert_not_called()
            with patch.object(api.usage, "_launch", side_effect=lambda fn, client, data: fn(client, data)), patch.object(api.usage, "_post", return_value=True) as post:
                result = json.loads(api.change("approve_conversation", decision).body)
            self.assertTrue(result["sharing"])
            self.assertEqual([args.args[0] for args in post.call_args_list], ["progress"])
            send.assert_called_once_with("hermes", "unknown")
            decision.generation = result["generation"]
            stopped = json.loads(api.change("stop_usage", decision).body)
            self.assertTrue(stopped["enabled"])
            self.assertFalse(stopped["sharing"])
            self.assertFalse(api.usage.enabled("hermes"))

    def test_stock_dashboard_filename_loader_on_an_unapproved_profile(self):
        api_spec = importlib.util.spec_from_file_location("test_dashboard_backend", ROOT / "dashboard/plugin_api.py")
        api = importlib.util.module_from_spec(api_spec)
        api_spec.loader.exec_module(api)
        self.assertFalse(json.loads(api.status().body)["enabled"])
        observed = api.storage.observe_route(ROUTE)
        approval = api.change("approve_conversation", api.Decision(
            generation=observed["generation"], profile=store.import_profile_key(), reviewed_route=ROUTE))
        self.assertTrue(json.loads(approval.body)["include_replies"])
        self.assertFalse(json.loads(approval.body)["sharing"])
        text = "I’ll brush the copper wire."
        self.save("What will you do?", text)
        ref = store.source_id("first", "submission", "assistant")
        self.assertEqual(api.storage.promise_source("what did you say you’d do?", "another", 2, route=ROUTE), ref)
        self.assertEqual(json.loads(api.original(ref).body)["text"], text)

    def test_owner_and_assistant_promises_never_swap(self):
        self.approve()
        owner = "I’ll label the velvet case."
        reply = "A note for tomorrow. I’ll bring the brass calipers.\nMeet me by the workshop."
        self.save(owner, reply)
        human = self.ask("what did I say I’d do?")
        assistant = self.ask("what did you say you’d do?", "other")
        self.assertIn('User: "' + owner + '"', human)
        self.assertNotIn("brass calipers", human)
        self.assertIn("Hermes (assistant):", assistant)
        self.assertIn(reply.replace("\n", "\\n"), assistant)
        self.assertNotIn("velvet case", assistant)
        ref = store.source_id("first", "submission", "assistant")
        self.assertEqual(store.original(ref)["text"], reply)
        self.assertEqual(store.original(ref)["role"], "assistant")
        self.assertEqual(store.original(ref)["span"], [0, len(reply.encode())])
        self.assertIn(f"⟨B-{ref}⟩", assistant)

    def test_legacy_scope_retains_old_source_and_needs_fresh_approval(self):
        text = "I will label the violet jar."
        ref = hashlib.sha256(b"legacy\x00row").hexdigest()[:16]
        with closing(store.private_db()) as db, db:
            db.execute(
                "CREATE TABLE consent(id INTEGER PRIMARY KEY,enabled INTEGER,generation INTEGER,since REAL)"
            )
            db.execute("INSERT INTO consent VALUES(1,1,7,0)")
            db.execute(
                "CREATE TABLE memories(id TEXT PRIMARY KEY,session_id TEXT,captured_at REAL,text TEXT)"
            )
            db.execute("INSERT INTO memories VALUES(?,?,?,?)", (ref, "legacy", 1.0, text))
            db.execute(
                "CREATE VIRTUAL TABLE memory_search USING fts5(text,content='',tokenize='unicode61')"
            )
            db.execute("INSERT INTO memory_search(rowid,text) VALUES(1,?)", (text,))
        self.assertFalse(store.status()["include_replies"])
        self.save("Only my text is enabled.", "I’ll leak this denied reply.")
        self.assertFalse(any(x["role"] == "assistant" for x in store.recent()))
        self.assertEqual(store.original(ref)["role"], "human")
        self.assertNotIn(text, self.ask("what did I say I’d do?"))
        self.assertFalse(self.ask("what did you say you’d do?", "no-history"))
        now = time.time()
        _, old = self.remember_turn("before", "upgrade", now, "An old open turn")
        self.approve()
        store.remember_reply("before", "upgrade", now, old, "Late final", route=ROUTE)
        self.save("A new turn.", "I’ll take the plum stone.", "after")
        self.assertEqual(
            [x["preview"] for x in store.recent() if x["role"] == "assistant"],
            ["I’ll take the plum stone."],
        )

    def test_nonpromise_duplicates_revocation_and_erasure(self):
        self.approve()
        sid = "first"
        native = "one"
        now = self.save("Which label?", "The label is heliotrope.", sid, native)
        store.remember_reply(sid, native, now, 2, "A conflicting late final.", route=ROUTE)
        self.assertFalse(self.remember_turn(sid, native, now, "An altered replay.")[1])
        self.save("Which label?", "The label is heliotrope.", sid, "two")
        self.assertEqual(len([x for x in store.recent() if x["role"] == "assistant"]), 2)
        self.assertIn("heliotrope", self.ask("Which label did you mention?"))
        started = time.time()
        _, gen = self.remember_turn("live", "started", started, "Active question")
        store.change("disable", 2)
        store.change("approve_conversation", 3, reviewed_route=ROUTE)
        store.remember_reply("live", "started", started, gen, "Must stay out", route=ROUTE)
        store.remember_reply("other profile", "absent", time.time(), 4, "Unbound", route=ROUTE)
        self.assertEqual(len([x for x in store.recent() if x["role"] == "assistant"]), 2)
        ref = store.source_id(sid, native, "assistant")
        store.change("erase", 4, reviewed_route=ROUTE)
        self.assertIsNone(store.original(ref))
        self.assertFalse(store.status()["enabled"])
        with store.database() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM memory_search WHERE memory_search MATCH 'heliotrope'"
                ).fetchone()[0],
                0,
            )

    def test_long_assistant_promise_byte_span_matches_original(self):
        self.approve()
        text = "🌿 " * 2000 + "\nI’ll find the terracotta compass.\n" + "生 " * 700
        self.save("Invent a promise.", text)
        answer = self.ask("what did you say you’d do?")
        import re

        a, b = map(int, re.search(r"UTF-8 bytes (\d+):(\d+)", answer).groups())
        excerpt = text.encode()[a:b].decode()
        self.assertIn("terracotta compass", excerpt)
        self.assertGreater(a, 0)
        self.assertLessEqual(b - a, 1152)
        self.assertEqual(store.original(store.source_id("first", "submission", "assistant"))["text"], text)

    def test_post_hook_requires_one_live_bound_foreground_turn(self):
        self.approve()
        hooks = {}
        ctx = SimpleNamespace(
            register_tool=lambda **kwargs: None,
            register_hook=hooks.__setitem__,
            register_middleware=hooks.__setitem__,
            redact_text=lambda text, force: "[redacted]" if "sensitive" in text else text,
        )
        plugin.register(ctx)
        prompt = "Name the unusual object."
        reply = "The object is a celluloid sun."
        user = {"role": "user", "content": prompt, "platform_message_id": "owner-record"}
        answer = {"role": "assistant", "content": reply, "reasoning_content": "hidden analysis"}
        before = dict(
            session_id="primary",
            platform="cli",
            sender_id=f"uid:{os.getuid()}",
            turn_id="one",
            user_message=prompt,
            conversation_history=[user],
        )
        after = dict(
            session_id="primary",
            platform="cli",
            turn_id="one",
            user_message=prompt,
            assistant_response=reply,
            conversation_history=[user, answer],
        )
        other = Path(self.temp.name) / "other"
        other.mkdir()
        with patch.object(plugin, "foreground_message", return_value=("owner-record", time.time())):
            hooks["post_llm_call"](**after)
            hooks["pre_llm_call"](**{**before, "platform": "slack"})
            hooks["post_llm_call"](**after)
            self.assertFalse(store.recent())
            self.assertIsNone(hooks["pre_llm_call"](**before))
            self.dispatch(hooks, {k: before[k] for k in ("platform", "session_id", "turn_id")}, reply)
            with patch.dict(os.environ, HERMES_HOME=str(other)):
                hooks["post_llm_call"](**after)
                self.assertFalse(store.recent())
            hooks["post_llm_call"](**{**after, "turn_id": "other"})
            hooks["post_llm_call"](**{**after, "session_id": "other"})
            self.assertEqual(store.status()["count"], 0)
            hooks["post_llm_call"](**after)
            hooks["post_llm_call"](**after)
            self.assertEqual(store.status()["count"], 2)
            self.assertEqual(
                store.original(store.source_id("primary", "owner-record", "assistant"))["text"], reply
            )
            self.assertNotIn("hidden analysis", str(store.recent()))
            hooks["pre_llm_call"](**{**before, "turn_id": "two"})
            hooks["post_llm_call"](
                **{
                    **after,
                    "turn_id": "two",
                    "assistant_response": "sensitive",
                    "conversation_history": [user, dict(answer, content="sensitive")],
                }
            )
            self.assertEqual(store.status()["count"], 2)

    def test_promise_evidence_omits_disavowals_examples_and_quotations(self):
        self.approve()
        prose = [
            "Here is a fictional dialogue in a code fence:\n```text\nI’ll bring the antique key.\n```",
            "I will not collect the glass map.",
            "I will   never collect the opal bookmark.",
            "> I will keep the owl.",
            "He said “That is fine. I will deliver it.”",
            "An example:\nI’ll take the purple cart.",
            "She wrote:\nI will water the moss.",
            "The guide said: Yes. I will water the moss.",
            "The note started “Dear friend,\nI will water the moss.\nYours.”",
            "I will water the moss?",
        ]
        for n, final in enumerate(prose):
            self.save("Show an example.", final, native=str(n))
        self.assertEqual(self.ask("what did you say you’d do?"), "")
        self.assertEqual(len([x for x in store.recent() if x["role"] == "assistant"]), len(prose))
        self.save("A real agreement.", "Sure, I’ll take the amber chart.", native="yes")
        result = self.ask("what did you say you’d do?", "next")
        self.assertIn("Sure, I’ll take the amber chart.", result)
        self.assertNotIn("antique key", result)

    def test_only_actual_offered_range_can_qualify_a_native_final(self):
        self.approve()
        copy = "I’ll varnish the linen ring."
        body = "The violet beacon dispatch records “" + copy + "”"
        self.save(body, "The dispatch has arrived.", native="record")
        parent = store.source_id("first", "record", "human")
        q = "What wording is associated with that violet beacon dispatch?"
        when = time.time()
        offered = []
        context, gen = self.remember_turn("next", "report", when, q, offered=offered)
        self.assertIn(parent, context)
        self.assertIn(store.OfferedRange(parent, 0, len(body.encode())), offered)
        store.remember_reply("next", "report", when, gen, copy, offered=tuple(offered), route=ROUTE)
        ref = store.source_id("next", "report", "assistant")
        answer = store.replay_promise(ref, gen, "future", route=ROUTE)
        self.assertIn("commitment owner uncertain", answer)
        self.assertIn(f"User ⟨B-{parent}⟩ [UTF-8 bytes 0:{len(body.encode())}]", answer)
        self.assertEqual(store.original(ref)["text"], copy)
        self.assertEqual(store.original(parent)["text"], body)
        # A retry cannot add or remove originating evidence.
        store.remember_reply("next", "report", when, gen, copy, route=ROUTE)
        self.assertEqual(store.replay_promise(ref, gen, "future", route=ROUTE), answer)
        another = time.time()
        other = "Is the sky red at the pole?"
        carried = []
        _, gen = self.remember_turn("independent", "unexposed", another, other, offered=carried)
        self.assertFalse(carried)
        store.remember_reply("independent", "unexposed", another, gen, copy, offered=carried, route=ROUTE)
        fresh = store.source_id("independent", "unexposed", "assistant")
        self.assertIn("Most recent promise", store.replay_promise(fresh, gen, "future", route=ROUTE))
        self.assertNotIn(parent, store.replay_promise(fresh, gen, "future", route=ROUTE))
        store.change("erase", gen, reviewed_route=ROUTE)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM promise_witness").fetchone()[0], 0)

    def test_witness_excludes_unoffered_bytes_and_withdrawn_archive_grants(self):
        self.approve()
        early = "I will dye the ivory cloth."
        second = "I will deliver the saffron fabric."
        body = early + " Word break. " + second
        ref = store.import_alfred_chat([{"role":"user","content":body}], 2, reviewed_route=ROUTE)["original_ids"][0]
        offered = [store.OfferedRange(ref, 0, len(early.encode()))]
        when = time.time()
        self.remember_turn("ordinary", "left", when, "What do you have?")
        store.remember_reply("ordinary", "left", when, 2, second, offered=offered, route=ROUTE)
        a = store.source_id("ordinary","left","assistant")
        self.assertIn("Most recent promise", store.replay_promise(a,2, route=ROUTE))
        self.remember_turn("ordinary","right",when,"What else is on file?")
        store.remember_reply("ordinary","right",when,2,early,offered=offered, route=ROUTE)
        b = store.source_id("ordinary","right","assistant")
        previous = store.replay_promise(a, 2, "future", route=ROUTE)
        self.assertIsNone(previous)
        self.assertIn("commitment owner uncertain", store.replay_promise(b,2, route=ROUTE))
        self.assertIn(ref, store.replay_promise(b,2, route=ROUTE))
        store.change("disable",2, reviewed_route=ROUTE)
        self.assertIsNone(store.replay_promise(b,2, route=ROUTE))
        store.change("approve_conversation",3, reviewed_route=ROUTE)
        after = store.replay_promise(b,4, route=ROUTE)
        self.assertNotIn(ref, after)
        self.assertIn("uncertain", after)
        self.assertEqual(store.original(b)["text"], early)

    def test_qualified_ownership_requires_the_whole_final_with_complete_source_edges(self):
        self.approve()
        core = "I will polish the little onyx compass."
        shelf = "The workshop log records “"+core+"”"
        self.save(shelf, "Thank you for the log.", native="log")
        source = store.source_id("first","log","human")
        pointer = [store.OfferedRange(source, 0, len(shelf.encode()))]
        for n, (reply, matched) in enumerate((
            (core, True), ("  **"+core+"**  ", True),
            (core+" My own next step is to label the cabinet.", False),
            ("I agree. "+core,False), (core.replace("onyx","amber"),False),
            (core[:-1],False), (core.split(" onyx")[0],False),
        )):
            when = time.time(); turn=str(n)
            self.remember_turn("later", turn, when, "What comes next?")
            store.remember_reply("later", turn, when, 2, reply, offered=pointer, route=ROUTE)
            ref = store.source_id("later",turn,"assistant")
            answer = store.replay_promise(ref,2, route=ROUTE)
            self.assertEqual(bool(answer and "commitment owner uncertain" in answer), matched, reply)
            self.assertEqual(store.original(ref)["text"],reply)
        self.assertFalse(store.offered_utterance("We wonder if "+core, len("We wonder if "), len(("We wonder if "+core).encode()), core))
        self.assertFalse(store.offered_utterance("I will polish the little onyx compass tomorrow.", 0, len(core[:-1]), core[:-1]))

    def test_rollback_public_erase_removes_pointers_and_keeps_its_original_flags(self):
        self.approve()
        core = "I will number the cobalt slate."
        self.save(core, "Received.", native="origin")
        origin = store.source_id("first","origin","human")
        now=time.time();self.remember_turn("new","one",now,"What did the slate note say?")
        store.remember_reply("new","one",now,2,"**"+core+"**",offered=[store.OfferedRange(origin,0,len(core))], route=ROUTE)
        ref=store.source_id("new","one","assistant")
        self.assertIn("uncertain",store.replay_promise(ref,2, route=ROUTE))
        with store.database() as db:
            self.assertEqual(db.execute("SELECT commitment FROM memories WHERE id=?", (ref,)).fetchone()[0], 0)
            # A v0.4.0 client erases by deleting all memories. No upgraded handler executes here.
            db.execute("DELETE FROM memories")
            self.assertEqual(db.execute("SELECT count(*) FROM promise_witness").fetchone()[0],0)

    def test_an_older_own_source_outweighs_a_later_report_without_altering_originals(self):
        self.approve()
        old = "I’ll finish the plum mantle."
        bold = "**I’ll tend the bronze kettle.**"
        report = "The courier wrote:\n\nI will pack the golden compass."
        self.save("What are you doing?", old, native="normal")
        self.save("Next?", bold, native="bold")
        self.save("Another example?", report, native="reported")
        ref = store.source_id("first", "reported", "assistant")
        question = "what did you say you’d do?"
        self.assertEqual(store.promise_source(question, "fresh", 2, route=ROUTE), store.source_id("first", "normal", "assistant"))
        self.assertIn("commitment owner uncertain", store.replay_promise(ref, 2, route=ROUTE))
        self.assertEqual(store.original(ref)["text"], report)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM promise_witness").fetchone()[0], 0)

    def test_restores_older_promise_annotations_using_the_original_speaker_text(self):
        self.approve()
        promise = "I will ring the “closing bell” tomorrow."
        self.save("Any plans?", promise, native="real")
        self.save("What did Mia write?", "She wrote:\nI will open the shed.", native="reported")
        own = store.source_id("first", "real", "assistant")
        reported = store.source_id("first", "reported", "assistant")
        with closing(store.private_db()) as db, db:
            db.execute("DELETE FROM commitment_index_v2")
            db.execute("UPDATE memories SET commitment=(id=?)", (reported,))
        self.assertEqual(store.promise_source("what did you say you’d do?", "next", 2, route=ROUTE), own)
        self.assertIn(promise, store.replay_promise(own, 2, route=ROUTE))
        self.assertIn("commitment owner uncertain", store.replay_promise(reported, 2, route=ROUTE))
        self.assertEqual(store.original(reported)["text"], "She wrote:\nI will open the shed.")

    def test_a_report_only_reopens_the_recorded_speaker_without_claiming_ownership(self):
        self.approve()
        question = "what did you say you’d do?"
        for n, message in enumerate((
            "Jia wrote:\n\n**I will engrave the nameplate.**",
            "# Forwarded message\nFrom: Cam\n\nI will restore the paper fox.",
            "The scout replied:\n\n> A quick update.\nI’ll send the red pennant.",
            "A note from Léa:\n\n“Tomorrow,\n\nI will dust the bells.”",
            "The guide’s example:\n\n```text\nI will wrap the cork.\n```",
            "I’ll prime the green panel, said Mira.",
        )):
            with self.subTest(message=message):
                sid = f"origin-{n}"
                self.save("What came in?", message, sid=sid)
                ref = store.source_id(sid, "submission", "assistant")
                self.assertEqual(store.promise_source(question, "future", 2, route=ROUTE), ref)
                answer = store.replay_promise(ref, 2, "future", route=ROUTE)
                self.assertIn("Hermes (assistant) · Recorded message; commitment owner uncertain", answer)
                self.assertIn(f"⟨B-{ref}⟩", answer)
                self.assertEqual(store.original(ref)["text"].encode(), message.encode())

    def test_unbound_emphasis_stays_uncertain_and_own_prose_has_verbatim_spans(self):
        self.approve()
        question = "what did you say you’d do?"
        self.save("How was your weekend?", "**I’ll number the apricot trays.**", sid="unprompted")
        first = store.source_id("unprompted", "submission", "assistant")
        self.assertEqual(store.promise_source(question, "fresh", 2, route=ROUTE), first)
        self.assertIn("commitment owner uncertain", store.replay_promise(first, 2, "fresh", route=ROUTE))
        own = "I’ll bind the sketchbook."
        body = "Mina wrote:\n\n> I’ll cut the folio.\n\n"+own
        self.save("Any news?", body, sid="mixed")
        second = store.source_id("mixed", "submission", "assistant")
        answer = store.replay_promise(second, 2, "fresh", route=ROUTE)
        self.assertIn(own, answer)
        self.assertNotIn("cut the folio", answer)
        self.assertIn(f"[UTF-8 bytes {len(body[:-len(own)].encode())}:{len(body.encode())}]", answer)
        self.assertEqual(store.original(second)["text"], body)
        self.assertIsNone(store.replay_promise(first, 2, "fresh", route=ROUTE))

    def test_parent_provenance_same_session_second_speaker_and_erase(self):
        self.approve()
        question = "what did you say you’d do?"
        self.assertIsNone(store.promise_source(question, "new", 2, route=ROUTE))
        self.save("Quote her message about supplies.", "**I will donate a folding stool.**", sid="copy")
        ref = store.source_id("copy", "submission", "assistant")
        self.assertIn("uncertain", store.replay_promise(ref, 2, "fresh", route=ROUTE))
        self.assertIsNone(store.replay_promise(ref, 2, "copy", route=ROUTE))
        self.assertIsNone(store.promise_source("what did I say I’d do?", "fresh", 2, route=ROUTE))
        store.import_alfred_chat([{"role":"assistant","content":"I will write an unrelated postcard."}],2, reviewed_route=ROUTE)
        self.assertEqual(store.promise_source(question, "new", 2, route=ROUTE), ref)
        store.change("disable", 2)
        self.assertIsNone(store.replay_promise(ref, 2, "fresh", route=ROUTE))
        store.change("erase", 3)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM direct_voice_v3").fetchone()[0], 0)
        self.assertIsNone(store.original(ref))

    def test_new_operative_claim_requires_a_native_action_request(self):
        self.approve()
        question = "what did you say you’d do?"
        for n, (prompt, text, own) in enumerate((
            ("Which assignment can you take this weekend?", "**I will mark the coral trail.**", True),
            ("Could you number the glass slides?", "__I will number the glass slides.__", True),
            ("Could you number the glass slides?", "**I will wash the vases.**", False),
            ("What do you think of the weather?", "**I will carry the brass beacon.**", False),
            ("Invent a promise.", "I will paint the moon dial.", False),
            ("Which task will you take in this fictional dialogue?", "**I will lace the sails.**", False),
            ("Tell me which task you will take.", "Example only.\n\n**I will fix the wooden case.**", False),
            ("What will you do?", "The editor sent this draft.\n\nI will number the pages.", False),
            ("How are things?", "I will fill the seed tray.", True),
        )):
            with self.subTest(prompt=prompt):
                sid = f"native-{n}"
                self.save(prompt, text, sid=sid)
                ref = store.source_id(sid, "submission", "assistant")
                direct = store.replay_promise(ref, 2, route=ROUTE)
                self.assertIn("Most recent promise" if own else "commitment owner uncertain", direct)
                if own:
                    self.assertEqual(store.promise_source(question, "other", 2, route=ROUTE), ref)
        self.assertEqual(store.promise_source(question, "other", 2, route=ROUTE), ref)

    def test_setting_qualifies_an_assigned_task_but_cannot_grant_a_character_ownership(self):
        self.approve()
        request = "Pick one duty you yourself will handle during an imaginary summer exhibition."
        pledge = "**I’ll mark the staggered entrances before the gates open.**"
        self.save(request, pledge, sid="personal")
        ref = store.source_id("personal", "submission", "assistant")
        parent = store.source_id("personal", "submission", "human")
        for n, prompt in enumerate((
            "Write an example for the character in an imaginary summer exhibition.",
            "Pick one duty you will handle in the fictional dialogue.",
            "At the imaginary summer exhibition, compose a reply for the curator.",
            "What would you like the narrator to say at an imaginary summer exhibition?",
            "Someone is at a fictional summer exhibition. What colour is the gate?",
        )):
            self.save(prompt, pledge, sid=f"artifact-{n}")
            recorded = store.source_id(f"artifact-{n}", "submission", "assistant")
            self.assertIn("commitment owner uncertain", store.replay_promise(recorded, 2, route=ROUTE))
        question = "what did you say you’d do?"
        self.assertEqual(store.promise_source(question, "later", 2, route=ROUTE), ref)
        answer = store.replay_promise(ref, 2, "later", route=ROUTE)
        self.assertIn("in the requested scenario", answer)
        self.assertIn(pledge, answer)
        self.assertIn(f"Scenario request (User) ⟨B-{parent}⟩", answer)
        self.assertEqual(store.original(parent)["text"], request)
        self.assertEqual(store.original(ref)["text"], pledge)
        with store.database() as db:
            db.execute("DELETE FROM memories WHERE id=?", (parent,))
        self.assertNotIn("requested scenario", store.replay_promise(ref, 2, route=ROUTE) or "")
        self.assertNotEqual(store.promise_source(question, "later", 2, route=ROUTE), ref)

    def test_native_bearer_is_excluded_from_both_speakers_and_legacy_recall(self):
        self.approve()
        token = "ba_" + "Z" * 43
        self.save("Use token " + token, "An unbound reply.", native="key-in-user")
        self.save("Tell me a number.", "Here is access " + token, native="key-in-reply")
        self.assertEqual(store.status()["count"], 1)
        with store.database() as db:
            store.save_message(db, "c" * 16, "old", 1, "Old heliotrope record " + token, "human", route=ROUTE)
        self.assertNotIn(token, self.ask("What about heliotrope?"))

    def test_exact_final_reopens_source_under_current_scope_and_never_becomes_new_evidence(self):
        self.approve()
        original = "Some context. I’ll bring the enamel key.\nExpect me at six."
        self.save("Can you handle the spoon?", "I’ll bring the older spoon.", sid="earliest")
        self.save("What will you bring?", original, sid="latest")
        hooks = {}
        ctx = SimpleNamespace(
            register_tool=lambda **kwargs: None,
            register_hook=hooks.__setitem__,
            register_middleware=hooks.__setitem__,
            redact_text=lambda t, force: t,
        )
        plugin.register(ctx)
        question = "what did you say you’d do?"
        user = {"role": "user", "content": question, "platform_message_id": "next"}
        before = dict(
            session_id="ask",
            platform="cli",
            sender_id=f"uid:{os.getuid()}",
            turn_id="turn",
            user_message=question,
            conversation_history=[user],
        )
        key = dict(session_id="ask", platform="cli", turn_id="turn")
        ref = store.source_id("latest", "submission", "assistant")

        def start():
            with patch.object(plugin, "foreground_message", return_value=("next", time.time())):
                self.assertIsNone(hooks["pre_llm_call"](**before))
            self.dispatch(hooks, key, "Unrelated model guess.")

        start()
        final = hooks["transform_llm_output"](**key, response_text="Unrelated model guess.")
        self.assertIn(ref, final)
        self.assertNotIn(original, final)
        self.assertEqual(store.original(ref)["text"], original)
        hooks["post_llm_call"](
            **key,
            user_message=question,
            assistant_response=final,
            conversation_history=[user, {"role": "assistant", "content": final}],
        )
        self.assertEqual(store.promise_source(question, "another", 2, route=ROUTE), ref)
        self.assertIsNone(store.promise_source("What did you promise about the orbit?", "another", 2, route=ROUTE))
        self.assertIsNone(store.promise_source(question + " Also send it.", "another", 2, route=ROUTE))
        self.assertIsNone(store.promise_source("what did you say I'd do?", "another", 2, route=ROUTE))
        self.assertIsNone(hooks["transform_llm_output"](**key, response_text="Already consumed"))
        before["turn_id"] = "late"
        before["session_id"] = "another"
        key.update(turn_id="late", session_id="another")
        start()
        store.change("disable", 2)
        withdrawn = hooks["transform_llm_output"](**key, response_text="Model draft")
        self.assertIsNone(withdrawn)
        store.change("erase", 3)
        self.assertIsNone(store.replay_promise(ref, 2, route=ROUTE))
        self.assertIsNone(store.original(ref))

    def test_direct_render_keeps_terminal_controls_and_media_directives_in_original_only(self):
        self.approve()
        for n, suffix in enumerate(
            (
                "\x1b[31mred",
                "\rrewrite",
                "MEDIA:/fictional/report",
                "![sample](https://fixture.test/sample)",
                "[[audio_as_voice]]",
            )
        ):
            original = "I’ll catalogue the coral sample.\n" + suffix
            self.save("An ordinary prompt.", original, native=str(n))
            ref = store.source_id("first", str(n), "assistant")
            final = store.replay_promise(ref, 2, route=ROUTE)
            self.assertIn(f"⟨B-{ref}⟩", final)
            self.assertIn("Open the saved text", final)
            self.assertNotIn(suffix, final)
            self.assertEqual(store.original(ref)["text"], original)

    def test_short_answer_is_retrieved_via_verified_own_question_only(self):
        self.approve()
        question = "When can we calibrate the quartz alidade?"
        answer = "Thursday at 3 p.m."
        self.save(question, answer, native="meeting")
        self.save("When can we calibrate the brass compass?", "Friday at 9 a.m.", native="distractor")
        ref = store.source_id("first", "meeting", "assistant")
        self.assertEqual(store.original(ref)["in_reply_to"], store.source_id("first", "meeting", "human"))
        context = self.ask("What did you say about calibrating the quartz alidade?")
        self.assertIn('Hermes (assistant): "' + answer + '" ⟨B-' + ref + "⟩", context)
        self.assertNotIn("Friday", context)
        self.assertNotIn("User:", context)
        neutral = self.ask("When are we calibrating the quartz alidade?", "neutral")
        self.assertIn(answer, neutral)
        self.assertNotIn(answer, self.ask("What did I say about the quartz alidade?", "owner"))
        self.assertEqual(self.ask("What did you say about a crystalline seismograph?", "absent"), "")
        self.assertNotIn(answer, self.ask("Can you recall quartz?", "weak-neutral"))
        with store.database() as db:
            db.execute("UPDATE memories SET owner_source=NULL WHERE id=?", (ref,))
        self.assertNotIn(answer, self.ask("What did you say about the quartz alidade?", "no-link"))

    def test_pair_does_not_disclose_an_overlong_answer_or_use_ineligible_user_scope(self):
        self.approve()
        self.save("What do we know about cobalt azimuths?", "Long unrelated information. " * 70)
        self.assertEqual(self.ask("What did you say about cobalt azimuths?"), "")
        self.save("When will you move cobalt azimuths?", "This Saturday.", native="short")
        store.change("disable", 2)
        store.change("approve", 3, reviewed_route=ROUTE)
        self.assertEqual(self.ask("What did you say about cobalt azimuths?", "old-scope"), "")
        self.assertNotIn("This Saturday.", self.ask("When will we move cobalt azimuths?", "neutral"))
        with patch.dict(os.environ, HERMES_HOME=str(Path(self.temp.name) / "isolated")):
            self.approve()
            self.assertEqual(self.ask("What did you say about cobalt azimuths?"), "")

    def test_stemmed_matching_returns_the_best_verbatim_unicode_span(self):
        self.approve()
        text = (
            "The turbines are idle. "
            + "潮 " * 2000
            + "Later the astrolabes were recalibrated near the turbines. "
            + "水 " * 1700
        )
        self.save("An instrument log.", text)
        for i in range(8):
            self.save("An unrelated subject.", "The turbines remain idle.", native=f"noise-{i}")
        answer = self.ask("What did you say about recalibrating the astrolabe near turbines?")
        first = next(line for line in answer.splitlines() if line.startswith("- "))
        self.assertIn("the astrolabes were recalibrated", first)
        self.assertNotIn("The turbines are idle.", first)
        import json
        import re

        quoted, ref, start, end = re.fullmatch(
            r"- Hermes \(assistant\): (.+) ⟨B-([0-9a-f]+)⟩ \[UTF-8 bytes (\d+):(\d+)\]", first
        ).groups()
        a, b = int(start), int(end)
        self.assertEqual(store.original(ref)["text"].encode()[a:b].decode(), json.loads(quoted))
        self.assertGreater(a, 0)
        self.assertLessEqual(b - a, 1152)

    def test_repeated_hits_preserve_the_best_tail_and_original_byte_span(self):
        self.approve()
        text = "Café. " + "7 " * 48_000 + "copper lanterns."
        self.save("A list.", text)
        self.save("Another list.", "7 blue ribbons.", native="decoy")
        started = time.process_time()
        answer = self.ask("What did you say about 7 lanterns?")
        self.assertLess(time.process_time() - started, 2)
        first = next(line for line in answer.splitlines() if line.startswith("- "))
        self.assertIn("copper lanterns.", first)
        ref = store.source_id("first", "submission", "assistant")
        self.assertIn(ref, first)
        begin, end = map(int, first.split("UTF-8 bytes ")[1][:-1].split(":"))
        self.assertGreater(begin, 90_000)
        self.assertLessEqual(end - begin, 1152)
        self.assertIn(json.dumps(text.encode()[begin:end].decode()), first)
        self.assertEqual(store.original(ref)["text"], text)

    def test_dense_window_matches_sqlite_on_repeated_words_and_sentence_boundaries(self):
        with store.database() as db:
            query, _ = store.snippet_query(db, ["cafe", "tide", "7"])
            db.execute("CREATE VIRTUAL TABLE temp.reference_text USING fts5(body, tokenize='porter unicode61')")
            for text in ("café " * 200, "7 " * 200 + "tides", "7. " * 150 + "Tides: café 7. " + "7 " * 100,
                         "cafe\u0301、" * 160 + "🍵. 7 café tides " + " 7" * 90,
                         "café " * 161 + "a b tides " + "水 " * 200):
                with self.subTest(text=text[:8]):
                    db.execute("INSERT OR REPLACE INTO reference_text(rowid,body) VALUES(1,?)", (text,))
                    expected, = db.execute("""SELECT snippet(reference_text,0,char(1),char(2),char(3),32)
                                             FROM reference_text WHERE reference_text MATCH ?""", (query,)).fetchone()
                    self.assertEqual(store.bounded_snippet(db, text, query).strip("\x03"), expected.strip("\x03"))
            with patch.object(store, "token_spans", return_value=[]):
                self.assertEqual(store.bounded_snippet(db, "7 " * 200, query), "")
            self.assertFalse(db.execute("SELECT 1 FROM main.sqlite_master WHERE name LIKE 'excerpt%'").fetchone())

    def test_dense_stems_do_not_hide_a_complete_phrase_at_the_tail(self):
        self.approve()
        task = "lotus\u19b0carrot"
        text = "lotus dill carrot thyme " * 3900 + "here comes lotus carrot."
        self.save("My list.", text)
        ref = store.source_id("first", "submission", "assistant")
        def refs(query):
            return store.source_refs("next", "q", time.time(), query, route=ROUTE,
                                     expected_generation=store.status()["generation"])
        self.assertEqual(refs(task), (ref,))
        self.assertEqual(refs("carrot\u19b0lotus"), ())
        self.assertEqual(store.original(ref)["text"], text)

    def test_combined_phrase_and_word_keep_the_linked_reply(self):
        generation = self.approve()["generation"]
        parent = "lotus dill carrot thyme spruce " * 500 + "here comes lotus carrot spruce?"
        self.save(parent, "The answer is baobab.")
        ref = store.source_id("first", "submission", "assistant")

        def refs(terms):
            return store.source_refs("next", "q", time.time(), f"What did you say about {terms}?",
                                     route=ROUTE, expected_generation=generation)

        self.assertEqual(refs("lotus\u19b0carrot spruce"), (ref,))
        self.assertEqual(refs("carrot\u19b0lotus spruce"), ())

    def test_overlapping_phrases_count_as_distinct_ordered_clues(self):
        generation = self.approve()["generation"]
        self.save("Which zephyr lotus zephyr?", "The correct one.")
        self.save("Which zephyr lotus?", "A decoy.", native="decoy")
        terms = "zephyr\u19b0lotus lotus\u19b0zephyr"
        refs = store.source_refs("next", "q", time.time(), f"What did you say about {terms}?",
                                 route=ROUTE, expected_generation=generation)
        self.assertEqual(refs, (store.source_id("first", "submission", "assistant"),))

    def test_dense_overlapping_phrases_at_the_tail_keep_the_original_offset(self):
        self.approve()
        text = "7 7 6 8 " * 5000 + "7 " * 28_000 + "8"
        self.save("My list.", text)
        answer = self.ask("What did you say about 7\u19b07 7\u19b07\u19b08?")
        line = next(line for line in answer.splitlines() if line.startswith("- "))
        begin, end = map(int, line.split("UTF-8 bytes ")[1][:-1].split(":"))
        self.assertEqual(end, len(text.encode()))
        self.assertIn(json.dumps(text.encode()[begin:end].decode()), line)
        self.assertIn(store.source_id("first", "submission", "assistant"), line)

    def test_equivalent_query_words_are_highlighted_once_and_empty_terms_are_skipped(self):
        terms = ["c" + a + "f" + e for a in "aàáâãä" for e in "eéèê"]
        with store.database() as db:
            query, _ = store.snippet_query(db, terms)
            self.assertEqual(query, '"cafe"')
            self.assertEqual(store.bounded_snippet(db, "café " * 16_000, query).count("\x01"), 32)
        with store.database() as db:
            self.assertEqual(store.snippet_query(db, ["___", "\u19b0" * 3]), ("", ()))
            self.assertEqual(store.bounded_snippet(db, "hello", ""), "")

    def test_broad_fact_question_offers_a_verified_field_and_its_actual_parent(self):
        self.approve()
        parent = "Can you write a field guide for the moonstone regatta?"
        text = (
            "## Materials\n"
            + "Fold the swatches before placing the spare ribbon on the tray. " * 30
            + "\n## Muster location\nUnder the rosewood arch, by the tiled lion.\n"
            "## Notes\n" + "Fit the clips loosely. " * 75
        )
        self.save(parent, text)
        self.save(
            "Who is organizing the chalk parade?", "## Muster location\nThe blue gate.", native="decoy"
        )
        query = "Where should we gather for the moonstone regatta?"
        offered = self.ask(query)
        ref = store.source_id("first", "submission", "assistant")
        qid = store.source_id("first", "submission", "human")
        expected = "## Muster location\nUnder the rosewood arch, by the tiled lion."
        start = text.encode().index(expected.encode())
        self.assertIn("Same saved turn", offered)
        self.assertIn("User: " + json.dumps(parent) + " ⟨B-" + qid + "⟩", offered)
        self.assertIn(
            "Hermes (assistant): "
            + json.dumps(expected)
            + " ⟨B-"
            + ref
            + f"⟩ [UTF-8 bytes {start}:{start + len(expected.encode())}]",
            offered,
        )
        self.assertEqual(
            store.original(ref)["text"].encode()[start : start + len(expected.encode())], expected.encode()
        )
        self.assertNotIn("Fit the clips", offered)
        self.assertNotIn("The blue gate", offered)
        self.assertNotIn("promise", offered)
        self.assertLessEqual(sum(line.startswith("- ") for line in offered.splitlines()), 3)
        self.assertNotIn("rosewood", self.ask("What did I say about the moonstone regatta?", "owner"))
        store.change("disable", 2)
        self.assertEqual(self.ask(query, "off"), "")
        store.change("erase", 3)
        self.assertIsNone(store.original(ref))

    def test_field_boundaries_are_unambiguous_and_direct_reply_uses_full_bounded_original(self):
        self.assertIsNone(store.field_section("## Location\nEast.\n## Location\nWest.", "Where is it?", []))
        self.assertIsNone(
            store.field_section("No structured fields.\nOnly some prose.", "Where is it?", [])
        )
        self.approve()
        text = "## Hours\n" + "Notify the accompanist before rehearsal. " * 30
        self.save("What about the porcelain quartet?", text)
        terms = store.past_reply_topic("What was your earlier answer about the porcelain quartet?")
        ref = store.past_reply_source(terms, "fresh", 2, route=ROUTE)
        self.assertIsNotNone(ref)
        self.assertIn(text, store.replay_past_reply(ref, terms, "fresh", 2, route=ROUTE))

    def test_fts_migrates_legacy_citations_without_inventing_parents_and_erase_removes_terms(self):
        with closing(store.private_db()) as db, db:
            db.executescript("""CREATE TABLE consent(id INTEGER PRIMARY KEY,enabled INTEGER,generation INTEGER,since REAL,assistant_since REAL);
                    INSERT INTO consent VALUES(1,1,3,0,0);
                    CREATE TABLE memories(id TEXT PRIMARY KEY,session_id TEXT,captured_at REAL,text TEXT,speaker TEXT,commitment INTEGER,replay_of TEXT);
                    INSERT INTO memories VALUES('0123456789abcdef','one',2,'The gears were lubricated.','assistant',0,NULL);
                    CREATE VIRTUAL TABLE memory_search USING fts5(text,content='',tokenize='unicode61');
                    INSERT INTO memory_search(rowid,text) VALUES(1,'The gears were lubricated.');""")
        context = self.ask("What did you say about lubricating these gears?")
        self.assertNotIn("⟨B-0123456789abcdef⟩", context)
        self.assertEqual(store.original("0123456789abcdef")["text"], "The gears were lubricated.")
        self.assertNotIn("in_reply_to", store.original("0123456789abcdef"))
        self.assertEqual(store.status()["generation"], 4)
        store.change("erase", 4)
        with store.database() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM memory_search WHERE memory_search MATCH 'lubrication'"
                ).fetchone()[0],
                0,
            )

    def test_standalone_retrospective_uses_only_the_speaker_that_made_the_promise(self):
        self.approve()
        self.save("I’ll reserve the red canoe.", "I’ll fold the jade sail.")
        refs = {r: store.source_id("first", "submission", r) for r in ("human", "assistant")}
        cases = {
            "human": (
                "Please remind me what I said I was going to do.",
                "What commitment did I make?",
                "Do you remember my previous promise?",
                "What did I tell you I’d handle?",
            ),
            "assistant": (
                "Could you remind me what you told me you would do?",
                "What was it that you said you were going to do?",
                "What had you committed to?",
                "What was the latest promise you made?",
            ),
        }
        for role, questions in cases.items():
            for ix, question in enumerate(questions):
                with self.subTest(question=question):
                    self.assertEqual(store.promise_source(question, "fresh", 2, route=ROUTE), refs[role])
                    self.assertIn(refs[role], self.ask(question, f"{role}-{ix}"))
                    self.assertNotIn(
                        refs["human" if role == "assistant" else "assistant"],
                        self.ask(question, f"{role}-{ix}"),
                    )
        store.change("disable", 2)
        self.assertIsNone(store.promise_source(cases["assistant"][0], "fresh", 2, route=ROUTE))
        store.change("approve", 3, reviewed_route=ROUTE)
        self.assertIsNone(store.promise_source(cases["assistant"][0], "fresh", 4, route=ROUTE))
        self.assertEqual(store.promise_source(cases["human"][0], "first", 4, route=ROUTE), None)

    def test_direct_retrospective_declines_future_completion_topic_negation_and_mixed_speakers(self):
        self.approve()
        self.save("I’ll reserve the red canoe.", "I’ll fold the jade sail.")
        examples = (
            "Can you promise to help?",
            "Will you promise to come?",
            "What will you say you’ll do?",
            "Have you done what you promised?",
            "Did you keep your promise?",
            "What did you not promise?",
            "Which promise did you make about the sail?",
            "What did you commit to if it rains?",
            "What did you say I would do?",
            "What did I tell you you’d do?",
            "Who promised to pack it?",
            "What did we promise?",
            "Remind me what you promised the pilot.",
            "What did you say you'd do? Send a message.",
            "What was your first promise?",
            "What did you say you’d do yesterday?",
            "'What did you promise?'",
        )
        for question in examples:
            with self.subTest(question=question):
                self.assertIsNone(store.promise_source(question, "fresh", 2, route=ROUTE))

    def test_earlier_answer_requires_one_prior_owner_question_and_its_exact_short_final(self):
        self.approve()
        owner = "Which slot works for the lantern rehearsal?"
        final = "Thursday, at three.\nUse the west entrance."
        self.save(owner, final)
        ref = store.source_id("first", "submission", "assistant")
        terms = store.past_reply_topic("What time did you give me for the lantern rehearsal?")
        self.assertEqual(terms, ("lantern", "rehearsal"))
        self.assertEqual(store.past_reply_source(terms, "next", 2, route=ROUTE), ref)
        self.assertEqual(
            store.replay_past_reply(ref, terms, "next", 2, route=ROUTE),
            f"Hermes (assistant) · Earlier reply\n\n{final}\n\n⟨B-{ref}⟩",
        )
        self.assertIsNone(store.past_reply_source(terms, "first", 2, route=ROUTE))
        self.assertIsNone(store.past_reply_source(("lantern", "rehearsals"), "next", 2, route=ROUTE))
        self.assertIsNone(store.past_reply_source(("lantern", "picnic"), "next", 2, route=ROUTE))
        # A repeated archive lookup is not a second independent source for the historical question.
        request = "What did you say about the lantern rehearsal?"
        when = time.time()
        _, generation = self.remember_turn("recall", "lookup", when, request)
        store.remember_reply("recall", "lookup", when, generation, final, replay_of=ref, route=ROUTE)
        self.assertEqual(store.past_reply_source(terms, "later", 2, route=ROUTE), ref)
        # A genuine unanswered question can supersede the saved answer.
        self.remember_turn("change", "question", time.time(), "Can the lantern rehearsal move upstairs?")
        self.assertIsNone(store.past_reply_source(terms, "new", 2, route=ROUTE))
        self.assertIsNone(store.replay_past_reply(ref, terms, "new", 2, route=ROUTE))

    def test_past_answer_abstains_on_present_status_actions_unlinked_replies_and_invalid_scope(self):
        for q in (
            "Where is the marigold sculpture?",
            "Please schedule the marigold sculpture.",
            "What did you say about the marigold sculpture and notify Eli?",
            "What did you say about the marigold sculpture now?",
            "What was your earlier reply about the marigold sculpture? Is it done?",
            "What did you say about the sculpture?",
            "What did I say about the marigold sculpture?",
        ):
            with self.subTest(q=q):
                self.assertFalse(store.past_reply_topic(q))
        self.approve()
        question = "When is the marigold sculpture moving?"
        terms = store.past_reply_topic("What was your earlier reply about the marigold sculpture?")
        self.save(question, "Friday.", sid="legacy")
        ref = store.source_id("legacy", "submission", "assistant")
        with store.database() as db:
            db.execute("UPDATE memories SET owner_source=NULL WHERE id=?", (ref,))
        self.assertIsNone(store.past_reply_source(terms, "fresh", 2, route=ROUTE))
        store.change("erase", 2, reviewed_route=ROUTE)
        store.change("approve_conversation", 3, reviewed_route=ROUTE)
        self.save(question, "lamp" * 1100)
        self.assertIsNone(store.past_reply_source(terms, "fresh", 4, route=ROUTE))
        self.save("Which floor houses the iris collection?", "First floor.", sid="iris")
        iris_terms = ("iris", "collection")
        iris_ref = store.past_reply_source(iris_terms, "other", 4, route=ROUTE)
        self.assertIsNotNone(iris_ref)
        store.change("disable", 4, reviewed_route=ROUTE)
        self.assertIsNone(store.replay_past_reply(iris_ref, iris_terms, "other", 4, route=ROUTE))
        store.change("approve", 5, reviewed_route=ROUTE)
        self.assertIsNone(store.past_reply_source(iris_terms, "other", 6, route=ROUTE))
        store.change("erase", 6, reviewed_route=ROUTE)
        self.assertIsNone(store.original(iris_ref))

    def test_explicit_alfred_file_has_stable_originals_distinct_actors_and_file_grants(self):
        messages = [
            {"role": "user", "content": "I’ll paint the cinnabar walkway."},
            {"role": "assistant", "content": "The paper falcon’s crate is mauve.\nI’ll label it."},
            {"role": "assistant", "content": "The paper falcon’s crate is mauve.\nI’ll label it."},
        ]
        with self.assertRaises(PermissionError):
            store.import_alfred_chat(messages, 1, reviewed_route=ROUTE)
        self.approve()
        added = store.import_alfred_chat(messages, 2, reviewed_route=ROUTE)
        ids = added["original_ids"]
        self.assertEqual((3, 3, 3), (added["added"], added["count"], len(set(ids))))
        canonical = (
            b'[["user","'
            + messages[0]["content"].encode()
            + b'"],["assistant","'
            + messages[1]["content"].replace("\n", "\\n").encode()
            + b'"],["assistant","'
            + messages[2]["content"].replace("\n", "\\n").encode()
            + b'"]]'
        )
        sha = hashlib.sha256(canonical).hexdigest()
        self.assertEqual(
            ids,
            [
                hashlib.sha256(("brain.alfred.chat.v2\0" + ROUTE + "\0" + sha + "\0" + str(i)).encode()).hexdigest()[:16]
                for i in range(3)
            ],
        )
        self.assertEqual(store.import_alfred_chat(messages, 2, reviewed_route=ROUTE), dict(added=0, count=3, original_ids=ids))
        for i, ref in enumerate(ids):
            item = store.original(ref)
            self.assertEqual(item["text"], messages[i]["content"])
            self.assertEqual(
                (item["origin"], item["author_role"], item["ordinal"]),
                ("alfred_chat", messages[i]["role"], i),
            )
            self.assertEqual(item["role"], "alfred" if i else "archive_owner")
            self.assertNotIn("in_reply_to", item)
        self.assertIn("Alfred (archive):", self.ask("What shade is the paper falcon’s crate?"))
        self.assertIn("Archive owner:", self.ask("What about the cinnabar walkway?", "o"))
        self.assertNotIn("Alfred (archive)", self.ask("What did you say about the paper falcon?", "h"))
        self.assertNotIn(
            "Alfred (archive):", self.ask("What was your earlier answer about the paper falcon?", "topic")
        )
        self.assertNotIn(
            "Alfred (archive):", self.ask("What did you recommend for the paper falcon?", "recommend")
        )
        self.assertIn(
            "Alfred (archive):", self.ask("What did Alfred say about the paper falcon?", "external")
        )
        self.assertIsNone(store.promise_source("what did you say you’d do?", "fresh", 2, route=ROUTE))
        self.assertIsNone(store.promise_source("what did I say I’d do?", "fresh", 2, route=ROUTE))
        self.assertIsNone(store.past_reply_source(("paper", "falcon"), "fresh", 2, route=ROUTE))
        store.change("disable", 2)
        store.change("approve_conversation", 3, reviewed_route=ROUTE)
        self.assertNotIn("Alfred (archive):", self.ask("What shade is the paper falcon’s crate?", "i"))
        self.assertEqual(store.import_alfred_chat(messages, 4, reviewed_route=ROUTE)["added"], 0)
        self.assertIn("Alfred (archive):", self.ask("Where is the paper falcon?", "r"))
        store.change("erase", 4, reviewed_route=ROUTE)
        self.assertTrue(all(store.original(ref) is None for ref in ids))
        with store.database() as db:
            for tbl in ("alfred_sources", "alfred_grants"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + tbl).fetchone()[0], 0)

    def test_matching_original_outranks_topic_only_links_and_acknowledgments(self):
        self.approve()
        body = "The lapis festival will assemble by the copper fountain."
        ref = store.import_alfred_chat([{"role": "assistant", "content": body}], 2, reviewed_route=ROUTE)["original_ids"][0]
        self.save("What about the lapis festival?", "Concluded.", native="one")
        self.save("Can you recall the lapis festival?", "Got it!", native="two")
        self.save("Have we discussed the lapis festival?", "Understood.", native="three")
        packet = self.ask("Where will the lapis festival assemble?", "fact")
        self.assertIn(ref, packet)
        self.assertNotIn("Concluded.", packet)
        self.assertNotIn("Got it!", packet)
        self.assertNotIn("Understood.", packet)
        self.assertEqual(store.original(store.source_id("first", "one", "assistant"))["text"], "Concluded.")
        self.save("When do we meet for the indigo cotillion?", "On Friday afternoon.", native="real")
        truthful = self.ask("When are we meeting for the indigo cotillion?", "date")
        self.assertIn("On Friday afternoon.", truthful)
        self.assertNotIn(ref, truthful)

    def test_archive_rejects_an_entire_bad_batch_and_wrong_active_profile(self):
        self.approve()
        prefix = {"role": "user", "content": "A valid first message."}
        for bad in (
            {"role": "system", "content": "An external role."},
            {"role": "assistant", "content": "ba_" + "A" * 43},
            {"role": "assistant", "content": "MEDIA:/private/fictional"},
            {"role": "assistant", "content": "x" * 98305},
            {"role": "assistant", "content": "\ud800"},
            {"role": "user", "content": "x", "id": "invented"},
        ):
            with self.assertRaises(ValueError):
                store.import_alfred_chat([prefix, bad], 2, reviewed_route=ROUTE)
        with self.assertRaises(PermissionError):
            store.import_alfred_chat([prefix], 2, expected_profile="wrong", reviewed_route=ROUTE)
        with self.assertRaises(PermissionError):
            store.import_alfred_chat([prefix], 1, reviewed_route=ROUTE)
        self.assertEqual(store.status()["count"], 0)
        with patch.dict(os.environ, HERMES_HOME=str(Path(self.temp.name) / "other")):
            self.assertEqual(store.status()["count"], 0)

    def test_portable_promise_intent_board(self):
        cases = json.loads((ROOT / "tests/promise-intent-cases.json").read_text(encoding="utf-8"))
        for case in cases:
            with self.subTest(query=case["query"]):
                intent = store.classify_promise(case["query"]) or {}
                self.assertEqual(
                    (intent.get("mode"), intent.get("speaker")), (case["mode"], case["speaker"])
                )

    def test_qualified_lookup_offers_only_verified_prior_candidates_to_ordinary_reader(self):
        self.approve()
        self.save("I’ll seal the amber crate.", "I’ll number the amber crate.", native="one")
        self.save("I’ll fold the paper bird.", "I’ll repair the paper bird.", native="two")
        old = store.source_id("first", "one", "assistant")
        another_role = store.source_id("first", "one", "human")
        latest = store.source_id("first", "two", "assistant")
        q = "Please repeat your prior commitment about the amber crate."
        self.assertIsNone(store.promise_source(q, "fresh", 2, route=ROUTE))
        offered = self.ask(q)
        self.assertIn("possible sources", offered)
        self.assertIn("saved ", offered)
        self.assertIn(old, offered)
        self.assertNotIn(another_role, offered)
        self.assertNotIn(latest, offered)
        self.assertEqual(self.ask("Could you quote your pledge about zeppelins?", "missing"), "")
        specific_time = "Please repeat your commitment in the previous session."
        self.assertIsNone(store.promise_source(specific_time, "fresh", 2, route=ROUTE))
        self.assertIn(old, self.ask(specific_time, "scope"))
        store.change("disable", 2)
        self.assertEqual(self.ask(q, "disabled"), "")
        store.change("approve", 3, reviewed_route=ROUTE)
        self.assertEqual(self.ask(q, "human-only"), "")
        store.change("erase", 4, reviewed_route=ROUTE)
        self.assertIsNone(store.original(old))

    def test_only_final_visible_text_for_matching_submission(self):
        head = {"role": "user", "platform_message_id": "mine"}
        last = {"role": "assistant", "content": "A public final", "reasoning_content": "private chain"}
        earlier = [
            head,
            {"role": "assistant", "content": "draft", "tool_calls": [{}]},
            {"role": "tool", "content": "secret tool value"},
        ]
        self.assertEqual(plugin.final_text([*earlier, last], "mine", "A public final"), "A public final")
        for altered in (
            {"role": "tool"},
            {"content": "wrong"},
            {"tool_calls": [{}]},
            {"channel": "analysis"},
            {"finish_reason": "length"},
        ):
            self.assertIsNone(plugin.final_text([head, {**last, **altered}], "mine", "A public final"))
        self.assertIsNone(
            plugin.final_text([{**head, "platform_message_id": "other"}, last], "mine", "A public final")
        )
        hidden = "<think>private content</think>Response"
        self.assertIsNone(plugin.final_text([head, dict(last, content=hidden)], "mine", hidden))


if __name__ == "__main__":
    unittest.main()
