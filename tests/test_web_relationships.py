"""Synthetic projections through the private Memory owner, with no Host credential or network."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

import httpx

from open_llm_vtuber import personal_experience as xp
from open_llm_vtuber.agent_workspace import web_memory
from open_llm_vtuber.agent_workspace.records import WorkError
from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository, memory_namespaces


def state_record(index):
    return dict(
        record_id=f"s{index}", version=1, kind="state", title=f"state {index}", applicable=True,
        verification_status="confirmed", domain="personal.experience", subject="user",
        state_key="morning_drink", valid_from="2017-03-12T10:00:00+08:00", applies_to_roles=["hidden"],
        sources=[dict(received_by_agent="kuro", source_event_id="hidden", evidence_kind="user_reported",
                      observed_at="2017-03-12T10:00:00+08:00")], source_count=1, related=["hidden", "s1"],
        body_markdown="hidden", participants=["user"], journeys=["coffee"],
    )


class RelationshipReadTests(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, KURO_MEMORY_ROOT=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.repo = CharacterMemoryRepository()
        self.assertEqual(self.repo.root(), Path(folder.name))
        self.context = SimpleNamespace(qt_profile_switching=False)
        self.gateway = SimpleNamespace(
            target=Mock(return_value=("session", self.context)), project=Mock(),
            store=SimpleNamespace(bindings=Mock(return_value={"chat": "garden"})))
        self.config = dict(history_v2=True, read=[dict(character_id="kuro", project_id="garden")])
        self.requests = []
        self.page = dict(total=0, items=[], next_offset=None, coverage="visible_records_only", links_available=True)
        self.status = 200
        self.states = dict(total=2, items=[state_record(0), state_record(1)], next_offset=None,
                           ambiguous_states=1, coverage="visible_records_only", truncated_scan=False)
        self.state_status = 200
        settings = patch.object(xp, "settings", return_value=self.config)
        self.settings = settings.start()
        self.addCleanup(settings.stop)
        client = patch.object(xp, "client", side_effect=lambda _: httpx.Client(
            base_url="http://127.0.0.1/api/v1/", transport=httpx.MockTransport(self.respond)))
        self.client = client.start()
        self.addCleanup(client.stop)

    def respond(self, request):
        self.requests.append((request.method, request.url.path, json.loads(request.content)))
        if self.requests[-1][2].get("states_only"):
            if isinstance(self.state_status, Exception):
                raise self.state_status
            return httpx.Response(self.state_status, json=self.states)
        return httpx.Response(self.status, json=self.page)

    async def read(self, action="timeline", actor="kuro", project="garden", history="chat", **payload):
        if project:
            payload["project"] = project
        if history:
            payload["history"] = history
        return await web_memory.handle(self.gateway, actor, action, payload, None, False)

    def seed(self, index, *entries):
        namespace = memory_namespaces("kuro", "garden")[index]
        store = self.repo.empty_store(namespace)
        store["entries"] = [dict(dict(content="內容", source="manual", enabled=True), **row) for row in entries]
        path = self.repo.store_path(namespace)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store), encoding="utf8")

    async def test_timeline_projection_masks_secrets_and_preserves_evidence(self):
        first = dict(record_id="a", version=2, applicable=True, title="測試", date_precision="day",
                     event_local_date="2026-11-01", progress_status="planned", verification_status="disputed",
                     subject="user", participants=["user", "小晴", "小晴"], journeys=["研究"],
                     sources=[dict(evidence_kind="user_reported", observed_at="2026-11-02T01:00:00Z",
                                   received_by_agent="kuro", source_event_id="hidden", turn_id="hidden")],
                     source_count=2, related=["hidden", "b", "a"], body_markdown="hidden")
        self.page.update(total=90, next_offset=60, coverage="scan_limit", items=[
            first, dict(first, record_id="hidden", title="hidden", applicable=False),
            dict(first, record_id="b", title="token=hidden", kind="state", valid_to="2000-01-01T00:00:00Z")])
        response = await self.read(offset=30)
        self.assertEqual(self.requests, [("POST", "/api/v1/history/query", dict(
            role="kuro", project="garden", external=True, purpose="reference", limit=30, offset=30))])
        self.assertEqual(response["state"], "ready")
        self.assertEqual(response["next"], 60)
        self.assertTrue(response["partial"])
        self.assertIsNone(response["total"])
        self.assertNotIn("hidden", str(response))
        a, b = response["items"]
        self.assertEqual(a["day"], "2026-11-01")
        self.assertEqual(a["sources"][0]["observed"], "2026-11-02T01:00:00Z")
        self.assertEqual((a["sourceCount"], a["progress"], a["verification"]), (2, "planned", "disputed"))
        self.assertEqual(a["participants"], ["user", "小晴"])
        self.assertEqual(a["related"], ["b"])
        self.assertEqual(b["validity"], "expired")

    async def test_only_existing_authorized_scopes_for_this_actor_are_suggested(self):
        self.gateway.projects = SimpleNamespace(definitions=lambda: {"garden":{}, "other":{}})
        self.config["read"].extend([dict(character_id="kuro", project_id="removed"),
                                    dict(character_id="yuki", project_id="other")])
        page = await self.read(project="", history="")
        self.assertEqual(page["state"], "no_grant")
        self.assertEqual(page["configured"], ["garden"])
        self.client.assert_not_called()
        self.assertEqual((await self.read())["configured"], ["garden"])

    async def test_exact_grant_no_legacy_fallback_or_external_writes(self):
        self.assertEqual((await self.read(actor="yuki"))["state"], "no_grant")
        self.assertEqual((await self.read(project="other"))["state"], "no_grant")
        self.assertEqual((await self.read(project="", history=""))["state"], "no_grant")
        self.config["history_v2"] = False
        self.assertEqual((await self.read())["state"], "disabled")
        self.client.assert_not_called()
        with self.assertRaisesRegex(WorkError, "INVALID"):
            await web_memory.handle(self.gateway, "kuro", "timeline", {"confirmed": True}, "operation", True)
        for fields in (dict(offset=True), dict(offset=-3), dict(offset="0"), dict(offset=2**53), dict(domain="*"),
                       dict(external=False), dict(role="other"), dict(purpose="review"), dict(q="all")):
            with self.subTest(fields=fields), self.assertRaisesRegex(WorkError, "INVALID"):
                await self.read(**fields)

    async def test_known_at_uses_aware_instants_and_never_projects_the_live_graph_backwards(self):
        first = dict(record_id="a", version=1, applicable=True, title="舊版", valid_to="2019-04-01T00:00:00Z",
                     related=["b"])
        self.page.update(total=2, items=[first, dict(first, record_id="b")])
        cutoff = "2019-04-01T07:59:59+08:00"
        page = await self.read(knownAt=cutoff)
        self.assertEqual(page["knownAt"], cutoff)
        self.assertEqual(self.requests[-1][2]["known_at"], "2019-03-31T23:59:59+00:00")
        self.assertEqual(page["items"][0]["related"], [])
        self.assertEqual(page["items"][0]["validity"], "in_range")
        page = await self.read(knownAt="2019-04-01T00:00:00Z")
        self.assertEqual(page["items"][0]["validity"], "expired")
        self.page["links_available"] = False
        self.assertEqual((await self.read())["items"][0]["related"], [])
        for value in (None, True, "", "2024-05-01", "2024-01-31T00:00:00", "9999-01-01T00:00:00Z",
                      "2019-02-29T00:00:00Z", "2020-05-01T12:03:05+08:90"):
            with self.subTest(value=value), self.assertRaisesRegex(WorkError, "INVALID"):
                await self.read(knownAt=value)
        self.assertEqual(len(self.requests), 3)

    async def test_denial_offline_empty_and_invalid_are_distinct(self):
        for status, state in [(401, "denied"), (403, "denied"), (500, "unavailable"), (200, "ready")]:
            self.status = status
            page = await self.read()
            self.assertEqual(page["state"], state)
            if state == "ready":
                self.assertEqual(page["items"], [])
            else:
                self.assertNotIn("items", page)
        self.page["next_offset"] = 0
        self.assertEqual((await self.read())["state"], "invalid")
        self.client.side_effect = httpx.ConnectTimeout("hidden")
        page = await self.read()
        self.assertEqual(page["state"], "unavailable")
        self.assertNotIn("hidden", str(page))

    async def test_state_summary_includes_confirmed_active_rows_even_with_no_disputed_events(self):
        self.page.update(ambiguous_states=0, total=31, items=[dict(record_id="note", version=1, title="old event",
                         kind="state", valid_to="2017-02-01T00:00:00Z", applicable=True)])
        normal = await self.read(checkStates=False)
        self.assertNotIn("stateCheck", normal)
        self.assertEqual(len(self.requests), 1)
        page = await self.read(checkStates=True, offset=30)
        self.assertEqual(page["items"][0]["validity"], "expired")
        check = page["stateCheck"]
        self.assertEqual((check["state"], check["count"], check["total"], check["offset"], check["next"]),
                         ("ready", 1, 2, 0, None))
        self.assertEqual([item["title"] for item in check["items"]], ["state 0", "state 1"])
        for item in check["items"]:
            self.assertEqual((item["verification"], item["validity"]), ("confirmed", "in_range"))
            self.assertEqual((item["subject"], item["stateKey"], item["domain"]),
                             ("user", "morning_drink", "personal.experience"))
            self.assertEqual(item["sources"][0]["kind"], "user_reported")
            self.assertEqual(item["related"], [])
            self.assertNotIn("conflicts", item)
        self.assertNotIn("hidden", str(page))
        self.assertEqual(self.requests[-1], ("POST", "/api/v1/history/query", dict(
            role="kuro", project="garden", external=True, purpose="reference", effective_at=check["at"],
            known_at=check["at"], states_only=True, limit=12, offset=0)))
        self.assertNotIn("effective_at", self.requests[-2][2])
        past = await self.read(checkStates=True, knownAt="2018-04-01T11:00:00+08:00")
        self.assertEqual(past["stateCheck"]["at"], "2018-04-01T03:00:00+00:00")
        self.assertEqual(self.requests[-1][2]["known_at"], self.requests[-1][2]["effective_at"])
        self.states.update(ambiguous_states=0, total=0, items=[])
        zero = (await self.read(checkStates=True))["stateCheck"]
        self.assertEqual((zero["state"], zero["count"]), ("ready", 0))
        self.assertEqual(zero["items"], [])

    async def test_state_navigation_preserves_the_checked_instant_independent_of_timeline_cursor(self):
        self.states.update(total=13, next_offset=12, items=[state_record(i) for i in range(12)])
        first = (await self.read(checkStates=True))["stateCheck"]
        self.assertEqual((first["offset"], first["next"], len(first["items"])), (0, 12, 12))
        self.states.update(next_offset=None, items=[state_record(12)])
        second = await self.read(checkStates=True, stateAt=first["at"], stateOffset=first["next"])
        self.assertEqual(second["offset"], 0)
        self.assertNotIn("known_at", self.requests[-2][2])
        self.assertEqual((self.requests[-1][2]["known_at"], self.requests[-1][2]["effective_at"]),
                         (first["at"], first["at"]))
        state = second["stateCheck"]
        self.assertEqual((state["offset"], state["next"], state["count"], state["items"][0]["title"]),
                         (12, None, 1, "state 12"))
        prior = await self.read(checkStates=True, stateAt="2018-04-01T03:00:00Z", stateOffset=12,
                                knownAt="2018-04-01T11:00:00+08:00")
        self.assertEqual(prior["stateCheck"]["state"], "ready")
        self.states.update(items=[], total=5)
        scope_change = (await self.read(checkStates=True, stateAt=first["at"], stateOffset=12))["stateCheck"]
        self.assertEqual(scope_change["state"], "changed")
        self.assertNotIn("items", scope_change)
        self.assertNotIn("count", scope_change)
        self.state_status = 403
        denied = await self.read(checkStates=True, stateAt=first["at"], stateOffset=12)
        self.assertEqual(denied["state"], "denied")
        self.assertNotIn("stateCheck", denied)

    async def test_state_cursor_is_paired_and_scoped(self):
        at = "2018-04-01T03:00:00Z"
        cursor = dict(stateOffset=12, stateAt=at)
        for fields in (dict(checkStates=True, stateOffset=12), dict(checkStates=True, stateAt=at), cursor,
                       dict(cursor, checkStates=False), dict(cursor, checkStates=True, knownAt="2018-04-01T03:00:01Z"),
                       dict(cursor, checkStates=True, stateAt=None), dict(cursor, checkStates=True, stateAt="2099-01-01T12:00:00Z"),
                       dict(cursor, checkStates=True, stateOffset=True), dict(cursor, checkStates=True, stateOffset=-1)):
            with self.subTest(fields=fields), self.assertRaisesRegex(WorkError, "INVALID"):
                await self.read(**fields)
        self.client.assert_not_called()

    async def test_state_page_cannot_disclose_wrong_kind_future_or_invalid_rows(self):
        original = self.states
        for change in (dict(applicable=False), dict(kind="event"), dict(record_id="s0"), dict(record_id="a/b"),
                       dict(valid_from="2099-04-01T04:00:00Z"), dict(valid_to="2018-03-12T02:00:00Z"),
                       dict(valid_from=None), dict(version=0)):
            self.states = dict(original, items=[state_record(0), dict(state_record(1), title="hidden", **change)])
            result = await self.read(checkStates=True)
            self.assertEqual(result["stateCheck"]["state"], "incomplete")
            self.assertNotIn("items", result["stateCheck"])
            self.assertNotIn("count", result["stateCheck"])
            self.assertNotIn("hidden", str(result))
        self.states = dict(original, next_offset=2)
        self.assertEqual((await self.read(checkStates=True))["stateCheck"]["state"], "incomplete")

    async def test_incomplete_or_unavailable_state_summary_does_not_report_zero(self):
        original = self.states
        for change in (dict(coverage="scan_limit"), dict(truncated_scan=True), dict(ambiguous_states=None),
                       dict(ambiguous_states=False), dict(ambiguous_states=-1), dict(ambiguous_states=5),
                       dict(items=[]), dict(items=[dict(kind="state", applicable=False, title="hidden")])):
            self.states = dict(original, **change)
            check = (await self.read(checkStates=True))["stateCheck"]
            self.assertEqual(check["state"], "incomplete")
            self.assertNotIn("count", check)
            self.assertNotIn("hidden", str(check))
        for failure in (503, httpx.ReadTimeout("hidden")):
            self.state_status = failure
            page = await self.read(checkStates=True)
            self.assertEqual(page["state"], "ready")
            self.assertEqual(page["stateCheck"]["state"], "unavailable")
            self.assertNotIn("count", page["stateCheck"])
            self.assertNotIn("hidden", str(page))

    async def test_invalid_or_revoked_state_request_discloses_no_aggregate(self):
        for value in (None, 0, 1, "true", {}, []):
            with self.subTest(value=value), self.assertRaisesRegex(WorkError, "INVALID"):
                await self.read(checkStates=value)
        self.assertEqual((await self.read(actor="other", checkStates=True))["state"], "no_grant")
        self.client.assert_not_called()
        self.page.update(items=[dict(record_id="private", version=1, title="hidden", applicable=True)], total=1)
        for status in (401, 403):
            self.state_status = status
            page = await self.read(checkStates=True)
            self.assertEqual(page["state"], "denied")
            self.assertNotIn("items", page)
            self.assertNotIn("stateCheck", page)
        self.state_status = 200
        self.settings.side_effect = [self.config, self.config, dict(self.config, read=[])]
        page = await self.read(checkStates=True)
        self.assertEqual(page["state"], "no_grant")
        self.assertNotIn("stateCheck", page)
        self.assertNotIn("hidden", str(page))
        self.settings.side_effect = None
        self.page["items"][0]["applicable"] = False
        before = len(self.requests)
        page = await self.read(checkStates=True)
        self.assertEqual(len(self.requests), before + 1)
        self.assertNotIn("count", page["stateCheck"])
        self.assertNotIn("hidden", str(page))

    async def test_recheck_host_grant_and_target_after_wait(self):
        self.settings.side_effect = [self.config, dict(self.config, read=[])]
        self.assertEqual((await self.read())["state"], "no_grant")
        self.settings.side_effect = None
        self.gateway.target.side_effect = [("session", self.context), ("other", self.context)]
        with self.assertRaisesRegex(WorkError, "CONFLICT"):
            await self.read()
        self.gateway.target.side_effect = None
        self.gateway.project.side_effect = [None, WorkError("CONFLICT")]
        with self.assertRaisesRegex(WorkError, "CONFLICT"):
            await self.read()
        self.gateway.project.side_effect = None
        self.context.qt_profile_switching = True
        with self.assertRaisesRegex(WorkError, "BUSY"):
            await self.read()
        self.assertEqual(len(self.requests), 3)

    async def test_local_edges_are_scoped_and_validity_is_not_the_store_status(self):
        self.seed(0,
                  dict(id="hidden", scope_level="thread", scope_id="other", content="hidden"),
                  dict(id="old", status="superseded", revision=1, valid_to="2020-05-01T00:00:00Z"),
                  dict(id="new", revision=2, supersedes=["old", "new", "old", "hidden"],
                       valid_from="2050-01-01T12:00:00+08:00", source_history_uid="chat",
                       evidence=dict(character_id="kuro", turn_id="hidden", unknown="hidden")),
                  dict(id="maybe", status="pending_confirmation", conflicts_with=["new", "hidden"],
                       valid_to="2020-01-01"),
                  dict(id="chat", scope_level="thread", scope_id="chat"))
        self.seed(1, dict(id="shared", scope_level="global_user", scope_id="local-user",
                          evidence=dict(character_id="yuki", turn_id="hidden"), source_history_uid="other"))
        self.seed(2, dict(id="project", scope_level="project", scope_id="garden"))
        data = await self.read("list")
        self.assertNotIn("hidden", str(data))
        by_id = {row["id"]: row for row in data["memories"]}
        self.assertEqual(set(by_id), {"old", "new", "maybe", "chat", "shared", "project"})
        self.assertEqual(by_id["old"]["validity"], "expired")
        self.assertEqual(by_id["new"]["validity"], "future")
        self.assertEqual(by_id["new"]["supersedes"], ["old"])
        self.assertTrue(by_id["new"]["hasSource"])
        self.assertEqual(by_id["maybe"]["conflicts"], ["new"])
        self.assertEqual(by_id["maybe"]["validity"], "unknown")
        self.assertFalse(by_id["shared"]["hasSource"])
        self.assertEqual(by_id["shared"]["actor"], "")
        self.assertEqual(by_id["project"]["project"], "garden")
        self.assertEqual([r["id"] for r in (await self.read("list", actor="yuki", project="", history=""))["memories"]],
                         ["shared"])
        self.client.assert_not_called()

    async def test_source_requires_matching_revision_and_bound_actor_project(self):
        self.seed(0, dict(id="note", scope_level="thread", scope_id="chat", source_history_uid="chat",
                          evidence=dict(character_id="kuro", turn_id="turn")))
        revision = (await self.read("list"))["revision"]
        result = dict(project_id="garden", history="chat", text="statement", observed_at="2026-12-01T05:00:00Z")
        with patch.object(web_memory.chat_history_manager, "read_memory_source", return_value=result) as owner:
            with self.assertRaisesRegex(WorkError, "CONFLICT"):
                await self.read("source", entry="note", revision="0"*64)
            owner.assert_not_called()
            async def source():
                return (await self.read("source", entry="note", revision=revision))["source"]
            self.assertEqual((await source())["text"], "statement")
            result["history"] = "different"
            self.assertIsNone(await source())
            result.update(history="chat", project_id="different")
            self.assertIsNone(await source())
            result["project_id"] = "garden"
            self.gateway.store.bindings.return_value = {"chat": "different"}
            self.assertIsNone(await source())
            self.gateway.store.bindings.return_value = {}
            self.assertIsNone(await source())

    async def test_renamed_source_must_be_bound_under_the_current_name_or_be_ordinary_chat(self):
        self.seed(0, dict(id="role-note", scope_level="character", source_history_uid="old-chat",
                          evidence=dict(character_id="kuro", turn_id="turn")))
        result = dict(project_id="garden", history="renamed", text="statement", observed_at="2026-12-01T05:00:00Z")
        with patch.object(web_memory.chat_history_manager, "read_memory_source", return_value=result):
            async def source(project):
                context = dict(project=project, history="")
                page = await self.read("list", **context)
                return (await self.read("source", entry="role-note", revision=page["revision"], **context))["source"]
            self.gateway.store.bindings.return_value = {"old-chat": "garden"}
            self.assertIsNone(await source("garden"))
            self.gateway.store.bindings.return_value["renamed"] = "garden"
            self.assertEqual((await source("garden"))["text"], "statement")
            result["project_id"] = ""
            self.assertIsNone(await source(""))
            self.gateway.store.bindings.return_value = {}
            self.assertEqual((await source(""))["history"], "renamed")

    async def test_owner_revision_round_trip_retains_both_versions_only_inside_project(self):
        self.assertEqual(web_memory.memory._MEMORY_REPOSITORY.root(), self.repo.root())
        with patch("open_llm_vtuber.character_memory_sql_index.local_encoder", return_value=None):
            scope = dict(project="garden", history="chat", confirmed=True)
            first = await self.read("list")
            added = await web_memory.handle(self.gateway, "kuro", "add", dict(
                scope, revision=first["revision"], content="測試工作區的開會時間是週二", scope="project"), "fixture-1", True)
            self.assertTrue(added["changed"])
            initial = await self.read("list")
            original, = initial["memories"]
            self.assertEqual((original["actor"], original["scope"], original["version"]), ("", "project", 1))
            revised = await web_memory.handle(self.gateway, "kuro", "revise", dict(
                scope, revision=initial["revision"], entry=original["id"], content="測試工作區的開會時間改為週四"),
                "fixture-2", True)
            self.assertTrue(revised["changed"])
        final = await self.read("list", actor="yuki", history="")
        current, old = sorted(final["memories"], key=lambda row: -row["version"])
        self.assertEqual((current["version"], current["status"], current["supersedes"]), (2, "active", [old["id"]]))
        self.assertEqual((old["version"], old["status"], old["validity"]), (1, "superseded", "expired"))
        self.assertEqual(current["validFrom"], old["validTo"])
        self.assertEqual(old["text"], original["text"])
        self.assertEqual((await self.read("list", project="outside", history=""))["memories"], [])
        self.client.assert_not_called()
