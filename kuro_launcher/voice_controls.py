"""Central Voice v1 consumer contract. No network, model or profile ownership."""
import hashlib
import io
import json
import re
import wave

CONTRACT = "voice-controls-v1"
# Protocol policy, not engine limits. Live registry membership is checked by /tts/resolve or /tts.
BOUNDS = {
    "speed_factor": (.6, 1.65), "fragment_interval": (.01, 1),
    "top_k": (1, 50), "top_p": (.1, 1), "temperature": (.2, 1.2),
    "repetition_penalty": (1, 2), "seed": (-1, 4294967295),
}
FIELDS = {*BOUNDS, "text_split_method"}
FIXED = {"batch_size": 1, "batch_threshold": .75, "return_fragment": False,
         "streaming_mode": False, "media_type": "wav"}


def validate_controls(settings):
    if not isinstance(settings, dict) or settings.keys() - FIELDS - {"preset", "reference_id"}:
        raise ValueError("unsupported_parameter")
    for key, value in settings.items():
        if key in BOUNDS:
            lo, hi = BOUNDS[key]
            valid = (type(value) is int if key in ("seed", "top_k") else type(value) in (int, float))
            valid = valid and lo <= value <= hi
        elif key == "text_split_method":
            valid = isinstance(value, str) and re.fullmatch("cut[0-5]", value)
        else:
            valid = isinstance(value, str) and re.fullmatch("[a-zA-Z0-9_-]+", value)
        if not valid:
            raise ValueError("invalid_" + key)
    return dict(settings)


def payload(voice, language, speed, settings, text=None):
    """None preserves the original four-field consumer. {} explicitly selects model defaults."""
    controls = validate_controls({"speed_factor": speed} if settings is None else settings)
    data = dict(voice=voice, language=language, **controls)
    if text is not None:
        data["text"] = text
    return data


def check_support(health, settings):
    if settings is not None and CONTRACT not in health.get("capabilities", []):
        raise ValueError("voice_controls_unavailable")


def receipt(health, payload, header):
    if CONTRACT not in health.get("capabilities", []):
        return None
    try:
        data = json.loads(header) if isinstance(header, str) else header
        identity = data["identity"]
        ref = identity["reference"]
        effective = data["effective"]
        sources = data["sources"]
        voice = next(v for v in health["voices"] if v["voice_id"] == payload["voice"])
        if (identity["voice"] != payload["voice"] or identity["source_sha256"] != health["source_sha256"]
                or identity["service_version"] != health["service_version"]
                or identity["package_digest"] != voice["package_digest"]
                or data["language"] != payload["language"] or data["preset"] != payload.get("preset")
                or ref["id"] != payload.get("reference_id", ref["id"])
                or data["decoder"] not in ("batch", "naive") or sources.keys() != FIELDS):
            raise ValueError("voice_identity_mismatch")
        validate_controls({**{k: effective[k] for k in FIELDS}, "reference_id": ref["id"]})
        for key in FIELDS:
            if (sources[key] not in ("caller", "engine", "model", "preset")
                    or (sources[key] == "caller") != (key in payload)
                    or (sources[key] == "preset" and not data["preset"])
                    or (key in payload and effective[key] != payload[key])):
                raise ValueError("voice_settings_mismatch")
        if any(effective[k] != v or type(effective[k]) is not type(v) for k, v in FIXED.items()):
            raise ValueError("voice_fixed_mismatch")
        public = {k: data[k] for k in ("language", "preset", "decoder", "sources")}
        public["identity"] = {k: identity[k] for k in (
            "voice", "model", "service_version", "source_sha256", "package_version",
            "package_digest", "device", "is_half")}
        public["identity"]["reference"] = {k: ref[k] for k in ("id", "language", "sha256", "prompt_digest")}
        resource = identity["engine"]["resources"]
        public["identity"]["engine"] = {"resources": resource if isinstance(resource, str)
                                       and re.fullmatch("[a-f0-9]{64}", resource) else None}
        public["effective"] = {k: effective[k] for k in sorted(FIELDS | FIXED.keys() | {"split_bucket", "parallel_infer"})}
        if "text" in payload:
            seed = data["actual_seed"]
            tail = data["tail_frames"]
            if (type(seed) is not int or not 0 <= seed <= 4294967295
                    or effective["seed"] not in (-1, seed) or type(tail) is not int or tail <= 0):
                raise ValueError("voice_inference_mismatch")
            public.update(actual_seed=seed, tail_frames=tail)
        return public
    except (AttributeError, KeyError, TypeError, StopIteration, json.JSONDecodeError) as exc:
        raise ValueError("invalid_voice_receipt") from exc


def validate_wav(body, settings=None):
    if len(body) > 32 * 1024 * 1024:
        raise ValueError("oversized_wav")
    with wave.open(io.BytesIO(body), "rb") as audio:
        count, rate = audio.getnframes(), audio.getframerate()
        pcm = audio.readframes(count)
        if (count <= 0 or rate <= 0 or audio.getnchannels() != 1 or audio.getsampwidth() != 2
                or len(pcm) != count * 2):
            raise ValueError("invalid_voice_wav")
        if settings:
            tail = settings["tail_frames"]
            if tail != int(rate * settings["effective"]["fragment_interval"]) or tail >= count or any(pcm[-2*tail:]):
                raise ValueError("voice_tail_mismatch")
    return dict(sha256=hashlib.sha256(body).hexdigest(), frames=count, rate=rate,
                duration_ms=round(count * 1000 / rate, 3))
