"""Qt worker for the focused character. Audio stays between Launcher and Pet."""
import base64
from urllib.error import HTTPError

from . import agent_profiles, config, voice_client
from .qt_web_protocol import error
from .voice_controls import CONTRACT, FIELDS, validate_controls

SAMPLES = {"ja": "おはようございます。今日はいい天気ですね。",
           "en": "Good morning. It's a lovely day.", "zh": "早安，今天天氣很好。"}


def _capabilities(url, voice):
    caps = voice_client.capabilities(url)
    if caps.get("contract") != CONTRACT:
        raise ValueError("voice_controls_unavailable")
    row = caps["voices"][voice]
    defaults = row["defaults"]
    identity = defaults["identity"]
    if identity["voice"] != voice:
        raise ValueError("voice_identity_mismatch")
    ref = identity["reference"]["id"]
    validate_controls({"reference_id": ref})
    presets = {}
    for name, values in row["presets"].items():
        validate_controls({"preset": name})
        presets[name] = validate_controls(values)
    return dict(fields={k: caps["fields"][k] for k in sorted(FIELDS) if k in caps["fields"]},
                defaults=validate_controls({k: defaults["effective"][k] for k in FIELDS}),
                reference=ref, presets=presets, fixed=caps["fixed"], unsupported=caps["unsupported"])


def _central_error(exc):
    if isinstance(exc, HTTPError):
        return error({400: "invalid_voice_controls", 404: "unknown_voice", 429: "voice_busy",
                      503: "inference_unavailable"}.get(exc.code, "voice_unavailable"))
    if str(exc) in {"voice_busy", "invalid_reference", "invalid_reference_id", "invalid_preset",
                    "voice_controls_unavailable", "unknown_voice", "invalid_voice_receipt",
                    "voice_identity_mismatch", "voice_settings_mismatch", "inference_unavailable"}:
        return error(str(exc))
    return error("voice_unavailable")


def voice_operation(controller, actor, method, payload, active=None):
    cfg = controller.cfg
    record = next((r for r in getattr(controller, "character_records", {}).values()
                   if actor and r.conf_uid == actor), None)
    if not record or payload.get("actor", actor) != actor or controller.focused_actor() not in ("", actor):
        return error("voice_actor_unavailable")
    role = record.yaml_path.stem
    voice = dict(cfg.voice_ids).get(role)
    if not voice:
        return error("voice_actor_unavailable")
    state = config.read_voice_controls(cfg.config_path, role)
    if state["voice"] != voice or getattr(cfg, "tts_mode", "central") != "central":
        return error("voice_actor_unavailable")
    if method != "getVoiceControls" and state["revision"] != payload["expectedRevision"]:
        return error("voice_revision_changed")
    language, speed = agent_profiles.voice_defaults(cfg, role)
    settings = payload.get("settings", state["settings"])
    result = dict(ok=True, actor=actor, voice=voice, language=language, legacySpeed=speed,
                  settings=state["settings"], revision=state["revision"])
    try:
        if method == "getVoiceControls":
            result["capabilities"] = _capabilities(cfg.voice_url, voice)
        if method == "previewVoiceControls":
            playback = controller.pet_playback(actor=actor)
            if not playback.get("ok") or not playback["connected"] or language not in SAMPLES:
                return error("preview-unavailable")
            if playback["busy"] or playback["preview"] in ("starting", "playing"):
                return error("preview-busy")
            wav, receipt = voice_client.synthesize_with_receipt(
                cfg.voice_url, voice, SAMPLES[language], language, speed, settings=settings)
            if not receipt:
                return error("invalid_voice_receipt")
            # Leave room in the Pet's existing 2 MiB JSON envelope after base64 expansion.
            if len(wav) > 1_425_000:
                return error("preview-unavailable")
        else:
            receipt = voice_client.resolve(cfg.voice_url, voice, settings, language, speed)
        if not receipt or receipt["identity"]["voice"] != voice:
            return error("voice_identity_mismatch")
        result["receipt"] = receipt
    except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
        failure = _central_error(exc)
        if method == "getVoiceControls":
            failure.update({k: v for k, v in result.items() if k != "ok"})
        return failure
    if (active and not active()) or controller.focused_actor() not in ("", actor):
        return error("context_changed_before_operation")
    if method == "updateVoiceControls":
        written = config.update_voice_controls(cfg.config_path, role, settings, state["revision"])
        read = config.read_voice_controls(cfg.config_path, role)
        if written["revision"] != read["revision"] or read["settings"] != settings:
            return error("voice_save_unconfirmed", unknown=True)
        result.update(settings=settings, revision=read["revision"], persisted=True)
    if method == "previewVoiceControls":
        current = config.read_voice_controls(cfg.config_path, role)
        if current["revision"] != state["revision"]:
            return error("voice_revision_changed")
        response = controller.pet_playback(dict(action="preview-controls",
            instanceId=playback["instanceId"], revision=playback["revision"],
            audio=base64.b64encode(wav).decode("ascii")), actor=actor)
        if not response.get("ok"):
            return {**response, "receipt": receipt}
        result["playback"] = response
    return result
