"""Chinese Display to Japanese speech. No network, tool, TTS or history."""
import unittest
from unittest.mock import AsyncMock

import test_speech_semantic_alignment as fixture
from open_llm_vtuber.conversations.speech_recovery import PLAYABLE, recover_speech_lane


VALID = (
    ("停利 108。", "利確は108です。"),
    ("止盈 108、止損 95。", "利確は108、損切りは95です。"),
    ("停利 USD 108，停損 USD 95。", "利確は108米ドル、損切りは95米ドルです。"),
    ("USD 108。", "108 米ドルです。"),
    ("價格為 108 美元。", "価格はUSD 108です。"),
    ("停利 ＪＰＹ １，０８０。", "利確は1,080円です。"),
    ("停利 NT$108。", "利確は108台湾ドルです。"),
    ("停損 -5％，停利 +8%。", "損切りは−５％、利確は８パーセントです。"),
    ("停利 108 USD。", "利確は米ドル108です。"),
)
INVALID = (
    ("停利 108，停損 95。", "利確は95、損切りは108です。"),
    ("停利 108，停損 95。", "損切りは95です。"),
    ("停利 USD 108。", "利確は108円です。"),
    ("USD 108。", "108です。"),
    ("停利 108。", "あとで確認します。"),
    ("停損 -5％。", "損切りは５％です。"),
    ("停損 95 台幣。", "損切りは95米ドルです。"),
    ("停利 108 日圓。", "利確は108ドルです。"),
    ("停利 USD 108。", "利確は108です。"),
    ("USD 108，JPY 95。", "108円、95米ドルです。"),
)


class NumericRoles(unittest.IsolatedAsyncioTestCase):
    async def test_direct_and_recovery_guards(self):
        for source, text in VALID + INVALID:
            with self.subTest(source=source, text=text):
                prepared = AsyncMock()
                metrics = {}

                class Agent:
                    async def render_speech_only(self, *args):
                        yield text

                accepted = (source, text) in VALID
                result = await recover_speech_lane(
                    dict(state="ready", text=text), display=source,
                    settings=fixture.v1.CHAT_SPEECH_DEFAULTS, agent=Agent(),
                    metrics=metrics, send=prepared)
                self.assertEqual(result["state"] in PLAYABLE, accepted)
                if accepted:
                    self.assertEqual(result["text"], text)
                    self.assertNotIn("repair_requests", metrics)
                    prepared.assert_not_awaited()

    def test_required_anchor_has_the_same_currency_and_role_guards(self):
        for source, text in VALID + INVALID:
            with self.subTest(source=source, text=text):
                value = fixture.lane([fixture.anchor("a", source, "fact")],
                                     [fixture.segment(text, "a")])
                result = fixture.SemanticParserTests().parse(source, value)
                self.assertEqual(result["state"] in PLAYABLE, (source, text) in VALID)
