"""Synthetic, repeatable schedule and Google projection costs. No live inputs."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from kuro_core import calendar_store
from kuro_core.calendar_service import Calendar
from kuro_core.schedule_contract import validate_item
from kuro_core.schedule_notifications import ScheduleNotifications
from kuro_core.schedule_store import ScheduleStore, encoded
from kuro_core.storage import KuroCoreStore


class Probe(ScheduleStore):
    counting = False

    @contextmanager
    def connect(self, *, write=False):
        with super().connect(write=write) as db:
            if self.counting:
                db.set_trace_callback(self.trace)
            yield db
            if self.counting:
                self.changes += db.total_changes

    def trace(self, sql):
        self.sql += 1

    def measure(self, command):
        self.sql = self.changes = 0
        self.counting = True
        started = time.perf_counter()
        command()
        elapsed = time.perf_counter() - started
        self.counting = False
        return [self.sql, self.changes, round(1000 * elapsed, 2)]


def schedule(db, n):
    notices = ScheduleNotifications(db)
    item = validate_item(dict(title="probe", kind="study", timezone="UTC",
        start="2026-12-30T12:00:00Z", end="2026-12-30T14:00:00Z",
        notification=dict(enabled=True, minutesBefore=10, channel="desktop")))
    raw = encoded(item)
    with db.connect(write=True) as conn:
        conn.executemany("INSERT INTO schedule_items(id,revision,payload,cursor) VALUES(?,1,?,'2026-12-30')",
                         ((f"item-{i}", raw) for i in range(n)))

    def advance():
        return db.advance("2026-12-31", budget=10000)

    def tick():
        notices.tick(now="2026-12-29T12:00:00Z")

    while not advance()["complete"]:
        pass
    tick()
    costs = dict(advance=db.measure(advance), idle=db.measure(tick))
    notices.tick(now="2026-12-30T11:50:00Z")
    costs["list"] = db.measure(notices.read)
    assert len(notices.read()["items"]) == min(n, 100)
    return costs


def google(db, n):
    service = Calendar(db, "UTC")
    service.connected = Mock()
    service.status = service.read
    service.google = Mock()
    service.google.calendars.return_value = [dict(id="probe", primary=True, role="owner", timezone="UTC")]
    service.expanded = Mock(return_value=({}, []))
    with db.connect(write=True) as conn:
        calendar_store.save(conn, dict(account="probe", calendarId="probe", desktopReminders=True))
    events = [dict(id=f"single-{i}", summary="probe", start={"date":"2026-12-30"},
                   end={"date":"2026-12-31"}) for i in range(n)]
    service.google.pages.return_value = [dict(items=events, nextSyncToken="start")]
    assert service.sync()["token"] == "start"
    service.google.pages.return_value = [dict(items=[], nextSyncToken="next")]
    cost = db.measure(service.sync)
    assert service.read()["token"] == "next"
    return cost


if __name__ == "__main__":
    for n in (0, 100, 1000, 10000):
        with TemporaryDirectory(dir=os.environ["PROJECT_TEST_TEMP"]) as root:
            db = Probe(Path(root) / "sample.sqlite3")
            KuroCoreStore(db.path).initialize()
            print(json.dumps(dict(n=n, **schedule(db, n), emptyFeed=google(db, n))), flush=True)
