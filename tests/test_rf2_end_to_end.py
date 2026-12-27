"""RF2 §5. Run through ProjectTestTemp with the Windows runtime interpreter."""
import asyncio
from contextlib import ExitStack, closing, contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import NAMESPACE_URL, UUID, uuid5

from open_llm_vtuber import chat_event_manager as events
from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber import conversation_history_index as index
from open_llm_vtuber import event_append

ROOT = Path(__file__).resolve().parents[1]
ACTOR, PEER = "kuro_01", "yumi_01"
ORIGINAL, MOVED = "rf2-original", "rf2-renamed"
QUERY = "saffronlighthouse"
OTHER = "violetcompass"


def source(actor, uid):
    return Path(history._get_safe_history_path(actor, uid))


def crash_writer():
    # A real process exit while the owner holds the append lock. Leave its
    # published intent intact and exactly half the final JSONL record on disk.
    path = source(ACTOR, ORIGINAL)
    rows = [dict(role="metadata", conversation_id="rf2-conversation")]
    rows.extend(dict(role="human", content=f"fixture {i}", turn_id=f"seed-{i}",
                     message_id=f"msg-{i}", timestamp="2020-01-01T00:00:00Z")
                for i in range(121))
    path.parent.mkdir(parents=True)
    history._write_history(path, rows)
    marker = event_append.intent(path)
    replace = os.replace

    def interrupt(src, dst):
        replace(src, dst)
        if Path(dst).resolve() == marker.resolve():
            data = json.loads(marker.read_bytes())["data"].encode()
            with path.with_suffix(".events.jsonl").open("ab") as out:
                out.write(data[:len(data) // 2])
                out.flush()
                os.fsync(out.fileno())
            os._exit(73)

    with patch("os.replace", interrupt):
        asyncio.run(events.store_history_event_async(
            conf_uid=ACTOR, history_uid=ORIGINAL, event_type="tool_call",
            title="RF2 recovered tool", status="completed", detail="privateToolPayload"))


if __name__ == "__main__" and sys.argv[1:] == ["--crash-writer"]:
    if not Path.cwd().resolve().is_relative_to(Path(os.environ["PROJECT_TEST_TEMP"]).resolve()):
        raise RuntimeError("Expected isolated child cwd")
    crash_writer()
    raise RuntimeError("Intent publication was not reached")


import launcher_qt  # noqa: E402 - same Qt bootstrap as the real transport suite
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication
from websockets.legacy.server import serve
from kuro_launcher.qt_chat_client import QtRuntimeChatClient
from kuro_launcher.qt_web_protocol import CONTRACT
from open_llm_vtuber.agent_workspace.gateway import Gateway
from kuro_core.storage import KuroCoreStore
from kuro_launcher import recovery_set as recovery
from open_llm_vtuber.agent_workspace.store import Journal
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent, TurnLookup
from open_llm_vtuber.websocket_handler import WebSocketHandler
import test_lululab_runtime as fixture
from test_qt_web_existing_window import actual_port
from web_candidate_fixtures import controller_fixture


class FoundationFlow(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        run = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
        self.assertTrue(run.is_relative_to(ROOT / "temp"))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=run)))
        stack.callback(os.chdir, Path.cwd())
        self.live = self.root / "live" / recovery.VT
        self.live.mkdir(parents=True)
        self.state = self.live.parent / "local_state"
        with closing(Journal(self.state / recovery.WORK)):
            pass
        KuroCoreStore(self.state / "core/work.sqlite3").initialize()
        os.chdir(self.live)
        self.app = QApplication.instance() or QApplication([])
        self.calls, self.errors = [], []
        self.allowed = set()
        connect = socket.socket.connect
        bind = socket.socket.bind

        def register(sock, endpoint):
            # Windows asyncio creates a private TCP socketpair for each loop.
            bind(sock, endpoint)
            if endpoint == ("127.0.0.1", 0):
                self.allowed.add(sock.getsockname())

        def isolated(sock, endpoint):
            if endpoint not in self.allowed:
                self.errors.append(f"unexpected connection: {endpoint}")
                raise OSError("Only the fixture WS is permitted")
            return connect(sock, endpoint)

        stack.enter_context(patch.object(socket.socket, "bind", register))
        stack.enter_context(patch.object(socket.socket, "connect", isolated))
        stack.enter_context(patch.dict(os.environ, {
            "KURO_MEMORY_ROOT": str(self.live / "memories"), "KURO_MEMORY_ENCODER_DIR": "",
            "KURO_LAUNCHER_SETTINGS_FILE": "", "KURO_PERSONAL_EXPERIENCE_CONFIG": "",
            "KURO_AGENT_WORK_FILE": str(self.state / recovery.WORK), "KURO_CORE_URL": "",
            "LOCALAPPDATA": str(self.root), "KURO_PROJECTS_DIR": str(self.root / "projects"),
            "KURO_MEMORY_RERANKER_DIR": "", "KURO_AGENT_SPACES_ROOT": str(self.root / "spaces"),
            "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
        }))
        stack.enter_context(patch("open_llm_vtuber.personal_experience.context", return_value=""))
        for name in ("local_encoder", "local_reranker"):
            stack.enter_context(patch.object(index, name, return_value=None))
        for name, value in (("finish_pending_turns", (False, [])), ("formation_policy_digest", ""),
                            ("_load_tts_pronunciation_entries", []), ("_load_speech_style_prompt", "")):
            stack.enter_context(patch.object(fixture.single, name, return_value=value))
        stack.enter_context(patch("kuro_launcher.config.read_chat_speech_settings", return_value={
            "settings": dict(route="dual_lane", policy="summary", locale="ja-JP")}))
        stack.enter_context(patch.object(fixture.ToolPolicy, "load_default",
                                         return_value=fixture.ToolPolicy({"owner_services": []})))
        stack.enter_context(patch.object(index, "_CONVERSATION_HISTORY_INDEX",
                                         index.ConversationHistoryIndex()))

    def until(self, condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.app.processEvents()
            self.assertFalse(self.errors, self.errors)
            if condition():
                return
            time.sleep(.005)
        self.fail("Timeout waiting for isolated Qt/WS receipt")

    @contextmanager
    def desktop(self, actor, *, interrupt_delete=False):
        """Real Qt broker/client and WS dispatcher, without the normal service lifespan."""
        ready, ended = threading.Event(), threading.Event()
        requests, responses, endpoints = [], [], []
        root = Path.cwd()

        class Socket:
            def __init__(self, ws):
                self.ws = ws

            async def send_text(self, raw):
                responses.append(json.loads(raw))
                await self.ws.send(raw)

        async def connection(ws):
            gateway = None
            try:
                self.assertIn("client_role=qt-primary", ws.path)
                self.delay, self.entered = asyncio.Event(), asyncio.Event()
                self.delay.set()
                ctx = fixture.WorkspaceTest.context(self, actor)
                ctx.history_uid = ""
                handler = WebSocketHandler(ctx)
                handler._init_service_context = AsyncMock(return_value=ctx)

                async def initial(channel, uid, context):
                    await channel.send_text(json.dumps(dict(
                        type="set-model-and-conf", client_uid=uid, conf_name=actor,
                        **handler._history_identity(context))))

                handler._send_initial_messages = initial
                channel = Socket(ws)
                await handler.handle_new_connection(channel, "qt", client_role="qt-primary")
                desktop = handler.desktop
                desktop.workspace = SimpleNamespace(configurations=lambda: [ACTOR, PEER])
                desktop.channels = {"qt": {actor: "qt"}}
                gateway = desktop.gateway = Gateway(desktop, self.state / recovery.GATEWAY,
                                                    root / "projects", root / "token")
                if interrupt_delete:
                    gateway.store.db.execute("""CREATE TEMP TRIGGER abort_cleanup BEFORE DELETE ON bindings
                                                BEGIN SELECT raise(abort,'fixture'); END""")
                async for raw in ws:
                    request = json.loads(raw)
                    requests.append(request)
                    await handler._route_message(channel, "qt", request)
            except Exception as exc:
                self.errors.append(repr(exc))
            finally:
                if gateway:
                    await gateway.close()

        async def server():
            async with serve(connection, "127.0.0.1", 0) as listener:
                endpoints.append(listener.sockets[0].getsockname())
                ready.set()
                while not ended.is_set():
                    await asyncio.sleep(.01)

        with ExitStack() as stack:
            thread = threading.Thread(target=lambda: asyncio.run(server()), daemon=True)
            thread.start()

            def stop():
                ended.set()
                thread.join(10)
                self.assertFalse(thread.is_alive())
                self.assertFalse(self.errors)

            stack.callback(stop)
            self.assertTrue(ready.wait(5))
            self.allowed.add(endpoints[0])
            owner = QObject()
            owner.controller = controller_fixture()
            owner.chat_client = client = QtRuntimeChatClient(owner)
            owner.isVisible = lambda: True
            port = actual_port(owner, [])
            # ExitStack closes the port before draining the isolated Qt workers.
            stack.callback(lambda: self.assertTrue(port.pool.waitForDone(7000)))
            stack.callback(port.shutdown)
            replies = []
            port.wire.response.connect(lambda raw: replies.append(json.loads(raw)))
            port.broker.confirm = Mock(return_value=True)

            def call(method, **payload):
                key = f"rf2-{len(replies)}"
                port.wire.submit(json.dumps(dict(contract=CONTRACT, id=key, method=method,
                                                 expected=port.adapter.identity(), payload=payload)))
                self.until(lambda: any(row["id"] == key for row in replies))
                result = next(row["result"] for row in replies if row["id"] == key)
                if method != "deleteHistory":
                    self.assertTrue(result["ok"], (result, responses[-1].get("error")))
                return result

            def disconnect():
                client.disconnect()
                if client._thread:
                    client._thread.join(5)
                    self.assertFalse(client._thread.is_alive())

            stack.callback(disconnect)
            client.connect_to(f"ws://127.0.0.1:{endpoints[0][1]}/client-ws?client_role=qt-primary")
            self.until(lambda: client.history_ready)
            self.assertEqual(client.conf_uid, actor)
            yield client, call, requests, responses
            owner.controller.read_history_timeline.assert_not_called()

    def check_identity(self, uid):
        messages = history.get_history(ACTOR, uid, strict=True)
        self.assertEqual([(m["message_id"], m["turn_id"], m["role"]) for m in messages],
                         self.identities)
        self.assertEqual(history.get_metadata(ACTOR, uid)["conversation_id"], "rf2-conversation")
        tools = events.read_history_events(ACTOR, uid, strict=True, limit=None)
        self.assertEqual([e["id"] for e in tools], self.event_ids)
        self.assertEqual([e["id"] for e in tools if e["type"] == "tool_call"], [self.tool_id])

    def check_recall(self, uid):
        for actor, query, expected, turn, forbidden in (
                (ACTOR, QUERY, uid, self.turn, OTHER), (PEER, OTHER, ORIGINAL, "peer", QUERY)):
            hits = index.search_past_conversations(actor, query)
            self.assertIn((actor, expected, turn), [(h["conf_uid"], h["history_uid"], h["turn_id"])
                                                   for h in hits], hits)
            prompt = BasicMemoryAgent._format_relevant_memory_prompt(
                SimpleNamespace(), query, lookup=TurnLookup(actor, "different", "", "next-turn"))
            self.assertIn(f"history={expected} ", prompt)
            self.assertIn(f"source_character={actor}", prompt)
            self.assertNotIn(forbidden, prompt)
            self.assertNotIn(forbidden, json.dumps(hits))
            self.assertFalse(index.search_past_conversations(actor, forbidden))

    def test_unbound_legacy_pair_rename(self):
        # No Gateway binding or receipt exists for this legacy file pair.
        uid = history.create_new_history(ACTOR)
        history.store_message(ACTOR, uid, "human", QUERY, turn_id="legacy", completion="received")
        self.assertTrue(events.store_history_event(conf_uid=ACTOR, history_uid=uid,
                                                  event_type="tool_call", title="legacy tool"))
        before = history.get_history(ACTOR, uid, strict=True)
        tools = events.read_history_events(ACTOR, uid, strict=True)
        self.assertTrue(history.rename_history_file(ACTOR, uid, MOVED))
        self.assertFalse(source(ACTOR, uid).exists())
        self.assertFalse(source(ACTOR, uid).with_suffix(".events.jsonl").exists())
        self.assertEqual(history.get_history(ACTOR, MOVED, strict=True), before)
        self.assertEqual(events.read_history_events(ACTOR, MOVED, strict=True), tools)
        self.assertEqual(index.search_past_conversations(ACTOR, QUERY)[0]["history_uid"], MOVED)
        self.assertFalse((self.state / recovery.GATEWAY).exists())

    def test_interrupted_tool_to_erasure_receipt(self):
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, (
            ROOT, ROOT / "Open-LLM-VTuber/src", ROOT / "tests"))))
        child = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, "--crash-writer"],
                               env=env, cwd=self.live, timeout=45)
        self.assertEqual(child.returncode, 73)
        path = source(ACTOR, ORIGINAL)
        marker = event_append.intent(path)
        payload = json.loads(marker.read_bytes())["data"]
        self.tool_id = json.loads(payload)["id"]
        self.assertEqual(path.with_suffix(".events.jsonl").read_bytes(),
                         payload.encode()[:len(payload.encode()) // 2])
        peer = source(PEER, ORIGINAL)
        peer.parent.mkdir(parents=True)
        history._write_history(peer, [dict(role="metadata", conversation_id="peer-conversation")])
        history.store_message(PEER, ORIGINAL, "human", OTHER, turn_id="peer", completion="received")
        self.assertTrue(events.store_history_event(conf_uid=PEER, history_uid=ORIGINAL,
                                                  event_type="tool_call", title="peer-only"))
        with self.desktop(ACTOR) as (client, call, requests, responses):
            call("selectHistory", historyUid=ORIGINAL)
            self.assertFalse(marker.exists())

            def page(number=0, revision="", query=""):
                return call("historyPage", page=number, revision=revision, query=query)["page"]

            latest = page()
            revision = latest["revision"]
            self.assertEqual(page(revision=revision), latest)
            rows = page(-1, revision)["rows"] + latest["rows"]
            self.assertEqual([r["content"] for r in rows[:-1]], [f"fixture {i}" for i in range(121)])
            self.assertIn("RF2 recovered tool", rows[-1]["content"])
            self.assertNotIn("privateToolPayload", json.dumps(rows))
            self.assertEqual(page(query="RF2 recovered tool")["total"], 1)
            self.assertEqual(client.current_history_uid, ORIGINAL)
            self.assertTrue(client.send_text(QUERY))
            request = client.workspace_request
            self.turn = UUID(request).hex
            terminal = []

            def finished():
                terminal[:] = [r for r in responses if r.get("type") == "workspace-changed"
                               and r.get("request") == request and r["state"] != "pending"]
                return terminal or any(r.get("type") == "error" for r in responses)

            self.until(finished)
            self.assertTrue(terminal, responses[-2:])
            self.assertEqual((terminal[-1]["actor"], terminal[-1]["history"], terminal[-1]["state"]),
                             (ACTOR, ORIGINAL, "finished"))
            self.assertEqual(page(revision=revision), {"changed": True})
            self.assertEqual([r["request_id"] for r in requests if r["type"] == "text-input"], [request])
            self.assertEqual(len(self.calls), 1)

        with closing(recovery.stores.readonly(self.state / recovery.GATEWAY)) as db:
            receipt, = db.execute("SELECT result FROM requests WHERE id=? AND op='ai.send' AND state='finished'",
                                  (request,)).fetchone()
        self.assertEqual(json.loads(receipt)["turn"], self.turn)
        messages = history.get_history(ACTOR, ORIGINAL, strict=True)
        self.identities = [(m["message_id"], m["turn_id"], m["role"]) for m in messages]
        self.assertEqual(self.identities[:-2], [(f"msg-{i}", f"seed-{i}", "human") for i in range(121)])
        self.assertEqual([m[1:] for m in self.identities[-2:]], [(self.turn, "human"), (self.turn, "ai")])
        self.assertEqual(messages[-2]["content"], QUERY)
        self.assertIn(ACTOR, messages[-1]["content"])
        self.event_ids = [e["id"] for e in events.read_history_events(ACTOR, ORIGINAL, strict=True, limit=None)]
        self.assertEqual(self.event_ids[0], self.tool_id)
        self.assertEqual(len(set(self.event_ids)), len(self.event_ids))
        self.check_identity(ORIGINAL)
        self.check_recall(ORIGINAL)
        # User-visible title changes preserve the UID used by the Gateway.
        self.assertTrue(history.update_metadate(ACTOR, ORIGINAL, {"title": "RF2 renamed", "auto_title": False}))
        self.check_identity(ORIGINAL)
        self.check_recall(ORIGINAL)

        archive, restored = self.root / "collection", self.root / "restored"
        # Isolate the synthetic data window from concurrent changes to the checkout.
        with patch.object(recovery, "_revision", return_value={"source": "fixture"}):
            saved = recovery.create_recovery_set(self.live.parent, archive)
            result = recovery.restore_recovery_set(archive, restored)
        self.assertFalse(result["dispatch"])
        self.assertTrue(result["memory"]["verified"])
        self.assertEqual(result["memory"]["archive_version"], 2)
        self.assertEqual(result["links"], saved["attempts"][0]["links"])
        self.assertEqual(result["links"]["requests"], {"finished": 1})
        self.assertEqual(result["links"]["missingBindings"], 0)
        self.assertEqual(result["issues"], ["assets-unverified"])
        self.state = restored / "local_state"
        with closing(recovery.stores.readonly(self.state / recovery.GATEWAY)) as db:
            self.assertEqual(db.execute("SELECT result FROM requests WHERE id=?", (request,)).fetchone()[0],
                             receipt)
            # Omit one member in memory only. The peer's same UID must not satisfy this link.
            members = recovery._memory_files(restored / recovery.VT)
            self.assertEqual(recovery._bindings(db, members)["missingBindings"], 0)
            members.pop(source(ACTOR, ORIGINAL).as_posix())
            self.assertEqual(recovery._bindings(db, members)["missingBindings"], 1)
        os.chdir(restored / recovery.VT)
        os.environ.update(KURO_MEMORY_ROOT=str(Path.cwd() / "memories"),
                          KURO_AGENT_WORK_FILE=str(self.state / recovery.WORK))
        with patch.object(index, "_CONVERSATION_HISTORY_INDEX", index.ConversationHistoryIndex()):
            self.check_identity(ORIGINAL)
            self.check_recall(ORIGINAL)
            self.assertEqual(history.get_metadata(ACTOR, ORIGINAL)["title"], "RF2 renamed")
            self.erase_restored(ORIGINAL, request)
        os.chdir(self.live)
        self.check_identity(ORIGINAL)
        with closing(recovery.stores.readonly(self.live.parent / "local_state" / recovery.GATEWAY)) as db:
            self.assertEqual(db.execute("SELECT result FROM requests WHERE id=?", (request,)).fetchone()[0],
                             receipt)

    def erase_restored(self, target, request):
        peer = source(PEER, target)
        untouched = {p: p.read_bytes() for p in (peer, peer.with_suffix(".events.jsonl"))}
        with self.desktop(ACTOR, interrupt_delete=True) as (client, call, requests, responses):
            listing = call("getHistories")["histories"]
            self.assertEqual([r["title"] for r in listing if r["uid"] == target], ["RF2 renamed"])
            call("createHistory")
            self.assertNotEqual(client.current_history_uid, target)
            self.assertFalse(call("deleteHistory", historyUid=target)["ok"])
            deletion, = [r for r in requests if r["type"] == "delete-history"]
            self.assertTrue(deletion["confirmed"])
            self.assertEqual(responses[-1]["type"], "history-error")
            self.assertEqual(responses[-1]["request_id"], deletion["request_id"])
        operation = str(uuid5(NAMESPACE_URL, "qt-history/" + ACTOR + "/" + deletion["request_id"]))
        removed = source(ACTOR, target)
        self.assertFalse(removed.exists())
        self.assertFalse(removed.with_suffix(".events.jsonl").exists())
        with closing(recovery.stores.readonly(self.state / recovery.GATEWAY)) as db:
            self.assertEqual(db.execute("SELECT state,phase FROM requests JOIN erasures USING(id) WHERE id=?",
                                        (operation,)).fetchall(), [("unknown", "prepared")])
        with patch.object(history, "delete_history", side_effect=AssertionError("duplicate delete")) as delete:
            desktop = SimpleNamespace(host=SimpleNamespace())
            gateway = Gateway(desktop, self.state / recovery.GATEWAY, Path("projects").resolve(), Path("token"))
            try:
                self.assertIsNone(gateway.store.erasing(operation))
                self.assertNotIn(target, gateway.store.bindings(ACTOR))
                self.assertFalse(gateway.store.bindings(PEER))
                command = dict(op="ai.archiveWrite", id=operation, args=dict(actor=ACTOR, action="deleteHistory",
                               payload=dict(history=target, project="", confirmed=True)))
                expected = dict(ok=True, actor=ACTOR, history=target, deleted=True, project="")
                for _ in range(2):
                    self.assertEqual(asyncio.run(gateway.call(command, local=True)), expected)
                delete.assert_not_called()
                self.assertEqual(gateway.store.db.execute(
                    "SELECT state,result FROM requests WHERE id=?", (request,)).fetchone()[:],
                    ("deleted", None))
            finally:
                gateway.store.db.close()
        self.assertFalse(index.search_past_conversations(ACTOR, QUERY))
        self.assertTrue(index.search_past_conversations(PEER, OTHER))
        for path, data in untouched.items():
            self.assertEqual(path.read_bytes(), data)
        with self.desktop(PEER) as (_, call, *_rest):
            call("selectHistory", historyUid=target)
            page = call("historyPage", page=0, revision="", query="")["page"]
            self.assertIn(OTHER, json.dumps(page))
            self.assertNotIn(QUERY, json.dumps(page))
