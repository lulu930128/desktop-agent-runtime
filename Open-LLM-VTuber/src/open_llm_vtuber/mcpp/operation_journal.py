"""Conversation dispatch receipts in the existing, leased workspace command journal.

The owner still controls permissions, idempotency, and the business result. Only
the final MCP dispatch guard may reserve a command. A reserved command with no
verified outcome survives disconnects, cancellation and a full process restart.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import time
from uuid import uuid4


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()).hexdigest()


def target_key(root, path):
    if not root or not isinstance(path, str) or not path:
        return None
    return digest([root, path.replace("\\", "/")])


def _open(operation):
    return "mcp:open:" + digest(operation)


def _terminal(operation, oid):
    return "mcp:closed:" + digest([operation[0], oid])


@dataclass
class Attempt:
    operation: tuple
    oid: str
    actor: str
    target: str | None
    history: str
    turn: str
    call: str
    token: str = ""
    reentry: bool = False


class OperationJournal:
    """Shared by the desktop actors, on the Conversation event loop."""

    def __init__(self, journal):
        self.journal = journal
        self.active = set()

    def _load(self, key):
        row = self.journal.db.execute("SELECT digest,result FROM commands WHERE operation=?", (key,)).fetchone()
        if row is None:
            return None
        data = json.loads(row["result"])
        if row["digest"] != digest(data):
            raise ValueError("invalid_operation_receipt")
        return data

    def _write(self, key, data):
        self.journal.db.execute(
            "INSERT INTO commands(operation,digest,result,stamp) VALUES(?,?,?,?)",
            (key, digest(data), json.dumps(data, sort_keys=True), time.time_ns() // 1000000),
        )

    def pending(self, actor):
        unresolved = {}
        for row in self.journal.db.execute("SELECT operation FROM commands WHERE operation GLOB 'mcp:open:*'"):
            data = self._load(row["operation"])
            if data["actor"] == actor and data["attempt"] not in self.active:
                unresolved[tuple(data["operation"])] = data["oid"], data["target"]
        return unresolved

    def inspect(self, attempt):
        operation, oid = attempt.operation, attempt.oid
        previous = self._load(_terminal(operation, oid))
        if previous:
            if previous["actor"] != attempt.actor or tuple(previous["operation"]) != operation:
                return "operation_id_conflict", None
            return "receipt_replayed", previous["receipt"]
        opened = self._load(_open(operation))
        if opened:
            if opened["actor"] != attempt.actor or opened["attempt"] in self.active:
                return "operation_pending", None
            # Core verifies the exact command key and digest, then resolves its
            # own receipt before it can perform any idempotent recovery.
            if (operation[0] not in {"kuro-schedule::local_schedule_write", "kuro-schedule::google_write",
                                    "kuro-schedule::calendar_withdraw"} or opened["oid"] != oid
                    or opened["target"] != attempt.target):
                return "result_unknown", None
        for row in self.journal.db.execute("SELECT operation FROM commands WHERE operation GLOB 'mcp:open:*'"):
            data = self._load(row["operation"])
            if data["operation"][0] == operation[0] and data["oid"] == oid and tuple(data["operation"]) != operation:
                return "operation_id_conflict", None
        return "", None

    def reserve(self, attempt, schema, policy):
        with self.journal.write():
            reason, _ = self.inspect(attempt)
            if reason:
                return reason
            key = _open(attempt.operation)
            opened = self._load(key)
            if opened:
                attempt.reentry = True
                token = opened["attempt"]
            else:
                token = uuid4().hex
                self._write(key, dict(
                    operation=attempt.operation, oid=attempt.oid, attempt=token,
                    target=attempt.target, actor=attempt.actor, history=digest(attempt.history),
                    turn=attempt.turn, call=digest(attempt.call), policy=policy, schema=schema,
                    started=time.time_ns() // 1000000,
                ))
        self.active.add(token)
        attempt.token = token
        return ""

    def finish(self, attempt, *, unknown=False, receipt=None):
        if not attempt.token:
            return
        self.active.discard(attempt.token)
        if not unknown and (not attempt.reentry or receipt):
            self.settle(attempt.actor, attempt.operation, attempt.oid, receipt, token=attempt.token)

    def settle(self, actor, operation, oid, receipt, *, token=None):
        """Only an exact owner receipt may retire an unresolved attempt."""
        key = _open(operation)
        with self.journal.write():
            data = self._load(key)
            if not data or data["actor"] != actor or data["oid"] != oid:
                return
            if data["attempt"] in self.active or (token and data["attempt"] != token):
                return
            if receipt:
                self._write(_terminal(operation, oid), dict(data, receipt=receipt))
            self.journal.db.execute("DELETE FROM commands WHERE operation=?", (key,))
