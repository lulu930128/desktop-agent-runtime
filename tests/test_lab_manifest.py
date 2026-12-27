import tempfile
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from open_llm_vtuber.agent_workspace import lab_runner as lab, lab_manifest


class Publications(TestCase):
    def test_versions(self):
        with tempfile.TemporaryDirectory() as root:
            for actor in ("kuro_01","yumi_01"):
                folder=Path(root)/actor
                folder.mkdir()
                outputs={f"data/{n}.txt":"YQ==" for n in range(12)}
                previous=None
                for i in range(2):
                    record=dict(actor=actor,project="p",job=str(i),previous=None)
                    content=lab.snapshot(folder,record)
                    self.assertEqual(record["previous"],previous)
                    self.assertEqual(len(content),12*i)
                    record["inputs"]=lab_manifest.describe(content)
                    name=Path(lab.publish(folder,outputs,publication=record)).name
                    raw=(folder/"Runs"/(".manifest-"+name+".json")).read_bytes()
                    self.assertEqual(json.loads(raw)["duplicateBytes"],11)
                    self.assertEqual(lab_manifest.reconcile(folder,name,actor,"p",record["manifestHash"]),"published")
                    previous=name
                rename=Path.rename
                def fail(stage,target):
                    if stage.name.startswith(".pending-"):
                        raise OSError
                    return rename(stage,target)
                with patch.object(Path,"rename",fail),self.assertRaises(OSError):
                    lab.publish(folder,outputs,publication=dict(actor=actor,project="p"))
                ref={}
                lab.snapshot(folder,ref)
                self.assertEqual(ref["previous"],previous)
