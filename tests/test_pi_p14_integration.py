"""KURO-PI-1227 P14. Use ProjectTestTemp and the sibling private Gateway."""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import uvicorn

import calendar_fixture
import test_lululab_runtime as fixture
import test_web_work as work
from kuro_launcher import tool_review
from open_llm_vtuber.agent_workspace import local_choices

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT.parent / "lululab-site/gateway/desktop.mjs"


class ProductIntegration(unittest.IsolatedAsyncioTestCase):
    context = fixture.WorkspaceTest.context
    api = fixture.WorkspaceTest.api
    finish = fixture.WorkspaceTest.finish
    managed_models = fixture.WorkspaceTest.managed_models

    async def asyncSetUp(self):
        run = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
        self.assertTrue(run.is_relative_to(ROOT / "temp"))
        self.assertEqual(Path(os.environ["TEMP"]).resolve(), run)
        self.assertTrue(GATEWAY.is_file())
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node)
        guard = patch.dict(os.environ, {
            "KURO_MEMORY_ENCODER_DIR": "", "KURO_MEMORY_RERANKER_DIR": "",
            "KURO_AGENT_SPACES_ROOT": str(run / "p14-spaces"),
            "KURO_VERIFY_RETRIEVAL": "",
        })
        guard.start()
        self.addCleanup(guard.stop)
        # Do not probe any installed model server, even on the fallback path.
        catalog = patch.object(local_choices, "catalog", AsyncMock(return_value=[]))
        catalog.start()
        self.addCleanup(catalog.stop)
        await work.WebWorkspaceTests.asyncSetUp(self)
        self.assertTrue(self.root.resolve().is_relative_to(run))
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(
            self.app, lifespan="off", log_config=None, access_log=False))
        self.worker = asyncio.create_task(self.server.serve(sockets=[self.listener]))
        self.addAsyncCleanup(self.shutdown)
        for _ in range(500):
            if self.server.started:
                return
            await asyncio.sleep(.01)
        self.fail("Isolated owner did not start")

    async def shutdown(self):
        self.server.should_exit = True
        await asyncio.wait_for(self.worker, 10)

    async def web(self, op, args, request=None, *, lose_reply=False, error=None):
        # Use the actual Node validator + credential reader. Never forward the
        # default URL. LOCALAPPDATA contains only this fixture's runtime token.
        script = """
            const {desktop} = await import(process.argv[1]);
            const input = JSON.parse(process.argv[3]);
            const lose = process.argv[4] === "lose";
            const expectedError = process.argv[5];
            let attempts = 0, ownerError;
            const call = async (_, opts) => {
              attempts++;
              const response = await fetch(
                'http://127.0.0.1:' + process.argv[2] + '/launcher/workspace', opts);
              if (!response.ok) ownerError = (await response.clone().json()).error;
              if (lose && response.ok) {
                await response.arrayBuffer();
                throw Error("lost synthetic response");
              }
              return response;
            };
            try {
              process.stdout.write(JSON.stringify(await desktop(input, call)));
            } catch (e) {
              if (lose && e.message === "UNKNOWN" && !ownerError)
                process.stdout.write(JSON.stringify({unknown:true, attempts}));
              else if (expectedError && e.message === expectedError && ownerError === expectedError)
                process.stdout.write(JSON.stringify({error:ownerError, attempts}));
              else throw e;
            }
        """
        body = dict(op="ai." + op, args=args)
        if request:
            body.update(id=request, confirm=True)
        env = {k: os.environ[k] for k in ("SystemRoot", "PATH", "TEMP", "TMP", "TMPDIR",
                                         "PROJECT_TEST_TEMP") if k in os.environ}
        env.update(SystemDrive="C:", ProgramData=r"C:\ProgramData", LOCALAPPDATA=str(self.root))
        proc = await asyncio.to_thread(
            subprocess.run, [self.node, "--input-type=module", "-e", script, GATEWAY.as_uri(),
                             str(self.port), json.dumps(body), "lose" if lose_reply else "keep", error or ""],
            capture_output=True, env=env, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        result = json.loads(proc.stdout)
        if error:
            self.assertEqual(result, {"error": error, "attempts": 1})
        return result

    async def classify_receipt(self, request, actor="kuro", **options):
        # Read-only envelope. The original UUID is inside payload, never a new write ID.
        return await self.web("archiveRead", work.args(
            "classifyReceipt", actor, request=request), **options)

    async def qt_work(self, **command):
        rid = uuid4().hex
        with patch.object(tool_review, "_signer", None), patch.dict(os.environ, {
            tool_review.VERIFY_ENV: tool_review.launcher_verifier()
        }):
            await self.work.command(self.qt, "qt", dict(
                request_id=rid, command=command, signature=tool_review.sign_workspace("qt", rid, command)))
        reply = self.qt.events[-1]
        self.assertEqual((reply["type"], reply["request_id"]), ("agent-work-result", rid))
        return reply["result"]

    async def test_recurring_research_keeps_one_successor_across_consumers(self):
        start = int(time.time()) + 3600
        request = fixture.uid()
        args = work.args("create", mode="research", actors=["kuro", "yuki"],
                         startAt=start, repeatDays=2, topic="synthetic P14", source="auto")
        job = (await self.web("workWrite", args, request))["job"]
        original = (await self.qt_work(action="detail", job=job))["job"]
        self.assertEqual(original["actors"], ["kuro", "yuki"])
        self.assertEqual(original["due"], start * 1000)
        self.journal.complete(self.journal.job(job), [], quiet=True)
        successor = (await self.qt_work(action="detail", job=job))["job"]["nextJob"]
        self.assertNotEqual(successor, job)
        self.assertEqual((await self.web("workWrite", args, request))["job"], job)
        operation = uuid4().hex
        await self.qt_work(action="pause", job=successor, operation=operation)
        ticket = await self.web("workRead", work.args("receipt", operation=operation))
        self.assertEqual((ticket["receipt"]["job"], ticket["receipt"]["state"]), (successor, "paused"))
        with closing(fixture.Journal(self.journal.path)) as reopened:
            self.assertEqual(reopened.job(job)["nextJob"], successor)
            row = reopened.job(successor)
            self.assertEqual((row["state"], row["series"], row["due"]),
                             ("paused", job, (start + 2 * 86400) * 1000))
            self.assertEqual({j["id"] for j in reopened.overview()["jobs"]}, {job, successor})

    async def test_web_override_reopen_qt_continue_web_reconcile(self):
        _, default, selected = self.managed_models().models
        old = self.kuro.history_uid
        actor = dict(actor="kuro")
        request = fixture.uid()
        body = dict(actor, message="p14 cross-device", turn=dict(model=selected, thinking="max"))
        first = await self.finish(await self.web("send", body, request))
        self.assertEqual(first["settings"]["model"], selected)
        target = dict(actor, history=first["history"])
        before = await self.web("get", target)
        self.assertEqual(len(before["timeline"]), 2)
        tail = await self.web("get", dict(target, page=2))
        self.assertEqual(tail["timeline"], before["timeline"])
        self.assertEqual(self.kuro.history_uid, old)

        # Reconstruct the owner from durable receipts; no retransmission to recover.
        await self.g.close()
        self.g = self.desktop.gateway = fixture.Gateway.open(self.desktop, self.journal)
        ticket = await self.web("receipt", dict(actor, request=request))
        self.assertEqual((ticket["turn"], ticket["history"], ticket["state"]),
                         (first["turn"], target["history"], "finished"))
        self.assertEqual(ticket["settings"]["model"], selected)
        self.assertEqual(len(self.calls), 1)
        scope = dict(client_uid="qt", conf_uid="kuro", context_id=self.kuro.qt_history_context_id)
        await self.host._route_message(self.qt, "qt", dict(
            scope, type="fetch-and-set-history", request_id=fixture.uid(), expected_history_uid=old,
            history_uid=target["history"], projection="timeline"))
        self.assertEqual(self.kuro.history_uid, target["history"])
        second = fixture.uid()
        native = dict(scope, type="text-input", history_uid=target["history"],
                      request_id=second, text="p14 resume")
        await self.host._route_message(self.qt, "qt", native)
        await self.finish(dict(actor, id=second))
        await self.host._route_message(self.qt, "qt", native)
        after = await self.web("get", target)
        self.assertEqual([r["request"] for r in after["timeline"]], [request]*2 + [second]*2)
        self.assertEqual(after["timeline"][:2], before["timeline"])
        self.assertEqual(len({r["message_id"] for r in after["timeline"]}), 4)
        self.assertEqual([(r["source"], r["settings"]["model"]) for r in after["receipts"]],
                         [("qt", default), ("web", selected)])
        # A page can split the two messages of a turn. The stable identities
        # must still lead back to the original request and actual settings.
        page = await self.web("get", dict(target, page=3))
        older = await self.web("get", dict(target, page=3, before=page["before"],
                                           revision=page["revision"]))
        self.assertEqual(older["timeline"] + page["timeline"], after["timeline"])
        self.assertIn((request, first["turn"], selected), [
            (r["request"], r["turn"], r["settings"]["model"]) for r in older["receipts"]])
        self.assertEqual([r["request"] for r in page["timeline"]], [request, second, second])
        self.assertEqual(len(self.calls), 2)
        self.assertIn(first["text"], str(self.calls[-1][2]))
        await self.api("get", dict(target, actor="yuki"), status=400)

    async def test_node_paged_history_keeps_anchors_across_append(self):
        history = self.kuro.history_uid
        point = dict(actor="kuro", history=history)
        for i in range(5):
            fixture.chat_history_manager.store_message("kuro", history, "human", f"p14 sample {i}")
        full = await self.web("get", point)
        page = await self.web("get", dict(point, page=2))
        self.assertEqual(page["timeline"], full["timeline"][-2:])
        poll = dict(point, revision=page["revision"])
        idle = await self.web("get", poll)
        self.assertEqual((idle["mode"], idle["timeline"]), ("unchanged", []))
        older = await self.web("get", dict(poll, page=2, before=page["before"]))
        self.assertEqual(older["timeline"], full["timeline"][1:3])
        fixture.chat_history_manager.store_message("kuro", history, "ai", "p14 racing append")
        raced = await self.web("get", dict(poll, before=older["before"]))
        self.assertEqual(raced["mode"], "append")
        retry = await self.web("get", dict(point, before=older["before"], revision=raced["revision"]))
        self.assertEqual((retry["mode"], retry["before"]), ("prepend", None))
        self.assertEqual(retry["timeline"] + older["timeline"] + page["timeline"], full["timeline"])
        self.assertEqual(full["timeline"] + raced["timeline"], (await self.web("get", point))["timeline"])

    async def test_lost_archive_reply_reconcile_by_id_without_replay(self):
        owner = fixture.chat_history_manager
        uid = owner.create_new_history("kuro", origin="acceptance")
        self.g.store.bind("kuro", uid, "synthetic-project")
        point = dict(actor="kuro", history=uid)
        op = fixture.uid()
        args = work.args("classifyHistory", **{"history": uid, "from": "acceptance",
                                               "to": "archived", "confirmed": True})
        lost = await self.web("archiveWrite", args, op, lose_reply=True)
        self.assertEqual(lost, {"unknown": True, "attempts": 1})
        await self.g.close()
        self.g = self.desktop.gateway = fixture.Gateway.open(self.desktop, self.journal)
        expected = dict(ok=True, actor="kuro", request=op, history=uid, previous="acceptance",
                        category="archived", project="synthetic-project", state="done")
        self.assertEqual(await self.classify_receipt(op), expected)
        await self.classify_receipt(op, "yuki", error="UNKNOWN")
        await self.classify_receipt(fixture.uid(), error="UNKNOWN")
        view = await self.web("get", dict(point, page=1))
        self.assertEqual((view["category"], view["project"]), ("archived", "synthetic-project"))
        for actor, category, should_list in (("kuro", "normal", False), ("yuki", "archived", False),
                                             ("kuro", "archived", True)):
            listing = await self.web("history", dict(actor=actor, category=category))
            self.assertEqual(uid in [item["id"] for item in listing["histories"]], should_list)
        args["payload"].update({"from": "archived", "to": "normal"})
        restore_id = fixture.uid()
        restored = await self.web("archiveWrite", args, restore_id)
        self.assertEqual((restored["category"], restored["project"]), ("normal", "synthetic-project"))
        self.assertEqual(await self.classify_receipt(restore_id),
                         dict(expected, request=restore_id, previous="archived", category="normal"))
        # A later successful write must not change the first receipt.
        self.assertEqual(await self.classify_receipt(op), expected)
        self.assertEqual(owner.get_metadata("kuro", uid)["history_origin"], "acceptance")
        turn = uuid4().hex
        owner.store_message("kuro", uid, "human", "P14 fixture", turn_id=turn, capture_live_source=True)
        owner.store_message("kuro", uid, "ai", "P14 fixture", turn_id=turn,
                            completion="complete", formation_rule="allow")
        self.assertTrue(all(m["memory_excluded"] for m in owner.get_history("kuro", uid)))
        self.assertIsNone(owner.read_memory_source(self.root, "kuro", uid, turn))

    async def test_classification_receipts_reject_other_actions_and_operations(self):
        folder = fixture.uid()
        await self.web("archiveWrite", work.args("create", name="p14 archive", revision=0), folder)
        await self.classify_receipt(folder, error="UNKNOWN")
        job = fixture.uid()
        await self.web("workWrite", work.args("create", mode="research", actors=["kuro"],
                       startAt=int(time.time()) + 3600, topic="p14 research", source="auto"), job)
        await self.classify_receipt(job, error="UNKNOWN")
        op = fixture.uid()
        wrong = work.args("classifyHistory", **{"history": self.kuro.history_uid, "from": "archived",
                                               "to": "normal", "confirmed": True})
        await self.web("archiveWrite", wrong, op, error="CONFLICT")
        self.assertEqual(await self.classify_receipt(op),
                         dict(ok=True, actor="kuro", request=op, state="rejected", error="CONFLICT"))

    async def test_pending_and_unknown_are_not_inferred_from_current_category(self):
        op = fixture.uid()
        uid = self.kuro.history_uid
        args = work.args("classifyHistory", **{"history": uid, "from": "normal",
                                              "to": "archived", "confirmed": True})
        changed, release = asyncio.Event(), asyncio.Event()

        async def interrupted(event):
            self.assertEqual(event["request"], op)
            changed.set()
            await asyncio.wait_for(release.wait(), 12)
            raise RuntimeError("synthetic interruption after classification")

        with patch.object(self.g, "changed", side_effect=interrupted) as notify:
            task = asyncio.create_task(self.web("archiveWrite", args, op, error="UNKNOWN"))
            try:
                await asyncio.wait_for(changed.wait(), 8)
                self.assertEqual(await self.classify_receipt(op),
                                 dict(ok=True, actor="kuro", request=op, state="pending"))
            finally:
                release.set()
                await task
            notify.assert_awaited_once()
        await self.g.close()
        self.g = self.desktop.gateway = fixture.Gateway.open(self.desktop, self.journal)
        self.assertEqual(await self.classify_receipt(op),
                         dict(ok=True, actor="kuro", request=op, state="unknown"))
        current = await self.web("get", dict(actor="kuro", history=uid, page=1))
        self.assertEqual(current["category"], "archived")

    async def test_connected_roles_do_not_hide_expired_or_wrong_core(self):
        class Calendar(calendar_fixture.Fixture, unittest.TestCase):
            pass

        core = Calendar()
        self.addCleanup(core.doCleanups)
        core.setUp()
        core.connect()
        self.stack.enter_context(patch.dict(os.environ, KURO_CORE_URL=core.url,
                                           KURO_CORE_TOKEN="s" * 40, KURO_CORE_INSTANCE="test"))
        args = work.args("view", start="2026-12-09", end="2026-12-15", timezone="UTC")
        ok = (await self.web("calendarRead", args))["calendar"]
        self.assertEqual(ok["status"], "synced")
        core.invalid = core.expire = True
        self.assertEqual(core.cmd(action="sync")["status"], "authorization_expired")
        stale = await self.web("calendarRead", args)
        self.assertEqual(stale["calendar"]["status"], "authorization_expired")
        self.assertEqual(stale["calendar"]["lastSync"], ok["lastSync"])
        self.assertTrue(stale["calendar"]["stale"])
        self.assertNotIn("primary-test", json.dumps(stale))
        self.assertEqual(core.api(route="agenda")["coverage"], "incomplete")
        with patch.dict(os.environ, KURO_CORE_INSTANCE="different-boot"):
            self.assertEqual(await self.web("calendarRead", args),
                             {"ok": False, "code": "core_identity_mismatch"})
            self.assertEqual({r["id"] for r in (await self.web("roles", {}))["roles"]}, {"kuro", "yuki"})
        self.assertFalse(core.writes)
