from pathlib import Path
from datetime import datetime
import json
from unittest import TestCase, mock
import tempfile
import time
import os
from types import SimpleNamespace

from kuro_launcher import log_lifecycle as logs


class Lifecycle(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.dest = root / "destination"
        patch = mock.patch.multiple(logs, PRIMARY=self.dest, SPOOL=root / "spool")
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, KURO_LAUNCHER_LOGS_DIR="")
        env.start()
        self.addCleanup(env.stop)
        self.cfg = SimpleNamespace(root=root, open_llm_dir=root / "vt", logs_dir=self.dest)
        self.journal = root / "local_state/lifecycle/logs.jsonl"
        self.local = logs.spool(self.dest)

    def rows(self):
        return [json.loads(line) for line in self.journal.read_bytes().splitlines()]

    def offline(self):
        self.dest.touch()
        sink = logs.Sink(self.dest / "test.log")
        sink.write("seq-0001")
        self.assertEqual(sink.current_path, self.local / "test.log")
        for _ in range(2):
            report = logs.maintain(self.cfg, apply=True)
            self.assertEqual(report["state"], "offline")
            self.assertEqual(report["retention"]["spool"], {"files": 1, "bytes": 8})
        self.dest.unlink()
        self.dest.mkdir()
        return sink

    def test_ab_compatibility_uses_rotation(self):
        target = self.dest / "test.log"
        with mock.patch.object(logs, "LIMIT", 4):
            with logs.open_log(target, self.dest, "ab") as stream:
                stream.write(b"12345")
            os.utime(target, (1, 1))
            with logs.open_log(target, self.dest, "ab") as stream:
                stream.write(b"6")
        self.assertEqual(target.read_bytes(), b"6")
        closed, = self.dest.glob("*.closed")
        self.assertEqual(closed.read_bytes(), b"12345")

    def test_dated_sink_preserves_run_and_real_landing(self):
        path = self.dest / "llm/2020_8/20/boot/llm.combined.log"
        sink = logs.Sink(path, dated=True)
        with mock.patch.object(logs, "datetime", wraps=datetime) as date:
            date.now.return_value = datetime(2025, 12, 31)
            sink.write("001")
            previous = sink.current_path
            date.now.return_value = datetime(2026, 1, 1)
            sink.write("002")
        self.assertEqual(previous.relative_to(self.dest).as_posix(), "llm/2025_12/31/boot/llm.combined.log")
        self.assertEqual(previous.read_text(), "001")
        self.assertEqual(sink.current_path.relative_to(self.dest).as_posix(), "llm/2026_1/01/boot/llm.combined.log")
        self.assertEqual(sink.current_path.read_text(), "002")

    def test_crash_after_retirement_before_receipt_rechecks_conflict(self):
        sink = self.offline()
        target = self.dest / "offline/test.log"
        target.parent.mkdir()
        target.write_text("collision")
        emit = logs._emit

        def crash(cfg, row, state, dest):
            if state == "verified":
                raise OSError("power lost")
            emit(cfg, row, state, dest)

        with mock.patch.object(logs, "_emit", crash):
            report = logs.maintain(self.cfg, apply=True)
        self.assertEqual(report["pending"], 1)
        self.assertFalse((self.local / "test.log").exists())
        self.assertEqual(target.read_text(), "collision")
        self.assertEqual(sink.current_path.read_text(), "seq-0001")
        self.assertTrue(sink.current_path.name.startswith("test.log."))
        sink.current_path.write_text("seq-0077")
        for apply in (False, True, True):
            report = logs.maintain(self.cfg, apply=apply)
            self.assertEqual(report["pending"], 1)
            self.assertEqual(report["recovered"], 0)
        sink.current_path.write_text("seq-0001")
        self.assertEqual(logs.maintain(self.cfg, apply=True)["recovered"], 1)
        self.assertEqual(logs.maintain(self.cfg, apply=True)["pending"], 0)
        rows = self.rows()
        self.assertEqual([r["state"] for r in rows], ["planned", "verified"])
        self.assertEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual(Path(rows[1]["destination"]), sink.current_path)

    def test_interrupted_copy_retains_partial_and_retries_original_source(self):
        sink = self.offline()

        def crash(source, dest):
            dest.write(source.read(3))
            raise OSError("disk full")

        with mock.patch.object(logs.shutil, "copyfileobj", crash):
            report = logs.maintain(self.cfg, apply=True)
        self.assertEqual(report["partial"], 1)
        self.assertEqual(sink.current_path.read_text(), "seq-0001")
        part, = self.dest.rglob("*.part")
        self.assertEqual(part.stem, "." + self.rows()[0]["id"])
        self.assertEqual(logs.maintain(self.cfg, apply=True)["copied"], 1)
        self.assertEqual(sink.current_path.read_text(), "seq-0001")
        report = logs.maintain(self.cfg, apply=True)
        self.assertEqual(report["pending"], 1)
        self.assertEqual(report["copied"], 0)
        self.assertEqual(part.read_text(), "seq")
        self.assertEqual(len({r["id"] for r in self.rows()}), 1)
        self.assertEqual(self.rows()[-1]["state"], "verified")

    def test_unconfirmed_changed_source_and_missing_both_never_resolve(self):
        sink = self.offline()
        with mock.patch.object(logs, "verified_copy", side_effect=OSError("unavailable")):
            logs.maintain(self.cfg, apply=True)
        sink.current_path.write_text("replaced")
        report = logs.maintain(self.cfg, apply=True)
        self.assertEqual((report["unconfirmed"], report["pending"]), (1, 1))
        self.assertEqual(sink.current_path.read_text(), "replaced")
        sink.current_path.unlink()
        self.assertEqual(logs.maintain(self.cfg, apply=True)["unconfirmed"], 1)
        self.assertEqual(self.rows()[-1]["state"], "unconfirmed")

    def test_locked_expired_debug_does_not_block_other_candidates(self):
        import win32file

        debug = self.dest / "debug"
        debug.mkdir(parents=True)
        busy, other = (debug / f"debug_2024-01-0{n}.log" for n in (1, 2))
        for path in (busy, other):
            path.write_text("contents")
            os.utime(path, (1, 1))
        handle = win32file.CreateFile(str(busy), 0x80000000, 0, None, 3, 0, None)
        try:
            result = logs.maintain(self.cfg, apply=True)
            self.assertEqual((result["pending"], result["retired"]), (1, 1))
        finally:
            handle.Close()
        self.assertTrue(busy.exists())
        self.assertFalse(other.exists())
        self.assertEqual(logs.maintain(self.cfg, apply=True)["retired"], 1)

    def test_torn_verified_line_cannot_mask_missing_destination(self):
        sink = self.offline()
        logs.maintain(self.cfg, apply=True)
        self.journal.write_bytes(self.journal.read_bytes().rstrip())
        sink.current_path.unlink()
        for _ in range(2):
            result = logs.maintain(self.cfg, apply=True)
            self.assertEqual((result["journalErrors"], result["unconfirmed"]), (1, 1))
            self.assertEqual(result["state"], "pending")

    def test_retention_distinguishes_hold_instance_evidence_and_receipt(self):
        debug = self.dest / "debug"
        debug.mkdir(parents=True)
        for name in ("debug_2024-01-01.log", "debug_2024-01-02.333.log", "debug_2026-10-31.log"):
            p = debug / name
            p.write_text("old")
            os.utime(p, (1, 1))
        (debug / "debug_2024-01-02.hold").touch()
        sink = logs.Sink(self.dest / "core" / ("a"*32 + ".log"), dated=True)
        with mock.patch.object(logs, "LIMIT", 4):
            sink.write("12345")
            sink.write("6")
        self.assertIn("active", logs.maintain(self.cfg)["retention"])
        self.assertFalse(self.journal.exists())
        sink.close()
        result = logs.maintain(self.cfg, apply=True)
        self.assertEqual((result["retired"], result["retiredBytes"]), (1, 3))
        groups = result["retention"]
        self.assertEqual(groups["protected"]["files"], 3)
        self.assertEqual(groups["endedInstance"]["files"], 1)
        self.assertEqual(groups["closed"]["bytes"], 5)
        self.assertEqual(groups["receipt"]["bytes"], self.journal.stat().st_size)
        self.assertEqual(groups["recovery"]["bytes"], 3)
        self.assertEqual(logs.maintain(self.cfg, apply=True)["retired"], 0)

    def test_rotation_spool_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            e = root/"E"
            local = root/"C"
            cfg = SimpleNamespace(open_llm_dir=root, logs_dir=e)
            with mock.patch.multiple(logs,PRIMARY=e,SPOOL=local,LIMIT=4), mock.patch.object(logs,"online") as online:
                local=logs.spool(e)
                e.touch()
                online.return_value=False
                sink=logs.Sink(e/"sample.log")
                sink.write("abcd")
                sink.write("x")
                os.utime(local/"sample.log",(1,1))
                sink.write("z")
                self.assertEqual(logs.maintain(cfg,apply=True)["pending"],3)
                e.unlink()
                e.mkdir()
                (e/"offline").mkdir()
                (e/"offline/sample.log").write_text("other")
                online.return_value=True
                with (local/"sample.log").open() as locked:
                    self.assertEqual(logs.maintain(cfg,apply=True)["pending"],1)
                self.assertEqual(logs.maintain(cfg,apply=True)["copied"],1)
                self.assertEqual(logs.maintain(cfg,apply=True)["copied"],0)
                self.assertEqual({p.read_text() for p in (e/"offline").iterdir()}, {"abcd","x","z","other"})
                debug=e/"debug_2024-01-01.log"
                debug.write_text("debug")
                os.utime(debug,(1,1))
                item,=logs.expired(e,time.time())
                debug.write_text("changed")
                with self.assertRaises(ValueError):
                    logs.closed_copy(debug,local/"backup",item[1],retire=True)
                self.assertTrue(debug.exists())

    def test_upgrade_writer(self):
        import sys
        vt = Path(__file__).resolve().parents[1]/"Open-LLM-VTuber"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sys,"path",[str(vt),*sys.path]), mock.patch.dict(os.environ):
            from upgrade_codes.upgrade_manager import UpgradeManager
            import upgrade_codes.upgrade_manager as upgrade
            logger = upgrade.logger.bind()
            logger._core = type(upgrade.logger._core)()
            restore_logger = mock.patch.object(upgrade,"logger",logger)
            restore_logger.start()
            self.addCleanup(restore_logger.stop)
            root = Path(tmp)
            e = root/"destination"
            cfg = SimpleNamespace(open_llm_dir=root,logs_dir=e)
            manager = UpgradeManager.__new__(UpgradeManager)
            old = Path.cwd()
            os.chdir(root)
            try:
                with mock.patch.object(logs,"SPOOL",root/"spool"),mock.patch.object(logs,"LIMIT",1):
                    os.environ["KURO_LAUNCHER_LOGS_DIR"]=str(e)
                    e.touch()
                    manager._configure_logger()
                    logger.remove()
                    e.unlink()
                    self.assertEqual(logs.maintain(cfg,apply=True)["copied"],1)
                    self.assertIn("initialized",(e/"offline/upgrade/upgrade.log").read_text())
                    for _ in range(2):
                        manager._configure_logger()
                        logger.remove()
                    self.assertEqual(len(list((e/"upgrade").iterdir())),2)
                    rows=[json.loads(x) for x in (root/"local_state/lifecycle/logs.jsonl").read_text().splitlines()]
                    self.assertEqual([r["state"] for r in rows],["planned","verified"])
                    self.assertEqual(rows[0]["id"],rows[1]["id"])
                    del os.environ["KURO_LAUNCHER_LOGS_DIR"]
                    manager._configure_logger()
                    logger.remove()
                    self.assertTrue(list((root/"logs").glob("upgrade_*.log")))
            finally:
                os.chdir(old)
