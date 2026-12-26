"""Qt workspace boundaries using synthetic sockets, HTTP, Pet and owner state only."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from kuro_launcher.qt_agent_views import AgentViews
from kuro_launcher.qt_chat_client import QtRuntimeChatClient
from kuro_launcher.qt_web_protocol import Rejected, validate
from kuro_launcher.qt_workspace import check_scope, valid_id, workspace_call
from kuro_launcher.qt_workspace_device import apply_device, DeviceInbox


def workspace(op, **args):
    return dict(op=op, args=args, id=str(uuid4()))


class WorkspaceTest(unittest.TestCase):
    def test_read_targets_notification_actor_without_rebinding_focused_view(self):
        focused = dict(actor="yuki", history="lesson")
        cmd = workspace("voice", action="read", device="desktop", actor="kuro", task="job-k", version=7)
        self.assertTrue(validate("workspace", cmd))
        check_scope(cmd, focused)
        self.assertEqual(focused, dict(actor="yuki", history="lesson"))
        self.assertEqual(cmd["args"], dict(action="read", device="desktop", actor="kuro", task="job-k", version=7))
        for key in ("actor", "task", "version"):
            malformed = {k:v for k,v in cmd["args"].items() if k != key}
            with self.assertRaises(Rejected):
                validate("workspace", workspace("voice", **malformed))
        for extra in (dict(version=True), dict(version=-1), dict(task=""), dict(actor=""),
                      dict(history="lesson"), dict(source="qt")):
            with self.assertRaises(Rejected):
                validate("workspace", workspace("voice", **{**cmd["args"], **extra}))
        for action in ("status", "focus", "pin", "play", "stop", "policy", "settings", "unpin", "lookup"):
            with self.assertRaises(Rejected):
                check_scope(workspace("voice", action=action, device="desktop", actor="kuro"), focused)

    def test_only_allowlisted_owner_actions(self):
        for op in ["deviceAck", "send", "ai.send", "ai.voice", "POST"]:
            with self.assertRaises(Rejected):
                validate("workspace", workspace(op))
        for extra in [dict(source="web"), dict(local=True), dict(text="raw"), dict(device="other")]:
            cmd = workspace("voice", action="play", device="desktop", actor="a", history="h", message_id="saved")
            cmd["args"].update(extra)
            with self.assertRaises(Rejected):
                validate("workspace", cmd)
        cmd = workspace("settingsUpdate", actor="a", scope="device", patch={"action":"set-appearance"})
        with self.assertRaises(Rejected):
            validate("workspace", cmd)

    def test_exact_scope_and_mutation_id(self):
        cmd = workspace("voice", action="pin", device="desktop", actor="a", history="h")
        self.assertTrue(validate("workspace", cmd))
        self.assertTrue(validate("workspace",workspace("settingsUpdate",actor="a",scope="device",
                        patch={"action":"set-appearance","opacity":20,"x":-100})))
        self.assertTrue(validate("workspace",workspace("projectUpdate",actor="a",action="upgrade",
                        folderId="folder",revision=1)))
        check_scope(cmd, dict(actor="a",history="h"))
        for scope in [dict(actor="b",history="h"),dict(actor="a",history="other")]:
            with self.assertRaises(Rejected):
                check_scope(cmd,scope)
        for op in ("stop", "settingsUpdate", "projectUpdate", "toolRefresh"):
            with self.assertRaises(Rejected):
                validate("workspace",dict(op=op,args={}))
        self.assertFalse(validate("workspace",dict(op="voice",args=dict(action="status",device="desktop"))))
        for op in ("history","get","projects","tasks","settings","memories","tools","roles","receipt"):
            self.assertFalse(validate("workspace",dict(op=op,args={})))

    def test_native_text_turn_has_unique_id_and_scope(self):
        chat = QtRuntimeChatClient()
        chat._connected = True
        chat.history_protocol = "kuro.conversation.history.v1"
        chat.conf_uid,chat.context_id,chat.current_history_uid,chat.client_uid="a","ctx","h","client"
        chat._send_json = Mock(return_value=True)
        with patch("kuro_launcher.tool_review.active_verifier",return_value=None):
            for _ in range(2):
                self.assertTrue(chat.send_text("test",reasoning_effort="low"))
        frames = [item.args[0] for item in chat._send_json.call_args_list]
        self.assertNotEqual(frames[0]["request_id"],frames[1]["request_id"])
        for row in frames:
            self.assertTrue(valid_id(row["request_id"]))
            self.assertEqual((row["history_uid"],row["conf_uid"],row["reasoning_effort"]),("h","a","low"))

    def test_loopback_only_errors_redacted_and_no_replay(self):
        controller=SimpleNamespace(cfg=SimpleNamespace(llm_port=12345))
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,LOCALAPPDATA=directory), \
                patch("http.client.HTTPConnection") as http:
            path=Path(directory)/"Kuro/workspace.token"
            path.parent.mkdir()
            path.write_text("fixture-secret\n",encoding="utf8")
            conn=http.return_value
            response=conn.getresponse.return_value
            response.status=200
            response.read.return_value=b'{"notifications":[]}'
            cmd=workspace("voice",action="stop",actor="a",request="s",device="desktop")
            self.assertTrue(workspace_call(controller,cmd)["ok"])
            http.assert_called_once_with("127.0.0.1",12345,timeout=14)
            verb,url,body,headers=conn.request.call_args.args
            self.assertEqual((verb,url),("POST","/launcher/workspace"))
            self.assertEqual(headers["Authorization"],"Bearer fixture-secret")
            self.assertEqual(headers["X-Kuro-Source"],"qt")
            self.assertEqual(json.loads(body),{**cmd,"op":"ai.voice"})
            response.status=307
            response.read.return_value=b'{"error":"private path / redirect"}'
            self.assertEqual(workspace_call(controller,cmd)["error"],"UNKNOWN")
            conn.request.side_effect=TimeoutError()
            self.assertTrue(workspace_call(controller,cmd)["unknownResult"])
            self.assertEqual(conn.request.call_count,3)

    def test_invalidation_does_not_steal_focus_or_publish_transcript(self):
        port=Mock()
        views=AgentViews(port,Mock(),Mock())
        view=Mock()
        view.chat.conf_uid="peer"
        view.chat.history_ready=True
        original=port.adapter
        views.invalidate_workspace(view,dict(actor="wrong"))
        port.publish.assert_not_called()
        views.invalidate_workspace(view,dict(actor="peer",history="h",text="hidden"))
        port.publish.assert_called_with("onWorkspaceChange",dict(actor="peer",history="h"))
        self.assertIs(original,port.adapter)
        self.assertIn("peer",views.unread)


class DeviceTest(unittest.TestCase):
    def setUp(self):
        self.controller=c=Mock()
        c.desktop_agents={"a":SimpleNamespace(headless=False)}
        c.appearance.return_value=dict(outfits={"normal":{}},expressions={"smile":{}})
        c.run_pet_command.return_value=dict(ok=True,result=dict(revision=1))
        self.identity=dict(agentId="a",instanceId="app",presentationInstance="presentation")
        self.before=dict(**self.identity,petGameMode=False,forceIgnoreMouse=False,
            petWindowPolicy=dict(visible=True),appearance=dict(**self.identity,scope="actor",scale=100,x=1,y=2,
            opacity=100,alwaysOnTop=True),renderer=dict(available=True,currentOutfitId="normal",
            playback=dict(applied=True,confUid="a",volume=55,restore=55,revision=4)))

    def apply(self,after,**action):
        self.controller._read_pet_shell_status.side_effect=[self.before,after]
        return apply_device(self.controller,"a",action)

    def test_verified_appearance_is_not_desired(self):
        result=self.apply(dict(self.before,appearance=dict(self.before["appearance"],opacity=70)),
                          action="set-appearance",opacity=70)
        self.assertEqual(result["state"],"applied")
        self.controller.run_pet_command.assert_called_once_with("set-appearance",
            dict(agentId="a",expectedPresentation="presentation",expectedInstanceId="app",opacity=70))
        result=self.apply(self.before,action="set-appearance",alwaysOnTop=False)
        self.assertEqual(result["state"],"unknown")
        self.assertTrue(result["actual"]["appearance"]["alwaysOnTop"])
        result=self.apply(dict(self.before,appearance=dict(self.before["appearance"],agentId="other")),
                          action="set-appearance",scale=100)
        self.assertNotIn("appearance",result["actual"])
        self.assertEqual(result["state"],"unknown")

    def test_strict_intent_and_target(self):
        for args in (dict(action="mic-submit"),dict(action="set-game-mode",enabled=1),
                     dict(action="set-expression",expressionId="missing"),
                     dict(action="hide-pet",agentId="b"),dict(action="set-appearance",x=True),
                     dict(action="set-appearance",opacity=101),dict(action="set-appearance",scale=0)):
            self.assertEqual(self.apply(self.before,**args)["state"],"failed")
        self.controller.run_pet_command.assert_not_called()
        self.assertEqual(apply_device(self.controller,"wrong",{})["state"],"offline")

    def test_changed_instance_and_volume_readback(self):
        self.assertEqual(self.apply(dict(self.before,instanceId="stale"),action="show-pet")["state"],"unknown")
        self.assertEqual(self.apply(self.before,action="set-playback",volume=55)["state"],"unknown")
        self.assertEqual(self.controller.run_pet_command.call_args.args[1]["revision"],4)
        after=dict(self.before,renderer=dict(available=True,playback=dict(applied=True,confUid="a",
                   volume=80,restore=80,revision=5,persisted=True)))
        self.assertEqual(self.apply(after,action="set-playback",volume=80)["state"],"applied")

    def test_missing_ack_never_repeats_device_write(self):
        port=Mock()
        port.run_worker.side_effect=lambda fn,done:done(fn())
        inbox=DeviceInbox(port,SimpleNamespace(client_uid="client",connected=True),self.controller)
        self.controller._read_pet_shell_status.return_value=self.before
        request=str(uuid4())
        with patch("kuro_launcher.qt_workspace_device.device_ack",return_value={"ok":False}) as ack:
            for _ in range(2):
                inbox.enqueue("a",request,dict(action="show-pet"))
            self.assertEqual(ack.call_count,1)
            self.assertEqual(ack.call_args.args[1:3],("a",request))
        self.controller.run_pet_command.assert_called_once()

    def test_lost_ack_retries_receipt_and_coalesces_local_changes(self):
        port = Mock()
        port.run_worker.side_effect = lambda fn, done: done(fn())
        client = SimpleNamespace(client_uid="qt", connected=True, history_ready=True, conf_uid="a")
        inbox = DeviceInbox(port, client, self.controller)
        self.controller._read_pet_shell_status.return_value = self.before
        self.controller.pet_agents = {"a": self.before}
        request = str(uuid4())
        with patch("kuro_launcher.qt_workspace_device.device_ack", side_effect=[
                {"ok":False}, {"ok":True}, {"ok":True}, {"ok":True}]) as ack:
            inbox.enqueue("a", request, dict(action="show-pet"))
            inbox.pending["a", request]["due"] = 0
            inbox.pump()
            self.assertEqual(ack.call_args_list[0], ack.call_args_list[1])
            inbox.observe([client])
            for _ in range(20):
                inbox.observe([client])
            self.assertEqual(ack.call_count, 3)
            self.before["appearance"]["x"] = 11
            inbox.observe([client])
            self.assertEqual(ack.call_count, 4)
            self.assertEqual(ack.call_args.args[3]["actual"]["appearance"]["x"], 11)
            self.assertFalse(inbox.pending)
        self.controller.run_pet_command.assert_called_once()

    def test_late_pet_and_geometry_readiness_only_publish_readbacks(self):
        port=Mock()
        port.run_worker.side_effect=lambda fn,done:done(fn())
        client=SimpleNamespace(client_uid="client",connected=True,history_ready=True,conf_uid="a")
        inbox=DeviceInbox(port,client,self.controller)
        self.controller._read_pet_shell_status.return_value=self.before
        self.controller.pet_agents={}
        with patch("kuro_launcher.qt_workspace_device.device_ack",return_value={"ok":True}) as ack:
            inbox.observe([client])
            self.controller.pet_agents["a"]={"presentationInstance":"presentation"}
            inbox.observe([client])
            inbox.observe([client])
            self.controller.pet_agents["a"]["appearance"]={"scale":100}
            inbox.observe([client])
            self.assertEqual(ack.call_count,2)
            self.assertTrue(all(c.args[2]=="" for c in ack.call_args_list))
        self.controller.run_pet_command.assert_not_called()
