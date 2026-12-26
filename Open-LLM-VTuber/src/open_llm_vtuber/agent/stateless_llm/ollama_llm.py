import atexit
from contextlib import aclosing, contextmanager
import json
import re
from uuid import uuid4
from .reasoning import capability, count
from ...mcpp.types import ToolCallObject
import requests
import httpx
from urllib.parse import urlsplit
from loguru import logger
from .openai_compatible_llm import AsyncLLM, ProviderFailure


class ChatProgress:
    """Only counts and fixed stage labels may cross into the public stream."""
    def __init__(self, turn, row):
        self.emit = getattr(turn, "public_activity", None)
        self.number = len(getattr(turn, "requests", ()))
        self.paged = getattr(turn, "paged_results", 0)
        self.row = row
        self.last = None
        self.generated = 0
        self.at = 0

    @contextmanager
    def waiting(self, shared):
        """Refresh a stalled prefill without inventing provider progress."""
        import asyncio
        if not self.emit:
            yield
            return
        loop = asyncio.get_running_loop()
        start = loop.time()
        def tick():
            nonlocal timer
            if self.last not in ("讀取上下文", "擴大上下文", "等待首段輸出"):
                return
            self.wait_seconds = round(loop.time() - start)
            self.shared = shared
            self.update("等待首段輸出")
            timer = loop.call_later(5, tick)
        timer = loop.call_later(5, tick)
        try:
            yield
        finally:
            timer.cancel()

    def update(self, stage, fragment="", *, final=False):
        import time
        self.generated += len(fragment.encode("ascii", "ignore")) + 4 * sum(not c.isascii() for c in fragment)
        now = time.monotonic()
        if not self.emit or (self.last == stage and not final and now - self.at < 1):
            return
        self.last, self.at = stage, now
        local = self.row.get("local", {})
        window = local.get("requested_context")
        if not window:
            return
        actual = final and self.row.get("input_tokens") is not None
        used = ((self.row["input_tokens"] + (self.row.get("output_tokens") or 0)) if actual
                else local["estimated_input"] + (self.generated + 3) // 4)
        info = f"第 {self.number} 輪 · 上下文 {'' if actual else '約 '}{used:,} / {window:,} tokens（{used/window:.0%}）"
        if stage == "等待首段輸出":
            info += f" · 本輪已等 {self.wait_seconds} 秒"
            if self.shared:
                info += " · 本輪開始時有其他模型占用顯存"
        if self.paged:
            info += f" · 已整理 {self.paged} 筆結果"
        self.emit(stage, info)


def estimate_chat(payload):
    """Estimate mixed CJK/text including native thinking and tools, excluding image bytes."""
    def tokens(text):
        # More conservative for CJK than the historic per-section chars/3 metric.
        ascii_count = len(text.encode("ascii", "ignore"))
        return (ascii_count + 3) // 4 + len(text) - ascii_count

    size = 0
    for msg in payload["messages"]:
        size += 12 + tokens(msg.get("content") or "") + tokens(msg.get("thinking") or "")
        size += 1024 * len(msg.get("images", ()))
        if msg.get("tool_calls"):
            size += tokens(json.dumps(msg["tool_calls"], ensure_ascii=False))
    if payload.get("tools"):
        size += tokens(json.dumps(payload["tools"], ensure_ascii=False))
    return size


def local_error(row, data):
    # Ollama errors can quote the entire prompt, template, arguments or paths.
    message = data.get("error") if isinstance(data, dict) else None
    code = data.get("code") if isinstance(data, dict) else None
    if isinstance(message, dict):
        code, message = message.get("code"), message.get("message")
    text = message.casefold() if isinstance(message, str) else ""
    if code in ("context_length_exceeded", "model_not_found", "invalid_request", "out_of_memory", "invalid_tool_schema"):
        row["ollama_code"] = code
    patterns = (
        ("context_length", ("context length", "context window", "input length", "prompt too long")),
        ("tool_schema", ("cannot unmarshal", "invalid schema", "tool schema")),
        ("unsupported_tools", ("does not support tools", "doesn't support tools")),
        ("thinking_option", ("think value", "thinking level", "does not support thinking")),
        ("template", ("template", "jinja")),
        ("memory", ("out of memory", "requires more system memory", "unable to allocate")),
        ("model_unavailable", ("not found", "failed to load model")),
    )
    row["ollama_error"] = next((code for code, phrases in patterns if any(p in text for p in phrases)), "provider_error")
    for literal in ("the prompt is longer than the context length currently available to the model; shorten the prompt, adjust the context length in settings, or use a model with a longer context length",
                    "the input length exceeds the context length", "input length exceeds context length",
                    "the prompt is longer than the context length", "context length exceeded"):
        if text == literal:
            row["ollama_message"] = literal
    if row.get("ollama_code") and "ollama_message" not in row:
        row["ollama_message"] = row["ollama_code"]
    if code == "context_length_exceeded" or row["ollama_error"] == "context_length":
        row["ollama_error"] = "context_length"
        return ProviderFailure("本機模型的上下文不足，無法完整讀取本次內容。", "local_response")
    return ProviderFailure("本機模型拒絕請求。", "local_response")


# These two locally imported GGUFs support boolean think but /show
# omits its values. Never infer the same contract for a different tag/digest.
BOOLEAN_IMPORTS = {
    "qwen38-27b-iq3s:latest": "85af69ec2fde013a",
    "qwen38-27b-q3kxl:latest": "40f7bf97fac3ea9f",
}


def ollama_capability(model, endpoint, info, digest):
    from dataclasses import replace
    thinking = info.get("thinking")
    if (thinking is None and "thinking" in info.get("capabilities", ())
            and digest and BOOLEAN_IMPORTS.get(model) == digest[:16]):
        cap = capability("ollama_llm", model, endpoint, thinking={"values": [False, True]})
        return replace(cap, evidence="ollama_local_probe")
    return capability("ollama_llm", model, endpoint, thinking=thinking)


class OllamaLLM(AsyncLLM):
    ollama_provider = True

    def __init__(
        self,
        model: str,
        base_url: str,
        llm_api_key: str = "z",
        organization_id: str = "z",
        project_id: str = "z",
        temperature: float = 1.0,
        keep_alive: float = -1,
        unload_at_exit: bool = True,
    ):
        self.keep_alive = keep_alive
        self.unload_at_exit = unload_at_exit
        self.cleaned = False
        super().__init__(
            model=model,
            base_url=base_url,
            llm_api_key=llm_api_key,
            organization_id=organization_id,
            project_id=project_id,
            temperature=temperature,
        )
        # Local instances are shared by the desktop. Let the server own loading
        # and lifetime via its compatible endpoint, without side-channel HTTP.
        if urlsplit(base_url).hostname in {"127.0.0.1", "::1"}:
            self.unload_at_exit = False
            return
        try:
            # preload model
            logger.info("Preloading model for Ollama")
            # Send the POST request to preload model
            logger.debug(
                requests.post(
                    base_url.replace("/v1", "") + "/api/chat",
                    json={
                        "model": model,
                        "keep_alive": keep_alive,
                    },
                )
            )
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Failed to preload model: {e}")
            logger.critical(
                "Fail to connect to Ollama backend. Is Ollama server running? Try running `ollama list` to start the server and try again.\nThe AI will repeat 'Error connecting chat endpoint' until the server is running."
            )
        except Exception as e:
            logger.error(f"Failed to preload model: {e}")
        # If keep_alive is less than 0, register cleanup to unload the model
        if unload_at_exit:
            atexit.register(self.cleanup)

    async def discover_reasoning(self):
        unknown = capability("ollama_llm", self.model, self.base_url)
        if not getattr(self, "_local_catalog", None):
            return unknown
        try:
            result = await self._loopback_client.post(
                self._local_catalog.removesuffix("/tags") + "/show", json={"model": self.model})
            result.raise_for_status()
            data = result.json()
            digest = None
            if self.model in BOOLEAN_IMPORTS:
                from .local_model import local_digest
                digest = await local_digest(self._loopback_client, self._local_catalog, self.model)
            cap = ollama_capability(self.model, self.base_url, data, digest)
            if self.model == "qwen3.8:latest" and {"low", "medium"} <= set(cap.levels):
                from dataclasses import replace
                from .local_model import local_digest
                digest = await local_digest(self._loopback_client, self._local_catalog, self.model)
                if digest == "aaee06c39dcf2437":
                    return replace(cap, auto_policy="qwen38-r4-v1")
            return cap
        except (httpx.HTTPError, ValueError, AttributeError):
            return unknown

    @staticmethod
    def _metrics(row, data):
        row.update(input_tokens=count(data.get("prompt_eval_count")), output_tokens=count(data.get("eval_count")),
                   eval_ns=count(data.get("eval_duration")), load_ns=count(data.get("load_duration")))

    def prompt_budget(self, history, tools, system):
        # Same character-count heuristic as character_memory_retriever.estimate_tokens.
        parts = getattr(self, "workspace_prompt", {})
        def chars(message):
            # Count text/structured calls only; base64 bytes have no text-token meaning.
            return len(message.get("content") or "") + (len(json.dumps(message["tool_calls"], ensure_ascii=False))
                        if message.get("tool_calls") else 0)
        messages = history[1:] if system else history
        past = parts.get("history_count", 0)
        user = next((i for i, m in enumerate(messages) if i >= past and m["role"] == "user"
                     and i == parts.get("user_index")), None)
        counts = {k: parts[k] for k in ("persona", "memory", "directory") if k in parts}
        counts["instructions"] = max(0, len(system or "") - sum(counts.values()))
        counts["schemas"] = len(json.dumps(tools, ensure_ascii=False)) if tools else 0
        if "user_index" in parts:
            counts["history"] = sum(map(chars, messages[:past]))
            counts["input"] = chars(messages[user]) if user is not None else 0
            counts["continuation"] = sum(map(chars, messages[past:])) - counts["input"]
        return {"estimate": {k: max(1, v // 3) if v else 0 for k,v in counts.items()},
                **{k:parts[k] for k in ("persona_loaded","memory_recalled","directory_count") if k in parts}}

    async def running_model(self):
        # An empty dict means the observation failed; None means confirmed absent.
        try:
            self.other_vram = 0
            response = await self._loopback_client.get(self._local_catalog.removesuffix("/tags") + "/ps", timeout=3)
            response.raise_for_status()
            models = response.json()["models"]
            if hasattr(self, "workspace_replies"):
                occupied = sum(m["size_vram"] for m in models if m.get("name") != self.model
                               and type(m.get("size_vram")) is int)
                self.other_vram = occupied
            return next((m for m in models if m.get("name") == self.model), None)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
            return {}

    async def _ollama_stream(self, messages, system, tools, row, turn=None):
        """Native think values only after /show and local catalog verification."""
        history = [dict(role="system", content=system)] if system else []
        names = {}
        native = getattr(self, "workspace_replies", None)
        restored = False
        for original in messages:
            message = dict(original)
            if isinstance(message.get("content"), list):
                texts, images = [], []
                for block in message["content"]:
                    if block["type"] == "text":
                        texts.append(block["text"])
                    elif block["type"] == "image_url" and block["image_url"]["url"].startswith("data:image/"):
                        images.append(block["image_url"]["url"].split(",", 1)[1])
                    else:
                        yield ProviderFailure("本機模型不支援此訊息格式。", "local_input")
                        return
                message["content"] = "\n".join(texts)
                if images:
                    message["images"] = images
            if message.get("tool_calls"):
                calls = []
                for call in message["tool_calls"]:
                    fn = dict(call["function"])
                    names[call["id"]] = fn["name"]
                    if isinstance(fn["arguments"], str):
                        fn["arguments"] = json.loads(fn["arguments"])
                    calls.append(dict(function=fn))
                key = tuple(call["id"] for call in message["tool_calls"])
                if native is not None and key in native:
                    message = dict(native[key])
                    restored = True
                else:
                    message.update(tool_calls=calls, content=message.get("content") or "")
            if message.get("role") == "tool":
                message["tool_name"] = names.get(message.pop("tool_call_id", None), message.get("name", ""))
            history.append(message)
        payload = dict(model=self.model, messages=history, stream=True)
        if row["mapped"] is not None:
            payload["think"] = row["mapped"]
        if self.temperature is not None:
            payload["options"] = dict(temperature=self.temperature)
        if hasattr(self, "desktop_context"):
            payload.setdefault("options", {})["num_ctx"] = self.desktop_context
            payload.update(truncate=False, shift=False)
        if hasattr(self, "workspace_options"):
            payload.update(truncate=False, shift=False)
            payload.setdefault("options", {}).update(self.workspace_options)
            info = row["local"] = dict(self.workspace_load)
            self.workspace_load = {}
            running = await self.running_model()
            if running:
                for key in ("size", "size_vram", "context_length"):
                    if type(running.get(key)) is int:
                        info[key] = running[key]
            schemas = tools if isinstance(tools, list) else []
            info["schema_count"] = len(schemas)
            info["native_tool_context"] = restored
            info.update(self.prompt_budget(history, schemas, system))
        if isinstance(tools, list) and tools:
            payload["tools"] = tools
        progress = ChatProgress(turn, row)
        options = payload.get("options", {})
        current = options.get("num_ctx", 0)
        managed = bool(current) and payload.get("truncate") is False
        if managed:
            from kuro_launcher.local_chat_models import chat_window, gpu_layers
            required = estimate_chat(payload) + 2048
            if required > chat_window(self.model, current, required):
                # Remove only replayed reasoning in transport copies, never persona or calls.
                for item in history:
                    if item.get("role") == "assistant" and item.get("tool_calls"):
                        item.pop("thinking", None)
                required = estimate_chat(payload) + 2048
            options["num_ctx"] = chat_window(self.model, current, required)
            if "local" in row:
                row["local"].update(estimated_input=required - 2048, reserve=2048, paged_results=progress.paged)

        while True:
            window = options.get("num_ctx", 0)
            if managed:
                digest = getattr(self, "local_evidence", {}).get("digest")
                options.update(gpu_layers(digest, window, getattr(self, "other_vram", 0)))
                if "local" in row:
                    row["local"]["requested_context"] = window
            retry = False
            progress.update("讀取上下文" if window == current else "擴大上下文")
            async with aclosing(self._waiting_stream(payload, row, progress)) as stream:
                async for event in stream:
                    # Only an HTTP rejection before streaming is replayable.
                    if (managed
                            and isinstance(event, ProviderFailure) and row.get("http_status") == 400
                            and row.get("ollama_error") == "context_length"):
                        larger = chat_window(self.model, window, window + 1)
                        if larger > window:
                            options["num_ctx"] = larger
                            for key in ("ollama_error", "ollama_message", "ollama_code", "http_status"):
                                row.pop(key, None)
                            if "local" in row:
                                row["local"].setdefault("rejected_contexts", []).append(window)
                            retry = True
                            break
                    yield event
            if not retry:
                return

    async def _waiting_stream(self, payload, row, progress):
        with progress.waiting(bool(getattr(self, "other_vram", 0))):
            async with aclosing(self._stream_request(payload, row, progress)) as stream:
                async for event in stream:
                    yield event

    async def _stream_request(self, payload, row, progress):
        native = getattr(self, "workspace_replies", None)
        calls = []
        has_text = False
        native_calls, text_parts, thinking_parts = [], [], []
        async with self._loopback_client.stream(
                "POST", self._local_catalog.removesuffix("/tags") + "/chat",
                json=payload, timeout=self.client.timeout) as response:
            row["sent"] = row["mapped"]
            row["http_status"] = response.status_code
            if response.is_success and "local" in row and row["local"].get("requested_context"):
                # A workspace client belongs to this turn only. Reuse growth for later tool calls.
                self.workspace_options["num_ctx"] = row["local"]["requested_context"]
            if response.is_success and "local" in row and (
                    row["local"].get("requested_context") != row["local"].get("context_length")):
                running = await self.running_model()
                for key in ("size", "size_vram", "context_length"):
                    row["local"].pop(key, None)
                    if running and type(running.get(key)) is int:
                        row["local"][key] = running[key]
            if not response.is_success:
                await response.aread()
                try:
                    failed = response.json()
                except ValueError:
                    failed = {}
                if (response.status_code == 400 and isinstance(failed, dict)
                        and re.fullmatch(r"request \(\d+ tokens\) exceeds the available context size "
                                         r"\(\d+ tokens\), try increasing it", str(failed.get("error", "")))):
                    failed = {"code": "context_length_exceeded"}
                yield local_error(row, failed)
                return
            async for line in response.aiter_lines():
                data = json.loads(line)
                if data.get("error"):
                    yield local_error(row, data)
                    return
                message = data.get("message") or {}
                if message.get("thinking"):
                    progress.update("正在思考", message["thinking"])
                if message.get("content"):
                    progress.update("正在回覆", message["content"])
                if message.get("tool_calls"):
                    progress.update("準備使用工具")
                if native is not None:
                    if message.get("thinking"):
                        thinking_parts.append(message["thinking"])
                    if message.get("content"):
                        text_parts.append(message["content"])
                    native_calls.extend(message.get("tool_calls") or [])
                if message.get("content"):
                    has_text |= bool(message["content"].strip())
                    yield message["content"]
                for call in message.get("tool_calls") or []:
                    fn = call["function"]
                    calls.append(ToolCallObject.from_dict(dict(
                        index=len(calls), type="function", id=call.get("id") or uuid4().hex,
                        function=dict(name=fn["name"], arguments=json.dumps(fn["arguments"], ensure_ascii=False)))))
                if data.get("done") is True:
                    self._metrics(row, data)
                    progress.update("準備使用工具" if calls else "整理回覆", final=True)
                    if data.get("model") == self.model:
                        row["reported_model"] = self.model
                    if data.get("done_reason") != "stop":
                        row["continuable"] = data.get("done_reason") == "length" and not calls and has_text
                        row["status"] = "truncated"
                        yield ProviderFailure("本機模型未完成回覆。", "local_context")
                    elif calls:
                        if native is not None:
                            assistant = dict(role="assistant", content="".join(text_parts), tool_calls=native_calls)
                            if thinking_parts:
                                assistant["thinking"] = "".join(thinking_parts)
                            native[tuple(call.id for call in calls)] = assistant
                        row["status"] = "tool_requested"
                        yield calls
                    elif hasattr(self, "workspace_options") and not has_text:
                        row["status"] = "failed"
                        row["ollama_error"] = "empty_response"
                        yield ProviderFailure("本機模型未傳回正文或工具呼叫。", "local_empty_response")
                    else:
                        row["status"] = "completed"
                    return
        row["status"] = "interrupted"
        yield ProviderFailure("本機模型串流中斷。", "connection")

    async def _ollama_work(self, messages, system, row):
        """A complete research result must see the supplied notes and citations.

        Called only after validating the local model against this same catalog.
        The compatible chat endpoint may silently drop input at its context limit.
        """
        options = {}
        if self.temperature is not None:
            options["temperature"] = self.temperature
        if getattr(self, "work_num_ctx", None) is not None:
            options["num_ctx"] = self.work_num_ctx
        payload = dict(model=self.model, stream=False, options=options, format=self.response_schema,
                       messages=([dict(role="system", content=system)] if system else []) + list(messages),
                       truncate=False, shift=False)
        row["route"] = "ollama"
        if "num_ctx" in options:
            row["requested_context"] = options["num_ctx"]
        if row["mapped"] is not None:
            payload["think"] = row["mapped"]
        invalid = ProviderFailure("本機研究模型未回傳完整結果。", "local_response")
        try:
            reply = await self._loopback_client.post(
                self._local_catalog.removesuffix("/tags") + "/chat",
                json=payload, timeout=self.client.timeout,
            )
            row["sent"] = row["mapped"]
            row["http_status"] = reply.status_code
            data = reply.json()
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            row.update(status="rejected", ollama_error="connection_before_dispatch")
            failure = ProviderFailure("本機研究模型連線未建立。", "connection")
            failure.model_rejected = True
            return failure
        except httpx.HTTPError:
            row["ollama_error"] = "delivery_unknown"
            return ProviderFailure("本機研究模型連線中斷。", "connection")
        except (ValueError, RecursionError):
            return invalid
        if not isinstance(data, dict):
            return invalid
        # Only an explicit pre-generation rejection permits shrinking and resubmitting.
        # A length stop may have consumed tokens. Never persist the provider's raw error.
        error = data.get("error")
        if error:
            local_error(row, data)
        if (reply.status_code == 400 and isinstance(error, str)
                and not any(k in data for k in ("message", "done_reason", "eval_count", "prompt_eval_count"))
                and re.fullmatch(r"request \(\d+ tokens\) exceeds the available context size "
                                 r"\(\d+ tokens\), try increasing it", error)):
            row.update(status="failed", http_status=400, ollama_error="context_length")
            return ProviderFailure("本機模型的輸入超過上下文容量。", "local_input_too_long")
        if data.get("done_reason") == "length" or "context length" in str(error).lower():
            if reply.is_success and data.get("done_reason") == "length":
                self._metrics(row, data)
            row["status"] = "truncated"
            return ProviderFailure("本機模型無法在目前的上下文中處理完整研究資料。", "local_context")
        message = data.get("message")
        if (not reply.is_success or data.get("error") or data.get("done") is not True
                or data.get("done_reason") != "stop" or not isinstance(message, dict)
                or message.get("role") != "assistant" or not isinstance(message.get("content"), str)):
            return invalid
        row["status"] = "completed"
        self._metrics(row, data)
        row["prompt_eval_ns"] = count(data.get("prompt_eval_duration"))
        if data.get("model") == self.model:
            row["reported_model"] = self.model
        if "num_ctx" in options and row.get("reported_model") == self.model:
            loaded = await self.running_model()
            if loaded:
                for key in ("size", "size_vram", "context_length"):
                    if type(loaded.get(key)) is int:
                        row[key] = loaded[key]
        return message["content"]

    def __del__(self):
        """Destructor to unload the model"""
        self.cleanup()

    def cleanup(self):
        """Clean up function to unload the model when exitting"""
        if not self.cleaned and self.unload_at_exit:
            logger.info(f"Ollama: Unloading model: {self.model}")
            # Unload the model
            # unloading is just the same as preload, but with keep alive set to 0
            logger.debug(
                requests.post(
                    self.base_url.replace("/v1", "") + "/api/chat",
                    json={
                        "model": self.model,
                        "keep_alive": 0,
                    },
                )
            )
            self.cleaned = True
