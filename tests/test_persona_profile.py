"""Exercise the Qt adapter, lifecycle and generated file against synthetic transport."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import yaml
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.qt_web_adapter import QtOwnerAdapter
from kuro_launcher.runtime_lifecycle import RuntimeLifecycle

ROOT = Path(__file__).resolve().parents[1]
MOD = "kuro_launcher.qt_controller."


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "generated.yaml"
        self.old = b"character_config:\r\n  conf_uid: kuro_01\r\n"
        self.path.write_bytes(self.old)
        c = self.c = QtLauncherController.__new__(QtLauncherController)
        v = ROOT / "Open-LLM-VTuber"
        # Runtime character YAML is private. Use the tracked persona packages
        # with disposable identities so a clean checkout exercises the same path.
        characters = root / "characters"
        characters.mkdir()
        for stem, name, package in [("kuro", "Kuro", "kuro"), ("yumi", "Yuki／雪雪", "yuki")]:
            role = dict(conf_uid=stem + "_01", conf_name=stem, character_name=name,
                        live2d_model_name=stem, persona_package_path=f"prompts/persona/{package}/manifest.yaml")
            (characters / f"{stem}.yaml").write_text(
                yaml.safe_dump(dict(character_config=role)), encoding="utf-8"
            )
        c.cfg = NS(
            root=root,
            characters_dir=characters,
            open_llm_dir=v,
            runtime_conf_path=self.path,
            tts_mode="central",
            voice_ids={"yumi": "yuki"},
            openai_models=["old", "new"],
            llm_url="http://fixture",
            llm_port=1,
            bridge_port=2,
            tts_port=3,
            llm_host="localhost",
            bridge_host="localhost",
            tts_host="localhost",
            startup_character="kuro",
            startup_project="old",
            projects_dir=root,
        )
        for key in (
            "bridge_translate_url llm_provider_env llm_default_provider openai_model_env "
            "openai_default_model openai_temp_env openai_inject_key_env openai_api_key_env "
            "openai_fallback_key_env"
        ).split():
            setattr(c.cfg, key, "fixture")
        (root / "launcher_qt.py").touch()
        c.lifecycle = RuntimeLifecycle(root, Mock())
        c.lifecycle.phase, c.lifecycle.desired_running = "ready", True
        c.current_run_id, c.llm_model, c.thinking_power = "original", "old", "normal"
        c.log = c.start_desktop_services = c._preload_profile_voice = (
            c._check_voice_capability
        ) = Mock()
        c.start_preferred_pet = Mock(return_value={})
        projects = [
            NS(path=root / key, project_id=key, display_name=key)
            for key in ("old", "desktop-agent-runtime")
        ]
        self.status = dict(can_hot_switch=True, target_client_uid="a")
        self.role = dict(
            conf_uid="yumi_01",
            active_project_id="desktop-agent-runtime",
            persona_package_path="prompts/persona/yuki/manifest.yaml",
        )
        for name, value in dict(
            list_project_definitions=Mock(return_value=projects),
            validate_profile_assets=Mock(return_value=([], [])),
            port_is_open=Mock(return_value=True),
            build_runtime_conf=Mock(
                return_value=({"character_config": self.role}, self.role)
            ),
            http_get_json=Mock(side_effect=lambda *a, **kw: self.status),
            http_post_json=Mock(side_effect=self.reject),
        ).items():
            p = patch(MOD + name, value)
            p.start()
            self.addCleanup(p.stop)
        c.reload_profiles()
        self.before = self.selection()
        self.adapter = QtOwnerAdapter.__new__(QtOwnerAdapter)
        self.adapter.controller = c

    def selection(self):
        c = self.c
        return (
            c.selected_character_key,
            c.selected_project_key,
            c.llm_model,
            c.thinking_power,
            c.current_run_id,
        )

    def apply(self):
        c = self.c
        return self.adapter._owned_call(
            "applyProfile",
            dict(
                _character_key=c._find_startup_character_key("yumi"),
                _project_key=c._find_startup_project_key("desktop-agent-runtime"),
                model="new",
                thinking_power="deep",
            ),
            {},
        )

    def reject(self, url, payload, **kwargs):
        self.assertIn(b"yumi_01", self.path.read_bytes())
        self.status["last_switch"] = dict(
            request_id=payload["request_id"], state="rejected"
        )
        raise RuntimeError("synthetic rejection")

    def assert_preserved(self):
        self.assertEqual(self.selection(), self.before)
        self.assertEqual(self.c.lifecycle.phase, "ready")
        self.assertEqual(self.path.read_bytes(), self.old)
        self.c.reload_profiles()
        self.assertEqual(self.c.selected_character().conf_uid, "kuro_01")
        self.assertEqual(
            yaml.safe_load(self.path.read_bytes())["character_config"]["conf_uid"],
            "kuro_01",
        )

    def test_rejected_then_accepted(self):
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assert_preserved()
        with patch(MOD + "http_post_json", return_value={"ok": True}):
            self.assertTrue(self.apply()["ok"])
        self.assertEqual(self.c.selected_character().character_name, "Yuki／雪雪")
        self.assertEqual(
            self.c.selected_character().persona_package_path,
            self.role["persona_package_path"],
        )
        self.assertIn(b"yumi_01", self.path.read_bytes())

    def test_invalid_preflight_never_writes(self):
        self.role["persona_package_path"] = "absent.yaml"
        with (
            patch(MOD + "write_runtime_conf") as write,
            self.assertRaises(RuntimeError),
        ):
            self.apply()
        write.assert_not_called()
        self.assert_preserved()

    def test_timeout_requires_correlated_terminal_status(self):
        with patch(MOD + "http_post_json", side_effect=TimeoutError) as post:
            with self.assertRaisesRegex(RuntimeError, "unknown"):
                self.apply()
            self.assertFalse(self.c.reconcile_profile_effect())
            self.assertIn(b"yumi_01", self.path.read_bytes())
            self.status["last_switch"] = dict(
                request_id=post.call_args.args[1]["request_id"], state="rejected"
            )
            self.assertTrue(self.c.reconcile_profile_effect())
            post.assert_called_once()
        self.assert_preserved()

    def test_lost_success_receipt_reads_both_effective_digests(self):
        def adopted(url, payload, **kwargs):
            self.status["last_switch"] = dict(
                request_id=payload["request_id"],
                state="adopted",
                content_digest="backend",
            )
            for prefix in ("", "default_"):
                self.status[prefix + "persona"] = dict(content_digest="backend")
                self.status[prefix + "conf_uid"] = "yumi_01"
                self.status[prefix + "active_project_id"] = "desktop-agent-runtime"
            raise TimeoutError

        with patch(MOD + "http_post_json", side_effect=adopted) as post:
            self.assertTrue(self.apply()["ok"])
            post.assert_called_once()
        self.assertIn(b"yumi_01", self.path.read_bytes())

    def cold(self, exited):
        c = self.c
        c.cfg.logs_dir = self.path.parent
        c.stop_profile = c.core_runtime = Mock()
        c._wait_for_port_closed = Mock(return_value=(True, "closed"))
        c._wait_for_service_ready = Mock(return_value=(False, "late"))
        proc = Mock()
        proc.popen.pid = 59
        proc.popen.poll.return_value = 1 if exited else None
        with (
            patch(MOD + "start_llm", return_value=proc),
            patch(MOD + "get_listening_pid_windows", return_value=None),
            patch(MOD + "port_is_open", side_effect=lambda host, port, *a: port == 2),
        ):
            with self.assertRaisesRegex(RuntimeError, "late"):
                self.apply()

    def test_cold_exited_restores_file(self):
        self.cold(True)
        self.assertEqual(self.path.read_bytes(), self.old)
        self.assertEqual(self.selection(), self.before)

    def publish(self, generation, actor="yumi_01", pid=59):
        self.status.update(
            backend_pid=pid, profile_owner=str(pid), switches_in_flight=[]
        )
        for prefix in ("", "default_"):
            self.status[prefix + "profile_id"] = generation
            self.status[prefix + "conf_uid"] = actor
            self.status[prefix + "active_project_id"] = "desktop-agent-runtime"
            self.status[prefix + "persona"] = dict(content_digest="effective")

    def test_cold_live_late_adoption(self):
        self.cold(False)
        self.assertFalse(self.c.reconcile_profile_effect())
        self.publish(yaml.safe_load(self.path.read_bytes())["launcher_profile_id"])
        self.assertTrue(self.c.reconcile_profile_effect())
        self.assertEqual(self.c.selected_character().conf_uid, "yumi_01")
        self.assertEqual(self.c.lifecycle.phase, "ready")

    def test_evicted_receipt_restarted_owner_and_pending(self):
        self.publish("old-generation", "kuro_01")

        def timeout(*args, **kwargs):
            self.status = dict(self.status, switches_in_flight=["in-flight"])
            raise TimeoutError

        with patch(MOD + "http_post_json", side_effect=timeout) as post:
            with self.assertRaisesRegex(RuntimeError, "unknown"):
                self.apply()
            self.assertFalse(self.c.reconcile_profile_effect())
            self.publish(post.call_args.args[1]["request_id"], pid=60)
            self.assertTrue(self.c.reconcile_profile_effect())
            self.assertEqual(self.c.selected_character().conf_uid, "yumi_01")
            post.assert_called_once()

    def test_missing_receipt_requires_settlement_before_rollback(self):
        self.publish("old-generation", "kuro_01")
        requests = []

        def post(url, payload, **kwargs):
            requests.append(payload)
            if len(requests) <= 2:
                raise TimeoutError
            return dict(self.status, settled_request_id=payload["request_id"])

        with patch(MOD + "http_post_json", side_effect=post):
            with self.assertRaisesRegex(RuntimeError, "unknown"):
                self.apply()
            self.assertIn(b"yumi_01", self.path.read_bytes())
            self.assertTrue(self.c.reconcile_profile_effect())
        self.assertEqual(
            [p.get("action") for p in requests], [None, "settle", "settle"]
        )
        self.assertEqual(len({p["request_id"] for p in requests}), 1)
        self.assert_preserved()

    def test_empty_pending_then_late_post_wins_before_settlement(self):
        self.publish("old-generation", "kuro_01")

        def post(url, payload, **kwargs):
            if payload.get("action") != "settle":
                raise TimeoutError
            self.publish(payload["request_id"])
            return dict(self.status, settled_request_id=payload["request_id"])

        with patch(MOD + "http_post_json", side_effect=post):
            with self.assertRaisesRegex(RuntimeError, "unknown"):
                self.apply()
            self.assertTrue(self.c.reconcile_profile_effect())
        self.assertEqual(
            yaml.safe_load(self.path.read_bytes())["launcher_profile_id"],
            self.status["profile_id"],
        )
        self.assertEqual(self.c.selected_character().conf_uid, self.status["conf_uid"])

    def test_concurrent_file_error_survives_pending_reconciliation(self):
        with patch(MOD + "http_post_json", side_effect=TimeoutError) as post:
            with self.assertRaisesRegex(RuntimeError, "unknown"):
                self.apply()
            self.path.write_bytes(b"concurrent")
            self.status["last_switch"] = dict(
                request_id=post.call_args.args[1]["request_id"], state="rejected"
            )
            with self.assertRaisesRegex(RuntimeError, "changed concurrently"):
                self.apply()
            self.assertEqual(self.path.read_bytes(), b"concurrent")
            post.assert_called_once()
