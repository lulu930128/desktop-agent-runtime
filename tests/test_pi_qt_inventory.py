"""KURO-PI-1227 P13. Isolated replicas only, no runtime startup."""
import json
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
import unittest

from kuro_launcher.asset_inventory import inventory
from kuro_launcher.qt_web_release import RELEASE_PIN


class QtInventory(unittest.TestCase):
    def setUp(self):
        run = tempfile.TemporaryDirectory()
        self.addCleanup(run.cleanup)
        self.qt = Path(run.name) / "qt"
        self.name = RELEASE_PIN.fingerprint
        self.bundle = self.qt / self.name
        source = Path(__file__).resolve().parents[1] / "assets/qt-owner" / self.name
        shutil.copytree(source, self.bundle)

    def test_same_fingerprint_different_boot_pin(self):
        # Disk pin is valid, but the previous loaded pin under the same name differs.
        mismatched = replace(RELEASE_PIN, manifest_sha256="0"*64)
        report = inventory({"qt": self.qt}, loaded=(self.name,), loaded_bundle=mismatched)
        self.assertEqual(report["versions"][self.name]["verification"], "loaded_pin_mismatch")
        self.assertEqual(report["totals"]["qt"]["gaps"], 1)
        self.assertEqual(report["versions"][self.name]["reasons"], ["pin","loaded"])
        self.assertTrue(all(i["action"] == "keep" for i in report["items"].values()))

    def test_equal_payload_missing_receipts_do_not_imply_adoption(self):
        other = self.qt / ("1"*64)
        shutil.copytree(self.bundle, other)
        (other / "owner-build.json").unlink()
        report = inventory({"qt": self.qt})
        versions = report["versions"]
        self.assertEqual(versions[self.name]["verification"], "source_verified")
        self.assertEqual(versions[other.name]["verification"], "incomplete")
        self.assertEqual(versions[other.name]["reviewEvidence"], "payload_only_missing_build")
        self.assertEqual(versions[other.name]["manifestSha256"], RELEASE_PIN.manifest_sha256)
        self.assertEqual(versions[other.name]["matchingPayloads"], 2)
        self.assertEqual(report["totals"]["qt"]["review"], versions[other.name]["count"])
        self.assertTrue(all(i["action"] == "review" for i in report["items"].values() if i["bundle"] == other.name))
        (other / "work-panel.html").write_bytes(b"corrupt")
        broken = inventory({"qt": self.qt})["versions"][other.name]
        self.assertEqual(broken["reviewEvidence"], "invalid_payload")
        self.assertNotIn("matchingPayloads", broken)

    def test_absent_signature_retains_lineage_without_upgrading_trust(self):
        path = self.bundle / "owner-build.json"
        record = json.loads(path.read_bytes())
        for key in ("publicKey", "signature"):
            del record[key]
        path.write_text(json.dumps(record))
        report = inventory({"qt": self.qt}, candidate=None)
        entry = report["versions"][self.name]
        self.assertEqual(entry["reviewEvidence"], "payload_only_unsigned")
        self.assertEqual(entry["verification"], "invalid")
        self.assertEqual(entry["count"], report["totals"]["qt"]["review"])
        self.assertEqual(report["totals"]["qt"]["gaps"], 0)
        protected = inventory({"qt": self.qt}, rollback=(self.name,))
        self.assertGreater(protected["totals"]["qt"]["gaps"], 0)

    def test_valid_history_keeps_review_and_explicit_references(self):
        report = inventory({"qt": self.qt}, candidate=None)
        entry = report["versions"][self.name]
        self.assertEqual(entry["reviewEvidence"], "self_signed")
        self.assertEqual(entry["manifestSha256"], RELEASE_PIN.manifest_sha256)
        self.assertEqual(entry["count"], report["totals"]["qt"]["review"])
        linked = inventory({"qt": self.qt}, candidate=None, references=(self.name,), rollback=(self.name,))
        self.assertEqual(linked["versions"][self.name]["reasons"], ["rollback", "reference"])
        self.assertTrue(all(i["action"] == "keep" for i in linked["items"].values()))
