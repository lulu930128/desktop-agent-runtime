"""Isolated coverage for the Core and launcher extension boundaries."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from kuro_core.integrations import IntegrationRegistry
from kuro_core.hub_integration import observation
from kuro_core.work_evidence import WorkEvidenceRead
from kuro_core.schedule_notifications import ScheduleNotifications
from kuro_core.schedule_store import ScheduleStore
from kuro_core.storage import KuroCoreStore
from kuro_core.today_capability import TodayCapability
from kuro_launcher.project_manager import list_project_definitions, load_project_definition


class CoreFoundation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite3"
        self.core = KuroCoreStore(self.path)
        self.core.initialize()
        self.store = ScheduleStore(self.path)

    def test_expired_event_is_not_reopened_on_every_tick(self):
        item = dict(title="fixture", kind="event", timezone="Asia/Taipei",
                    start="2026-09-12T09:00:00+08:00", end="2026-09-12T10:00:00+08:00",
                    notification=dict(enabled=True, minutesBefore=10, channel="desktop"))
        self.store.mutate(dict(action="create", confirmed=True, idempotencyKey="new", item=item))
        self.store.advance("2026-09-12")
        notifications = ScheduleNotifications(self.store, "Asia/Taipei")
        notifications.tick(now="2026-09-12T08:00:00+08:00")
        notifications.tick(now="2026-09-12T10:01:00+08:00")
        restarted = ScheduleNotifications(ScheduleStore(self.path), "Asia/Taipei")
        for _ in range(100):
            restarted.tick(now="2026-09-12T10:02:00+08:00")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM schedule_notification_deliveries").fetchone()[0], "cancelled")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM schedule_notification_audit").fetchone()[0], 1)

    def test_schema_checks_all_generation_triggers_and_binding(self):
        self.core.initialize()
        for kind, name in [("INDEX", "schedule_original_binding"), ("TRIGGER", "schedule_items_INSERT"),
                           ("TRIGGER", "schedule_occurrences_UPDATE"), ("VIEW", "schedule_visible")]:
            with self.subTest(name=name), closing(sqlite3.connect(self.path)) as db:
                sql = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
                db.execute(f"DROP {kind} {name}")
                if kind == "VIEW":
                    db.execute("CREATE VIEW schedule_visible AS SELECT * FROM schedule_items")
                if kind == "INDEX":
                    db.execute("CREATE INDEX schedule_original_binding ON schedule_instance_metadata(source)")
                try:
                    with self.assertRaisesRegex(RuntimeError, name):
                        self.core.initialize()
                finally:
                    db.execute(f"DROP {kind} IF EXISTS {name}")
                    db.execute(sql)
        self.core.initialize()

    def test_failed_optional_source_does_not_break_today(self):
        registry = IntegrationRegistry()
        source = Mock()
        source.work.side_effect = TimeoutError("private detail")
        registry.register_readonly("example", source)
        healthy = Mock()
        healthy.work.side_effect = lambda now: WorkEvidenceRead((), observation(
            "healthy", now, limitations=("synthetic_snapshot",)))
        registry.register_readonly("healthy", healthy)
        today = TodayCapability(registry)
        result = today.read({})
        self.assertFalse(result["complete"])
        self.assertNotIn("private detail", str(result))
        overview = {s["sourceId"]: s for s in result["sourceOverview"]}
        self.assertIn("japanese_study", overview)
        self.assertIn("synthetic_snapshot", overview["healthy"]["limitations"])
        self.assertEqual(overview["example"]["availability"], "offline")
        self.assertIsNone(overview["example"]["evidenceCount"])
        self.assertIn("source_timeout", overview["example"]["limitations"])
        self.assertIn("example", registry.status()["readonlySources"])
        self.assertIn("example", [s["sourceId"] for s in today.read_observations({})["sources"]])
        self.assertIsNotNone(today.view(as_of=datetime.now(timezone.utc)))

    def test_readonly_extension_registration_is_bounded_and_static(self):
        registry = IntegrationRegistry()
        adapter = Mock()
        for name in ("mail", "study", "japanese_study", "../other", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                registry.register_readonly(name, adapter)
        with self.assertRaises(ValueError):
            registry.register_readonly("invalid", object())
        registry.register_readonly("demo", adapter)
        with self.assertRaises(ValueError):
            registry.register_readonly("demo", adapter)
        api = Mock()
        registry.register_routes(api)
        api.register.assert_any_call("GET", "/v1/integrations/demo", adapter.read)
        self.assertIsNone(registry.status()["readonlySources"]["demo"]["enabled"])
        adapter.read.assert_not_called()
        adapter.work.assert_not_called()
        with self.assertRaises(ValueError):
            registry.register_readonly("late", adapter)


class ProjectFoundation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def pack(self, folder, content, prompts=True):
        path = self.root / folder / "project.yaml"
        path.parent.mkdir()
        path.write_text(content, encoding="utf-8")
        if prompts:
            (path.parent / "prompts").mkdir()
            for name in ("project", "tool"):
                (path.parent / "prompts" / (name + "_prompt.txt")).write_text("ok", encoding="utf-8")
        return path

    def test_conflicts_and_invalid_packs_are_diagnosed(self):
        self.pack("valid", "project_id: valid")
        self.pack("one", "project_id: same-id")
        self.pack("two", "project_id: Same_Id")
        self.pack("bad", "project_id: [")
        self.pack("future", "project_id: future\nschema_version: 999")
        self.pack("missing", "project_id: missing", False)
        with self.assertLogs("kuro_launcher.project_manager", level="WARNING") as records:
            projects = list_project_definitions(self.root)
        self.assertEqual([p.project_id for p in projects], ["valid"])
        for folder in ("one", "two", "bad", "missing", "future"):
            self.assertIn(folder, " ".join(records.output))

    def test_version_and_declared_optional_style(self):
        for index, value in enumerate(("schema_version: true", "revision: 0", "prompts: []",
                                       "prompts: {response_style_prompt: missing.txt}")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_project_definition(self.pack(str(index), "project_id: demo\n" + value))
