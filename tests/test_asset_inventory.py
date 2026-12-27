from unittest import TestCase
from pathlib import Path
import tempfile
from kuro_launcher.asset_inventory import inventory,classify_bundle,RELEASE_PIN


class Assets(TestCase):
    def test_references(self):
        self.assertEqual(classify_bundle(RELEASE_PIN.fingerprint,[],[]),"pin")
        self.assertEqual(classify_bundle("old",[],["old"]),"rollback")
        self.assertEqual(classify_bundle("in-use",["in-use"],[]),"loaded")
        self.assertEqual(classify_bundle("a"*64,[],[]),"review")
        self.assertEqual(classify_bundle(".building",[],[]),"build")
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"source.psd"
            path.write_bytes(b"original")
            first=inventory({"assets":tmp,"duplicate":tmp})
            self.assertEqual(len(first["gaps"]),1)
            with path.open() as busy:
                second=inventory({"assets":tmp},previous=first)
            self.assertEqual(second["items"],first["items"])
            self.assertEqual(second["totals"]["assets"]["delta"],0)

    def test_persistent_worker(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import json
        from kuro_launcher.asset_inventory import capacity
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/"history"
            directory.mkdir()
            (directory/"owner.pending").write_bytes(b"pending")
            for parent in (".formation-pending",".formation-pending/experience",".append-pending",".index-pending"):
                (directory/parent).mkdir()
                (directory/parent/"marker.json.lock").write_bytes(b"0")
            cfg=SimpleNamespace(root=root,logs_dir=root/"logs",config_path=root/"settings")
            with patch("kuro_launcher.config.agent_spaces_root",return_value=root),patch(
                    "kuro_launcher.asset_inventory.scopes",return_value={"history":directory}):
                for delta in (None,1):
                    owner=SimpleNamespace(cfg=cfg)
                    capacity(owner)
                    item=owner.capacity_status["groups"]["history"]
                    self.assertEqual(item["pending"],1)
                    self.assertEqual(item["delta"],delta)
                    self.assertEqual(item["restore"],"unverified")
                    self.assertTrue(json.loads((root/"local_state/lifecycle/inventory.json").read_bytes())["items"])
                    (directory/"other").write_bytes(b"x")
