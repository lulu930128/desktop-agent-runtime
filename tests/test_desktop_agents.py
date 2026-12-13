"""Synthetic role/transport failures, real socket redirects and capture routing."""
import asyncio
import base64
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import launcher_qt  # noqa: F401 - bootstrap runtime modules
from kuro_launcher.qt_chat_client import QtRuntimeChatClient
from open_llm_vtuber.character_memory_manager import infer_memory_delete_plan
from open_llm_vtuber.desktop_sessions import AgentSocket
from open_llm_vtuber.websocket_handler import PrimaryConversationOutput, WebSocketHandler


class DesktopOptionsTests(unittest.TestCase):
    def test_memory_opt_out_survives_truncation_without_creating_delete(self):
        for sentence in ("請不要記憶。", "不要記住這個。", "不要寫入長期記憶。", "覚えないでください。", "Please don't remember this."):
            plan = infer_memory_delete_plan("一個很長的自述。" * 255 + sentence)
            self.assertTrue(plan.skip_write, sentence)
            self.assertEqual(plan.action, "none")
        self.assertFalse(infer_memory_delete_plan("如何判斷模型不要記憶過多資訊？").skip_write)

    def test_memory_opt_out_when_joined_to_another_instruction(self):
        for end in ("也不要記憶這次測試。", "並請不要記住這一輪。", "也別存入長期記憶。",
                    "請你也不要記下這段話。", "另外，這次請別寫入記憶。", "麻煩你不要記住。"):
            with self.subTest(end=end):
                plan = infer_memory_delete_plan("請用原始文件，不要另找資料，" + end)
                self.assertEqual((plan.skip_write, plan.action), (True, "none"))
        for text in ("如何判斷模型不要記憶過多資訊？", "說明「不要記憶」的意思。", "為什麼你也不要記憶體？"):
            self.assertFalse(infer_memory_delete_plan(text).skip_write)

    def test_mic_chunks_use_addressed_parent_transport_and_one_scope(self):
        primary = QtRuntimeChatClient()
        primary.configure_agents(["third"])
        primary._ws_app = socket = Mock()
        primary._connected = True
        child = primary.peers["third"]
        payload = dict(type="set-model-and-conf", client_uid="child", conf_uid="third",
                       context_id="session", current_history_uid="history",
                       history_protocol="kuro.conversation.history.v1")
        primary._on_message(socket, json.dumps(dict(type="agent-output", agent_id="third", message=payload)))
        data = dict(format="pcm16le", sampleRate=16000, data=base64.b64encode(bytes(8200)).decode())
        self.assertTrue(child.send_capture(data, []))
        rows = [json.loads(call.args[0]) for call in socket.send.call_args_list]
        self.assertEqual([r["message"]["type"] for r in rows], ["mic-audio-data", "mic-audio-data", "mic-audio-end"])
        for row in rows:
            self.assertEqual((row["type"], row["agent_id"]), ("agent-input", "third"))
            for k, v in child._conversation_identity().items():
                self.assertEqual(row["message"][k], v)
        primary._ws_app = Mock()
        self.assertFalse(child.send_capture(data, []))
        self.assertFalse(child.send_text("late"))
        primary._ws_app.send.assert_not_called()


    def test_per_actor_status_summary_never_forwards_personal_context(self):
        from kuro_launcher.qt_control import desktop_status, status_frame
        port = Mock()
        row = dict(id="first", name="private", timeline=["private"], ready=True, state="idle")
        port.agents.status.return_value = dict(agents=[row, dict(row, id="other", ready=False)], workUnread=2)
        port.agents.pending = {}
        port.broker.mutation_pending = False
        result = desktop_status(port)
        self.assertEqual((result["count"], result["ready"], result["workUnread"]), (2, 1, 2))
        self.assertNotIn("private", json.dumps(result))
        result["agents"] *= 200
        frame = json.loads(status_frame(dict(boot="1", desktop=result)))
        self.assertTrue(frame["desktop"]["detailsOmitted"])
        self.assertNotIn("agents", frame["desktop"])
        self.assertEqual(frame["boot"], "1")

    def test_appearance_does_not_require_sensor_permission(self):
        from kuro_launcher.qt_web_protocol import requires_confirmation
        for action in ("arrange-pet", "show-pet", "restore-placement", "set-outfit", "set-expression"):
            self.assertFalse(requires_confirmation("control", {"action": action}))
        for action in ("mic-start", "mic-submit", "toggle-camera", "toggle-screen", "unknown"):
            self.assertTrue(requires_confirmation("control", {"action": action}))

    @patch("kuro_launcher.qt_controller.http_post_json")
    @patch("kuro_launcher.qt_controller.http_get_json")
    def test_preview_uses_effective_voice_of_selected_peer(self, get, post):
        from kuro_launcher.qt_controller import QtLauncherController
        c = QtLauncherController.__new__(QtLauncherController)
        c.cfg = SimpleNamespace(voice_ids={"other": "third_voice"})
        c.pet_control_endpoint = c.llm_launcher_endpoint = lambda path: path
        c.focused_actor = lambda: "peer"
        c.character_records = {"third": SimpleNamespace(yaml_path=Path("other.yaml"), conf_uid="peer")}
        c.desktop_agents = {"peer": SimpleNamespace(headless=False, silent=False)}
        peer = dict(agent_id="peer", voice="third_voice", status="ready", presentations=["one"])
        get.return_value = dict(conf_uid="primary", voice_id="kuro", agents=[peer])
        data = dict(action="preview-voice", instanceId="pet", revision=1)
        valid = dict(applied=True, volume=50, restore=50, revision=1, persisted=True,
                     preview="playing", busy=False, confUid="peer", audioVolume=None)
        post.return_value = dict(ok=True, renderer=dict(available=True, playback=valid))
        self.assertTrue(c.pet_playback(data, actor="peer")["ok"])
        self.assertEqual(post.call_args.args[1]["voice"], "third_voice")
        self.assertEqual(post.call_args.args[1]["agentId"], "peer")
        for change in (dict(voice="kuro"), dict(paused=True), dict(busy=True), dict(presentations=[])):
            get.return_value["agents"] = [{**peer, **change}]
            self.assertFalse(c.pet_playback(data, actor="peer")["ok"])
        self.assertEqual(post.call_count, 1)


class InventoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_mode_does_not_turn_disabled_access_into_live_tools(self):
        from open_llm_vtuber.routes import init_client_ws_route

        context = Mock(tool_manager=None, tool_executor=None)
        role = context.character_config
        role.conf_uid, role.character_name = "peer", "Peer"
        basic = role.agent_config.agent_settings.basic_memory_agent
        basic.use_mcpp, basic.mcp_enabled_servers = False, ["service"]
        handler = Mock(client_contexts={"id": context})
        handler._resolve_launcher_target.return_value = ("id", ["id"], None)
        with patch("open_llm_vtuber.routes.WebSocketHandler", return_value=handler):
            api = init_client_ws_route(Mock())
        inventory, = [r.endpoint for r in api.routes if r.path == "/launcher/tool-inventory"]
        request = {"target_client_uid": "id"}
        response = await inventory(request)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.body)["error"], "mcp_unavailable")
        request["settings_view"] = True
        inactive = await inventory(request)
        self.assertEqual(inactive["access"]["state"], "disabled")
        self.assertFalse(inactive["tools"])
        self.assertFalse(inactive["services"])

        def changed():
            handler.client_contexts["id"] = Mock()

        basic.use_mcpp = True
        context.tool_manager = Mock(refresh_changed=AsyncMock(side_effect=changed))
        context.tool_executor = Mock()
        response = await inventory(request)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.body)["error"], "tool_context_changed")
        context.tool_executor.inventory.assert_not_called()


class DesktopTests(unittest.IsolatedAsyncioTestCase):
    async def test_late_ack_wrong_actor_and_single_renderer_failure(self):
        a, b = AsyncMock(), AsyncMock()
        owner = AsyncMock()
        left = PrimaryConversationOutput(owner, lambda: {"pet-a":a}, {"conf_uid":"a"})
        right = PrimaryConversationOutput(owner, lambda: {"pet-b":b}, {"conf_uid":"b"})
        a.send_text.side_effect = ConnectionError()
        for message in (dict(type="audio", audio="AA==", segment_id=1),
                        dict(type="backend-synth-complete")):
            await asyncio.gather(left(json.dumps(message)), right(json.dumps(message)))
        self.assertEqual(left.playback_status, "unavailable")
        for uid, request in (("pet-a", right.request_id), ("pet-b", left.request_id), ("new-b", right.request_id)):
            right.acknowledge(uid, request, "interrupted", [1])
        self.assertFalse(right.completed.is_set())
        right.acknowledge("pet-b", right.request_id, "completed", [1])
        self.assertTrue(right.completed.is_set())
        self.assertEqual(right.playback_status, "completed")
        self.assertTrue(all(json.loads(c.args[0])["actor"] == "b" for c in b.send_text.call_args_list))

    async def test_peer_rejects_absent_or_stale_identity_on_same_socket(self):
        role = SimpleNamespace(conf_uid="b", active_project_id="p")
        context = SimpleNamespace(character_config=role, history_uid="h", qt_history_context_id="c")
        host = WebSocketHandler(SimpleNamespace(character_config=SimpleNamespace(conf_uid="a")))
        parent = AsyncMock()
        child = AgentSocket(parent, "b")
        host.client_connections.update(qt=parent, peer=child)
        host.client_roles.update(qt="qt-primary", peer="qt-primary")
        host.client_contexts.update(peer=context)
        host.desktop.channels["qt"] = {"a":"qt", "b":"peer"}
        host.desktop.parents["peer"] = "qt"
        valid = dict(conf_uid="b", client_uid="peer", context_id="c", history_uid="h")
        for kind in ("text-input", "mic-audio-data", "mic-audio-end", "interrupt-signal"):
            handler = host._message_handlers[kind] = AsyncMock()
            for identity in ({}, dict(valid, client_uid="qt"), dict(valid, conf_uid="a"),
                             dict(valid, history_uid="old"), dict(valid, context_id="old")):
                envelope = {"type":"agent-input", "agent_id":"b", "message":dict(identity, type=kind)}
                await host._route_message(parent, "qt", envelope)
            handler.assert_not_called()
            await host._route_message(parent, "qt", dict(envelope, message=dict(valid, type=kind)))
            handler.assert_awaited_once()
        self.assertTrue(all(json.loads(call.args[0])["agent_id"] == "b" for call in parent.send_text.call_args_list))
