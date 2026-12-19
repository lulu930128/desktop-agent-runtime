"""Private Web controls for the existing Launcher central voice and local Pet."""
import asyncio
import os
from pathlib import Path
import re
import time
from uuid import UUID

from .records import WorkError, expect

_METHOD = {"get": "getVoiceControls", "resolve": "resolveVoiceControls",
           "preview": "previewVoiceControls", "update": "updateVoiceControls",
           "reset": "updateVoiceControls"}
_PENDING = set()


def validate_task_settings(gateway, args):
    """Called by Gateway.voice before changing device-wide preferences."""
    from .voice_policy import Preferences, validate_settings
    try:
        patch = validate_settings(args)
    except ValueError:
        raise WorkError("INVALID") from None
    keys = ("urgent_tasks", "watched_tasks")
    saved = gateway.store.read(Preferences.key) if any(k not in patch for k in keys) else {}
    urgent, watched = (set(patch.get(k, saved.get(k, []))) for k in keys)
    expect(not urgent.intersection(watched), "INVALID")
    journal = gateway.desktop.workspace.journal
    for key in {value for name in keys for value in patch.get(name, [])}:
        try:
            row = journal.job(key)
        except (WorkError, KeyError):
            raise WorkError("CONFLICT") from None
        expect(row["id"] == key and row["actors"], "CONFLICT")


def _controller(actor, uid, engine):
    # Reuse only the Qt controller's read-only character loader and addressed
    # playback methods. Do not initialize a second launcher, Qt app or service.
    from kuro_launcher import agent_profiles, config
    from kuro_launcher.qt_controller import QtLauncherController

    class Target:
        pet_control_endpoint = QtLauncherController.pet_control_endpoint
        llm_launcher_endpoint = QtLauncherController.llm_launcher_endpoint
        pet_playback = QtLauncherController.pet_playback

        def focused_actor(self):
            return actor

        def log(self, message):
            pass

    target = Target()
    cfg = target.cfg = config.load_config(Path(os.environ["KURO_LAUNCHER_SETTINGS_FILE"]))
    target.focused_client_uid = uid
    target.desktop_agents = agent_profiles.read_agents(cfg.root)
    target.character_records = QtLauncherController._load_character_records(target)
    roles = [row.yaml_path.stem for row in target.character_records.values() if row.conf_uid == actor]
    expect(actor in target.desktop_agents and len(roles) == 1 and roles[0] == getattr(engine, "voice_role", None)
           and dict(cfg.voice_ids).get(roles[0]) == getattr(engine, "voice_id", None)
           and cfg.tts_mode == "central", "OFFLINE")
    return target


def _select(row, keys):
    return {key: row[key] for key in keys if key in row and type(row[key]) in (bool, int, float, str, type(None))}


def _public(row):
    from kuro_launcher.voice_controls import FIELDS, FIXED, validate_controls
    keys = "ok actor voice language revision legacySpeed persisted error unknownResult retry".split()
    out = _select(row, keys)
    if "settings" in row:
        out["settings"] = None if row["settings"] is None else validate_controls(row["settings"])
    if "playback" in row:
        out["playback"] = _select(row["playback"], "connected previewAvailable busy preview revision volume".split())
    if "capabilities" in row:
        caps = row["capabilities"]
        fields = {}
        for name, spec in caps["fields"].items():
            if name in FIELDS:
                fields[name] = _select(spec, ("type", "minimum", "maximum", "step"))
                if name == "text_split_method":
                    fields[name]["enum"] = [v for v in spec.get("enum", []) if re.fullmatch("cut[0-5]", v)]
        out["capabilities"] = dict(fields=fields, defaults=validate_controls(caps["defaults"]),
                                   reference=caps["reference"], presets=caps["presets"],
                                   fixed=_select(caps["fixed"], FIXED),
                                   unsupported=[k for k in caps["unsupported"] if re.fullmatch("[a-z_]+", k)])
    if "receipt" in row:
        r = row["receipt"]
        identity = r["identity"]
        out["receipt"] = dict(_select(r, ("language", "preset", "decoder", "actual_seed")),
                              identity=dict(_select(identity, ("voice", "service_version")),
                                            reference=_select(identity["reference"], ("id", "language"))),
                              effective=_select(r["effective"], FIELDS | FIXED.keys()),
                              sources=_select(r["sources"], FIELDS))
    return out


def _run(gateway, actor, uid, ctx, action, payload):
    from kuro_launcher.qt_voice_controls import voice_operation
    started = time.monotonic()

    def active():
        return (gateway.host.client_contexts.get(uid) is ctx
                and gateway.host.client_roles.get(uid) == "qt-primary"
                and not getattr(ctx, "qt_profile_switching", False)
                and gateway.desktop.channels.get(gateway.desktop.parents.get(uid, uid), {}).get(actor) == uid
                and (action != "preview" or (actor not in gateway.desktop.paused
                     and time.monotonic() - started < 55)))

    try:
        expect(active(), "OFFLINE")
        controller = _controller(actor, uid, ctx.tts_engine)
        if action == "playback":
            playback = controller.pet_playback(actor=actor)
            return _public(dict(playback, playback=playback))
        if action == "preview":
            binding = controller.desktop_agents[actor]
            expect(not binding.silent and not binding.headless, "REJECTED")
        result = voice_operation(controller, actor, _METHOD[action], payload, active=active)
        if action == "preview" and result.get("ok"):
            # Keep the device lease through the sample. Only a renderer receipt
            # from the same instance can advance this preview to ended.
            playback = result["playback"]
            until = time.monotonic() + 10
            while time.monotonic() < until:
                if playback.get("preview") not in ("starting", "playing"):
                    break
                time.sleep(.25)
                current = controller.pet_playback(actor=actor)
                if (not current.get("ok") or not current.get("connected")
                        or current.get("instanceId") != playback.get("instanceId")):
                    break
                playback = result["playback"] = current
            if playback.get("preview") in ("stopped", "failed"):
                result.update(ok=False, error="preview-" + playback["preview"])
            elif playback.get("preview") != "ended" or not playback.get("connected"):
                result.update(ok=False, error="playback-unconfirmed", unknownResult=True)
        return _public(result)
    except WorkError:
        raise
    except (KeyError, OSError, AttributeError, TypeError, ValueError, RuntimeError) as exc:
        if str(exc) == "voice_controls_revision_conflict":
            raise WorkError("CONFLICT") from None
        raise WorkError("UNKNOWN" if action in ("preview", "reset", "update") else "OFFLINE") from None


async def handle(gateway, actor, action, payload, request, write):
    from kuro_launcher.voice_controls import validate_controls
    expect(isinstance(actor, str) and actor and isinstance(action, str) and isinstance(payload, dict)
           and action in (_METHOD.keys() | {"playback"}) and write is (action in ("preview", "update", "reset")),
           "INVALID")
    required = set() if action in ("get", "playback") else {"expectedRevision"}
    if action in ("resolve", "update", "preview"):
        required.add("settings")
    expect(payload.keys() == required and (write or request is None), "INVALID")
    payload = dict(payload)
    try:
        if write:
            expect(str(UUID(request)) == request, "INVALID")
        if required:
            expect(re.fullmatch("[0-9a-f]{64}", payload["expectedRevision"]), "INVALID")
        if action == "reset":
            payload["settings"] = {}
        if "settings" in payload:
            payload["settings"] = validate_controls(payload["settings"])
    except (ValueError, AttributeError, TypeError):
        raise WorkError("INVALID") from None
    uid, ctx = gateway.target(actor)
    args = (gateway, actor, uid, ctx, action, payload)
    if action != "preview":
        return await asyncio.to_thread(_run, *args)

    async def preview():
        desktop = gateway.desktop
        expect(not desktop.speech.locked() and not desktop.playback.locked(), "BUSY")
        async with desktop.speech, desktop.playback:
            return await asyncio.to_thread(_run, *args)

    # A disconnected browser must not free the local lock while the worker
    # thread is still dispatching audio.
    task = asyncio.create_task(preview())
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)
    return await asyncio.shield(task)
