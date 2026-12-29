import tempfile
import unittest
import uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from kuro_core.storage import KuroCoreStore
from kuro_core.schedule_store import ScheduleStore
from kuro_core.schedule_contract import ScheduleConflict, prepare_item
from kuro_core.schedule_notifications import ScheduleNotifications


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"core.sqlite3";KuroCoreStore(self.path).initialize()
        self.store=ScheduleStore(self.path);self.notifications=ScheduleNotifications(self.store,"Asia/Taipei")
        self.item={"title":"提醒測試","kind":"study","timezone":"Asia/Taipei","start":"2026-09-12T09:00:00+08:00","end":"2026-09-12T10:00:00+08:00","notification":{"enabled":True,"minutesBefore":10,"channel":"desktop"}}
        self.record=self.store.mutate({"action":"create","confirmed":True,"idempotencyKey":"new","item":self.item})
        self.store.advance("2026-09-18")
        self.now="2026-09-12T08:50:00+08:00"

    def action(self,action,now=None,**kwargs):
        return self.notifications.action(dict(action=action,**kwargs),now=now or self.now)

    def tick(self,now=None):self.notifications.tick(now=now or self.now)

    def claim(self):
        self.tick();return self.action("claim")["delivery"]

    def test_disabled_never_produces_reminder(self):
        self.item["notification"]["enabled"]=False
        self.store.mutate({"action":"update","id":self.record["id"],"expectedRevision":1,"confirmed":True,"idempotencyKey":"disabled","item":self.item})
        self.tick();self.assertEqual(self.notifications.read()["items"],[])

    def edit(self, **fields):
        self.item.update(fields)
        self.record = self.store.mutate(dict(action="update", confirmed=True, id=self.record["id"],
            expectedRevision=self.record["revision"], idempotencyKey=uuid.uuid4().hex, item=self.item))
        self.store.advance("2026-09-18")
        self.tick()

    def test_rename_between_show_and_ack_preserves_receipt_but_reschedule_gets_new_id(self):
        lease = self.claim()
        self.action("authorize", **lease)
        self.edit(title="renamed", notes="copy")
        self.assertEqual(self.notifications.read()["items"][0]["title"], "renamed")
        self.assertIsNone(self.action("claim")["delivery"])
        for _ in range(2):
            self.assertEqual(self.action("ack", **lease, result="delivered")["state"], "delivered")
        self.edit(title="changed after ACK")
        self.assertIsNone(self.action("claim")["delivery"])
        self.edit(start="2026-09-12T09:01:00+08:00")
        later = "2026-09-12T08:51:00+08:00"
        self.tick(later)
        self.assertNotEqual(self.action("claim", now=later)["delivery"]["id"], lease["id"])

    def test_snooze_and_claim_survive_copy_edits_and_restart(self):
        lease = self.claim()
        self.edit(title="claim title")
        self.assertEqual(self.action("authorize", **lease)["title"], "claim title")
        self.action("ack", **lease, result="delivered")
        later = "2026-09-12T09:00:00+08:00"
        self.action("snooze", id=lease["id"], until=later, confirmed=True)
        self.edit(title="snoozed title")
        self.notifications = ScheduleNotifications(ScheduleStore(self.path), "Asia/Taipei")
        self.tick()
        self.assertIsNone(self.action("claim")["delivery"])
        self.tick(later)
        self.assertEqual(self.action("claim", now=later)["delivery"]["id"], lease["id"])

    def second_daily_claim(self):
        self.edit(recurrence=dict(frequency="daily", count=3))
        self.now = "2026-09-13T08:50:00+08:00"
        return self.claim()

    def split(self, *, minute="00"):
        child = dict(self.item, title="next series", notes="copy change",
            start=f"2026-09-13T09:{minute}:00+08:00", end="2026-09-13T10:00:00+08:00")
        command = dict(action="update", scope="future", occurrenceDate="2026-09-13",
            id=self.record["id"], expectedRevision=self.record["revision"], confirmed=True,
            item=child, idempotencyKey="split")
        response = self.store.mutate(command)
        self.assertEqual(response, self.store.mutate(command))
        return response["successor"]["id"]

    def test_split_after_show_ack_targets_original_id(self):
        lease = self.second_daily_claim()
        self.action("authorize", **lease)
        successor = self.split()
        self.store.advance("2026-09-18")
        self.tick()
        self.assertIsNone(self.action("claim")["delivery"])
        for _ in range(2):
            self.assertEqual(self.action("ack", result="delivered", **lease)["state"], "delivered")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT item_id FROM schedule_notification_deliveries WHERE id=?",
                                        (lease["id"],)).fetchone()[0], successor)
            self.assertEqual(db.execute("""SELECT count(*) FROM schedule_notification_audit
                WHERE delivery_id=? AND json_extract(payload,'$.action')='delivered'""",
                (lease["id"],)).fetchone()[0], 1)

    def test_split_before_authorize_preserves_lease_and_title_without_tick(self):
        lease = self.second_daily_claim()
        self.split()
        self.assertEqual(self.action("authorize", **lease)["title"], "next series")

    def test_all_before_authorize_gets_updated_title_without_tick(self):
        lease = self.claim()
        self.store.mutate(dict(action="update", confirmed=True, id=self.record["id"],
            expectedRevision=1, idempotencyKey="rename", item=dict(self.item, title="changed")))
        self.assertEqual(self.action("authorize", **lease)["title"], "changed")

    def test_split_after_delivered_does_not_repeat_after_restart(self):
        lease = self.second_daily_claim()
        self.action("authorize", **lease)
        self.action("ack", result="delivered", **lease)
        self.split()
        self.store.advance("2026-09-18")
        self.notifications = ScheduleNotifications(ScheduleStore(self.path), "Asia/Taipei")
        self.assertIsNone(self.claim())
        self.tick("2026-09-14T08:50:00+08:00")
        self.assertIsNotNone(self.action("claim", now="2026-09-14T08:50:00+08:00")["delivery"])

    def test_split_preserves_snooze(self):
        lease = self.second_daily_claim()
        self.action("authorize", **lease)
        self.action("ack", result="delivered", **lease)
        later = "2026-09-13T09:00:00+08:00"
        self.action("snooze", id=lease["id"], until=later, confirmed=True)
        self.split()
        self.store.advance("2026-09-18")
        self.assertIsNone(self.claim())
        self.tick(later)
        self.assertEqual(self.action("claim", now=later)["delivery"]["id"], lease["id"])

    def test_split_changed_time_has_new_delivery(self):
        lease = self.second_daily_claim()
        self.action("authorize", **lease)
        self.split(minute="05")
        self.store.advance("2026-09-18")
        self.assertIsNone(self.claim())
        later = "2026-09-13T08:55:00+08:00"
        self.tick(later)
        self.assertNotEqual(self.action("claim", now=later)["delivery"]["id"], lease["id"])

    def test_due_delivery_ack_and_no_replay(self):
        self.tick("2026-09-12T08:49:59+08:00");self.assertIsNone(self.action("claim")["delivery"])
        delivery=self.claim();self.assertIsNotNone(delivery)
        self.assertIsNone(self.action("claim")["delivery"])
        self.assertEqual(self.action("authorize",**delivery)["state"],"dispatching")
        self.assertEqual(self.action("ack",**delivery,result="delivered")["state"],"delivered")
        self.tick();self.assertIsNone(self.action("claim")["delivery"])

    def test_claim_lease_recovers_but_dispatch_unknown_does_not_retry(self):
        first=self.claim();self.tick("2026-09-12T08:50:21+08:00")
        second=self.action("claim",now="2026-09-12T08:50:21+08:00")["delivery"]
        self.assertNotEqual(first["leaseToken"],second["leaseToken"])
        with self.assertRaises(ScheduleConflict):self.action("authorize",**first)
        self.action("authorize",now="2026-09-12T08:50:22+08:00",**second)
        self.tick("2026-09-12T08:50:45+08:00")
        self.assertEqual(self.notifications.read()["items"][0]["state"],"unknown")
        self.assertIsNone(self.action("claim",now="2026-09-12T08:50:45+08:00")["delivery"])

    def test_quiet_and_missed_window(self):
        self.action("preferences",confirmed=True,preferences={"timezone":"Asia/Taipei","quietEnabled":True,"quietStart":"08:00","quietEnd":"09:00"})
        self.tick();self.assertEqual(self.notifications.read()["items"][0]["state"],"suppressed")
        self.assertIsNone(self.action("claim")["delivery"])
        self.tick("2026-09-12T09:31:00+08:00");self.assertEqual(self.notifications.read()["items"][0]["state"],"missed")

    def test_quiet_ending_releases_recent_candidate(self):
        self.action("preferences",confirmed=True,preferences={"timezone":"Asia/Taipei","quietEnabled":True,"quietStart":"08:00","quietEnd":"08:55"})
        self.tick();self.tick("2026-09-12T08:55:00+08:00")
        self.assertEqual(self.notifications.read()["items"][0]["state"],"ready")

    def test_snooze_dismiss_and_restart(self):
        delivery=self.claim();self.action("authorize",**delivery);self.action("ack",**delivery,result="delivered")
        self.action("snooze",id=delivery["id"],confirmed=True,until="2026-09-12T09:10:00+08:00")
        self.notifications=ScheduleNotifications(ScheduleStore(self.path),"Asia/Taipei")
        self.tick("2026-09-12T09:00:00+08:00");self.assertEqual(self.notifications.read()["items"][0]["state"],"snoozed")
        self.tick("2026-09-12T09:10:00+08:00");self.assertEqual(self.notifications.read()["items"][0]["state"],"ready")
        self.action("dismiss",now="2026-09-12T09:10:00+08:00",id=delivery["id"],confirmed=True)
        self.tick("2026-09-12T09:11:00+08:00");self.assertEqual(self.notifications.read()["items"],[])

    def test_cancel_after_claim_prevents_dispatch(self):
        delivery=self.claim()
        self.store.mutate({"action":"cancel","id":self.record["id"],"expectedRevision":1,"confirmed":True,"idempotencyKey":"cancel"})
        with self.assertRaises(ScheduleConflict):self.action("authorize",**delivery)

    def test_multiple_consumers_only_one_claim(self):
        self.tick()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.action("claim")["delivery"],range(8)))
        self.assertEqual(sum(r is not None for r in results),1)

    def test_incremental_matches_fresh_reconciliation_over_quiet_and_expiry(self):
        from unittest.mock import patch
        self.action("preferences", confirmed=True, preferences=dict(timezone="Asia/Taipei",
            quietEnabled=True, quietStart="08:00", quietEnd="08:55"))
        for when, expected in (("08:50", "suppressed"), ("08:55", "ready"), ("09:30", "missed")):
            now = f"2026-09-12T{when}:00+08:00"
            self.tick(now)
            before = self.notifications.read()
            self.assertEqual(before["items"][0]["state"], expected)
            restarted = ScheduleNotifications(ScheduleStore(self.path),"Asia/Taipei")
            with patch.object(restarted,"_audit", side_effect=AssertionError):
                restarted.tick(now=now)
            self.assertEqual(restarted.read(), before)

    def test_abandon_invalidates_late_authorize_and_cannot_release_a_later_lease(self):
        first = self.claim()
        self.assertEqual(self.action("abandon_before_display", **first)["state"], "ready")
        with self.assertRaises(ScheduleConflict):
            self.action("authorize", **first)
        second = self.action("claim")["delivery"]
        self.action("authorize", **second)
        with self.assertRaises(ScheduleConflict):
            self.action("abandon_before_display", **first)
        self.action("ack", result="delivered", **second)
        with self.assertRaises(ScheduleConflict):
            self.action("abandon_before_display", **second)
        self.assertIsNone(self.action("claim")["delivery"])

    def test_invalid_preferences_and_snooze(self):
        with self.assertRaises(PermissionError):self.action("preferences",confirmed=False,preferences={})
        with self.assertRaises(ValueError):self.action("preferences",confirmed=True,preferences={"timezone":"UTC","quietEnabled":True,"quietStart":"08:00","quietEnd":"08:00"})
        delivery=self.claim();self.action("authorize",**delivery);self.action("ack",**delivery,result="failed")
        with self.assertRaises(ValueError):self.action("snooze",id=delivery["id"],confirmed=True,until="2026-09-01T00:00:00Z")

    def test_backend_prepares_wall_time_and_rejects_dst_gap(self):
        item=dict(self.item,start="2026-09-12T09:00",end="2026-09-12T10:00")
        self.assertTrue(prepare_item(item)["start"].endswith("+08:00"))
        with self.assertRaises(ValueError):prepare_item(dict(item,timezone="America/New_York",start="2026-03-08T02:30",end="2026-03-08T04:00"))
