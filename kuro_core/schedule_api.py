"""Schedule capability: persistence lease, worker and Schedule-only routes."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .api_server import ApiConflict
from .schedule_contract import ScheduleConflict, prepare_item, zone, day
from .schedule_notifications import ScheduleNotifications
from .schedule_store import ScheduleStore
from .calendar_service import Calendar,destination
from .storage import KuroCoreStore, SCHEMA_VERSION

LOG = logging.getLogger(__name__)


class ScheduleCapability:
    def __init__(self, db_path, *, default_timezone="UTC"):
        self.store = ScheduleStore(db_path)
        self.timezone = str(zone(default_timezone))
        self.notifications = ScheduleNotifications(self.store, self.timezone)
        self.stop_event = threading.Event()
        self.requested_horizon=None
        self.horizon_lock=threading.Lock()
        self.window_requested=threading.Event()
        self.worker = None
        self.materialization = "pending"
        self.notification_status = "pending"
        self._lease = None
        try:
            lock_path = Path(str(self.store.path) + ".service.lock")
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            self._lease = lock_path.open("a+b")
            if lock_path.stat().st_size == 0:
                self._lease.write(b"0")
                self._lease.flush()
            self._lease.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            KuroCoreStore(db_path).initialize()
            self.calendar = Calendar(self.store, self.timezone)
        except Exception:
            if self._lease:
                self._lease.close()
            raise

    def start(self):
        if self.worker:
            return
        self.worker = threading.Thread(target=self._materialize, daemon=True)
        self.worker.start()
        self.calendar.start()

    def stop(self):
        self.stop_event.set()
        self.window_requested.set()
        self.calendar.stop()
        if self.worker:
            self.worker.join(timeout=12)
            if self.worker.is_alive():
                raise RuntimeError("Materialization did not stop; retain the database lease")
        if self._lease:
            self._lease.close()
            self._lease = None

    def _materialize(self):
        while not self.stop_event.is_set():
            self.window_requested.clear()
            if self.stop_event.is_set():break
            try:
                horizon = (datetime.now(timezone.utc).date()+timedelta(days=10)).isoformat()
                with self.horizon_lock:
                    target=max(horizon,self.requested_horizon or horizon)
                result = self.store.advance(target)
                if result["complete"]:
                    with self.horizon_lock:
                        if (self.requested_horizon or "")<=target:self.requested_horizon=None
                self.materialization = "complete" if result["complete"] else "incomplete"
                self.notifications.tick()
                self.notification_status = "running"
            except Exception:
                self.materialization = "failed"
                self.notification_status = "failed"
                LOG.exception("Core schedule materialization failed")
            self.window_requested.wait(5)

    def status(self):
        return {"contract": "kuro.core.schedule.v1", "schema": SCHEMA_VERSION,
                "materialization": self.materialization,
                "notificationScheduler": self.notification_status,
                "timezone": self.timezone,
                "today": datetime.now(zone(self.timezone)).date().isoformat()}

    def register_routes(self, api):
        for route, handler in {
            "notifications": self._notifications,
            "overview": lambda query: {"schedule": self.status(), "calendar": self.calendar.status()},
            "calendar": lambda query: {"calendar": self.calendar.status()},
            "view": self._view,
            "agenda":self._agenda,
            "item": self._item,
        }.items():
            api.register("GET", f"/v1/schedule/{route}", handler)
        for route, handler in {
            "calendar": self._calendar_command,
            "mutate": self._mutate,
            "prepare": self._prepare,
            "notification-action": self._notification_action,
            "notification-command": self._notification_command,
            "materialize": self._advance,
        }.items():
            api.register("POST", f"/v1/schedule/{route}", handler)

    def _view(self, query):
        if set(query)-{"start", "end", "timezone", "limit", "offset"}:
            raise ValueError("Unknown view fields")
        start_date = query.get("start", datetime.now(zone(self.timezone)).date().isoformat())
        from .calendar_store import state,digest
        snapshot = {}
        def capture(db):
            snapshot.update(state(db))
            snapshot.update(self.calendar.pending(db))
            snapshot["generation"]=db.execute("SELECT version FROM schedule_generation WHERE id=1").fetchone()[0]
        result = self.store.view(start_date, query.get("end", (day(start_date)+timedelta(days=1)).isoformat()),
                               query.get("timezone", self.timezone),
                               limit=int(query.get("limit", "200")), offset=int(query.get("offset", "0")),
                               snapshot=capture)

        status = self.calendar.status(snapshot)
        covered = any(a <= start_date and b >= result["endDateExclusive"] for a,b in status.get("coverage", []))
        if status.get("account") and (not covered or status["stale"]):
            result["coverage"]="incomplete"
            result["limitations"].append("google_coverage_incomplete")
        version=digest([getattr(self,"instance_id",""),snapshot["generation"],
                        {k:status.get(k) for k in ("account","calendarId","role","status","coverage","operations","desktopReminders","authorization","authorizationFailure","credentialPresent","syncFailure")}])
        return {**result, "version":version,"instanceId":getattr(self,"instance_id",""),"source": "mixed" if status.get("account") else "local",
                "externalSync": status["status"], "calendar": status}

    def _agenda(self,query):
        today=day(self.status()["today"])
        view=self._view(dict(start=today.isoformat(),end=(today+timedelta(days=7)).isoformat()))
        status=view["calendar"]
        result={k:view[k] for k in ("version","instanceId","asOf","timezone","startDate","endDateExclusive","coverage","limitations","total")}
        result.update(contract="kuro.core.agenda.v1",schema=SCHEMA_VERSION,
                      calendar={k:status.get(k) for k in ("destination","status","lastSync","stale","syncing","coverage","intervalMinutes")},items=[])
        if "syncFailure" in status:
            result["calendar"]["syncFailure"] = status["syncFailure"]
        for row in view["items"]:
            item=row["item"]
            identity=item.get("google",{})
            result["items"].append(dict(id=row["scheduleId"],occurrence=row["occurrenceDate"],revision=row["revision"] if not identity or item.get("localSource") else None,trackCompletion=item["trackCompletion"],
                state=row["state"],**{k:item[k] for k in ("kind","title","start","end","due","timezone","allDay") if k in item},
                **{k:identity.get(k) for k in ("provider","account","calendarId","eventId","etag","seriesId","originalStartTime")} if identity else {"provider":"local"}))
        result["omitted"]=result["total"]-len(result["items"])
        return result

    def _item(self, query):
        if set(query) != {"id"}:
            raise LookupError("Unknown route")
        return self.store.get(query["id"])

    def _mutate(self, payload):
        try:
            # The legacy /mutate endpoint is explicitly local. New callers
            # declare intent so a shared event cannot fall back to a local copy.
            if "localOnly" in payload:
                payload=dict(payload)
                local=payload.pop("localOnly")
                if type(local) is not bool or payload.get("action")!="create":raise ValueError("Invalid local destination")
                if destination(self.calendar.read(),(payload.get("item") or {}).get("kind"),local)["provider"]!="local":
                    raise ValueError("Use google_write for shared events")
            result = self.store.mutate(payload)
        except ScheduleConflict as exc:
            raise ApiConflict(str(exc)) from exc
        try:
            self.store.advance((datetime.now(timezone.utc).date()+timedelta(days=10)).isoformat())
            self.notifications.tick()
        except Exception:
            self.materialization = "failed"
            self.notification_status = "failed"
            result = {**result, "projection": "pending"}
            LOG.exception("Schedule saved; projection retry pending")
        return result

    def _prepare(self, payload):
        if set(payload) != {"item"}:
            raise LookupError("Unknown route")
        return {"item": prepare_item(payload["item"])}

    def _notifications(self, query):
        if set(query) - {"cursor"}:
            raise ValueError("Unknown notification fields")
        return self.notifications.read(**query)

    def _notification_action(self, payload):
        started = time.monotonic()
        try:
            result = self.notifications.action(payload)
            # Qt's lease operations are complete on commit. The existing worker
            # owns periodic projection; do not block a one-second HTTP consumer
            # on an unrelated second write transaction after granting a lease.
            action = payload["action"]
            if action in {"preferences", "dismiss", "snooze"}:
                self.notifications.tick()
            elif time.monotonic() - started >= 0.5:
                delivery = result.get("delivery") or {}
                LOG.warning("Slow notification stage=%s id=%s state=%s elapsed_ms=%d",
                            action, delivery.get("id") or payload.get("id", "").strip() or "-",
                            result.get("state") or ("claimed" if delivery else "empty"),
                            (time.monotonic() - started) * 1000)
            return result
        except ScheduleConflict as exc:
            raise ApiConflict(str(exc)) from exc

    def _notification_command(self, payload):
        try:
            return self.notifications.command(payload)
        except ScheduleConflict as exc:
            raise ApiConflict(str(exc)) from exc

    def _calendar_command(self,payload):
        # The renderer requests a window. Only the existing Core scheduler
        # advances local recurrence cursors, including while disconnected.
        if payload.get("action") in ("window","refresh","sync") and payload.get("end"):
            end=day(payload["end"])
            if day(payload["start"])>=end:raise ValueError("Invalid range")
            through=(end+timedelta(days=1)).isoformat()
            with self.store.connect() as db:
                missing=db.execute("SELECT 1 FROM schedule_items WHERE cancelled=0 AND cursor<=? LIMIT 1",(through,)).fetchone()
            if missing:
                with self.horizon_lock:
                    self.requested_horizon=max(self.requested_horizon or "",through)
                self.window_requested.set()
        return self.calendar.command(payload)

    def _advance(self, payload):
        if set(payload) != {"through"}:
            raise ValueError("through required")
        day(payload["through"])
        with self.horizon_lock:
            self.requested_horizon=max(self.requested_horizon or "",payload["through"])
        return self.store.advance(payload["through"])
