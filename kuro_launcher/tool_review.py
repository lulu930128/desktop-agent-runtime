"""Native, session-bound approval for one already selected tool invocation."""

import asyncio
import hashlib
import json
import os
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

# Only the public verifier travels to the conversation process. The signing
# key stays in the Launcher process and is never written to disk or the Web UI.
_signer = None
VERIFY_ENV = "KURO_QT_REVIEW_PUBLIC"


def launcher_verifier():
    global _signer
    if _signer is None:
        _signer = Ed25519PrivateKey.generate()
    return _signer.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def active_verifier():
    return launcher_verifier() if _signer is not None else ""


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def decide(chat, request, confirm):
    """Run on the native GUI thread. Renderer input cannot authorize a call."""
    if (
        _signer is None
        or request.get("verifier") != active_verifier()
        or request.get("identity") != chat._conversation_identity()
    ):
        chat._send_json(dict(type="tool-review-decision", review_id=request["review_id"], unavailable=True))
        return
    try:
        accepted = confirm("toolOperation", request["review"]) is True
    except RuntimeError:
        chat._send_json(dict(type="tool-review-decision", review_id=request["review_id"], unavailable=True))
        return
    if request["identity"] != chat._conversation_identity():
        accepted = False
    signature = _signer.sign(encoded([request, accepted])).hex()
    chat._send_json(
        dict(
            type="tool-review-decision",
            review_id=request["review_id"],
            accepted=accepted,
            signature=signature,
        )
    )


class ToolReviews:
    def __init__(self, identity, send):
        self.identity = identity
        self.send = send
        self.pending = {}
        self.receipts = {}

    @classmethod
    def paired(cls, previous, verifier, identity, send):
        if verifier and verifier == os.environ.get(VERIFY_ENV) and identity():
            if previous is not None and previous.send == send and previous.identity() == identity():
                return previous
            if previous:
                previous.disconnect()
            return cls(identity, send)
        if previous:
            previous.disconnect()
        return None

    async def request(self, name, args, preview, digest, schema, call_id):
        if not os.environ.get(VERIFY_ENV) or not self.identity():
            return None, "confirmation_unavailable"
        rid = uuid4().hex
        request = dict(
            type="tool-review",
            review_id=rid,
            identity=self.identity(),
            verifier=os.environ[VERIFY_ENV],
            review=dict(
                tool=name,
                arguments=preview,
                call_id=call_id,
                argument_digest=hashlib.sha256(encoded(args)).hexdigest(),
                policy_digest=digest,
                schema_digest=schema,
            ),
        )
        future = asyncio.get_running_loop().create_future()
        self.pending[rid] = request, future
        try:
            if await self.send(json.dumps(request)) is False:
                return rid, "confirmation_unavailable"
            accepted = await future
            if accepted is None:
                return rid, "confirmation_unavailable"
            if request["identity"] != self.identity():
                return rid, "confirmation_context_changed"
            return rid, "approved" if accepted else "confirmation_cancelled"
        except (RuntimeError, OSError):
            return rid, "confirmation_unavailable"
        finally:
            self.pending.pop(rid, None)

    def disconnect(self):
        for _, future in self.pending.values():
            if not future.done():
                future.set_result(None)

    def resolve(self, data):
        rid = data.get("review_id")
        if not isinstance(rid, str):
            return None
        if rid in self.receipts:
            return self.receipts[rid]
        if rid not in self.pending:
            return None
        request, future = self.pending[rid]
        if data.get("unavailable") is True:
            if not future.done():
                future.set_result(None)
            return None
        accepted = data.get("accepted")
        if type(accepted) is not bool:
            return None
        try:
            key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(os.environ[VERIFY_ENV]))
            key.verify(bytes.fromhex(data["signature"]), encoded([request, accepted]))
        except (InvalidSignature, KeyError, ValueError, TypeError):
            return None
        if not future.done():
            future.set_result(accepted)
        self.receipts[rid] = {"status": "approved" if accepted else "confirmation_cancelled"}
        return self.receipts[rid]

def sign_workspace(client_uid, request_id, command):
    """Separate message domain. Only the native Launcher holds the private key."""
    if _signer is None or not client_uid or not request_id:
        raise ValueError("workspace_not_paired")
    return _signer.sign(encoded(["kuro.agent-work.v1", client_uid, request_id, command])).hex()


def verify_workspace(client_uid, request_id, command, signature):
    try:
        public = Ed25519PublicKey.from_public_bytes(bytes.fromhex(os.environ[VERIFY_ENV]))
        public.verify(bytes.fromhex(signature), encoded(["kuro.agent-work.v1", client_uid, request_id, command]))
        return True
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return False
