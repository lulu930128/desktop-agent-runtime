"""Synthetic Qt owner tests. No live services, prompts or chat files."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from kuro_launcher.qt_web_adapter import QtOwnerAdapter
from kuro_launcher.qt_web_protocol import CONTRACT, RequestBroker
from web_candidate_fixtures import ChatFixture, controller_fixture


class HistoryProjectsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = controller_fixture()
        self.c.cfg.root = Path(tmp.name)
        self.chat = ChatFixture()
        self.replies = []
        self.now = self.sequence = 0
        self.adapter = QtOwnerAdapter(self.c, self.chat, lambda work, done: done(work()), window_action=Mock())
        self.broker = RequestBroker(self.adapter, Mock(return_value=True), self.replies.append, clock=lambda: self.now)

    def call(self, method="historyProjects", **payload):
        self.sequence += 1
        before = len(self.replies)
        self.broker.submit(json.dumps(dict(contract=CONTRACT, id=str(self.sequence), method=method,
                                           expected=self.adapter.identity(), payload=payload)))
        if len(self.replies) > before:
            return self.replies[-1]["result"]

    def test_folder_lifecycle_is_private_and_preserves_history(self):
        self.assertEqual(self.call(action="list")["folders"], [])
        self.assertFalse((self.c.cfg.root / "local_state").exists())
        created = self.call(action="create", revision=0, name=" 日文練習 ")
        folder = created["folderId"]
        self.assertEqual(self.call(action="create", revision=0, name="另一個")["error"], "project_changed")
        self.assertEqual(self.call(action="create", revision=1, name="日文練習")["error"], "project_duplicate")
        self.assertFalse(self.call(action="move", revision=1, folderId=folder, historyUid="foreign")["ok"])
        self.assertTrue(self.call(action="move", revision=1, folderId=folder, historyUid="history")["ok"])
        self.assertEqual(self.call(action="list")["assignments"], {"history": folder})
        self.chat.conf_uid = "other"
        self.assertEqual(self.call(action="list")["folders"], [])
        self.assertFalse(self.call(action="move", revision=0, folderId=folder, historyUid="history")["ok"])
        self.chat.conf_uid = "actor"
        self.assertTrue(self.call(action="rename", revision=2, folderId=folder, name="聽力")["ok"])
        self.broker.confirm.return_value = False
        command = dict(action="remove", folderId=folder, name="聽力", revision=3)
        self.assertTrue(self.call(**command)["cancelled"])
        self.broker.confirm.return_value = True
        self.assertFalse(self.call(**dict(command, name="不同名稱"))["ok"])
        self.assertEqual(self.call(**command)["assignments"], {})
        self.assertEqual(self.chat.calls, [])
        self.assertEqual(self.chat.current_history_uid, "history")

    def test_malformed_names_and_renderer_claims(self):
        for value in ("", "   ", "x\n", "x"*61, None):
            self.assertFalse(self.call(action="create", name=value, revision=0)["ok"])
        self.assertFalse(self.call(action="create", name="x", revision=0, actor="other")["ok"])
        self.assertFalse(self.call(action="list", confirmed=True)["ok"])
        self.chat.history_ready = False
        self.assertEqual(self.call(action="list")["error"], "conversation_not_ready")

    def pending_switch(self):
        def late():
            self.c._pending_switch = ("expected", "actor", "project", {}, None)
            self.c._profile_effect = "unknown"
            raise RuntimeError("profile_effect_unknown")
        self.c.start_profile.side_effect = late
        self.assertIsNone(self.call("applyProfile", character_id="actor", project_id="project",
                                    model="synthetic-model", thinking_power="normal"))
        self.assertEqual(self.call("createHistory")["error"], "busy_or_unknown_result")

    def test_same_receipt_and_ws_required_before_recovery(self):
        self.pending_switch()
        self.c._profile_effect = "adopted"
        self.broker.expire()
        self.assertTrue(self.broker.mutation_pending)
        self.chat.context_id = "new"
        self.chat.effective_model = "wrong"
        self.adapter.receive({"type": "set-model-and-conf"})
        self.assertTrue(self.broker.mutation_pending)
        self.chat.effective_model = "synthetic-model"
        self.c._pending_switch = ("other",)
        self.broker.expire()
        self.assertTrue(self.broker.mutation_pending)
        self.c._pending_switch = ("expected",)
        self.broker.expire()
        self.assertTrue(self.replies[-1]["result"]["effective"])
        self.call("createHistory")
        self.assertEqual(self.chat.calls, [("create",)])
        self.c.start_profile.assert_called_once()

    def test_late_recovery_never_replays_or_rewrites_timeout(self):
        self.pending_switch()
        self.now = 100
        self.broker.expire()
        self.assertTrue(self.broker.uncertain)
        self.assertTrue(self.replies[-1]["result"]["unknownResult"])
        self.chat.context_id = "new"
        self.c._profile_effect = "adopted"
        self.broker.expire()
        self.assertFalse(self.broker.uncertain)
        self.assertTrue(self.replies[-1]["result"]["unknownResult"])
        self.assertFalse(self.chat.calls)
        self.call("createHistory")
        self.assertEqual(self.chat.calls, [("create",)])
