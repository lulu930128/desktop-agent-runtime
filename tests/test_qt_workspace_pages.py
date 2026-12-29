"""Synthetic Qt history transfer measurements on the real isolated ASGI gateway."""
from time import perf_counter
from unittest import IsolatedAsyncioTestCase
from uuid import UUID

import test_pi_history as fixture
from kuro_launcher.qt_web_protocol import Rejected
from kuro_launcher.qt_workspace import validate_workspace


class QtTransfer(IsolatedAsyncioTestCase):
    asyncSetUp = fixture.HistoryTests.asyncSetUp
    context = fixture.HistoryTests.context

    async def probe(self, op="get", **args):
        cmd = dict(op=op, args=dict(actor="kuro", history=self.uid, **args))
        self.assertFalse(validate_workspace(cmd))
        started = perf_counter()
        r = await self.http.post("/launcher/workspace", json=dict(cmd, op="ai." + op),
                                 headers={**self.headers, "x-kuro-source": "qt"})
        self.assertEqual(r.status_code, 200)
        self.cost.append((len(r.content), round((perf_counter()-started)*1000, 2)))
        return r.json()

    def seed(self, count):
        data = [dict(role="metadata", title="fixture")]
        for i in range(count):
            key = UUID(int=i+1)
            for role in ("human", "ai"):
                data.append(dict(role=role, message_id=f"{role}-{i}", turn_id=key.hex,
                                 content=f"{i} " + "字"*1900, timestamp="2026-01-01T00:00:00Z"))
            self.g.store.claim(str(key), "fixture", "ai.send", "kuro", self.uid)
            self.last = dict(id=str(key), request=str(key), turn=key.hex, actor="kuro",
                             history=self.uid, source="qt", progress="finished", state="finished",
                             tools=[dict(name="example::search", result=str(i), state="completed")])
            self.g.store.save(str(key), self.last)
        fixture.owner._write_history(self.path, data)

    async def measure(self, paged):
        count = 0
        for size in (1, 100, 1000):
            # Keep the turn IDs and content identical across pre/post measurements.
            self.g.store.db.execute("DELETE FROM requests WHERE op='ai.send'")
            with self.g.store.db:
                self.g.store.db.execute("BEGIN")
                self.seed(size)
            self.cost = []
            await self.g.conversation("kuro", self.uid, dict(page=1))  # warm owner index
            live = dict(self.last, state="pending", progress="generating")
            self.g.active["kuro"] = (None, live, "qt")
            try:
                first = await self.probe(**(dict(page=60) if paged else {}))
                for _ in range(3):
                    if paged:
                        item = await self.probe("receipt", request=live["request"])
                        self.assertEqual(item["state"], "pending")
                    else:
                        await self.probe()
            finally:
                self.g.active.pop("kuro")
            if paged:
                terminal = await self.probe("receipt", request=live["request"])
                self.assertEqual(terminal["state"], "finished")
                self.assertNotIn("text", terminal)
            rev = dict(page=60, revision=first["revision"]) if paged else {}
            done = await self.probe(**rev)
            count += len(self.cost)
            print("QT-PAGE", paged, size, len(self.cost), self.cost,
                  sum(n for n, _ in self.cost), round(sum(ms for _, ms in self.cost), 2), flush=True)
            if paged:
                self.assertEqual(done["receipts"][0]["state"], "finished")
                self.assertEqual(done["mode"], "append")
                self.assertEqual((await self.probe(page=60, revision=done["revision"]))["mode"], "unchanged")
                timeline = first["timeline"]
                by_turn = {r["turn"]: r for r in first["receipts"]}
                before = first["before"]
                while before:
                    old = await self.probe(page=60, revision=done["revision"], before=before)
                    self.assertEqual(old["mode"], "prepend")
                    timeline = old["timeline"] + timeline
                    by_turn.update((r["turn"], r) for r in old["receipts"])
                    before = old["before"]
                self.assertEqual([r["message_id"] for r in timeline],
                                 [f"{role}-{i}" for i in range(size) for role in ("human", "ai")])
                self.assertEqual([by_turn[r["turn"]]["tools"][0]["result"] for r in timeline[1::2]],
                                 [str(i) for i in range(size)])
                self.assertLess(max(row[0] for row in self.cost), 10*1024*1024)
                old = self.cost[7:]
                print("QT-OLDER", size, len(old), sum(n for n, _ in old), round(sum(ms for _, ms in old), 2),
                      "unchanged", self.cost[6], flush=True)
            else:
                self.assertEqual(len(first["timeline"]), size*2)
                if size == 1000:
                    self.assertGreater(self.cost[0][0], 10*1024*1024)
        self.assertEqual(count, 18 if paged else 15)

    async def test_scope_and_page_bounds(self):
        self.seed(1)
        args = dict(actor="kuro", history="other", request=self.last["request"])
        with self.assertRaisesRegex(fixture.WorkError, "UNKNOWN"):
            await self.g.call(dict(op="ai.receipt", args=args), local=True)
        args.update(actor="yuki", history=self.uid)
        with self.assertRaisesRegex(fixture.WorkError, "UNKNOWN"):
            await self.g.call(dict(op="ai.receipt", args=args), local=True)
        for invalid in [dict(page=False), dict(page=121), dict(page=0), dict(revision=0),
                        dict(before=1), dict(before=-1, revision="r"), dict(revision="r"*257)]:
            with self.assertRaises(Rejected):
                validate_workspace(dict(op="get", args=invalid))

    async def test_qt_socket_transfer_limit_and_continuation(self):
        import asyncio
        import socket
        from types import SimpleNamespace

        import uvicorn
        from kuro_launcher.qt_workspace import workspace_call

        with self.g.store.db:
            self.g.store.db.execute("BEGIN")
            self.seed(1000)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            controller = SimpleNamespace(cfg=SimpleNamespace(llm_port=listener.getsockname()[1]))
            server = uvicorn.Server(uvicorn.Config(self.app, log_config=None, lifespan="off", access_log=False))
            task = asyncio.create_task(server.serve(sockets=[listener]))

            async def read(op="get", **options):
                command = dict(op=op, args=dict(actor="kuro", history=self.uid, **options))
                validate_workspace(command)
                return await asyncio.to_thread(workspace_call, controller, command)

            try:
                for _ in range(200):
                    if server.started:
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(server.started)
                self.assertEqual((await read())["error"], "WORKSPACE_RESPONSE_TOO_LARGE")
                page = (await read(page=60))["data"]
                self.assertEqual(page["total"], 2000)
                previous = (await read(page=60, revision=page["revision"], before=page["before"]))["data"]
                self.assertEqual(previous["mode"], "prepend")
                self.assertEqual(previous["timeline"][-1]["message_id"], "ai-969")
                self.assertEqual(page["timeline"][0]["message_id"], "human-970")
                receipt = (await read("receipt", request=self.last["request"]))["data"]
                self.assertEqual(receipt["state"], "finished")
                self.assertFalse(self.calls)
            finally:
                server.should_exit = True
                await task

    async def test_legacy_transfer(self):
        await self.measure(False)

    async def test_paged_transfer(self):
        await self.measure(True)
