"""Read existing receipts only. No network, GUI automation, history/config writes or retries.

Run from repo root with envs/kuro-llm310/python -B, one role at a time.
Arguments: before|saved|verify|restored kuro|yumi .tmp/<new-directory>
After before, set just preset, speed and optional seed in the active role's
語音與感知 panel. Run saved after Save, then ＋ 新對話 and send PROMPT once.
Run verify after idle. Independently restore with the owner using the saved
revision, including on failed verification. Run restored. Never resend on timeout.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from kuro_launcher.config import load_config, read_chat_speech_settings, read_voice_controls

PROMPT = "這是桌寵語音驗收。請只用一句話告訴我，七加五等於多少？請勿使用工具。"
CASES = {"kuro": ("kuro", "natural", 1.10, 42, .22),
         "yumi": ("yuki", "practice", 1.05, 43, .4)}


class Unverified(Exception):
    pass


def require(condition, code):
    if not condition:
        raise Unverified(code)


def single(items, code):
    rows = list(items)
    require(len(rows) == 1, code)
    return rows[0]


def logs(cfg, qt):
    pattern = ("launcher-qt/*/*/launcher.combined.log" if qt
               else "llm/*/*/*/llm.combined.log")
    return sorted(cfg.logs_dir.glob(pattern), key=lambda p: p.stat().st_mtime_ns,
                  reverse=True)


def log_key(path):
    return hashlib.sha256(str(path).encode()).hexdigest()


def records(lines, name):
    for line in lines:
        _, marker, body = line.partition(name + " {")
        if marker:
            yield json.JSONDecoder().raw_decode("{" + body)[0]


def history(cfg, qt):
    uid = qt["history_uid"]
    require(re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_[a-f0-9]{32}", uid), "history_id")
    folder = cfg.open_llm_dir / "chat_history" / qt["actor"]
    turns = json.loads((folder / (uid + ".json")).read_bytes())
    rows = [r for r in turns if r["role"] in ("human", "ai")]
    require([r["role"] for r in rows] == ["human", "ai"] and
            all(r["turn_id"] == qt["turn_id"] for r in rows) and
            rows[0]["content"] == PROMPT, "test_turn_mismatch")
    require(rows[1]["content"] and hashlib.sha256(rows[1]["content"].encode()).hexdigest()
            == qt["display_sha256"], "display_history_mismatch")
    with (folder / (uid + ".events.jsonl")).open(encoding="utf8") as stream:
        events = (json.loads(line) for line in stream if line.strip())
        detail = single((e["detail"] for e in events if e["type"] == "model_usage"
                         and e["detail"]["turn_id"] == qt["turn_id"]), "model_usage")
    require(detail["requests"] and not detail["tools"], "unexpected_tool_or_missing_model")
    usage = []
    for row in detail["requests"]:
        require(row["status"] == "completed" and row["route"] == "responses"
                and row["reported_model"] == "gpt-6-luna" and row["output_tokens"] > 0,
                "model_receipt")
        usage.append(dict(model="gpt-6-luna", **{k: row[k] for k in (
            "input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens",
            "estimated_usd") if type(row.get(k)) in (int, float)}))
    return usage


def segment(row, saved, log):
    role = saved["role"]
    voice, preset, speed, _, interval = CASES[role]
    n, seq = row["segment"], row["seq"]
    require(type(seq) is int and type(n) is int and row["voice_role"] == role
            and row["revision"] == saved["revision"], "turn_snapshot")
    expected = saved["settings"]
    require(row["requested"] == dict(voice=voice, language="ja", **expected), "wire_settings")
    r, wav = row["receipt"], row["wav"]
    identity, effective, sources = r["identity"], r["effective"], r["sources"]
    require(identity["voice"] == voice and r["language"] == "ja" and r["preset"] == preset
            and effective["speed_factor"] == speed and sources["speed_factor"] == "caller"
            and effective["fragment_interval"] == interval and sources["fragment_interval"] == "preset"
            and re.fullmatch("[0-9a-f]{64}", identity["source_sha256"]), "central_receipt")
    if "seed" in expected:
        require(r["actual_seed"] == effective["seed"] == expected["seed"]
                and sources["seed"] == "caller", "seed")
    require(re.fullmatch("[0-9a-f]{64}", wav["sha256"]) and
            wav["frames"] > r["tail_frames"] == int(interval * wav["rate"]) > 0, "wav")
    key = row["request_id"]
    for action in ("tts_request", "tts_complete", "websocket_audio_sent"):
        require(len(re.findall(rf"speech_timing event={action} seq={seq} .*?request_id={key}\b",
                               log)) == 1, action)
    require(len(re.findall(rf"speech_delivery request_id={key} segment={n}\b", log)) == 1, "delivery")
    phases = re.findall(rf"speech_playback_segment request_id={key} segment={n} phase=(\w+)", log)
    require(phases == ["playing", "ended"], "pet_phases")
    return dict(segment=n, seq=seq, voice=voice, preset=preset, speed_factor=speed,
                fragment_interval=interval, actual_seed=r["actual_seed"],
                source_sha256=identity["source_sha256"], wav_sha256=wav["sha256"],
                frames=wav["frames"], rate=wav["rate"], tail_frames=r["tail_frames"],
                websocket_audio_sent=True, phases=phases)


def verify(cfg, saved):
    actor = saved["role"] + "_01"
    path = single((p for p in logs(cfg, True) if log_key(p) == saved["qt_log"]), "qt_log")
    with path.open("rb") as f:
        f.seek(saved["qt_offset"])
        rows = records((line.decode("utf8", "replace") for line in f), "qt_speech_result")
        qt = single((r for r in rows if r["actor"] == actor), "qt_result")
    key = qt["request_id"]
    require(all(re.fullmatch("[a-f0-9]{32}", x) for x in (key, qt["turn_id"])), "identity")
    require(qt["status"] == "completed" and not qt["missing"], "qt_incomplete")
    usage = history(cfg, qt)
    lines = []
    for path in logs(cfg, False):
        offset = saved["llm_offsets"].get(log_key(path))
        if offset is None or path.stat().st_size == offset:
            continue
        with path.open("rb") as f:
            f.seek(offset)
            lines.extend(line.decode("utf8", "replace") for line in f
                         if key.encode() in line and b"speech_" in line)
    timing = single((t for t in records(lines, "speech_timing") if t["request_id"] == key), "timing")
    require(timing["turn_id"] == qt["turn_id"] and timing["speech_pipeline"] == 3
            and timing["route"] == "dual_lane", "v3")
    result = single((r for r in records(lines, "speech_playback_result")
                     if r["request_id"] == key), "playback_result")
    require(result["status"] == "completed" and not result["missing_segments"]
            and not result["missing_units"], "playback_incomplete")
    log = "".join(lines)
    require(re.findall(rf"speech_pet_receipt request_id={key} status=(\w+)", log)
            == ["completed"], "pet_ack")
    chunks = [segment(r, saved, log) for r in records(lines, "speech_synthesis")
              if r["request_id"] == key]
    require(chunks and sorted(c["segment"] for c in chunks) == list(range(1, timing["tts_chunks"] + 1))
            and len({c["seq"] for c in chunks}) == len(chunks), "segment_coverage")
    return dict(actor=actor, turn_id=qt["turn_id"], request_id=key, display_matches_history=True,
                usage=usage, speech_pipeline=3, revision=saved["revision"], segments=chunks,
                pet_ack="completed", qt_status="completed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("before", "saved", "verify", "restored"))
    parser.add_argument("role", choices=CASES)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    role, phase, out = args.role, args.phase, args.directory.resolve()
    require(out.is_relative_to((ROOT / ".tmp").resolve()), "use_private_tmp")
    cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
    snapshot = read_voice_controls(cfg.config_path, role)
    voice, preset, speed, seed, _ = CASES[role]
    require(snapshot["voice"] == voice, "mapping")
    state = dict(role=role, revision=snapshot["revision"],
                 file_sha256=hashlib.sha256(cfg.config_path.read_bytes()).hexdigest())
    if phase == "before":
        chat = read_chat_speech_settings(cfg.config_path)["settings"]
        require(chat["route"] == "dual_lane" and chat["locale"] == "ja-JP", "chat_settings")
        require(snapshot["settings"] is None, "existing_controls")
        out.mkdir(parents=True, exist_ok=False)
    else:
        before = json.loads((out / "before.json").read_bytes())
        require(before["role"] == role, "role_mismatch")
        if phase == "saved":
            expected = dict(preset=preset, speed_factor=speed)
            require(snapshot["settings"] in (expected, dict(expected, seed=seed)), "unexpected_controls")
            qt = logs(cfg, True)[0]
            offsets = {log_key(p): p.stat().st_size for p in logs(cfg, False)}
            require(offsets, "llm_logs")
            state.update(settings=snapshot["settings"], qt_log=log_key(qt),
                         qt_offset=qt.stat().st_size, llm_offsets=offsets)
        elif phase == "verify":
            saved = json.loads((out / "saved.json").read_bytes())
            require(saved["role"] == role, "saved_role")
            state = verify(cfg, saved)
        else:
            require(snapshot["settings"] is None and state["revision"] == before["revision"],
                    "not_restored")
            state["byte_identical"] = state["file_sha256"] == before["file_sha256"]
    with (out / (phase + ".json")).open("x", encoding="utf8") as stream:
        json.dump(state, stream, indent=2)
    print(json.dumps({k: v for k, v in state.items() if k != "llm_offsets"}))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps(dict(unverified=str(error) if isinstance(error, Unverified)
                              else type(error).__name__)))
        sys.exit(1)
