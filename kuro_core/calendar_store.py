"""Core v4/v5 migration and replaceable Google projections. Only Core migrates."""

from contextlib import closing
from datetime import datetime
import hashlib
import json
import sqlite3
import uuid

from .schedule_contract import day, zone, anchor_date, aware
from .schedule_store import encoded, ScheduleStore


def _v5_objects():
    """The migration and the startup check share the same definitions."""
    yield "schedule_original_binding", (
        "CREATE UNIQUE INDEX schedule_original_binding ON schedule_instance_metadata(source,local_date) WHERE local_date IS NOT NULL"
    )
    for table, fields in (
        ("schedule_items", ("payload", "cancelled", "revision")),
        ("schedule_occurrences", ("payload", "cancelled", "state", "reason")),
        ("schedule_transfers", ("active", "payload")),
    ):
        for verb in ("INSERT", "UPDATE", "DELETE"):
            name = f"{table}_{verb}"
            guard = ""
            if verb == "UPDATE":
                guard = " WHEN " + " OR ".join(f"OLD.{x} IS NOT NEW.{x}" for x in fields)
            yield name, (
                f"CREATE TRIGGER {name} AFTER {verb} ON {table}{guard} "
                "BEGIN UPDATE schedule_generation SET version=version+1 WHERE id=1; END"
            )
    # A transfer hides exactly one representation. Never cancel the original.
    yield "schedule_visible", """CREATE VIEW schedule_visible AS SELECT i.* FROM schedule_items i
        WHERE NOT EXISTS (SELECT 1 FROM schedule_transfers t WHERE
          (t.active='google' AND t.source=i.id) OR
          (t.active='local' AND i.id GLOB 'google-*'
            AND json_extract(i.payload,'$.google.account')=t.account
            AND json_extract(i.payload,'$.google.calendarId')=t.calendar
            AND t.remote IN (json_extract(i.payload,'$.google.eventId'),json_extract(i.payload,'$.google.seriesId'))))"""


def migrate_calendar(path):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 3:
            with closing(sqlite3.connect(str(path) + f".pre-v4-{uuid.uuid4().hex}.bak")) as backup:
                db.backup(backup)
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] == 3:
                db.execute(
                    "CREATE TABLE schedule_google_state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)"
                )
                db.execute("CREATE TABLE schedule_google_events (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute(
                    "CREATE TABLE schedule_google_operations (id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload TEXT NOT NULL)"
                )
                db.execute("PRAGMA user_version=4")
            db.commit()
        if db.execute("PRAGMA user_version").fetchone()[0] == 4:
            with closing(sqlite3.connect(str(path) + f".pre-v5-{uuid.uuid4().hex}.bak")) as backup:
                db.backup(backup)
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] == 4:
                db.execute("""CREATE TABLE schedule_transfers(
                    source TEXT PRIMARY KEY, account TEXT NOT NULL, calendar TEXT NOT NULL,
                    remote TEXT NOT NULL, active TEXT NOT NULL, payload TEXT NOT NULL)""")
                db.execute("""CREATE TABLE schedule_instance_metadata(
                    source TEXT NOT NULL REFERENCES schedule_transfers(source),
                    projection TEXT NOT NULL, original TEXT NOT NULL, local_date TEXT,
                    state TEXT NOT NULL, PRIMARY KEY(source,projection,original))""")
                db.execute(
                    "CREATE TABLE schedule_generation(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL)"
                )
                db.execute("INSERT INTO schedule_generation VALUES(1,0)")
                for _, sql in _v5_objects():
                    db.execute(sql)
                db.execute("PRAGMA user_version=5")
            db.commit()
        if db.execute("PRAGMA user_version").fetchone()[0] != 5:
            raise RuntimeError("Calendar requires Core schema 5")
        for name, expected in _v5_objects():
            row = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()
            if not row or not row[0] or row[0].split() != expected.split():
                raise RuntimeError(f"Missing or incompatible Calendar schema object: {name}")
        db.execute(
            "SELECT source,projection,original,local_date,state FROM schedule_instance_metadata LIMIT 0"
        )
        db.execute("SELECT id FROM schedule_visible LIMIT 0")
        generation = db.execute("SELECT version FROM schedule_generation WHERE id=1").fetchone()
        if not generation or type(generation[0]) is not int or generation[0] < 0:
            raise RuntimeError("Missing or invalid schedule_generation")
        for table in ("state", "events", "operations"):
            db.execute("SELECT id,payload FROM schedule_google_" + table + " LIMIT 0")
        db.execute("SELECT digest FROM schedule_google_operations LIMIT 0")


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def state(db):
    row = db.execute("SELECT payload FROM schedule_google_state WHERE id=1").fetchone()
    return (
        json.loads(row[0])
        if row
        else {"status": "unconnected", "desktopReminders": False, "intervalMinutes": 5}
    )


def save(db, value):
    db.execute("INSERT OR REPLACE INTO schedule_google_state VALUES(1,?)", (encoded(value),))


def clear(db):
    db.execute("DELETE FROM schedule_google_events")
    retire(db)


def retire(db, item_id=None):
    where, args = ("item_id=?", (item_id,)) if item_id else ("item_id GLOB 'google-*'", ())
    db.execute(
        "UPDATE schedule_notification_deliveries SET state=CASE WHEN state='dispatching' THEN 'unknown' ELSE 'cancelled' END WHERE "
        + where
        + " AND state IN ('pending','ready','suppressed','claimed','dispatching','snoozed')",
        args,
    )
    db.execute("DELETE FROM schedule_occurrences WHERE " + where, args)
    db.execute(
        "UPDATE schedule_items SET cancelled=1,payload='{}' WHERE " + where.replace("item_id", "id")
        + " AND cancelled=0", args
    )


def identity(s, event):
    return {
        "provider": "google",
        "account": s["account"],
        "calendarId": s["calendarId"],
        "eventId": event["id"],
        "etag": event.get("etag"),
        "seriesId": event.get("recurringEventId"),
        "originalStartTime": event.get("originalStartTime"),
    }


def capabilities(s, event):
    writable = s["role"] in ("owner", "writer") and bool(event.get("etag"))
    kind = event.get("eventType", "default")
    organizer = event["organizer"].get("self", False) if "organizer" in event else event.get("organizerSelf")
    guest = organizer is False
    editable = (
        writable
        and kind == "default"
        and not event.get("locked")
        and (not guest or event.get("guestsCanModify", False))
    )
    return {
        "edit": bool(editable),
        "removeOwnCopy": guest,
        "cancel": writable and kind in ("default", "fromGmail"),
        "future": False,
        "series": bool(event.get("recurringEventId") or event.get("recurrence")),
    }


def public(s, event):
    return {
        **identity(s, event),
        "eventType": event.get("eventType", "default"),
        "title": event.get("summary") or "(untitled)",
        "start": event.get("start"),
        "end": event.get("end"),
        "updated": event.get("updated"),
        "recurrence": event.get("recurrence"),
        "location": event.get("location", ""),
        "description": event.get("description", ""),
        "capabilities": capabilities(s, event),
    }


def projection_key(s, event_id):
    return "google-" + digest([s["account"], s["calendarId"], event_id])


def project(db, s, event):
    remote = public(s, event)
    key = projection_key(s, event["id"])
    start, end = event["start"], event["end"]
    tz = start.get("timeZone") or s["timezone"]
    zone(tz)
    all_day = "date" in start

    def instant(value):
        if all_day:
            return day(value["date"]).isoformat()
        dt = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
        if not dt.tzinfo:
            dt = dt.replace(tzinfo=zone(value.get("timeZone", tz)))
        return dt.astimezone(zone(value.get("timeZone", tz))).isoformat()

    item = dict(
        title=remote["title"],
        notes=remote["description"],
        kind="event",
        timezone=tz,
        start=instant(start),
        end=instant(end),
        allDay=all_day,
        trackCompletion=False,
        recurrence=None,
        source="google",
        google=remote,
        notification=dict(
            enabled=s["desktopReminders"], minutesBefore=10, allDayTime="09:00", channel="desktop"
        ),
    )
    original = event.get("originalStartTime") or start
    date = (original.get("date") or original["dateTime"])[:10]
    # Only the shared body comes from Google. Keep the local occurrence's
    # completion history and reminder rule even when the instance moves.
    mapping = db.execute(
        """SELECT t.source,i.payload FROM schedule_transfers t
        JOIN schedule_items i ON i.id=t.source WHERE t.account=? AND t.calendar=? AND t.remote=?""",
        (s["account"], s["calendarId"], remote["seriesId"] or remote["eventId"]),
    ).fetchone()
    completion = "pending"
    if mapping:
        source, raw = mapping
        local = json.loads(raw)
        # The event ID (within account/calendar) and original instant identify
        # a Google instance. A date is only a bridge to pre-transfer history.
        from datetime import timezone

        slot = "single"
        same_slot = not remote["seriesId"] and not local.get("recurrence")
        if same_slot:
            date = anchor_date(local).isoformat()
        elif original.get("dateTime"):
            point = aware(original["dateTime"])
            slot = point.astimezone(timezone.utc).isoformat()
            wall = point.astimezone(zone(local["timezone"]))
            date = wall.date().isoformat()
            same_slot = bool(
                remote["seriesId"]
                and not local["allDay"]
                and wall.time() == aware(local["start"]).time()
                and not wall.fold
            )
        elif remote["seriesId"]:
            slot = date
            same_slot = local["allDay"]
        binding = db.execute(
            "SELECT local_date,state FROM schedule_instance_metadata WHERE source=? AND projection=? AND original=?",
            (source, key, slot),
        ).fetchone()
        saved = (
            db.execute(
                "SELECT payload,state FROM schedule_occurrences WHERE item_id=? AND original_date=? AND cancelled=0 AND reason IS NULL",
                (source, date),
            ).fetchone()
            if same_slot
            else None
        )
        if not binding:
            claimed = db.execute(
                "SELECT 1 FROM schedule_instance_metadata WHERE source=? AND local_date=?", (source, date)
            ).fetchone()
            linked = date if saved and not claimed else None
            binding = (linked, saved[1] if linked else "pending")
            db.execute(
                "INSERT INTO schedule_instance_metadata VALUES(?,?,?,?,?)", (source, key, slot, *binding)
            )
        if binding[0] and saved:
            local = json.loads(saved[0])
        completion = binding[1]
        item["localSlot"] = slot
        item.update(
            localSource=source,
            trackCompletion=local["trackCompletion"],
            notification=local["notification"],
            reminderTimezone=local["timezone"],
        )
    payload = encoded(item)
    # A repeated expanded instance may have an unchanged remote ETag but new
    # local metadata. Compare the resolved projection, including completion.
    if db.execute("""SELECT 1 FROM schedule_items i JOIN schedule_occurrences o ON o.item_id=i.id
            WHERE i.id=? AND i.cancelled=0 AND i.payload=? AND o.original_date=?
            AND o.payload=i.payload AND o.cancelled=0 AND o.state=?""",
            (key, payload, date, completion)).fetchone():
        return key
    db.execute(
        """INSERT INTO schedule_items(id,revision,payload,cursor) VALUES(?,1,?,'9999-12-31')
        ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,cancelled=0""",
        (key, payload),
    )
    db.execute("DELETE FROM schedule_occurrences WHERE item_id=? AND original_date<>?", (key, date))
    ScheduleStore._put_occurrence(db, key, date, item)
    if mapping:
        db.execute(
            "UPDATE schedule_occurrences SET state=? WHERE item_id=? AND original_date=?",
            (completion, key, date),
        )
    return key
