"""Read-only projections of the owner's journal and actor workspace."""
from __future__ import annotations

import asyncio
import re

from ..mcpp.privacy import file_text_is_public, safe_text
from . import peer_review, space_files
from .records import WorkError, decode, expect

PAGE = 24
KEY = re.compile(r"[0-9a-f]{32}")
BIBLIOGRAPHY = re.compile(r"https://(?:arxiv\.org/abs/|openalex\.org/|doi\.org/)[^\s<>\\]+")
VIEWS = {"research", "activity", "shared", "experiments", "peers"}


def _page(rows):
    return dict(rows=rows[:PAGE], before=rows[PAGE - 1]["cursor"] if len(rows) > PAGE else None)


def _jobs(j, actor, kind, before, topic, q):
    """Membership comes from steps and is confirmed against the validated job.

    A common thread can outlive a scheduler series. A separate series can
    have the same title. Only the persisted topic ID identifies a continuation.
    """
    clauses = {
        "research": """j.id IN (SELECT id FROM research)
            OR (j.mode='explore' AND (topicKey IS NOT NULL OR j.state='blocked'))""",
        "activity": "j.mode='explore' AND (c.finished IS NOT NULL OR j.state='blocked')",
        "shared": "json_array_length(j.actors)>1",
    }
    # A manual handoff starts another schedule. Keep its series separate,
    # but include follow-up discussions even if the author cites no papers.
    # Trace only through publications this same actor can read. UNION (not
    # UNION ALL) also terminates on a malformed parent cycle.
    matches = f"""
        WITH RECURSIVE visible AS (
            SELECT j.rowid AS ordinal,j.id,j.series,j.mode,j.parent,j.updated,j.state,j.outcome,j.topic,j.actors
            FROM jobs j WHERE EXISTS (SELECT 1 FROM steps s WHERE s.job=j.id AND s.actor=?)
              AND EXISTS (SELECT 1 FROM json_each(j.actors) WHERE value=?)
        ), research(id) AS (
            SELECT id FROM visible v WHERE v.mode='research'
                OR (v.mode='discuss' AND EXISTS (SELECT 1 FROM steps t WHERE t.job=v.id
                                                   AND json_array_length(t.result,'$.priorCitations')>0))
            UNION
            SELECT n.id FROM research r JOIN visible p ON p.id=r.id
              JOIN visible n ON n.parent=p.id AND n.mode='discuss'
            WHERE p.state='completed' AND p.outcome='published'
        )
        SELECT j.id, j.ordinal, j.updated, j.state, j.outcome,
          CASE WHEN j.mode='explore' THEN NULLIF(json_extract(c.result,'$.topicId'),'')
               ELSE j.series END AS topicKey
        FROM visible j LEFT JOIN steps c ON c.job=j.id AND c.phase='choose'
        WHERE ({clauses[kind]}) AND (?='' OR topicKey=?)
          AND (?='' OR instr(lower(j.topic),lower(?)) OR instr(lower(json_extract(c.result,'$.question')),lower(?)))
    """
    filters = (actor, actor, topic, topic, q, q, q)
    cursor = j.db.execute(f"""
        SELECT id, ordinal, topicKey FROM ({matches}) WHERE ordinal<?
        ORDER BY ordinal DESC LIMIT ?
    """, (*filters, before, PAGE + 1))
    rows = []
    for key, pos, thread in list(cursor):
        job = j.detail(key)
        if job.get("problem") or actor not in job["actors"]:
            rows.append(dict(job=key, cursor=pos, state="blocked", problem="work_data_invalid"))
            continue
        steps = job["steps"]
        pick = steps[0]["result"] if job["mode"] == "explore" else {}
        output = next((s["result"] for s in reversed(steps) if s["phase"] in ("synthesis", "write")
                       and s["state"] == "done"), {})
        rows.append(dict(job=key, cursor=pos, experience=job.get("experience"), title=safe_text(job["topic"], limit=768),
                         topic=thread, actors=job["actors"], mode=job["mode"], state=job["state"],
                         outcome=job["outcome"], at=job["updated"], choice=pick.get("choice"),
                         reason=safe_text(pick.get("reason") or "", limit=800),
                         querySkipped=pick.get("querySkipped"),
                         question=safe_text(pick.get("question") or "", limit=800),
                         takeaway=safe_text((job["experience"].get("reflection") if job.get("authoredNotes")
                                             else output.get("takeaway")) or "", limit=800),
                         error=next((s["error"] for s in steps if s["error"]), None)))
    page = _page(rows)
    if topic and kind == "research":
        total, saved, rejected, blocked, first = j.db.execute(f"""
            SELECT count(*), count(*) FILTER (WHERE outcome IN ('saved','published')),
                   count(*) FILTER (WHERE outcome='draft_rejected'),
                   count(*) FILTER (WHERE state='blocked'), min(updated)
            FROM ({matches})
        """, filters).fetchone()
        if total:
            page["progress"] = dict(total=total, saved=saved, rejected=rejected, blocked=blocked, first=first)
    return page


def _experiments(j, actor, before):
    rows = []
    # Legacy receipts without a validated work association are not guessed.
    result = j.db.execute("""
        SELECT i.rowid, i.stamp, i.result, r.result
        FROM commands i JOIN commands r ON r.operation='personal:'||i.digest
        JOIN steps s ON s.job=json_extract(i.result,'$.job') AND s.seq=json_extract(i.result,'$.seq')
        JOIN jobs j ON j.id=s.job AND j.mode='explore'
        WHERE i.operation GLOB 'lab-run:*' AND i.rowid<? AND s.actor=?
          AND json_extract(i.result,'$.actor')=? AND j.actors=json_array(?)
        ORDER BY i.rowid DESC LIMIT ?
    """, (before, actor, actor, actor, PAGE + 1))
    for pos, at, index, raw in result:
        ref, receipt = decode(index), decode(raw)
        project = ref["project"]
        location = receipt.get("outputs")
        if location and not location.startswith(f"Projects/{project}/"):
            location = None
        rows.append(dict(cursor=pos, job=ref["job"], project=project, at=at,
                         success=receipt.get("ok") is True, reason=receipt.get("reason"),
                         exit=receipt.get("exit"), outputs=location,
                         log=safe_text(receipt.get("result") or "", limit=6000)))
    return _page(rows)


def _paper(item, actor, inherited=False):
    url = item.get("url") or ""
    return dict(label=item.get("label"), ref=item["ref"], title=safe_text(item.get("title") or "", limit=900),
                level=item.get("level"), by=actor, inherited=inherited, date=item.get("date"),
                url=url if BIBLIOGRAPHY.fullmatch(url) else None,
                abstract=safe_text(item.get("abstract") or "", limit=1600))


def _revision(j, actor, key):
    expect(j.db.execute("SELECT 1 FROM steps WHERE job=? AND actor=?", (key, actor)).fetchone(), "REJECTED")
    job = j.detail(key)
    expect(not job.get("problem") and actor in job["actors"] and job["mode"] in ("explore", "research", "discuss"), "REJECTED")
    notes, sources, errors = [], {}, []
    for step in job["steps"]:
        phase, value, author = step["phase"], step["result"], step["actor"]
        if step["error"]:
            errors.append(dict(by=author, phase=phase, reason=step["error"]))
        if phase == "read":
            for item in value.get("items", ()):
                sources[item["label"]] = _paper(item, author)
        if phase in ("write", "synthesis") and step["state"] == "done":
            for item in value.get("priorSources", ()):
                sources[item["label"]] = _paper(item, author, True)
            notes.append(dict(by=author, phase=phase, text=safe_text(value["text"], limit=64000),
                              prior=value.get("priorRevision"), citations=[*value.get("citations", ()),
                              *value.get("priorCitations", ())]))
    inherited = {label for note in notes for label in note["citations"]
                 if label.startswith("P.") and label not in sources}
    if inherited and job.get("parent"):
        # A user-authorized handoff can have a different author. Return only
        # the cited public bibliography, never that author's private job.
        from .recall import _citations
        published = j.db.execute("SELECT 1 FROM jobs WHERE id=? AND state='completed' AND outcome='published'",
                                 (job["parent"],)).fetchone()
        if published:
            for item in _citations(j.db, job["parent"], inherited, "P."):
                sources[item["label"]] = _paper(item, item["collectedBy"], True)
    saved = next((s["result"] for s in job["steps"] if s["phase"] == "save" and s["state"] == "done"), {})
    comparison = None
    if job.get("parent") and j.db.execute("""
        SELECT 1 FROM jobs p JOIN steps s ON s.job=p.id AND s.actor=?
        WHERE p.id=? AND p.mode IN ('research','discuss') AND p.series!=?
          AND p.state='completed' AND p.outcome='published'
          AND EXISTS (SELECT 1 FROM json_each(p.actors) WHERE value=?)
    """, (actor, job["parent"], job["series"], actor)).fetchone():
        parent = j.detail(job["parent"])
        if not parent.get("problem") and actor in parent["actors"]:
            comparison = parent["id"]
    return dict(job=key, state=job["state"], outcome=job["outcome"], at=job["updated"],
                comparisonParent=comparison, experience=job.get("experience"),
                title=safe_text(job["topic"], limit=768), notes=notes, sources=list(sources.values()),
                digest=saved.get("digest"), errors=errors)


def _workspace(actor, kind, path, offset):
    try:
        if kind == "list":
            entries = space_files.operate(actor, "list", path)["entries"]
            return dict(entries=entries[offset:offset+80], total=len(entries))
        text = space_files.operate(actor, "read", path, max_bytes=256 * 1024)["text"]
        if "\x00" in text or not file_text_is_public(text):
            return dict(problem="preview_unavailable")
        return dict(text=text)
    except WorkError as exc:
        return dict(problem=str(exc) if str(exc) == "preview_too_large" else "preview_unavailable")


async def read(j, actor, action, payload):
    if action == "workspace":
        kind, path, offset = payload.get("kind"), payload.get("path"), payload.get("offset", 0)
        expect({"kind", "path"} <= payload.keys() <= {"kind", "path", "offset"} and kind in ("list", "read")
               and isinstance(path, str) and len(path) < 1500 and type(offset) is int and 0 <= offset < 2**31
               and (kind == "list" or not offset), "INVALID")
        data = await asyncio.to_thread(_workspace, actor, kind, path, offset)
    elif action == "revision":
        expect(payload.keys() == {"job"} and isinstance(payload["job"], str)
               and KEY.fullmatch(payload["job"]), "INVALID")
        data = _revision(j, actor, payload["job"])
    else:
        kind, before = payload.get("kind"), payload.get("before", 2**53-1)
        topic, query = payload.get("topic", ""), payload.get("q", "")
        expect(action == "library" and payload.keys() <= {"kind", "before", "topic", "q"}
               and isinstance(kind, str) and kind in VIEWS and type(before) is int and 0 < before < 2**53
               and isinstance(topic, str) and (not topic or KEY.fullmatch(topic))
               and isinstance(query, str) and len(query) <= 120 and "\0" not in query, "INVALID")
        if kind in ("peers", "experiments"):
            expect(not topic and not query, "INVALID")
        if kind == "peers":
            expect("before" not in payload, "INVALID")
            data = dict(rows=[{key: value for key, value in note.items() if key != "excerpt"}
                              for note in peer_review.letters(j, actor)])
        elif kind == "experiments":
            data = _experiments(j, actor, before)
        else:
            data = _jobs(j, actor, kind, before, topic, query.strip())
    return dict(ok=True, actor=actor, **data)
