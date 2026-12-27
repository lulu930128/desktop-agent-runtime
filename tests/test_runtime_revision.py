"""Use disposable files and real Python/Node checksums for owner adoption."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from kuro_launcher.config import read_chat_speech_settings, set_pet_enabled, update_chat_speech_settings
from kuro_launcher.runtime_revision import STARTUP, adoption, hot_settings, inventory, revision, source_revision

ROOT = Path(__file__).resolve().parents[1]


class RuntimeRevisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in ("KURO_MEMORY_ENCODER_DIR", "KURO_MEMORY_RERANKER_DIR"):
            os.environ.pop(key, None)

    def write(self, name, value="value"):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")
        return target

    def test_periodic_and_full_match_even_without_change_notifications(self):
        import time
        cache = {}
        def compare():
            metrics = {}
            current = inventory(self.root, cache=cache, metrics=metrics)
            self.assertEqual(current, inventory(self.root))
            return current, metrics

        small = self.write("kuro_dpapi.py", "old")
        large = self.write("pet-electron/src/large.js", "a" * (1024 * 1024))
        self.write("Open-LLM-VTuber/src/open_llm_vtuber/mcpp/shared.py")
        self.write("kuro_launcher.settings.yaml", "pet_enabled: true")
        self.write("projects/user-" + "1" * 32 + "/pending-" + "2" * 32 + ".yaml")
        self.write("Open-LLM-VTuber/characters/actor.yaml", "character_config: {default_project_id: first}")
        time.sleep(.04)  # beyond the native timestamp tick
        before, metrics = compare()
        self.assertEqual(metrics["conversation"]["shared"], 1)
        self.assertEqual(metrics["core"]["shared"], 1)
        _, warm = compare()
        self.assertGreater(warm["profiles"]["yamlHits"], 0)
        if os.name == "nt" and small in cache:
            self.assertGreater(warm["launcher"]["hits"], 0)
        for path in (small, large):
            info = path.stat()
            path.write_bytes(b"z" * info.st_size)
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        after, _ = compare()
        self.assertEqual({k for k in before if before[k] != after[k]}, {"launcher", "core", "mail", "pet"})
        self.write("kuro_launcher.settings.yaml", "pet_enabled: false")
        self.assertEqual(after, compare()[0])
        renamed = large.rename(large.with_name("renamed.js"))
        self.assertNotEqual(after["pet"], compare()[0]["pet"])
        self.assertNotIn(large, cache)
        renamed.unlink()
        self.assertNotEqual(after["pet"], compare()[0]["pet"])
        opener = Path.open
        def denied(path, *args, **kwargs):
            if path == small:
                raise PermissionError
            return opener(path, *args, **kwargs)
        with patch.object(Path, "open", denied):
            denied_result, _ = compare()
            self.assertTrue(all(denied_result[name] is None for name in ("launcher", "core", "mail")))
        self.assertEqual(after["launcher"], compare()[0]["launcher"])

    def test_full_read_bypasses_cache_and_unreliable_metadata_is_never_reused(self):
        path = self.write("launcher_qt.py", "one")
        cache = {}
        with patch("kuro_launcher.runtime_revision._stamp_for_cache", return_value=(1,)):
            before = inventory(self.root, cache=cache)
            path.write_bytes(b"two")
            self.assertNotEqual(before, inventory(self.root))
        with patch("kuro_launcher.runtime_revision._stamp_for_cache", return_value=None):
            self.assertEqual(inventory(self.root, cache=cache), inventory(self.root))
            self.assertNotIn(path, cache)

    def test_covered_inputs_and_private_exclusions(self):
        pin = "b" * 64
        self.write("kuro_launcher/qt_web_release.py", f"fingerprint='{pin}'")
        previous = inventory(self.root)
        for group, name in (
            ("launcher", "kuro_launcher/agent_profiles.py"), ("launcher", "kuro_launcher.settings.yaml"),
            ("qtBundle", f"assets/qt-owner/{pin}/index.html"),
            ("profiles", "Open-LLM-VTuber/prompts/synthetic/examples.jsonl"),
            ("profiles", "Open-LLM-VTuber/characters/actor.yaml"),
            ("profiles", "desktop_agents.yaml"), ("profiles", "projects/space/tool.txt"),
            ("profiles", "Open-LLM-VTuber/conversation_strategies.json"),
            ("tools", "Open-LLM-VTuber/local_mcp/custom.py"),
            ("conversation", "Open-LLM-VTuber/src/open_llm_vtuber/agent/current.py"),
            ("bridge", "bridges/deeplx_bridge.py"), ("core", "kuro_core_service.py"),
            ("core", "kuro_core/schedule.py"), ("pet", "pet-electron/renderer-dist/assets/pet.css"),
            ("pet", "pet-electron/renderer-dist/index.html"),
            ("presentation", "Open-LLM-VTuber/live2d-models/new/face.moc3"),
            ("presentation", "Open-LLM-VTuber/live2d-models/new/textures/ふたり.png"),
            ("presentation", "Open-LLM-VTuber/live2d-models/new/expressions/happy.exp3.json"),
        ):
            self.write(name)
            new = inventory(self.root)
            self.assertEqual([k for k in new if new[k] != previous[k]], [group], name)
            previous = new
        for name in ("local_state/agent-work/workspace.sqlite3", "Open-LLM-VTuber/conf.launcher_runtime.yaml",
                     "Open-LLM-VTuber/memories/actor.json", "Open-LLM-VTuber/chat_history/user.json",
                     "pet-electron/renderer-dist/assets/pet.js.map",
                     f"assets/qt-owner/{'a' * 64}/index.html"):
            self.write(name)
        self.assertEqual(inventory(self.root), previous)

    def test_live_settings_and_preferences_do_not_require_restart(self):
        config = self.write("kuro_launcher.settings.yaml", "\ufeff# keep\nstartup_profile: {auto_start: true}\n"
                            "network: {tts: {voices: {kuro: kuro}}}\n")
        self.write("Open-LLM-VTuber/tool_policy.json", '{"default_mode":"blocked"}')
        before = source_revision(self.root)
        hot = hot_settings(self.root)
        set_pet_enabled(config, False)
        from kuro_launcher.config import read_voice_controls, update_voice_controls
        update_voice_controls(config, "kuro", {"seed": 42}, read_voice_controls(config, "kuro")["revision"])
        update_chat_speech_settings(config, {"locale": "en-US", "policy": "brief", "route": "dual_lane"},
                                    read_chat_speech_settings(config)["revision"])
        self.write("Open-LLM-VTuber/tool_policy.json", '{"tools":{}}')
        self.write("projects/alpha/tts_pronunciation.json", "[]")
        updated = hot_settings(self.root)
        self.assertTrue(all(value and hot[key] != value for key, value in updated.items()))
        self.assertEqual(before, source_revision(self.root))
        self.write("kuro_launcher.settings.yaml", "startup_profile: {auto_start: false}\n")
        self.assertNotEqual(before, source_revision(self.root))

    def test_enabled_model_replacement_and_explicit_disable(self):
        previous = inventory(self.root)
        folder = "Open-LLM-VTuber/models/retrieval/companion-e8f8c211/"
        self.write(folder + "tokenizer.json", "{}")
        self.assertEqual(previous, inventory(self.root))
        model = self.write(folder + "model_quint8_avx2.onnx", "a" * (1024 * 1024))
        loaded = inventory(self.root)
        self.assertNotEqual(previous["retrieval"], loaded["retrieval"])
        replacement = self.write(folder + "new", "b" * (1024 * 1024))
        os.replace(replacement, model)
        self.assertNotEqual(loaded["retrieval"], inventory(self.root)["retrieval"])
        os.environ["KURO_MEMORY_ENCODER_DIR"] = ""
        self.assertEqual(previous, inventory(self.root))

    def test_electron_and_launcher_byte_framing_and_old_boot(self):
        self.write("pet-electron/src/main.js")
        self.write("pet-electron/renderer-dist/shaders/example.vert")
        self.write("Open-LLM-VTuber/live2d-models/角色/猫.png", "sample")
        expected = inventory(self.root, ("pet", "presentation"))
        command = 'process.stdout.write(JSON.stringify(require(process.argv[1]).bootInputs(process.argv[2])))'
        boot = json.loads(subprocess.check_output([
            "node", "-e", command, str(ROOT / "pet-electron/src/main-process/boot-inputs"), str(self.root)
        ]))
        self.assertEqual(expected, boot)
        self.write("pet-electron/src/main.js", "new")
        self.assertNotEqual(inventory(self.root)["pet"], boot["pet"])

    def test_component_evidence_is_independent_and_unknown_is_not_a_match(self):
        initial = {key: "a" * 16 for key in STARTUP}
        opts = dict(llm=dict(boot_inputs=initial), core=dict(bootInputs=initial), mail=initial["mail"],
                    pet=dict(bootInputs=initial), bridge=dict(ownership="owned", revision=initial["bridge"]))
        aligned = adoption(initial, initial, **opts)
        self.assertEqual(aligned["state"], "aligned")
        self.assertEqual(aligned["diskRevision"], revision(initial))
        self.assertEqual(adoption(initial, initial, **dict(opts, mail=None))["owners"]["mail"]["state"], "unknown")
        self.assertEqual(adoption(initial, initial, **dict(opts, mail=None), disabled={"mail"})["state"], "aligned")
        opts["core"] = {}
        opts["bridge"] = {"ownership": "unowned", "revision": initial["bridge"]}
        unknown = adoption(initial, initial, **opts)
        self.assertEqual(unknown["state"], "unverified")
        self.assertEqual(unknown["owners"]["bridge"]["state"], "external")
        self.assertEqual(unknown["owners"]["core"]["state"], "unknown")
        opts["core"] = dict(bootInputs=dict(initial, core="c" * 16))
        self.assertEqual(adoption(initial, initial, **opts)["state"], "pending")
        disk = dict(initial, core="c" * 16)
        pending = adoption(initial, disk, **opts)
        self.assertEqual(pending["changedSinceLaunch"], ["core"])
        self.assertEqual(pending["owners"]["core"]["state"], "match")
        self.assertEqual(pending["state"], "pending")

    def test_status_privacy_and_expanded_roster(self):
        from kuro_launcher.qt_control import status_frame
        marker = "do not forward"
        actor = dict(agent_id="a", client_uid=marker, arguments=marker,
                     model="qwen2.5:7b", engine="OllamaLLM", provider="ollama_llm", local_only=True,
                     persona={"name": marker, "content_digest": "c" * 64},
                     local_evidence=dict(state="ollama_catalog",digest="9"*64, private=marker),
                     voice=marker, policy_revision="d" * 64)
        llm = dict(agents=[actor] * 160, default_persona=marker, api_key=marker,
                   history_retrieval={"encoder": dict(state="pending", path=marker)})
        inputs = inventory(self.root)
        info = adoption(inputs, inputs, llm=llm, core={}, pet={}, bridge={})
        self.assertNotIn(marker, json.dumps(info))
        self.assertTrue(info["sessions"][0]["localOnly"])
        self.assertEqual(info["sessions"][0]["localEvidence"], dict(state="ollama_catalog", digest="9"*16))
        self.assertEqual(info["sessions"][0]["policy"], "d" * 16)
        self.assertEqual(info["retrieval"]["encoder"]["state"], "pending")
        frame = json.loads(status_frame(dict(boot="abc", adoption=info)))
        self.assertNotIn("sessions", frame["adoption"])
        self.assertEqual(frame["adoption"]["sessionCount"], 160)
        self.assertTrue(frame["adoption"]["detailsOmitted"])
