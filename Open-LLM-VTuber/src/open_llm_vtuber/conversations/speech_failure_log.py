"""Local evidence for rejected Speech Lane output, outside presentation and persistence."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from threading import Lock

from loguru import logger

from ..mcpp.privacy import redact_diagnostic_text


_LOG_PATH = Path(__file__).resolve().parents[3] / "private" / "speech_lane_failures.jsonl"
_APPEND_LOCK = Lock()


@dataclass
class SpeechFailure:
    role: str
    state: str
    details: dict
    raw: str | None = field(repr=False)
    attempt: int | None = None
    marker: str | None = None
    context_echo: bool = False

    def mask_context_echo(self, *sources):
        if self.raw and any(source and self.raw.strip() == source.strip() for source in sources):
            self.raw = "[context echo redacted]"
            self.context_echo = True


def log_speech_failures(failures, *, request_id, turn_id, character, recovery):
    if failures:
        try:
            asyncio.get_running_loop().run_in_executor(
                None, _write_failures, _LOG_PATH, tuple(failures), request_id, turn_id, character, recovery,
            )
        except RuntimeError as exc:
            logger.warning("speech_failure_log unavailable turn_id={} error={}", turn_id, type(exc).__name__)


def _write_failures(path, failures, request_id, turn_id, character, recovery):
    reference = f"private/{path.name}#{turn_id}"
    try:
        records = []
        for failure in failures:
            raw = failure.raw
            output = dict(status="absent", text=None)
            if raw is not None:
                safe = redact_diagnostic_text(raw)
                output = dict(status="redacted" if failure.context_echo or safe != raw else "present", text=safe)
            records.append(dict(role=failure.role, state=failure.state,
                                attempt=failure.attempt, marker=failure.marker,
                                validation=failure.details, output=output))
        record = dict(time=datetime.now(timezone.utc).isoformat(), request_id=request_id,
                      turn_id=turn_id, character=character, recovery=recovery, failures=records)
        line = json.dumps(record, ensure_ascii=True) + "\n"
        with _APPEND_LOCK:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="\n",
                      opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
                stream.write(line)
    except Exception as exc:
        # Exception text and traceback can contain the data being protected.
        logger.warning("speech_failure_log unavailable request_id={} turn_id={} error={}",
                       request_id, turn_id, type(exc).__name__)
        reference = None
    for failure in failures:
        details = failure.details
        logger.warning(
            "speech_lane_failure request_id={} turn_id={} character={!r} role={} state={} "
            "stage={} field={} reason={} anchor_index={} segment_index={} field_index={} "
            "attempt={} recovery_state={} trace={}",
            request_id, turn_id, character, failure.role, failure.state,
            details["stage"], details["field"], details["reason"], details.get("anchor_index"),
            details.get("segment_index"), details.get("field_index"), failure.attempt,
            recovery["state"], reference,
        )
