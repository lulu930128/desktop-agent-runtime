"""Short-lived, actor-owned uploads on the workspace event loop."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import io
import re
import secrets
import time
from uuid import UUID
import wave

from kuro_launcher.qt_web_protocol import Rejected, attachments
from .records import WorkError, expect

CHUNK = 196608
FILE = 4 * 1024 * 1024
TOTAL = 2 * FILE
TTL = 900
KINDS = {"image/png": "image", "image/jpeg": "image", "image/webp": "image",
         "application/pdf": "binary", "text/plain": "text", "audio/wav": "audio", "audio/x-wav": "audio"}


@dataclass(repr=False)
class Upload:
    actor: str
    name: str
    mime: str
    size: int
    purpose: str
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    data: bytearray = field(default_factory=bytearray)
    state: str = "uploading"
    text: str = ""
    error: str = ""
    task: asyncio.Task | None = None
    timer: asyncio.TimerHandle | None = None
    expires: int = field(default_factory=lambda: int((time.time() + TTL) * 1000))

    def status(self, read=False):
        # Writes are durable replay receipts. Only reads may expose an unsent draft.
        result = dict(id=self.id, state=self.state, size=self.size, expiresAt=self.expires,
                      received=len(self.data) if self.state == "uploading" else self.size)
        if read and self.text:
            result["text"] = self.text
        if read and self.error:
            result["error"] = self.error
        return result


def _drop(items, key):
    item = items.pop(key, None)
    if item:
        item.timer.cancel()
        if item.task and not item.task.done():
            item.task.cancel()
        item.data.clear()
        item.text = ""


def _items(gateway, actor):
    expect(isinstance(actor, str) and actor and actor in gateway.desktop.workspace.configurations(), "DENIED")
    if not hasattr(gateway, "_web_uploads"):
        gateway._web_uploads = {}
    items = gateway._web_uploads
    for key, item in list(items.items()):
        if item.expires <= time.time() * 1000:
            _drop(items, key)
    return items


def _lookup(items, actor, key):
    expect(isinstance(key, str) and re.fullmatch("[0-9a-f]{32}", key), "INVALID")
    item = items.get(key)
    expect(item and item.actor == actor, "STALE")
    return item


def _request(request):
    expect(isinstance(request, str) and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", request)
           and str(UUID(request)) == request, "INVALID")


def _begin(items, actor, payload):
    expect(payload.keys() == {"name", "mime", "size", "purpose"}, "INVALID")
    name, mime, size, purpose = (payload[k] for k in ("name", "mime", "size", "purpose"))
    expect(isinstance(name, str) and 1 <= len(name) <= 240 and name.strip() == name and name not in (".", "..")
           and not re.search(r'[/\\:\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', name), "INVALID")
    expect(isinstance(mime, str) and mime in KINDS and type(size) is int and 0 < size <= FILE, "INVALID")
    expect(purpose == "attachment" or (purpose == "dictation" and mime == "audio/wav"
           and size <= 16000 * 2 * 60 + 44), "INVALID")
    owned = [x for x in items.values() if x.actor == actor]
    expect(len(items) < 64 and len(owned) < 16 and sum(x.size for x in owned) + size <= 2 * TOTAL
           and sum(x.size for x in items.values()) + size <= 8 * TOTAL, "BUSY")
    item = Upload(actor, name, mime, size, purpose)
    items[item.id] = item
    item.timer = asyncio.get_running_loop().call_later(TTL, _drop, items, item.id)
    return item.status()


def _wav(item):
    try:
        with wave.open(io.BytesIO(item.data), "rb") as audio:
            rate, channels, width = audio.getframerate(), audio.getnchannels(), audio.getsampwidth()
            count = audio.getnframes()
            expect(channels in (1, 2) and 8000 <= rate <= 96000 and width in (1, 2, 3, 4)
                   and 0 < count <= rate * 300, "INVALID")
            if item.purpose == "dictation":
                expect((rate, channels, width) == (16000, 1, 2) and count <= 60 * rate, "INVALID")
            raw = audio.readframes(count)
            expect(len(raw) == count * width * channels, "INVALID")
            return raw
    except (wave.Error, EOFError, OSError, OverflowError):
        raise WorkError("INVALID") from None


def _validate(item):
    data = item.data
    if item.mime == "text/plain":
        try:
            expect(b"\0" not in data and data.decode("utf-8-sig").strip(), "INVALID")
        except UnicodeError:
            raise WorkError("INVALID") from None
    elif KINDS[item.mime] == "audio":
        _wav(item)
    elif item.mime == "image/webp":
        expect(data[:4] == b"RIFF" and data[8:12] == b"WEBP" and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X"), "INVALID")
    elif item.mime == "image/png":
        expect(data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and b"IEND" in data, "INVALID")
    elif item.mime == "image/jpeg":
        expect(data.startswith(b"\xff\xd8\xff") and b"\xff\xd9" in data, "INVALID")
    else:
        expect(data.startswith(b"%PDF-"), "INVALID")


async def _transcribe(item, engine):
    try:
        import numpy as np
        samples = np.frombuffer(_wav(item), dtype="<i2").astype(np.float32) / 32768.0
        item.data.clear()
        text = await asyncio.wait_for(engine.async_transcribe_np(samples), 90)
        if not isinstance(text, str) or not text.strip() or len(text) > 32768:
            item.state, item.error = "failed", "NO_TRANSCRIPT"
        else:
            item.state, item.text = "done", text.strip()
    except Exception:
        item.state, item.error = "failed", "STT_FAILED"
    finally:
        item.data.clear()


async def handle(gateway, actor, action, payload, request, write) -> dict:
    expect(isinstance(payload, dict) and type(write) is bool, "INVALID")
    if write:
        _request(request)
        expect(action in ("begin", "chunk", "remove", "transcribe"), "INVALID")
    else:
        expect(action == "status" and request is None, "INVALID")
    items = _items(gateway, actor)
    if action == "begin":
        return _begin(items, actor, payload)
    expect(payload.keys() == ({"id", "offset", "data"} if action == "chunk" else {"id"}), "INVALID")
    item = _lookup(items, actor, payload["id"])
    if action == "status":
        return item.status(read=True)
    if action == "remove":
        _drop(items, item.id)
        return {"removed": True}
    if action == "chunk":
        offset, data = payload["offset"], payload["data"]
        expect(item.state == "uploading" and type(offset) is int and offset == len(item.data), "CONFLICT")
        expect(isinstance(data, str) and 0 < len(data) <= CHUNK * 4 // 3, "INVALID")
        try:
            raw = base64.b64decode(data, validate=True)
        except ValueError:
            raise WorkError("INVALID") from None
        expect(0 < len(raw) <= min(CHUNK, item.size - offset) and base64.b64encode(raw).decode() == data, "INVALID")
        item.data.extend(raw)
        if len(item.data) == item.size:
            try:
                _validate(item)
            except Exception:
                _drop(items, item.id)
                raise WorkError("INVALID") from None
            item.state = "ready"
        return item.status()

    expect(item.purpose == "dictation" and item.state == "ready", "CONFLICT")
    _, context = gateway.target(actor)
    engine = getattr(context, "asr_engine", None)
    expect(callable(getattr(engine, "async_transcribe_np", None)), "OFFLINE")
    expect(not any(x.state == "processing" for x in items.values()), "BUSY")
    item.state = "processing"
    item.task = asyncio.create_task(_transcribe(item, engine))
    gateway.detached.add(item.task)
    item.task.add_done_callback(gateway.detached.discard)
    return item.status()


async def resolve(gateway, actor, media, request) -> dict:
    """After the UUID claim, consume all IDs atomically on the gateway loop."""
    _request(request)
    expect(isinstance(media, list) and 1 <= len(media) <= 6 and all(isinstance(k, str) for k in media)
           and len(set(media)) == len(media), "INVALID")
    items = _items(gateway, actor)
    batch = [_lookup(items, actor, key) for key in media]
    expect(all(x.purpose == "attachment" and x.state == "ready" for x in batch), "CONFLICT")
    expect(sum(x.size for x in batch) <= TOTAL, "INVALID")
    # The conversation file owner only transcribes the first three WAVs.
    expect(sum(KINDS[x.mime] == "audio" for x in batch) <= 3, "INVALID")
    values = [dict(name=x.name, mime_type=x.mime, size=x.size, kind=KINDS[x.mime],
                   data=f"data:{x.mime};base64," + base64.b64encode(x.data).decode("ascii")) for x in batch]
    try:
        attachments(values)
    except Rejected:
        raise WorkError("INVALID") from None
    # Match QtRuntimeChatClient's upload wire format without importing a GUI or a Qt verifier.
    images = [dict(source="upload", data=x["data"], mime_type=x["mime_type"])
              for x in values if x["kind"] == "image"]
    files = [x for x in values if x["kind"] != "image"]
    for item in batch:
        _drop(items, item.id)
    return dict(images=images, files=files)
