"""Real owner bundle rebuild, without writing to the desktop asset directory."""
import importlib.util
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from kuro_launcher.qt_web_release import RELEASE_PIN, VerifiedOwnerBundle

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "devtools/original-git-web-host-20261010/build_owner_bundle.py"


class ReleasePublication(TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("release_probe", BUILDER)
        self.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tool)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.assets = Path(folder.name).resolve() / "assets"
        self.tool.ASSETS = self.assets

    def test_interrupted_publish_allows_clean_rebuild_using_source_pin(self):
        def abort(path, _lineage):
            (path / "unfinished").write_bytes(b"not ready")
            raise RuntimeError("interrupted")

        target = self.assets / RELEASE_PIN.fingerprint
        with patch.object(self.tool, "_compile", side_effect=abort), self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.tool.build(release=True)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.assets.iterdir()), [])
        run_process = self.tool.subprocess.run
        built = []

        def inspect(command, **kwargs):
            if command[0] == "node" and "build" in command:
                built.append(kwargs.get("env", {}).get("KURO_BUILD_EMPTY"))
            return run_process(command, **kwargs)

        with (
            patch("cryptography.hazmat.primitives.asymmetric.ed25519.Ed25519PrivateKey.generate",
                  side_effect=AssertionError("Must not mint a new release signature")),
            patch.dict(os.environ, {"KURO_BUILD_EMPTY": ""}),
            patch.object(self.tool.subprocess, "run", side_effect=inspect),
        ):
            report = self.tool.build(release=True)
        self.assertEqual(built, [""])
        self.assertTrue(report["releaseVerified"])
        self.assertEqual(report["signature"], RELEASE_PIN.signature)
        self.assertEqual(report["manifestSha256"], RELEASE_PIN.manifest_sha256)
        self.assertEqual(report["assets"], len(VerifiedOwnerBundle.load(target, RELEASE_PIN).assets))
        # Existing user output is immutable, even if it is no longer valid.
        stale = target / "candidate-manifest.json"
        stale.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "manifest hash mismatch"):
            self.tool.build(release=True)
        self.assertEqual(stale.read_bytes(), b"tampered")

    def test_lineage_keeps_explicit_empty_environment_across_subprocesses(self):
        original = self.tool.subprocess.check_output
        seen = []

        def inspect(command, **kwargs):
            if command[0] == "git":
                seen.append(kwargs.get("env", {}).get("KURO_BUILD_EMPTY"))
            return original(command, **kwargs)

        with patch.dict(os.environ, {"KURO_BUILD_EMPTY": ""}):
            # Reproduce tests which replace and restore the process environment.
            with patch.dict(os.environ, {"KURO_CHANGE": "1"}):
                pass
            with patch.object(self.tool.subprocess, "check_output", side_effect=inspect):
                self.tool.lineage()
        self.assertTrue(seen)
        self.assertEqual(seen, [""] * len(self.tool.ORIGINALS))

    def test_drift_and_missing_bundle_do_not_publish(self):
        with patch.object(self.tool, "lineage", return_value={"revision":"changed"}):
            with self.assertRaisesRegex(ValueError, "release pin"):
                self.tool.build(release=True)
        with self.assertRaises(FileNotFoundError):
            self.tool.build(release=True, verify_only=True)
        self.assertFalse(self.assets.exists())
