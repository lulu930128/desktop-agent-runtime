"""Google Calendar transport and independent installed-app authorization."""

import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import kuro_dpapi

SCOPES = {
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
}
API = "https://www.googleapis.com/calendar/v3"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"


class Failure(Exception):
    def __init__(self, code, status=0, reason=None):
        super().__init__(code)
        self.code, self.status = code, status
        self.reason, self.stage = reason, None
        self.retry_at = 0


# Only constant identifiers cross the callback, Core, Qt and CLI boundaries.
FORBIDDEN = {
    "rateLimitExceeded": "rate_limited",
    "userRateLimitExceeded": "rate_limited",
    "forbiddenForNonOrganizer": "not_organizer",
    "accessNotConfigured": "api_not_configured",
    "insufficientPermissions": "google_forbidden",
}
GUIDANCE = {
    "api_disabled": "Google 回報服務未啟用。請核對 OAuth 專案的 Calendar API，啟用後待設定生效再連線。",
    "api_not_configured": "請檢查 OAuth 專案狀態及 Calendar API 設定。此回應無法判定服務是否啟用。",
    "google_forbidden": "Google 拒絕請求。請核對帳戶權限、專案設定與管理員限制。",
    "rate_limited": "Google 暫時限制請求，請稍後再試。",
    "not_organizer": "請核對主辦人權限。",
    "authorization_expired": "授權失效，請重新連線。",
    "authorization_declined": "未完成同意，請回到 Kuro 檢查授權選項。",
    "authorization_cancelled": "這次連線已取消，請檢查 Kuro 目前狀態。",
    "authorization_timeout": "授權逾時，請重新連線。",
    "missing_scope": "缺少日曆權限，請重新連線並確認授權項目。",
    "offline_access_required": "缺少持續存取授權，請重新連線並確認同意。",
    "desktop_client_required": "請檢查桌面 OAuth 用戶端設定。",
    "primary_calendar_missing": "找不到可用的主要日曆，請核對 Google 帳戶。",
    "calendar_access_lost": "請核對日曆存取權。",
    "transport_or_response_unknown": "無法確認 Google 回應，請檢查網路後再試。",
    "google_http_error": "Google 請求失敗，請依階段與 HTTP 狀態檢查設定。",
    "pagination_cycle": "Google 日曆清單分頁異常，請稍後再試。",
    "authorization_failed": "請依失敗階段檢查連線或本機儲存權限。",
}


def provider_error(status, code, raw):
    try:
        error = json.loads(raw).get("error")
    except (ValueError, AttributeError, RecursionError):
        error = None
    if status == 400 and error == "invalid_grant":
        return Failure("authorization_expired", status, "invalid_grant")
    if status in (400, 401) and error == "invalid_client":
        return Failure("desktop_client_required", status, "invalid_client")
    if status != 403 or not isinstance(error, dict):
        return Failure(code, status)
    details = error.get("details")
    for entry in details if isinstance(details, list) else ():
        if (
            isinstance(entry, dict)
            and entry.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo"
            and entry.get("domain") == "googleapis.com"
            and entry.get("reason") == "SERVICE_DISABLED"
        ):
            return Failure("api_disabled", status, "SERVICE_DISABLED")
    errors = error.get("errors")
    if isinstance(errors, list):
        for reason, mapped in FORBIDDEN.items():
            if any(isinstance(e, dict) and e.get("reason") == reason for e in errors):
                return Failure(mapped, status, reason)
    return Failure(code, status)


@contextmanager
def authorization_stage(stage):
    try:
        yield
    except Failure as exc:
        exc.stage = exc.stage or stage
        raise
    except Exception:
        failure = Failure("authorization_failed")
        failure.stage = stage
        raise failure from None


def diagnostic(exc):
    code = exc.code if exc.code in GUIDANCE else "authorization_failed"
    stages = (
        "token_exchange",
        "token_refresh",
        "calendar_setup",
        "calendar_list",
        "calendar_selection",
        "credential_store",
        "state_store",
    )
    stage = exc.stage if exc.stage in stages else "consent"
    reasons = (*FORBIDDEN, "SERVICE_DISABLED", "invalid_grant", "invalid_client", "client_changed")
    reason = exc.reason if exc.reason in reasons else None
    status = exc.status if isinstance(exc.status, int) and 100 <= exc.status <= 599 else None
    parts = [stage, code]
    if status:
        parts.append(f"HTTP {status}")
    if reason:
        parts.append(reason)
    summary = "這次連線失敗。" + GUIDANCE[code] + " (" + " / ".join(parts) + ")"
    return dict(code=code, stage=stage, httpStatus=status, reason=reason, summary=summary)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, method="GET", data=None, headers=None):
    try:
        req = Request(url, data=data, headers=headers or {}, method=method)
        with build_opener(NoRedirect()).open(req, timeout=12) as response:
            raw = response.read()
            result = json.loads(raw) if raw else {}
            if not isinstance(result, dict):
                raise ValueError()
            return result
    except HTTPError as exc:
        with exc:
            raw = exc.read(8192)
        code = {
            401: "authorization_expired",
            403: "google_forbidden",
            404: "not_found",
            409: "duplicate",
            410: "gone",
            412: "etag_conflict",
            429: "rate_limited",
        }.get(exc.code, "google_http_error")
        failure = provider_error(exc.code, code, raw)
        delay = exc.headers.get("Retry-After", "")
        if delay:
            from email.utils import parsedate_to_datetime

            try:
                failure.retry_at = (
                    time.time() + int(delay) if delay.isdigit() else parsedate_to_datetime(delay).timestamp()
                )
            except (TypeError, ValueError, OverflowError):
                pass
        raise failure from None
    except Exception:
        raise Failure("transport_or_response_unknown") from None


class Authorization:
    def __init__(self, folder):
        self.folder = folder
        self.file = folder / "calendar.dpapi"
        self.client = folder / "client.json"
        self.lock = threading.RLock()
        self.pending = None
        self.failure = None
        self.closed = False

    @staticmethod
    def _binding(client):
        return hashlib.sha256(client["client_id"].encode()).hexdigest()

    def _select(self, binding=None):
        # Unbound legacy grants use exactly the previous configured path. Never
        # try a refresh against multiple clients to discover which one works.
        paths = [self.client]
        fallback = os.environ.get("KURO_CALENDAR_DESKTOP_CLIENT")
        if fallback:
            paths.append(Path(fallback))
        for path in paths:
            if not path.exists():
                continue
            try:
                client = self._read_client(path)
            except Failure:
                if not binding:
                    raise
                continue
            if not binding or self._binding(client) == binding:
                return client, "calendar" if path == self.client else "mail_desktop_client"
        raise Failure("desktop_client_required", reason="client_changed" if binding else None)

    def configuration(self):
        try:
            binding = self.load().get("clientBinding")
        except Failure:
            binding = None
        try:
            _, source = self._select(binding)
        except Failure:
            return dict(clientConfigured=False, clientSource="none")
        return dict(clientConfigured=True, clientSource=source)

    @staticmethod
    def _read_client(path):
        try:
            c = json.loads(path.read_text(encoding="utf-8-sig"))["installed"]
            if not isinstance(c.get("client_id"), str) or not c["client_id"].strip():
                raise ValueError()
            return {k: c[k] for k in ("client_id", "client_secret") if c.get(k)}
        except Exception:
            raise Failure("desktop_client_required") from None

    def load(self):
        if not self.file.exists():
            raise Failure("unconnected")
        try:
            token = json.loads(kuro_dpapi.unprotect(self.file.read_bytes()))
            if not isinstance(token, dict):
                raise ValueError()
            return token
        except Exception:
            raise Failure("credential_unavailable") from None

    def exchange(self, fields, previous=None, *, client=None):
        previous = previous or {}
        if client is None:
            client, _ = self._select(previous.get("clientBinding"))
        result = request(
            TOKEN,
            "POST",
            urlencode({**client, **fields}).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        scopes = result.get("scope", previous.get("scope", ""))
        if not SCOPES.issubset(scopes.split()):
            raise Failure("missing_scope")
        token = dict(
            clientBinding=self._binding(client),
            access=result.get("access_token"),
            refresh=result.get("refresh_token") or previous.get("refresh"),
            scope=scopes,
            expires=time.time() + int(result.get("expires_in", 0)),
        )
        if not token["access"] or not token["refresh"]:
            raise Failure("offline_access_required")
        if previous.get("account"):
            token["account"] = previous["account"]
        return token

    def save(self, token):
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".new")
        tmp.write_bytes(kuro_dpapi.protect(json.dumps(token).encode(), "Kuro Calendar OAuth"))
        os.replace(tmp, self.file)

    def access(self, refresh=False):
        with self.lock:
            t = self.load()
            if refresh or t["expires"] <= time.time() + 60:
                if not t.get("refresh"):
                    raise Failure("offline_access_required")
                with authorization_stage("token_refresh"):
                    t = self.exchange(dict(grant_type="refresh_token", refresh_token=t["refresh"]), t)
                self.save(t)
            return t["access"]

    def disconnect(self):
        with self.lock:
            self.pending = None
            self.file.unlink(missing_ok=True)
            self.failure = None

    def start(self, accepted, opener=None):
        with self.lock:
            if self.closed or self.pending:
                raise Failure("authorization_busy")
            client, _ = self._select()
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            )
            owner = self
            claimed = threading.Lock()

            class Callback(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    parsed = urlsplit(self.path)
                    q = parse_qs(parsed.query)
                    if (
                        self.headers.get("Host") != host
                        or parsed.path != "/callback"
                        or q.get("state") != [state]
                        or owner.pending != state
                        or not claimed.acquire(blocking=False)
                    ):
                        self.send_error(400, "Invalid callback")
                        return
                    failure = None
                    try:
                        if len(q.get("code", [])) != 1 or "error" in q:
                            raise Failure("authorization_declined")
                        with authorization_stage("token_exchange"):
                            token = owner.exchange(
                                dict(
                                    grant_type="authorization_code",
                                    code=q["code"][0],
                                    redirect_uri=redirect,
                                    code_verifier=verifier,
                                ),
                                client=client,
                            )
                        with authorization_stage("calendar_setup"):
                            accepted(state, token)
                    except Failure as exc:
                        failure = diagnostic(exc)
                    with owner.lock:
                        if owner.pending == state:
                            owner.failure, owner.pending = failure, None
                        else:
                            failure = diagnostic(Failure("authorization_cancelled"))
                    self.send_response(400 if failure else 200)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(
                        (
                            failure["summary"] + "\n請返回 Kuro 查看連線狀態。"
                            if failure
                            else "Connected. Return to Kuro."
                        ).encode("utf-8")
                    )

            server = ThreadingHTTPServer(("127.0.0.1", 0), Callback)
            server.timeout = 0.5
            host = "127.0.0.1:" + str(server.server_port)
            redirect = "http://" + host + "/callback"
            url = (
                AUTH
                + "?"
                + urlencode(
                    dict(
                        client_id=client["client_id"],
                        redirect_uri=redirect,
                        response_type="code",
                        scope=" ".join(sorted(SCOPES)),
                        access_type="offline",
                        prompt="consent",
                        state=state,
                        code_challenge=challenge,
                        code_challenge_method="S256",
                    )
                )
            )
            self.pending, self.failure = state, None

            def listen():
                deadline = time.monotonic() + 600
                with server:
                    while not self.closed and self.pending == state and time.monotonic() < deadline:
                        server.handle_request()
                with self.lock:
                    # The deadline bounds waiting for consent. A claimed callback
                    # owns its result, including any in-flight credential save.
                    if self.pending == state and not claimed.locked():
                        self.pending, self.failure = None, diagnostic(Failure("authorization_timeout"))

            threading.Thread(target=listen, daemon=True, name="calendar-loopback").start()
            try:
                if not (opener or webbrowser.open)(url):
                    raise RuntimeError()
            except Exception:
                self.pending = None
                raise Failure("browser_unavailable") from None


def segment(value):
    return quote(value, safe="")


class Google:
    def __init__(self, auth):
        self.auth = auth

    def call(self, path, params=None, method="GET", body=None, etag=None, access=None):
        url = API + path + ("?" + urlencode(params) if params else "")
        headers = {"Content-Type": "application/json"}
        if etag:
            headers["If-Match"] = etag
        for refresh in (False, True):
            headers["Authorization"] = "Bearer " + (access or self.auth.access(refresh))
            try:
                return request(url, method, json.dumps(body).encode() if body is not None else None, headers)
            except Failure as exc:
                if exc.status != 401 or refresh or access:
                    raise

    def pages(self, path, params, access=None):
        query, seen = dict(params), set()
        while True:
            page = self.call(path, query, access=access)
            yield page
            token = page.get("nextPageToken")
            if not token:
                return
            if token in seen:
                raise Failure("pagination_cycle")
            seen.add(token)
            query["pageToken"] = token

    def calendars(self, access=None):
        return [
            dict(
                id=c["id"],
                name=c.get("summaryOverride") or c.get("summary", c["id"]),
                role=c["accessRole"],
                primary=bool(c.get("primary")),
                timezone=c.get("timeZone", "UTC"),
            )
            for page in self.pages("/users/me/calendarList", {"showHidden": "true"}, access)
            for c in page.get("items", [])
            if c.get("accessRole") in ("owner", "writer", "reader")
        ]

    @staticmethod
    def events(calendar):
        return "/calendars/" + segment(calendar) + "/events"

    def get(self, calendar, event):
        return self.call(self.events(calendar) + "/" + segment(event))

    def write(self, calendar, event, action, body, etag):
        path = self.events(calendar)
        if action != "create":
            path += "/" + segment(event)
        if action == "cancel":
            return self.call(path, method="DELETE", etag=etag)
        if "colorId" in body and "eventLabelId" in body:
            raise Failure("ambiguous_color")
        return self.call(
            path,
            {
                "eventLabelVersion": 0 if "colorId" in body else 1,
                "supportsAttachments": "true",
                "conferenceDataVersion": 1,
            },
            "POST" if action == "create" else "PATCH",
            body,
            etag,
        )
