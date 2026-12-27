"""Recovery, projection parity and isolation on synthetic canonical History files."""
from contextlib import closing
from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from open_llm_vtuber import chat_history_manager as history
from open_llm_vtuber import history_transcript as transcript
from open_llm_vtuber import event_append
from open_llm_vtuber.history_lifecycle import MissingHistorySource
from open_llm_vtuber.chat_event_manager import read_history_events
from open_llm_vtuber import personal_experience as experience
from open_llm_vtuber.chat_event_manager import store_history_event
from open_llm_vtuber.conversation_history_index import _CONVERSATION_HISTORY_INDEX as index
from open_llm_vtuber.memory_maintenance import backup, restore


class Transcript(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.root = Path(folder.name).resolve()
        os.chdir(self.root)
        env = patch.dict(os.environ, KURO_MEMORY_ROOT=str(self.root / "memories"), KURO_MEMORY_ENCODER_DIR="")
        env.start()
        self.addCleanup(env.stop)
        self.actor = "a"
        self.uid = history.create_new_history(self.actor)
        self.path = Path(history._get_safe_history_path(self.actor, self.uid))
        self.addCleanup(transcript.forget, self.path)
        self.write("first", "initial")

    def write(self, turn, text, **options):
        return history.store_message(self.actor, self.uid, "human", text, turn_id=turn,
                                     completion="received", project_id="demo", **options)

    def fail_append(self, turn="pending", **options):
        with patch.object(transcript, "_apply", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.write(turn, "recover", **options)
        self.assertTrue(transcript.journal(self.path).is_file())

    def test_recovered_intent_is_idempotent_and_carries_the_matching_grant(self):
        turn = uuid4().hex
        with patch.object(experience, "capture_grant", return_value=str(uuid4())):
            self.fail_append(turn, capture_live_source=True)
        self.assertTrue(experience.centrally_managed_turn(self.actor, turn))
        data = history.read_memory_source(self.root, self.actor, self.uid, turn)
        self.assertEqual(data["text"], "recover")
        self.assertTrue(data["central_grant"])
        self.assertFalse(transcript.journal(self.path).exists())
        receipt = self.write(turn, "recover")
        self.assertEqual(receipt["previous_turn_id"], "first")
        self.assertEqual(receipt["observed_at"], data["observed_at"])
        self.assertEqual(history.get_metadata(self.actor, self.uid)["message_count"], 2)
        with self.assertRaises(ValueError):
            self.write(turn, "conflict")

    def test_changed_file_or_intent_is_preserved(self):
        self.fail_append()
        marker = transcript.journal(self.path)
        good = marker.read_bytes()
        marker.write_bytes(good.replace(b"recover", b"corrupt"))
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            history.get_history(self.actor, self.uid, strict=True)
        self.assertEqual(self.path.read_bytes(), original)
        marker.write_bytes(good)
        modified = original.replace(b"initial", b"changed")
        self.path.write_bytes(modified)
        with self.assertRaises(ValueError):
            self.write("more", "test")
        self.assertEqual(self.path.read_bytes(), modified)
        self.assertEqual(marker.read_bytes(), good)
        self.path.write_bytes(original)
        replacement = self.path.with_suffix(".other")
        replacement.write_bytes(original)
        os.replace(replacement, self.path)
        with self.assertRaises(ValueError):
            history.get_history(self.actor, self.uid, strict=True)
        self.assertTrue(marker.exists())
        self.assertEqual(original, self.path.read_bytes())

    def test_pending_is_resolved_before_backup_and_rename(self):
        self.fail_append()
        archive = self.root / "save.zip"
        backup(self.root, archive)
        target = self.root / "restore"
        self.assertTrue(restore(archive, target)["verified"])
        self.assertEqual(json.loads((target / self.path).read_bytes())[-1]["content"], "recover")
        self.fail_append("move")
        self.assertTrue(history.rename_history_file(self.actor, self.uid, "renamed"))
        self.assertEqual([r["turn_id"] for r in history.get_history(self.actor, "renamed", strict=True)],
                         ["first", "pending", "move"])
        self.assertFalse(transcript.journal(self.path).exists())

    def test_warm_and_cold_views_agree_under_timestamp_ties_and_event_order(self):
        rows = json.loads(self.path.read_bytes())
        for i in range(670):
            role = ("ai", "system", "human")[i % 3]
            rows.append(dict(role=role, timestamp=f"2020-01-{i%22+1:02d}T17:00:00+08:00", content=str(i)))
        self.path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
        self.write("late", "多行\n🪷\u2028，最後一行")
        self.write("other", "田\n🙂")
        self.assertTrue(store_history_event(conf_uid=self.actor, history_uid=self.uid, event_type="tool_call"))
        actual = history.get_history(self.actor, self.uid)
        self.assertEqual(actual[:-2], rows[1:])
        warm = history.get_history_timeline(self.actor, self.uid, limit=500)
        visible = history.get_history_list(self.actor, strict=True)
        self.assertIsNotNone(transcript.recent(self.path))
        history.get_history_list(self.actor)[0]["latest_message"]["content"] = "changed"
        transcript.forget(self.path)
        self.assertEqual(history.get_history_timeline(self.actor, self.uid, limit=500), warm)
        self.assertEqual(history.get_history_list(self.actor, strict=True), visible)
        self.assertEqual(visible[0]["latest_message"]["content"], "田\n🙂")

    def test_timestamp_ties_keep_the_recorded_turn_order(self):
        with patch.object(history, "_now_iso", return_value="2030-03-03T11:00:00+08:00"):
            for i in range(3):
                self.write(str(i), f"question {i}")
                history.store_message(self.actor, self.uid, "ai", f"answer {i}", turn_id=str(i), completion="complete")
        for _ in range(2):
            rows = history.get_history_timeline(self.actor, self.uid, limit=4)
            self.assertEqual([r["content"] for r in rows], ["question 1", "answer 1", "question 2", "answer 2"])
            transcript.forget(self.path)

    def test_full_reader_tracks_content_and_event_revision_without_switching(self):
        rows = json.loads(self.path.read_bytes())
        rows.extend(dict(content=str(i), role="human", timestamp="2030-04-04T12:00:00Z")
                    for i in range(350))
        history._write_history(self.path, rows)
        def read(page=0, query="", rev=""):
            return history.get_history_page(self.actor, self.uid, page=page, query=query, revision=rev)
        latest = read()
        self.assertEqual([r["number"] for r in latest["rows"]], list(range(232,352)))
        match, = read(query="initial")["rows"]
        self.assertEqual(match["contextPage"], latest["last"])
        oldest = read(page=-1, rev=latest["revision"])
        self.assertEqual(oldest["rows"][0]["content"], "initial")
        self.assertTrue(store_history_event(conf_uid=self.actor, history_uid=self.uid, event_type="tool_call",
                                            title="Fixture Event"))
        self.assertEqual(read(rev=latest["revision"]), {"changed": True})
        self.assertEqual(read(query="fixture event")["total"], 1)
        with self.assertRaises(ValueError):
            read(page=True)

    def test_header_growth_replaces_atomically_without_truncating_values(self):
        huge = "🌌標題" * 3200
        self.assertTrue(history.update_metadate(self.actor, self.uid, {"title": huge}))
        for i in range(4):
            self.write(str(i), f"row{i}")
        self.assertEqual(history.get_metadata(self.actor, self.uid)["title"], huge)
        self.assertEqual(json.loads(self.path.read_bytes())[0]["message_count"], 5)

    def test_stable_ids_and_a_cancelled_writer_cannot_revive_deleted_history(self):
        start = history.get_metadata(self.actor, self.uid)["conversation_id"]
        self.assertFalse(history.update_metadate(self.actor, self.uid, {"conversation_id": "changed"}))
        self.write("second", "another")
        self.write("second", "another")
        first = history.get_history(self.actor, self.uid)
        self.assertEqual(len({row["message_id"] for row in first}), 2)
        self.assertTrue(history.rename_history_file(self.actor, self.uid, "newname"))
        self.assertEqual(start, history.get_metadata(self.actor, "newname")["conversation_id"])
        self.assertEqual(first, history.get_history(self.actor, "newname"))
        self.assertTrue(history.delete_history(self.actor, "newname"))
        for uid in (self.uid, "newname"):
            with self.assertRaises(FileNotFoundError):
                history.store_message(self.actor, uid, "ai", "too late", require_existing=True)
            self.assertFalse(Path(history._get_safe_history_path(self.actor, uid)).exists())

    def test_event_failure_keeps_previous_file_and_unicode_is_not_a_boundary(self):
        from open_llm_vtuber.chat_event_manager import read_history_events
        details = dict(conf_uid=self.actor, history_uid=self.uid, event_type="tool_call",
                       detail={"text":"line\u2028next"}, compact_detail=False)
        self.assertTrue(store_history_event(**details))
        path = self.path.with_suffix(".events.jsonl")
        before = path.read_bytes()
        with patch("os.replace", side_effect=OSError("interrupted")):
            self.assertFalse(store_history_event(**details))
        self.assertEqual(path.read_bytes(), before)
        row, = read_history_events(self.actor, self.uid, strict=True)
        self.assertEqual(row["detail"]["text"], details["detail"]["text"])

    def interrupt_event(self):
        marker = event_append.intent(self.path)
        event = self.path.with_suffix(".events.jsonl")
        replace = os.replace

        def interrupt(src, dst):
            replace(src, dst)
            if Path(dst) == marker:
                payload = json.loads(marker.read_bytes())["data"].encode()
                with event.open("ab") as out:
                    out.write(payload[:len(payload) // 2])
                raise OSError("interrupted after intent publication")

        with patch("os.replace", interrupt):
            self.assertFalse(store_history_event(conf_uid=self.actor, history_uid=self.uid,
                                                 event_type="tool_call", title="interrupted"))
        return json.loads(json.loads(marker.read_bytes())["data"])["id"]

    def test_open_recovers_event_before_metadata_replace(self):
        expected = self.interrupt_event()
        self.assertTrue(history.touch_history_opened(self.actor, self.uid))
        for _ in range(2):
            events = read_history_events(self.actor, self.uid, strict=True)
            self.assertEqual([event["id"] for event in events], [expected])

    def test_page_revision_after_event_recovery(self):
        self.interrupt_event()

        def read(rev=""):
            return history.get_history_page(self.actor, self.uid, page=0, revision=rev, query="")

        first = read()
        self.assertEqual(first["total"], 2)
        self.assertEqual(read(first["revision"]), first)
        self.assertTrue(store_history_event(conf_uid=self.actor, history_uid=self.uid,
                                            event_type="tool_call"))
        self.assertEqual(read(first["revision"]), {"changed": True})

    def test_preview_does_not_repair_and_apply_recalculates_stale_rows(self):
        from open_llm_vtuber import memory_maintenance as maintenance
        history.store_message(self.actor, self.uid, "human", "legacy")
        history.store_message(self.actor, self.uid, "ai", "answer")
        ident = self.interrupt_event()
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes())
                    for p in self.path.parent.rglob("*") if p.is_file()}
        before = snapshot()
        dry = maintenance.backfill(self.actor, include_legacy=True)
        self.assertEqual(dry["receipts"][self.uid]["reason"], "recovery_pending")
        self.assertEqual(before, snapshot())
        prepare = maintenance._prepare
        calls = []
        def race(rows, *args):
            calls.append(len(rows))
            if len(calls) == 1:
                self.write("concurrent", "keep")
            return prepare(rows, *args)
        with patch.object(maintenance, "_prepare", race):
            result = maintenance.backfill(self.actor, include_legacy=True, apply=True)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(calls, [4, 5])
        self.assertEqual(history.get_history(self.actor, self.uid)[-1]["content"], "keep")
        self.assertEqual(read_history_events(self.actor, self.uid)[0]["id"], ident)

    def test_both_intents_restart_multiprocess_and_header_growth(self):
        import subprocess
        import sys
        self.fail_append()
        # Reproduce a legacy writer publishing an event before transcript repair.
        with patch.object(transcript, "recover_locked"):
            expected = self.interrupt_event()
        code = """
import sys
from open_llm_vtuber import chat_event_manager as events
actor, uid, name = sys.argv[1:]
assert events.store_history_event(conf_uid=actor, history_uid=uid, event_type="tool_call", title=name)
"""
        jobs = [subprocess.Popen([sys.executable, "-B", "-c", code, self.actor, self.uid, str(i)])
                for i in range(3)]
        self.assertEqual([job.wait(timeout=60) for job in jobs], [0, 0, 0])
        self.assertEqual([r["turn_id"] for r in history.get_history(self.actor, self.uid)],
                         ["first", "pending"])
        rows = read_history_events(self.actor, self.uid, strict=True)
        self.assertEqual(rows[0]["id"], expected)
        self.assertEqual({r["title"] for r in rows[1:]}, {"0", "1", "2"})
        # Force last_preview to outgrow a valid fixed-width header. A long
        # message name alone only changes the body and cannot exercise replace.
        items = json.loads(self.path.read_bytes())
        meta = items[0]
        meta["pad"] = ""
        meta["pad"] = "x" * (2040 - len(b"[\t" + transcript._encode(meta)))
        self.path.write_bytes(transcript._header(meta, 2048) + b"".join(
            b"," + transcript._encode(row) + b"\n" for row in items[1:]) + b"]")
        transcript.forget(self.path)
        before = self.path.stat()
        final = self.interrupt_event()
        self.write("wide", "w" * 100)
        self.assertFalse(os.path.samestat(before, self.path.stat()))
        self.assertEqual(read_history_events(self.actor, self.uid, strict=True)[-1]["id"], final)

    def test_preview_reports_pair_without_remaining_transcript(self):
        from open_llm_vtuber import history_lifecycle, memory_maintenance
        self.path.unlink()
        marker = self.path.parent / history_lifecycle.PENDING
        marker.write_bytes(b"preserve")
        result = memory_maintenance.backfill(self.actor)
        self.assertEqual(result["remaining"], 1)
        self.assertEqual(result["receipts"][marker.name]["reason"], "recovery_pending")
        self.assertEqual(marker.read_bytes(), b"preserve")

    def test_owner_replaced_after_publication_is_not_rebound(self):
        self.interrupt_event()
        replacement = self.path.with_suffix(".replacement")
        replacement.write_bytes(self.path.read_bytes())
        os.replace(replacement, self.path)
        marker, events = event_append.intent(self.path), self.path.with_suffix(".events.jsonl")
        evidence = marker.read_bytes(), events.read_bytes()
        with self.assertRaisesRegex(ValueError, "event recovery conflict"):
            history.get_history_page(self.actor, self.uid, page=0, revision="", query="")
        self.assertEqual(evidence, (marker.read_bytes(), events.read_bytes()))

    def test_pending_missing_source_never_recreates_or_certifies(self):
        self.interrupt_event()
        self.check_missing_owner(event_append.intent(self.path))

    def test_transcript_intent_missing_source(self):
        self.fail_append()
        self.check_missing_owner(transcript.journal(self.path))

    def check_missing_owner(self, marker):
        self.path.unlink()
        original = marker.read_bytes()
        archive = self.root / "broken.zip"
        actions = {
            "store_message": lambda: self.write("late", "text"),
            "page": lambda: history.get_history_page(self.actor, self.uid, page=0, revision="", query=""),
            "selection": lambda: history.history_selection_payload(self.actor, self.uid),
            "backup": lambda: backup(self.root, archive),
        }
        for read in (history.get_history, history.get_history_timeline, read_history_events):
            for strict in (False, True):
                actions[f"{read.__name__}(strict={strict})"] = (
                    lambda fn=read, mode=strict: fn(self.actor, self.uid, strict=mode))
        for name, action in actions.items():
            with self.subTest(action=name):
                with self.assertRaises(MissingHistorySource):
                    action()
                self.assertEqual(marker.read_bytes(), original)
                self.assertFalse(self.path.exists())
                self.assertFalse(archive.exists())

    def test_empty_history_without_intent_is_not_a_recovery_error(self):
        uid = history.create_new_history(self.actor)
        for read in (history.get_history, history.get_history_timeline, read_history_events):
            for strict in (False, True):
                with self.subTest(action=read.__name__, strict=strict):
                    self.assertEqual(read(self.actor, uid, strict=strict), [])
            self.assertEqual(read(self.actor, "absent"), [])
        page = history.get_history_page(self.actor, uid, page=0, revision="", query="")
        self.assertEqual((page["total"], page["rows"]), (0, []))
        backup(self.root, self.root / "normal.zip")

    def test_partial_event_backup_replay_and_rename(self):
        from open_llm_vtuber import event_append
        from open_llm_vtuber.chat_event_manager import read_history_events
        event = self.path.with_suffix(".events.jsonl")
        self.interrupt_event()
        archive=self.root/"snapshot.zip"
        backup(self.root,archive)
        restore(archive,self.root/"recovered")
        self.assertEqual(len(read_history_events(self.actor,self.uid,strict=True)),1)
        self.assertTrue(history.rename_history_file(self.actor,self.uid,"moved"))
        moved=event.with_name("moved.events.jsonl")
        self.assertTrue(moved.is_file())
        before=moved.read_bytes()
        for corrupt in (before+b"{",before+before):
            moved.write_bytes(corrupt)
            with self.assertRaises(ValueError):
                backup(self.root,self.root/"broken.zip")
        moved.write_bytes(before)
        self.assertTrue(history.delete_history(self.actor,"moved"))
        self.assertFalse(moved.exists())

    def test_concurrent_events(self):
        from concurrent.futures import ThreadPoolExecutor
        from open_llm_vtuber.chat_event_manager import read_history_events
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda i:store_history_event(conf_uid=self.actor,history_uid=self.uid,
                              event_type="tool_call",title=str(i)),range(100)))
        self.assertTrue(all(results))
        rows=read_history_events(self.actor,self.uid,limit=None,strict=True)
        self.assertEqual(len({r["id"] for r in rows}),100)
        self.assertEqual({r["title"] for r in rows},{str(i) for i in range(100)})

    def test_delta_episode_offsets_match_rebuilt_index_after_recovery(self):
        index.sync(self.actor)
        for i in range(8):
            turn = f"test{i}"
            self.write(turn, f"fixture turn {i}")
            history.store_message(self.actor, self.uid, "ai", f"reply {i}", turn_id=turn, completion="complete",
                                  project_id="demo")
        def projection():
            with closing(index._connect()) as conn:
                return [tuple(r) for r in conn.execute("SELECT message_index, role, message_json FROM "
                            "conversation_messages ORDER BY message_index, role")]
        hot = projection()
        self.assertTrue(any(r[0] > 10 and r[1] == "episode" for r in hot))
        pending = self.path.parent / ".index-pending" / self.path.name
        self.assertFalse(pending.exists())
        pending.touch()
        index.sync(self.actor)
        self.assertEqual(projection(), hot)
        self.fail_append("after")
        index.sync(self.actor)
        self.assertFalse(transcript.journal(self.path).exists())
        self.assertTrue(any("recover" in r[2] for r in projection()))
