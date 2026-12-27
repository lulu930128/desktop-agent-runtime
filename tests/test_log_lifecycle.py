from pathlib import Path
from unittest import TestCase, mock
import tempfile
import time
import os
from types import SimpleNamespace

from kuro_launcher import log_lifecycle as logs


class Lifecycle(TestCase):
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
        import json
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
