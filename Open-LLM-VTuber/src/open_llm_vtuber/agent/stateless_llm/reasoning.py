"""Native provider contracts and request-local, content-free telemetry."""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

LEVELS = ("low", "medium", "high", "xhigh", "max")
# API model cards, not Codex presets. Keep the previous application defaults.
# route, values, application default (None = omit), documented provider default
OPENAI = {
    "gpt-6-luna": ("responses", ("none", *LEVELS), "none", "medium"),
    "gpt-6.1-terra": ("responses", ("none", *LEVELS), "none", "medium"),
    "gpt-6-astra": ("responses", LEVELS, "low", None),
    "gpt-6.1-sol": ("responses", LEVELS, "low", "medium"),
    "gpt-6.3-astra": ("responses", LEVELS, None, None),
    "gpt-5.2": ("responses", ("none", *LEVELS[:-1]), None, "none"),
    "gpt-5.1": ("chat", ("none", *LEVELS[:3]), None, "none"),
    "gpt-5": ("chat", ("minimal", *LEVELS[:3]), None, None),
    "gpt-4o": ("chat", (), None, None),
}


@dataclass(frozen=True)
class Capability:
    model: str
    status: str = "unknown"
    route: str = "chat"
    levels: tuple = ()
    default: str | None = None
    provider_default: str | None = None
    parameter: str | None = None
    evidence: str | None = None
    auto_policy: str | None = None

    def public(self):
        return asdict(self)


def capability(provider, model, base_url=None, *, thinking=None):
    endpoint = urlsplit(base_url or "")
    if provider == "ollama_llm" and endpoint.hostname in ("127.0.0.1", "::1"):
        values = thinking.get("values") if isinstance(thinking, dict) else None
        if isinstance(values, list) and values and all(
            type(v) is bool or isinstance(v, str) and v in LEVELS for v in values
        ):
            def label(v):
                return ("on" if v else "off") if type(v) is bool else v
            labels = tuple(map(label, values))
            default = label(thinking.get("default"))
            return Capability(model, "unsupported" if labels == ("off",) else "supported",
                              "ollama", () if labels == ("off",) else labels, None,
                              default if default in labels else None, "think", "ollama_show")
    if provider in ("openai_llm", "openai_compatible_llm") and (
        base_url is None or (endpoint.scheme == "https" and endpoint.hostname == "api.openai.com"
                             and endpoint.port in (None, 443) and endpoint.path.rstrip("/") in ("", "/v1"))
    ):
        family = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model or "")
        if family in OPENAI:
            route, levels, default, native = OPENAI[family]
            param = "reasoning.effort" if route == "responses" else "reasoning_effort"
            return Capability(model, "supported" if levels else "unsupported", route, levels,
                              default, native, param if levels else None, "openai_model_card")
    return Capability(model)


def value(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def count(n):
    return n if type(n) is int and n >= 0 else None


def observe(row, response, *, chat=False):
    usage = value(response, "usage")
    if usage:
        i, o = ("prompt_tokens", "completion_tokens") if chat else ("input_tokens", "output_tokens")
        row.update(input_tokens=count(value(usage, i)), output_tokens=count(value(usage, o)),
                   cached_tokens=count(value(value(usage, i + "_details"), "cached_tokens")),
                   reasoning_tokens=count(value(value(usage, o + "_details"), "reasoning_tokens")))
    effort = value(response, "reasoning_effort") if chat else value(value(response, "reasoning"), "effort")
    if effort in ("none", "minimal", *LEVELS):
        row["effective"] = effort
    model = value(response, "model")
    if isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]+", model):
        row["reported_model"] = model


def price(row):
    # Standard text estimate in USD. Reasoning is already included in output.
    rates = {"gpt-6-luna": (.10, .01, .50), "gpt-6.1-terra": (1, .05, 5),
             "gpt-6.1-sol": (2, .10, 10), "gpt-6-astra": (10, 1, 50),
             "gpt-6.3-astra": (8, .4, 40)}
    if row["evidence"] != "openai_model_card" or row["model"] not in rates:
        return
    a, b, c = rates[row["model"]]
    row["cost_basis"] = dict(usd_per_million=[a, b, c], tier="standard_text", date="2026-12-15")
    i, k, o = (row[key] for key in ("input_tokens", "cached_tokens", "output_tokens"))
    if None not in (i, k, o) and k <= i <= 272000:
        row["estimated_usd"] = round(((i-k)*a + k*b + o*c)/1e6, 10)


@dataclass
class ReasoningTurn:
    requested: str | None = None
    source: str = "default"
    requests: list = field(default_factory=list)
    pending: list = field(default_factory=list, repr=False)
    started: float = field(default_factory=time.monotonic)
    decision: tuple | None = None

    def begin(self, cap, messages=(), tools=None):
        level = cap.default if self.requested is None else self.requested
        policy = reason = None
        if level == "auto" and cap.auto_policy == "qwen38-r4-v1":
            policy = cap.auto_policy
            if self.decision is None:
                # Only classify the task. Never inspect or persist tool result content.
                latest = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
                if isinstance(latest, list):
                    latest = " ".join(b.get("text", "") for b in latest if isinstance(b, dict))
                if re.search(r"多步|逐步|推導|排列|相依|multi.step|derive|dependencies", str(latest), re.I):
                    self.decision = ("medium", "multi_step")
                elif isinstance(tools, list) and tools:
                    self.decision = ("low", "tool")
                else:
                    self.decision = ("low", "baseline")
            level, reason = self.decision
        valid = self.source != "settings_unavailable" and (level is None or isinstance(level, str) and level in cap.levels)
        mapped = {"on": True, "off": False}.get(level, level) if valid else None
        row = dict(model=cap.model, route=cap.route, capability=cap.status, evidence=cap.evidence,
                   policy=policy, decision=reason, source=self.source, parameter=cap.parameter,
                   requested=self.requested if self.requested in (None, "auto", "minimal", "none", "on", "off", *LEVELS) else "invalid",
                   mapped=mapped, sent=None, effective=None, reported_model=None,
                   input_tokens=None, cached_tokens=None, output_tokens=None, reasoning_tokens=None,
                   first_text_ms=None, elapsed_ms=None, cost_basis=None, estimated_usd=None,
                   status="pending" if valid else "rejected")
        self.requests.append(row)
        return row

    def receipt(self, state, tools=()):
        self.pending.clear()
        return dict(requests=self.requests, status=state, tools=list(tools),
                    elapsed_ms=round((time.monotonic()-self.started)*1000, 2))


def role_turn(actor, model, override=None):
    import os
    from kuro_launcher.config import read_reasoning
    if override is not None:
        return ReasoningTurn(override, "override")
    path = os.environ.get("KURO_LAUNCHER_SETTINGS_FILE")
    from loguru import logger
    import yaml
    try:
        default = read_reasoning(path, actor, model)["preference"] if path else None
    except (OSError, ValueError, yaml.YAMLError, AttributeError):
        logger.warning("Role reasoning settings unavailable")
        if model:
            return ReasoningTurn(None, "settings_unavailable")
        default = None
    return ReasoningTurn(default, "role" if default else "default")


async def public_capability(context):
    llm = getattr(getattr(context, "agent_engine", None), "_llm", None)
    cap = getattr(llm, "reasoning_capability", None)
    if isinstance(cap, Capability) and hasattr(llm, "discover_reasoning"):
        cap = await llm.discover_reasoning()
    return cap.public() if isinstance(cap, Capability) else {"status": "unknown", "levels": []}


def completion(llm, turn, *args, **kwargs):
    if turn is not None and isinstance(getattr(llm, "reasoning_capability", None), Capability):
        return llm.chat_completion(*args, **kwargs, reasoning=turn)
    if turn is not None and (turn.requested is not None or turn.source == "settings_unavailable"):
        from .openai_compatible_llm import ProviderFailure
        async def refused():
            turn.begin(Capability(getattr(llm, "model", "")))
            yield ProviderFailure("此模型推理能力未知，未送出請求。", "reasoning_unavailable")
        return refused()
    return llm.chat_completion(*args, **kwargs)
