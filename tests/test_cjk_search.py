"""Recall across word boundaries in synthetic, route-scoped profiles."""
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("cjk_storage_test", ROOT / "storage.py")
store = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(store)
ROUTE = "fixture at https://primary.example/v1"


class UnspacedSearch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, HERMES_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.approve(ROUTE)

    def approve(self, route):
        state = store.observe_route(route)
        grant = store.change("approve_conversation", state["generation"], reviewed_route=route)
        self.access = dict(route=route, expected_generation=grant["generation"])

    def save(self, text, key="fact"):
        store.remember("prior", key, time.time(), text, **self.access)
        return store.source_id("prior", key, "human")

    def refs(self, question, session="later"):
        return store.source_refs(session, "query", time.time(), question, **self.access)

    def test_questions_and_mixed_identifiers(self):
        for question, fact in (
            ("蓝帆的颜色是什么？", "蓝帆的颜色是银色。"),
            ("倉庫の鍵はどこ？", "倉庫の鍵は青い箱にある"),
            ("ตลาดสดราคาเท่าไร", "ราคาตลาดสดสามบาท"),
            ("Qubex42の出発時刻は？", "船名Qubex42の出発時刻は九時。"),
            ("Qubex42 は何色？", "Qubex42 = Silver."),
            ("qubex 色は？", "qubex 群青"),
        ):
            with self.subTest(question=question):
                ref = self.save(fact, key=question)
                self.assertIn(ref, self.refs(question))

    def test_a_rare_word_cannot_remove_the_repeated_subject(self):
        for first, latest, stray, query in (
            ("胡桃木桌 放在东厅。", "胡桃木桌 放在西厅。", "花店明早营业。", "明早 胡桃木桌 放在哪里？"),
            ("胡桃の机 東館に置く。", "胡桃の机 西館に置く。", "花屋は明日休み。", "明日の配達で 胡桃の机 を置くのはどこ？"),
            ("โต๊ะไม้ อยู่ตะวันออก", "โต๊ะไม้ อยู่ตะวันตก", "ร้านดอกไม้ปิดพรุ่งนี้", "พรุ่งนี้ โต๊ะไม้ อยู่ไหน"),
        ):
            with self.subTest(question=query):
                for i in range(5):
                    self.save(first, query + str(i))
                ref = self.save(latest, query + "latest")
                self.save(stray, query + "stray")
                self.assertIn(ref, self.refs(query))

    def test_a_shared_subject_outweighs_the_tail_of_an_older_sentence(self):
        for old, new, question in (
            ("物置の鍵は青い箱に入っています。", "物置の鍵は赤い缶に移しました。", "物置の鍵はどこにありますか？"),
            ("自転車は駅前の駐輪場に置いてあります。", "自転車は家の裏庭に移しました。", "自転車はどこに置いてありますか？"),
            ("จักรยานจอดอยู่หน้าสถานี", "จักรยานย้ายไปไว้หลังบ้านแล้ว", "จักรยานอยู่ที่ไหน"),
        ):
            with self.subTest(question=question):
                for i in range(4):
                    self.save(old, question + str(i))
                    if i == 0:
                        current = self.save(new, question + "single")
                        self.assertIn(current, self.refs(question))
                current = self.save(new, question + "last")
                self.assertEqual(self.refs(question)[0], current)

    def test_changed_word_after_the_subject_and_text_before_it(self):
        for old, new, question in (
            ("物置の鍵は青い箱に入っています。", "物置の鍵を赤い缶に移しました。", "物置の鍵はどこにありますか？"),
            ("自転車は駅前の駐輪場に置いてあります。", "自転車を家の裏庭に移しました。", "自転車はどこに置いてありますか？"),
            ("蓝鲸船票的领取地点在东门。", "蓝鲸船票改到西门领取了。", "蓝鲸船票的领取地点在哪里？"),
            ("จักรยานจอดอยู่หน้าสถานี", "ตอนนี้จักรยานย้ายไปไว้หลังบ้านแล้ว", "จักรยานอยู่ที่ไหน"),
        ):
            with self.subTest(question=question):
                for i in range(5):
                    self.save(old, question + str(i))
                current = self.save(new, question + "new")
                self.assertEqual(self.refs(question)[0], current)

    def test_number_distinguishes_two_similarly_named_trains(self):
        ref = self.save("列車Qubex51の出発時刻は9時。", "first")
        self.save("列車Qubex52の出発時刻は7時。", "second")
        self.assertEqual(self.refs("列車Qubex51の出発時刻は？"), (ref,))

    def test_explicit_speaker_keeps_the_linked_reply(self):
        stamp = time.time()
        _, generation = store.remember_turn("prior", "turn", stamp, "Qubex 22 倉庫?", **self.access)
        store.remember_reply("prior", "turn", stamp, generation, "The deposit is 587.", route=ROUTE)
        self.assertEqual(self.refs("What did you say about Qubex 22 倉庫?"),
                         (store.source_id("prior", "turn", "assistant"),))

    def test_an_earlier_copy_of_the_question_is_not_an_answer(self):
        question = "倉庫の鍵はどこですか？"
        self.save(question, "first")
        self.save(question, "second")
        self.assertEqual(self.refs(question), ())
        answer = self.save("倉庫の鍵は茶色の箱。")
        self.assertEqual(self.refs(question), (answer,))

    def test_quote_reaches_the_answer_when_the_topic_repeats(self):
        for question, body, value in (
            ("倉庫の鍵は？", "倉庫の鍵は？" + "本日の予定。" * 140 + "倉庫の鍵は赤い箱の中。", "赤い箱"),
            ("深海トンネル Vexlum7は何色ですか？",
             "深海トンネル https://quill.example/" + "a" * 1800 + " who深海トンネル Vexlum7 の色は銀白。", "銀白"),
            ("Flisket17 倉庫は？",
             "Flisket17 倉庫は群青。 https://quill.example/" + "x" * 1800 + " Flisket17 倉庫は？", "群青"),
        ):
            with self.subTest(question=question):
                self.save(body, key=question)
                self.assertIn(value, store.remember("later", question, time.time(), question, **self.access))

    def test_newest_value_inside_long_original_reaches_the_quote(self):
        self.save("倉庫の暗証番号は七五四。", "first")
        self.save("倉庫の暗証番号は一二三", "second")
        self.save("倉庫の暗証番号は二六八。", "third")
        self.save("倉庫の暗証番号は七九五。", "fourth")
        latest = "倉庫の暗証番号は六八九。"
        body = "遠い海に船が浮かぶ。" * 90 + latest + "石の壁。" * 180
        ref = self.save(body, "last")
        offered = []
        context, _ = store.remember_turn("later", "query", time.time(), "倉庫の暗証番号は？",
                                         offered=offered, **self.access)
        self.assertIn(latest, context)
        self.assertIn(ref, [item.ref for item in offered])
        span = next(item for item in offered if item.ref == ref)
        excerpt = body.encode()[span.start:span.end].decode()
        self.assertIn(latest, excerpt)
        self.assertIn(excerpt, context)

    def test_a_common_character_or_greeting_alone_is_not_a_topic(self):
        for i in range(6):
            self.save(f"こんにちは、船の色は緑。{i}", str(i))
        self.assertEqual(self.refs("貯金の額？"), ())
        self.assertEqual(self.refs("こんにちは、金曜に鳴る鐘？"), ())
        self.assertEqual(self.refs("こんにちは"), ())

    def test_same_session_route_change_disable_and_erase(self):
        question = "倉庫の鍵はどこ？"
        ref = self.save("倉庫の鍵は青い箱にある")
        self.assertEqual(self.refs(question), (ref,))
        self.assertEqual(self.refs(question, session="prior"), ())
        self.approve("fixture at https://other.example/v1")
        self.assertEqual(self.refs(question), ())
        self.approve(ROUTE)
        self.assertEqual(self.refs(question), (ref,))
        store.change("disable", self.access["expected_generation"])
        self.assertEqual(self.refs(question), ())
        self.approve(ROUTE)
        store.change("erase_one", self.access["expected_generation"], ref=ref)
        self.assertEqual(self.refs(question), ())
        self.approve(ROUTE)
        self.assertEqual(self.refs(question), ())

    def test_withdrawn_archive_grant_stays_withdrawn_after_reapproval(self):
        question = "倉庫の鍵はどこ？"
        archive = [{"role": "user", "content": "倉庫の鍵は青い箱にある"}]
        result = store.import_alfred_chat(archive, self.access["expected_generation"], reviewed_route=ROUTE)
        self.assertEqual(self.refs(question), tuple(result["original_ids"]))
        store.change("disable", self.access["expected_generation"])
        self.approve(ROUTE)
        self.assertEqual(self.refs(question), ())

    def test_spaced_question_keeps_the_exact_0_4_14_context(self):
        self.save("Die Farbe der Brücke ist weiß.")
        context = store.remember("later", "query", time.time(), "Welche Farbe hat die Brücke?", **self.access)
        self.assertEqual(hashlib.sha256(context.encode()).hexdigest(),
                         "759e52ebab71d80eebd6720271c04516a3c9ebe47e2878759713f7c5332263c1")
