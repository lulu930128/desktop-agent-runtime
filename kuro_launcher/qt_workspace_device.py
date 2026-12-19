"""Apply one authenticated Runtime intent to a specific existing Pet presentation."""
from __future__ import annotations

from .qt_workspace import device_ack, valid_id
from .qt_web_protocol import Rejected


def validate_appearance(patch):
    valid = {"opacity": lambda v: type(v) in (int, float) and 0 <= v <= 100,
             "scale": lambda v: type(v) in (int, float) and 20 <= v <= 800,
             "alwaysOnTop": lambda v: type(v) is bool,
             "x": lambda v: type(v) is int and abs(v) < 2**53,
             "y": lambda v: type(v) is int and abs(v) < 2**53}
    if (not isinstance(patch, dict) or patch.get("action") != "set-appearance" or len(patch) < 2
            or any(k not in valid or not valid[k](v) for k, v in patch.items() if k != "action")):
        raise Rejected("invalid_appearance")


def actual(status, controls):
    renderer = status.get("renderer") or {}
    playback = renderer.get("playback") or {}
    values = dict(visible=(status.get("petWindowPolicy") or {}).get("visible"),
                  gameMode=status.get("petGameMode"), ignoreMouse=status.get("forceIgnoreMouse"),
                  outfits=list(controls["outfits"]), expressions=list(controls["expressions"]))
    look = status.get("appearance")
    identity = ("agentId", "presentationInstance", "instanceId")
    if (isinstance(look, dict) and look.get("scope") == "actor"
            and all(look.get(k) == status[k] for k in identity)):
        values["appearance"] = {k: look[k] for k in (*identity, "opacity", "scale", "alwaysOnTop",
                                "requestedAlwaysOnTop", "x", "y", "scope") if k in look}
    if renderer.get("available"):
        values.update(outfitId=renderer.get("currentOutfitId"), expressionId=renderer.get("currentExpressionId"))
        if playback.get("applied") and playback.get("confUid") == status["agentId"]:
            values["volume"] = playback.get("volume")
    return {key: val for key, val in values.items() if val is not None}


def command(desired, before, values):
    action = desired.get("action")
    args = {key: value for key, value in desired.items() if key != "action"}
    if action == "set-appearance" and args and "appearance" in values:
        validate_appearance(desired)
        return args, args
    if action in ("show-pet", "hide-pet") and not args:
        return {}, {"visible": action == "show-pet"}
    if action == "arrange-pet" and not args:
        return {}, {}
    if action in ("set-game-mode", "set-force-ignore-mouse") and set(args) == {"enabled"} and type(args["enabled"]) is bool:
        return args, {"gameMode" if action == "set-game-mode" else "ignoreMouse": args["enabled"]}
    for key in ("expression", "outfit"):
        field = key + "Id"
        if action == "set-" + key and set(args) == {field} and args[field] in values[key + "s"]:
            # The bound Pet resolves the preset. Never forward model parameters.
            return args, args
    if action == "set-playback" and set(args) == {"volume"} and "volume" in values:
        level = args["volume"]
        if type(level) is int and 0 <= level <= 100:
            playback = before["renderer"]["playback"]
            return dict(volume=level, commit=True, restore=playback["restore"], revision=playback["revision"]), args
    raise ValueError("invalid_pet_intent")


def apply_device(controller, actor, desired):
    spec = getattr(controller, "desktop_agents", {}).get(actor)
    if not spec or spec.headless:
        return dict(state="offline", error="PET_UNAVAILABLE")
    try:
        before = controller._read_pet_shell_status(actor=actor, timeout=2)
        controls = controller.appearance(actor)
        values = actual(before, controls)
    except Exception:
        return dict(state="offline", error="PET_OFFLINE")
    if desired is None:
        return dict(state="applied", actual=values)
    try:
        args, expected = command(desired, before, values)
    except (KeyError, ValueError, TypeError):
        return dict(state="failed", error="PET_UNSUPPORTED", actual=values)
    try:
        result = controller.run_pet_command(desired["action"], dict(
            agentId=actor, expectedPresentation=before["presentationInstance"],
            expectedInstanceId=before["instanceId"], **args))
        after = controller._read_pet_shell_status(actor=actor, timeout=2)
        if any(before[k] != after[k] for k in ("agentId", "presentationInstance", "instanceId")):
            return dict(state="unknown", error="PET_CHANGED")
        values = actual(after, controls)
        readback = values.get("appearance", {}) if desired["action"] == "set-appearance" else values
        verified = result.get("ok") is True and all(readback.get(k) == v for k, v in expected.items())
        if desired["action"] == "set-playback":
            read = after["renderer"]["playback"]
            verified = verified and read["persisted"] is True and read["revision"] == args["revision"] + 1
        if desired["action"] == "arrange-pet":
            verified = verified and type(result["result"]["revision"]) is int
        if verified:
            return dict(state="applied", actual=values)
        return dict(state="unknown", error="PET_READBACK_MISMATCH", actual=values)
    except Exception:
        return dict(state="unknown", error="PET_UNCONFIRMED")


class DeviceInbox:
    """Serialize requests without replaying a write on disconnect, timeout or ACK loss."""

    def __init__(self, port, primary, controller):
        self.port = port
        self.primary = primary
        self.controller = controller
        self.seen = set()
        self.queue = []
        self.running = False
        self.presentations = {}

    def observe(self, clients):
        # The Pet may attach after qt-primary. Announce a fresh reading once
        # per presentation/readiness change, never replay a stored intent.
        pets = getattr(self.controller, "pet_agents", {})
        if not isinstance(pets, dict) or not self.primary.connected:
            return
        for client in clients:
            actor = client.conf_uid
            if not client.history_ready or not actor:
                continue
            pet = pets.get(actor) or {}
            appearance = pet.get("appearance") or {}
            marker = (client.client_uid, pet.get("presentationInstance"),
                      (pet.get("capability") or {}).get("state"), appearance.get("scale") is not None)
            if marker != self.presentations.get(actor):
                self.presentations[actor] = marker
                if marker[1]:
                    self.enqueue(actor)

    def enqueue(self, actor, request="", desired=None):
        if not isinstance(actor, str) or actor not in getattr(self.controller, "desktop_agents", {}):
            return
        if request or desired is not None:
            if not valid_id(request) or request in self.seen or not isinstance(desired, dict):
                return
            self.seen.add(request)
        self.queue.append((self.primary.client_uid, actor, request, desired))
        self.pump()

    def pump(self):
        if self.running or not self.queue:
            return
        client, actor, request, desired = self.queue.pop(0)
        self.running = True

        def work():
            if not client or not self.primary.connected or client != self.primary.client_uid:
                return {}
            result = apply_device(self.controller, actor, desired)
            return device_ack(self.controller, actor, request, result)

        def done(_):
            self.running = False
            if request:
                self.port.refresh_status()
                self.port.publish("onWorkspaceChange", {"actor": actor, "device": True})
            self.pump()

        self.port.run_worker(work, done)
