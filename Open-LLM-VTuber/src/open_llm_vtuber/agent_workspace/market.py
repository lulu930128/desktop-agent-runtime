"""Project quote evidence. Keep every price, time and target on one owner row."""
import json
import math
import re
from datetime import datetime, timezone, timedelta

from ..mcpp.tool_catalog_manager import infer_tool_intent

TAIPEI = timezone(timedelta(hours=8))


def required(text):
    intent = infer_tool_intent(text)
    return (not intent.avoid_tools and not intent.scope.disabled
            and bool(re.search(r"今天|當前|今日|目前|現價|即時|現在|最新|報價|盤中|盤後|行情|收盤|today|current|live", text, re.I))
            and (intent.needs_market_intelligence or bool(re.search(
                r"股價|股市|行情|大盤|報價|現價|股票|(?<!\d)\d{4,6}(?!\d)|(?:今日|今天).{1,16}怎麼樣", text))))


def mapping(value):
    return value if isinstance(value, dict) else {}


def identity(row):
    return str(row.get("symbol") or row.get("stock_id") or row.get("ticker") or "").strip().upper()


def from_result(result, arguments, secrets):
    """Read one owner envelope before generating any model or display excerpt."""
    from ..mcpp.privacy import project
    data = result.structured_content
    if not data:
        blocks = result.text_blocks
        if len(blocks) != 1:
            return {}
        data = json.loads(blocks[0])
    if isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
        if isinstance(data, str):
            data = json.loads(data)
    return snapshot(project(data, secrets=secrets), arguments)


def snapshot(data, arguments=None):
    data, arguments = mapping(data), mapping(arguments)
    evidence = mapping(data.get("evidence"))
    body = mapping(evidence.get("data"))
    quote = mapping(body.get("quote"))
    # v4 capability keys contain a literal dot. Never fill gaps in one
    # snapshot from another snapshot, a technical series or a freshness node.
    candidates = [(key, container[field]) for key, container, field in (
        ('evidence.data["quote.snapshot"]', body, "quote.snapshot"),
        ("evidence.data.quote.snapshot", quote, "snapshot"),
        ("snapshot", data, "snapshot"),
    ) if field in container]
    if candidates:
        source, row = candidates[0]
        if not isinstance(row, dict) or any(other != row for _, other in candidates[1:]):
            return {}
    elif "data" in evidence:
        return {}
    else:
        source, row = "snapshot", data
    resolution = mapping(data.get("resolution"))
    targets = (data.get("target"), resolution.get("target"), body.get("target.identity"), row.get("target"))
    if any(isinstance(item, list) for item in targets):
        return {}
    sources = (row, quote, body, data, resolution, arguments, *(mapping(item) for item in targets))
    if any(src.get(key) for src in sources for key in ("targets", "symbols", "quotes")):
        return {}
    if any(isinstance(src.get(key), list) for src in sources for key in ("snapshot", "quote", "target")):
        return {}
    symbols = {identity(src) for src in sources if identity(src)}
    for item in targets:
        if mapping(item).get("id"):
            symbols.add(str(item["id"]).strip().upper())
    markets = {str(src["market"]).strip().upper() for src in sources if src.get("market")}
    if len(symbols) != 1 or len(markets) > 1:
        return {}
    symbol = symbols.pop()
    if not re.fullmatch(r"[\w.:\-]{1,48}", symbol):
        return {}
    result = dict(symbol=symbol, source=source)
    if markets:
        market = markets.pop()
        if not re.fullmatch(r"[A-Z0-9_.-]{1,16}", market):
            return {}
        result["market"] = market
    for k in ("last_trade_time", "quote_time", "last_price", "last_trade_price", "price", "market_session",
              "session", "session_phase", "status", "currency", "selected_provider", "price_available",
              "last_trade_available", "is_stale", "stale", "is_realtime", "freshness", "last_valid_time"):
        value = row.get(k)
        if type(value) in (int, float, bool, str) and len(str(value)) <= 100:
            result[k] = value
    capability = mapping(mapping(evidence.get("capability_status")).get("quote.snapshot"))
    if isinstance(capability.get("facts_usable"), bool):
        result["facts_usable"] = capability["facts_usable"]
    freshness = capability.get("freshness_status")
    if isinstance(freshness, str):
        result["freshness_status"] = freshness[:60]
    readiness = mapping(mapping(data.get("status")).get("readiness"))
    ready = readiness.get("answer_ready", data.get("answer_ready"))
    result["answer_ready"] = ready if isinstance(ready, bool) else None
    if arguments.get("realtime_policy") == "cache_only":
        result["cache_only"] = True
    missing = mapping(data.get("limitations")).get("missing") or readiness.get("missing") or data.get("missing")
    for key, items in (("missing", missing), ("blocked_sections", readiness.get("blocked_sections")),
                       ("omitted_capabilities", mapping(data.get("projection")).get("omitted_capabilities"))):
        if isinstance(items, list) and items:
            result[key] = [x[:80] for x in items[:8] if isinstance(x, str)]
    return result


def price(row):
    if row.get("last_trade_available") is False or row.get("price_available") is False:
        return None
    return row.get("last_trade_price", row.get("last_price", row.get("price")))


def qualification(row):
    """Only a quote-level live assertion can qualify a live model answer."""
    if not row:
        return "本輪沒有取得可核對的 OMI 標的及報價回執，無法確認當前報價。"
    symbol = row["symbol"]
    value = price(row)
    if row.get("facts_usable") is False:
        return f"OMI {symbol} 的報價來源標記此快照不可用，無法確認當前報價。"
    now = datetime.now(TAIPEI)
    for field in ("last_trade_time", "quote_time", "last_valid_time"):
        stamp = row.get(field)
        try:
            date = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if date.tzinfo and date <= now + timedelta(minutes=2):
                break
        except (ValueError, OverflowError):
            continue
    else:
        return f"OMI {symbol} 缺少可核對的報價時間，無法確認當前報價。"
    if type(value) not in (int, float, str) or not re.fullmatch(r"\d+(?:\.\d+)?", str(value)) or not math.isfinite(float(value)) or float(value) <= 0:
        return f"OMI {symbol} 缺少有效成交價，報價時間 {stamp}。"
    stale = (row.get("is_stale") or row.get("stale") or row.get("freshness") == "stale"
             or row.get("status") == "stale" or row.get("freshness_status") == "stale"
             or date.astimezone(TAIPEI).date() < now.date())
    session = row.get("session_phase") or row.get("market_session") or row.get("session")
    if session == "post_close_snapshot":
        session = "盤後快照"
    missing = row.get("missing") or []
    if (not stale and not row.get("cache_only") and session != "盤後快照"
            and row.get("is_realtime") is True and row.get("answer_ready") is not False and
            not missing and not row.get("last_valid_time") and session):
        return ""
    prefix = "OMI 回傳舊資料，" if stale else "OMI 報價快照，"
    extra = "完整回答尚未就緒。" if row.get("answer_ready") is False else ""
    if row.get("blocked_sections"):
        extra += "受限項目為 " + "、".join(row["blocked_sections"]) + "。"
    if row.get("omitted_capabilities"):
        extra += "本次回傳省略 " + "、".join(row["omitted_capabilities"]) + "。"
    if missing:
        extra += "缺項為" + "、".join(missing) + "。"
    elif row.get("answer_ready") is False and not row.get("blocked_sections"):
        extra += "回執未列明缺項。"
    label = "最後成交價" if row.get("last_trade_time") or "last_trade_price" in row else "最後有效價"
    currency = " " + row["currency"] if isinstance(row.get("currency"), str) else ""
    return (f"{prefix}{symbol} {label} {value}{currency}，時間 {stamp}，交易時段{session or '未提供'}。"
            f"這是快照，非即時報價。{extra}")


async def checked_output(stream):
    """Do not release pre-tool speculation or unsupported numbers to either lane."""
    received = {}
    pending = []
    async for item in stream:
        if isinstance(item, dict) and item.get("type") == "tool_call_status":
            pending.clear()
            if item.get("tool_name", "").startswith("omi-search::") and item.get("status") == "completed" and item.get("result_received"):
                row = item.get("market") or {}
                if row.get("symbol"):
                    target = (row.get("market"), row["symbol"])
                    if target not in received or price(row) is not None:
                        received[target] = row
            yield item
        else:
            pending.append(item)
    if not received:
        yield qualification(None)
        return
    reports = [qualification(row) for row in received.values()]
    if any(reports):
        for row, report in zip(received.values(), reports):
            yield (report or qualification(dict(row, is_realtime=False))) + "\n"
    else:
        for item in pending:
            yield item
