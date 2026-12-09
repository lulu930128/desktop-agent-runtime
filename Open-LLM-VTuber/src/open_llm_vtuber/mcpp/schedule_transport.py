"""Authenticated loopback consumer shared by chat context and Schedule stdio."""

import json, os, re
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(route, body=None, *, writing=False, timeout=65):
    url, token, instance = (os.environ.get("KURO_CORE_" + key, "") for key in ("URL", "TOKEN", "INSTANCE"))
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", url) or not token or not instance:
        return {"ok": False, "code": "core_unavailable"}
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def send(path, data):
        req = Request(
            url + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        with opener.open(req, timeout=timeout) as response:
            return json.load(response)

    dispatched = False
    try:
        status = send("/status", None)
        if status.get("instanceId") != instance or status.get("contract") != "kuro.core.api.v1":
            return {"ok": False, "code": "core_identity_mismatch"}
        dispatched = True
        result = send("/v1/schedule/" + route, body)
        value = result.get("calendar", {})
        if value.get("state") in ("draft", "queued", "retryable"):
            result.update(
                applied=False,
                notice={
                    "draft": "僅已保存草稿，未寫入 Google，連線後以 draftId 續送。",
                    "queued": "待送出，尚未寫入 Google。請查原收據，勿重複新增。",
                    "retryable": "Google 暫未套用，Core 將以原操作重試。請查原收據。",
                }[value["state"]],
            )
        if value.get("state") in ("failed", "unknown"):
            result.update(ok=False, code=value.get("reason", "unknown"))
            if value["state"] == "unknown":
                result["applied"] = "unknown"
        return result
    except HTTPError as exc:
        if exc.code in (400, 401, 403, 404, 409):
            return {
                "ok": False,
                "code": {
                    400: "invalid_arguments",
                    401: "core_unauthorized",
                    403: "denied",
                    404: "not_found",
                    409: "revision_conflict",
                }[exc.code],
            }
    except Exception:
        pass
    if writing and dispatched:
        return {
            "ok": False,
            "code": "result_unknown",
            "applied": "unknown",
            "operationId": body.get("operationId", body.get("idempotencyKey")),
        }
    return {"ok": False, "code": "core_unavailable"}
