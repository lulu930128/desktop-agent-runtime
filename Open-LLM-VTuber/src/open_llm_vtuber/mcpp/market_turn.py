"""Correlate per-turn requests with OMI's own resolution and evidence decisions."""

from datetime import date, timedelta
import json
import re

from .turn_scope import task_clauses, reference_task
from .privacy import safe_text


def mapping(value):
    return value if isinstance(value, dict) else {}


def names(value):
    return {v for v in value if isinstance(v, str)} if isinstance(value, list) else set()


def _capabilities(envelope):
    evidence = mapping(envelope.get("evidence"))
    quality = mapping(evidence.get("quality"))
    selection = mapping(mapping(envelope.get("execution")).get("selection"))
    selected = set()
    for source in (selection, quality, evidence, envelope):
        for key in ("required", "optional", "selected_capabilities", "required_capabilities"):
            selected.update(names(source.get(key)))
    data = mapping(evidence.get("data"))
    rows = mapping(quality.get("capabilities"))
    for key in selected or rows.keys() or data.keys():
        row = mapping(rows.get(key))
        payload = data.get(key)
        if not payload:
            continue
        if any(
            r.get("available") is False
            or r.get("data_available") is False
            or r.get("status") in ("missing", "unavailable", "error", "blocked")
            for r in (row, mapping(payload))
        ):
            continue
        if row.get("facts_usable") is False or row.get("payload_included") is False:
            continue
        if (
            row.get("facts_usable") is True
            or row.get("available") is True
            or row.get("data_available") is True
            or row.get("status") in ("ready", "current", "limited", "partial", "stale", "available")
            or (envelope.get("data_available") is True and quality.get("facts_ready") is not False)
        ):
            yield key, row


class MarketTurn:
    def __init__(self, text, *, requested_on=None):
        from .tool_catalog_manager import _looks_like_market_intelligence_request

        # Relative words refer to the user's civil request date only. Never
        # roll a date to another exchange session or infer exchange freshness.
        requested_on = requested_on or date.today()
        self.pending = set()
        self.completed = []
        self.receipts = []
        self.mixed = False
        for part in task_clauses(text):
            if reference_task(part) or not (
                _looks_like_market_intelligence_request(part)
                or re.search("新鮮度|freshness|能力|capabilit|target.identity|標的身分", part)
            ):
                self.mixed |= reference_task(part)
                continue
            # Only literal identifiers are compared. OMI owns names, calendars and eligibility.
            targets = re.findall(r"(?<![0-9-])\d{4,6}(?![0-9-])|(?<=\$)[a-z]+\b", part)
            periods = re.findall(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b", part, re.ASCII)
            if not periods and re.search("今天|今日|today", part):
                periods = [requested_on.isoformat()]
            elif not periods and re.search("昨天|昨日|yesterday", part):
                periods = [(requested_on - timedelta(days=1)).isoformat()]
            elif not periods and re.search("今年|this year", part):
                periods = [str(requested_on.year)]
            kinds = []
            if re.search("目標價|price target|target price", part):
                kinds.append("analyst_target")
            elif re.search("收盤價|最新收盤|official close|last close", part):
                kinds.append("close")
            elif re.search("股價|報價|價格|多少錢|price|quote", part):
                kinds.append("quote")
            if re.search("新鮮度|freshness", part):
                kinds.append("data.freshness")
            if re.search("能力|capabilit", part):
                kinds.append("diagnostics.capabilities")
            if re.search("target.identity|標的身分", part):
                kinds.append("target.identity")
            self.pending.update(
                (target, kind, period)
                for target in targets or [""]
                for kind in kinds or [""]
                for period in periods or [""]
            )

    def observe(self, name, args, result):
        if not name.startswith("omi-search::") or not result.result_received:
            return
        data = result.structured_content
        if data is None:
            try:
                data = json.loads(result.text_blocks[0])
            except (ValueError, IndexError):
                return
        envelope = mapping(data)
        target = mapping(envelope.get("target")) or mapping(mapping(envelope.get("resolution")).get("target"))
        requested = mapping(args.get("target"))
        self.receipts.append((name, args, target, envelope.get("status"), envelope.get("limitations")))
        if result.is_error or result.status != "succeeded":
            return
        if any(
            requested.get(k) and target.get(k) and str(requested[k]).casefold() != str(target[k]).casefold()
            for k in ("id", "market", "symbol")
        ):
            return
        ids = {str(target[k]).casefold() for k in ("id", "symbol", "ticker", "label") if target.get(k)}
        if envelope.get("contract_version") != "omi.decision.v4":
            return
        evidence = mapping(envelope.get("evidence"))
        asked = mapping(args.get("selection"))
        requested_caps = names(asked.get("include")) | names(asked.get("required"))
        for capability, row in _capabilities(envelope):
            if requested_caps and capability not in requested_caps:
                continue
            payload = mapping(mapping(evidence.get("data")).get(capability))
            freshness = mapping(mapping(evidence.get("freshness_by_capability")).get(capability))
            # Prefer the observation date over delivery/computation timestamps.
            stamp = next(
                (
                    str(source[k])
                    for k in ("trade_date", "event_time", "quote_time", "as_of")
                    for source in (row, payload, freshness)
                    if source.get(k)
                ),
                "",
            )
            status = row.get("status") or payload.get("status") or envelope.get("quality_status")
            if capability.startswith("quote.") or any(kind == capability for _, kind, _ in self.pending):
                context = {
                    k: payload[k]
                    for k in ("price", "display", "trade_date", "as_of", "status")
                    if k in payload
                }
                self.completed.append(
                    safe_text(
                        json.dumps(
                            dict(
                                target=target,
                                capability=capability,
                                status=status,
                                observation=stamp,
                                context=context,
                            ),
                            ensure_ascii=False,
                        ),
                        limit=1024,
                    )
                )

            def relevant(task):
                symbol, kind, period = task
                if symbol and symbol not in ids:
                    return False
                if period and stamp[: len(period)] != period:
                    return False
                if kind == "analyst_target":
                    return "analyst" in capability and "target" in capability
                if kind == "close":
                    return capability in {"quote.official_close", "quote.session_close"}
                if kind == "quote":
                    return capability.startswith("quote.")
                if kind:
                    return capability.startswith(kind)
                return (
                    bool(target)
                    and not capability.startswith("diagnostics.")
                    and capability not in {"target.identity", "data.freshness", "source.health"}
                )

            self.pending = {task for task in self.pending if not relevant(task)}

    def partial(self, name, text):
        if not name.startswith("omi-search::"):
            self.completed.append(safe_text(text, limit=2048))

    def missing(self, message):
        if self.completed:
            message = "以上是已取得的部分資料。所問標的、能力或期間仍有未核實項目。" + message
        return "\n\n".join([*self.completed, message])
