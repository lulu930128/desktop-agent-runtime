"""Source-pinned Web assets. No receipt, environment flag or renderer grants adoption.

The source pin selects the signed owner bundle; it does not assert native
gesture acceptance. Missing or invalid assets stop startup without a fallback.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from types import MappingProxyType



@dataclass(frozen=True)
class OwnerBundlePin:
    fingerprint: str
    manifest_sha256: str
    public_key: str
    signature: str


RELEASE_PIN = OwnerBundlePin(
    fingerprint='dcafe9ae8f5f7df01dcbc577fae9d76c046032f0f1a8cc135a68b68754dbf2ff',
    manifest_sha256='5d92e3ed63fae7e93304af8f17b640265a0db7816e5e54d3a03310e8c92e2298',
    public_key='14583d3aabecd85d290a2016d812f6a5a03f13c2d866eb2c1d35ae052d6e20fd',
    signature='2a3663ad989f31dddd7fc663320de90096792c2d04ff9fa6a5234fdd3f021f3156c6315bebecfddfd6109dad6c3401f4f12884d8fd1f1814ba5bdbf1825b0c03',
)

def _pin_values(source: bytes):
    """Read the single source declaration as data. Never import a candidate."""
    try:
        declarations = [n for n in ast.parse(source).body if isinstance(n, ast.Assign)
                        and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                        and n.targets[0].id in ("RELEASE_PIN", "fingerprint")]
        declaration, = declarations
        value = declaration.value
        if declaration.targets[0].id == "fingerprint":
            # A fingerprint-only source suffices for inventory fixtures, never for loading.
            values = {"fingerprint": ast.literal_eval(value)}
        elif (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
              and value.func.id == "OwnerBundlePin" and not value.args):
            values = {item.arg: ast.literal_eval(item.value) for item in value.keywords}
            if len(values) != len(value.keywords):
                raise ValueError
        else:
            raise ValueError
        if re.fullmatch("[0-9a-f]{64}", values.get("fingerprint", "")):
            return values
    except (SyntaxError, TypeError, ValueError, RecursionError):
        pass
    raise ValueError("bundle_pin_unavailable")


def disk_fingerprint(source: bytes) -> str:
    return _pin_values(source)["fingerprint"]


def disk_pin(source: bytes) -> OwnerBundlePin:
    try:
        pin = OwnerBundlePin(**_pin_values(source))
        if (re.fullmatch("[0-9a-f]{64}", pin.manifest_sha256)
                and re.fullmatch("[0-9a-f]{64}", pin.public_key)
                and re.fullmatch("[0-9a-f]{128}", pin.signature)):
            return pin
    except TypeError:
        pass
    raise ValueError("bundle_pin_unavailable")


def loaded_pin(controller):
    loaded = getattr(controller, "loaded_bundle", None)
    if (isinstance(loaded, tuple) and len(loaded) == 2 and loaded[0]
            and loaded[0] == getattr(controller.lifecycle, "boot_id", None)
            and isinstance(loaded[1], OwnerBundlePin)):
        return loaded[1]
    return None


def bind_loaded_bundle(controller, bundle):
    """Called once, after the verified assets have been handed to the live host."""
    if not isinstance(bundle, VerifiedOwnerBundle):
        raise TypeError("Verified owner bundle required")
    life = controller.lifecycle
    controller.loaded_bundle = (life.boot_id, bundle.pin)
    if not isinstance(life.boot_inputs, dict):
        return
    try:
        candidate = disk_pin((life.root / "kuro_launcher/qt_web_release.py").read_bytes())
    except (OSError, ValueError):
        candidate = None
    stamp = bundle.startup_revision()
    if candidate != bundle.pin or stamp != life.boot_inputs.get("qtBundle"):
        # A deployment raced verification and the controller's startup sample.
        # That sample cannot attest to the bundle in memory, even on later scans.
        from .runtime_revision import revision
        life.boot_inputs = dict(life.boot_inputs, qtBundle=stamp if candidate == bundle.pin else None)
        life.revision = revision(life.boot_inputs)


@dataclass(frozen=True)
class VerifiedOwnerBundle:
    pin: OwnerBundlePin
    assets: object
    build_sha256: str | None = None

    def startup_revision(self):
        """Hash exactly the bytes verified for the host, even across an in-place deploy."""
        from .runtime_revision import group_digest
        if not self.build_sha256:
            return None
        prefix = f"assets/qt-owner/{self.pin.fingerprint}/"
        files = {"owner-build.json": self.build_sha256,
                 "candidate-manifest.json": self.pin.manifest_sha256}
        files.update((name.lstrip("/"), hashlib.sha256(data).hexdigest())
                     for name, data in self.assets.items())
        return group_digest((prefix + name, value) for name, value in sorted(files.items()))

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
        build = (root / "owner-build.json").read_bytes()
        record = json.loads(build.decode("utf-8"))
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
        return cls(pin, MappingProxyType(dict(bundle.assets)), hashlib.sha256(build).hexdigest())


def prepare_owner_presentation(root):
    """Verify the sole presentation and register its scheme before QApplication."""
    if not isinstance(RELEASE_PIN, OwnerBundlePin):
        raise TypeError("Explicit owner bundle pin required")
    from .qt_web_host import register_candidate_scheme
    bundle = VerifiedOwnerBundle.load(Path(root) / "assets/qt-owner" / RELEASE_PIN.fingerprint, RELEASE_PIN)
    register_candidate_scheme()
    return bundle
