import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import _report_responses_failure
from open_llm_vtuber.mcpp.tool_catalog_manager import infer_tool_intent
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection


class ScheduleScope(unittest.TestCase):
    def test_file_only_precedes_cache_exception(self):
        from open_llm_vtuber.mcpp.turn_scope import turn_scope
        for text in ("只讀專案檔案", "local files only, no internet"):
            scope = turn_scope(text)
            self.assertTrue(scope.local_only)
            for tool in ("schedule_status", "schedule_list", "local_schedule_write", "google_write"):
                name = "kuro-schedule::" + tool
                self.assertFalse(scope.allows(name, {"cacheOnly": True}))
                self.assertEqual(scope.prepare(name, {}, {}), {})
            self.assertTrue(scope.allows("project-workspace::read_file", {}))
        for restricted in ("不要聯網，先撤回剛才待送出的行程","cache only"):
            scope=turn_scope(restricted)
            self.assertTrue(scope.no_web or scope.cached)
            self.assertTrue(scope.allows("kuro-schedule::calendar_withdraw",{}))
            for name in ("google_write","calendar_receipt","google_event"):
                self.assertFalse(scope.allows("kuro-schedule::"+name,{}))
        self.assertFalse(turn_scope("local files only, no internet").allows("kuro-schedule::calendar_withdraw",{}))
        offline = turn_scope("no internet")
        self.assertTrue(offline.allows("kuro-schedule::local_schedule_write", {}))
        self.assertFalse(offline.allows("kuro-schedule::google_write",{"action":"create"}))
        local="kuro-schedule::local_schedule_write"
        event=dict(action="create",item={"kind":"event"})
        self.assertFalse(offline.allows(local,event))
        self.assertTrue(offline.allows(local,dict(event,localOnly=True)))
        self.assertTrue(offline.allows(local,dict(action="create",item={"kind":"study"})))
        name = "kuro-schedule::schedule_list"
        self.assertEqual(offline.prepare(name, {}, {}), {"cacheOnly": True})
        self.assertTrue(offline.allows(name, {"cacheOnly": True}))
        self.assertFalse(offline.allows("kuro-schedule::google_event", {}))


class TurnConstraints(unittest.IsolatedAsyncioTestCase):
    def test_scope(self):
        for text in ("不要用任何工具", "這次禁止所有工具", "Do not use any tools"):
            self.assertTrue(infer_tool_intent(text).avoid_tools, text)
        for text in ("不用查網路，讀文件", "翻譯「不要用工具」", "查最新文件"):
            self.assertFalse(infer_tool_intent(text).avoid_tools, text)

    def test_sources(self):
        scope = infer_tool_intent("別搜尋網頁，改用 OMI 讀快取").scope
        self.assertFalse(scope.allows("kuro-web::search_web", {}))
        self.assertTrue(scope.allows("omi-search::omi_read_data_freshness", {"market": "tw"}))
        self.assertFalse(scope.allows("omi-search::omi_read_data_freshness", {"refresh_if_missing": True}))
        self.assertTrue(infer_tool_intent("查資料").scope.allows("kuro-web::fetch_content", {}))

    def test_explicit_sources_and_cache_contract(self):
        for text in ("不用特別上網", "不是不要用任何工具", "翻譯『不要用任何工具』"):
            self.assertTrue(infer_tool_intent(text).scope.allows("kuro-web::search_web", {}))
        for text in ("不是不要用工具", "不用工具列", "不要用任何外部工具，只讀本機"):
            self.assertFalse(infer_tool_intent(text).avoid_tools)
        local = infer_tool_intent("不要用任何外部工具，只讀本機").scope
        self.assertTrue(local.allows("project-workspace::read_file", {}))
        self.assertFalse(local.allows("project-workspace::http_health_check", {"url": "http://localhost"}))
        scope = infer_tool_intent("只用 OMI 讀快取").scope
        tool = "omi-search::omi_ask"
        expected = dict(
            question="price",
            realtime_policy="cache_only",
            refresh_if_missing=False,
            refresh_policy={"mode": "off", "fallback_to_cached": False},
        )
        schema = {"properties": dict.fromkeys(expected, {})}
        self.assertEqual(scope.prepare(tool, expected, schema), expected)
        self.assertTrue(scope.allows(tool, expected))
        self.assertFalse(scope.allows(tool, dict(expected, refresh_policy={"mode": "stale_first"})))
        self.assertEqual(
            scope.prepare(tool, {"question": "price"}, schema)["refresh_policy"], {"mode": "off"}
        )

    def test_tasks(self):
        for text in ("查字典 stock 是什麼意思", "讀 portfolio/README.md", "translate stock into German"):
            self.assertFalse(infer_tool_intent(text).needs_market_intelligence)
        self.assertTrue(infer_tool_intent("查字典 stock，另外查 2330 股價").needs_market_intelligence)

    def test_market_receipts(self):
        from open_llm_vtuber.mcpp.market_turn import MarketTurn
        from open_llm_vtuber.mcpp.tool_result import ToolResult

        turn = MarketTurn("查字典 stock，另外查 2330 股價")
        turn.partial("english-study::lookup", "庫存")
        self.assertIn("庫存", turn.missing("missing"))

        def observe(symbol, capability, status):
            data = {
                "contract_version": "omi.decision.v4",
                "target": {"id": symbol},
                "execution": {"selection": {"required": [capability]}},
                "evidence": {
                    "data": {capability: {"as_of": "2026-01-01"}},
                    "quality": {"capabilities": {capability: {"status": status}}},
                },
            }
            turn.observe(
                "omi-search::omi_ask", {"target": {"id": symbol}}, ToolResult(structured_content=data)
            )

        observe("2330", "diagnostics.health", "ready")
        observe("2454", "quote.snapshot", "ready")
        observe("2330", "quote.snapshot", "missing")
        self.assertTrue(turn.pending)
        observe("2330", "quote.snapshot", "partial")
        self.assertFalse(turn.pending)

    def test_official_close_is_context_only_for_other_questions(self):
        from datetime import date
        from open_llm_vtuber.mcpp.market_turn import MarketTurn
        from open_llm_vtuber.mcpp.tool_result import ToolResult

        for ready in (False, True):
            data = dict(
                contract_version="omi.decision.v4",
                target={"market": "TW", "id": "2330"},
                data_available=True,
                quality_status="ready",
                status={"readiness": {"answer_ready": ready}},
                execution={"selection": {"required": ["target.identity", "quote.official_close"]}},
                evidence={
                    "data": {"quote.official_close": {"price": "123.45", "trade_date": "2026-12-07"}},
                    "quality": {
                        "capabilities": {
                            "quote.official_close": {
                                "facts_usable": True,
                                "status": "latest_completed_session",
                            }
                        }
                    },
                },
            )
            for question, missing in [
                ("2330 最新收盤", False),
                ("2330 今天的股價", True),
                ("2330 今年分析師目標價", True),
                ("2454 最新收盤", True),
            ]:
                turn = MarketTurn(question, requested_on=date(2026, 12, 8))
                turn.observe(
                    "omi-search::omi_ask", {"target": data["target"]}, ToolResult(structured_content=data)
                )
                self.assertEqual(bool(turn.pending), missing, question)
                self.assertIn("2026-12-07", turn.missing("limited"))

    def test_diagnostics_are_evidence_only_for_the_requested_capability(self):
        from open_llm_vtuber.mcpp.market_turn import MarketTurn
        from open_llm_vtuber.mcpp.tool_result import ToolResult

        for question, cap in (
            ("查 OMI 能力狀態", "diagnostics.capabilities"),
            ("查台股資料新鮮度", "data.freshness"),
            ("查標的身分 target.identity", "target.identity"),
        ):
            data = dict(
                contract_version="omi.decision.v4",
                data_available=True,
                quality_status="partial",
                target={"id": "2330"},
                execution={"selection": {"required": [cap]}},
                evidence={"data": {cap: {"status": "partial"}}},
            )
            for query, missing in ((question, False), ("2330 股價", True)):
                turn = MarketTurn(query)
                self.assertTrue(turn.pending)
                turn.observe(
                    "omi-search::omi_read_capability_status", {}, ToolResult(structured_content=data)
                )
                self.assertEqual(bool(turn.pending), missing)

    async def test_transport_precedes_selection(self):
        manager = ToolManager()
        manager.bind_discovery(
            SimpleNamespace(
                discovery_results={
                    "project-workspace": SimpleNamespace(complete=False, reason="transport_offline")
                }
            ),
            ["project-workspace"],
        )
        client = AsyncMock()
        events = [
            x
            async for x in ToolExecutor(client, manager).execute_tools(
                [dict(name="project-workspace::read_file", id="a", input={})],
                "OpenAI",
                ToolSelection(manager, "OpenAI"),
            )
        ]
        self.assertEqual(events[0]["reason_code"], "transport_offline")
        self.assertFalse(events[0]["may_have_executed"])
        client.call_tool.assert_not_called()

    async def test_provider_failure(self):
        async def fail(*args, **kwargs):
            yield _report_responses_failure("rate_limit", status=429)

        agent = BasicMemoryAgent.__new__(BasicMemoryAgent)
        agent._llm = SimpleNamespace(chat_completion=fail)
        agent._compose_tool_system_prompt = Mock(return_value="")
        agent._add_message = Mock()
        agent.prompt_mode_flag = False
        for market in (True, False):
            events = [
                x async for x in agent._openai_tool_interaction_loop([], [{}], require_tool_evidence=market)
            ]
            self.assertIn("429", "".join(x for x in events if isinstance(x, str)))
            self.assertTrue(any(isinstance(x, dict) and x.get("reason_code") == "rate_limit" for x in events))
