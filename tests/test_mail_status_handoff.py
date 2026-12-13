"""Producer writer tests using synthetic snapshots and disposable private dirs."""
import importlib.util
import errno
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from kuro_core.handoff import read_json_handoff
from g2_fixtures import work_writer

ROOT = Path(__file__).resolve().parents[1]
WRITER_FILE = ROOT / "Open-LLM-VTuber/local_mcp/mail_status_handoff.py"
spec = importlib.util.spec_from_file_location("synthetic_mail_status_writer", WRITER_FILE)
writer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(writer)


def snapshot():
    return {"updatedAt": "2026-10-08T10:00:01Z",
            "mail": {**dict.fromkeys(writer.COUNT_FIELDS.values(), 3),
                     "privacy": {"bodyFetched": True, "attachmentsFetched": False,
                                 "mailboxModified": False},
                     "account": "PRIVATE", "query": "PRIVATE", "messages": [
                         {"id": "PRIVATE", "subject": "PRIVATE", "sender": "PRIVATE",
                          "snippet": "PRIVATE", "body": "PRIVATE"}],
                     "rules": "PRIVATE", "preferences": "PRIVATE", "token": "PRIVATE"}}


class MailStatusWriterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.private = Path(self.temp.name) / "private" / "gmail"
        self.path = self.private / "mail_status.json"

    def write(self, attempt="2026-10-08T10:00:00Z", **kwargs):
        return writer.write_status(self.path, private_root=self.private, attempt_at=attempt, **kwargs)

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_success_exact_bounded_whitelist_and_actual_privacy(self):
        self.assertEqual(self.write(snapshot=snapshot()), "written")
        raw = self.path.read_bytes()
        self.assertLessEqual(len(raw), writer.MAX_BYTES)
        self.assertNotIn(b"PRIVATE", raw)
        result = self.read()
        self.assertEqual(set(result), {"schemaVersion", "source", "lastAttemptAt", "lastAttemptOk",
                                      "lastSuccessAt", "counts", "privacy", "errorType"})
        self.assertEqual(set(result["counts"]), set(writer.COUNT_FIELDS))
        self.assertEqual(result["lastSuccessAt"], "2026-10-08T10:00:01.000000Z")
        self.assertTrue(result["lastAttemptOk"])
        self.assertTrue(result["privacy"]["bodyFetched"])
        self.assertFalse(result["privacy"]["mailboxModified"])
        self.assertEqual(list(self.private.glob(".mail-status-*.tmp")), [])

    def test_failure_preserves_last_good_and_sanitizes_error(self):
        self.write(snapshot=snapshot())
        good = self.read()
        self.write("2026-10-08T10:05:00Z", error_type="PRIVATE RAW ERROR")
        result = self.read()
        self.assertFalse(result["lastAttemptOk"])
        self.assertEqual(result["errorType"], "provider_error")
        for key in ("counts", "lastSuccessAt", "privacy"):
            self.assertEqual(result[key], good[key])
        self.assertNotIn("PRIVATE", self.path.read_text(encoding="utf-8"))
        self.write("2026-10-08T10:10:00Z", snapshot=snapshot())
        self.assertEqual(self.read()["errorType"], "")

    def test_first_failure_does_not_invent_success_or_zero(self):
        self.write(error_type="auth_required")
        result = self.read()
        self.assertEqual(result["counts"], {})
        self.assertEqual(result["privacy"], {})
        self.assertEqual(result["lastSuccessAt"], "")
        self.assertEqual(result["errorType"], "auth_required")

    def test_failed_replace_preserves_good_file_and_removes_temp(self):
        self.write(snapshot=snapshot())
        previous = self.path.read_bytes()
        real_replace = os.replace
        seen = []

        def replace(source, target):
            self.assertEqual(Path(source).parent, self.path.parent)
            self.assertEqual(Path(target), self.path)
            self.assertEqual(self.path.read_bytes(), previous)
            json.loads(Path(source).read_text(encoding="utf-8"))
            seen.append(True)
            raise PermissionError("PRIVATE PATH")

        with patch.object(writer.os, "replace", side_effect=replace):
            with self.assertRaisesRegex(writer.MailStatusWriteError, "^mail_status_write_failed$"):
                self.write("2026-10-08T10:05:00Z")
        self.assertTrue(seen)
        self.assertIs(writer.os.replace, real_replace)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.private.glob(".mail-status-*.tmp")), [])

    def test_reader_never_observes_truncated_json(self):
        self.write(snapshot=snapshot())
        stop = threading.Event()
        errors = []
        reads = []

        def read_loop():
            while not stop.is_set():
                try:
                    payload = read_json_handoff(self.path, max_bytes=writer.MAX_BYTES)
                    self.assertIsInstance(payload, dict)
                    self.assertEqual(payload["schemaVersion"], 1)
                    self.assertEqual(payload["source"], "gmail_briefing")
                    self.assertEqual(set(payload["counts"]), set(writer.COUNT_FIELDS))
                    reads.append(True)
                except Exception as exc:
                    errors.append(type(exc).__name__)

        thread = threading.Thread(target=read_loop)
        thread.start()
        try:
            for second in range(2, 22):
                self.write(f"2026-10-08T10:01:{second:02d}Z", snapshot=snapshot())
        finally:
            stop.set()
            thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(reads)
        self.assertEqual(errors, [])

    def test_atomic_replace_retries_only_sharing_errors_then_commits(self):
        self.write(snapshot=snapshot())
        previous = self.path.read_bytes()
        pending = self.private/"synthetic.tmp"
        pending.write_bytes(b'{"synthetic":true}')
        real_replace = os.replace
        attempts = []
        errors = [PermissionError(errno.EACCES, "synthetic reader"),
                  OSError(errno.EBUSY, "synthetic busy")]

        def replace(source, target):
            self.assertEqual(Path(source).parent, Path(target).parent)
            self.assertEqual(self.path.read_bytes(), previous)
            attempts.append(True)
            if errors:
                raise errors.pop(0)
            real_replace(source, target)

        with patch.object(writer.os, "replace", side_effect=replace), \
                patch.object(writer.time, "monotonic", side_effect=[0, .1, .2]), \
                patch.object(writer.time, "sleep") as sleep:
            writer._atomic_replace(pending, self.path)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(self.path.read_bytes(), b'{"synthetic":true}')
        self.assertFalse(pending.exists())

    def test_atomic_replace_timeout_preserves_target_and_pending_file(self):
        self.write(snapshot=snapshot())
        previous = self.path.read_bytes()
        pending = self.private/"synthetic.tmp"
        pending.write_bytes(b"pending")
        error = PermissionError(errno.EACCES, "synthetic reader")
        with patch.object(writer.os, "replace", side_effect=error) as replace, \
                patch.object(writer.time, "monotonic", side_effect=[0, .1, .6]), \
                patch.object(writer.time, "sleep") as sleep:
            with self.assertRaises(PermissionError):
                writer._atomic_replace(pending, self.path)
        self.assertEqual(replace.call_count, 2)
        sleep.assert_called_once_with(.01)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(pending.read_bytes(), b"pending")

    def test_atomic_replace_nonretryable_error_fails_immediately(self):
        error = OSError(errno.ENOSPC, "synthetic disk full")
        with patch.object(writer.os, "replace", side_effect=error) as replace, \
                patch.object(writer.time, "sleep") as sleep:
            with self.assertRaises(OSError) as caught:
                writer._atomic_replace(self.private/"synthetic.tmp", self.path)
        self.assertIs(caught.exception, error)
        replace.assert_called_once()
        sleep.assert_not_called()

    def test_cross_process_ordering_old_attempt_cannot_replace_newer(self):
        # Different interpreter processes share only the file and OS lock.
        code = '''import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("writer", sys.argv[1])
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
print(w.write_status(Path(sys.argv[2]), private_root=Path(sys.argv[3]), attempt_at=sys.argv[4]))
'''
        self.write(snapshot=snapshot())
        children = []
        try:
            for minute in (4, 1, 5, 2, 3):
                children.append(subprocess.Popen(
                    [sys.executable, "-B", "-c", code, str(WRITER_FILE), str(self.path),
                     str(self.private), f"2026-10-08T10:{minute:02d}:00Z"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
            for child in children:
                stdout, stderr = child.communicate(timeout=10)
                self.assertEqual(child.returncode, 0, stderr.decode(errors="replace"))
                self.assertIn(stdout.strip(), (b"written", b"superseded"))
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
                    child.communicate(timeout=3)
        newest = self.path.read_bytes()
        self.assertEqual(self.read()["lastAttemptAt"], "2026-10-08T10:05:00.000000Z")
        self.assertEqual(self.write("2026-10-08T10:04:00Z", snapshot=snapshot()), "superseded")
        self.assertEqual(self.path.read_bytes(), newest)
        self.assertEqual(self.read()["counts"]["fetched"], 3)

    def test_lock_contention_has_bounded_timeout(self):
        self.private.mkdir(parents=True)
        lock = self.private / "mail_status.json.lock"
        with writer._commit_lock(lock):
            with self.assertRaisesRegex(writer.MailStatusWriteError, "mail_status_lock_timeout"):
                with writer._commit_lock(lock, timeout=0.05):
                    self.fail("Concurrent lock was acquired")

    def test_invalid_metrics_or_prior_file_fail_closed(self):
        for value in (True, -1, 1000001, "3", None):
            data = snapshot()
            data["mail"]["fetchedCount"] = value
            with self.assertRaises(writer.MailStatusWriteError):
                self.write(snapshot=data)
            self.assertFalse(self.path.exists())
        self.path.write_bytes(b"invalid")
        with self.assertRaises(writer.MailStatusWriteError):
            self.write()
        self.assertEqual(self.path.read_bytes(), b"invalid")

    def test_private_root_escape_is_rejected_without_write(self):
        outside = Path(self.temp.name) / "outside.json"
        with self.assertRaisesRegex(writer.MailStatusWriteError, "mail_status_write_failed"):
            writer.write_status(outside, private_root=self.private,
                                attempt_at="2026-10-08T10:00:00Z", snapshot=snapshot())
        self.assertFalse(outside.exists())


class MailUpdateHandoffTests(unittest.TestCase):
    """Exercise the production refresh function with no provider or private IO."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.private = Path(self.temp.name)/"private"/"gmail"
        self.path = self.private/"mail_status.json"
        env = patch.dict(os.environ, {"KURO_GMAIL_PRIVATE_DIR": str(self.private),
                                      "KURO_MAIL_STATUS_FILE": str(self.path)})
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location(
            "synthetic_mail_tools_server", ROOT/"Open-LLM-VTuber/local_mcp/mail_tools_server.py")
        self.server = importlib.util.module_from_spec(spec)
        modules = patch.dict(sys.modules, {spec.name: self.server, "mail_status_handoff": writer,
                                          "mail_work_handoff": work_writer})
        modules.start()
        self.addCleanup(modules.stop)
        spec.loader.exec_module(self.server)
        for name, kwargs in (
            ("_load_mail_preferences", {"return_value": dict(self.server.DEFAULT_MAIL_PREFERENCES)}),
            ("_build_daily_brief_payload", {"return_value": {"mail_snapshot": snapshot()}}),
        ):
            mock = patch.object(self.server, name, **kwargs)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)

    def test_interrupted_private_writes_keep_previous_files(self):
        mail = self.server
        token = self.private / "synthetic.json"
        session = mail.PENDING_SESSION_FILE
        with patch.object(mail, "_token_file", return_value=token):
            mail._save_token({"access_token": "first"})
            mail._write_json_file(session, {"state": "first"})
            before = {p: p.read_bytes() for p in (session, token)}
            with patch.object(os, "replace", side_effect=OSError("simulated interruption")):
                with self.assertRaises(OSError):
                    mail._save_token({"access_token": "second"})
                with self.assertRaises(OSError):
                    mail._write_json_file(session, {"state": "second"})
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            self.assertFalse(list(self.private.glob("*.tmp")))

    def test_late_refresh_does_not_overwrite_new_authorization(self):
        mail = self.server
        with patch.object(mail, "_token_file", return_value=self.private / "synthetic.json"):
            mail._save_token({"access_token": "initial", "refresh_token": "original"})
            old = mail._load_token()
            mail._save_token({"access_token": "replacement", "refresh_token": "new"})
            with patch.object(mail, "_token_request", return_value={"access_token": "late"}):
                with self.assertRaises(mail.MailAuthError):
                    mail._refresh_token(None, old)
            self.assertEqual(mail._load_token()["access_token"], "replacement")

    def test_local_grant_does_not_prove_live_access(self):
        mail = self.server
        with patch.object(mail, "_load_oauth_client", return_value=mail.OAuthClient(
                "id", "", "", "https://example.invalid", [], "PRIVATE PATH")), \
             patch.object(mail, "_load_token", return_value={"refresh_token": "PRIVATE GRANT"}), \
             patch.object(mail, "_gmail_profile", return_value={"emailAddress": "fixture"}) as profile:
            result = json.loads(mail.mail_auth_status())
            self.assertTrue(result["authenticated"])
            self.assertFalse(result["provider_verified"])
            self.assertNotIn("PRIVATE", json.dumps(result))
            profile.assert_not_called()
            self.assertTrue(json.loads(mail.mail_auth_status(True))["provider_verified"])
            profile.assert_called_once_with()

    def test_provider_failures_have_fixed_categories_and_do_not_reflect_payloads(self):
        from datetime import datetime, timezone
        from kuro_core import mail_adapter
        mail = self.server
        self.assertEqual(set(mail.ERROR_MESSAGES), set(writer.AUTH_FAILURES + writer.PROVIDER_FAILURES))
        self.assertEqual(mail_adapter.AUTH_FAILURES, writer.AUTH_FAILURES)
        self.assertEqual(mail_adapter.PROVIDER_FAILURES, writer.PROVIDER_FAILURES)
        cases = [
            (400, "invalid_grant", "refresh_token", "oauth_invalid_grant"),
            (400, "invalid_grant", "authorization_code", "oauth_request_rejected"),
            (400, "invalid_client", "refresh_token", "oauth_client_rejected"),
            (400, "PRIVATE", "refresh_token", "oauth_request_rejected"),
            (401, None, None, "mail_auth_required"),
            (403, {"errors": [{"reason": "insufficientPermissions"}]}, None, "oauth_scope_denied"),
            (403, {"errors": [{"reason": "rateLimitExceeded"}]}, None, "mail_rate_limited"),
            (403, {"errors": "PRIVATE"}, None, "mail_permission_denied"),
            (502, "invalid_grant", "refresh_token", "mail_service_unavailable"),
            (429, "PRIVATE", "refresh_token", "mail_rate_limited"),
            (502, None, None, "mail_service_unavailable"),
            (200, "PRIVATE", "refresh_token", "mail_response_invalid"),
        ]
        for status, problem, grant, code in cases:
            with self.subTest(status=status, code=code):
                response = mail.httpx.Response(status, json={"error": problem, "error_description": "PRIVATE"})
                with self.assertRaises(mail.MailProviderError) as error:
                    mail._provider_body(response, oauth_grant=grant)
                self.assertNotIn("PRIVATE", str(error.exception))
                self._build_daily_brief_payload.side_effect = error.exception
                payload = json.loads(mail.mail_refresh())
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error_code"], code)
                row = json.loads(self.path.read_bytes())
                self.assertEqual(row["errorCode"], code)
                auth = code in writer.AUTH_FAILURES
                self.assertEqual(row["errorType"], "auth_required" if auth else "provider_error")
                obs = mail_adapter.mail_status_observation(row, received_at=datetime.now(timezone.utc))
                self.assertEqual(obs.availability.value, "auth_required" if auth else "offline")
                self.assertIn(code, obs.limitations)
                self.assertNotIn("PRIVATE", json.dumps([payload, row, obs.semantic_payload()]))
        self._build_daily_brief_payload.side_effect = None
        self.assertTrue(json.loads(mail.mail_refresh())["ok"])
        self.assertNotIn("errorCode", json.loads(self.path.read_bytes()))

    def test_malformed_transport_and_late_unauthorized_read_do_not_replace_tokens(self):
        mail = self.server
        client = mail.OAuthClient("id", "PRIVATE", "", "https://example.invalid", [], "")
        with patch.object(mail, "_save_token") as save, patch.object(mail.httpx, "post") as post:
            for body in (b"PRIVATE", b"null", b"{}", b'{"access_token":""}'):
                post.return_value = mail.httpx.Response(200, content=body)
                with self.assertRaisesRegex(mail.MailProviderError, "mail_response_invalid"):
                    mail._refresh_token(client, {"refresh_token": "PRIVATE"})
            post.side_effect = mail.httpx.ConnectError("PRIVATE")
            with self.assertRaisesRegex(mail.MailProviderError, "mail_transport"):
                mail._refresh_token(client, {"refresh_token": "PRIVATE"})
            save.assert_not_called()
        with patch.object(mail, "_load_oauth_client", return_value=client), \
             patch.object(mail, "_access_token", return_value="old"), \
             patch.object(mail, "_load_token", return_value={"access_token": "new"}), \
             patch.object(mail, "_refresh_token") as refresh, patch.object(mail.httpx, "get") as get:
            get.return_value = mail.httpx.Response(401)
            with self.assertRaisesRegex(mail.MailProviderError, "oauth_state_changed"):
                mail._gmail_get("profile")
            refresh.assert_not_called()
            get.side_effect = mail.httpx.ReadTimeout("PRIVATE")
            result = json.loads(mail.mail_auth_status(True))
            self.assertEqual(result["error_code"], "mail_transport")
            self.assertNotIn("PRIVATE", json.dumps(result))

    def test_provider_failure_writes_bounded_auth_or_provider_error(self):
        for error_class, expected in ((self.server.MailAuthError, "auth_required"),
                                      (RuntimeError, "provider_error")):
            with self.subTest(error=expected):
                self._build_daily_brief_payload.side_effect = error_class("PRIVATE RAW EXCEPTION")
                result = json.loads(self.server.mail_refresh())
                self.assertFalse(result["ok"])
                self.assertEqual(result["handoff"], {"state": "written"})
                raw = self.path.read_text(encoding="utf-8")
                status = json.loads(raw)
                self.assertEqual(status["errorType"], expected)
                self.assertFalse(status["lastAttemptOk"])
                self.assertEqual(status["lastSuccessAt"], "")
                self.assertEqual(status["counts"], {})
                self.assertNotIn("PRIVATE", raw)

    def test_auth_failure_preserves_last_good_counts_and_success_time(self):
        self.assertTrue(json.loads(self.server.mail_refresh())["ok"])
        good = json.loads(self.path.read_text(encoding="utf-8"))
        self._build_daily_brief_payload.side_effect = self.server.MailAuthError("PRIVATE")
        self.server.mail_refresh()
        failed = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(failed["errorType"], "auth_required")
        for key in ("counts", "privacy", "lastSuccessAt"):
            self.assertEqual(failed[key], good[key])

    def test_provider_success_needs_no_electron_delivery(self):
        result = json.loads(self.server.mail_refresh())
        self.assertTrue(result["ok"])
        self.assertFalse(hasattr(self.server, "_post_briefing_snapshot"))
        self.assertEqual(result["handoff"], {"state": "written"})
        status = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(status["lastAttemptOk"])
        self.assertEqual(status["errorType"], "")

    def test_disabled_handoff_does_not_write_on_auth_failure(self):
        self._build_daily_brief_payload.side_effect = self.server.MailAuthError("PRIVATE")
        with patch.dict(os.environ, {"KURO_MAIL_STATUS_FILE": ""}):
            result = json.loads(self.server.mail_refresh())
        self.assertEqual(result["handoff"], {"state": "disabled"})
        self.assertFalse(self.private.exists())


if __name__ == "__main__":
    unittest.main()
