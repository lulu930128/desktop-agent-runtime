"""Installed Ollama models for Web turns. The endpoint is owned by the desktop."""
import asyncio
import re
import time

import httpx

from kuro_launcher.local_chat_models import CONTEXT, ORIGIN, WORK_CONTEXT, gpu_layers
from ..agent.stateless_llm.ollama_llm import OllamaLLM, ollama_capability
from .records import expect

PREFERRED = "qwen3.5:9b-q4_K_M"


def identity(name):
    return "ollama:" + name.replace("/", "::")


async def discover(*, target=None):
    """Interactive lists tolerate individual failures. A job needs evidence for its exact tag."""
    async with httpx.AsyncClient(base_url=ORIGIN, trust_env=False, follow_redirects=False, timeout=4) as client:
        reply = await client.get("/api/tags")
        reply.raise_for_status()
        models = reply.json()["models"]
        if not isinstance(models, list):
            raise ValueError("invalid_catalog")
        installed = [v for v in models if isinstance(v, dict) and isinstance(v.get("name"), str)
                     and v["name"] and not v.get("remote_model") and not v.get("remote_host")
                     and type(v.get("size")) is int and v["size"] > 0
                     and isinstance(v.get("digest"), str) and re.fullmatch("[0-9a-f]{64}", v["digest"])]
        if target is not None:
            installed = [v for v in installed if identity(v["name"]) == target]
            if len(installed) > 1:
                raise ValueError("ambiguous_catalog")
        async def describe(v):
            name = v["name"]
            item = dict(id=identity(name), name=name, provider="ollama", levels=[], default=None,
                        status="unknown", selectable=False)
            try:
                response = await client.post("/api/show", json={"model": name})
                response.raise_for_status()
                info = response.json()
                if not isinstance(info, dict) or not isinstance(info.get("capabilities"), list):
                    raise ValueError("invalid_capability")
                if "completion" not in info.get("capabilities", []):
                    return item
                param = re.search(r"(?m)^num_ctx\s+(\d+)\s*$", info.get("parameters", ""))
                item["contextDefault"] = max(CONTEXT.get(name, 0), int(param[1]) if param else 0)
                item["workContext"] = max(WORK_CONTEXT.get(name, 0), int(param[1]) if param else 0)
                cap = ollama_capability(name, ORIGIN, info, v["digest"])
                if cap.status == "unknown" and "thinking" not in info["capabilities"]:
                    item.update(status="unsupported", selectable=True)
                else:
                    levels = list(cap.levels)
                    if name == "qwen3.8:latest" and v["digest"].startswith("aaee06c39dcf2437") and {"low","medium"} <= set(levels):
                        levels.insert(0, "auto")
                    item.update(status=cap.status, selectable=cap.status != "unknown", levels=levels,
                                providerDefault=cap.provider_default, evidence=cap.evidence)
            except (httpx.HTTPError, ValueError, TypeError):
                if target is not None:
                    raise
            return item
        return await asyncio.gather(*(describe(v) for v in installed))


async def catalog(llm):
    lock = getattr(llm, "_workspace_ollama_lock", None)
    if lock is None:
        lock = llm._workspace_ollama_lock = asyncio.Lock()
    async with lock:
        cached = getattr(llm, "_workspace_ollama_models", None)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            models = await discover()
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            models = []
        llm._workspace_ollama_models = (time.monotonic() + (30 if models else 4), models)
        return models


def candidates(items, preferred):
    available = [m for m in items if m.get("provider") == "ollama" and m["selectable"]]
    return sorted(available, key=lambda m: (m["id"] != preferred, m["name"] != PREFERRED, m["name"]))


async def initialize(item, stack):
    from ..agent.stateless_llm.local_model import local_digest
    llm = OllamaLLM(item["name"], ORIGIN + "/v1", unload_at_exit=False)
    llm.client.max_retries = 0
    stack.push_async_callback(llm.client.close)
    # This client belongs to one workspace turn. Native continuation data must
    # never enter shared agent memory, provider receipts, history or logs.
    llm.workspace_replies = {}
    stack.callback(llm.workspace_replies.clear)
    llm.require_local("ollama_llm")
    digest = await local_digest(llm._loopback_client, llm._local_catalog, llm.model)
    expect(digest, "MODEL_UNAVAILABLE")
    before = await llm.running_model()
    budget = max(item.get("contextDefault", CONTEXT.get(item["name"], 0)), (before or {}).get("context_length", 0))
    llm.workspace_options = {"num_ctx": budget} if budget else {}
    # Ollama's empty generate request loads weights before any conversation is dispatched.
    start = time.monotonic()
    res = await llm._loopback_client.post(ORIGIN + "/api/generate",
        json={"model": llm.model, "stream": False, "options": {**llm.workspace_options, **gpu_layers(digest, budget, getattr(llm, "other_vram", 0))}}, timeout=300)
    res.raise_for_status()
    expect(res.json().get("done") is True, "MODEL_UNAVAILABLE")
    llm.workspace_load = dict(preload_ms=round((time.monotonic()-start)*1000))
    if before != {}:
        llm.workspace_load["was_loaded"] = before is not None
    llm.reasoning_capability = await llm.discover_reasoning()
    if item["status"] == "unsupported":
        from ..agent.stateless_llm.reasoning import Capability
        llm.reasoning_capability = Capability(llm.model, "unsupported", "ollama", evidence="ollama_show")
    expect(item["status"] == "unsupported" or llm.reasoning_capability.status == "supported", "MODEL_UNAVAILABLE")
    return llm
