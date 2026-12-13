"""Information omitted from a source is distinct from an unknown tool receipt."""
import unittest
from unittest.mock import patch

import test_speech_semantic_alignment as f


class ResearchSpeechTests(unittest.IsolatedAsyncioTestCase):
    context = f.v1.ConversationTests.context
    run_turn = f.v1.ConversationTests.run_turn

    def setUp(self):
        f.v1.ConversationTests.setUp(self)
        sink = patch("open_llm_vtuber.conversations.single_conversation.log_speech_failures")
        self.diagnostics = sink.start()
        self.addCleanup(sink.stop)

    async def speak(self, display, voice, *, primary=False):
        self.tts.async_generate_audio.reset_mock()
        self.send.events.clear()
        turns = [[display + f.footer(dict(speech=voice))]] if primary else [[display], [voice]]
        ctx, llm, _ = self.context(turns)
        self.assertEqual(await self.run_turn(ctx), display)
        self.assertEqual(self.stores.call_args.kwargs["content"], display)
        self.assertEqual(len(llm.calls), len(turns))
        if not primary:
            self.assertIsNone(llm.calls[-1]["tools"])
        return "".join(i.kwargs["text"] for i in self.tts.async_generate_audio.await_args_list)

    async def test_listing_the_missing_fields_keeps_the_qualification(self):
        display = "只有摘要層級的資料，缺少切分方式與各項計分方法。不能直接把它當成基準。"
        for spoken in ("データの分割方法や各項目の採点方法は含まれていない。直接基準にはできない。",
                       "要約には、採点方法が記載されていません。基準にはできません。"):
            for primary in (False, True):
                with self.subTest(spoken=spoken, primary=primary):
                    self.assertEqual(await self.speak(display, spoken, primary=primary), spoken)

    async def test_field_missing_from_a_named_dataset(self):
        display = "資料缺少標註規則與條件，不能直接作為基準。"
        for spoken in ("ラベル付けの規則と実験条件が欠けているため、評価基準として使うことはできないよ。",
                       "注釈のルールや実験条件が欠けているから、基準には使えないよ。",
                       "ルールと実験条件が足りないから、評価基準としては使えません。"):
            with self.subTest(spoken=spoken):
                self.assertEqual(await self.speak(display, spoken), spoken)
        self.assertEqual(await self.speak(display, "実験条件が欠けているから、基準として使えます。"), "")

    async def test_wrong_language_does_not_turn_into_a_chinese_reading(self):
        display = "資料缺少分組方式，不能直接作為基準。"
        self.assertEqual(await self.speak(display, "资料里缺少分组方式，不能直接作为基准。"), "")

    async def test_a_contradiction_or_omitted_caveat_is_still_rejected(self):
        for spoken in ("採点方法は含まれています。基準にはできません。",
                       "採点方法が含まれていないわけではない。基準にはできません。",
                       "採点方法は含まれていない。基準として使用できます。",
                       "採点方法が記載されていません。",
                       "今回は基準にできません。",
                       "音楽は含まれていません。基準にはできません。",
                       "結果のデータは全部揃った。内訳は含まれていない。基準にはできません。"):
            with self.subTest(spoken=spoken):
                self.assertEqual(await self.speak("資料缺少計分方法，不能當成基準。", spoken), "")

    async def test_a_missing_detail_is_not_an_unknown_outcome(self):
        for display in ("無法取得資料。", "結果不明。", "資料缺少內文，執行結果不明。",
                        "資料缺少內容且尚未驗證。", "資料缺少說明，操作失敗。"):
            with self.subTest(display=display):
                self.assertEqual(await self.speak(display, "詳細は含まれていません。"), "")
