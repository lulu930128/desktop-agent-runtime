"""Read-only integration registry. Provider projection stays in its adapter."""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from .mail_adapter import build_mail_status, validate_mail_limits
from .hub_integration import HubIntegration, validate_hubs

from .study_adapter import (
    DEFAULT_MAX_SNAPSHOT_BYTES, MAX_SNAPSHOT_BYTES, MAX_TTL_SECONDS, build_study_status,
)


def validate_study_limits(ttl_seconds, max_bytes):
    for name, value, maximum in (("ttl_seconds", ttl_seconds, MAX_TTL_SECONDS),
                                 ("max_bytes", max_bytes, MAX_SNAPSHOT_BYTES)):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"Study {name} must be an integer between 1 and {maximum}")


def resolve_study_path(value):
    """Validate configuration without requiring an existing handoff file."""
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError("Enabled Study requires an explicit snapshot_path")
    text = str(value).strip()
    if "\x00" in text or "${" in text or ("%" in text and text.count("%") >= 2):
        raise ValueError("Study snapshot_path must be a resolved path")
    try:
        path = Path(text)
        if not path.is_absolute():
            raise ValueError("Study snapshot_path must be absolute")
        return path.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("Study snapshot_path must be a resolvable absolute path") from exc


@dataclass(frozen=True)
class StudyIntegration:
    snapshot_path: Path
    ttl_seconds: int = 3600
    max_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES

    def __post_init__(self):
        validate_study_limits(self.ttl_seconds, self.max_bytes)
        object.__setattr__(self, "snapshot_path", resolve_study_path(self.snapshot_path))

    def read(self, query):
        if query:
            raise ValueError("Study does not accept query fields")
        return build_study_status(self.snapshot_path, as_of=datetime.now(timezone.utc),
                                  ttl_seconds=self.ttl_seconds, max_bytes=self.max_bytes)


def resolve_mail_path(value):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError("Enabled Mail requires an explicit status_path")
    text = str(value).strip()
    if "\x00" in text or "${" in text or ("%" in text and text.count("%") >= 2):
        raise ValueError("Mail status_path must be resolved")
    path = Path(text)
    if not path.is_absolute():
        raise ValueError("Mail status_path must be absolute")
    return path.resolve()


@dataclass(frozen=True)
class MailIntegration:
    status_path: Path
    ttl_seconds: int = 1800
    max_bytes: int = 65536

    def __post_init__(self):
        validate_mail_limits(self.ttl_seconds, self.max_bytes)
        object.__setattr__(self, "status_path", resolve_mail_path(self.status_path))

    def read(self, query):
        if query:
            raise ValueError("Mail does not accept query fields")
        return build_mail_status(self.status_path, as_of=datetime.now(timezone.utc),
                                 ttl_seconds=self.ttl_seconds, max_bytes=self.max_bytes)


class IntegrationRegistry:
    def __init__(self, *, study_enabled=False, study_snapshot_path=None,
                 study_ttl_seconds=3600, study_max_bytes=DEFAULT_MAX_SNAPSHOT_BYTES,
                 mail_enabled=False, mail_status_path=None, mail_ttl_seconds=1800, mail_max_bytes=65536,
                 hubs=None):
        validate_study_limits(study_ttl_seconds, study_max_bytes)
        validate_mail_limits(mail_ttl_seconds, mail_max_bytes)
        self.integrations = {}
        options = validate_hubs(hubs)
        if study_enabled and any(v['enabled'] for v in options.values()):
            raise ValueError('Legacy study snapshot and independent Hubs cannot be enabled together')
        self.readonly_sources = {}
        self._routes_registered = False
        for source, value in options.items():
            self.register_readonly(source, HubIntegration(source, value))
        self._hub_turn = 0
        if mail_enabled:
            self.integrations["mail"] = MailIntegration(mail_status_path, mail_ttl_seconds, mail_max_bytes)
        if study_enabled:
            self.integrations["study"] = StudyIntegration(
                resolve_study_path(study_snapshot_path), study_ttl_seconds, study_max_bytes)

    def register_readonly(self, name, adapter):
        """Register a trusted snapshot adapter before binding the GET routes."""
        if (self._routes_registered or not isinstance(name, str)
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name)
                or name in {"study", "mail"} or name in self.readonly_sources
                or not all(callable(getattr(adapter, method, None)) for method in ("read", "work"))):
            raise ValueError("Invalid or duplicate read-only integration, or routes already registered")
        self.readonly_sources[name] = adapter

    def register_routes(self, api):
        self._routes_registered = True
        for name, integration in self.integrations.items():
            api.register("GET", f"/v1/integrations/{name}", integration.read)
        for name, integration in self.readonly_sources.items():
            api.register('GET', f'/v1/integrations/{name}', integration.read)

    def background_read(self, stop):
        # One bounded endpoint per Core-owned transport tick; no domain scheduler.
        hubs = [v for v in self.readonly_sources.values() if isinstance(v, HubIntegration)]
        if hubs and not stop.is_set():
            source = hubs[self._hub_turn % len(hubs)]
            self._hub_turn += 1
            source.tick(stop)

    def close(self):
        for source in self.readonly_sources.values():
            if isinstance(source, HubIntegration): source.close()

    def status(self):
        # Configuration only: startup/readiness never reads a private handoff.
        return {"contract": "kuro.core.integrations.v1", "configured": sorted(self.integrations),
                # Dynamic policies (e.g. OMI) are evaluated only during work(), never at startup.
                'readonlySources': {name: {'enabled': value.options['enabled'] if isinstance(value, HubIntegration) else None}
                    for name, value in self.readonly_sources.items()}}
