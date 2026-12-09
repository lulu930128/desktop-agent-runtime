"""Canonical MCP result and bounded consumer views."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import codecs
import hashlib
import json
import re
from typing import Any

from .privacy import project, safe_text, file_text_is_public

MAX_RESULT_BYTES = 8 * 1024 * 1024


@dataclass
class ToolResult:
    execution_id: str = ""
    canonical_tool_id: str = ""
    server_id: str = ""
    wire_name: str = ""
    status: str = "succeeded"
    is_error: bool = False
    protocol_error: str | None = None
    content_items: list[dict[str, Any]] = field(default_factory=list)
    structured_content: dict | None = None
    private_metadata: dict = field(default_factory=dict)
    text_window: bool = False
    skipped: tuple[int, int] | None = None
    incomplete_file: bool = False
    owner_code: str = ""
    reason_code: str = ""
    started_at: str = ""
    completed_at: str = ""
    duration_seconds: float = 0.0
    result_received: bool = True
    may_have_executed: bool = True
    policy_digest: str = ""
    schema_validation: str = "sdk"

    @property
    def text_blocks(self):
        return [item.get("text", "") for item in self.content_items if item.get("type") == "text"]

    @property
    def resource_links(self):
        return [item for item in self.content_items if item.get("type") == "resource_link"]

    def validate_text_window(self, args, *, secrets=(), redactions=None):
        """Verify the exact byte window before exposing a UTF-8 continuation."""
        if self.is_error:
            return
        data = self.structured_content or {}
        try:
            raw = base64.b64decode(data["base64"], validate=True)
            if (data["snapshotId"] != args["snapshotId"] or data["offset"] != args["offset"]
                    or ("root" in args and args["root"] != data.get("root"))
                    or ("path" in args and args["path"].replace("\\", "/") != data.get("path"))
                    or len(raw) > args.get("length", len(raw))
                    or len(raw) != data["returnedBytes"]
                    or hashlib.sha256(raw).hexdigest() != data["rangeSha256"]
                    or (not raw and not data["eof"])):
                raise ValueError("invalid range")
            text, length = codecs.utf_8_decode(raw, "strict", data["eof"])
            if not length and raw:
                raise ValueError("no complete character")
            key = (data.get("root"), data.get("path"), data["snapshotId"])
            gaps = redactions.get(key, {}) if redactions is not None else {}
            start = data["offset"]
            self.incomplete_file = bool(gaps)
            # Never expose the continuation of a sensitive line. Resume at
            # the first complete line boundary, even across several windows.
            continuation = any(lo < start < hi or (start == hi and unfinished)
                               for (lo, hi), unfinished in gaps.items())
            if continuation or not file_text_is_public(text, secrets=secrets):
                if continuation and "\n" in text:
                    text = text[:text.index("\n")+1]
                    length = len(text.encode())
                self.skipped = (start, start + length)
                self.incomplete_file = True
                if redactions is not None:
                    redactions.setdefault(key, {})[self.skipped] = not text.endswith("\n")
                self.status, self.is_error, self.reason_code = "failed", True, "text_view_redacted"
                return
            self.text_window = True
        except (KeyError, TypeError, ValueError):
            self.status, self.is_error, self.reason_code = "failed", True, "invalid_text_window"

    def _text_page(self, limit, secrets):
        data = self.structured_content
        raw = base64.b64decode(data["base64"], validate=True)
        text, _ = codecs.utf_8_decode(raw, "strict", data["eof"])
        identity = {k:data[k] for k in ("root","path","snapshotId","fileId","size","offset","sha256") if k in data}
        # Count original bytes, including both halves of CRLF. Re-read any
        # incomplete character or suffix that did not fit the serialized view.
        def render(count):
            part = text[:count]
            length = len(part.encode())
            offset = data["offset"] + length
            eof = data["eof"] and length == len(raw)
            page = dict(identity, text=part, encoding="utf-8", returnedBytes=length,
                        nextOffset=None if eof else offset, eof=eof)
            if self.incomplete_file:
                page.update(complete=False, instruction="Earlier bytes were omitted. EOF is not full-file verification.")
            if not eof:
                page["resume"] = dict(root=data["root"], path=data["path"], snapshotId=data["snapshotId"],
                                      format="text", delivery="inline", offset=offset, length=len(raw))
            return json.dumps(page, ensure_ascii=False)
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if len(render(mid).encode()) <= limit:
                low = mid
            else:
                high = mid - 1
        if (not low and raw) or not file_text_is_public(text, secrets=secrets):
            return '{"error":"text_view_unavailable","eof":false}'
        return render(low)

    def workspace_view(self, limit, secrets):
        data = self.structured_content
        if self.skipped:
            start, end = self.skipped
            eof = bool(data["eof"] and end == start + data["returnedBytes"])
            page = dict(error="text_view_redacted", snapshotId=data["snapshotId"], skipped=self.skipped,
                        nextOffset=None if eof else end, eof=eof, complete=False,
                        instruction="Skipped [start,end) bytes. Continue with resume if present. Report partial coverage.")
            if not eof:
                page["resume"] = dict(root=data["root"], path=data["path"], snapshotId=data["snapshotId"],
                                      format="text", delivery="inline", offset=end, length=data["returnedBytes"])
            return json.dumps(project(page, secrets=secrets), ensure_ascii=False)
        if self.reason_code in ("invalid_text_window", "text_view_redacted"):
            return json.dumps({"error":self.reason_code, "eof":False})
        if (self.server_id != "project-workspace" or self.wire_name != "read_file"
                or self.is_error or not isinstance(data, dict) or not data.get("snapshotId")):
            return None
        if self.text_window:
            return self._text_page(limit, secrets)
        # Text windows normalize CRLF and can end inside a line. Never derive
        # a raw byte offset from rendered characters or skip an unseen suffix.
        view = project(data, secrets=secrets)
        has_text = isinstance(data.get("text"), str)
        public = not has_text or file_text_is_public(data["text"], secrets=secrets)
        if has_text and public:
            view["text"] = data["text"]
        if data.get("encoding") == "base64":
            view = {k:view[k] for k in ("root","path","fileId","snapshotId","size","sha256","offset",
                    "nextOffset","eof","encoding","base64","returnedBytes","rangeSha256") if k in view}
        encoded = json.dumps(view, ensure_ascii=False)
        if public and len(encoded.encode()) <= limit and not data.get("partialLine"):
            return encoded
        resume = {k: view[k] for k in ("root", "path", "snapshotId", "offset") if k in view}
        resume.update(format="binary" if data.get("encoding") == "base64" else "text", delivery="inline", length=max(1, (limit-len(json.dumps(resume, ensure_ascii=False).encode("utf-8"))-1024)*3//4))
        return json.dumps({"fileId": view.get("fileId"), "size": view.get("size"),
                           "sha256": view.get("sha256"), "eof": False, "resume": resume,
                           "instruction": "Page not consumed. Call read_file with resume exactly. Text pages preserve original byte offsets. "
                                          "Only advance after consuming the entire returned range."})

    def model_text(self, *, limit=128*1024, secrets=()) -> str:
        page = self.workspace_view(limit, secrets)
        if page is not None:
            return page
        blocks = []
        for item in self.content_items:
            if item.get("type") == "text":
                blocks.append(safe_text(item.get("text", ""), secrets=secrets, limit=MAX_RESULT_BYTES))
            elif item.get("type") in {"resource", "resource_link"}:
                view = project(item, secrets=secrets)
                if isinstance(view.get("resource"), dict) and "blob" in view["resource"]:
                    view["resource"]["blob"] = "[binary resource omitted; URI retained]"
                blocks.append(json.dumps(view, ensure_ascii=False))
            else:
                blocks.append(f"[MCP {item.get('type', 'unknown')} content; media not rendered in text mode]")
        if self.structured_content is not None:
            structured = json.dumps(project(self.structured_content, secrets=secrets), ensure_ascii=False)
            if not any(_same_json(block, self.structured_content) for block in self.text_blocks):
                blocks.append(structured)
        if self.status != "succeeded":
            blocks.insert(0, f"Tool execution {self.status}: {self.reason_code or 'tool_error'}.")
        text = safe_text('\n'.join(blocks), secrets=secrets, limit=MAX_RESULT_BYTES)
        if len(text.encode()) > limit:
            # Preserve source-supplied limitations before truncating long prose.
            limits = evidence_limits([self.structured_content, *self.text_blocks], secrets=secrets)
            if limits:
                text = "Source limitations: " + json.dumps(limits, ensure_ascii=False) + "\n" + text
        return safe_text(text, limit=limit, secrets=secrets)

    def status_text(self) -> str:
        return f"Tool execution {self.status}. {self.reason_code}".strip()

    def claude_content(self, *, limit=128*1024, secrets=()) -> list[dict]:
        text = self.model_text(limit=limit, secrets=secrets)
        if (self.server_id == "project-workspace" and self.wire_name == "read_file") or "[truncated; evidence incomplete]" in text:
            return [{"type": "text", "text": text}]
        blocks = []
        if self.status != "succeeded":
            blocks.append({"type": "text", "text": self.status_text()})
        for item in project(self.content_items, secrets=secrets):
            if item.get("type") == "image" and item.get("data") and item.get("mimeType") in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": item["mimeType"], "data": item["data"]}})
            else:
                part = ToolResult(content_items=[item]).model_text(limit=limit, secrets=secrets)
                if part:
                    blocks.append({"type": "text", "text": part})
        if self.structured_content is not None and not any(_same_json(block, self.structured_content) for block in self.text_blocks):
            blocks.append({"type": "text", "text": safe_text(json.dumps(project(self.structured_content, secrets=secrets), ensure_ascii=False), limit=limit)})
        return blocks


def normalize_result(response, **identity) -> ToolResult:
    raw = response.model_dump(mode="json", by_alias=True, exclude_none=True)
    size = len(json.dumps(raw, ensure_ascii=False).encode())
    structured = raw.get("structuredContent")
    owner = identity.get("server_id")
    if size > MAX_RESULT_BYTES and not (owner == "project-workspace" and identity.get("wire_name") == "read_file"
                                        and isinstance(structured, dict) and structured.get("snapshotId")):
        return ToolResult(**identity, status="failed", is_error=True, reason_code="result_too_large")
    data = structured if isinstance(structured, dict) else {}
    text = data.get("result") or next((x.get("text") for x in raw.get("content", []) if x.get("type") == "text"), "")
    if isinstance(text, str) and owner in ("kuro-mail", "project-workspace", "kuro-web", "kuro-schedule") and "ok" not in data:
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and "ok" in parsed:
                data = parsed
                raw["structuredContent"] = parsed
        except (ValueError, RecursionError):
            pass
    if owner == "kuro-web" and isinstance(data.get("result"), str) and "ok" in data:
        raw["content"] = [{"type":"text", "text":data["result"]}]
    error = data.get("error")
    details = error if isinstance(error, dict) else {}
    code = details.get("code") or data.get("code") or data.get("error_type") or error
    code = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", code) else ""
    is_error = bool(raw.get("isError") or data.get("ok") is False or data.get("applied") == "unknown")
    if owner == "kuro-web" and isinstance(text, str) and "ok" not in data:
        if text.startswith(("Search error:", "Advanced search error:", "Fetch error:", "Research partial:",
                            "Search returned no usable results", "Advanced search returned no usable results")):
            is_error = True
            code = "invalid_arguments" if "is empty." in text else "web_source_failed"
    unknown = code == "OPERATION_OUTCOME_UNKNOWN" or data.get("applied") == "unknown"
    is_error |= unknown
    reason = "tool_error" if is_error else ""
    if unknown:
        reason = "result_unknown"
    elif is_error and (code in {"WRITE_POLICY_DENIED", "WRITE_DISABLED", "PATH_DENIED", "SYMLINK_DENIED",
                                "AUTH_REQUIRED", "auth_required", "FORBIDDEN"} or details.get("status") in (401, 403)):
        reason = "source_auth_denied"
    elif is_error and (code in ("TIMEOUT", "REQUEST_TIMEOUT") or details.get("status") == 504):
        reason, unknown = "timeout", True
    elif is_error and owner in ("kuro-web", "kuro-mail", "kuro-schedule") and code:
        reason = code
    return ToolResult(**identity, status="unknown" if unknown else "failed" if is_error else "succeeded", is_error=is_error,
                      content_items=raw.get("content", []), structured_content=raw.get("structuredContent"),
                      private_metadata=raw.get("_meta", {}), owner_code=code if is_error else "", reason_code=reason)


def failure_notice(event):
    """A display receipt independent of what the model says about permission."""
    if event.get("status") not in ("blocked", "error") or event.get("stage") == "provider":
        return ""
    code = event.get("reason_code", "")
    if code == "confirmation_unavailable":
        label = "目前對話後端未採用此 Qt 啟動器的核准連線，操作未送出。請用原啟動器連回，或在其他工作階段結束後由同一啟動器啟動後端，再提出操作"
    elif code == "confirmation_context_changed":
        label = "核准後工作階段、政策或工具已變更，操作未送出。請在目前對話重新確認"
    elif code == "confirmation_cancelled":
        label = "已取消，未送出工具操作"
    elif event.get("outcome") == "result_unknown":
        label = "操作結果未確認，請用原操作識別查回執，勿重送"
    elif event.get("result_received") and code == "source_auth_denied":
        label = "服務已收到請求並拒絕授權"
    elif event.get("result_received"):
        label = "服務已回覆，操作未成功"
    elif event.get("may_have_executed") is False:
        label = "未送出工具操作"
    elif event.get("may_have_executed"):
        label = "可能已送出，尚未收到服務回執"
    else:
        return ""
    return f"{label}（{event.get('owner_code') or code}）。"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _same_json(text, value):
    try:
        return json.loads(text) == value
    except (ValueError, TypeError):
        return False


def evidence_limits(values, *, secrets=()) -> list:
    """A bounded projection of source fields, without inferring domain truth."""
    found = []
    keys = {"status", "freshness", "data_freshness", "missing", "warnings", "limitations", "provider_failure", "error", "reason_code"}
    def walk(value, depth=0):
        if depth > 12 or len(found) >= 24:
            return
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, TypeError, RecursionError):
                return
        if isinstance(value, dict):
            for key, child in value.items():
                if len(found) >= 24:
                    break
                if key in keys:
                    found.append({key: safe_text(json.dumps(project(child, secrets=secrets), ensure_ascii=False), limit=256)})
                else:
                    walk(child, depth+1)
        elif isinstance(value, list):
            for child in value[:128]:
                walk(child, depth+1)
    walk(values)
    return found
