"""Synthetic policy files and Qt broker only; never modify the live policy."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from kuro_launcher.tool_policy_settings import ToolPolicySettings, CATALOG, validate_change
from kuro_launcher.qt_web_protocol import RequestBroker, CONTRACT, requires_confirmation
from kuro_launcher.qt_web_adapter import QtOwnerAdapter
from web_candidate_fixtures import ChatFixture

ROOT = Path(__file__).resolve().parents[1]


class ToolSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = ROOT / '.tmp/g2-tool-tests'
        directory.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'tool_policy.json'
        self.original = (ROOT / 'Open-LLM-VTuber/tool_policy.json').read_bytes()
        self.path.write_bytes(self.original)
        self.store = ToolPolicySettings(self.path)
        self.name = 'kuro-web::search_web'

    def payload(self, enabled=False, name=None):
        return {'name': name or self.name, 'enabled': enabled, 'expectedDigest': self.store.read()['digest']}

    def test_view_without_a_live_client_never_falls_back_to_the_primary_inventory(self):
        from kuro_launcher.qt_controller import QtLauncherController
        controller = QtLauncherController.__new__(QtLauncherController)
        controller._post_llm_launcher = Mock(return_value={"ok":True, "client_uid":"other", "tools":[]})
        self.assertEqual(controller._tool_inventory(""), {"error":"no_active_session"})
        controller._post_llm_launcher.assert_not_called()
        self.assertEqual(controller._tool_inventory("target"), {"error":"tool_context_changed"})
        controller._post_llm_launcher.assert_called_once_with(
            "/launcher/tool-inventory", {"target_client_uid":"target", "settings_view":True})

    def test_inactive_character_needs_no_restart_and_cannot_use_global_policy_alone(self):
        from open_llm_vtuber.routes import _tool_access
        context = Mock(tool_manager=None, tool_executor=None)
        role = context.character_config
        role.conf_uid, role.character_name = "third", "New character"
        basic = role.agent_config.agent_settings.basic_memory_agent
        for enabled, servers, state in (
            (False, ["kuro-web"], "disabled"), (True, [], "unselected"),
            (True, ["kuro-web"], "unavailable"),
        ):
            basic.use_mcpp, basic.mcp_enabled_servers = enabled, servers
            access = _tool_access(context)
            self.assertEqual(access, {"actor":"third", "name":"New character", "state":state})
            result = self.store.read({"access":access, "tools":[], "services":{}})
            self.assertTrue(any(row["enabled"] for row in result["tools"]))
            self.assertFalse(any(row["allowed"] for row in result["tools"]))
            self.assertFalse(result["confirmation_available"])
            if state != "unavailable":
                self.assertFalse(result["restart_required"])
        context.tool_manager, context.tool_executor = Mock(), Mock()
        self.assertEqual(_tool_access(context)["state"], "ready")

    def test_all_registered_disable_restore_preserves_modes_constraints_and_reload_contract(self):
        original = json.loads(self.original)
        self.assertGreaterEqual(len(CATALOG), 24)
        # Labels can also exist for tools discovered from an authorized owner.
        self.assertLessEqual(set(original['tools']), set(CATALOG))
        for name in set(CATALOG) - set(original['tools']):
            self.assertIn(name.split('::', 1)[0], original['owner_services'])
        with patch.dict(os.environ, KURO_TOOL_POLICY_PATH=str(self.path)):
            prior_runtime = ToolPolicy.load_default()
            for name in original['tools']:
                disabled = self.store.update(self.payload(False, name), confirmed=True)
                self.assertFalse(ToolPolicy.load_default().check(name, {}).allowed)
                self.assertEqual(ToolPolicy.load_default().check(name, {}).reason_code, 'tool_disabled')
                restored = self.store.update(self.payload(True, name), confirmed=True)
                decision = ToolPolicy.load_default().check(name, {})
                self.assertEqual(decision, prior_runtime.check(name, {}))
                self.assertEqual(decision.allowed, original['tools'][name]['mode'] in ('read_only', 'actor_space'))
                if original['tools'][name]['mode'] == 'confirm':
                    self.assertEqual(decision.reason_code, 'confirmation_required')
                self.assertEqual(restored['runtime_adoption'], 'UNVERIFIED')
                self.assertTrue(restored['restart_required'])
                self.assertNotEqual(restored['digest'], disabled['digest'])
            self.store.update(self.payload(False), confirmed=True)
            self.assertTrue(prior_runtime.check(self.name, {}).allowed)  # no fake hot adoption
            self.assertFalse(ToolPolicy.load_default().check(self.name, {}).allowed)
        current = json.loads(self.path.read_bytes())
        for row in current['tools'].values(): row.pop('enabled', None)
        self.assertEqual(current, original)

    def test_false_and_invalid_enabled_fail_closed_including_legacy_alias(self):
        for value in (0, 1, 'true', None, [], {}):
            policy = json.loads(self.original)
            policy['tools'][self.name]['enabled'] = value
            self.assertFalse(ToolPolicy(policy).check(self.name, {}).allowed)
        policy = json.loads(self.original)
        policy['tools']['search_web'] = {'mode': 'read_only', 'enabled': False}
        self.assertFalse(ToolPolicy(policy).check(self.name, {}).allowed)
        self.assertFalse(ToolPolicy(policy).check('unknown::tool', {}).allowed)

    def test_original_argument_guards_survive_disable_and_restore(self):
        for name, arguments in (
            ('kuro-web::fetch_content', {'url':'http://127.0.0.1/private'}),
            ('kuro-mail::mail.list_unread', {'include_spam_trash':True})):
            self.store.update(self.payload(False,name), confirmed=True)
            self.store.update(self.payload(True,name), confirmed=True)
            self.assertFalse(ToolPolicy(json.loads(self.path.read_bytes())).check(name, arguments).allowed)
        name = 'omi-search::omi_ask'
        observed = {'tools': [{'name': name, 'service': 'omi-search', 'allowed': True}]}
        with self.assertRaisesRegex(ValueError, 'unknown_tool'):
            self.store.update(self.payload(False,name), confirmed=True)
        self.store.update(self.payload(False,name), confirmed=True, inventory=observed)
        self.assertFalse(ToolPolicy(json.loads(self.path.read_bytes())).check(name, {}).allowed)
        self.store.update(self.payload(True,name), confirmed=True, inventory=observed)
        self.assertTrue(ToolPolicy(json.loads(self.path.read_bytes())).check(name, {'refresh_if_missing':True}).allowed)

    def test_cas_acl_atomic_failure_and_unconfirmed_preserve_original(self):
        change = self.payload()
        with self.assertRaises(PermissionError): self.store.update(change)
        self.assertEqual(self.path.read_bytes(), self.original)
        with patch('kuro_launcher.tool_policy_settings.os.replace', side_effect=PermissionError('synthetic ACL deny')):
            with self.assertRaises(PermissionError): self.store.update(change, confirmed=True)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ['tool_policy.json'])
        self.store.update(change, confirmed=True)
        saved = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'stale_digest'):
            self.store.update({**change,'enabled':True}, confirmed=True)
        self.assertEqual(self.path.read_bytes(), saved)

    @unittest.skipUnless(os.name == "nt", "Windows delete-on-close")
    def test_policy_writer_holds_delete_on_close_handle_until_publish(self):
        lock = self.path.with_name(self.path.name + ".settings.lock")
        original = os.open
        flags_seen = []

        def observe(path, flags, *args, **kwargs):
            if Path(path) == lock:
                flags_seen.append(flags)
            return original(path, flags, *args, **kwargs)

        with patch.object(os, "open", side_effect=observe), patch.object(
            os, "replace", side_effect=OSError("simulated failure")
        ), self.assertRaises(OSError):
            self.store.update(self.payload(), confirmed=True)
        self.assertTrue(flags_seen[0] & os.O_TEMPORARY)
        self.assertFalse(lock.exists())
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_unknown_elevation_corrupt_and_lock_conflict_rejected(self):
        for extra in ({'mode':'read_only'}, {'enabled':1}, {'name':'malformed'}, {'confirmed':True}):
            with self.assertRaises(ValueError): validate_change({**self.payload(), **extra})
        with self.assertRaises(ValueError):
            self.store.update(self.payload(name="other::tool"), confirmed=True, inventory={"tools":[]})
        change = self.payload()
        lock = self.path.with_name(self.path.name+'.settings.lock')
        lock.write_bytes(b'synthetic-other-owner')
        with self.assertRaises(FileExistsError): self.store.update(change, confirmed=True)
        self.assertEqual(lock.read_bytes(), b'synthetic-other-owner')
        lock.unlink()
        for raw in (b'{bad',b'{"tools":{},"tools":{}}'):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError): self.store.read()
            with self.assertRaises(ValueError): self.store.update(change, confirmed=True)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_real_qt_broker_confirmation_cancel_persist_and_get_readback(self):
        controller = Mock()
        controller.read_tool_policy_summary.side_effect = lambda uid: self.store.read()
        controller.update_tool_policy.side_effect = lambda p,uid:self.store.update(p, confirmed=True)
        adapter = QtOwnerAdapter(controller, ChatFixture(), lambda work,done:done(work()), window_action=Mock())
        responses=[]; confirm=Mock(return_value=False)
        broker=RequestBroker(adapter,confirm,responses.append)
        sequence=0
        def send(method,payload):
            nonlocal sequence
            sequence+=1
            broker.submit(json.dumps({'contract':CONTRACT,'id':f't{sequence}', 'expected':adapter.identity(),
                                      'method':method,'payload':payload}))
            return responses[-1]['result']
        before=send('getTools',{})
        self.assertTrue(before['ok'])
        self.assertCountEqual([row['name'] for row in before['tools']], json.loads(self.original)['tools'].keys())
        payload={'name':self.name,'enabled':False,'expectedDigest':before['digest']}
        self.assertTrue(requires_confirmation('updateToolPolicy',payload))
        self.assertTrue(send('updateToolPolicy',payload)['cancelled'])
        self.assertEqual(self.path.read_bytes(),self.original)
        controller.update_tool_policy.assert_not_called()
        confirm.return_value=True
        written=send('updateToolPolicy',payload)
        self.assertTrue(written['persisted'])
        read=send('getTools',{})
        self.assertEqual(written['digest'],read['digest'])
        self.assertFalse(next(r for r in read['tools'] if r['name']==self.name)['enabled'])
        self.assertEqual(confirm.call_count,2)


if __name__ == '__main__': unittest.main()
