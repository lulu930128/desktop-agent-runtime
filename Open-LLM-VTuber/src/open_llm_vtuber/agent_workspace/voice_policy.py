"""Device preferences and decisions. No access to dialogue, models or task execution."""
import sqlite3

MODES = {"daily", "focus", "study", "game", "dnd", "remote"}
READINGS = {"full", "summary", "notify", "mute"}
SIDES = ("foreground", "background")
LOCAL = ("local", "qt")


def check(ok, code="INVALID"):
    if not ok:
        raise ValueError(code)


def identifier(value, *, optional=False):
    check(isinstance(value, str) and len(value) <= 256 and (optional or value.strip()))
    return value


def location(actor, history, project=""):
    return dict(actor=identifier(actor), history=identifier(history, optional=True),
                project=identifier(project, optional=True))


def same_chat(left, right):
    return bool(left and right and left["actor"] == right["actor"] and left["history"] == right["history"])


def validate_settings(args):
    patch = {}
    if "mode" in args:
        check(isinstance(args["mode"], str) and args["mode"] in MODES)
        patch["mode"] = args["mode"]
    for key in ("remote", "background_enabled"):
        if key in args:
            check(type(args[key]) is bool)
            patch[key] = args[key]
    for key in ("urgent_tasks", "watched_tasks"):
        if key in args:
            check(isinstance(args[key], list) and len(args[key]) <= 512)
            patch[key] = list(dict.fromkeys(identifier(item) for item in args[key]))
    check(patch)
    return patch


def set_policy(policies, args):
    if args.get("history"):
        scope = dict(actor=identifier(args.get("actor")), history=identifier(args["history"]))
    else:
        scope = dict(project=identifier(args.get("project")))
    old = next((p for p in policies if scope.items() <= p.items()), None)
    rows = [p for p in policies if p is not old]
    if args.get("reset") is True:
        return rows
    values = {k: args[k] for k in SIDES if k in args}
    check(values and all(isinstance(v, str) and v in READINGS for v in values.values()))
    return [*rows, {**(old or scope), **values}]


class Preferences:
    """Use Gateway's existing private preferences and single-writer lease."""
    key = ("voice", "desktop")

    def __init__(self, desktop):
        self.store = getattr(getattr(desktop, "gateway", None), "store", None)
        self.current = None
        self.values = dict(mode="daily", remote=False, background_enabled=True,
                           urgent_tasks=[], watched_tasks=[], pinned=None, policies=[])
        self.unavailable = False
        if self.store:
            try:
                raw = self.store.read(self.key)
                if raw == {}:
                    return
                values = validate_settings(raw)
                pinned = raw["pinned"]
                values["pinned"] = location(**pinned) if pinned else None
                policies = []
                for row in raw["policies"]:
                    policies = set_policy(policies, row)
                self.values.update(values, policies=policies)
            except (sqlite3.Error, TypeError, ValueError, KeyError, AttributeError):
                self.values.update(mode="dnd")
                self.unavailable = True

    @property
    def focus(self):
        return self.values["pinned"] or self.current

    def update(self, action, args):
        if action in ("focus", "pin"):
            point = location(args.get("actor"), args.get("history", ""), args.get("project", ""))
            if action == "focus":
                self.current = point
                return
            patch = dict(pinned=point)
        elif action == "unpin":
            patch = dict(pinned=None)
        elif action == "policy":
            patch = dict(policies=set_policy(self.values["policies"], args))
        else:
            patch = validate_settings(args)
        check(not self.unavailable, "VOICE_SETTINGS_UNAVAILABLE")
        values = {**self.values, **patch}
        if self.store:
            try:
                self.store.put(self.key, values)
            except sqlite3.Error as exc:
                raise ValueError("VOICE_SETTINGS_UNAVAILABLE") from exc
        self.values = values

    def reading(self, event, policy):
        side = "foreground" if same_chat(self.focus, event) else "background"
        rules = self.values["policies"]
        for rule in rules:
            if "history" in rule and same_chat(rule, event) and side in rule:
                return rule[side]
        for rule in rules:
            if rule.get("project") == event["project"] and side in rule:
                return rule[side]
        try:
            shared = policy() if callable(policy) else policy
            if shared and side in shared:
                return shared[side] if shared[side] in READINGS else "mute"
        except Exception:
            return "mute"
        if event["kind"] == "task":
            return "notify"
        if event["kind"] == "work":
            return "summary"
        # Preserve the existing Chat reading option unless overridden.
        return "inherit" if side == "foreground" else "mute"

    def decide(self, event, policy=None):
        """Returns reading, order, reason. Only owner task selections can interrupt."""
        kind, source = event["kind"], event["source"]
        settings = self.values
        mode = settings["mode"]
        if kind == "manual":
            return "full", 3, "manual"
        if source == "web" and not settings["remote"]:
            return "mute", 0, "remote_disabled"
        if source not in (*LOCAL, "web", "proactive"):
            return "mute", 0, "unknown_source"
        if mode == "dnd":
            return "mute", 0, "dnd"
        reading = self.reading(event, policy)
        if reading == "mute":
            return reading, 0, "muted"
        if kind == "direct" and same_chat(self.focus, event):
            return reading, 0 if reading == "notify" else 3, "focus"
        if not settings["background_enabled"]:
            return reading, 0, "background_disabled"
        task = event.get("task")
        if task and task in settings["urgent_tasks"]:
            return reading, 2, "urgent"
        if mode in {"focus", "game", "remote"}:
            return reading, 0, "mode"
        if task and task in settings["watched_tasks"]:
            return reading, 4, "watched"
        if kind == "task" or kind == "work":
            return reading, 5, "task"
        if kind == "proactive":
            return reading, 6, "idle"
        return reading, 0 if reading == "notify" else 4, "background"
