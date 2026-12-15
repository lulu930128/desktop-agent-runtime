"""Prepare short local Pet samples through the configured Voice Runtime. Never play audio."""
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kuro_launcher.config import load_config, read_voice_controls
from kuro_launcher.agent_profiles import voice_defaults
from kuro_launcher.utils import http_get_json
from kuro_launcher.voice_client import health, readiness, synthesize

TEXT = "このくらいの音量で、大丈夫？"


def main():
    cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
    mapping = dict(cfg.voice_ids)
    if cfg.tts_mode != "central" or [mapping.get(k) for k in ("yumi", "kuro")] != ["yuki", "kuro"]:
        raise RuntimeError("Check the configured Kuro and Yuki voice mapping")
    target = ROOT / "local_state" / "voice-preview"
    target.mkdir(parents=True, exist_ok=True)
    for role in ("yumi", "kuro"):
        voice = mapping[role]
        live = http_get_json(cfg.llm_url + "/launcher/status", timeout=3)
        if (live.get("conf_uid") != "kuro_01" or live.get("reason") != "idle"
                or live.get("switches_in_flight") or health(cfg.voice_url)["status"] != "available"):
            raise RuntimeError("Prepare only with Kuro idle and the shared voice service available")
        language, speed = voice_defaults(cfg, role)
        body = synthesize(cfg.voice_url, voice, TEXT, language=language, speed=speed, timeout=180,
                          settings=read_voice_controls(cfg.config_path, role)["settings"])
        with wave.open(io.BytesIO(body), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
        with tempfile.NamedTemporaryFile(dir=target, delete=False) as temp:
            temp.write(body)
        os.replace(temp.name, target / (voice + ".wav"))
        print(voice, round(duration, 3), len(body), hashlib.sha256(body).hexdigest(), flush=True)
    state = readiness(cfg.voice_url, "kuro")
    print(state["state"], state["modelLoaded"], state["lastInference"])
    if state["state"] != "available" or state["lastInference"] != "passed":
        raise RuntimeError("Kuro readiness not confirmed")


if __name__ == "__main__":
    main()
