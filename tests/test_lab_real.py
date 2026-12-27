"""Explicit opt-in integration. Only isolated actor folders, private Journal and guest runs."""
import base64
import hashlib
import json
import os
import re
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

import yaml
import test_local_lab as fixture
from kuro_launcher.agent_work_contract import SPACE_ACTORS
from open_llm_vtuber.persona import resolve
from open_llm_vtuber.agent_workspace import (
    author, lab_projects, lab_runner, lab_workspace, life_budget, personal_turn, runtime,
)


@skipUnless(os.getenv("KURO_LAB_REAL") == "1", "requires installed local profiles, stdio and Docker")
class RealProjects(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for"):
        locals()[method] = getattr(fixture.LocalLab, method)

    async def asyncSetUp(self):
        await fixture.LocalLab.asyncSetUp(self)
        self.assertTrue(self.space.is_relative_to(Path(os.environ["PROJECT_TEST_TEMP"])))
        self.assertTrue(self.db.path.is_relative_to(Path(os.environ["PROJECT_TEST_TEMP"])))
        root = Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"
        cfg = yaml.safe_load((root / "conf.launcher_runtime.yaml").read_text(encoding="utf-8-sig"))
        personas = {}
        for actor in SPACE_ACTORS:
            role = (cfg if actor == fixture.K else cfg["desktop_agents"][actor])["character_config"]
            profile = self.configs[actor].character_config
            self.assertEqual(role["conf_uid"], actor)
            profile.character_name = role["character_name"]
            personas[actor] = resolve(role)
            base = role["agent_config"]["agent_settings"]["basic_memory_agent"]
            basic = profile.agent_config.agent_settings.basic_memory_agent
            for field in ("use_mcpp", "mcp_enabled_servers", "llm_provider"):
                setattr(basic, field, base[field])
            self.assertIn("kuro-filesystem", basic.mcp_enabled_servers)
        self.desktop.default.persona = personas[fixture.K]
        self.override(patch.object(runtime, "resolve", lambda role: personas[role.conf_uid]))
        self.override(patch.object(author.LLMFactory, "create_llm", staticmethod(fixture.FACTORY)))
        self.trace = []
        original = personal_turn.PersonalTurn.call
        async def observe(turn, name, args, **kw):
            # Keep the real schema. Fail closed before any unrelated provider can be contacted.
            if name not in {*lab_workspace.WIRE, *personal_turn.RUN, "calculate"}:
                raise AssertionError("unrelated dispatch")
            event = dict(tool=name, actor=turn.step["actor"], job=turn.step["job"])
            self.trace.append(event)
            result = await original(turn, name, args, **kw)
            event.update({k:result[k] for k in ("outcome", "reason", "exit", "artifactCount", "replay") if k in result})
            if name == "implement_python" and result.get("sourceSha256"):
                event["sourceSha256"] = result["sourceSha256"]
            if result.get("artifacts"):
                first = result["artifacts"][0]
                event["verified"] = first.get("verified")
                if "text" in first:
                    event["readbackSha256"] = hashlib.sha256(first["text"].encode()).hexdigest()
            print(json.dumps(event), flush=True)
            return result
        self.override(patch.object(personal_turn.PersonalTurn, "call", observe))
        self.model = fixture.MODEL

    async def check_output(self, actor, key, expected):
        project, = lab_projects.context(self.db, actor)
        self.assertEqual(project["state"], "succeeded")
        run = project["published"]
        self.assertEqual(run["job"], key)
        artifact, = run["artifacts"]
        self.assertEqual(artifact["path"], "value.txt")
        target = run["folder"] + "/" + artifact["path"]
        sha = hashlib.sha256(expected.encode()).hexdigest()
        self.assertEqual(artifact["sha256"], sha)
        self.assertEqual((self.space / SPACE_ACTORS[actor] / target).read_bytes(), expected.encode())
        receipt = next(e for e in self.trace if e["job"] == key and e.get("readbackSha256") == sha)
        self.assertTrue(receipt["verified"])
        source = (self.space / SPACE_ACTORS[actor] / project["sourcePath"]).read_bytes()
        source_hash = hashlib.sha256(source).hexdigest()
        self.assertEqual(source_hash, receipt["sourceSha256"])
        code = source.decode()
        previous = "previous" in code and "value.txt" in code and bool(re.search(r"\.(read|read_text|read_bytes)\s*\(", code))
        print(json.dumps(dict(actor=actor, job=key, verified=sha, exit=project["exit"], value=expected,
                              sourceSha256=source_hash, previousRead=previous)), flush=True)
        if expected == "50":
            self.assertTrue(previous)
            self.assertNotEqual(source_hash, self.first_source)
            # Independent guest-only control. A hard-coded 50 or fallback cannot pass.
            entry = f"main_{source_hash[:16]}.py"
            payload = dict(command=f"python {entry}", files={
                entry: base64.b64encode(source).decode(),
                "previous/value.txt": base64.b64encode(b"41").decode(),
            })
            control = await lab_runner.sandbox(json.dumps(payload).encode())
            self.assertEqual(control["exit"], 0)
            self.assertEqual(base64.b64decode(control["files"]["value.txt"]), b"49")
            print(json.dumps(dict(actor=actor, controlPrevious=41, actual=49, sourceSha256=source_hash)))
        else:
            self.first_source = source_hash
        return target

    async def inference(self, actor):
        self.assertEqual(self.model, "ollama:qwen3.5:9b-q4_K_M")
        original = life_budget.Session.data
        phase = 1

        def task(session):
            objective = ("請實際建立一個新的 Python 小專案，計算 17 與 25 的和，把十進位整數寫到 out/value.txt。"
                         if phase == 1 else
                         "請實際續作上一期同一個 Python 專案，修改程式，必須從 previous/value.txt 讀取整數，加 8 後寫到 out/value.txt。")
            return dict(original(session), topic=objective +
                        "這是你選定的實作目標，請現在執行完整程式，不加換行。previous 是程式執行時的輸入。"
                        "核對發布後的讀回內容，已驗證即可結束，不必寫文章。")
        self.override(patch.object(life_budget.Session, "data", task))
        key = await self.enable(actor, self.model, True, thinking="off", tokens=500000)
        paths = []
        for phase in (1, 2):
            job = await self.settle(key, polls=18000)
            pick = job["steps"][0]["result"]
            self.assertEqual(pick["model"], self.model.removeprefix("ollama:"))
            tools = job["experience"]["actions"]
            print(actor, phase, [(t["tool"], t["outcome"]) for t in tools], flush=True)
            self.assertTrue(any(e["tool"] in personal_turn.RUN and e["ok"] and e["exit"] == 0 for e in tools))
            print(json.dumps(dict(actor=actor, model=pick["model"], thinking="off", phase=phase, tools=tools,
                                  usage=pick["usage"], outcome=job["outcome"])), flush=True)
            paths.append(await self.check_output(actor, key, "42" if phase == 1 else "50"))
            key = job["nextJob"]
            self.now = self.db.job(key)["due"]
        self.assertNotEqual(paths[0], paths[1])

    async def test_kuro(self):
        await self.inference(fixture.K)

    async def test_yuki(self):
        await self.inference(fixture.Y)

    async def test_paired_contract(self):
        import asyncio
        from unittest.mock import AsyncMock

        self.desk.worker.cancel()
        await asyncio.gather(self.desk.worker, return_exceptions=True)
        for actor, role in SPACE_ACTORS.items():
            key = await self.enable(actor, self.model, thinking="off", tokens=500000)
            step = self.db.claim(key, self.db.step(key, 0))
            def open_turn():
                turn = personal_turn.PersonalTurn.for_step(self.db, step, self.configs[actor], "", None, lab=True)
                self.addAsyncCleanup(turn.stack.aclose)
                return turn
            turn = open_turn()
            call = turn.call
            project = "uncertainty_checklist"
            args = dict(project=project, command="python main.py")
            missing = await call("run_project", args)
            self.assertEqual((missing["reason"], missing["outcome"]), ("project_not_found", "not_sent"))
            self.assertIn("hint", missing)
            path = f"Projects/{project}/main.py"
            source = f"from pathlib import Path\nPath('out/value.txt').write_text('{role}')"
            self.assertTrue((await call("save_personal_file", dict(path=path, text=source)))["ok"])
            conflict = await call("save_personal_file", dict(path=path, text="print(0)"))
            self.assertEqual(conflict["reason"], "personal_destination_exists")
            first = await call("run_project", args, ordinal=1)
            self.assertEqual(first.get("exit"), 0)
            self.assertTrue(first["artifacts"][0]["verified"])
            read = await call("read_personal_file", dict(path=first["outputs"] + "/value.txt"))
            self.assertEqual(read["result"], role)
            self.assertEqual(first["artifacts"][0]["sha256"], read["sha256"])
            call = open_turn().call
            self.assertTrue((await call("run_project", args, ordinal=1))["replay"])
            before = await call("read_personal_file", dict(path=path))
            self.assertEqual(before["result"], source)
            patch_args = dict(path=path, old=f"'{role}'", new="Path('previous/value.txt').read_text()+'2'",
                              expected_sha256=before["sha256"])
            self.assertTrue((await call("patch_text_file", patch_args))["ok"])
            second = await call("run_project", args, ordinal=2)
            self.assertEqual(second.get("exit"), 0)
            self.assertTrue(second["artifacts"][0]["verified"])
            read2 = await call("read_personal_file", dict(path=second["outputs"] + "/value.txt"))
            self.assertEqual(read2["result"], role+"2")
            self.assertNotEqual(second["outputs"], first["outputs"])
            print(json.dumps(dict(actor=actor, previous=True, original=read["sha256"], resumed=read2["sha256"])))
            for invalid in ("../other", "x/y", "C:/temp", ".."):
                bad = await call("implement_python", dict(project=invalid, source=source))
                self.assertEqual(bad["outcome"], "not_sent")
            for forbidden in ("../Yuki/file", "f"*32+"/old.md", second["outputs"]+"/value.txt"):
                self.assertFalse((await call("save_personal_file", dict(path=forbidden, text="x")))["ok"])
            failed = await call("implement_python", dict(project=project, source="raise SystemExit(7)"))
            self.assertEqual((failed["ok"], failed["outcome"], failed["exit"]), (False, "failed", 7))
            self.assertNotIn("outputs", failed)
            for source, reason in (("print(123)", "no_artifact"),
                                   ("""open('out/value.txt','w').write('{"a":1,"a":2}')""", "artifact_readback_failed")):
                trial = dict(project=project, source=source)
                result = await call("implement_python", trial)
                self.assertEqual((result["ok"], result["exit"], result["reason"]), (False, 0, reason))
                self.assertTrue(result["executionSucceeded"])
                if reason == "artifact_readback_failed":
                    self.assertTrue(result["artifacts"][0]["publicationVerified"])
                    self.assertFalse(result["artifacts"][0]["verified"])
                    self.assertEqual(lab_projects.context(self.db, actor)[0]["published"]["folder"], result["outputs"])
                again = await call("implement_python", trial, ordinal=3)
                self.assertEqual(again, dict(result, replay=True))
            image = bytes.fromhex("89504e470d0a1a0a00000000")
            mark = len(self.trace)
            binary = await call("implement_python", dict(project=project, source=
                                f"open('out/test.png','wb').write(bytes.fromhex('{image.hex()}'))"))
            self.assertTrue(binary["ok"] and binary["executionSucceeded"])
            item, = binary["artifacts"]
            self.assertEqual(item["previewKind"], "binary")
            self.assertTrue(item["publicationVerified"])
            self.assertEqual((item["bytes"], item["sha256"]), (len(image), hashlib.sha256(image).hexdigest()))
            self.assertEqual((self.space / role / item["actorRelativePath"]).read_bytes(), image)
            self.assertEqual(sum(t["tool"] == "read_personal_file" for t in self.trace[mark:]), 1)  # source only
            print(json.dumps(dict(actor=actor, binaryBytes=item["bytes"], sha256=item["sha256"],
                                  published=True, previewSkipped=True, exit=binary["exit"])))
            program = dict(project=project, source="open('out/value.txt','w').write('new')")
            version = await call("implement_python", program, ordinal=3)
            self.assertNotEqual(version["sourcePath"], failed["sourcePath"])
            self.assertTrue(version["artifacts"][0]["verified"])
            repeat = await open_turn().call("implement_python", program, ordinal=4)
            self.assertTrue(repeat["replay"])
            self.assertEqual(repeat["outputs"], version["outputs"])
            self.assertTrue(repeat["artifacts"][0]["verified"])
            with patch.object(lab_runner, "sandbox", AsyncMock(side_effect=asyncio.TimeoutError())) as runner:
                program["source"] += "\nprint(1)"
                for ordinal in (5, 5, 6):
                    unknown = await open_turn().call("implement_python", program, ordinal=ordinal)
                    self.assertEqual(unknown["outcome"], "result_unknown")
                runner.assert_awaited_once()
            ctx, = lab_projects.context(self.db, actor)
            self.assertEqual(ctx["state"], "result_unknown")
            self.assertEqual(ctx["published"]["folder"], version["outputs"])
            self.assertEqual(len(list((self.space / role / "Projects" / project / "Runs").iterdir())), 5)
            for i in range(70):
                operation = "personal:" + hashlib.sha256(f"{key}-{i}".encode()).hexdigest()
                self.db.reserve_personal(operation, experiment=dict(job=key, seq=0, actor=actor, project=project))
                self.db.finish_personal(operation, dict(ok=False, outcome="failed", reason="command_failed", exit=7))
            recent, = lab_projects.context(self.db, actor)
            self.assertEqual((recent["state"], recent["exit"]), ("failed", 7))
            self.assertEqual(recent["published"]["folder"], version["outputs"])
            print(json.dumps(dict(actor=actor, olderThan70=True, sameVersionReplay=True,
                                  unknownDispatches=runner.await_count, exit7=True, boundaries=True)))
