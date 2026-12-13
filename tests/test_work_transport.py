"""Timeout and late receipt behavior for signed workspace operations."""
import json
import unittest
from unittest.mock import Mock, patch

from kuro_launcher.qt_web_protocol import RequestBroker, CONTRACT
from kuro_launcher.qt_agent_views import AgentViews


class ActivityUpdates(unittest.TestCase):
    def test_inactive_updates_are_content_free_and_coalesced(self):
        primary, port, other = Mock(), Mock(), Mock()
        views = AgentViews(port, Mock(), primary)
        other.chat.conf_uid = "second"
        other.latest_assistant = ""
        other.chat.history_ready = True
        other.chat.connected = True
        body = dict(latestAssistantText="private", identity={"actor": "second"})
        for activity, answer, expected in (
            ("thinking", "", 1), ("thinking", "a", 2), ("thinking", "ab", 2),
            ("speaking", "ab", 3), ("speaking", "ab", 3), ("idle", "ab", 4)
        ):
            other.latest_assistant = answer
            views.route(other, "onChatState", dict(body, aiState=activity))
            self.assertEqual(port.publish.call_count, expected)
            port.publish.assert_called_with("onAgentStatus", {})
        self.assertIn("second", views.unread)
        port.adapter = other
        views.route(other, "onChatState", body)
        port.publish.assert_called_with("onChatState", body)


class WorkTransport(unittest.TestCase):
    def setUp(self):
        self.clock = 0.
        self.results = []
        self.revision = 1
        self.chat = Mock(history_ready=True, client_uid="own")
        self.views = AgentViews(Mock(), Mock(), self.chat)
        self.adapter = Mock()
        self.adapter.identity.side_effect = lambda: dict(actor="a", history="", context="1",
                                                        client="own", revision=self.revision)
        self.adapter.prepare.side_effect = lambda method, payload: payload
        self.adapter.dispatch.side_effect = lambda method, p, done: self.views.request(p, done, done.active)
        self.adapter.abandon.side_effect = lambda method: self.views.release_inactive()
        self.broker = RequestBroker(self.adapter, self.fail, self.results.append, clock=lambda: self.clock)
        signing = patch("kuro_launcher.tool_review.sign_workspace", return_value="fake")
        signing.start()
        self.addCleanup(signing.stop)
        self.create = dict(action="create", operation="1"*32, actors=["a","b"], topic="x", mode="group")
        self.lookup = dict(action="receipt", operation=self.create["operation"])

    def send(self, name, data):
        self.broker.submit(json.dumps(dict(contract=CONTRACT, method="agentWork", payload=data,
                                           expected=self.adapter.identity(), id=name)))
        return self.chat._send_json.call_args.args[0]["request_id"]

    def respond(self, request):
        self.views.workspace_event(dict(type="agent-work-result", owner="own", request_id=request,
                                        result=dict(ok=True,job="1"*32)))

    def test_change_timeout_needs_the_original_receipt_and_never_fences_the_other_actor(self):
        req = self.send("start",self.create)
        self.clock += 25
        self.broker.expire()
        self.assertTrue(self.results[0]["result"]["unknownResult"])
        self.assertFalse(self.broker.uncertain or self.broker.mutation_pending or self.views.pending)
        self.respond(req)
        self.assertEqual(len(self.results),1)
        reply = self.send("check",self.lookup)
        self.respond(reply)
        self.assertTrue(self.results[1]["result"]["ok"])

    def test_disconnect_or_expiry_of_a_receipt_read_is_not_an_unknown_write(self):
        self.send("check",self.lookup)
        self.views.disconnected()
        self.send("again",self.lookup)
        self.clock += 25
        self.broker.expire()
        self.assertEqual([r["result"]["unknownResult"] for r in self.results], [False,False])
        self.assertEqual(self.results[-1]["result"]["error"],"read_timeout")

    def test_stale_reply_never_permits_a_fresh_mutation_under_the_same_intent(self):
        req = self.send("create",self.create)
        self.revision += 1
        self.respond(req)
        self.assertTrue(self.results[0]["result"]["unknownResult"])
        self.assertEqual(self.results[0]["result"]["error"],"stale_completion")
        self.assertFalse(self.broker.uncertain)
