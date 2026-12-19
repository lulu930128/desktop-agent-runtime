import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from open_llm_vtuber.persona import resolve


class PackageTests(unittest.TestCase):
    def test_desktop_research_packages(self):
        for name in ("kuro", "yuki"):
            with self.subTest(name=name):
                persona = resolve(dict(persona_package_path=f"prompts/persona/{name}/manifest.yaml"))
                self.assertEqual(persona.persona_id, name)
                self.assertGreaterEqual(persona.revision, 2)
                self.assertNotRegex(persona.static_text + repr(persona.expressions) + repr(persona.examples),
                                    "魯魯|鲁鲁|ルル")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root / "manifest.yaml"
        self.manifest.write_text(
            """schema_version: 1
persona_id: fixture
revision: 1
research_status: baseline
reference: {work_title: work, character_name: name, origin: test}
components:
  core: core
  behavior: behavior
  expression: {zh-TW: zh, ja-JP: ja}
  examples: examples
""",
            encoding="utf-8-sig",
        )
        for name in ("core", "behavior", "zh", "ja", "examples"):
            (self.root / name).write_text(
                name if name != "examples" else "", encoding="utf-8"
            )

    def package(self):
        return resolve(
            dict(persona_package_path=str(self.manifest), persona_prompt="never")
        )

    def test_legacy(self):
        config = dict(persona_prompt="inline")
        self.assertEqual(resolve(config).static_text, "inline")
        config["persona_prompt_path"] = str(self.root / "core")
        self.assertEqual(resolve(config).static_text, "core")
        for text in ("", " \n", "\ufeff", "\ufeff \n"):
            (self.root / "core").write_text(text, encoding="utf-8")
            self.assertEqual(resolve(config).static_text, "inline")
        with self.assertRaises(ValueError):
            resolve(dict(config, persona_prompt=" "))
        with self.assertRaises(FileNotFoundError):
            resolve(dict(config, persona_prompt_path=str(self.root / "missing")))

    def test_package_versions(self):
        before = self.package()
        self.assertEqual(before.examples, ())
        self.assertEqual(before.expression("zh-Hant"), "zh")
        self.assertEqual(before.expression("en-US"), "")
        (self.root / "ja").write_text("new", encoding="utf-8")
        self.assertNotEqual(self.package().content_digest, before.content_digest)
        self.assertEqual(before.expression("ja-JP"), "ja")

    def test_invalid_manifest_and_examples_never_fall_back(self):
        original = self.manifest.read_text(encoding="utf-8-sig")
        for old, new in (
            ("version: 1", "version: 2"),
            ("zh-TW", "zh-Hant"),
            ("core: core", "core: absent"),
        ):
            self.manifest.write_text(original.replace(old, new), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.package()
        self.manifest.write_text(original, encoding="utf-8")
        line = '{"id":"a","scene":"general","locale":"zh-TW","source":"test","turns":[{"user":"u","assistant":"a"}]}\n'
        (self.root / "examples").write_text(line * 2, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.package()

    def test_shared_component_is_captured_once_per_resolution(self):
        self.manifest.write_text(
            self.manifest.read_text(encoding="utf-8-sig").replace(
                "behavior: behavior", "behavior: ./core"
            ),
            encoding="utf-8",
        )
        original = Path.read_bytes
        reads = []

        def changing(path):
            if path == self.root.resolve() / "core":
                reads.append(path)
                return b"OLD" if len(reads) == 1 else b"NEW"
            return original(path)

        with patch.object(Path, "read_bytes", changing):
            first = self.package()
            self.assertEqual(len(reads), 1)
            second = self.package()
            third = self.package()
        self.assertTrue(first.static_text.startswith("OLD\n\nOLD"))
        self.assertTrue(second.static_text.startswith("NEW\n\nNEW"))
        self.assertNotEqual(first.content_digest, second.content_digest)
        self.assertEqual(second, third)
