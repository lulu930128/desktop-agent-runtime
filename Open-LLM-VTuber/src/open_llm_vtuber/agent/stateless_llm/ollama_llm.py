import atexit
import json
from uuid import uuid4
from .reasoning import capability, count
from ...mcpp.types import ToolCallObject
import requests
import httpx
from urllib.parse import urlsplit
from loguru import logger
from .openai_compatible_llm import AsyncLLM, ProviderFailure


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
            cap = capability("ollama_llm", self.model, self.base_url, thinking=data.get("thinking"))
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

    async def _ollama_stream(self, messages, system, tools, row):
        """Native think values only after /show and local catalog verification."""
        history = [dict(role="system", content=system)] if system else []
        names = {}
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
                message.update(tool_calls=calls, content=message.get("content") or "")
            if message.get("role") == "tool":
                message["tool_name"] = names[message.pop("tool_call_id")]
            history.append(message)
        payload = dict(model=self.model, messages=history, stream=True, think=row["mapped"])
        if self.temperature is not None:
            payload["options"] = dict(temperature=self.temperature)
        if isinstance(tools, list) and tools:
            payload["tools"] = tools
        calls = []
        async with self._loopback_client.stream(
                "POST", self._local_catalog.removesuffix("/tags") + "/chat",
                json=payload, timeout=self.client.timeout) as response:
            row["sent"] = row["mapped"]
            if not response.is_success:
                yield ProviderFailure("本機模型拒絕請求。", "local_response")
                return
            async for line in response.aiter_lines():
                data = json.loads(line)
                if data.get("error"):
                    yield ProviderFailure("本機模型回覆失敗。", "local_response")
                    return
                message = data.get("message") or {}
                if message.get("content"):
                    yield message["content"]
                for call in message.get("tool_calls") or []:
                    fn = call["function"]
                    calls.append(ToolCallObject.from_dict(dict(
                        index=len(calls), type="function", id=call.get("id") or uuid4().hex,
                        function=dict(name=fn["name"], arguments=json.dumps(fn["arguments"], ensure_ascii=False)))))
                if data.get("done") is True:
                    self._metrics(row, data)
                    if data.get("done_reason") != "stop":
                        row["status"] = "truncated"
                        yield ProviderFailure("本機模型未完成回覆。", "local_context")
                    elif calls:
                        row["status"] = "tool_requested"
                        yield calls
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
        if row["mapped"] is not None:
            payload["think"] = row["mapped"]
        invalid = ProviderFailure("本機研究模型未回傳完整結果。", "local_response")
        try:
            reply = await self._loopback_client.post(
                self._local_catalog.removesuffix("/tags") + "/chat",
                json=payload, timeout=self.client.timeout,
            )
            row["sent"] = row["mapped"]
            data = reply.json()
        except httpx.HTTPError:
            return ProviderFailure("本機研究模型連線中斷。", "connection")
        except (ValueError, RecursionError):
            return invalid
        if not isinstance(data, dict):
            return invalid
        if data.get("done_reason") == "length" or "context length" in str(data.get("error", "")).lower():
            row["status"] = "truncated"
            return ProviderFailure("本機模型無法在目前的上下文中處理完整研究資料。", "local_context")
        message = data.get("message")
        if (not reply.is_success or data.get("error") or data.get("done") is not True
                or data.get("done_reason") != "stop" or not isinstance(message, dict)
                or message.get("role") != "assistant" or not isinstance(message.get("content"), str)):
            return invalid
        row["status"] = "completed"
        self._metrics(row, data)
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
