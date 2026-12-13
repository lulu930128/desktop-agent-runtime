"""Delivery of a single canonical Today view to bounded clients.

Never truncate raw facts to estimate the size of the much smaller projection.
In particular, quality checks and duplicate suppression must see the whole input.
"""
from collections import Counter
from itertools import zip_longest
import json

from .contracts import MAX_LIMITATIONS
from .work_contracts import AttentionLevel


def _fits(reply, byte_limit):
    wire = json.dumps({"ok": True, **reply}, ensure_ascii=False, allow_nan=False)
    return len(wire.encode("utf-8")) <= byte_limit


def deliver_today(view, overview, *, byte_limit=None):
    """Full for desktop. Preserve ranked order, coverage and quality in compact GET."""
    data = view.to_dict()
    groups = {}
    stale = Counter()
    for item in data["items"]:
        source = item["source"]
        groups.setdefault(source, []).append(item["workId"])
        if item["stale"]:
            stale[source] += 1
    for row in overview:
        source = row["sourceId"]
        total = len(groups.get(source, ()))
        row.update(itemCount=total, returnedCount=total, staleItemCount=stale[source])
    data["sourceOverview"] = overview
    if byte_limit is None or _fits(data, byte_limit):
        return data

    # Round-robin across the already ranked sources. Slice the canonical order
    # afterwards so that the sections, order and badges describe the same rows.
    keys = [key for group in zip_longest(*groups.values()) for key in group if key]
    def preview(size):
        include = set(keys[:size])
        items = [item for item in data["items"] if item["workId"] in include]
        levels = Counter(item["level"] for item in items)
        counts = dict(data["counts"], total=len(items))
        for level in AttentionLevel:
            if level is not AttentionLevel.MUTED:
                counts[level.value] = levels[level.value]
        by_source = Counter(item["source"] for item in items)
        rows, limits = [], {}
        for row in overview:
            source = row["sourceId"]
            codes = list(row["limitations"])
            if by_source[source] < row["itemCount"] and "output_budget_exceeded" not in codes:
                codes = [*codes[:MAX_LIMITATIONS - 1], "output_budget_exceeded"]
            limits[source] = len(codes)
            rows.append(dict(row, returnedCount=by_source[source], limitations=codes))
        return dict(data, complete=False, items=items, counts=counts, sourceOverview=rows,
                    limitations=sorted(set(data["limitations"]) | {"source_limitations"}),
                    sourceStates=[dict(s, limitationCount=limits[s["integrationId"]])
                                  for s in data["sourceStates"]],
                    sections=[dict(s, itemIds=[k for k in s["itemIds"] if k in include])
                              for s in data["sections"]])

    low, high = 0, len(keys) - 1
    result = None
    while low <= high:
        position = (low + high) // 2
        candidate = preview(position)
        if _fits(candidate, byte_limit):
            result = candidate
            low = position + 1
        else:
            high = position - 1
    if result is None:
        raise ValueError("Today source metadata exceeds transport budget")
    return result
