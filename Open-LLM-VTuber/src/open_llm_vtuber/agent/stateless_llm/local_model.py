"""Require local model evidence before sending any conversation to Ollama."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import httpx


def tag_endpoint(provider: str, url: str) -> str | None:
    endpoint = urlsplit(url)
    if provider != "ollama_llm" and endpoint.port != 11434:
        return None
    root = endpoint.path.rstrip("/").removesuffix("/v1")
    return endpoint._replace(path=root + "/api/tags", query="", fragment="").geturl()


async def local_digest(client: httpx.AsyncClient, endpoint: str, model: str) -> str | None:
    """Check the exact alias on each dispatch. Tags can change between turns.

    Uses the same direct loopback client as the completion, without SDK auth
    headers, user text, prompt, tools or history. Never pull or unload a model.
    """
    try:
        response = await client.get(endpoint)
        response.raise_for_status()
        data = response.json()
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            return None
        name = model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"
        matches = [row for row in models if isinstance(row, dict)
                   and (row.get("name") or row.get("model")) in {model, name}]
        if len(matches) != 1:
            return None
        tag = matches[0]
        digest, size = tag.get("digest"), tag.get("size")
        if (tag.get("remote_host") or tag.get("remote_model")
                or type(size) is not int or size <= 0
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            return None
        return digest[:16]
    except (httpx.HTTPError, ValueError, TypeError, RecursionError):
        return None
