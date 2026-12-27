"""Recipient-bound storage and migration checks with fictional data."""
import importlib.util
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("route_storage_test", ROOT / "storage.py")
store = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(store)
A = "fixture at https://primary.example/v1"
B = "fixture at https://second.example/v1"
QUESTION = "What did you say you’d do?"


class RouteStorage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, HERMES_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def approve(self, route):
        state = store.observe_route(route)
        return store.change("approve_conversation", state["generation"], reviewed_route=route)["generation"]

    def save(self, session, owner, answer, route, generation):
        stamp = time.time()
        _, saved = store.remember_turn(session, "turn", stamp, owner, route=route, expected_generation=generation)
        self.assertEqual(saved, generation)
        store.remember_reply(session, "turn", stamp, saved, answer, route=route)
        return store.source_id(session, "turn", "assistant")

    def test_plugin_load_and_settings_with_only_base_dependencies(self):
        # Start with no site packages or cached imports. Restrict discovery even on
        # a developer machine with optional dependencies installed beside Hermes.
        probe = r"""
import importlib.util, sys
from pathlib import Path

class BaseOnly:
    def find_spec(self, fullname, path, target=None):
        allowed = {"persistence", "persistence_assembly", "plugins", "hermes_constants",
                   "hermes_dir_acl", "hermes_cli", "sqlite_support", "hermes_yaml",
                   "ruamel", "markdown_it", "mdurl", "brain_local"}
        if fullname.split(".")[0] not in sys.stdlib_module_names | allowed:
            raise ModuleNotFoundError(fullname)

sys.meta_path.insert(0, BaseOnly())
sys.path.extend(sys.argv[2:])
spec = importlib.util.spec_from_file_location("brain_local", Path(sys.argv[1]) / "__init__.py")
plugin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = plugin
spec.loader.exec_module(plugin)
store = plugin.storage
before = store._settings_digest(store._config_stamp())
assert before is not None
Path("config.yaml").write_text("model: fold\nonboarding: {seen: {tip: true}}\n")
assert store._settings_digest(store._config_stamp()) == before
Path("config.yaml").write_text('model: "off"\n')
quoted = store._settings_digest(store._config_stamp())
Path("config.yaml").write_text("model: off\n")
assert quoted is not None and store._settings_digest(store._config_stamp()) != quoted
Path("config.yaml").write_text("model: [broken\n")
assert store._settings_digest(store._config_stamp()) is None
"""
        profile = Path(os.environ["HERMES_HOME"])
        (profile / "config.yaml").write_text("model: fold\n")
        result = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", probe, str(ROOT), *sys.path],
                                cwd=profile, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_only_exact_rewound_words_replace_one_saved_turn(self):
        gen = self.approve(A)

        def turn(i, words, rewound):
            stamp = time.time()
            store.remember_turn("s", str(i), stamp, words, route=A, expected_generation=gen,
                                hermes_row=i, rewound=rewound)
            answer = "tealquux" if i == 9 else f"Reply {i}."
            store.remember_reply("s", str(i), stamp, gen, answer, route=A)

        turn(1, "Fold one.", lambda _: False)
        turn(3, "Fold two.", lambda _: False)
        turn(5, "Fold three.", lambda _: False)
        turn(7, "Fold two. ", {3, 5}.__contains__)  # a trailing space is a change
        self.assertEqual(store.status()["count"], 8)
        self.addCleanup(store.private_db().close)
        turn(9, "Fold two.", {3, 5, 7}.__contains__)
        turn(11, "Fold two.", {3, 5, 7, 9}.__contains__)
        self.assertEqual([r["text"] for r in store.export_originals()], [
            "Fold one.", "Reply 1.", "Fold two.", "Reply 3.", "Fold three.", "Reply 5.",
            "Fold two. ", "Reply 7.", "Fold two.", "Reply 11."])
        for f in store.plugin_data_dir(store.NAME).rglob("*"):
            if f.is_file():
                self.assertNotIn(b"tealquux", f.read_bytes(), f.name)

        def busy(_):
            raise RuntimeError("Busy")

        turn(13, "Fold two.", busy)
        turn(15, "Fold two.", lambda _: False)
        self.assertEqual(store.status()["count"], 14)

    def test_retry_only_follows_the_last_saved_prompt_in_its_chat(self):
        gen = self.approve(A)
        first, other, third = "帆是蓝色的。", "帆是红色的。", "船身是白色的。"
        cases = [
            ([first, first], {1}, [first]),
            ([first, other, first], {1}, [first, other, first]),
            ([first, other, first], {1, 2}, [first, other, first]),
            ([first, other, third, first], {1}, [first, other, third, first]),
            ([first, third, first], {1}, [first, third, first]),
        ]
        expected = []
        for chat, (messages, gone, kept) in enumerate(cases):
            for row, words in enumerate(messages, 1):
                # A saved prompt with no Hermes row number still breaks the retry sequence.
                store.remember_turn(str(chat), str(row), time.time(), words, route=A, expected_generation=gen,
                                    hermes_row=None if words == third else row, rewound=gone.__contains__)
            expected.extend(kept)
        self.assertEqual([r["text"].encode() for r in store.export_originals()],
                         [text.encode() for text in expected])

    def test_erased_word_absent_from_fts_and_all_plugin_files(self):
        gen = self.approve(A)
        token = "zanzibarquux"
        ref = self.save("one", "First fold.", "Cobalt " + token + ".", A, gen)
        self.save("two", "Second fold.", "Gold sail.", A, gen)
        folder = store.plugin_data_dir(store.NAME)
        # Keep a second connection open so SQLite cannot remove the WAL on last close.
        other = store.private_db()
        self.addCleanup(other.close)
        self.assertTrue(any(token.encode() in f.read_bytes() for f in folder.rglob("*") if f.is_file()))
        store.change("erase_one", gen, ref=ref)
        self.assertEqual(other.execute("SELECT count(*) FROM memory_search_data WHERE instr(block, ?)",
                                       (token.encode(),)).fetchone()[0], 0)
        for f in folder.rglob("*"):
            if f.is_file():
                self.assertNotIn(token.encode(), f.read_bytes(), f.name)

    def test_voice_backfill_work_scales_with_the_pending_history(self):
        self.approve(A)
        with store.database() as db:
            def backfill(size):
                db.execute("SAVEPOINT history")
                db.executemany("""INSERT INTO memories(id,session_id,captured_at,text,speaker,capture_route)
                                  VALUES(?, 'prior', ?, 'I will mend it.', ?, ?)""",
                               ((f"{i:016x}", i, "assistant" if i % 2 else "human", A) for i in range(size)))
                # Count SQLite instructions, independent of machine speed and concurrent jobs.
                steps = 0

                def tick():
                    nonlocal steps
                    steps += 1000
                    return 0

                db.set_progress_handler(tick, 1000)
                try:
                    store.prepare_voice_index(db, "assistant")
                finally:
                    db.set_progress_handler(None, 0)
                indexed = db.execute("""SELECT speaker,kind,count(*) FROM memories m JOIN direct_voice_v3 v
                                        ON m.id=v.ref GROUP BY speaker,kind ORDER BY speaker""").fetchall()
                self.assertEqual(indexed, [("assistant", "own", size // 2), ("human", "pending", size // 2)])
                self.assertEqual(store.latest_direct(db, "assistant", "next"), f"{size - 1:016x}")
                db.execute("ROLLBACK TO history")
                db.execute("RELEASE history")
                return steps

            small = backfill(3072)
            self.assertLess(backfill(12288), 6 * small)

    def test_voice_backfill_revisits_earlier_refs_after_insertion_and_parent_erasure(self):
        self.approve(A)
        with store.database() as db:
            def voice(ref):
                return db.execute("SELECT kind,start,end,mixed FROM direct_voice_v3 WHERE ref=?", (ref,)).fetchone()

            parent, reply, later = "1" * 16, "2" * 16, "f" * 16
            store.save_message(db, parent, "prior", 1, "What will you do?", "human", route=A)
            store.save_message(db, reply, "prior", 2, "**I will bind the atlas.**", "assistant",
                               owner_source=parent, route=A)
            store.save_message(db, later, "prior", 3, "All set.", "assistant", route=A)
            store.prepare_voice_index(db, "assistant")
            self.assertEqual(voice(reply)[0], "own")
            self.assertEqual(voice(later)[0], "none")
            self.assertEqual(voice(parent)[0], "pending")
            db.execute("DELETE FROM memories WHERE id=?", (parent,))
            self.assertIsNone(voice(parent))
            self.assertEqual(voice(reply), ("pending", None, None, 0))
            earlier = "0" * 16
            store.save_message(db, earlier, "prior", 4, "I will paint the gate.", "assistant", route=A)
            store.prepare_voice_index(db, "human")
            self.assertEqual(voice(earlier)[0], "pending")
            self.assertEqual(voice(reply)[0], "pending")
            store.prepare_voice_index(db, "assistant")
            self.assertEqual(voice(reply)[0], "recorded")
            self.assertEqual(voice(earlier)[0], "own")
            self.assertEqual(store.latest_direct(db, "assistant", "next"), earlier)

    def test_review_matches_current_observation_and_never_auto_resumes(self):
        initial = store.status()
        with self.assertRaises(ValueError):
            store.change("approve_conversation", initial["generation"], reviewed_route=A)
        gen = self.approve(A)
        self.assertEqual(store.observe_route(A)["generation"], gen)
        paused = store.observe_route(B)
        self.assertFalse(paused["enabled"])
        self.assertEqual(paused["approved_route"], A)
        with self.assertRaises(ValueError):
            store.change("approve_conversation", gen, reviewed_route=A)
        with self.assertRaises(ValueError):
            store.change("approve_conversation", paused["generation"], reviewed_route=A)
        back = store.observe_route(A)
        self.assertFalse(back["enabled"])
        with self.assertRaises(ValueError):
            store.change("approve_conversation", paused["generation"], reviewed_route=A)
        self.approve(A)
        unknown = store.observe_route(None)
        self.assertIsNone(unknown["observed_route"])
        self.assertFalse(unknown["enabled"])

    def test_late_dispatch_cannot_replace_newer_route_or_owner_decision(self):
        first = store.status()["generation"]
        a = store.observe_route(A, expected_generation=first)
        self.assertEqual(a["observed_route"], A)
        approved = self.approve(A)
        changed = store.observe_route(B, expected_generation=approved)
        self.assertEqual(changed["observed_route"], B)
        self.assertFalse(changed["enabled"])
        self.assertEqual(store.observe_route(A, expected_generation=approved), changed)
        enabled = self.approve(B)
        disabled = store.change("disable", enabled)
        self.assertEqual(store.observe_route(None, expected_generation=enabled), disabled)
        self.assertEqual(store.observe_route(A, expected_generation=enabled), disabled)

    def test_two_completions_from_same_generation_cannot_both_choose_a_route(self):
        generation = store.status()["generation"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(lambda route: store.observe_route(route, expected_generation=generation), (A, B)))
        self.assertEqual(states[0], states[1])
        self.assertEqual(states[0]["generation"], generation + 1)
        self.assertIn(states[0]["observed_route"], (A, B))
        self.assertEqual(store.observe_route(None, expected_generation=True), states[0])

    def test_both_read_paths_parent_and_stale_final(self):
        gen = self.approve(A)
        first = self.save("first", "Which varnish do we need?", "I will deliver the mulberry varnish.", A, gen)
        self.assertIn(first, store.replay_promise(first,gen,"next",route=A))
        self.assertEqual(store.past_reply_source(("varnish","need"),"next",gen,route=A), first)
        baseline = store.status()["count"]
        self.assertIn(first, store.source_refs("next","lookup",time.time(),"mulberry varnish",route=A,expected_generation=gen))
        self.assertEqual(store.status()["count"], baseline)
        stamp = time.time()
        store.remember_turn("late","p",stamp,"Another question",route=A,expected_generation=gen)
        new = self.approve(B)
        for route, generation in ((None,new),(A,gen),(B,gen)):
            self.assertEqual(store.remember_turn("late","skip",stamp,"Unsent words",route=route,expected_generation=generation),("",None))
        store.remember_reply("late","p",stamp,gen,"A late answer.",route=A)
        store.remember_reply("late","p",stamp,new,"A relabelled answer.",route=B)
        self.assertIsNone(store.original(store.source_id("late","p","assistant")))
        self.assertEqual(store.source_refs("next","lookup",time.time(),"mulberry varnish",route=B,expected_generation=new),())
        self.assertIsNone(store.promise_source(QUESTION,"next",new,route=B))
        self.assertIsNone(store.replay_promise(first,new,"next",route=B))
        self.assertIsNone(store.past_reply_source(("varnish","need"),"next",new,route=B))
        self.assertIsNone(store.replay_past_reply(first,("varnish","need"),"next",new,route=B))
        second = self.save("second","What will you do?", "I will polish the alder drum.",B,new)
        self.assertEqual(store.promise_source(QUESTION,"next",new,route=B),second)
        restored=self.approve(A)
        self.assertEqual(store.promise_source(QUESTION,"next",restored,route=A),first)
        self.assertIsNone(store.replay_promise(second,restored,"next",route=A))
        self.assertEqual({x["id"] for x in store.recent()},{x["id"] for x in store.export_originals()})
        store.change("erase",restored)
        self.assertFalse(store.recent() or store.export_originals() or store.original(first))

    def test_import_requires_review_and_separate_original_per_route(self):
        data=[{"role":"assistant","content":"The paper lantern is spotted lemon."}]
        gen=self.approve(A)
        with self.assertRaises(PermissionError):
            store.import_alfred_chat(data,gen,reviewed_route=B)
        first=store.import_alfred_chat(data,gen,reviewed_route=A)["original_ids"][0]
        self.assertIn(first,store.source_refs("q","n",time.time(),"spotted lantern",route=A,expected_generation=gen))
        new=self.approve(B)
        self.assertEqual(store.source_refs("q","n",time.time(),"spotted lantern",route=B,expected_generation=new),())
        second=store.import_alfred_chat(data,new,reviewed_route=B)["original_ids"][0]
        self.assertNotEqual(first,second)
        self.assertEqual(store.import_alfred_chat(data,new,reviewed_route=B)["added"],0)
        self.assertEqual(store.source_refs("q","n",time.time(),"spotted lantern",route=B,expected_generation=new),(second,))
        self.assertEqual(store.original(first)["archive_sha256"],store.original(second)["archive_sha256"])

    def test_legacy_approval_and_source_are_owner_only_even_after_fresh_approval(self):
        db=store.private_db()
        with db:
            db.execute("CREATE TABLE consent(id INTEGER PRIMARY KEY,enabled INTEGER,generation INTEGER,since REAL,assistant_since REAL)")
            db.execute("INSERT INTO consent VALUES(1,1,7,0,0)")
            db.execute("CREATE TABLE memories(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,captured_at REAL NOT NULL,text TEXT NOT NULL)")
            db.execute("INSERT INTO memories VALUES('1234567890abcdef','legacy',1,'The cobalt basket belongs upstairs.')")
        db.close()
        self.assertFalse(store.status()["enabled"])
        self.assertGreater(store.status()["generation"],7)
        gen=self.approve(A)
        self.assertEqual(store.source_refs("q","n",time.time(),"cobalt basket",route=A,expected_generation=gen),())
        self.assertIsNotNone(store.original("1234567890abcdef"))
        self.assertEqual(len(store.export_originals()),1)


    def test_config_edit_invalidates_review_without_another_dispatch(self):
        config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
        target = config.with_name("actual.yaml")
        target.write_text("fictional: old")
        config.symlink_to(target)
        gen = self.approve(A)
        ref = self.save("first", "Which varnish do we need?", "I will prepare elder varnish.", A, gen)
        replace = config.with_name("new.yaml")
        replace.write_text("fictional: new")
        replace.replace(target)
        with self.assertRaises(ValueError):
            store.change("approve_conversation", gen, reviewed_route=A)
        self.assertIsNone(store.replay_promise(ref, gen, "other", route=A))
        state = store.status()
        self.assertFalse(state["enabled"])
        self.assertIsNone(state["observed_route"])
        self.assertGreater(state["generation"], gen)
        self.assertEqual(store.original(ref)["text"], "I will prepare elder varnish.")
        self.assertTrue(store.observe_route(A)["observed_route"])
        self.assertFalse(store.status()["enabled"])
        config.unlink()
        self.assertIsNone(store.status()["observed_route"])


    def test_a_changed_settings_file_says_once_that_saving_stopped(self):
        line = ("Brain stopped saving in this profile: Hermes changed its settings file. "
                "Approve memory again in the Hermes dashboard.")
        config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
        config.write_text("fictional: old")
        store.observe_route(A)
        with self.assertNoLogs():  # Seen but never approved: memory was not on.
            config.write_text("fictional: newer")
            self.assertIsNone(store.status()["observed_route"])
        for text in ("fictional: a tip", None):
            self.approve(A)
            with self.assertLogs() as logs:
                config.write_text(text) if text else config.unlink()
                for _ in range(3):
                    self.assertFalse(store.status()["enabled"])
                    store.observe_route(A)
            self.assertEqual([(r.levelname, r.getMessage()) for r in logs.records], [("WARNING", line)])
        generation = self.approve(A)
        with self.assertNoLogs():  # The owner's own switch and another provider are not a changed file.
            store.change("disable", generation)
            self.approve(A)
            store.observe_route(B)

    def test_concurrent_reviews_consume_one_generation(self):
        generation = store.observe_route(A)["generation"]
        def review():
            try:
                return store.change("approve_conversation", generation, reviewed_route=A)["enabled"]
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: review(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(store.status()["generation"], generation+1)

    def test_foreign_witness_cannot_attach_to_a_route_local_reply(self):
        gen = self.approve(A)
        text = "I will label the quartz tray."
        self.save("first", text, "Done.", A, gen)
        ref = store.source_id("first", "turn", "human")
        fresh = self.approve(B)
        now = time.time()
        store.remember_turn("other", "echo", now, "What is next?", route=B, expected_generation=fresh)
        store.remember_reply("other", "echo", now, fresh, text, route=B,
                             offered=(store.OfferedRange(ref,0,len(text.encode())),))
        other = store.source_id("other", "echo", "assistant")
        with store.database() as db:
            self.assertFalse(store.copy_receipts(db, other))
        again = time.time()
        store.remember_turn("other", "replay", again, "Say that again.", route=B, expected_generation=fresh)
        store.remember_reply("other", "replay", again, fresh, text, replay_of=ref, route=B)
        self.assertIsNone(store.original(store.source_id("other","replay","assistant")))

    def test_known_identical_turn_cannot_move_between_recipients(self):
        gen = self.approve(A)
        now = time.time()
        store.remember_turn("s", "n", now, "Blush poppies", route=A, expected_generation=gen)
        fresh = self.approve(B)
        _, allowed = store.remember_turn("s", "n", time.time(), "Blush poppies", route=B, expected_generation=fresh)
        self.assertIsNone(allowed)
        self.assertFalse(store.source_refs("next", "id", time.time(), "blush poppies", route=B, expected_generation=fresh))

    def test_only_onboarding_seen_is_ignored(self):
        config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
        gen = self.approve(A)
        config.write_text("onboarding:\n  seen:\n    busy_input_prompt: true\n")
        self.assertEqual(store.status()["generation"], gen)
        base = "display: {show_cost: false}\nonboarding: {build: keep}\nseen: other\n"
        config.write_text(base)
        self.assertFalse(store.status()["enabled"])
        gen = self.approve(A)
        with_tip = "onboarding: {seen: {tip: true}, build: keep}\nseen: other\ndisplay: {show_cost: false}\n"
        config.write_text(with_tip)
        self.assertEqual(store.status()["generation"], gen)
        for old, new in (("keep", "changed"), ("other", "new"), ("false", "true")):
            with self.subTest(key=old):
                config.write_text(with_tip)
                self.approve(A)
                config.write_text(with_tip.replace(old, new))
                self.assertFalse(store.status()["enabled"])

    def test_erase_one_keeps_neighbor_and_removes_search_hit(self):
        gen = self.approve(A)
        ref = self.save("one", "First fold.", "Cobalt sail.", A, gen)
        other = self.save("two", "Second fold.", "Gold sail.", A, gen)
        before = store.original(other)
        with self.assertRaises(ValueError):
            store.change("erase_one", gen - 1, ref=ref)
        state = store.change("erase_one", gen, ref=ref)
        self.assertTrue(state["enabled"])
        self.assertEqual(state["generation"], gen)
        for action in ("approve", "approve_conversation", "disable", "erase"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "profile changed"):
                store.change(action, gen - 1, reviewed_route=A)
        with self.assertRaises(ValueError):
            store.change("erase_one", gen, ref=ref)
        self.assertEqual(state["count"], 3)
        self.assertIsNone(store.original(ref))
        self.assertEqual(store.original(other), before)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_search WHERE memory_search MATCH 'cobalt'").fetchone()[0], 0)

    def test_dashboard_erase_removes_replays_and_keeps_other_messages(self):
        module = importlib.util.spec_from_file_location("controls", ROOT / "dashboard/plugin_api.py")
        api = importlib.util.module_from_spec(module)
        module.loader.exec_module(api)
        gen = self.approve(A)
        ref = self.save("one", "First fold.", "Cobalt sail.", A, gen)
        stamp = time.time()
        store.remember_turn("two", "next", stamp, "Second fold.", route=A, expected_generation=gen)
        store.remember_reply("two", "next", stamp, gen, "Cobalt sail.", replay_of=ref, route=A)
        with self.assertRaises(api.HTTPException):
            api.change("erase_one", api.Decision(generation=gen, profile="wrong", ref=ref))
        self.assertEqual(store.status()["count"], 4)
        api.change("erase_one", api.Decision(generation=gen, profile=store.import_profile_key(), ref=ref))
        self.assertEqual([r["text"] for r in store.export_originals()], ["First fold.", "Second fold."])

    def test_0413_columns_and_export_survive_tip_and_rollback(self):
        import json
        config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
        config.write_text("display: {cost: false}\n")
        gen = self.approve(A)
        self.save("one", "Blue  🪁\n", "Gold sail.", A, gen)
        before = json.dumps(store.export_originals(), ensure_ascii=False).encode()
        with store.database() as db:
            db.execute("DROP INDEX memories_hermes_row")
            db.execute("ALTER TABLE memories DROP COLUMN hermes_row")
            db.execute("ALTER TABLE consent DROP COLUMN settings_digest")
            old_columns = ",".join(row[1] for row in db.execute("PRAGMA table_info(memories)"))
            old_rows = db.execute("SELECT * FROM memories ORDER BY id").fetchall()
        self.assertEqual(store.status()["generation"], gen)
        config.write_text("display: {cost: false}\nonboarding: {seen: {busy_input_prompt: true}}\n")
        self.assertEqual(store.status()["generation"], gen)
        self.assertEqual(json.dumps(store.export_originals(), ensure_ascii=False).encode(), before)
        with store.database() as db:
            self.assertEqual(db.execute(f"SELECT {old_columns} FROM memories ORDER BY id").fetchall(), old_rows)
            self.assertEqual(db.execute("SELECT observed_config FROM consent").fetchone()[0], store._config_stamp())
