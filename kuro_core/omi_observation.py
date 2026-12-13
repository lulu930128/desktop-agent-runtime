"""Cache observation receipts. Only the projection and its lineage cross into Core."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import hashlib
import json
import re

from .contracts import (
    AvailabilityStatus as A, ConnectionStatus as C, FreshnessStatus as F,
    Observation, isoformat_utc, parse_datetime,
)
from .storage import KuroCoreStore

TOOL = "omi-search::omi_read_market_overview"
CONTRACT = "omi.decision.v4"


@dataclass(frozen=True)
class Window:
    day: date
    used: int
    last: Observation | None
    receipt: Observation | None

    def due(self, policy, now):
        if self.used >= policy["dailyQueryBudget"]:
            return "daily_budget_reached"
        if self.last:
            due = self.last.received_at + timedelta(minutes=policy["intervalMinutes"])
            if now < due:
                return "waiting_interval"
        return "due"


def _read_row(conn, clause, args=()):
    row = conn.execute(
        "SELECT * FROM observations WHERE integration_id='omi' AND " + clause, args
    ).fetchone()
    if not row:
        return None
    value = KuroCoreStore.observation_from_row(row)
    if value.semantic_hash() != row["semantic_hash"]:
        raise ValueError("omi_observation_digest")
    return value


def reserve(store, zone, now, policy):
    """Check quota and insert its durable debit in one existing Core transaction.

    A crash after admission consumes that attempt. A missing result is unknown,
    never an instruction to retry the same operation on the next tick or boot.
    """
    day = now.astimezone(zone).date()
    start = datetime.combine(day, time.min, zone)
    with store.connect(write=True) as conn:
        used = conn.execute(
            """SELECT COUNT(*) FROM observations
               WHERE integration_id='omi' AND kind='cache_attempt'
                 AND received_at>=? AND received_at<?""",
            (isoformat_utc(start), isoformat_utc(start + timedelta(days=1))),
        ).fetchone()[0]
        last = _read_row(conn, "kind='cache_attempt' ORDER BY received_at DESC LIMIT 1")
        receipt = _read_row(conn, "idempotency_key=?", (last.observation_id + ":receipt",)) if last else None
        window = Window(day, used, last, receipt)
        if window.due(policy, now) != "due":
            return window, False
        attempt = Observation.create(
            integration_id="omi", kind="cache_attempt", source_ref=TOOL, title="OMI 快取查詢",
            summary="", received_at=now, availability=A.UNKNOWN, declared_freshness=F.UNKNOWN,
            idempotency_key=f"omi:cache:{day}:{used + 1}", details={"policy": policy},
        )
        if not KuroCoreStore.insert_observation(conn, attempt).created:
            raise ValueError("omi_duplicate_debit")
        return Window(day, used + 1, attempt, None), True


def receipt(attempt, received, *, failure="", envelope=None, execution_id=""):
    fields = dict(integration_id="omi", kind="cache_receipt", title="OMI 台股市場廣度",
                  source_ref=TOOL, idempotency_key=attempt.observation_id + ":receipt",
                  received_at=received)
    details = {"operationId": attempt.observation_id}
    if failure:
        denied = failure == "policy_denied"
        return Observation.create(
            **fields, summary="", availability=A.AUTH_REQUIRED if denied else A.OFFLINE,
            declared_freshness=F.UNKNOWN, connection=C.AUTH_REQUIRED if denied else C.DISCONNECTED,
            details=details, limitations=(failure,),
        ), None
    body = envelope
    execution = body["execution"]
    proof = execution["refresh_reconciliation"]
    if (body["contract_version"] != CONTRACT or body["caller_profile"] != "omi_search"
            or body["action"] != "omi.read_market_overview"
            or body["mode"]["effective"] != "data_only"
            or body["target"]["type"] != "market" or body["target"]["market"] != "TW"
            or body["target"]["id"] != "TW"
            or execution["selection"]["realtime_policy"] != "cache_only"
            or proof["request_policy_observed"] is not True
            or any(proof[key] is not False for key in (
                "attempted", "tool_run_attempted", "primary_reader_attempted",
                "provider_fetch_attempted", "provider_fetch_requested", "refresh_requested", "refresh_allowed"))
            or not re.fullmatch("[0-9a-f]{32}", execution_id)):
        raise ValueError("omi_cache_unverified")
    details.update(
        contract=CONTRACT, executionId=execution_id, noRefreshVerified=True,
        evidenceRef="evidence.data.market.breadth",
        responseSha256=hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False,
                                                  allow_nan=False).encode()).hexdigest(),
    )
    if (body["ok"] is not True or body["request_status"] != "completed"
            or body["execution_completed"] is not True or body["data_available"] is not True
            or body["status"]["cached_data_returned"] is not True):
        return Observation.create(
            **fields, summary="", availability=A.MISSING, declared_freshness=F.UNKNOWN,
            connection=C.CONNECTED, details=details, limitations=("omi_data_unavailable",),
        ), None
    evidence = body["evidence"]
    breadth = evidence["data"]["market.breadth"]
    stamp = parse_datetime(breadth["as_of"], field_name="omi.market.breadth.as_of")
    if stamp is None or stamp > received:
        raise ValueError("omi_source_time_invalid")
    quality = body["quality_status"]
    coverage = evidence["freshness_by_capability"]["market.breadth"]["coverage_status"]
    states = {"complete", "available", "ready", "partial", "missing", "unknown", "stale", "limited", "blocked"}
    if quality not in states or coverage not in states or breadth["status"] not in states:
        raise ValueError("omi_status_invalid")
    current = evidence["data"]["data.freshness"]["is_current"]
    freshness = F.CURRENT if current is True else F.STALE if current is False else F.UNKNOWN
    limits = []
    if quality not in {"complete", "available", "ready"}:
        limits.append("omi_quality_" + quality)
    if coverage != "complete" or breadth["status"] not in {"available", "complete", "ready"}:
        limits.append("omi_breadth_limited")
    if breadth.get("decision_usable") is not True:
        limits.append("omi_not_decision_usable")
    details.update(quality=quality, coverage=coverage, breadthStatus=breadth["status"])
    # Keep counts in the live view only. Restart restores the evidence pointer,
    # source time and limitations, never a competing historical market series.
    counts = [breadth.get(k) for k in ("advance_count", "decline_count", "unchanged_count")]
    if not all(type(v) is int and v >= 0 for v in counts) or coverage == "missing":
        limits.append("omi_counts_unavailable")
        counts = None
    return Observation.create(
        **fields, summary="僅供參考，來源涵蓋與時間以 OMI 為準。", observed_at=stamp,
        valid_until=received + timedelta(minutes=attempt.details["policy"]["intervalMinutes"]),
        availability=A.PARTIAL if limits else A.AVAILABLE, declared_freshness=freshness,
        connection=C.CONNECTED, details=details, limitations=limits,
    ), counts
