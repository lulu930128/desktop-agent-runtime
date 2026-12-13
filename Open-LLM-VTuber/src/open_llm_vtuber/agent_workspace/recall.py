"""Read attributed work from the journal without treating it as a user memory."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import re
import sqlite3
import unicodedata

from ..character_memory_retriever import query_terms, query_cutoff
from .records import actors, citation_counts, decode, source_credits, validate


_REQUEST = re.compile(
    r"研究|論文|論點|上次的工作|工作成果|你們的討論|你的報告|文獻|學術|共同討論|群聊|群組對話|一起聊|協作|合作|交接|進度|"
    r"\b(?:research|study|papers?|literature|collaboration|handoff)\b|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])",
    re.I,
)
_SYNTHESIS = re.compile(
    r"(?:你(?:們)?(?:寫|做|負責)?的|上次|之前|那份|先前|共同研究的|回顧|最近|最新).*?(?:彙整|綜合結論)|"
    r"\b(?:your|previous|last|our|joint)\b.*?\bsynthesis\b", re.I,
)
_TEAM = re.compile(
    r"你們|兩人|兩位|各自|共同|一起|團隊|夥伴|合寫|分工|大家|同伴|各人|分別引用|"
    r"你(?:跟|和|與).+?(?:研究|引用|看法|意見)|"
    r"\b(?:your team|both of you|joint|together|each of you|co-?authors?)\b", re.I,
)
_PERSONAL = re.compile(
    r"只(?:問|看|要|列出|說)你(?!們)|你(?:寫|做|負責)的[^，。？！]*彙整|"
    r"你(?:自己)?的個人稿|你自己的(?:稿件|研究)|\byour own\b", re.I,
)
_FILLER = re.compile(
    r"你寫的|你做的|彙整稿?|綜合結論|\bsynthesis\b|你們|你的|你自己|我們|自己|上次|那[次份篇個]|之前|最近|最新|有關|關於|做過|當時|結論|結果|"
    r"提到|記得|哪一|怎麼|分享|發現|內容|還有|可以|現在|能否|請問|回顧|"
    r"\b(?:your|recent|latest|previous|about|last|you|that|any|recall|findings)\b", re.I,
)


def _team_review(query):
    return bool(_TEAM.search(query) and not _PERSONAL.search(query))


def requested(query):
    return bool(_REQUEST.search(query) or _SYNTHESIS.search(query) or
                (_team_review(query) and re.search(r"引用|分工|上次|上回|先前|之前|前次|最近|回顧", query)))


def parent_publication(db, key):
    """Keep the immediate published bibliography through quiet tracking cycles."""
    seen = set()
    while key:
        if key in seen:
            raise ValueError("work_parent_cycle")
        seen.add(key)
        row = db.execute("SELECT parent,outcome FROM jobs WHERE id=?", (key,)).fetchone()
        if not row or row["outcome"] != "unchanged":
            break
        key = row["parent"]
    return key


def _choose(db, actor, query):
    query = unicodedata.normalize("NFKC", query).casefold()
    target = re.search(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", query)
    terms = query_terms(_FILLER.sub(" ", _REQUEST.sub(" ", query)))
    cutoff = query_cutoff(query)
    joint = _team_review(query)
    phase = "synthesis" if _SYNTHESIS.search(query) and not joint else "write"
    # Compare topic metadata only. Never scan another author's paper bodies,
    # private growth notes, drafts or interrupted work for a match.
    rows = db.execute(
        """SELECT j.id,j.topic,j.parent,j.mode,j.actors,s.phase,s.finished,s.seq FROM jobs j JOIN steps s ON s.job=j.id
           WHERE s.actor=? AND s.phase=? AND s.state='done' AND j.outcome='published'
             AND (?='' OR date(s.finished/1000,'unixepoch','localtime')<=?)
           ORDER BY s.finished DESC,j.rowid DESC""",
        (actor, phase, cutoff, cutoff),
    )
    in_group = bool(re.search("群聊|群組對話|一起聊", query))
    best, score = None, -1
    prefer_papers = bool(re.search(r"論文|文獻|\bpaper", query, re.I))
    for row in rows:
        try:
            members = actors(row["actors"])
        except ValueError:
            continue
        if actor not in members or (joint and len(members) < 2):
            continue
        if target:
            if row["id"] == target[0]:
                return row, "id"
            continue
        if (row["mode"] == "group") != in_group:
            continue
        topic = unicodedata.normalize("NFKC", row["topic"]).casefold()
        weight = sum(len(term) for term in terms if term in topic)
        if row["mode"] == "research" and not weight and prefer_papers:
            weight = 0.5
        if weight > score:
            best, score = row, weight
    if score >= 1:
        return best, "topic"
    # A fresh topic alone is not a request for an unrelated paper. Only
    # fall back for a generic/recent question or an unspecified prior task.
    if terms and not re.search(
        r"最新|上次|之前|那[次份篇個]|做過|最近|你們的|你的|進度|什麼|哪些|"
        r"\b(?:my|your|recent|last|previous|latest)\b", query,
    ):
        return None, ""
    return best, "most_recent"


def _citations(db, job, labels, prefix=""):
    if not job or not labels:
        return []
    rows = db.execute("SELECT actor,result FROM steps WHERE job=? AND phase='read' AND state='done'", (job,))
    return [
        dict(label=prefix + item["label"], ref=item["ref"], collectedBy=row["actor"], title=item["title"],
             url=item["url"], level=item["level"], date=item.get("date", ""))
        for row in rows for item in json.loads(row["result"]).get("items", [])
        if prefix + item["label"] in labels
    ]


def _joint_publication(db, key, actor):
    """An explicit participant request only exposes published work.

    Select the same validated contribution order as the Qt reader. Private
    growth, speech, search plans, job events and other jobs stay out.
    """
    job = dict(db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())
    job["actors"] = actors(job["actors"])
    if job["outcome"] != "published" or actor not in job["actors"] or len(job["actors"]) < 2:
        return None
    steps = [
        dict(step, result=decode(step["result"]) if step["result"] is not None else {})
        for step in db.execute("SELECT * FROM steps WHERE job=? ORDER BY seq", (key,))
    ]
    validate(job, steps)
    contributions = []
    for step in steps:
        if step["phase"] not in {"write", "synthesis"}:
            continue
        if step["state"] != "done":
            return None
        note = step["result"]
        takeaway = note.get("takeaway", "")
        if job["mode"] == "group":
            takeaway = note["text"]
        contributions.append(dict(actor=step["actor"], phase=step["phase"],
                                  takeaway=takeaway if isinstance(takeaway, str) else ""))
    sources = source_credits(steps)
    return dict(contributions=contributions, sources=sources, distinctSources=len(sources),
                sharedSources=sum(len(s["citedBy"]) > 1 for s in sources))


def authored_note(path, actor, query):
    """Run on a worker thread, reading one consistent committed snapshot."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        row, selected = _choose(db, actor, query)
        if not row:
            return None
        result = db.execute("SELECT result FROM steps WHERE job=? AND seq=?",
                            (row["id"], row["seq"])).fetchone()
        note = json.loads(result["result"])
        references = _citations(db, row["id"], note.get("citations"))
        if note.get("priorCitations"):
            parent = parent_publication(db, row["parent"])
            references.extend(_citations(db, parent, note["priorCitations"], "P."))
        stamp = datetime.fromtimestamp(row["finished"] / 1000, timezone.utc).isoformat()
        counts = citation_counts(note["text"], {r["label"]:r["ref"] for r in references})
        work = dict(job=row["id"], selectedBy=selected, actor=actor, topic=row["topic"],
                    phase=row["phase"], citationCounts=counts,
                    authoredAt=stamp, text=note["text"], references=references)
        if _team_review(query):
            joint = _joint_publication(db, row["id"], actor)
            if joint:
                work["jointPublication"] = joint
        return work
