"""Real Qt host port with synthetic Central Voice, Pet and Launcher preferences."""
import base64
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import test_chat_speech_settings_qt as fixture
from kuro_launcher import config, agent_profiles, voice_client

VALUES = dict(speed_factor=1.0, fragment_interval=.3, top_k=5, top_p=1., temperature=1.,
              repetition_penalty=1.35, seed=-1, text_split_method="cut5")


def resolve(url, voice, settings, language="ja", speed=1.2):
    overrides = {"speed_factor": speed} if settings is None else settings
    return dict(identity=dict(voice=voice, reference=dict(id=voice+"-default-v1"), service_version="fixture"),
                effective={**VALUES, **overrides}, sources={}, language=language, decoder="batch")


def capabilities(url):
    return dict(contract="voice-controls-v1", fixed={"batch_size": 1}, unsupported={"pitch": "no_native_control"},
                fields={k: dict(type="number", minimum=0, maximum=100) for k in VALUES},
                voices={v:dict(defaults=resolve(url, v, {}), presets={"practice": {"speed_factor": .9}})
                        for v in ("kuro", "yuki")})


class VoicePortTests(unittest.TestCase):
    setUpClass = classmethod(fixture.ChatSpeechPortTests.setUpClass.__func__)
    call = fixture.ChatSpeechPortTests.call

    def setUp(self):
        fixture.ChatSpeechPortTests.setUp(self)
        self.path.write_text("network: {tts: {voices: {kuro: kuro, yumi: yuki}}}\nother: 42\n", encoding="utf8")
        self.c = self.owner.controller
        self.c.cfg.voice_ids = {"kuro":"kuro", "yumi":"yuki"}
        self.c.cfg.voice_url = "http://fixture.invalid"
        self.c.character_records = {v:SimpleNamespace(conf_uid=v+"_01", yaml_path=Path(v+".yaml"))
                                    for v in self.c.cfg.voice_ids}
        self.owner.chat_client.conf_uid = "kuro_01"
        self.c.focused_actor = lambda: self.owner.chat_client.conf_uid
        self.c.pet_playback = Mock(return_value=dict(ok=True, busy=False, connected=True, preview="ended",
                                                     instanceId="pet", revision=1))
        self.enterContext(patch.object(agent_profiles, "voice_defaults", return_value=("ja",1.2)))
        self.caps = self.enterContext(patch.object(voice_client, "capabilities", side_effect=capabilities))
        self.resolve = self.enterContext(patch.object(voice_client, "resolve", side_effect=resolve))
        self.tts = self.enterContext(patch.object(voice_client, "synthesize_with_receipt",
            return_value=(b"synthetic", {**resolve("", "kuro", {"seed":42}), "actual_seed":42})))

    def enterContext(self, manager):
        self.addCleanup(manager.stop)
        return manager.start()

    def params(self, settings):
        state = self.call("getVoiceControls")
        self.assertTrue(state["ok"], state)
        return dict(actor=state["actor"], expectedRevision=state["revision"], settings=settings)

    def test_isolated_read_write_reset_and_legacy(self):
        old = self.path.read_bytes()
        initial = self.call("getVoiceControls")
        self.assertTrue(initial["ok"], initial)
        self.assertIsNone(initial["settings"])
        self.assertEqual(initial["capabilities"]["reference"], "kuro-default-v1")
        self.assertEqual(initial["receipt"]["effective"]["speed_factor"], 1.2)
        self.assertEqual(self.path.read_bytes(), old)
        payload = self.params(dict(speed_factor=.85, seed=42))
        result = self.call("updateVoiceControls", payload)
        self.assertTrue(result["persisted"])
        self.assertEqual(self.call("updateVoiceControls", payload)["error"], "voice_revision_changed")
        self.owner.chat_client.conf_uid = "yumi_01"
        second = self.call("getVoiceControls")
        self.assertIsNone(second["settings"])
        self.assertEqual(second["voice"], "yuki")
        self.assertEqual(second["capabilities"]["reference"], "yuki-default-v1")
        self.assertTrue(self.call("updateVoiceControls", self.params({}))["ok"])
        self.assertEqual(config.read_voice_controls(self.path, "kuro")["settings"], payload["settings"])
        self.assertEqual(config.read_voice_controls(self.path, "yumi")["settings"], {})
        self.assertTrue(self.call("updateVoiceControls", self.params(None))["ok"])
        self.assertIsNone(config.read_voice_controls(self.path, "yumi")["settings"])
        self.assertIn("other: 42", self.path.read_text(encoding="utf8"))
        self.tts.assert_not_called()

    def test_preview_only_sends_draft_to_central_and_audio_to_pet(self):
        old = self.path.read_bytes()
        data = self.params({"seed":42})
        receipt = self.call("previewVoiceControls", data)
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual(receipt["receipt"]["actual_seed"], 42)
        self.assertEqual(self.tts.call_args.kwargs["settings"], {"seed":42})
        command = self.c.pet_playback.call_args.args[0]
        self.assertEqual(command["action"], "preview-controls")
        self.assertEqual(base64.b64decode(command["audio"]), b"synthetic")
        self.assertNotIn("audio", str(receipt))
        self.assertEqual(self.path.read_bytes(), old)

    def test_invalid_and_cross_actor_cannot_dispatch(self):
        old = self.path.read_bytes()
        payload = self.params({})
        self.resolve.reset_mock()
        for change in [dict(actor="yumi_01"), dict(settings={"top_k":True}),
                       dict(settings={"pitch":2}), dict(settings={"reference_id":"../private"}),
                       dict(settings={"speed_factor":1.8}), dict(audio="external")]:
            for method in ("previewVoiceControls","updateVoiceControls","resolveVoiceControls"):
                self.assertFalse(self.call(method, {**payload, **change})["ok"])
        self.tts.assert_not_called()
        self.resolve.assert_not_called()
        self.assertEqual(self.path.read_bytes(), old)

    def test_busy_and_unknown_never_retry_or_fall_back(self):
        payload = self.params({"seed":42})
        self.tts.side_effect = HTTPError("fixture",429,"private",{},None)
        self.assertEqual(self.call("previewVoiceControls", payload)["error"], "voice_busy")
        self.assertEqual(self.tts.call_count, 1)
        self.assertEqual(self.c.pet_playback.call_count, 1)
        self.caps.side_effect = ValueError("private-path")
        result = self.call("getVoiceControls")
        self.assertFalse(result["ok"])
        self.assertNotIn("private", str(result))

    def test_failed_resolve_never_writes(self):
        payload = self.params({"reference_id":"yuki-default-v1"})
        old = self.path.read_bytes()
        self.resolve.side_effect = HTTPError("fixture",400,"invalid_reference",{},None)
        self.assertFalse(self.call("updateVoiceControls", payload)["ok"])
        self.assertEqual(self.path.read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
