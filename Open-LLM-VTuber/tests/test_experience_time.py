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
