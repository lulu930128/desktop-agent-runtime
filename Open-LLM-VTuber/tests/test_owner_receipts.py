import json
import unittest
from unittest.mock import Mock
from open_llm_vtuber.mcpp.tool_result import normalize_result


def result(data, owner="project-workspace", tool="read_file", error=False):
    response = Mock()
    response.model_dump.return_value = dict(structuredContent=data, isError=error, content=[])
    return normalize_result(response, server_id=owner, wire_name=tool)


class Receipts(unittest.TestCase):
    def test_unknown_write(self):
        r = result(
            dict(ok=False, code="OPERATION_OUTCOME_UNKNOWN", operation_id="op-1"), tool="patch_text_file"
        )
        self.assertEqual(r.status, "unknown")
        self.assertIn("op-1", r.model_text())
        self.assertTrue(r.may_have_executed)

    def test_denial(self):
        r = result(dict(ok=False, code="WRITE_POLICY_DENIED"), error=True)
        self.assertEqual(r.reason_code, "source_auth_denied")
        self.assertEqual(r.owner_code, "WRITE_POLICY_DENIED")

    def test_legacy(self):
        for owner, text in [
            ("kuro-web", "Fetch error: url is empty."),
            ("kuro-mail", json.dumps({"ok": False, "error_type": "mail_auth_status_failed"})),
        ]:
            self.assertTrue(result({"result": text}, owner).is_error)
        self.assertFalse(result({"ok": True, "count": 0}, "kuro-mail").is_error)

    def test_json_text_failure(self):
        response = Mock()
        for code in ("provider_unavailable", "invalid_arguments"):
            response.model_dump.return_value = {
                "isError": False,
                "content": [{"type": "text", "text": json.dumps({"ok": False, "code": code})}],
            }
            receipt = normalize_result(response, server_id="kuro-web")
            self.assertTrue(receipt.is_error)
            self.assertEqual(receipt.reason_code, code)

    def test_json_spelling_and_redaction(self):
        import base64, hashlib

        for text, denied in [(' { "example" : 1 } ', False), ('{"password":"private-fixture"}', True)]:
            raw = text.encode()
            args = dict(snapshotId="snap", offset=0)
            r = result(
                dict(
                    **args,
                    root="projects",
                    path="fixture",
                    fileId="id",
                    encoding="base64",
                    base64=base64.b64encode(raw).decode(),
                    returnedBytes=len(raw),
                    rangeSha256=hashlib.sha256(raw).hexdigest(),
                    eof=True,
                )
            )
            r.validate_text_window(args)
            self.assertEqual(r.is_error, denied)
            if denied:
                self.assertNotIn("private-fixture", r.model_text())
                self.assertNotIn("base64", r.model_text())
            else:
                self.assertEqual(json.loads(r.model_text())["text"], text)

    def test_file_metadata_is_content_and_redacted_ranges_resume(self):
        import base64, hashlib

        ranges = {}
        offset = 0
        parts = [
            '{ "metadata" : { "page": 2 } }\r\n',
            '{"metadata":{"password":"hidden',
            'tail"}}\r\n',
            "可讀尾段",
        ]
        for i, text in enumerate(parts):
            raw = text.encode()
            args = dict(snapshotId="snap", offset=offset)
            receipt = result(
                dict(
                    **args,
                    root="projects",
                    path="fixture",
                    fileId="id",
                    encoding="base64",
                    base64=base64.b64encode(raw).decode(),
                    returnedBytes=len(raw),
                    rangeSha256=hashlib.sha256(raw).hexdigest(),
                    eof=i == 3,
                )
            )
            receipt.validate_text_window(args, redactions=ranges)
            view = json.loads(receipt.model_text())
            self.assertEqual(json.loads(receipt.claude_content()[0]["text"]), view)
            if i in (1, 2):
                self.assertEqual(view["skipped"], [offset, offset + len(raw)])
                self.assertNotIn("hidden", str(view))
                self.assertNotIn("tail", str(view))
            else:
                self.assertEqual(view["text"], text)
            if i:
                self.assertFalse(view["complete"])
            offset += len(raw)
            if not view["eof"]:
                self.assertEqual(view["resume"]["offset"], offset)
                self.assertEqual(view["resume"]["snapshotId"], "snap")

    def test_text_window_utf8_and_crlf(self):
        import base64, hashlib

        raw = "尾段\r\nabc🙂辨識".encode()
        offset, consumed = 0, b""
        while offset < len(raw):
            chunk = raw[offset : offset + 6]
            args = dict(snapshotId="snap", offset=offset)
            r = result(
                dict(
                    **args,
                    root="projects",
                    path="fixture",
                    fileId="id",
                    encoding="base64",
                    base64=base64.b64encode(chunk).decode(),
                    returnedBytes=len(chunk),
                    rangeSha256=hashlib.sha256(chunk).hexdigest(),
                    eof=offset + len(chunk) == len(raw),
                )
            )
            r.validate_text_window(args)
            page = json.loads(r.model_text())
            consumed += page["text"].encode()
            self.assertGreater(len(consumed), offset)
            offset = len(consumed)
            if not page["eof"]:
                self.assertEqual(page["resume"]["offset"], offset)
        self.assertEqual(consumed, raw)

    def test_non_ascii_resume_uses_wire_bytes(self):
        path = "資料/" * 250
        receipt = result(
            dict(root="projects", path=path, snapshotId="snap", offset=0, text="a" * 9000, eof=True)
        )
        page = json.loads(receipt.model_text(limit=4096))
        self.assertEqual(page["resume"]["path"], path)
        self.assertGreater(page["resume"]["length"], 100)

    def test_view_never_skips_hidden_bytes(self):
        for size in (200000, 7 * 1024**2, 9 * 1024**2):
            r = result(
                dict(
                    snapshotId="snap",
                    fileId="id",
                    root="projects",
                    path="test",
                    offset=12,
                    text="a" * size,
                    nextOffset=size + 12,
                    eof=False,
                )
            )
            view = json.loads(r.model_text())
            self.assertEqual(view["resume"]["offset"], 12)
            self.assertEqual(view["resume"]["snapshotId"], "snap")
            self.assertNotIn("nextOffset", view)
            self.assertEqual(json.loads(r.claude_content()[0]["text"]), view)
