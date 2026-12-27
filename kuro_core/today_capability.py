"""Canonical Today read composition. No store, provider, refresh or persistence."""
from datetime import datetime, timezone
from dataclasses import replace
from itertools import islice, zip_longest

from .integrations import resolve_mail_path
from .mail_work_adapter import read_mail_work, validate_work_max_bytes
from .study_work_adapter import read_study_work
from .today import build_today_view
from .today_delivery import deliver_today
from .api_server import MAX_BYTES
from .work_contracts import (ActionKind, EvidenceKind, MAX_WORK_ITEMS, SourceEvidence,
                             TodayView, timezone_info)
from .hub_integration import HubReadError, observation, source_result
from .contracts import AvailabilityStatus, ConnectionStatus, MAX_LIMITATIONS, Observation, isoformat_utc
from .work_evidence import WorkEvidenceRead


class TodayCapability:
    def __init__(self, integrations, *, default_timezone="UTC", mail_work_path=None,
                 mail_work_max_bytes=2097152):
        timezone_info(default_timezone)
        validate_work_max_bytes(mail_work_max_bytes)
        self.timezone = default_timezone
        self.integrations = integrations
        self.mail_work_path = (resolve_mail_path(mail_work_path)
                               if "mail" in integrations.integrations else None)
        if (self.mail_work_path is not None
                and self.mail_work_path == integrations.integrations["mail"].status_path):
            raise ValueError("Mail work_path must differ from status_path")
        self.mail_work_max_bytes = mail_work_max_bytes

    def status(self):
        # Never open handoffs for readiness/status; no Schedule schema dependency.
        return {"contract": TodayView.CONTRACT, "configured": sorted(self.integrations.integrations),
                "timezone": self.timezone}

    def register_routes(self, api):
        api.register("GET", "/v1/today", self.read)
        api.register('GET', '/v1/observations', self.read_observations)

    def read(self, query):
        if query and query != {"view": "desktop"}:
            raise ValueError("Invalid Today view")
        now = datetime.now(timezone.utc)
        all_results = self._results(now, include_disabled=True)
        results = [r for r in all_results if r.observation.details.get('enabled') is not False]
        prepared = {r.observation.integration_id: r for r in self._fit_inputs(results)}
        overview = []
        for result in all_results:
            o = prepared.get(result.observation.integration_id, result).observation
            overview.append({'sourceId': o.integration_id, 'enabled': o.details.get('enabled', True),
                'availability': o.availability.value, 'connection': o.connection.value,
                'freshness': o.effective_freshness(as_of=now).value,
                'observedAt': isoformat_utc(o.observed_at),
                'receivedAt': (o.details.get('fetchedAt') if o.integration_id in ('japanese_study', 'english_study')
                               else isoformat_utc(o.received_at) if o.observed_at is not None else None),
                'limitations': list(o.limitations),
                'evidenceCount': len(result.evidence) if o.availability.value in ('available', 'partial') else None,
                'executionAvailable': o.details.get('executionAvailable')})
            if o.integration_id in ("japanese_study", "english_study") and "studyPages" in o.details:
                overview[-1]["studyPages"] = {k: dict(v) for k, v in o.details["studyPages"].items()}
            if o.integration_id == "mail":
                overview[-1]["lastAttemptAt"] = o.details.get("lastAttemptAt")
                if o.details.get("errorCode"):
                    overview[-1]["errorCode"] = o.details["errorCode"]
            if o.integration_id == "omi":
                overview[-1]["observation"] = {key: o.details[key] for key in (
                    "reason", "queriesUsedToday", "lastResult", "lastResultAt", "noRefreshVerified",
                    "breadth", "coverage", "quality", "contract", "evidenceRef", "operationId",
                ) if key in o.details}
        view = self._view(prepared.values(), now)
        return deliver_today(view, overview, byte_limit=None if query else MAX_BYTES)

    @staticmethod
    def _fit_inputs(results):
        # An additional reader can take Mail + legacy Study over the v1 contract.
        # Only then allocate by source. Prefer actionable evidence to references.
        if sum(len(r.evidence) for r in results) <= MAX_WORK_ITEMS:
            return results
        def by_priority():
            for reference in (False, True):
                sources = [[item for item in r.evidence if reference == (
                    item.kind is EvidenceKind.REFERENCE or item.action_kind is ActionKind.NONE
                )] for r in results]
                for group in zip_longest(*sources):
                    for i, item in enumerate(group):
                        if item is not None:
                            yield i, item

        kept = [[] for _ in results]
        for i, item in islice(by_priority(), MAX_WORK_ITEMS):
            kept[i].append(item)
        output = []
        for items, result in zip(kept, results):
            o = result.observation
            if len(items) < len(result.evidence):
                o = replace(o, limitations=(*o.limitations[:MAX_LIMITATIONS - 1], "source_item_limit"))
            output.append(WorkEvidenceRead(tuple(items), o))
        return output

    def read_observations(self, query):
        if query: raise ValueError('Observations do not accept query fields')
        now = datetime.now(timezone.utc)
        return {'contract':'kuro.core.observations.v1', 'sources':[
            source_result(r, as_of=now) for r in self._results(now, include_disabled=True)]}

    def view(self, *, as_of):
        return self._view(self._fit_inputs(self._results(as_of)), as_of)

    def _read_source(self, source, integration, as_of):
        try:
            if source == "study":
                return read_study_work(integration.snapshot_path, received_at=as_of,
                    ttl_seconds=integration.ttl_seconds, max_bytes=integration.max_bytes)
            if source == "mail":
                return read_mail_work(self.mail_work_path, integration.status_path, received_at=as_of,
                    ttl_seconds=integration.ttl_seconds, max_bytes=self.mail_work_max_bytes,
                    status_max_bytes=integration.max_bytes)
            result = integration.work(as_of)
            if (not isinstance(result, WorkEvidenceRead)
                    or not isinstance(result.observation, Observation)
                    or result.observation.integration_id != source
                    or result.observation.kind != "source_status"
                    or result.observation.received_at > as_of
                    or (result.observation.observed_at and result.observation.observed_at > as_of)
                    or not isinstance(result.evidence, tuple)
                    or any(not isinstance(e, SourceEvidence) or e.integration_id != source
                           or e.received_at > as_of for e in result.evidence)):
                raise ValueError("Invalid source observation or evidence")
            return result
        except Exception as exc:
            # Adapter isolation boundary. One bad snapshot must not hide other sources.
            # A failed read has no usable count or source timestamp. Don't leak provider errors.
            unavailable = isinstance(exc, (OSError, HubReadError))
            reason = "source_timeout" if isinstance(exc, TimeoutError) else (
                "source_unavailable" if unavailable else "source_invalid")
            return WorkEvidenceRead((), observation(
                source, as_of, limitations=(reason,),
                availability=AvailabilityStatus.OFFLINE if unavailable else AvailabilityStatus.MISSING,
                connection=ConnectionStatus.DISCONNECTED if unavailable else ConnectionStatus.UNKNOWN,
                details={"enabled": None, "executionAvailable": False}))

    def _results(self, as_of, *, include_disabled=False):
        results = []
        for source, integration in (*sorted(self.integrations.integrations.items()),
                                    *self.integrations.readonly_sources.items()):
            result = self._read_source(source, integration, as_of)
            if include_disabled or result.observation.details.get('enabled') is not False:
                results.append(result)
        return results

    def _view(self, results, as_of):
        return build_today_view(tuple(e for r in results for e in r.evidence),
            tuple(r.observation for r in results), as_of=as_of, timezone=self.timezone,
            expected_sources=tuple(r.observation.integration_id for r in results))
