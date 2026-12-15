"""Private Qt → Conversation commands. All user content is data, never routing."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import UUID

READS = {"overview", "detail", "profile", "receipt", "highlight"}
COMMANDS = {
    "overview": (set(), {"actor", "before", "query"}),
    "highlight": (set(), set()),
    "detail": ({"job"}, set()),
    "profile": ({"actor"}, {"before"}),
    "receipt": ({"operation"}, set()),
    "create": ({"mode", "topic", "actors"}, {"parent", "source", "evolve", "speak", "repeatDays", "startAt", "reasoning_effort"}),
    "cancel": ({"job"}, set()),
    "pause": ({"job"}, set()),
    "resume": ({"job"}, {"retryUnknown"}),
    "seen": ({"job"}, set()),
    "readAloud": ({"job", "step"}, set()),
    "pauseAgent": ({"actor", "paused"}, set()),
    "restartAgent": ({"actor"}, set()),
    "restore": ({"actor", "version", "expected"}, set()),
}


def check(body):
    def require(test):
        if not test:
            raise ValueError("invalid_work_command")

    require(isinstance(body, dict))
    action = body.get("action")
    require(isinstance(action, str) and action in COMMANDS)
    needed, optional = COMMANDS[action]
    fields = set(body) - {"action"}
    if action not in READS:
        needed = needed | {"operation"}
    require(needed <= fields <= needed | optional)
    for field in fields & {"operation", "job", "parent"}:
        value = body[field]
        require(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) and UUID(hex=value).int)
    for field in fields & {"before", "step", "version", "expected", "startAt", "repeatDays"}:
        require(type(body[field]) is int and 0 <= body[field] < 2**53)
    start = max(body.get("startAt", 0), int(datetime.now(timezone.utc).timestamp()))
    require(start + body.get("repeatDays", 0) * 86400 < 253402300800)
    for field in fields & {"paused", "speak", "evolve", "retryUnknown"}:
        require(type(body[field]) is bool)
    if "actors" in fields:
        actors = body["actors"]
        require(isinstance(actors, list) and actors and all(isinstance(a, str) for a in actors))
        require(len(set(actors)) == len(actors))
    for actor in body.get("actors", []) + ([body["actor"]] if "actor" in fields else []):
        require(isinstance(actor, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", actor))
    if "query" in body:
        require(isinstance(body["query"], str) and "\x00" not in body["query"])
    if action == "create":
        if "reasoning_effort" in fields:
            overrides = body["reasoning_effort"]
            require(isinstance(overrides, dict) and set(overrides) <= set(actors))
            require(all(v in ("minimal", "none", "low", "medium", "high", "xhigh", "max", "on", "off", "auto")
                        for v in overrides.values()))
        require(body["mode"] in ("research", "discuss", "group"))
        require(body.get("source", "auto") in ("auto", "arxiv", "openalex", "crossref"))
        require(isinstance(body["topic"], str) and "\x00" not in body["topic"])
        if body["mode"] in ("discuss", "group"):
            require(body["topic"].strip() and not body.get("repeatDays"))
        if body["mode"] == "group":
            require(len(body["actors"]) >= 2 and not body.get("evolve") and not body.get("startAt"))
        # Scheduled work is silent unless opened. Duplicates do not notify.
        if body.get("repeatDays") or body.get("startAt"):
            require(not body.get("speak"))
    return action not in READS
