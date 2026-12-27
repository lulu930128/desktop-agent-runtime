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
