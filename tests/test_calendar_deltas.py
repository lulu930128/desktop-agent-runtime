"""Compare committed Google deltas with rebuilding the same snapshot."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kuro_core import calendar_store as cache
from kuro_core.calendar_service import Calendar
from kuro_core.schedule_store import ScheduleStore
from kuro_core.storage import KuroCoreStore


class DeltaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.make_store("incremental")
        self.config = dict(account="fixture", calendarId="fixture", timezone="UTC", role="owner",
                           desktopReminders=False)
        self.one = dict(id="one", start={"date":"2027-01-01"}, end={"date":"2027-01-02"})
        self.two = dict(self.one, id="two")
        self.slot = dict(self.one, id="instance", recurringEventId="master", originalStartTime=self.one["start"])

    def make_store(self, name):
        path = self.root / (name + ".sqlite3")
        KuroCoreStore(path).initialize()
        return ScheduleStore(path)

    def apply(self, store, events, instances, token):
        with store.connect(write=True) as db:
            state = {**cache.state(db), **self.config}
            Calendar._project_feed(db, state, token, {e["id"]:e for e in events}, {e["id"]:e for e in instances})
            state["token"] = "new"
            cache.save(db, state)

    @staticmethod
    def visible(store):
        with store.connect() as db:
            return [tuple(x) for x in db.execute("""SELECT i.id,o.original_date,o.payload,o.state
                FROM schedule_visible i JOIN schedule_occurrences o ON i.id=o.item_id
                WHERE i.cancelled=0 ORDER BY i.id""")]

    def test_empty_feed_movement_cancel_settings_and_window_match_rebuild(self):
        self.apply(self.store,[self.one,self.two],[self.slot],None)
        with self.store.connect(write=True) as db:
            before = db.total_changes
            Calendar._project_feed(db,cache.state(db),"token",{},{"instance":self.slot})
            self.assertEqual(db.total_changes,before)
        moved = dict(self.one,start={"date":"2027-02-01"},end={"date":"2027-02-02"})
        exception = dict(self.slot,start=moved["start"],end=moved["end"])
        self.apply(self.store,[moved,dict(id="two",status="cancelled")],[exception],"token")
        for step, instances in enumerate(([exception],[],[self.slot])):
            self.config["desktopReminders"] = bool(step)
            self.apply(self.store,[],instances,"token")
            full = self.make_store(f"full{step}")
            self.apply(full,[moved],instances,None)
            self.assertEqual(self.visible(self.store),self.visible(full))

    def test_projection_failure_rolls_back_feed_and_retains_token(self):
        self.apply(self.store,[self.one],[],None)
        before = self.visible(self.store)
        with self.store.connect(write=True) as db:
            cache.save(db,{**cache.state(db), "token":"before"})
        with patch.object(cache,"project",side_effect=RuntimeError("injected")), self.assertRaises(RuntimeError):
            self.apply(self.store,[self.two],[],"before")
        self.assertEqual(self.visible(self.store),before)
        with self.store.connect() as db:
            self.assertEqual(cache.state(db)["token"],"before")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM schedule_google_events").fetchone()[0],1)
