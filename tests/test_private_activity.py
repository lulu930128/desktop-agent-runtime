"""Exercise the actual host scheduler and author boundary without a real persona or paid provider."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

import httpx
import launcher_qt  # noqa: F401
from kuro_launcher.agent_work_contract import SPACE_ACTORS
from open_llm_vtuber.agent_workspace import author, exploration, runtime, store
from open_llm_vtuber.agent_workspace.intent import work_only
from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository


class ActivityTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.space = self.root / "spaces"
        self.now = store.stamp()
        self.decisions = {}
        self.calls, self.public = [], []
        self.http_status = 200
        self.no_matches = False
        self.configs = {}
        self.host = NS(client_contexts={}, client_roles={}, client_connections={})
        self.desktop = NS(primary_actor="kuro_01", peers=lambda: {"yumi_01":self.configs["yumi_01"]},
                          failures={}, host=self.host, channels={})
        self.override(patch.dict(os.environ, KURO_AGENT_WORK_FILE=str(self.root/"journal.sqlite3"),
                                 KURO_AGENT_SPACES_ROOT=str(self.space), KURO_MEMORY_ROOT=str(self.root/"memories"),
                                 KURO_PROJECTS_DIR=""))
        self.override(patch.object(store, "stamp", lambda: self.now))
        self.override(patch.object(runtime, "stamp", lambda: self.now))
        self.override(patch.object(runtime, "resolve", lambda role: self.persona(role.conf_uid)))
        self.override(patch.object(author.LLMFactory, "create_llm", self.model))
        for actor, name in SPACE_ACTORS.items():
            folder = self.space / name
            folder.mkdir(parents=True)
            (folder / ".actor-id").write_text(actor, encoding="utf-8")
            options = NS(model_dump=lambda a=actor: dict(model="fixture-"+a))
            agent = NS(conversation_agent_choice="basic_memory_agent",
                       agent_settings=NS(basic_memory_agent=NS(llm_provider="openai_llm")),
                       llm_configs=NS(openai_llm=options))
            config = NS(character_config=NS(conf_uid=actor, character_name=name, agent_config=agent), local_only=False)
            self.configs[actor] = config
            repo = CharacterMemoryRepository()
            path = repo.store_path(actor)
            path.parent.mkdir(parents=True)
            entries = [dict(id=str(i), scope_level=scope, scope_id=owner, enabled=enabled, source="manual",
                            status="active" if enabled else "disabled", content=content)
                       for i,(scope, owner, enabled, content) in enumerate([
                           ("character",actor,True,"interest-"+actor), ("character",actor,False,"DISABLED"),
                           ("global_user","local-user",True,"USER-ONLY"), ("thread","h",True,"THREAD-ONLY")])]
            path.write_text(json.dumps(dict(repo.empty_store(actor),entries=entries)), encoding="utf-8")
        self.desktop.default = NS(config=self.configs["kuro_01"],persona=self.persona("kuro_01"))
        await self.start()
        self.addAsyncCleanup(self.stop)

    def override(self, p):
        p.start()
        self.addCleanup(p.stop)

    def persona(self, actor):
        return NS(static_text="persona-"+actor, expression=lambda locale:"style-"+actor,
                  revision=1, content_digest="digest-"+actor)

    def model(self, **config):
        async def stream(messages, system):
            data = json.loads(messages[0]["content"])
            actor = data["author"]
            self.calls.append((actor, system, data))
            assert config["model"] == "fixture-"+actor
            assert "persona-"+actor in system
            assert data["roleMemories"] == ["interest-"+actor]
            if "decision" in data:
                text = "作品 "+actor+" "+data["decision"]["title"]
                if data["papers"]:
                    text += " [S1.1]"
                yield json.dumps(dict(text=text,takeaway="仍待觀察",speech=""))
            else:
                yield json.dumps(self.decisions[actor])
        return NS(_uses_responses=True, chat_completion=stream, model=config["model"], last_usage={"fixture":True})

    def paper(self, request):
        self.public.append(str(request.url))
        items = [] if self.no_matches else [dict(DOI="10.1234/sample",title=["Ocean circulation"],
                                                  published={"date-parts":[[2020]]},abstract="Public fixture abstract.")]
        return httpx.Response(self.http_status, json={"message":{"items":items}})

    def enable_personal(self, respond):
        from open_llm_vtuber.agent_workspace import personal_turn
        from open_llm_vtuber.mcpp.server_registry import ServerRegistry
        llm = Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"
        source = json.loads((llm / "mcp_servers.json").read_text(encoding="utf-8"))["mcp_servers"]["kuro-filesystem"]
        source["command"] = str((llm / source["command"]).resolve())
        source["args"] = [str(llm / source["args"][0])]
        config = self.root / "mcp.json"
        config.write_text(json.dumps({"mcp_servers": {"kuro-filesystem": source}}), encoding="utf-8")
        self.override(patch.object(personal_turn, "ServerRegistry", return_value=ServerRegistry(config)))
        for actor, profile in self.configs.items():
            basic = profile.character_config.agent_config.agent_settings.basic_memory_agent
            basic.use_mcpp = True
            basic.mcp_enabled_servers = ["kuro-filesystem"]
            (self.space / SPACE_ACTORS[actor] / "Calendar").mkdir()

        def model(**options):
            async def stream(messages, system):
                data = json.loads(messages[0]["content"])
                receipts = [json.loads(m["content"])["privateToolReceipt"] for m in messages[2::2]]
                self.calls.append((data["author"], system, data))
                yield json.dumps(respond(data, receipts, system))
            return NS(_uses_responses=True, model=options["model"], chat_completion=stream,
                      last_usage={"input_tokens": 3, "output_tokens": 2})
        self.override(patch.object(author.LLMFactory, "create_llm", model))

    async def test_headless_scheduled_file_calls_and_restart(self):
        revisit = False
        def respond(data, receipts, system):
            actor = data["author"]
            self.assertIn("Calendar/", system)
            if revisit:
                actions = [("read_personal_file", {"path": "草稿/冬.txt"})]
            else:
                actions = [("list_personal_files", {"path": ""}),
                           ("create_personal_folder", {"path": "草稿"}),
                           ("save_personal_file", {"path": "草稿/雪.txt", "text": actor}),
                           ("move_personal_file", {"path": "草稿/雪.txt", "destination": "草稿/冬.txt"}),
                           ("list_personal_files", {"path": ""}),
                           ("read_personal_file", {"path": "草稿/冬.txt"}),
                           ("read_personal_file", {"path": "../Yuki/草稿/冬.txt"})]
            if len(receipts) < len(actions):
                name, args = actions[len(receipts)]
                return {"output": {name: args}}
            self.assertIn(actor, receipts[0 if revisit else 5]["result"])
            if not revisit:
                self.assertTrue(all(r["ok"] for r in receipts[:-1]), receipts)
                self.assertFalse(receipts[-1]["ok"])
            return {"output": self.decisions[actor]}
        self.enable_personal(respond)
        jobs = []
        for actor in SPACE_ACTORS:
            self.pick(actor, "rest")
            job = await self.settle(await self.create(actor, 1), polls=3000)
            self.assertEqual(job["outcome"], "rest")
            self.assertEqual(job["steps"][0]["result"]["usage"]["input_tokens"], 24)
            self.assertEqual(job["steps"][3]["state"], "skipped")
            jobs.append(job["nextJob"])
        self.assertFalse(self.host.client_contexts)
        await self.stop()
        revisit = True
        await self.start()
        self.now = max(self.db.job(job)["due"] for job in jobs)
        for key in jobs:
            self.assertEqual((await self.settle(key, polls=3000))["outcome"], "rest")

    async def test_replay_move_and_no_progress_finish(self):
        interrupted = True
        def respond(data, receipts, system):
            if not receipts:
                return {"output": {"move_personal_file": {"path": "one", "destination": "two"}}}
            if interrupted:
                return {"output": {"invalid": "fixture"}}
            self.assertTrue(receipts[0]["replay"])
            if len(receipts) <= 2:
                return {"output": {"list_personal_files": {"path": "missing"}}}
            self.assertFalse(receipts[1]["ok"])
            self.assertEqual(receipts[-1]["reason"], "no_progress_finish_task")
            self.assertIn("File calls have ended", system)
            return self.decisions[data["author"]]
        self.enable_personal(respond)
        actor = "yumi_01"
        self.pick(actor, "rest")
        folder = self.space / "Yuki"
        (folder / "one").write_text("original")
        key = await self.create(actor)
        await self.settle(key, "blocked", polls=3000)
        self.assertEqual((folder / "two").read_text(), "original")
        await self.stop()
        (folder / "two").rename(folder / "three")
        (folder / "one").write_text("replacement")
        interrupted = False
        await self.start()
        await self.desk.execute_authorized(None, dict(action="resume", operation=uuid4().hex, job=key))
        job = await self.settle(key, polls=3000)
        self.assertEqual(job["outcome"], "rest")
        self.assertEqual((folder / "one").read_text(), "replacement")
        self.assertFalse((folder / "two").exists())

    async def test_all_author_phases_keep_private_results_in_own_call(self):
        def respond(data, receipts, system):
            actor = data["author"]
            self.assertIn("Calendar/", system)
            self.assertNotIn("private-note", json.dumps(data))
            if not receipts:
                return {"output": {"read_personal_file": {"path": "note"}}}
            self.assertTrue(receipts[0]["ok"])
            self.assertIn("private-note-" + actor, receipts[0]["result"])
            if "Choose a useful scientific question" in system:
                result = dict(question="公開問題", angle="觀察", query="ocean circulation", focus="", preferred="crossref")
            elif "Decide for yourself this period." in system:
                result = self.decisions[actor]
            else:
                text = "公開發言"
                if data["papers"]:
                    text += " [" + data["papers"][0]["label"] + "]"
                result = dict(text=text, takeaway="公開結論", speech="")
            return {"output": result}
        self.enable_personal(respond)
        for actor, folder in SPACE_ACTORS.items():
            (self.space / folder / "note").write_text("private-note-" + actor)
        self.pick("yumi_01", "new", title="私人的小詩")
        for mode in ("explore", "research", "discuss", "group"):
            body = dict(action="create", operation=uuid4().hex, mode=mode,
                        actors=["yumi_01"] if mode == "explore" else list(SPACE_ACTORS),
                        topic="" if mode == "explore" else "公開討論", source="crossref")
            key = (await self.desk.execute_authorized(None, body))["job"]
            job = await self.settle(key, polls=5000)
            for step in job["steps"]:
                if step["phase"] in ("choose", "plan", "write", "synthesis"):
                    self.assertEqual(step["result"]["reasoning"]["tools"][0]["ok"], True)
            self.assertNotIn("private-note", json.dumps(job))
        self.assertFalse(self.host.client_contexts)
        self.assertNotIn("private-note", str(self.public))

    async def test_headless_permissions_and_tool_free_work_with_disk_offline(self):
        from open_llm_vtuber.agent_workspace.personal_turn import MCPClient
        actor = "yumi_01"
        availability = []
        def respond(data, receipts, system):
            self.assertFalse(receipts)
            self.assertIn("Calendar/", system)
            availability.append("Available through kuro-filesystem" in system)
            return self.decisions[actor]
        self.enable_personal(respond)
        self.pick(actor, "rest")
        basic = self.configs[actor].character_config.agent_config.agent_settings.basic_memory_agent
        with patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(self.root / "absent")), patch.object(
                MCPClient, "call_tool", side_effect=AssertionError("unexpected file access")):
            for enabled, owners in [(False, ["kuro-filesystem"]), (True, []), (True, ["kuro-filesystem"])]:
                basic.use_mcpp, basic.mcp_enabled_servers = enabled, owners
                self.assertEqual((await self.settle(await self.create(actor)))["outcome"], "rest")
        self.assertEqual(availability, [False, False, True])
        self.assertFalse((self.root / "absent").exists())

    async def test_assigned_public_keywords_also_in_private_note(self):
        def respond(data, receipts, system):
            if "Choose a useful scientific question" not in system:
                return {"output": dict(text="研究紀錄 [S1.1]", takeaway="研究", speech="")}
            if not receipts:
                return {"output": {"list_personal_files": {"path": ""}}}
            if len(receipts) == 1:
                return {"output": {"read_personal_file": {"path": "note"}}}
            self.assertTrue(all(r["ok"] for r in receipts))
            self.assertIn("fixture-secret", receipts[-1]["result"])
            return {"output": dict(query=data["topic"], question="問題", angle="觀察", focus="", preferred="crossref")}
        self.enable_personal(respond)
        actor = "yumi_01"
        (self.space / "Yuki" / "note").write_text("fixture-secret: ocean circulation", encoding="utf-8")
        job = await self.desk.execute_authorized(None, dict(action="create", operation=uuid4().hex,
            actors=[actor], mode="research", source="crossref", topic="ocean circulation"))
        result = await self.settle(job["job"], polls=3000)
        self.assertEqual(result["steps"][0]["result"]["query"], "ocean circulation")
        self.assertGreater(len(self.public), 0)
        self.assertTrue(any("ocean circulation" in str(httpx.URL(url).params) or
                            "ocean circulation" in httpx.URL(url).params.values() for url in self.public))
        self.assertNotIn("fixture-secret", str(self.public))

    async def start(self):
        self.desk = runtime.Workspace(self.desktop)
        self.life = self.desk.lifespan(None)
        await self.life.__aenter__()
        self.db = self.desk.journal
        self.assertIsNotNone(self.db)
        await self.desk.papers.client.aclose()
        self.desk.papers.client = httpx.AsyncClient(transport=httpx.MockTransport(self.paper))
        self.desk.papers.spacing["crossref"] = 0

    async def stop(self):
        await self.life.__aexit__(None,None,None)

    def pick(self, actor, choice, topic="", title="", query=""):
        self.decisions[actor] = dict(choice=choice,topicId=topic,title=title,reason="自己的選擇",
                                     question="下次探索什麼",publicQuery=query)

    async def create(self, actor, repeat=0):
        body = dict(action="create",operation=uuid4().hex,mode="explore",actors=[actor],topic="",
                    source="crossref",repeatDays=repeat)
        result = await self.desk.execute_authorized("fixture",body)
        self.assertTrue((await self.desk.execute_authorized("fixture",body))["replay"])
        return result["job"]

    async def settle(self, key, state="completed", *, polls=500):
        self.desk.touch()
        for _ in range(polls):
            if self.db.job(key)["state"] in ("completed","blocked","cancelled","paused"):
                break
            await asyncio.sleep(.01)
        job = self.db.detail(key)
        self.assertEqual(job["state"],state,[(s["phase"],s["state"],s["error"]) for s in job["steps"]])
        self.assertNotIn("problem",job)
        return job

    async def test_independent_roles_restart_move_resume_switch_shelve_abandon_and_rest(self):
        y, k = "yumi_01", "kuro_01"
        self.pick(y,"new",title="潮汐筆記",query="ocean circulation")
        self.pick(k,"new",title="微型故事")
        first, kuro = await self.create(y,1), await self.create(k)
        j, other = await self.settle(first), await self.settle(kuro)
        self.assertEqual(len(self.public),1)
        self.assertNotIn("interest", self.public[0])
        self.assertEqual(j["steps"][1]["result"]["attempts"][0]["http"],200)
        saved = j["steps"][3]["result"]
        path = self.space/saved["address"]
        self.assertEqual(path.parent.parent.name,"Yuki")
        self.assertIn("10.1234/sample",path.read_text(encoding="utf8"))
        self.assertEqual((self.space/other["steps"][3]["result"]["address"]).parent.parent.name,"Kuro")
        self.assertEqual(self.host.client_contexts,{})  # Neither role needed a conversation.
        await self.stop()
        moved = self.root/"hdd"
        self.space.rename(moved)
        self.space = moved
        os.environ["KURO_AGENT_SPACES_ROOT"] = str(moved)
        await self.start()
        for choice,topic,title in [("continue",first,""),("new","","別的題目"),("shelve",first,""),
                                   ("continue",first,""),("abandon",first,""),("rest","","")]:
            self.pick(y, choice, topic, title)
            key = j["nextJob"]
            self.now = self.db.job(key)["due"]
            j = await self.settle(key)
            self.assertEqual(j["outcome"], "saved" if choice in exploration.WORK else choice)
            if choice=="continue":
                self.assertIn("潮汐筆記", self.calls[-1][2]["previousRevision"])
                self.assertEqual((moved/j["steps"][3]["result"]["address"]).parent.name,first)
            if choice in ("shelve","rest","abandon"):
                self.assertTrue(all(s["state"]=="skipped" for s in j["steps"][1:]))
            self.assertEqual(j["unread"],0)
        self.assertEqual(len(list(moved.rglob("*.md"))),5)
        self.assertIsNone(self.db.highlight())
        for query in ("雪雪最近在忙什麼？","你最近有什麼興趣？"):
            data,_ = await self.desk.context(y,"digest-"+y,query)
            self.assertIn("別的題目",data)
            self.assertNotIn("微型故事",data)
            self.assertNotIn(str(moved),data)
            self.assertTrue(work_only(query))
        self.assertIsNone(await self.desk.context(y,"digest-"+y,"我最近有什麼興趣？"))
        self.assertIsNone(await self.desk.context(k,"digest-"+k,"雪雪最近在忙什麼？"))
        self.assertNotIn("別的題目",(await self.desk.context(k,"digest-"+k,"你的作品"))[0])

    async def test_recurring_source_failure_advances_choice_keeps_original_receipt(self):
        y = "yumi_01"
        self.pick(y,"new",title="海流",query="ocean circulation")
        self.no_matches = True
        key = await self.create(y,1)
        for status,reason in [(200,"paper_no_matches"),(503,"paper_http_503")]:
            self.http_status=status
            j = await self.settle(key)
            self.assertEqual(j["outcome"],"source_unavailable")
            self.assertEqual(j["steps"][1]["error"],reason)
            self.assertEqual(j["steps"][1]["result"]["attempts"][0]["http"],status)
            self.assertEqual(j["steps"][2]["state"],"skipped")
            key=j["nextJob"]
            self.now=self.db.job(key)["due"]
        self.pick(y,"rest")
        self.assertEqual((await self.settle(key))["outcome"],"rest")
        data=self.calls[-1][2]
        self.assertEqual(data["recent"][0]["error"],"paper_http_503")
        self.assertNotIn("revision",data["topics"][0])
        self.assertEqual(len(list(self.space.rglob("*.md"))),0)

    async def test_disk_failure_replay_and_pause(self):
        y="yumi_01"
        self.pick(y,"new",title="小詩")
        key=await self.create(y)
        await self.desk.execute_authorized(None,dict(action="pauseAgent",operation=uuid4().hex,actor=y,paused=True))
        await asyncio.sleep(.03)
        self.assertEqual(self.calls,[])
        original=exploration.save
        def interrupted(*args):
            original(*args)
            raise store.WorkError("activity_space_unavailable")
        with patch.object(exploration,"save",interrupted):
            await self.desk.execute_authorized(None,dict(action="pauseAgent",operation=uuid4().hex,actor=y,paused=False))
            await self.settle(key,"blocked")
        self.assertEqual(len(self.calls),2)
        await self.desk.execute_authorized(None,dict(action="resume",job=key,operation=uuid4().hex))
        j=await self.settle(key)
        self.assertEqual(j["outcome"],"saved")
        self.assertEqual(len(list(self.space.rglob("*.md"))),1)
        self.assertEqual(len(self.calls),2)
        os.environ["KURO_AGENT_SPACES_ROOT"]=str(self.root/"missing")
        missing=await self.create(y)
        self.assertEqual((await self.settle(missing,"blocked"))["steps"][3]["error"],"activity_space_unavailable")
        self.assertFalse((self.root/"missing").exists())
        self.assertIn("小詩",(await self.desk.context(y,"digest-"+y,"你的作品"))[0])

    async def test_old_topics_rotate_back_into_planning(self):
        y="yumi_01"
        ids=[]
        for i in range(24):
            self.pick(y,"new",title="題 "+str(i))
            key=await self.create(y)
            await self.settle(key)
            ids.append(key)
        observed=set()
        for _ in range(4):
            self.pick(y,"rest")
            await self.settle(await self.create(y))
            topics=self.calls[-1][2]["topics"]
            self.assertLessEqual(len(topics),16)
            observed.update(t["topicId"] for t in topics)
        self.assertEqual(observed,set(ids))
        offered=exploration.history(self.db.db,y)["topics"]
        old=next(t for t in offered if t["topicId"] in ids[:8])
        self.pick(y,"continue",old["topicId"])
        j=await self.settle(await self.create(y))
        self.assertIn(old["title"], self.calls[-1][2]["previousRevision"])
        self.assertEqual(j["topic"],old["title"])

    async def test_cancel_during_save_keeps_receipt_without_starting_next_slot(self):
        y = "yumi_01"
        entered, release = threading.Event(), threading.Event()
        original = exploration.save
        def slow_save(*args):
            entered.set()
            if not release.wait(4):
                raise AssertionError("shared event loop blocked")
            return original(*args)
        self.pick(y, "new", title="燈影")
        with patch.object(exploration, "save", slow_save):
            key = await self.create(y,1)
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                receipt = await self.desk.execute_authorized(None,dict(action="cancel",job=key,operation=uuid4().hex))
                self.assertTrue(receipt["finishingRevision"])
            finally:
                release.set()
            j = await self.settle(key)
        self.assertEqual(j["outcome"], "saved")
        self.assertIsNone(j["nextJob"])
        self.assertTrue((self.space/j["steps"][3]["result"]["address"]).is_file())

    async def test_restore_snapshot_with_unsettled_file_replays_same_revision(self):
        from open_llm_vtuber.memory_maintenance import snapshot_workspace
        self.pick("yumi_01", "new", title="紙鶴")
        key = await self.create("yumi_01")
        original = exploration.save
        # Snapshot after the file rename and before the scheduler receives save's result.
        snapshot = self.root / "recovered.sqlite3"
        def snapshot_after_save(*args):
            result = original(*args)
            snapshot_workspace(self.db.path, snapshot)
            return result
        with patch.object(exploration, "save", snapshot_after_save):
            j = await self.settle(key)
        await self.stop()
        os.environ["KURO_AGENT_WORK_FILE"] = str(snapshot)
        await self.start()
        recovered = await self.settle(key)
        self.assertEqual(recovered["steps"][3]["result"],j["steps"][3]["result"])
        self.assertEqual(self.db.db.execute("PRAGMA user_version").fetchone()[0],1)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len(list(self.space.rglob("*.md"))),1)

    async def test_model_cannot_select_other_actor_path_or_private_query(self):
        y,k = "yumi_01","kuro_01"
        self.pick(k,"new",title="墨水")
        other = await self.create(k)
        await self.settle(other)
        self.pick(y,"continue",topic=other)
        key = await self.create(y)
        self.assertEqual((await self.settle(key,"blocked"))["steps"][0]["error"],"invalid_activity_topic")
        for topic in ("../Kuro", "C:/project", other+"/../"+other):
            with self.assertRaises(store.WorkError):
                exploration.revision_path(y, topic, key)
        self.pick(y,"new",title="文字",query="private fixture name")
        with self.assertRaisesRegex(store.WorkError,"invalid_public_keywords"):
            exploration.decision(self.decisions[y],key,[],["只供自己使用的名字「Private Fixture Name」"])
        self.assertEqual(self.public,[])

    async def test_chat_model_receives_only_own_activity_with_role_memory_enabled(self):
        from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
        from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
        from open_llm_vtuber.persona import Persona
        from open_llm_vtuber.persona.turn import PersonaTurnContext
        from test_no_tool_query_truth import FixtureLLM
        y,k = "yumi_01","kuro_01"
        for actor,title in ((y,"潮汐觀察"),(k,"小鳥素描")):
            self.pick(actor,"new",title=title)
            await self.settle(await self.create(actor))
        self.no_matches=True
        self.pick(y,"new",title="深海疑問",query="ocean circulation")
        await self.settle(await self.create(y,1))
        for actor,query,scope,expected in (
                (y,"雪雪最近在忙什麼？","role",True), (y,"你最近有什麼興趣？","inherit",True),
                (y,"我最近有什麼興趣？","role",False), (k,"雪雪最近在忙什麼？","role",False),
                (y,"你的作品","none",False), (k,"你的作品","role",True)):
            llm = FixtureLLM()
            agent = BasicMemoryAgent(llm,"fixture",NS(extract_emotion=lambda _:[]),use_mcpp=False,
                                     segment_method="regex")
            self.desk.bind(NS(agent_engine=agent))
            agent.set_memory_from_history(actor,"")
            agent.project_memory=scope
            persona=Persona(actor,"fixture","test persona","digest-"+actor)
            turn=PersonaTurnContext("fixture",persona,actor,"","","t","ja-JP","summary","dual_lane","")
            batch=BatchInput([TextData(TextSource.INPUT,query)],persona_turn=turn)
            _ = [event async for event in agent.chat(batch)]
            self.assertEqual(len(llm.calls),1)
            messages,_,_ = llm.calls[0]
            notes=[m["content"] for m in messages if isinstance(m.get("content"),str)
                   and m["content"].startswith("AGENT_NOTE_JSON ")]
            self.assertEqual(bool(notes),expected,(actor,query,scope))
            if expected:
                history=json.loads(notes[0].removeprefix("AGENT_NOTE_JSON "))["privateActivity"]
                titles=[t["title"] for t in history["topics"]]
                self.assertIn("潮汐觀察" if actor==y else "小鳥素描",titles)
                self.assertNotIn("小鳥素描" if actor==y else "潮汐觀察",titles)
                if actor==y:
                    self.assertEqual(history["recent"][0]["outcome"],"source_unavailable")
                    self.assertNotIn("revision",next(t for t in history["topics"] if t["title"]=="深海疑問"))
