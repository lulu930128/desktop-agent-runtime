"""A scoped view over Memory Core History V2. No retained copies or second truth."""
from __future__ import annotations

import re

# Current desktop detail budget, independent of the server's page size.
DETAILS = 12
PAGE = 100  # HistoryQuery.limit
REVIEW = re.compile(
    r"回顧|成長|整理|歷年今天|歷程|年度|這半年|做了什麼|哪些|幾次|振り返|\b(?:growth|review)\b",
    re.I,
)


def _representative(rows):
    """Include both ends of the interval and varied outcomes, then fill date gaps."""
    if len(rows) <= DETAILS:
        return rows
    chosen = {0, len(rows) - 1}
    groups = set()
    for i, row in enumerate(rows):
        group = (row.get("domain"), row.get("kind"), row.get("progress_status"))
        if group not in groups:
            chosen.add(i)
            groups.add(group)
        if len(chosen) == DETAILS:
            break
    while len(chosen) < DETAILS:
        indices = sorted(chosen)
        left, right = max(zip(indices, indices[1:]), key=lambda pair: pair[1] - pair[0])
        chosen.add((left + right) // 2)
    return [rows[i] for i in sorted(chosen)]


def history_view(api, actor, project, question, filters):
    """Use the owner's topic ranking or review the whole visible date interval."""
    review = bool(REVIEW.search(question)) and not filters.get("states_only")
    request = dict(
        role=actor, project=project, external=True, purpose="reference",
        limit=PAGE if review else DETAILS, **filters,
    )
    rows = []
    seen = set()
    timeline = None
    offset = 0
    while True:
        response = api.post("history/query", json=dict(request, offset=offset))
        response.raise_for_status()
        data = response.json()
        if timeline is None:
            timeline = data
        elif data["total"] != timeline["total"] or data.get("coverage") != timeline.get("coverage"):
            raise ValueError("History coverage changed during review")
        for row in data["items"]:
            if row.get("applicable") is not True:
                continue
            if row["record_id"] in seen:
                raise ValueError("Unstable history page")
            seen.add(row["record_id"])
            rows.append(row)
        following = data.get("next_offset")
        if not review or following is None:
            break
        if (type(following) is not int or following != offset + len(data["items"])
                or following <= offset or following >= timeline["total"]):
            raise ValueError("Invalid history cursor")
        offset = following

    if review:
        # A topic query is sorted by semantic match first, then by date.
        rows.sort(key=lambda row: row.get("occurred_start") or row.get("recorded_at") or "", reverse=True)
        timeline["detail_selection"] = "representative" if len(rows) > DETAILS else "visible"
        rows = _representative(rows)
    timeline["items"] = rows
    timeline["omitted_from_prompt"] = timeline["total"] - len(rows)
    for key in ("next_offset", "day_counts", "day_counts_truncated"):
        timeline.pop(key, None)
    return timeline
