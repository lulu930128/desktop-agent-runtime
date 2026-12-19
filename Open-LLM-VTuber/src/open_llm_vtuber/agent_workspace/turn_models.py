"""Resolve Web choices from the same launcher bindings and native capability as Qt."""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from .records import expect
from ..agent.stateless_llm.reasoning import Capability, capability


def launcher(actor):
    from kuro_launcher.config import load_config
    from kuro_launcher.agent_profiles import read_agents
    path = os.environ.get("KURO_LAUNCHER_SETTINGS_FILE")
    if not path:
        return None, (), ()
    cfg = load_config(Path(path))
    return read_agents(cfg.root).get(actor), cfg.openai_models, cfg.openai_random_models


async def account_models(llm):
    """Metadata only. Share a bounded probe across calls for this exact client."""
    client = llm.client
    lock = getattr(llm, "_model_list_lock", None)
    if lock is None:
        lock = llm._model_list_lock = asyncio.Lock()
    async with lock:
        cached = getattr(llm, "_model_list_cache", None)
        if cached and cached[0] is client and cached[1] > time.monotonic():
            return cached[2:]
        try:
            page = await client.with_options(max_retries=0).models.list(timeout=10)
            names = frozenset([item.id async for item in page])
            stale = False
        except Exception:
            names = cached[2] if cached and cached[0] is client else None
            stale = True
        llm._model_list_cache = (client, time.monotonic() + (15 if stale else 300), names, stale)
        return names, stale


async def choices(actor, context, *, probe=True, local_source=False):
    from ..agent.stateless_llm.openai_compatible_llm import AsyncLLM
    llm = getattr(context.agent_engine, "_llm", None)
    current = getattr(llm, "model", None)
    local = getattr(context.config, "local_only", False)
    try:
        spec, configured, pool = await asyncio.to_thread(launcher, actor)
    except Exception:
        # A launcher failure must not silently bypass a saved Web selection.
        expect(local_source or local or not os.environ.get("KURO_LAUNCHER_SETTINGS_FILE"), "MODEL_UNAVAILABLE")
        spec, configured, pool = None, (), ()
    fixed = bool(local or (spec and (spec.local_only or spec.model))
                 or (local_source and hasattr(llm, "desktop_context")))
    endpoint = str(getattr(getattr(llm, "client", None), "base_url", ""))
    can_switch = bool(not fixed and configured and isinstance(llm, AsyncLLM) and endpoint)
    if not local_source and can_switch and hasattr(llm, "desktop_context"):
        from . import local_choices
        items = await local_choices.catalog(llm)
        return dict(current=local_choices.identity(current), fixed=False, reason="local",
                    models=items, managed=True, switchable=any(m["selectable"] for m in items))
    managed = bool(not local_source and can_switch and endpoint.rstrip("/") == "https://api.openai.com/v1")
    account, stale = await account_models(llm) if managed else (None, False)
    cap = getattr(llm, "reasoning_capability", None)
    if probe and hasattr(llm, "discover_reasoning"):
        try:
            cap = await llm.discover_reasoning()  # Owner's loopback client owns request timeouts.
        except Exception:
            cap = None
    items = []
    for name in dict.fromkeys([current, *(configured if can_switch else ())]):
        if not isinstance(name, str) or not name.strip():
            continue
        native = cap if name == current else capability("openai_compatible_llm", name, endpoint)
        if not isinstance(native, Capability) or native.model != name:
            native = Capability(name)
        levels = list(native.levels)
        if native.auto_policy:
            levels.insert(0, "auto")
        selectable = name == current or native.status != "unknown"
        if managed:
            selectable = bool(not stale and account and name in account and name in configured and native.status != "unknown")
        items.append(dict(id=name, provider="openai" if endpoint.rstrip("/") == "https://api.openai.com/v1" else "ollama" if local else "configured", name=name, selectable=selectable,
                          status=native.status, levels=levels, default=native.default,
                          providerDefault=native.provider_default, evidence=native.evidence))
    reason = "local" if local or (spec and spec.local_only) else "fixed" if fixed else (
        "catalog_unavailable" if not configured else "provider" if not can_switch else None)
    if stale:
        reason = "account_unavailable" if account is None else "account_stale"
    if managed:
        from . import local_choices
        items.extend(await local_choices.catalog(llm))
    return dict(current=current, fixed=fixed, reason=reason, models=items, managed=managed,
                switchable=can_switch and any(m["selectable"] for m in items))


def check_model(catalog, model, level, *, continuing=False):
    item = next((m for m in catalog["models"] if m["id"] == model and m["selectable"]), None)
    expect(item is not None and item["status"] != "unknown", "MODEL_UNAVAILABLE")
    expect(level in (None, "default") or level in item["levels"], "MODEL_UNAVAILABLE")


def validate(args, config, catalog):
    version = args.get("settingsVersion")
    if "settingsVersion" in args:
        expect(isinstance(version, str) and version == config["version"], "CONFLICT")
    effective = config["effective"]
    if "turn" not in args:
        if catalog and catalog.get("managed"):
            check_model(catalog, effective["model"], effective["thinking"], continuing=True)
        return
    turn = args["turn"]
    expect(isinstance(turn, dict) and turn and turn.keys() <= {"model", "thinking"}
           and all(isinstance(v, str) and v.strip() == v and v for v in turn.values()), "INVALID")
    model = turn.get("model", effective["model"])
    level = turn.get("thinking", effective["thinking"])
    # An explicit model default bypasses any incompatible role effort for this turn.
    check_model(catalog, model, level, continuing=model == effective["model"])

async def prepare(original, settings, catalog, preferred, stack):
    """Initialize a client before dispatch. Generation and tools never enter the fallback loop."""
    from copy import copy
    import httpx
    from openai import AsyncOpenAI, APIError
    from . import local_choices
    from .records import WorkError

    wanted = settings["model"]
    item = next((m for m in catalog["models"] if m["id"] == wanted and m["selectable"]), None)
    expect(item, "MODEL_UNAVAILABLE")
    async def local_client():
        options = local_choices.candidates(catalog["models"], preferred.get("model"))
        if item["provider"] == "ollama":
            options = [item] + [m for m in options if m != item]
        for local in options:
            try:
                llm = await local_choices.initialize(local, stack)
            except (httpx.HTTPError, ValueError, WorkError):
                continue
            settings.update(provider="ollama", modelName=local["name"])
            if local["id"] != wanted:
                settings.setdefault("fallbackFrom", wanted)
                settings["model"] = local["id"]
                settings["thinking"] = preferred.get("thinking") if preferred.get("model") == local["id"] else "default"
                if settings["thinking"] not in local["levels"]:
                    settings["thinking"] = "default"
                settings["sources"].update(model="local_fallback", thinking="local_fallback")
            return llm
        raise WorkError("MODEL_UNAVAILABLE")

    if item["provider"] != "openai":
        return await local_client()
    from contextlib import aclosing
    from ..agent.stateless_llm.openai_compatible_llm import ProviderFailure
    llm = copy(original)
    if isinstance(original.client, AsyncOpenAI):
        llm.client = original.client.with_options(max_retries=0)
    llm.model = item["name"]
    llm.reasoning_capability = capability("openai_compatible_llm", llm.model, str(llm.client.base_url))
    llm._uses_responses = llm.reasoning_capability.route == "responses"
    settings.update(provider="openai", modelName=llm.model)
    stream = llm.chat_completion
    first = True
    async def routed(*args, **kwargs):
        nonlocal first, stream
        may_switch, first = first, False
        async with aclosing(stream(*args, **kwargs)) as events:
            async for event in events:
                if may_switch and isinstance(event, ProviderFailure) and getattr(event, "model_rejected", False):
                    break
                may_switch = False
                yield event
            else:
                return
        # Only a definitive HTTP rejection before a stream was created reaches here.
        local = await local_client()
        stream = local.chat_completion
        llm.model, llm.reasoning_capability = local.model, local.reasoning_capability
        reasoning = kwargs.get("reasoning")
        if reasoning is not None:
            reasoning.requested = None if settings["thinking"] == "default" else settings["thinking"]
            reasoning.source = "local_fallback"
        async with aclosing(stream(*args, **kwargs)) as events:
            async for event in events:
                yield event
    llm.chat_completion = routed
    return llm
