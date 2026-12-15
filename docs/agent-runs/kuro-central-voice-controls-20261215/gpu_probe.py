"""Authorized idle-window check only. Serial, no synthesis retries, never owns a model."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import time
import wave
from array import array
import urllib.error

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from kuro_launcher import voice_client as client, voice_controls as controls
from kuro_launcher.config import load_config
from kuro_launcher.utils import http_get_json

cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
url = cfg.voice_url
phrase = "おはようございます。今日はいい天気ですね。"
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=False)
initial = client.health(url)
assert initial["status"] == "available" and "voice-controls-v1" in initial["capabilities"]
caps = client.capabilities(url)
result = dict(before=initial, cases={}, comparisons={}, errors={})


def gpu():
    return subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.used,memory.total",
                                    "--format=csv,noheader"], text=True).strip()


def save():
    (out / "measurements.json").write_text(json.dumps(result, indent=2), encoding="utf8")


result["gpu_before"] = gpu()
for bad in (dict(preset="unregistered"), dict(reference_id="yuki-default-v1")):
    try:
        client.resolve(url, "kuro", bad)
    except urllib.error.HTTPError as e:
        result["errors"][next(iter(bad))] = e.code
        assert e.code == 400
    else:
        raise RuntimeError("invalid settings accepted")
for voice in ("yuki", "kuro"):
    settings = dict(speed_factor=1., seed=42)
    cases = dict(base=settings, fast=dict(settings, speed_factor=1.25),
                 pause=dict(settings, fragment_interval=.65), seed=dict(settings, seed=43),
                 repeat=settings, preset=dict(preset="practice", top_p=.85, top_k=12,
                    temperature=.8, repetition_penalty=1.2, seed=42, text_split_method="cut5",
                    reference_id=caps["voices"][voice]["defaults"]["identity"]["reference"]["id"]),
                 legacy=None)
    rows = result["cases"][voice] = {}
    for name, draft in cases.items():
        live = http_get_json(cfg.llm_url + "/launcher/status", timeout=3)
        h = client.health(url)
        assert live["reason"] == "idle" and not live["switches_in_flight"]
        assert h["pid"] == initial["pid"] and h["status"] == "available"
        resolved = client.resolve(url, voice, draft)
        start = time.monotonic()
        body, actual = client.synthesize_with_receipt(url, voice, phrase, settings=draft)
        elapsed = round(time.monotonic() - start, 3)
        assert resolved == {k:v for k,v in actual.items() if k not in ("actual_seed","tail_frames")}
        (out / (voice+"-"+name+".wav")).write_bytes(body)
        with wave.open(io.BytesIO(body)) as audio:
            pcm = array("h", audio.readframes(audio.getnframes()))
        row = dict(requested=controls.payload(voice, "ja", 1.2, draft), receipt=actual,
                   resolve_match=True, wav=controls.validate_wav(body, actual), elapsed_s=elapsed,
                   nonzero_sha256=hashlib.sha256(array("h",filter(None, pcm)).tobytes()).hexdigest(),
                   peak=max(map(abs, pcm)), gpu=gpu())
        rows[name] = row
        save()
        print(voice, name, row["wav"]["duration_ms"], elapsed, flush=True)
    result["comparisons"][voice] = dict(
        faster=rows["fast"]["wav"]["frames"] < rows["base"]["wav"]["frames"],
        added_frames=rows["pause"]["wav"]["frames"]-rows["base"]["wav"]["frames"],
        same_nonzero=rows["pause"]["nonzero_sha256"]==rows["base"]["nonzero_sha256"],
        repeat_identical=rows["base"]["wav"]==rows["repeat"]["wav"],
        seed_changes_wave=rows["base"]["wav"]!=rows["seed"]["wav"])
    save()
result["after"] = client.health(url)
save()
print(result["comparisons"])
