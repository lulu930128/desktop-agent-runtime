"""Validate a durable work item before the scheduler trusts its routing or inputs."""
from __future__ import annotations

import json
import re

from kuro_launcher.agent_work_contract import check


class WorkError(ValueError):
    """Only fixed, application-authored codes cross the owner boundary."""


def expect(ok, reason):
    if not ok:
        raise WorkError(reason)


def require(ok):
    expect(ok, "work_data_invalid")


def _malformed(_):
    raise WorkError("work_data_invalid")


def decode(raw, kind=dict):
    try:
        value = json.loads(raw, parse_constant=_malformed)
        require(isinstance(value, kind))
        return value
    except (ValueError, TypeError, RecursionError) as exc:
        raise WorkError("work_data_invalid") from exc


def actors(raw):
    names = decode(raw, list)
    require(names and all(isinstance(a, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", a) for a in names))
    require(len(set(names)) == len(names))
    return names


def plan(mode, names, speak):
    if mode == "explore":
        return [(names[0], phase) for phase in ("choose", "read", "write", "save")]
    phases = (["plan", "read"] if mode == "research" else []) + ["write"]
    if mode == "group":
        # A later reply hears the preceding text before playback finishes.
        phases = ["write", "speak"] if speak else ["write"]
        return [(a, phase) for a in names for phase in phases]
    rows = [(a, phase) for phase in phases for a in names]
    if len(names) > 1:
        rows.append((names[0], "synthesis"))
    if speak:
        rows.extend((a, "speak") for a in names)
    return rows


def validate(job, steps):
    """Re-apply the owner contract, including the exact actor/phase order.

    An absent step must never count as done. Extra steps may only replay a
    published contribution for its original author.
    """
    require(job["speak"] in (0, 1) and job["evolve"] in (0, 1))
    require(type(job["due"]) is int and 0 < job["due"] < 253402300800000)
    try:
        check(dict(action="create", operation=job["id"], mode=job["mode"], topic=job["topic"],
                   actors=job["actors"], reasoning_effort=job.get("reasoning_effort", {}), source=job["source"], repeatDays=job["repeatDays"],
                   speak=bool(job["speak"]), evolve=bool(job["evolve"])))
    except (TypeError, ValueError) as exc:
        raise WorkError("work_data_invalid") from exc
    expected = plan(job["mode"], job["actors"], job["speak"])
    require(len(steps) >= len(expected))
    for seq, step in enumerate(steps):
        phase, actor, status = step["phase"], step["actor"], step["state"]
        require(step["seq"] == seq and step["job"] == job["id"])
        result = step["result"]
        if seq < len(expected):
            require((actor, phase) == expected[seq])
            if phase == "speak" and status == "queued":
                require("target" not in result)
        else:
            require(job["outcome"] == "published" and phase == "speak")
            if status in ("queued", "running"):
                source = result.get("target")
                require(type(source) is int and 0 <= source < len(expected))
                require(expected[source] in ((actor,"write"), (actor,"synthesis")))
                require(steps[source]["state"] == "done" and steps[source]["result"].get("speech"))
        if job["state"] in {"queued", "running"}:
            require(status in {"queued", "running", "done"} or
                    (job["mode"] == "explore" and status == "skipped" and phase != "choose") or
                    (status == "cancelled" and job["outcome"] and phase == "speak"))
        if phase == "read":
            until = result.get("deferUntil", 0)
            require(type(until) is int and 0 <= until < 253402300800000)
            attempts = result.get("attempts", [])
            require(isinstance(attempts, list) and all(isinstance(a, dict) for a in attempts))
            items = result.get("items", [])
            require(isinstance(items, list) and all(isinstance(r, dict) and isinstance(r.get("ref"), str)
                                                  and r["ref"] for r in items))
            if status == "done":
                require(items)
        elif status == "done" and phase in {"plan", "write", "synthesis"}:
            body = result.get("query" if phase == "plan" else "text")
            require(isinstance(body, str) and body.strip())
    if job["mode"] == "explore":
        from .exploration import validate_steps
        validate_steps(job, steps)


def citation_counts(text, sources):
    """Count label occurrences separately from author labels and source IDs.

    Derived at read time, including old publications. Keep two versions of
    an arXiv record separate if their recorded identifiers differ.
    """
    marks = re.findall(r"\[((?:P\.)?S\d+\.\d+)\]", text)
    if not marks or any(not sources.get(key) for key in marks):
        return None
    return dict(mentions=len(marks), labels=len(set(marks)), sources=len({sources[key] for key in marks}))


def annotate_citations(steps, previous=()):
    """Add a read-only projection without changing published step receipts."""
    by_label = {}
    for prefix, rows in (("", steps), ("P.", previous)):
        for step in rows:
            if step["phase"] == "read" and step["state"] == "done":
                for item in step["result"].get("items", []):
                    if isinstance(item.get("label"), str):
                        by_label[prefix + item["label"]] = item["ref"]
    for step in steps:
        if step["phase"] in ("write", "synthesis") and step["state"] == "done":
            inherited = {r["label"]: r["ref"] for r in step["result"].get("priorSources", [])}
            counts = citation_counts(step["result"]["text"], {**inherited, **by_label})
            if counts:
                step["citationCounts"] = counts


def source_credits(steps):
    """Group references by identifier and actual contributions this round.

    Neither collecting a paper nor citing it in a final synthesis counts as
    a personal citation. Previous publications keep their own label space.
    """
    by_label = {}
    for step in steps:
        if step["phase"] == "read" and step["state"] == "done":
            for item in step["result"].get("items", []):
                if isinstance(item.get("label"), str):
                    by_label[item["label"]] = item
    sources = {}
    for step in steps:
        if step["phase"] != "write" or step["state"] != "done":
            continue
        for label in dict.fromkeys(re.findall(r"\[(S\d+\.\d+)\]", step["result"]["text"])):
            item = by_label.get(label)
            if not item:
                continue
            ref = item["ref"]
            source = sources.setdefault(ref, dict(ref=ref, title=item.get("title", ""), citedBy={}))
            source["citedBy"].setdefault(step["actor"], []).append(label)
    for row in sources.values():
        row["citedBy"] = [dict(actor=actor, labels=labels) for actor, labels in row["citedBy"].items()]
    return list(sources.values())
