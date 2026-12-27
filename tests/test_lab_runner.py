"""Disposable lab spaces and recovery of experiments across host restarts."""
import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch
from uuid import uuid4
import tempfile

import test_local_lab as fixture
from kuro_launcher.agent_work_contract import SPACE_ACTORS
from open_llm_vtuber.agent_workspace import lab_runner, life, local_choices, personal_turn


class LabRunner(IsolatedAsyncioTestCase):
    def test_experiment_evidence_survives_duplicate(self):
        from open_llm_vtuber.agent_workspace import life_actions

        def evidence(first):
            duplicate = dict(tool="implement_python", ok=False, outcome="duplicate_stopped")
            pick = dict(purpose="experiment", reasoning=dict(tools=[dict(first, tool="implement_python"), duplicate]))
            return life_actions.evidence(pick, {}, [], "saved")

        item = evidence(dict(ok=True, exit=0, artifactCount=1))
        self.assertTrue(item["experiment"]["ok"])
        self.assertIn("發布 1", life_actions.reflection(item, "saved"))
        for reason in ("no_artifact", "artifact_readback_failed", "revision_conflict"):
            item = evidence(dict(ok=False, reason=reason, exit=0))
            self.assertFalse(item["experiment"]["ok"])
            self.assertEqual(item["skipped"], "purpose_unconfirmed")
            self.assertNotIn("實驗正常結束", life_actions.reflection(item, "saved"))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, KURO_AGENT_SPACES_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.receipts = {}
        for actor, name in SPACE_ACTORS.items():
            folder = self.root / name
            (folder / "Projects" / "製作").mkdir(parents=True)
            (folder / ".actor-id").write_text(actor, encoding="utf8")
            (folder / "Projects" / "製作" / "input.txt").write_text(actor, encoding="utf8")

    def turn(self, actor, lab=True):
        basic = NS(use_mcpp=True, mcp_enabled_servers=["kuro-filesystem"])
        profile = NS(character_config=NS(conf_uid=actor, agent_config=NS(
            agent_settings=NS(basic_memory_agent=basic))))
        journal = NS(receipt=lambda key: dict(found=key.startswith("life:") or key in self.receipts,
                                              receipt=self.receipts.get(key)),
                     step=lambda *args: dict(state="running", attempt="t"),
                     reserve_personal=lambda key, *, experiment=None: self.receipts.update({key: dict(ok=False)}),
                     finish_personal=self.receipts.__setitem__)
        step = dict(actor=actor, job="fixture", seq=1, attempt="t")
        return personal_turn.PersonalTurn.for_step(journal, step, profile, "", None, lab=lab)

    async def test_lab_boundary(self):
        for actor in SPACE_ACTORS:
            self.assertNotIn("run_project", self.turn(actor, False).names)
            turn = self.turn(actor)
            self.assertIn("run_project", turn.names)
            for path in ["..", "../Yuki", "C:/temp", "a/b", "a\\b"]:
                result = await turn.call("run_project", dict(project=path, command="true"))
                self.assertFalse(result["ok"])
            with self.assertRaises(ValueError):
                lab_runner.publish(self.root, {"../escape": "YQ=="})

    @skipUnless(os.getenv("KURO_LAB_RUN_TEST") == "1", "local Docker image required")
    async def test_both_actors_and_resume(self):
        for actor, role in SPACE_ACTORS.items():
            turn = self.turn(actor)
            args = dict(project="製作", command=(
                "set -e\n"
                "test ! -e /var/run/docker.sock && test ! -e /mnt/c || exit 90\n"
                "test $(id -u) != 0\n"
                "test $(ls /sys/class/net) = lo\n"
                "python -c 'import pathlib;print(pathlib.Path(\"input.txt\").read_text())'\n"
                "node -e 'require(\"fs\").writeFileSync(\"out/data.bin\",Buffer.from([0,255]))'"))
            first = await turn.call("run_project", args)
            self.assertTrue(first["ok"], first)
            artifact, = first["artifacts"]
            self.assertTrue(artifact["publicationVerified"])
            self.assertEqual((artifact["previewKind"], artifact["bytes"]), ("binary", 2))
            self.assertNotIn("text", artifact)
            self.assertEqual(first["result"].strip(), actor)
            self.assertEqual((self.root / role / first["outputs"] / "data.bin").read_bytes(), b"\0\xff")
            self.assertTrue((await self.turn(actor).call("run_project", args))["replay"])
            resumed = await self.turn(actor).call("run_project", dict(project="製作",
                command="python -c 'print(open(\"previous/data.bin\",\"rb\").read().hex())'"))
            self.assertEqual(resumed.get("result","").strip(), "00ff", resumed)
            (self.root / role / "Projects" / "製作" / "input.txt").write_text("edited", encoding="utf8")
            retest = await turn.call("run_project", args, ordinal=2)
            self.assertEqual(retest["result"].strip(), "edited")
            self.assertNotEqual(first["outputs"], retest["outputs"])
            failed = await turn.call("run_project", dict(project="製作", command="echo fail >&2; exit 7"))
            self.assertEqual(failed["exit"], 7)
            self.assertFalse(failed["ok"])
            self.assertTrue(turn.private_seen)


class ExperimentRecovery(IsolatedAsyncioTestCase):
    for method in ("asyncSetUp", "override", "persona", "model", "paper", "start", "stop", "settle",
                   "pick", "create", "enable_personal", "cmd", "enable"):
        locals()[method] = getattr(fixture.LocalLab, method)

    @skipUnless(os.getenv("KURO_LAB_RUN_TEST") == "1", "local Docker image required")
    async def test_duplicate_read_and_incomplete_runs_allow_correction(self):
        actor = fixture.K
        rows = [dict(id=fixture.MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        (self.space / SPACE_ACTORS[actor] / "idea.txt").write_text("demo")
        requests = [{"read_personal_file": {"path": "idea.txt"}}] * 2
        requests.extend({"implement_python": dict(project="demo", source=source)} for source in (
            "print('ok')", """open('out/value.txt','w').write('{"a":1,"a":2}')""",
            "open('out/value.txt','w').write('ok')"))
        def respond(data, receipts, system):
            if len(receipts) < len(requests):
                return {"output": requests[len(receipts)]}
            self.assertTrue(receipts[-1]["artifacts"][0]["verified"])
            return self.decisions[actor]

        registry = personal_turn.ServerRegistry
        self.enable_personal(respond)
        self.override(patch.object(personal_turn, "ServerRegistry", registry))
        self.pick(actor, "rest")
        key = await self.enable(actor, fixture.MODEL, True)
        job = await self.settle(key, polls=4000)
        actions = job["experience"]["actions"]
        self.assertEqual([t["outcome"] for t in actions], [
            "succeeded", "duplicate_stopped", "failed", "failed", "succeeded"])
        self.assertEqual([t["reason"] for t in actions[2:4]], ["no_artifact", "artifact_readback_failed"])
        self.assertEqual(job["experience"]["experiment"]["exit"], 0)

    async def interrupted(self, point, *, disable=False):
        actor = fixture.K
        rows = [dict(id=fixture.MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        project = self.space / SPACE_ACTORS[actor] / "Projects" / "demo"
        project.mkdir(parents=True)
        experiment = {"run_project": {"project": "demo", "command": "echo 42 >> out/value"}}
        readings = []
        restarted = False

        def respond(data, receipts, system):
            if "decision" in data:
                return dict(text="研究紀錄", takeaway="待查", speech="")
            if not receipts:
                return {"output": {"calculate": {"expression": "6*7"}}}
            if not restarted:
                return {"output": experiment}
            readings.append(receipts)
            if not disable and len(readings) == 1:
                return {"output": {"calculate": {"expression": "7*6"}}}
            if not disable and len(readings) == 2:
                # An intervening read must not give the exact same run a fresh identity.
                return {"output": experiment}
            return self.decisions[actor]

        registry = personal_turn.ServerRegistry
        self.enable_personal(respond)
        self.override(patch.object(personal_turn, "ServerRegistry", registry))
        self.pick(actor, "new", title="計算", query="ocean circulation")
        real = os.getenv("KURO_LAB_RUN_TEST") == "1" and point == "finished"
        run = AsyncMock(wraps=lab_runner.execute) if real else AsyncMock(return_value=dict(ok=True, exit=0))
        self.override(patch.object(lab_runner, "execute", run))
        method = "reserve_personal" if point == "before" else "finish_personal"
        original = getattr(self.db, method)

        def interrupt(*args, **kwargs):
            if point == "finished":
                original(*args, **kwargs)
            raise RuntimeError("interrupted")

        with patch.object(self.db, method, interrupt):
            key = await self.enable(actor, fixture.MODEL, True)
            job = await self.settle(key, "blocked")
        self.assertEqual(job["steps"][0]["state"], "unknown")
        checkpoint = "round:" + key + ":0"
        pending = life.load(self.db, checkpoint)
        self.assertEqual(pending["pendingExperiment"], experiment)
        self.assertEqual(len(pending["events"]), 1)
        self.assertEqual(len(pending["usages"]), 2)
        await self.stop()
        restarted = True
        if disable:
            self.configs[actor].character_config.agent_config.agent_settings.basic_memory_agent.use_mcpp = False
        await self.start()
        with self.assertRaisesRegex(ValueError, "model_result_unknown"):
            await self.desk.execute_authorized(None, dict(action="resume", operation=uuid4().hex, job=key))
        await self.desk.execute_authorized(None, dict(action="resume", operation=uuid4().hex, job=key, retryUnknown=True))
        result = (await self.settle(key))["steps"][0]["result"]
        self.assertEqual(run.await_count, 0 if disable else 1)
        self.assertEqual(len(readings[0]), 2)
        receipt = readings[0][-1]
        self.assertEqual(bool(receipt.get("replay")), point != "before")
        self.assertEqual(receipt["ok"], not disable and point != "reserved")
        if disable:
            self.assertEqual(receipt["reason"], "tool_unavailable")
        else:
            self.assertEqual(readings[-1][-1]["reason"], "no_progress_finish_task")
        if point == "reserved":
            self.assertEqual(receipt["reason"], "personal_result_unknown")
        if real:
            self.assertEqual([p.read_bytes() for p in project.glob("Runs/*/value")], [b"42\n"])
        self.assertTrue(result["privateContext"])
        self.assertEqual(result["publicQuery"], "")
        self.assertFalse(self.public)
        # One selection per tool, then one decision and one draft. Recovery adds no model call.
        self.assertEqual(len(self.calls), 4 if disable else 6)
        self.assertEqual(result["usage"]["input_tokens"], (len(self.calls) - 1) * 3)
        self.assertEqual((await self.cmd("life"))["usage"]["tokens"], len(self.calls) * 5)
        self.assertIsNone(life.load(self.db, checkpoint))
        self.assertNotIn(experiment["run_project"]["command"], str(self.db.detail(key)))

    async def test_only_dispatch_if_not_yet_reserved(self):
        await self.interrupted("before")

    async def test_replay_unknown_after_dispatch(self):
        await self.interrupted("reserved")

    async def test_replay_finished_before_turn_checkpoint(self):
        await self.interrupted("finished")

    async def test_disabled_tools_on_resume_keep_context_private(self):
        await self.interrupted("before", disable=True)
