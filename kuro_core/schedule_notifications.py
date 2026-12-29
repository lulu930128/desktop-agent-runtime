"""Core-owned reminders: persist decisions; transport cannot choose eligibility."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from .schedule_contract import ScheduleConflict, aware, bounds, day, integer, localize, text, zone
from .schedule_store import encoded

UTC = timezone.utc
CONSUMER_COMMAND_CONTRACT = "kuro.core.notification-command.v1"


def migrate_notifications(path):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version in (3, 4, 5):
            conn.execute("SELECT lease_token,lease_until,snooze_until,title,updated_at FROM schedule_notification_deliveries LIMIT 0")
            conn.execute("SELECT payload FROM schedule_preferences LIMIT 0")
            conn.execute("SELECT payload FROM schedule_notification_audit LIMIT 0")
            return
        if version != 2:
            raise RuntimeError("Notification migration requires Core schema 2")
        with closing(sqlite3.connect(str(path)+f".pre-v3-{uuid.uuid4().hex}.bak")) as backup:
            conn.backup(backup)
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] == 3:
                conn.rollback()
                return
            for column in ("lease_token TEXT", "lease_until TEXT", "snooze_until TEXT", "title TEXT", "updated_at TEXT"):
                conn.execute("ALTER TABLE schedule_notification_deliveries ADD COLUMN " + column)
            conn.execute("CREATE TABLE schedule_preferences (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
            conn.execute("CREATE TABLE schedule_notification_audit (sequence INTEGER PRIMARY KEY, delivery_id TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL)")
            conn.execute("CREATE INDEX schedule_delivery_due ON schedule_notification_deliveries(state,due_at)")
            conn.execute("PRAGMA user_version=3")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def clock_value(value):
    if not isinstance(value, str):
        raise ValueError("Clock must be HH:MM")
    parsed = time.fromisoformat(value)
    if parsed.tzinfo or parsed.isoformat(timespec="minutes") != value:
        raise ValueError("Clock must be HH:MM")
    return parsed


class ScheduleNotifications:
    def __init__(self, store, default_timezone="UTC"):
        zone(default_timezone)
        self.store = store
        self.default_timezone = default_timezone
        self._checkpoint = None

    def _preferences(self, conn):
        row = conn.execute("SELECT payload FROM schedule_preferences WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {"timezone": self.default_timezone, "quietEnabled": True, "quietStart": "22:00", "quietEnd": "08:00"}

    @staticmethod
    def _quiet(now, prefs):
        local = now.astimezone(zone(prefs["timezone"])).time().replace(tzinfo=None)
        start, end = clock_value(prefs["quietStart"]), clock_value(prefs["quietEnd"])
        return prefs["quietEnabled"] and (start <= local < end if start < end else local >= start or local < end)

    @staticmethod
    def _key(item):
        value = {k:item.get(k) for k in ("start","end","due","timezone","allDay","notification")}
        return int(hashlib.sha256(encoded(value).encode()).hexdigest()[:15],16)

    @staticmethod
    def _due(item):
        prefs = item["notification"]
        key = "due" if item["kind"] == "deadline" else "start"
        start = localize(datetime.combine(day(item[key]), clock_value(prefs["allDayTime"])), zone(item.get("reminderTimezone",item["timezone"]))) if item["allDay"] else aware(item[key])
        return start.astimezone(UTC)-timedelta(minutes=prefs["minutesBefore"])

    @staticmethod
    def _audit(conn, delivery_id, action, now):
        conn.execute("INSERT INTO schedule_notification_audit(delivery_id,created_at,payload) VALUES(?,?,?)", (delivery_id,now.isoformat(),encoded({"action":action})))

    def _active(self, conn, delivery, now=None):
        row = conn.execute("""SELECT o.*,i.cancelled AS series_cancelled FROM schedule_occurrences o
            JOIN schedule_visible i ON i.id=o.item_id WHERE o.item_id=? AND o.original_date=?""", (delivery["item_id"],delivery["original_date"])).fetchone()
        if not row or row["cancelled"] or row["series_cancelled"] or row["reason"] or row["state"] != "pending":
            return False
        item = json.loads(row["payload"])
        if now is not None and not item["trackCompletion"] and bounds(item)[1] <= now:
            return False
        return item["notification"]["enabled"] and self._key(item) == delivery["rule_revision"]

    def _changed_occurrences(self, conn):
        # The v5 schedule generation captures edits, expansion and transfers.
        # On a changed generation reconcile the rule with the existing delivery,
        # including the local/Google inheritance check on mapped occurrences.
        conn.create_function("notice_rule", 1, lambda raw: self._key(json.loads(raw)))
        return conn.execute("""SELECT o.* FROM schedule_occurrences o JOIN schedule_visible i ON i.id=o.item_id
            WHERE i.cancelled=0 AND o.cancelled=0 AND o.reason IS NULL AND o.state='pending'
            AND json_extract(o.payload,'$.notification.enabled')=1
            AND (json_extract(o.payload,'$.localSource') IS NOT NULL
                 OR EXISTS (SELECT 1 FROM schedule_transfers t WHERE t.source=o.item_id)
                 OR NOT EXISTS (SELECT 1 FROM schedule_notification_deliveries d
                     WHERE d.item_id=o.item_id AND d.original_date=o.original_date
                     AND d.rule_revision=notice_rule(o.payload)
                     AND d.title IS json_extract(o.payload,'$.title') AND d.state!='cancelled'))""").fetchall()

    def _reevaluate(self, conn, now, prefs, changed, previous):
        # Always process due work and lease expiry. Only scan for stale rules
        # when the underlying schedule changed. The time index covers events
        # ending during a sleep or while a reminder is snoozed.
        sql = """SELECT * FROM schedule_notification_deliveries WHERE
            (state IN ('pending','snoozed') AND due_at<=:now)
            OR (state IN ('claimed','dispatching') AND lease_until<=:now)
            OR (state IN ('ready','suppressed') AND (state!=:active OR due_at<:old OR due_at>:now))"""
        args = dict(now=now.isoformat(), old=(now-timedelta(minutes=30)).isoformat(),
                    active="suppressed" if self._quiet(now, prefs) else "ready")
        if changed:
            sql += """ OR (state IN ('pending','ready','suppressed','snoozed','claimed','dispatching')
                AND NOT EXISTS (SELECT 1 FROM schedule_occurrences o JOIN schedule_visible i ON i.id=o.item_id
                    WHERE o.item_id=schedule_notification_deliveries.item_id
                    AND o.original_date=schedule_notification_deliveries.original_date
                    AND i.cancelled=0 AND o.cancelled=0 AND o.reason IS NULL AND o.state='pending'
                    AND json_extract(o.payload,'$.notification.enabled')=1
                    AND (o.end_utc>:now OR json_extract(o.payload,'$.trackCompletion')=1)
                    AND notice_rule(o.payload)=schedule_notification_deliveries.rule_revision))"""
        else:
            sql += """ UNION SELECT d.* FROM schedule_occurrences o
                JOIN schedule_notification_deliveries d ON d.item_id=o.item_id AND d.original_date=o.original_date
                WHERE o.end_utc>:previous AND o.end_utc<=:now AND json_extract(o.payload,'$.trackCompletion')=0
                AND d.state IN ('pending','ready','suppressed','snoozed','claimed','dispatching')"""
            args["previous"] = previous.isoformat()
        return conn.execute(sql, args).fetchall()

    def tick(self, *, now=None):
        with self.store.connect(write=True) as conn:
            now = aware(now).astimezone(UTC) if now else datetime.now(UTC)
            prefs = self._preferences(conn)
            generation = conn.execute("SELECT version FROM schedule_generation WHERE id=1").fetchone()[0]
            last, previous = self._checkpoint or (None, now)
            changed = generation != last or now < previous
            # Materialized instances only; never fabricate an unexpanded occurrence.
            rows = self._changed_occurrences(conn) if changed else ()
            for row in rows:
                item = json.loads(row["payload"])
                # Existing leases still need the state pass below. Do not recreate
                # an expired event's delivery merely because its occurrence is pending.
                if not item["trackCompletion"] and bounds(item)[1] <= now:
                    continue
                from .calendar_transfer import reminder_history
                inherited=reminder_history(conn,row["item_id"],row["original_date"],item)
                if inherited=="handled":continue
                due_error = False
                try:
                    due = self._due(item)
                except ValueError:
                    due = bounds(item)[0]
                    due_error = True
                key = self._key(item)
                delivery_id = hashlib.sha256(f"{row['item_id']}:{row['original_date']}:{key}".encode()).hexdigest()
                conn.execute("""INSERT INTO schedule_notification_deliveries(id,item_id,original_date,rule_revision,channel,state,due_at,title,updated_at)
                    VALUES(?,?,?,?,?,'pending',?,?,?) ON CONFLICT(item_id,original_date,rule_revision,channel)
                    DO UPDATE SET title=excluded.title,state=CASE WHEN state='cancelled' THEN 'pending' ELSE state END
                    WHERE state='cancelled' OR title IS NOT excluded.title""",
                    (delivery_id,row["item_id"],row["original_date"],key,item["notification"]["channel"],due.isoformat(),item["title"],now.isoformat()))
                if inherited or due_error:
                    # After a future-series split the stored ID can still be
                    # the original parent's. Use the actual upsert target.
                    delivery_id = conn.execute("""SELECT id FROM schedule_notification_deliveries
                        WHERE item_id=? AND original_date=? AND rule_revision=? AND channel=?""",
                        (row["item_id"],row["original_date"],key,item["notification"]["channel"])).fetchone()[0]
                if inherited and not due_error:
                    conn.execute("""UPDATE schedule_notification_deliveries SET due_at=?,snooze_until=?,state='snoozed'
                        WHERE id=? AND state IN ('pending','ready','suppressed','snoozed') AND due_at<?""",
                        (inherited,inherited,delivery_id,inherited))
                if due_error:
                    previous = conn.execute("SELECT state FROM schedule_notification_deliveries WHERE id=?",(delivery_id,)).fetchone()[0]
                    if previous != "failed":
                        conn.execute("UPDATE schedule_notification_deliveries SET state='failed' WHERE id=?",(delivery_id,))
                        self._audit(conn,delivery_id,"reminder_time_dst_gap",now)
            for row in self._reevaluate(conn, now, prefs, changed, previous):
                target = row["state"]
                if not self._active(conn,row,now):
                    target = "unknown" if target=="dispatching" else "cancelled"
                elif target in {"claimed","dispatching"}:
                    if row["lease_until"] and aware(row["lease_until"]) <= now:
                        target = "unknown" if target == "dispatching" else "ready"
                elif row["due_at"] and aware(row["due_at"]) <= now:
                    target = "missed" if now-aware(row["due_at"]) > timedelta(minutes=30) else "suppressed" if self._quiet(now,prefs) else "ready"
                else:
                    target = "snoozed" if row["snooze_until"] else "pending"
                if target != row["state"]:
                    conn.execute("UPDATE schedule_notification_deliveries SET state=?,updated_at=? WHERE id=?", (target,now.isoformat(),row["id"]))
                    self._audit(conn,row["id"],target,now)
        # A rollback or restart must force a fresh reconciliation.
        self._checkpoint = (generation, now)
        return {"evaluatedAt":now.isoformat()}

    def read(self, *, cursor=None):
        args = []
        continuation = ""
        if cursor is not None:
            stamp, _, key = text(cursor, "cursor", 200).partition("|")
            if stamp:
                aware(stamp)
            text(key, "delivery", 100)
            continuation = " AND (COALESCE(d.due_at,'') < ? OR (COALESCE(d.due_at,'') = ? AND d.id > ?))"
            args = [stamp, stamp, key]
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            # Limit before looking up item revisions, even for a large same-time batch.
            rows = conn.execute("""SELECT p.*, i.revision AS item_revision, i.cancelled AS item_cancelled
                FROM (SELECT * FROM schedule_notification_deliveries d
                      WHERE d.state NOT IN ('cancelled','dismissed','pending')""" + continuation + """
                      ORDER BY d.due_at DESC,d.id LIMIT 101) p
                JOIN schedule_items i ON i.id=p.item_id
                ORDER BY p.due_at DESC,p.id""", args).fetchall()
            preferences = self._preferences(conn)
            return {"consumerWriteContract": CONSUMER_COMMAND_CONTRACT,
                "preferencesRevision": self._revision(preferences),
                "preferences":preferences,"hasMore":len(rows)>100,
                "nextCursor":f"{rows[99]['due_at'] or ''}|{rows[99]['id']}" if len(rows)>100 else None,
                "items":[
                {"id":r["id"],"scheduleId":r["item_id"],"occurrenceDate":r["original_date"],"title":r["title"],"state":r["state"],"dueAt":r["due_at"],"channel":r["channel"],
                 "revision":self._delivery_revision(conn,r)} for r in rows[:100]]}

    @staticmethod
    def _revision(value):
        return hashlib.sha256(encoded(value).encode()).hexdigest()

    def _delivery_revision(self, conn, row):
        if "item_revision" in row.keys():
            delivery = dict(row)
            item = {"revision":delivery.pop("item_revision"), "cancelled":delivery.pop("item_cancelled")}
            return self._revision({"delivery":delivery, "item":item})
        item = conn.execute("SELECT revision,cancelled FROM schedule_items WHERE id=?", (row["item_id"],)).fetchone()
        # An opaque content revision; lease tokens are never returned to Web UI.
        return self._revision({"delivery":dict(row), "item":dict(item) if item else None})

    def command(self, payload, *, now=None):
        """Versioned consumer writes, atomically fenced with existing Core receipts.

        Delivery claim/authorize/ack remain on action(), owned by QtScheduleDelivery.
        No new table, schema migration, worker, automatic refresh or notifier.
        """
        if not isinstance(payload, dict) or set(payload) != {"command", "expectedRevision", "idempotencyKey"}:
            raise ValueError("Invalid notification command")
        command = payload["command"]
        self._validate_action(command)
        if command["action"] not in {"dismiss", "snooze", "preferences"}:
            raise PermissionError("Consumer cannot deliver notifications")
        revision = text(payload["expectedRevision"], "expectedRevision", 64)
        if len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision):
            raise ValueError("Invalid notification revision")
        key = "notification:" + text(payload["idempotencyKey"], "idempotencyKey", 160)
        digest = self._revision(payload)
        now = aware(now).astimezone(UTC) if now else datetime.now(UTC)
        with self.store.connect(write=True) as conn:
            replay = conn.execute("SELECT digest,response FROM schedule_mutations WHERE key=?", (key,)).fetchone()
            if replay:
                if replay["digest"] != digest: raise ScheduleConflict("Idempotency key reused with different notification command")
                return json.loads(replay["response"])
            if command["action"] == "preferences":
                current = self._revision(self._preferences(conn))
            else:
                row = conn.execute("SELECT * FROM schedule_notification_deliveries WHERE id=?", (text(command.get("id"), "id", 100),)).fetchone()
                if row is None: raise LookupError("Notification not found")
                current = self._delivery_revision(conn, row)
            if current != revision: raise ScheduleConflict("Notification or preference revision changed")
            result = self._action_on_connection(command, now, conn)
            conn.execute("INSERT INTO schedule_mutations(key,digest,response) VALUES(?,?,?)", (key,digest,encoded(result)))
            return result

    def action(self, payload, *, now=None):
        self._validate_action(payload)
        if payload["action"] == "claim":
            # Most polls are empty. Avoid competing with materialization and
            # calendar writers. A positive probe never grants a lease.
            with self.store.connect() as conn:
                if not conn.execute("""SELECT 1 FROM schedule_notification_deliveries
                        WHERE state='ready' AND channel='desktop' LIMIT 1""").fetchone():
                    return {"delivery": None}
        with self.store.connect(write=True) as conn:
            # Evaluate the lease and quiet hours after acquiring the writer lock.
            now = aware(now).astimezone(UTC) if now else datetime.now(UTC)
            return self._action_on_connection(payload, now, conn)

    @staticmethod
    def _validate_action(payload):
        if not isinstance(payload,dict):
            raise ValueError("Notification action must be an object")
        action = payload.get("action")
        allowed = {"claim":{"action"},"authorize":{"action","id","leaseToken"},"ack":{"action","id","leaseToken","result"},
                   "abandon_before_display":{"action","id","leaseToken"},
                   "dismiss":{"action","id","confirmed"},"snooze":{"action","id","confirmed","until"},"preferences":{"action","confirmed","preferences"}}
        if action not in allowed or set(payload) != allowed[action]:
            raise ValueError("Invalid notification action fields")
        if action in {"dismiss","snooze","preferences"} and payload.get("confirmed") is not True:
            raise PermissionError("Confirmation required")

    def _action_on_connection(self, payload, now, conn):
        action = payload["action"]
        if action == "preferences":
            p = payload["preferences"]
            if not isinstance(p,dict) or set(p) != {"timezone","quietEnabled","quietStart","quietEnd"} or type(p["quietEnabled"]) is not bool:
                raise ValueError("Invalid preferences")
            zone(p["timezone"])
            clock_value(p["quietStart"]); clock_value(p["quietEnd"])
            if p["quietStart"] == p["quietEnd"]:
                raise ValueError("Quiet start and end must differ")
            conn.execute("INSERT INTO schedule_preferences VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload", (encoded(p),))
            self._audit(conn,"preferences","updated",now)
            return {"preferences":p}
        if action == "claim":
            if self._quiet(now,self._preferences(conn)):
                return {"delivery":None}
            for row in conn.execute("SELECT * FROM schedule_notification_deliveries WHERE state='ready' AND channel='desktop' ORDER BY due_at,id LIMIT 100").fetchall():
                if not self._active(conn,row,now) or not row["due_at"] or not timedelta(0) <= now-aware(row["due_at"]) <= timedelta(minutes=30):
                    continue
                token = uuid.uuid4().hex
                conn.execute("UPDATE schedule_notification_deliveries SET state='claimed',lease_token=?,lease_until=?,updated_at=? WHERE id=?",(token,(now+timedelta(seconds=20)).isoformat(),now.isoformat(),row["id"]))
                self._audit(conn,row["id"],"claimed",now)
                return {"delivery":{"id":row["id"],"leaseToken":token}}
            return {"delivery":None}
        row = conn.execute("SELECT * FROM schedule_notification_deliveries WHERE id=?", (text(payload.get("id"),"id",100),)).fetchone()
        if not row:
            raise LookupError("Notification not found")
        if action in {"authorize","ack","abandon_before_display"}:
            if payload["leaseToken"] != row["lease_token"] or not row["lease_until"] or aware(row["lease_until"]) <= now:
                raise ScheduleConflict("Delivery lease expired")
            if action == "abandon_before_display":
                # Qt lost the authorize response before queuing any UI work.
                # Revoke this exact lease even if authorize arrives out of order.
                # The next claim rechecks eligibility; no ambiguous display can
                # enter this branch from the Qt consumer.
                if row["state"] not in {"claimed", "dispatching"}:
                    raise ScheduleConflict("Delivery state changed")
                conn.execute("""UPDATE schedule_notification_deliveries
                        SET state='ready',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?""",
                        (now.isoformat(), row["id"]))
                self._audit(conn, row["id"], "abandoned_before_display", now)
                return {"state": "ready"}
            required = "claimed" if action == "authorize" else "dispatching"
            if row["state"] != required:
                if action == "ack" and row["state"] == payload.get("result"):
                    return {"state":row["state"]}
                raise ScheduleConflict("Delivery state changed")
            if action == "authorize":
                if not self._active(conn,row,now) or self._quiet(now,self._preferences(conn)) or now-aware(row["due_at"]) > timedelta(minutes=30):
                    raise ScheduleConflict("Reminder no longer eligible")
                target = "dispatching"
            else:
                target = payload["result"]
                if target not in {"delivered","failed","unknown"}:
                    raise ValueError("Invalid delivery result")
        elif action == "dismiss":
            target = "dismissed"
        else:
            if not self._active(conn,row,now) or row["state"] in {"dispatching","claimed","cancelled"}:
                raise ScheduleConflict("Reminder cannot be snoozed")
            until = aware(payload["until"]).astimezone(UTC)
            if not now < until <= now+timedelta(days=7):
                raise ValueError("Snooze must be in the next seven days")
            conn.execute("UPDATE schedule_notification_deliveries SET due_at=?,snooze_until=? WHERE id=?", (until.isoformat(),until.isoformat(),row["id"]))
            target = "snoozed"
        conn.execute("UPDATE schedule_notification_deliveries SET state=?,updated_at=? WHERE id=?", (target,now.isoformat(),row["id"]))
        self._audit(conn,row["id"],target,now)
        return {"state":target, **({"title":row["title"],"dueAt":row["due_at"]} if action=="authorize" else {})}
