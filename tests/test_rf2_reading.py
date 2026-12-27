"""RF2 P4: compare pages with the exact pre-projection implementation on synthetic data."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber import conversation_history_index as index
from open_llm_vtuber.chat_event_manager import store_history_event


class ReadingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.db = Path(tmp.name) / "conversation_history.sqlite3"
        self.owner = index.ConversationHistoryIndex(db_path=self.db)
        self.actor = "kuro_01"
        self.uid = "synthetic"
        for p in (patch.object(index, "_CONVERSATION_HISTORY_INDEX", self.owner),
                  patch.object(index, "local_encoder", return_value=None),
                  patch.dict(os.environ, KURO_MEMORY_ROOT=tmp.name)):
            p.start()
            self.addCleanup(p.stop)
        self.path = self.make_source(self.actor)
        self.events = self.path.with_suffix(".events.jsonl")

    def make_source(self, actor):
        path = Path(history._get_safe_history_path(actor, self.uid))
        path.parent.mkdir(parents=True)
        history._write_history(path, [
            {"role": "metadata", "title": "SECRET"},
            {"role": "system", "content": "SECRET"},
            {"role": "human", "content": actor + " Straße＋中文", "timestamp": "2026-12-27T00:00:00Z"},
            {"role": "ai", "content": "interrupted", "completion": "interrupted"},
        ])
        path.with_suffix(".events.jsonl").write_bytes(
            b'{"type":"tool_call","id":"same","summary":"ok","detail":"SECRET"}\n')
        return path

    def page(self, page=0, query="", revision="", actor=None):
        return history.get_history_page(actor or self.actor, self.uid, page=page,
                                        query=query, revision=revision)

    def test_actor_and_recall_are_separate(self):
        self.make_source("yumi_01")
        self.owner.sync(self.actor)
        before = self.path.read_bytes()
        self.assertEqual(self.page(query="SECRET")["total"], 0)
        self.assertEqual(self.page(query="  STRASSE＋中 ")["total"], 1)
        self.assertEqual(self.page(actor="yumi_01", query=self.actor)["total"], 0)
        rows = self.page()["rows"]
        self.assertEqual([r["role"] for r in rows], ["ai", "event", "human"])
        self.assertEqual(before, self.path.read_bytes())
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM conversation_messages").fetchone()[0], 1)

    def test_hot_reads_do_not_parse_sources_or_create_recall_work(self):
        first = self.page()
        with patch.object(index, "_messages", side_effect=AssertionError), \
                patch.object(index, "_events", side_effect=AssertionError):
            self.assertEqual(self.page(revision=first["revision"]), first)
            self.assertEqual(self.page(query="ok")["rows"], [first["rows"][1]])
            history.store_message(self.actor, self.uid, "human", "append", turn_id="test")
            self.assertEqual(self.page()["total"], 4)
        # Recall still has an independent pending source, never consumed by UI.
        pending = self.path.parent / ".index-pending" / self.path.name
        self.assertTrue(pending.exists())
        self.owner.sync(self.actor)
        self.assertFalse(pending.exists())
        self.page()
        self.assertFalse(pending.exists())

    def test_event_delta_and_changed_prefix(self):
        first = self.page()
        self.assertTrue(store_history_event(conf_uid=self.actor, history_uid=self.uid,
                                            event_type="tool_call", title="追加"))
        self.assertEqual(self.page(revision=first["revision"]), {"changed": True})
        with patch.object(index, "_messages", side_effect=AssertionError), \
                patch.object(index, "_events", wraps=index._events) as events:
            current = self.page()
            self.assertEqual(current["total"], 4)
            self.assertEqual(events.call_args.args[1], 1)
            self.assertNotIn(b"SECRET", events.call_args.args[0])
            self.events.write_bytes(self.events.read_bytes().replace(b'"ok"', b'"replaced"', 1) +
                                    b'{"type":"model_usage"}\n')
            self.assertEqual(self.page(query="replaced")["total"], 1)
            self.assertEqual(events.call_args.args[1], 0)
            self.assertNotIn("ok", self.page()["rows"][1]["content"])
        self.assertFalse((self.path.parent / ".index-pending").exists())

    def test_stable_search_order_across_three_pages_and_unicode(self):
        rows = [dict(role="human", content=f"{i} 日本語 %_\x00ß\u2028") for i in range(260)]
        history._write_history(self.path, rows)
        first = self.page()
        self.assertEqual(first["total"], 261)
        self.assertEqual(first["rows"][-1]["role"], "event")
        for page, expected in ((0, range(141,261)), (1, range(21,141)), (-1, range(1,21))):
            result = self.page(page, " 日本語 %_\x00SS ")
            self.assertEqual([r["number"] for r in result["rows"]], list(expected))
            for row in result["rows"]:
                self.assertEqual(row["contextPage"], (261-row["number"])//120)
        self.assertEqual(self.page(query=" %%% ")["total"], 0)

    def test_edit_rename_delete_and_late_read(self):
        original = self.page()
        self.assertTrue(history.modify_latest_message(self.actor, self.uid, "ai", "edited"))
        self.assertEqual(self.page(revision=original["revision"]), {"changed": True})
        self.assertEqual(self.page(query="edited")["total"], 1)
        self.assertTrue(history.rename_history_file(self.actor, self.uid, "moved"))
        with self.assertRaises(FileNotFoundError):
            self.page()
        self.uid = "moved"
        self.assertEqual(self.page(query="edited")["total"], 1)
        self.assertTrue(history.delete_history(self.actor, self.uid))
        with self.assertRaises(FileNotFoundError):
            self.page()
        self.owner.sync(self.actor)
        with closing(sqlite3.connect(self.db)) as conn:
            for name in ("timelines", "timeline_rows", "timeline_keys"):
                self.assertEqual(conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0], 0)

    def test_page_keys_survive_ordered_and_backdated_deltas(self):
        history._write_history(self.path, [dict(role="human", content=f"row{i}",
                                             timestamp="2026-01-01T00:00:00Z") for i in range(480)])
        self.events.unlink()
        self.assertEqual(self.page(2)["rows"][0]["content"], "row120")
        with patch.object(index, "_messages", side_effect=AssertionError):
            self.assertTrue(store_history_event(conf_uid=self.actor, history_uid=self.uid,
                                                event_type="tool_call", title="new"))
            self.assertEqual(self.page(2)["rows"][0]["content"], "row121")
            with self.events.open("ab") as out:
                out.write(b'{"type":"tool_call","title":"before"}\n')
            self.assertEqual(self.page(2)["rows"][0]["content"], "row121")
            history.store_message(self.actor, self.uid, "human", "last")
            self.assertEqual(self.page(2)["rows"][0]["content"], "row122")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual([r[0] for r in conn.execute("SELECT n FROM timeline_keys ORDER BY n")],
                             list(range(0, 483, 120)))
        warm = [self.page(i) for i in range(5)]
        self.db.unlink()
        self.assertEqual([self.page(i) for i in range(5)], warm)

    def test_delete_during_build_never_publishes(self):
        build = index._messages
        def race(data):
            self.assertTrue(history.delete_history(self.actor, self.uid))
            return build(data)
        with patch.object(index, "_messages", race), self.assertRaises(FileNotFoundError):
            self.page()
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM timelines").fetchone()[0], 0)

    def test_event_during_build_or_query_changes_revision(self):
        def race(fn):
            def append(*args):
                self.assertTrue(store_history_event(conf_uid=self.actor, history_uid=self.uid,
                                                    event_type="tool_call", title="late"))
                return fn(*args)
            return append
        with patch.object(index, "_messages", race(index._messages)):
            self.assertEqual(self.page(), {"changed": True})
        ready = self.page()
        self.assertEqual(ready["total"], 4)
        with patch.object(index, "_select_page", race(index._select_page)):
            self.assertEqual(self.page(revision=ready["revision"]), {"changed": True})
        self.assertEqual(self.page(query="late")["total"], 2)

    def test_format_rebuild_and_broken_source_never_publish_partial_rows(self):
        original = self.page()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE timelines SET format=0")
            conn.execute("DELETE FROM timeline_rows")
        self.assertEqual(self.page(), original)
        with self.events.open("ab") as out:
            out.write(b'{"unfinished"')
        with self.assertRaises(ValueError):
            self.page()
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT visible FROM timelines").fetchone()[0], 3)

    def test_corrupt_index_explicitly_fails_without_touching_sources(self):
        original = self.page()
        before = self.path.read_bytes(), self.events.read_bytes()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DELETE FROM timeline_rows")
        with self.assertRaisesRegex(ValueError, "Incomplete history projection"):
            self.page()
        self.db.unlink()
        self.assertEqual(self.page(), original)
        self.db.write_bytes(b"not sqlite" * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            self.page()
        self.assertEqual(before, (self.path.read_bytes(), self.events.read_bytes()))

    def test_two_first_readers_share_wal_setup(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        def open_first(path):
            owner = index.ConversationHistoryIndex(db_path=path)
            ready.wait(timeout=10)
            with closing(owner._connect()) as conn:
                owner._ensure_schema(conn)
                return conn.execute("PRAGMA journal_mode").fetchone()[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            for i in range(10):
                ready = Barrier(2)
                path = self.db.with_name(f"pair{i}.sqlite3")
                with self.subTest(pair=i):
                    self.assertEqual(list(pool.map(open_first, (path, path))), ["wal", "wal"])

    def test_wal_writer_blocks_rebuild_not_valid_read_and_retry_succeeds(self):
        expected = self.page()
        connect = sqlite3.connect
        sql = []

        def nowait(path):
            db = connect(path)
            db.execute("PRAGMA busy_timeout=0")
            db.set_trace_callback(sql.append)
            return db

        with closing(self.owner._connect()) as busy, patch.object(sqlite3, "connect", nowait):
            busy.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.page(), expected)
            self.assertTrue(any(stmt.startswith("SELECT") for stmt in sql))
            self.assertFalse(any(stmt.startswith(("BEGIN IMMEDIATE", "PRAGMA journal_mode", "CREATE",
                                                  "INSERT", "UPDATE", "DELETE"))
                                 for stmt in sql))
            with self.events.open("ab") as out:
                out.write(b'{"type":"tool_call","title":"during lock"}\n')
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.page()
            busy.rollback()
        self.assertEqual(self.page(query="during lock")["total"], 1)

    def test_main_append_and_event_ties_match_cold_rebuild_after_touch(self):
        self.page()
        with patch.object(history, "_now_iso", return_value="2026-12-27T00:00:00Z"):
            history.store_message(self.actor, self.uid, "human", "tie test")
        with self.events.open("ab") as out:
            out.write(b'{"type":"tool_call","timestamp":"2026-12-27T00:00:00Z"}\n')
        first = self.page()
        self.assertEqual([r["role"] for r in first["rows"][-3:]], ["human", "human", "event"])
        with patch.object(index, "_messages", side_effect=AssertionError):
            history.prepare_desktop_selection(self.actor, self.uid, lambda *_: None)
            warm = self.page()
        self.assertEqual(first["rows"], warm["rows"])
        self.db.unlink()
        self.assertEqual(self.page(), warm)
