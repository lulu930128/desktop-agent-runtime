"""Use the original cadence and explicit provider responses for safe public GETs."""
from __future__ import annotations

DAY_MS = 86400000


def next_slot(job, now):
    every = job["repeatDays"] * DAY_MS
    return job["due"] + every * max(1, (now - job["due"]) // every + 1)


def _transient(row):
    code = row.get("http") or 0
    return (code in (408, 429) or 500 <= code <= 599
            or row.get("error") in {"paper_no_matches", "paper_read_failed", "paper_source_cooling"})


def read_receipt(job, previous, result, error, now):
    """Do not repeat a model, a write, or a rejected request.

    Wait through one reset window for an explicitly temporary refusal.
    If the service is still unavailable, a one-off job needs attention.
    A subscription may continue on its own next requested slot.
    """
    attempts = result.get("attempts", [])
    if previous.get("attempts"):
        result = dict(result, attempts=previous["attempts"] + attempts)
    if not error or not attempts or not all(map(_transient, attempts)):
        return result
    resets = [a["retryAt"] for a in attempts if a.get("retryAt", 0) > now]
    if resets and not previous.get("waitedForReset"):
        return dict(result, deferUntil=min(resets), waitedForReset=True)
    if job["repeatDays"]:
        due = next_slot(job, now)
        # A single selected provider can specify a longer wait than the
        # requested cadence. Other eligible sources keep their own schedules.
        if resets and all(a.get("retryAt", 0) > due for a in attempts):
            due = min(resets)
        return dict(result, deferUntil=due)
    return result
