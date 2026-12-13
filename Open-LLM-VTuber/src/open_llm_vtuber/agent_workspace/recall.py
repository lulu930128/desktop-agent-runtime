"""Read attributed work from the journal without treating it as a user memory."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import re
import sqlite3
import unicodedata

from ..character_memory_retriever import query_terms, query_cutoff
from .records import citation_counts


_REQUEST = re.compile(
    r"研究|論文|論點|上次的工作|工作成果|你們的討論|你的報告|文獻|學術|共同討論|群聊|群組對話|一起聊|協作|合作|交接|進度|"
    r"\b(?:research|study|papers?|literature|collaboration|handoff)\b|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])",
    re.I,
)
_SYNTHESIS = re.compile(
    r"(?:你(?:們)?(?:寫|做|負責)?的|上次|之前|那份|先前|共同研究的|回顧|最近|最新).*?(?:彙整|綜合結論)|"
    r"\b(?:your|previous|last|our|joint)\b.*?\bsynthesis\b", re.I,
)
_FILLER = re.compile(
    r"你寫的|你做的|彙整稿?|綜合結論|\bsynthesis\b|你們|你的|你自己|我們|自己|上次|那[次份篇個]|之前|最近|最新|有關|關於|做過|當時|結論|結果|"
    r"提到|記得|哪一|怎麼|分享|發現|內容|還有|可以|現在|能否|請問|回顧|"
    r"\b(?:your|recent|latest|previous|about|last|you|that|any|recall|findings)\b", re.I,
)


def requested(query):
    return bool(_REQUEST.search(query) or _SYNTHESIS.search(query))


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
    phase = "synthesis" if _SYNTHESIS.search(query) else "write"
    # Compare topic metadata only. Never scan another author's paper bodies,
    # private growth notes, drafts or interrupted work for a match.
    rows = db.execute(
        """SELECT j.id,j.topic,j.parent,j.mode,s.phase,s.finished,s.seq FROM jobs j JOIN steps s ON s.job=j.id
           WHERE s.actor=? AND s.phase=? AND s.state='done' AND j.outcome='published'
             AND (?='' OR date(s.finished/1000,'unixepoch','localtime')<=?)
           ORDER BY s.finished DESC,j.rowid DESC""",
        (actor, phase, cutoff, cutoff),
    )
    in_group = bool(re.search("群聊|群組對話|一起聊", query))
    best, score = None, -1
    prefer_papers = bool(re.search(r"論文|文獻|\bpaper", query, re.I))
    for row in rows:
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
        return dict(job=row["id"], selectedBy=selected, actor=actor, topic=row["topic"],
                    phase=row["phase"], citationCounts=counts,
                    authoredAt=stamp, text=note["text"], references=references)
