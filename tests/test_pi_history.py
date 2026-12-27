"""KURO-PI-1227. Only synthetic transcripts under the test fixture's temp root."""
import asyncio
import json
from pathlib import Path
from time import perf_counter
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

import test_lululab_runtime as fixture
from open_llm_vtuber import chat_history_manager as owner, conversation_history_index as index
from open_llm_vtuber.agent_workspace.records import WorkError


class HistoryTests(IsolatedAsyncioTestCase):
    context = fixture.WorkspaceTest.context
    api = fixture.WorkspaceTest.api

    async def asyncSetUp(self):
        await fixture.WorkspaceTest.asyncSetUp(self)
        worker = self.desktop.workspace.worker
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self.stack.enter_context(patch.object(index, "local_encoder", return_value=None))
        self.uid = self.kuro.history_uid
        self.path = Path(owner._get_safe_history_path("kuro", self.uid))

    async def get(self, **options):
        return await self.api("get", dict(actor="kuro", history=self.uid, **options))

    async def test_pages(self):
        for i in range(5):
            owner.store_message("kuro", self.uid, "human", str(i))
        full = await self.get()
        page = await self.get(page=2)
        self.assertEqual(page["timeline"], full["timeline"][-2:])
        self.assertEqual(page["mode"], "replace")
        rev = page["revision"]
        self.assertEqual((await self.get(revision=rev))["mode"], "unchanged")
        old = await self.get(page=2, revision=rev, before=page["before"])
        first = await self.get(page=2, revision=rev, before=old["before"])
        self.assertEqual(first["timeline"] + old["timeline"] + page["timeline"], full["timeline"])
        self.assertIsNone(first["before"])
        owner.store_message("kuro", self.uid, "ai", "new")
        delta = await self.get(revision=rev)
        self.assertEqual((delta["mode"], len(delta["timeline"])), ("append", 1))
        self.assertEqual((await self.get(revision=rev, before=old["before"]))["mode"], "append")

    async def test_classification(self):
        self.g.store.bind("kuro", self.uid, "bound")
        args = dict(actor="kuro", action="classifyHistory",
                    payload={"history": self.uid, "from": "normal", "to": "archived", "confirmed": True})
        key = str(uuid4())
        result = await self.api("archiveWrite", args, request=key)
        self.assertEqual(result, await self.api("archiveWrite", args, request=key))
        self.assertFalse((await self.api("history", dict(actor="kuro")))["histories"])
        self.assertFalse(owner.get_resume_history_uid("kuro"))
        self.assertEqual((await self.api("history", dict(actor="kuro", category="archived")))["histories"][0]["project"], "bound")
        args["payload"].update({"from": "archived", "to": "normal"})
        await self.api("archiveWrite", args, write=True)
        self.assertEqual(owner.get_resume_history_uid("kuro"), self.uid)
        # A read of the first request must not infer the second write's result.
        lookup = dict(actor="kuro", action="classifyReceipt", payload=dict(request=key))
        with patch.object(owner, "classify_history", side_effect=AssertionError("replayed write")):
            self.assertEqual(await self.api("archiveRead", lookup),
                             dict(result, request=key, state="done"))
        for wrong in (dict(lookup, actor="yuki"), dict(lookup, payload=dict(request=str(uuid4())))):
            with self.assertRaisesRegex(WorkError, "UNKNOWN"):
                await self.g.call(dict(op="ai.archiveRead", args=wrong))
        with self.assertRaisesRegex(WorkError, "INVALID"):
            await self.g.call(dict(op="ai.archiveRead", args=dict(lookup, payload=dict(request="invalid"))))


    async def test_sizes(self):
        for count in (1000, 10000, 100000):
            data = [dict(role="metadata", title="benchmark")] + [
                dict(role="human", message_id=str(i), content=f"item-{i}", timestamp="2026-01-01T00:00:00Z")
                for i in range(count)]
            owner._write_history(self.path, data)
            del data
            metrics = {}
            async def probe(label, **args):
                t = perf_counter()
                result = await self.get(**args)
                metrics[label] = [round((perf_counter()-t)*1000, 2), len(json.dumps(result, separators=(",", ":")).encode())]
                return result
            page = await probe("cold", page=120)
            self.assertEqual(page["total"], count)
            self.assertEqual(page["timeline"][0]["message_id"], str(count-120))
            revision = page["revision"]
            with patch.object(Path, "read_bytes", side_effect=AssertionError("warm source scan")):
                self.assertEqual(await probe("warm", page=120), page)
                self.assertEqual((await probe("idle", revision=revision))["mode"], "unchanged")
                first = await probe("oldest", revision=revision, before=121, page=120)
                self.assertEqual([r["message_id"] for r in first["timeline"]], list(map(str, range(120))))
            # Measure legacy transfer through the same API.
            full = await probe("legacy")
            self.assertEqual(page["timeline"], full["timeline"][-120:])
            del full
            for i in range(3):
                owner.store_message("kuro", self.uid, "human", f"new{i}")
                delta = await probe(f"delta{i}", revision=revision)
                self.assertEqual(delta["mode"], "append")
                self.assertEqual([r["content"] for r in delta["timeline"]], [f"new{i}"])
                revision = delta["revision"]
            print("PI-SIZE", count, metrics, flush=True)

    async def test_explicit_origin_survives_archive_restore_and_restart(self):
        uid = owner.create_new_history("kuro", origin="acceptance")
        self.g.store.bind("kuro", uid, "p")
        for current, target in [("acceptance", "archived"), ("archived", "normal"), ("normal", None)]:
            turn = uuid4().hex
            owner.store_message("kuro", uid, "human", "prismsecret", turn_id=turn, capture_live_source=True)
            owner.store_message("kuro", uid, "ai", "prismsecret", turn_id=turn, completion="complete",
                                formation_rule="allow")
            self.assertTrue(all(m["memory_excluded"] for m in owner.get_history("kuro", uid)))
            self.assertIsNone(owner.read_memory_source(self.root, "kuro", uid, turn))
            self.assertFalse(list(self.path.parent.glob(".formation-pending/**/*.json")))
            manager = index.ConversationHistoryIndex()
            manager.sync("kuro")
            self.assertFalse(manager.search("kuro", "prismsecret", project_id="p"))
            self.assertFalse(owner.update_metadate("kuro", uid, dict(history_origin="normal")))
            self.assertEqual((await self.api("get", dict(actor="kuro", history=uid, page=1)))["category"], current)
            visible = await self.api("history", dict(actor="kuro", q="prismsecret"))
            self.assertEqual(len(visible["histories"]), int(current == "normal"))
            if target:
                result = await self.api("archiveWrite", dict(actor="kuro", action="classifyHistory",
                    payload={"history":uid, "from":current, "to":target, "confirmed":True}), write=True)
                self.assertEqual((result["category"], result["project"]), (target, "p"))
        self.assertEqual(owner.get_metadata("kuro", uid)["history_origin"], "acceptance")

    async def test_body_search_scope_and_legacy_anchor(self):
        owner._write_history(self.path, [dict(role="metadata", title="驗收標題"),
            dict(role="system", content="notvisible"), dict(role="human", content="start"),
            dict(role="human", content="Straße ＋中文"), dict(role="ai", content="end")])
        self.g.store.bind("kuro", self.uid, "p")
        for actor, project, query, count in [("kuro","p","strasse ＋中",1), ("kuro","p","notvisible",0),
                                            ("kuro","other","Straße",0), ("yuki","p","Straße",0)]:
            result = await self.api("history", dict(actor=actor, project=project, q=query))
            self.assertEqual(len(result["histories"]), count)
        from open_llm_vtuber.agent_workspace.receipts import digest
        expected = digest(["kuro", self.uid, 2, dict(role="human", content="Straße ＋中文", timestamp=None)])
        self.assertEqual((await self.get(page=2))["timeline"][0]["message_id"], expected)
        await self.get()
        rev = (await self.get(page=2))["revision"]
        self.assertTrue(owner.update_metadate("kuro", self.uid, dict(title="rename")))
        self.assertEqual((await self.get(revision=rev))["mode"], "replace")
        self.assertTrue(owner.rename_history_file("kuro", self.uid, "renamed"))
        with self.assertRaisesRegex(WorkError, "HISTORY_UNAVAILABLE"):
            await self.g.conversation("kuro", self.uid, dict(revision=rev))
        self.uid = "renamed"
        self.assertEqual((await self.get(revision=rev))["mode"], "replace")
        self.assertTrue(owner.delete_history("kuro", self.uid))
        with self.assertRaisesRegex(WorkError, "HISTORY_UNAVAILABLE"):
            await self.g.conversation("kuro", self.uid, dict(revision=rev))

    async def test_late_prepend_and_concurrent_turn(self):
        for i in range(8):
            owner.store_message("kuro", self.uid, "human", str(i))
        view = await self.get(page=2)
        rev, before = view["revision"], view["before"]
        ready, release = asyncio.Event(), asyncio.Event()
        async def delayed():
            response = await self.get(page=2, revision=rev, before=before)
            ready.set()
            await release.wait()
            return response
        task = asyncio.create_task(delayed())
        await ready.wait()
        owner.store_message("kuro", self.uid, "human", "8")
        owner.store_message("kuro", self.uid, "ai", "9")
        update = await self.get(page=2, revision=rev, before=before)
        self.assertEqual(update["mode"], "append")
        release.set()
        late = await task
        self.assertEqual(late["revision"], rev)
        self.assertNotEqual(late["revision"], update["revision"])
        anchor = view["timeline"][0]["message_id"]
        rows = view["timeline"] + update["timeline"]
        while before:
            older = await self.get(page=2, revision=update["revision"], before=before)
            self.assertEqual(older["mode"], "prepend")
            rows = older["timeline"] + rows
            before = older["before"]
        self.assertEqual(rows[6]["message_id"], anchor)
        self.assertEqual(rows, (await self.get())["timeline"])

    async def test_live_tool_change_and_old_receipts(self):
        for i in range(56):
            request = uuid4()
            turn, key = ("legacy-turn-a" if i == 0 else request.hex), str(request)
            receipt = dict(request=key, id=key, turn=turn, actor="kuro", history=self.uid, progress="tool",
                           tools=[dict(name="project-workspace::search_text", state="running", result="long" * 4096)],
                           settings={"model":"fixture"}, state="pending", text="")
            self.g.store.claim(key, "sig", "ai.send", "kuro", self.uid)
            self.g.store.save(key, receipt, "pending")
            if i == 0:
                oldest = key
                owner.store_message("kuro", self.uid, "ai", "first", turn_id=turn, completion="complete")
        self.g.active["kuro"] = (None, receipt, "qt")
        try:
            page = await self.get(page=1)
            self.assertEqual(page["timeline"][0]["request"], oldest)
            tool = next(r for r in page["receipts"] if r["request"] == oldest)["tools"][0]
            self.assertTrue(tool["label"])
            self.assertEqual(tool["result"], "long" * 4096)
            legacy = (await self.get())["timeline"][0]
            self.assertEqual((legacy["request"], legacy["tools"][0]), (oldest, tool))
            receipt["tools"][0]["state"] = "completed"
            changed = await self.get(revision=page["revision"])
            self.assertEqual((changed["mode"], changed["timeline"]), ("append", []))
            self.assertEqual(changed["receipts"][0]["tools"][0]["state"], "completed")
        finally:
            self.g.active.pop("kuro", None)
        receipt.update(state="finished", progress="finished")
        self.g.store.save(key, receipt, "finished")
        done = await self.get(revision=changed["revision"])
        self.assertEqual(done["receipts"][0]["state"], "finished")
        self.assertEqual((await self.get(revision=done["revision"]))["mode"], "unchanged")
        self.assertEqual((await self.api("receipt", dict(actor="kuro", request=oldest)))["text"], "first")

    async def test_negative_search(self):
        for i in range(100):
            path = self.path.parent / f"fixture{i}.json"
            owner._write_history(path, [dict(role="metadata", title="fixture")] +
                [dict(role="human", content=f"item-{i}-{j}") for j in range(25)])
        manager = index._CONVERSATION_HISTORY_INDEX
        async def measure(query):
            with patch.object(manager, "_connect", wraps=manager._connect) as connections, \
                 patch.object(asyncio, "to_thread", wraps=asyncio.to_thread) as calls:
                start = perf_counter()
                result = await self.api("history", dict(actor="kuro", q=query))
                elapsed = round((perf_counter()-start)*1000, 1)
                return len(result["histories"]), elapsed, connections.call_count, calls.call_count
        for label in ("list", "cold", "warm", "warm2", "warm3"):
            if label.startswith("warm"):
                with patch.object(Path, "read_bytes", side_effect=AssertionError("warm body read")):
                    stats = await measure("no-match")
            else:
                stats = await measure("" if label == "list" else "no-match")
            self.assertLessEqual(stats[2], 1)
            self.assertEqual(stats[3], 1)
            print("PI-NEGATIVE", label, stats, flush=True)
            self.assertEqual(stats[0], 101 if label == "list" else 0)
        owner.store_message("kuro", "fixture32", "human", "no-match")
        owner.store_message("kuro", "fixture32", "ai", "tail")
        self.assertEqual((await measure("no-match"))[0], 1)
        original = manager.match_bodies
        def race(*args):
            found = original(*args)
            if "fixture32" in found:
                owner.classify_history("kuro", "fixture32", "normal", "archived")
            return found
        with patch.object(manager, "match_bodies", side_effect=race):
            self.assertEqual((await measure("no-match"))[0], 0)

    async def test_acceptance_removes_previous_recall_without_erasing_messages(self):
        owner.store_message("kuro", self.uid, "human", "prismsecret marker")
        manager = index.ConversationHistoryIndex()
        manager.retrieval_mode = "lexical"
        self.assertTrue(manager.search("kuro", "prismsecret"))
        owner.classify_history("kuro", self.uid, "normal", "acceptance")
        self.assertFalse(manager.search("kuro", "prismsecret"))
        owner.classify_history("kuro", self.uid, "acceptance", "archived")
        owner.classify_history("kuro", self.uid, "archived", "normal")
        self.assertFalse(manager.search("kuro", "prismsecret"))
        self.assertEqual((await self.get(page=1))["timeline"][0]["content"], "prismsecret marker")

    async def test_invalid_pages_and_stale_classification(self):
        for options in (dict(page=True), dict(page=0), dict(page=121), dict(before=1),
                        dict(revision=12), dict(revision="x", before=0)):
            with self.assertRaisesRegex(WorkError, "INVALID"):
                await self.g.conversation("kuro", self.uid, options)
        with self.assertRaisesRegex(WorkError, "CONFLICT"):
            await self.g.call(dict(op="ai.archiveWrite", id=str(uuid4()), args=dict(actor="kuro",
                action="classifyHistory", payload={"history": self.uid, "from": "archived",
                "to": "normal", "confirmed": True})))
        self.assertEqual((await self.get(page=1))["category"], "normal")
