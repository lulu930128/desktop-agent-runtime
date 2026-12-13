"""Isolated playback control through the normal Qt broker and controller."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.qt_web_adapter import QtOwnerAdapter
from kuro_launcher.qt_web_protocol import CONTRACT, RequestBroker
from web_candidate_fixtures import ChatFixture, controller_fixture


def response(**changes):
    playback = dict(applied=True, volume=50, restore=50, revision=1, persisted=True,
                    preview="idle", busy=False, confUid="yumi_01", audioVolume=None)
    playback.update(changes)
    return dict(ok=True, instanceId="pet", renderer=dict(available=True, wsConnected=True, playback=playback))


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.controller = QtLauncherController.__new__(QtLauncherController)
        self.controller.cfg = SimpleNamespace(voice_ids={"kuro":"kuro", "yumi":"yuki"})
        self.controller.pet_control_endpoint = self.controller.llm_launcher_endpoint = lambda path: path
        self.change = dict(action="set-playback", instanceId="pet", revision=0, volume=50, restore=50, commit=True)

    @patch("kuro_launcher.qt_controller.http_post_json")
    def test_commit_requires_readback(self, post):
        for reply in (response(applied=False), response(persisted=False), response(volume=0),
                      response(revision=0), {"ok":True}, {"ok":False,"result":{"error":"playback-save-failed"}}):
            post.return_value = reply
            self.assertFalse(self.controller.pet_playback(self.change)["ok"])
        post.return_value = response()
        self.assertTrue(self.controller.pet_playback(self.change)["ok"])
        self.assertEqual(post.call_args.args[1]["expectedInstanceId"], "pet")
        post.side_effect = TimeoutError()
        self.assertFalse(self.controller.pet_playback(self.change)["ok"])

    @patch("kuro_launcher.qt_controller.http_post_json")
    @patch("kuro_launcher.qt_controller.http_get_json")
    def test_current_role_voice_and_idle(self, get, post):
        change = dict(action="preview-voice", instanceId="pet", revision=1)
        live = dict(conf_name="yumi", conf_uid="yumi_01", voice_id="yuki", reason="idle")
        post.return_value = response(preview="starting")
        for delta in (dict(voice_id="kuro"), dict(conf_uid="kuro_01"), dict(reason="active"),
                      dict(switches_in_flight=["pending"])):
            get.return_value = {**live, **delta}
            self.assertFalse(self.controller.pet_playback(change, actor="yumi_01")["ok"])
        post.assert_not_called()
        get.return_value = live
        self.assertTrue(self.controller.pet_playback(change, actor="yumi_01")["ok"])
        self.assertEqual(post.call_args.args[1]["voice"], "yuki")
        post.return_value = response(preview="failed")
        self.assertFalse(self.controller.pet_playback(change, actor="yumi_01")["ok"])

    @patch("kuro_launcher.qt_controller.http_post_json")
    @patch("kuro_launcher.qt_controller.http_get_json")
    def test_headless_gain_is_global_but_preview_cannot_control_someone_else(self, get, post):
        c = self.controller
        c.desktop_agents = {"mira":SimpleNamespace(headless=True,silent=True)}
        c.focused_actor = lambda: "mira"
        get.return_value = post.return_value = response(preview="playing",previewAvailable=True)
        read = c.pet_playback(actor="mira")
        self.assertTrue(read["ok"])
        self.assertFalse(read["previewAvailable"])
        self.assertEqual(read["confUid"], "mira")
        self.assertNotEqual(read["preview"], "playing")
        for action in ("stop-preview", "preview-voice"):
            change = dict(action=action, instanceId="pet", revision=1)
            self.assertFalse(c.pet_playback(change, actor="mira")["ok"])
        post.assert_not_called()
        self.assertTrue(c.pet_playback(self.change, actor="mira")["ok"])
        self.assertNotIn("agentId", post.call_args.args[1])

    @patch("kuro_launcher.qt_controller.http_post_json")
    @patch("kuro_launcher.qt_controller.http_get_json")
    def test_preview_tracks_current_renderer_and_refuses_a_stale_actor(self, get, post):
        c = self.controller
        c.desktop_agents = {"extra":SimpleNamespace(headless=False,silent=False)}
        c.focused_actor = lambda: "extra"
        get.return_value = response(confUid="extra",previewAvailable=True)
        self.assertTrue(c.pet_playback(actor="extra")["previewAvailable"])
        get.return_value = response(confUid="extra",previewAvailable=False)
        self.assertFalse(c.pet_playback(actor="extra")["previewAvailable"])
        get.return_value = response(previewAvailable=True)
        self.assertFalse(c.pet_playback(actor="extra")["ok"])
        self.assertFalse(c.pet_playback(dict(action="stop-preview",instanceId="pet",revision=1), actor="old")["ok"])
        post.assert_not_called()

    def test_timeout_readback_stop_chat_and_independent_mutation_fence(self):
        tasks, replies = [], []
        now = [0]
        controller = controller_fixture()
        controller.pet_playback.return_value = dict(ok=True, revision=1)
        chat = ChatFixture()
        adapter = QtOwnerAdapter(controller, chat, lambda work, done: tasks.append((work, done)), window_action=Mock())
        adapter.state = "idle"
        broker = RequestBroker(adapter, Mock(return_value=True), replies.append, clock=lambda: now[0])
        seq = 0
        def submit(method, payload, finish=True):
            nonlocal seq
            seq += 1
            broker.submit(json.dumps(dict(contract=CONTRACT,id=f"p{seq}",expected=adapter.identity(),
                                          method=method,payload=payload)))
            if finish and tasks:
                work, done = tasks.pop()
                done(work())
            return replies[-1]["result"] if replies else None
        for delta in (dict(volume=True),dict(volume=-1),dict(restore=0),dict(commit=1),dict(voice="kuro")):
            self.assertFalse(submit("changePlayback",{**self.change,**delta})["ok"])
        controller.pet_playback.assert_not_called()
        submit("changePlayback", self.change, False)
        work, late = tasks.pop()
        result = work()
        now[0] += 21
        broker.expire()
        self.assertTrue(replies[-1]["result"]["unknownResult"])
        self.assertFalse(broker.uncertain or broker.mutation_pending)
        self.assertEqual(submit("getPlayback", {})["revision"], 1)
        late(result)
        self.assertTrue(submit("changePlayback",dict(action="stop-preview",instanceId="pet",revision=1))["ok"])
        text = dict(text="fixture",attachments=[])
        self.assertTrue(submit("sendText",text)["ok"])
        self.assertTrue(submit("control",dict(action="interrupt",payload={}))["ok"])
        self.assertEqual([c[0] for c in chat.calls],["send","interrupt"])
        broker.uncertain = True
        self.assertTrue(submit("getPlayback",{})["ok"])
        self.assertEqual(submit("sendText",text)["error"],"busy_or_unknown_result")
