"""Disposable receipts only. Do not contact any running service or read a real profile."""
import asyncio
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from kuro_core.mail_adapter import COUNT_KEYS
from open_llm_vtuber.agent_workspace import life, local_choices, web_health as status, web_speech, web_work
from open_llm_vtuber.agent_workspace.receipts import Receipts
from open_llm_vtuber.agent_workspace.records import WorkError
from open_llm_vtuber.agent_workspace.store import Journal
from open_llm_vtuber.mcpp import schedule_transport

K = "kuro_01"
Y = "yumi_01"


class HealthChecks(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_mail_latest_attempt_beats_current_cache_without_disclosing_contents(self):
        file = self.root / "status.json"
        cfg = NS(core_enabled=True, core_mail_enabled=True, core_mail_status_path=file,
                 core_mail_work_path=self.root / "private.json", core_mail_ttl_seconds=1800, core_mail_max_bytes=65536)
        now = datetime.now(timezone.utc)
        attempt = (now - timedelta(seconds=5)).isoformat()
        good = (now - timedelta(minutes=15)).isoformat()
        data = dict(schemaVersion=1, source="gmail_briefing", lastAttemptAt=attempt, lastAttemptOk=False,
                    lastSuccessAt=good, errorType="auth_required", errorCode="oauth_invalid_grant",
                    counts={key: 4321 for key in COUNT_KEYS}, private="PRIVATE",
                    privacy=dict(bodyFetched=False, attachmentsFetched=False, mailboxModified=False))
        with patch.dict(os.environ, KURO_LAUNCHER_SETTINGS_FILE=str(self.root / "fixture.yml"),
                        KURO_MAIL_STATUS_FILE=str(file)), patch("kuro_launcher.config.load_config", return_value=cfg):
            for change, state in [
                ({}, "auth"), (dict(errorType="provider_error", errorCode="mail_rate_limited"), "error"),
                (dict(lastAttemptOk=True, errorType="", errorCode=""), "ok"),
                (dict(lastSuccessAt=(now - timedelta(days=1)).isoformat()), "stale"),
                (dict(lastSuccessAt=None), "unknown"),
            ]:
                data.update(change)
                file.write_text(json.dumps(data), encoding="utf8")
                before = file.read_bytes()
                row = status._gmail()
                self.assertEqual(row["state"], state)
                self.assertEqual(row["observedAt"], status._time(attempt))
                self.assertEqual(row["lastSuccess"], status._time(data["lastSuccessAt"]))
                self.assertNotIn("PRIVATE", str(row))
                self.assertNotIn("4321", row["detail"])
                self.assertEqual(before, file.read_bytes())

    def test_calendar_handles_reauthorization_staleness_and_unknown_receipt(self):
        good = "2026-12-19T12:01:07Z"
        for extra, expected in [
            (dict(status="authorization_expired"), "auth"), (dict(authorization="missing_scope"), "auth"),
            (dict(status="stale"), "stale"), (dict(authorization="waiting_for_browser"), "warn"),
            (dict(status="offline"), "error"), (dict(credentialPresent=False), "unknown"),
            (dict(operations=[dict(state="unknown", id="PRIVATE")]), "warn"), ({}, "ok"),
        ]:
            data = dict(status="synced", credentialPresent=True, lastSync=good, account="PRIVATE")
            data.update(extra)
            with patch.object(schedule_transport, "request", return_value=dict(ok=True, calendar=data)) as call:
                row = status._calendar()
            call.assert_called_once_with("overview", timeout=1.5)
            self.assertEqual(row["state"], expected)
            self.assertEqual(row["lastSuccess"], status._time(good))
            self.assertNotIn("PRIVATE", str(row))
        self.assertEqual(status._calendar_row(dict(ok=False, code="core_identity_mismatch"))["state"], "unknown")

    async def test_rejected_draft_keeps_its_timestamp_and_success_survives_queue(self):
        journal = Journal(self.root / "work.db")
        self.addCleanup(journal.close)
        work = dict(mode="explore", actors=[K], topic="PRIVATE")
        now = status.stamp()
        status_before = life.state(journal, K)
        status_before.update(enabled=True, job="c"*32, reason="base")
        status_before["config"].update(model="ollama:fixture")
        with journal.write():
            life.put(journal, K, status_before)
            for char, outcome in [("a", "saved"), ("b", "draft_rejected"), ("c", None)]:
                job = char * 32
                journal._create(job, work, due=now+3600000)
                if outcome:
                    journal.db.execute("UPDATE jobs SET state='completed',outcome=? WHERE id=?", (outcome, job))
            journal.db.execute("UPDATE steps SET state='done',finished=? WHERE job=? AND phase='save'",
                               (now-7200000, "a"*32))
            journal.db.execute("UPDATE steps SET state='failed',finished=?,error='paper_citations_invalid' "
                               "WHERE job=? AND phase='write'", (now-3600000, "b"*32))
        settings = NS(character_config=NS(character_name="Kuro"))
        gateway = NS(desktop=NS(workspace=NS(journal=journal, failure=None, stopping=False,
                                            configurations=lambda: {K: settings}), paused=set()),
                     roles=lambda: dict(roles=[dict(id=K, name="Kuro", status="ready", history="PRIVATE")]),
                     target=lambda actor: (None, None))
        before = journal.db.total_changes
        with patch.object(status, "_gmail", side_effect=RuntimeError("PRIVATE")), \
                patch.object(status, "_calendar", return_value=status._calendar_row(dict(ok=False))), \
                patch.object(status, "_history", return_value=status._row("history", "memory", "Memory Core", "ok", "")), \
                patch.object(status, "_docker", side_effect=FileNotFoundError("PRIVATE")), \
                patch.object(status, "_retrieval", return_value=[]), \
                patch.object(local_choices, "discover", AsyncMock(return_value=[dict(id="ollama:fixture", selectable=True)])):
            result = await status.health(gateway, K)
        rows = {r["id"]: r for r in result["rows"]}
        self.assertEqual(set(["gmail", "calendar", "history", "docker", "tts", "runtime", "role-"+K, "work-"+K])
                         - rows.keys(), set())
        self.assertNotIn("PRIVATE", str(result))
        self.assertEqual(rows["gmail"]["state"], "unknown")
        self.assertEqual(rows["role-"+K]["state"], "ok")
        item = rows["work-"+K]
        self.assertEqual((item["state"], item["lastFailure"], item["lastSuccess"], item["nextAt"]),
                         ("warn", now-3600000, now-7200000, now+3600000))
        self.assertIn("引用", item["failureReason"])
        self.assertEqual(rows["model-1"]["state"], "ok")
        self.assertEqual(before, journal.db.total_changes)
        with journal.write():
            journal.db.execute("UPDATE jobs SET state='blocked' WHERE id=?", ("c"*32,))
        item, _ = status._work(journal, K, "Kuro", now)
        self.assertEqual(item["state"], "error")
        self.assertTrue(item["action"])

    def test_discovery_is_nondispatching_and_drops_schemas(self):
        success = "2026-12-19T11:00:00Z"
        results = dict(current=NS(complete=True, observed_at=success, tools=["PRIVATE"]),
                       denied=NS(complete=False, reason="source_auth_denied"),
                       broken=NS(complete=False, observed_at="2026-12-19T12:00:00Z", cache_observed_at=success,
                                 reason="PRIVATE"))
        ctx = NS(tool_manager=NS(enabled_servers=["current","broken","dirty","denied"], _dirty={"dirty"},
                                 adapter=NS(discovery_results=results)),
                 mcp_server_registery=NS(servers={"disabled": "PRIVATE"}))
        rows = {row["name"]: row for row in status._services(ctx)}
        self.assertEqual({key: row["state"] for key,row in rows.items()},
                         dict(current="ok", broken="error", dirty="stale", disabled="off", denied="auth"))
        self.assertEqual(rows["broken"]["lastSuccess"], status._time(success))
        self.assertNotIn("PRIVATE", str(rows))

    def test_actual_lock_and_recovered_budget_are_reported_without_private_snapshot(self):
        journal = Journal(self.root / "work.db")
        self.addCleanup(journal.close)
        now = life.clock.instant("2026-12-17T20:00+08:00")
        night = life.clock.instant("2026-12-18T00:30+08:00")
        morning = life.clock.instant("2026-12-18T08:01+08:00")
        state = life.state(journal, K)
        state.update(enabled=True, job="a"*32, reason="tokens")
        state["config"].update(model="ollama:team::locked", tokens=1000, minutes=1, limitTime=True)
        with journal.write(), patch("open_llm_vtuber.agent_workspace.store.stamp", return_value=now):
            journal._create(state["job"], dict(mode="explore", actors=[K], topic="PRIVATE"), due=morning+60000)
            life.put(journal, K, state)
            life.lock(journal, state["job"], now)
            state["config"]["model"] = "ollama:next"
            state["plans"] = {"PRIVATE": {"title": "PRIVATE"}}
            life.put(journal, K, state)
            life.put(journal, "use:"+K+":charge", dict(phase="choose", start=now-60000, end=now,
                                                        model="ollama:team::locked", tokens=1000, extra="PRIVATE"))
        for reason, message in [("tokens", "等待額度恢復"), ("time", "等待可用時段")]:
            state["reason"] = reason
            state["config"]["limitTokens"] = reason == "tokens"
            with journal.write():
                life.put(journal, K, state)
            before = journal.db.total_changes
            for when, expected in [(now, message), (night, "等待工作時段"), (morning, "等待續作")]:
                row, active = status._work(journal, K, "Kuro", when)
                self.assertEqual(active, "ollama:team::locked")
                self.assertIn(expected, row["detail"])
                self.assertIn("本輪使用 team/locked", row["detail"])
                self.assertIn("下期設定為 next", row["detail"])
                self.assertNotIn("PRIVATE", str(row))
            self.assertEqual(journal.db.total_changes, before)
        state.update(reset=now, reason="tokens")
        state["config"].update(model="C:/PRIVATE/model", limitTokens=True)
        with journal.write():
            life.put(journal, K, state)
        row, active = status._work(journal, K, "Kuro", now)
        self.assertEqual(active, "ollama:team::locked")
        self.assertIn("等待續作", row["detail"])
        self.assertNotIn("PRIVATE", str(row))

    async def test_cloud_catalog_is_owned_by_each_role_and_never_probed(self):
        journal = Journal(self.root / "roles.db")
        self.addCleanup(journal.close)
        configs, contexts = {}, {}
        now = status.stamp()
        for identity, prefix in [(K, "a"), (Y, "b")]:
            state = life.state(journal, identity)
            state.update(enabled=True, job=prefix*32, reason="base")
            state["config"]["model"] = "selected"
            with journal.write():
                journal._create(state["job"], dict(mode="explore", actors=[identity], topic="PRIVATE"), due=now+60000)
                life.put(journal, identity, state)
            name = life.SPACE_ACTORS[identity]
            configs[identity] = NS(character_config=NS(character_name=name))
            client = object()
            names = frozenset({"selected", "PRIVATE"}) if identity == K else frozenset({"other"})
            cache = (client, float("inf"), names, False)
            llm = NS(model="selected", client=client, _model_list_cache=cache)
            contexts[identity] = NS(agent_engine=NS(_llm=llm), config=NS(silent=True))
        gateway = NS(desktop=NS(workspace=NS(journal=journal, failure=None, stopping=False,
                                            configurations=lambda: configs), paused=set(), recipients=lambda a: [1]),
                     target=lambda identity: ("uid", contexts[identity]),
                     roles=lambda: dict(roles=[dict(id=k, name=v, status="ready") for k,v in life.SPACE_ACTORS.items()]))

        async def check(actor, kuro, yuki):
            data = await status.health(gateway, actor)
            self.assertNotIn("PRIVATE", str(data))
            states = {r["name"]: r["state"] for r in data["rows"] if r["group"] == "model"}
            self.assertEqual(states["Kuro 研究模型"], kuro)
            self.assertEqual(states["Yuki 研究模型"], yuki)
            self.assertEqual(states["桌面對話模型"], kuro if actor == K else yuki)

        with patch.object(status, "_gmail", return_value=[]), patch.object(status, "_calendar", return_value=[]), \
                patch.object(status, "_history", return_value=[]), patch.object(status, "_docker", return_value=[]), \
                patch.object(status, "_retrieval", return_value=[]), \
                patch("open_llm_vtuber.agent_workspace.turn_models.account_models", AsyncMock()) as cloud, \
                patch.object(local_choices, "discover", AsyncMock()) as local:
            await check(K, "ok", "warn")
            await check(Y, "ok", "warn")
            llm = contexts[Y].agent_engine._llm
            llm._model_list_cache = (llm.client, 0, frozenset({"selected"}), False)
            await check(K, "ok", "stale")
            llm.client = object()
            await check(K, "ok", "unknown")
            del contexts[Y]
            await check(K, "ok", "unknown")
            cloud.assert_not_awaited()
            local.assert_not_awaited()

    async def test_no_voice_or_model_generation(self):
        voice = NS(api_url="http://127.0.0.1:9880/tts", voice_id="PRIVATE")
        with patch("kuro_launcher.voice_client.readiness", return_value=dict(state="cold", reason="尚未預載")) as mocked:
            self.assertEqual(status._tts(voice)["state"], "idle")
            mocked.assert_called_once_with("http://127.0.0.1:9880", "PRIVATE", timeout=2)
            voice.api_url = "https://example.invalid/tts"
            self.assertEqual(status._tts(voice)["state"], "unknown")
            self.assertEqual(mocked.call_count, 1)
        with patch.object(web_speech, "handle", AsyncMock(return_value=dict(ok=True, playback=dict(
                connected=True, preview="failed", previewAvailable=True)))) as mocked:
            self.assertEqual((await status._playback(None, K))["state"], "error")
            mocked.assert_awaited_once_with(None, K, "playback", {}, None, False)
        with patch.object(local_choices, "discover", AsyncMock(return_value=[])):
            items = await status._models([("local", "ollama:absent", None, None), ("cloud", "remote", None, None)])
        self.assertEqual([item["state"] for item in items], ["error","unknown"])

    def test_last_success_requires_a_matching_completed_receipt(self):
        journal = Journal(self.root / "work.db")
        self.addCleanup(journal.close)
        store = Receipts(self.root / "web.db")
        self.addCleanup(store.db.close)
        gateway = NS(store=store, desktop=NS(workspace=NS(journal=journal)))
        now = status.stamp()
        with journal.write():
            journal._create("a"*32, dict(mode="explore", actors=[K], topic="PRIVATE"))
            for phase, offset, reason in [("choose", 3000, "completed"), ("write", 1000, "failed")]:
                result = dict(model="model", provider="ollama_llm", reasoning=dict(status=reason))
                journal.db.execute("UPDATE steps SET state='done',finished=?,result=? WHERE phase=?",
                                   (now-offset, json.dumps(result), phase))
            for seq, outcome in [(5, "completed"), (6, "partial"), (7, "skipped")]:
                journal.db.execute("INSERT INTO steps(job,seq,phase,actor,state,result,finished) "
                                   "VALUES(?,?,'speak',?,'done',?,?)", ("a"*32, seq, K,
                                   json.dumps(dict(status=outcome)), now-10000+seq))
        for seq, speaker, outcome in [(0, K, "skipped"), (1, Y, "completed")]:
            store.db.execute("INSERT INTO requests(id,op,actor,state,result,updated) "
                             "VALUES(?,'ai.send',?,'finished',?,?)", (str(seq), speaker,
                             json.dumps(dict(speech=dict(status=outcome))), datetime.now(timezone.utc).isoformat()))
        self.assertEqual(status._last_playback(gateway, K), now-10000+5)
        self.assertGreaterEqual(status._last_playback(gateway, Y), now)
        self.assertEqual(status._last_model_use(journal, K, "ollama:model"), now-3000)
        self.assertIsNone(status._last_model_use(journal, K, "model"))
        self.assertIsNone(status._last_model_use(journal, Y, "ollama:model"))

    def test_memory_status_uses_only_metadata_and_fails_closed(self):
        from open_llm_vtuber import personal_experience as xp
        with patch.object(xp, "settings", return_value={"fixture": True}), patch.object(xp, "client") as client:
            endpoint = client.return_value.__enter__.return_value
            endpoint.get.return_value.status_code = 403
            self.assertEqual(status._history()["state"], "auth")
            endpoint.get.assert_called_once_with("experiences/status", timeout=2)
            endpoint.get.return_value.status_code = 200
            endpoint.get.return_value.json.return_value = dict(contract="personal_experience.v1", data="PRIVATE")
            result = status._history()
            self.assertEqual(result["state"], "ok")
            self.assertNotIn("PRIVATE", str(result))
            endpoint.post.assert_not_called()

    def test_memory_status_detects_mismatch_and_summarizes_only_current_actor(self):
        from open_llm_vtuber import personal_experience as xp
        rule = dict(character_id=K, project_id="PRIVATE", grant_id="invite", client_name="PRIVATE",
                    since="2026-01-01T00:00:00+00:00", allowed_relations=[])
        conf = dict(history_v2=True, capture=[rule], read=[rule, dict(rule, character_id=Y, project_id="other")])
        with patch.object(xp, "settings", return_value=conf), patch.object(xp, "client") as client:
            api = client.return_value.__enter__.return_value
            api.get.return_value.status_code = 200
            api.get.return_value.json.return_value = dict(contract="personal_experience.v1", grants=[])
            self.assertEqual(status._history(K)["state"], "auth")
            api.get.return_value.json.return_value["grants"] = [rule]
            result = status._history(K)
            self.assertEqual(result["state"], "ok")
            self.assertIn("1 個專案", result["detail"])
            self.assertNotIn("PRIVATE", str(result))
            self.assertNotIn("other", str(result))
            self.assertEqual(status._history("another")["state"], "idle")
            api.post.assert_not_called()

    def test_only_inspects_fixed_docker_image(self):
        from open_llm_vtuber.agent_workspace import lab_runner
        outcome = NS(returncode=0, stdout=b"sha256:" + b"c"*64 + b"\n")
        with patch.object(status.subprocess, "run", return_value=outcome) as invoke:
            self.assertEqual(status._docker()["state"], "ok")
            self.assertEqual(invoke.call_args.args[0],
                             [*lab_runner.DOCKER, "image", "inspect", lab_runner.IMAGE, "--format", "{{.Id}}"])
            self.assertFalse(invoke.call_args.kwargs.get("shell"))
            outcome.returncode = 1
            self.assertEqual(status._docker()["state"], "error")

    async def test_failed_scheduler_does_not_suppress_other_checks(self):
        gateway = NS(desktop=NS(workspace=NS(journal=None, failure="PRIVATE", stopping=True,
                                            configurations=lambda: {}), paused=set()))
        with patch.object(status, "_gmail", return_value=status._row("gmail", "external","Gmail","auth","缺少授權")), \
                patch.object(status, "_calendar", side_effect=RuntimeError("PRIVATE")), \
                patch.object(status, "_history", side_effect=RuntimeError("PRIVATE")), \
                patch.object(status, "_docker", side_effect=RuntimeError("PRIVATE")), \
                patch.object(status, "_retrieval", return_value=[]):
            result = await status.health(gateway, K)
        self.assertNotIn("PRIVATE", str(result))
        self.assertEqual({row["id"]:row["state"] for row in result["rows"] if row["id"] in {"gmail","scheduler"}},
                         {"scheduler":"error","gmail":"auth"})
        row, = await status._probe("key", "lab", "name", AsyncMock(side_effect=asyncio.TimeoutError)())
        self.assertEqual(row["state"], "unknown")
        self.assertIn("逾時", row["detail"])

    async def test_read_route_survives_an_offline_scheduler_without_opening_a_write_path(self):
        gateway = NS(desktop=NS(workspace=NS(journal=None, failure="PRIVATE", stopping=True,
                                            configurations=lambda: {K: object()})))
        with patch.object(status, "health", AsyncMock(return_value=dict(ok=True, actor=K))) as handler:
            for identity, data, write in [(Y, {}, False), (K, {"mode": "refresh"}, False), (K, {}, True)]:
                with self.assertRaises(WorkError):
                    await web_work.handle(gateway, identity, "health", data, None, write)
            handler.assert_not_awaited()
            self.assertEqual(await web_work.handle(gateway, K, "health", {}, None, False), dict(ok=True, actor=K))
            handler.assert_awaited_once_with(gateway, K)
