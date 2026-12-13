import unittest
from datetime import datetime
from unittest.mock import patch

from open_llm_vtuber import personal_experience as pe
from open_llm_vtuber.experience_time import recall


class Dates(unittest.TestCase):
    def test_dates(self):
        now = datetime.fromisoformat("2026-01-03T11:00:00+08:00")
        self.assertEqual(
            recall("我上個月做了什麼？", now)["start"], "2025-12-01T00:00:00+08:00"
        )
        self.assertEqual(recall("我上次去京都是哪天？", now)["topic"], "京都")
        self.assertIsNone(recall("幫我寫一首詩", now))
        self.assertEqual(
            recall("昨天發生了什麼？", now)["end"], "2026-01-03T00:00:00+08:00"
        )
        self.assertIsNone(recall("我2025年2月29日做了什麼", now))

    @patch("open_llm_vtuber.memory_formation.local_encoder", return_value=None)
    def test_formation(self, _encoder):
        job = dict(history="h", turn="t", observed="2026-01-03T11:00:00+08:00")
        rows = pe.findings("昨天我去了京都。今天我完成了遊記。", job)
        self.assertEqual(
            [r["occurred_start"][:10] for r in rows], ["2026-01-02", "2026-01-03"]
        )
        self.assertEqual(
            pe.findings("我明天完成報告。", job)[0]["progress_status"], "planned"
        )
        self.assertEqual(
            pe.findings("上個月我去了京都。", job)[0]["date_precision"], "month"
        )
        self.assertEqual(
            pe.findings("我今天還沒完成報告。", job)[0]["progress_status"], "unknown"
        )
        self.assertFalse(pe.findings("假如我明天完成了。今天我完成了遊記。", job))

        self.assertEqual(
            pe.findings("昨天我去了京都，你還記得嗎？", job)[0]["date_precision"], "day"
        )
        self.assertEqual(
            pe.findings("我平常都喝無糖茶。", job)[0]["state_key"], "usual_beverage"
        )
        self.assertEqual(pe.findings("我練習日文。", job)[0]["journeys"], ["日文"])

    @patch.object(pe, "client")
    @patch.object(
        pe,
        "settings",
        return_value=dict(
            history_v2=True, read=[dict(character_id="a", project_id="p")]
        ),
    )
    def test_scoped_delivery(self, settings, client):
        self.assertFalse(pe.context("a", "p", "幫我寫一首詩"))
        self.assertFalse(pe.context("other", "p", "我上次去京都是哪天？"))
        client.assert_not_called()
        api = client.return_value.__enter__.return_value
        api.post.return_value.json.return_value = dict(
            total=1, items=[dict(applicable=False, title="hidden")]
        )
        prompt = pe.context("a", "p", "我上次去京都是哪天？")
        self.assertNotIn("hidden", prompt)
        body = api.post.call_args.kwargs["json"]
        self.assertEqual(body["topic"], "京都")
        self.assertTrue(body["external"])
        self.assertEqual(body["purpose"], "reference")
        self.assertEqual(body["project"], "p")
        api.get.assert_not_called()
        api.post.side_effect = pe.httpx.ConnectError("unavailable")
        self.assertIn("central_unavailable", pe.context("a", "p", "昨天發生了什麼？"))
        api.get.assert_not_called()

class ReviewTests(unittest.TestCase):
    def test_specific_and_open_questions(self):
        now = datetime.fromisoformat("2026-12-13T18:30:00+08:00")
        for question, topic in (
            ("我上次參加杉野木工營是哪天？最早跟誰說的？", "杉野木工營"),
            ("我讀過飛行日記嗎？", "飛行日記"),
            ("前回、京都へ行ったのはいつ？", "京都"),
            ("When did I visit Osaka?", "Osaka"),
        ):
            with self.subTest(question=question):
                self.assertEqual(recall(question, now), {"topic": topic})
        self.assertEqual(recall("我今年參加了哪些活動？", now), {
            "start":"2026-01-01T00:00:00+08:00", "end":"2027-01-01T00:00:00+08:00",
        })
        self.assertEqual(recall("我平常喝什麼", now), {})
        self.assertNotIn("topic", recall("還記得我昨天完成了什麼嗎？", now))
        self.assertIsNone(recall("幫我翻譯「我上次去京都是哪天？」", now))
        self.assertIsNone(recall("我參加了讀書會。", now))

    def test_work_questions_do_not_request_a_general_personal_review(self):
        from open_llm_vtuber.agent_workspace.recall import requested
        now = datetime.fromisoformat("2026-12-13T18:30:00+08:00")
        for question in (
            "你們上次共同研究多語對話時，哪幾篇只有你引用？", "回顧上次你寫的研究彙整。",
            "告訴我你之前提到的那篇論文有什麼限制", "可否幫我回顧你們的群聊？",
            "前回の共同研究で二人が引用した論文は？", "Which papers did your team cite last time?",
            "我想知道你們上次的研究有哪些進展？", "之前的工作室報告呢？",
        ):
            with self.subTest(question=question):
                self.assertTrue(requested(question))
                self.assertIsNone(recall(question, now))
        for question in (
            "我上次讀了哪篇論文？", "我在研究所之前去過哪裡？", "回顧我的研究進度",
            "只看我之前的行程，暫時不用研究紀錄", "When did I last study piano?",
            "前回、私が読んだ論文を覚えてる？",
        ):
            with self.subTest(question=question):
                self.assertFalse(requested(question))
                self.assertIsNotNone(recall(question, now))
        for question in (
            "對照你們的共同研究，我上次參加杉野木工營是哪天？",
            "你們上次研究裡我做了什麼？", "Compare your research with my progress last time",
        ):
            with self.subTest(question=question):
                self.assertTrue(requested(question))
                self.assertIsNotNone(recall(question, now))

    def test_explicit_through_day_is_not_a_single_day(self):
        now = datetime.fromisoformat("2026-12-13T18:30:00+08:00")
        for date in ("截至 2026年4月11日", "到2026/04/11為止", "as of 2026-04-11", "2026年4月11日時点"):
            with self.subTest(date=date):
                self.assertEqual(recall(date + "，回顧我之前的經歷", now), {"end":"2026-04-12T00:00:00+08:00"})
        self.assertIsNone(recall("截至2026年2月30日，回顧我的進展", now))
        self.assertIn("start", recall("我2026年4月11日做了什麼？", now))

    def test_history_review_scope_representative_pages_and_inconsistent_offset(self):
        from unittest.mock import Mock
        from open_llm_vtuber.experience_review import history_view

        rows = [dict(record_id=str(i), version=1, applicable=i != 8, kind="event",
                     progress_status="blocked" if i == 44 else "completed",
                     occurred_start=f"2026-{12-i//28:02d}-{28-i%28:02d}")
                for i in range(104)]
        requests = []
        api = Mock()

        def owner(route, *, json):
            requests.append(json)
            self.assertEqual(route, "history/query")
            self.assertEqual((json["role"], json["project"], json["purpose"], json["external"]),
                             ("y", "art", "reference", True))
            offset = json["offset"]
            reply = Mock()
            reply.json.return_value = dict(total=104, coverage="visible_records_only",
                items=rows[offset:offset+100], next_offset=100 if offset == 0 else None)
            return reply

        api.post.side_effect = owner
        result = history_view(api, "y", "art", "回顧我今年的進展", {})
        self.assertEqual([r["offset"] for r in requests], [0, 100])
        ids = {r["record_id"] for r in result["items"]}
        self.assertTrue({"0", "44", "103"} <= ids)
        self.assertNotIn("8", ids)
        self.assertEqual(len(ids), 12)
        self.assertEqual(result["omitted_from_prompt"], 92)
        api.post.side_effect = None
        api.post.return_value.json.return_value = dict(total=104, items=rows[:100], next_offset=0)
        with self.assertRaisesRegex(ValueError, "cursor"):
            history_view(api, "y", "art", "回顧", {})

    def test_registered_receiver_does_not_change_source_identity(self):
        with patch.object(pe, "_role_labels", {"actor_20": "Mira"}):
            timeline = dict(items=[dict(sources=[dict(received_by_agent="actor_20"),
                                                   dict(received_by_agent="unavailable")])])
            pe._display_sources(timeline)
            a, b = timeline["items"][0]["sources"]
            self.assertEqual(a, {"received_by_agent": "actor_20", "receiver_name": "Mira"})
            self.assertNotIn("receiver_name", b)
