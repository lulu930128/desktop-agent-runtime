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
