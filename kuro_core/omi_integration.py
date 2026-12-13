"""Core owns cadence and receipts. The registered tool owns the cache read."""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import logging
from threading import RLock, Thread
from zoneinfo import ZoneInfo

from .assistant_settings import validate_settings
from .contracts import AvailabilityStatus as A, isoformat_utc
from .hub_integration import observation, source_result
from .omi_observation import TOOL, receipt, reserve
from .storage import KuroCoreStore
from .work_evidence import WorkEvidenceRead, identity
from .work_contracts import ActionKind, EvidenceKind, SourceEvidence

LOG = logging.getLogger(__name__)


def _utc():
    return datetime.now(timezone.utc)


class OmiIntegration:
    def __init__(self, settings, *, store=None, reader=None, zone="UTC", clock=_utc):
        self.settings, self.store, self.reader = settings, store, reader
        self.zone, self.clock = ZoneInfo(zone), clock
        self.lock = RLock()
        self.window = self.counts = self.worker = self.request = None
        self.closed = False
        self.blocked = ""
        if reader is not None:
            if store is None:
                raise ValueError("omi_store_required")
            settings.omi_status = self.status

    def status(self, policy):
        now = self.clock()
        with self.lock:
            w = self.window
            active = bool(self.worker and self.worker.is_alive())
            available = self.reader is not None and not self.blocked and not self.closed
            same_day = w and w.day == now.astimezone(self.zone).date()
            if not policy["enabled"]:
                reason = "disabled"
            elif not policy["dailyQueryBudget"]:
                reason = "query_budget_zero"
            elif not available:
                reason = self.blocked or "canonical_cache_consumer_unavailable"
            elif active:
                reason = "in_progress"
            else:
                reason = w.due(policy, now) if same_day else "checking_ledger"
            record = w.receipt if w else None
            return {
                "requestedEnabled": policy["enabled"], "executionAvailable": available,
                "reason": reason, "allowed": reason == "due", "inProgress": active,
                "queriesUsedToday": w.used if same_day else None,
                "lastAttemptAt": isoformat_utc(w.last.received_at) if w and w.last else None,
                "lastObservationAt": isoformat_utc(record.observed_at) if record else None,
                "lastResultAt": isoformat_utc(record.received_at) if record else None,
                "lastResult": (record.availability.value if record else "pending" if active else
                               "unknown" if w and w.last else None),
                "idempotencyVerified": w is not None and self.blocked != "ledger_unavailable",
            }

    def tick(self, stop):
        if self.reader is None or self.closed or stop.is_set():
            return
        # Lock order is settings -> integration. No database or network I/O under either.
        try:
            policy = self.settings.observation_policy()
        except (ValueError, OSError):
            return
        with self.lock:
            if self.status(policy)["reason"] not in {"checking_ledger", "due"}:
                return
            self.worker = Thread(target=self._run, args=(policy, stop),
                                 name="kuro-core-omi-cache", daemon=True)
            self.worker.start()

    def _run(self, policy, stop):
        def admitted():
            return not self.closed and not stop.is_set() and self.settings.observation_policy() == policy

        async def query():
            with self.lock:
                self.request = asyncio.current_task()
            try:
                if not admitted():
                    raise asyncio.CancelledError()
                return await self.reader(admitted)
            finally:
                with self.lock:
                    self.request = None

        try:
            if not admitted():
                return
            window, due = reserve(self.store, self.zone, self.clock(), policy)
            with self.lock:
                self.window, self.counts = window, None
            if not due:
                return
            try:
                body, execution_id = asyncio.run(query())
                result, counts = receipt(window.last, self.clock(), envelope=body, execution_id=execution_id)
            except asyncio.CancelledError:
                result, counts = receipt(window.last, self.clock(), failure="cancelled")
            except PermissionError:
                with self.lock:
                    self.blocked = "policy_denied"
                result, counts = receipt(window.last, self.clock(), failure="policy_denied")
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                result, counts = receipt(window.last, self.clock(), failure="omi_contract_unverified")
            except Exception:
                result, counts = receipt(window.last, self.clock(), failure="omi_cache_unavailable")
            with self.store.connect(write=True) as conn:
                KuroCoreStore.insert_observation(conn, result)
            with self.lock:
                self.window, self.counts = replace(window, receipt=result), counts
        except Exception:
            with self.lock:
                self.blocked = "ledger_unavailable"
            LOG.error("Core OMI accounting unavailable. Stopped observation until owner restart.")

    def close(self):
        with self.lock:
            self.closed = True
            worker, task = self.worker, self.request
            if task is not None:
                task.get_loop().call_soon_threadsafe(task.cancel)
        if worker:
            worker.join(timeout=3)
            if worker.is_alive():
                raise RuntimeError("OMI integration reader did not stop")

    def work(self, now):
        try:
            policy = validate_settings(self.settings.read({})["settings"])["omi"]
        except (OSError, ValueError, TypeError, KeyError):
            policy = None
        with self.lock:
            status = self.status(policy) if policy else {
                "executionAvailable": False, "reason": "settings_unavailable",
                "queriesUsedToday": None, "idempotencyVerified": False,
            }
            record = self.window.receipt if self.window and policy and policy["enabled"] else None
            counts = self.counts
        details = {
            **status, "policy": policy, "enabled": policy["enabled"] if policy else None,
            "analysisOwner": "Conversation omi.ask / omi.decision.v4", "tool": TOOL,
            "requiredEnvelope": {"realtime_policy": "cache_only", "allow_llm": False,
                                 "allow_external_fetch": False, "allow_write": False},
        }
        if not record or record.received_at > now:
            reasons = [status["reason"]]
            if status.get("lastResult") == "unknown":
                reasons.append("receipt_unknown")
            if self.reader is None:
                reasons.extend(["no_refresh_not_verified", "quota_ledger_unavailable"])
            return WorkEvidenceRead((), observation("omi", now, availability=A.MISSING,
                                                    limitations=reasons, details=details))
        details.update(record.details)
        facts = ()
        if record.observed_at is not None:
            summary = record.summary
            if counts:
                details["breadth"] = dict(zip(("advance", "decline", "unchanged"), counts))
                summary = f"上漲 {counts[0]}、下跌 {counts[1]}、持平 {counts[2]}。{summary}"
            facts = (SourceEvidence(
                evidence_id=record.observation_id, integration_id="omi", kind=EvidenceKind.REFERENCE,
                source_ref=TOOL, dedup_key=identity("omi", "cache", record.idempotency_key),
                title=record.title, summary=summary, action_kind=ActionKind.NONE,
                observed_at=record.observed_at, received_at=record.received_at, valid_until=record.valid_until,
                availability=record.availability, freshness=record.effective_freshness(as_of=now),
                connection=record.connection, metadata={"limitations": list(record.limitations), **record.details},
            ),)
        return WorkEvidenceRead(facts, replace(record, kind="source_status", details=details))

    def read(self, query):
        if query:
            raise ValueError("OMI does not accept query fields")
        return source_result(self.work(self.clock()), as_of=self.clock())
