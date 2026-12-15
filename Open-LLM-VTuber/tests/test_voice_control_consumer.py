"""Conversation consumer of Central Voice. Only temporary settings and mock HTTP."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent), str(ROOT / "src")]

from open_llm_vtuber.conversations import conversation_utils as speech
from kuro_launcher.voice_controls import FIELDS, FIXED
from open_llm_vtuber.config_manager.tts import GPTSoVITSConfig
from open_llm_vtuber.conversations.tts_manager import TTSTaskManager
from open_llm_vtuber.tts import gpt_sovits_tts as client
from open_llm_vtuber.tts.tts_factory import TTSFactory


CONTROLS = dict(speed_factor=1.08, text_split_method="cut2", top_k=6, top_p=.85,
                temperature=.75, repetition_penalty=1.25, seed=42, fragment_interval=.01,
                reference_id="kuro-default-v1", preset="practice")


def engine(controls):
    config = GPTSoVITSConfig(
        voice_role="kuro", voice_id="kuro", api_url="http://127.0.0.1:18890/tts",
        prompt_lang="ja", text_lang="ja", ref_audio_path="", prompt_text="",
        media_type="wav", streaming_mode="false", batch_size="1", speed_factor=1.2,
        text_split_method="cut5", voice_controls=controls,
    )
    return TTSFactory.get_tts_engine("gpt_sovits_tts", **config.model_dump())


class VoiceConsumer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.yaml"
        self.cache = Path(directory.name) / "test.wav"
        env = patch.dict(os.environ, KURO_LAUNCHER_SETTINGS_FILE=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        self.health = dict(service="voice-runtime", protocol_version=1, status="available",
                           capabilities=["voice-controls-v1"], source_sha256="a"*64,
                           service_version="1.2.0-controls.1",
                           voices=[dict(voice_id="kuro", package_digest="b"*64)])
        self.header = dict(
            language="ja", preset="practice", actual_seed=42, tail_frames=320, decoder="naive",
            identity=dict(voice="kuro", model="v2Pro", service_version=self.health["service_version"],
                          source_sha256="a"*64, package_version="1", package_digest="b"*64,
                          device="cpu", is_half=False, engine=dict(resources={}),
                          reference=dict(id="kuro-default-v1", language="ja", sha256="c"*64,
                                         prompt_digest="d"*64)),
            effective=dict(**{k: CONTROLS[k] for k in FIELDS}, **FIXED,
                           split_bucket=False, parallel_infer=False),
            sources=dict.fromkeys(FIELDS, "caller"),
            text="untrusted_extra_field",
        )
        buf = io.BytesIO()
        with wave.open(buf, "wb") as stream:
            stream.setparams((1, 2, 32000, 0, "NONE", ""))
            stream.writeframes(b"\1\0" * 320 + b"\0" * 640)
        self.body = buf.getvalue()
        self.response = Mock(status_code=200, headers={"Content-Type": "audio/wav"}, content=self.body)
        get = patch.object(client.requests, "get", return_value=Mock(status_code=200, json=lambda: self.health))
        post = patch.object(client.requests, "post", return_value=self.response)
        get.start()
        self.post = post.start()
        self.addCleanup(get.stop)
        self.addCleanup(post.stop)

    def save(self, controls, voice="kuro"):
        self.path.write_text(json.dumps(dict(
            network=dict(tts=dict(voices=dict(kuro=voice, yumi="yuki"))),
            voice_controls=dict(kuro=controls, yumi=dict(seed=123)),
        )), encoding="utf-8")

    def test_snapshot_is_per_role_and_turn(self):
        shared = engine(None)
        self.save(CONTROLS)
        before = shared.for_voice_turn()
        self.save({})
        after = shared.for_voice_turn()
        self.assertNotEqual(before.voice_revision, after.voice_revision)
        self.assertEqual(before.voice_payload(), dict(voice="kuro", language="ja", **CONTROLS))
        self.assertEqual(after.voice_payload(), dict(voice="kuro", language="ja"))
        self.assertEqual(shared.voice_payload(), dict(voice="kuro", language="ja", speed_factor=1.2))
        self.save({}, voice="yuki")
        with self.assertRaises(ValueError):
            shared.for_voice_turn()

    def test_reject_coercion_and_unknown_parameters(self):
        for controls in ({"top_k": True}, {"seed": "9"}, {"ref_audio_path": "private"}):
            with self.assertRaises(ValueError):
                engine(controls)

    def test_unsupported_service_does_not_silently_ignore_settings(self):
        self.health["capabilities"] = []
        self.assertIsNone(engine(CONTROLS).generate_audio("private"))
        self.post.assert_not_called()

    def test_invalid_receipt_or_tail_never_writes_wav(self):
        for change in ({"actual_seed": 43}, {"tail_frames": 319}, {"identity": {}}, None):
            if change:
                self.response.headers["X-Voice-Settings"] = json.dumps({**self.header, **change})
            else:
                self.response.headers.pop("X-Voice-Settings")
            with patch.object(client.TTSEngine, "generate_cache_file_name", return_value=str(self.cache)):
                self.assertIsNone(engine(CONTROLS).generate_audio("private"))
            self.assertFalse(self.cache.exists())

    async def test_v3_chunks_use_bound_payload_and_guard_pronunciation(self):
        turn = engine(CONTROLS)
        manager = TTSTaskManager()
        manager.speak = AsyncMock()
        line = "今日は12件を確認しました。"
        with patch.object(speech, "_natural_speech_chunks", wraps=speech._natural_speech_chunks) as chunks, \
             patch.object(speech, "apply_pronunciation", return_value=(line.replace("12", "13"), ["12"])):
            await speech.queue_generated_speech(
                lane=dict(state="ready", text=line), settings=dict(locale="ja-JP", route="dual_lane"),
                tts_manager=manager, tts_engine=turn, live2d_model=None, websocket_send=AsyncMock(),
            )
        self.assertEqual(chunks.call_args.kwargs["wire_fields"], turn.voice_payload())
        self.assertEqual(manager.speak.await_args.args[0], line)
        self.assertEqual(manager.speech_metrics["pronunciation_hits"], 0)

    async def test_segment_receipt_correlates_without_text(self):
        self.response.headers["X-Voice-Settings"] = json.dumps(self.header)
        self.save(CONTROLS)
        turn = engine(None).for_voice_turn()
        manager = TTSTaskManager()
        manager.speech_metrics["request_id"] = "a"*32
        with patch.object(turn, "generate_cache_file_name", return_value=str(self.cache)), \
             patch.object(client.logger, "info") as log, \
             patch("open_llm_vtuber.conversations.tts_manager.prepare_audio_payload", return_value={}):
            await manager._process_tts("private", None, None, None, turn, 7, segment_id=2)
        self.assertEqual(self.post.call_args.kwargs["json"], turn.voice_payload("private"))
        [record] = [call.args[1] for call in log.call_args_list if call.args[0] == "speech_synthesis {}"]
        self.assertNotIn("private", record)
        self.assertNotIn("untrusted_extra_field", record)
        data = json.loads(record)
        self.assertEqual((data["request_id"], data["segment"], data["seq"]), ("a"*32, 2, 7))
        self.assertEqual(data["wav"]["sha256"], hashlib.sha256(self.body).hexdigest())
        self.assertEqual(data["receipt"]["actual_seed"], 42)
        self.assertEqual(data["requested"], turn.voice_payload())
        self.assertEqual(manager.audio_output_count, 1)
        self.assertFalse(self.cache.exists())
