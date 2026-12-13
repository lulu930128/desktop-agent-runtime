"""Source-pinned Web assets. No receipt, environment flag or renderer grants adoption.

The source pin selects the signed owner bundle; it does not assert native
gesture acceptance. Missing or invalid assets stop startup without a fallback.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from types import MappingProxyType



@dataclass(frozen=True)
class OwnerBundlePin:
    fingerprint: str
    manifest_sha256: str
    public_key: str
    signature: str


RELEASE_PIN = OwnerBundlePin(
    fingerprint='03b26c67d83e0a805dbc2b914e7026bf28e50dd91bc8b84dedd215caf9ae2553',
    manifest_sha256='032dfbf05ea3dcddb98639ccbcd118b94072a241a25f1bead39602d0db4fde2f',
    public_key='25576cdc261353bca577f5798574c33b354c64f83bcb078e5c4e1e3e3ff8224d',
    signature='f50b6d913549a48e0fe8d8db0bf258853e7e6c949ad026c678ff4fb73b889dcfc3db8f767c8e40b25607f2d6c14d7f33054a2bc69720df1e0ac512da40a3cb0f',
)

@dataclass(frozen=True)
class VerifiedOwnerBundle:
    pin: OwnerBundlePin
    assets: object

    @classmethod
    def load(cls, directory, pin):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from .qt_web_host import AssetBundle
        if not isinstance(pin, OwnerBundlePin): raise TypeError("Explicit owner bundle pin required")
        root = Path(directory).absolute()
        if root.resolve(strict=True) != root or root.name != pin.fingerprint:
            raise ValueError("Owner bundle location or redirect mismatch")
        manifest = (root / "candidate-manifest.json").read_bytes()
        if hashlib.sha256(manifest).hexdigest() != pin.manifest_sha256:
            raise ValueError("Pinned manifest mismatch")
        # Trust comes from the caller's source pin, not a key supplied by HTML
        # or a mutable manifest. The builder never persists the signing key.
        message = (pin.fingerprint + "\n" + pin.manifest_sha256).encode("ascii")
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin.public_key)).verify(bytes.fromhex(pin.signature), message)
        record = json.loads((root / "owner-build.json").read_text(encoding="utf-8"))
        lineage_hash = hashlib.sha256(json.dumps(record["lineage"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if lineage_hash != pin.fingerprint or record["manifestSha256"] != pin.manifest_sha256:
            raise ValueError("Pinned owner lineage mismatch")
        # Parse the bytes already pinned and signature-verified. Never reopen
        # a mutable manifest between verification and asset digest checks.
        bundle = AssetBundle(root, manifest_bytes=manifest)
        expected = {p.lstrip("/") for p in bundle.assets} | {"candidate-manifest.json", "owner-build.json"}
        if {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} != expected:
            raise ValueError("Unexpected owner asset files")
        if b"connect-src 'none'" not in bundle.assets["/work-panel.html"]:
            raise ValueError("Owner CSP absent")
        return cls(pin, MappingProxyType(dict(bundle.assets)))


def prepare_owner_presentation(root):
    """Verify the sole presentation and register its scheme before QApplication."""
    if not isinstance(RELEASE_PIN, OwnerBundlePin):
        raise TypeError("Explicit owner bundle pin required")
    from .qt_web_host import register_candidate_scheme
    bundle = VerifiedOwnerBundle.load(Path(root) / "assets/qt-owner" / RELEASE_PIN.fingerprint, RELEASE_PIN)
    register_candidate_scheme()
    return bundle
