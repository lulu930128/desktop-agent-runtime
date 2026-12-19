"""Description: This file contains the implementation of the `AsyncLLM` class.
This class is responsible for handling asynchronous interaction with OpenAI API compatible
endpoints for language generation.
"""

import re
import asyncio
import time
from contextlib import aclosing
from contextvars import ContextVar
from . import model_usage_meter as meter
from .reasoning import ReasoningTurn, capability, observe, price
from urllib.parse import urlsplit

import httpx
from typing import AsyncIterator, List, Dict, Any
from openai import (
    AsyncOpenAI,
    APIError,
    APIConnectionError,
    RateLimitError,
    NotGiven,
    NOT_GIVEN,
)
from loguru import logger

from .stateless_llm_interface import StatelessLLMInterface
from ...mcpp.types import ToolCallObject


# Scope transport observation to SDK create(), which completes before yielding the stream.
# No headers or content are retained. SDK versions without a retry counter remain unknown.
_meter_call = ContextVar("meter_sdk_call", default=None)


async def _meter_request(request):
    active = _meter_call.get()
    if active is None:
        return
    count = request.headers.get("x-stainless-retry-count", "")
    if not count.isdigit():
        return
    retry = int(count)
    row = active["row"]
    now = time.monotonic()
    if retry and active.get("retry") is not None and retry > active["retry"]:
        meter.spool(dict(id=row["meter_id"], at=row["meter_at"], platform="desktop-agent",
                         provider=row["meter_provider"], model=row["model"], kind="text",
                         retry=active["retry"], status="failed" if active["response_error"] else "interrupted",
                         elapsed_ms=round(1000*(now-active["start"]),2)))
        new = meter.start("desktop-agent",row["meter_provider"],row["model"],retry=retry)
        row.update(meter_id=new["id"], meter_at=new["at"],
                   meter_skip_ms=round(1000*(now-active["begin"]),2))
    row["meter_retry"] = retry
    active.update(retry=retry, start=now, response_error=False)


async def _meter_response(response):
    active = _meter_call.get()
    if active is not None:
        active["response_error"] = response.is_error


async def _metered_create(call, params, row):
    now = time.monotonic()
    token = _meter_call.set(dict(row=row, begin=now, start=now, response_error=False)
                            if "meter_id" in row else None)
    try:
        return await call(**params)
    finally:
        _meter_call.reset(token)


def _safe_failure_field(value: Any, field: str) -> str:
    """Accept bounded identifiers only, never stringify or truncate payloads."""
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        return "unknown"
    if any(token in value.lower() for token in ("sk-", "bearer", "http", "www.")):
        return "unknown"
    patterns = {
        "param": r"[a-zA-Z_][a-zA-Z_0-9]*(?:\[[0-9]{1,6}\]|\.[a-zA-Z_][a-zA-Z_0-9]*)*",
        "request_id": r"req_[a-zA-Z0-9_-]{1,100}",
    }
    return value if re.fullmatch(patterns.get(field, r"[a-z][a-z0-9_]{0,63}"), value, re.ASCII) else "unknown"


def _failure_value(source: Any, key: str) -> Any:
    return source.get(key) if isinstance(source, dict) else getattr(source, key, None)


class ProviderFailure(str):
    """Keep the public text stream compatible while carrying a typed failure."""
    def __new__(cls, message, code):
        value = super().__new__(cls, message)
        value.code = code
        return value

    def event(self):
        return dict(type="tool_call_status", tool_name="model", tool_id="model",
                    status="error", stage="provider", outcome="provider_error",
                    reason_code=self.code, content=str(self))


def _report_responses_failure(category: str, source: Any = None, *,
                              status: Any = None, request_id: Any = None,
                              reason: Any = None) -> str:
    """Emit safe metadata only, never raw exceptions, bodies or messages."""
    fields = {
        "category": category,
        "status": status if type(status) is int and 100 <= status <= 599 else "unknown",
        **{key: _safe_failure_field(_failure_value(source, key), key)
           for key in ("type", "code", "param")},
        "reason": _safe_failure_field(reason, "reason"),
    }
    if request_id is not None:
        fields["request_id"] = _safe_failure_field(request_id, "request_id")
    logger.bind(**fields).error("llm_api_failure " + " ".join(
        f"{key}={value}" for key, value in fields.items()))
    labels = {
        "connection": "無法連線至 LLM API", "rate_limit": "LLM API 請求受限",
        "api_error": "LLM API 請求失敗", "response.failed": "LLM 回覆失敗",
        "response.incomplete": "LLM 回覆未完成", "error": "LLM 串流失敗",
    }
    return ProviderFailure(f"{labels[category]}（status={fields['status']}, code={fields['code']}, "
            f"param={fields['param']}, reason={fields['reason']}）。請查看 Log。", category)


def _model_rejection(exc):
    return (getattr(exc, "status_code", None) in (400, 403, 404)
            and getattr(exc, "code", None) in ("model_not_found", "model_not_available", "model_access_denied"))


class AsyncLLM(StatelessLLMInterface):
    def __init__(
        self,
        model: str,
        base_url: str,
        llm_api_key: str = "z",
        organization_id: str = "z",
        project_id: str = "z",
        temperature: float = 1.0,
    ):
        """
        Initializes an instance of the `AsyncLLM` class.

        Parameters:
        - model (str): The model to be used for language generation.
        - base_url (str): The base URL for the OpenAI API.
        - organization_id (str, optional): The organization ID for the OpenAI API. Defaults to "z".
        - project_id (str, optional): The project ID for the OpenAI API. Defaults to "z".
        - llm_api_key (str, optional): The API key for the OpenAI API. Defaults to "z".
        - temperature (float, optional): What sampling temperature to use, between 0 and 2. Defaults to 1.0.
        """
        self.base_url = base_url
        self.model = model
        self.temperature = temperature
        self._usage = ContextVar("last_usage", default=None)
        self._legacy_pending = ContextVar("pending", default=())
        options = {}
        endpoint = urlsplit(base_url or "")
        if endpoint.hostname in {"127.0.0.1", "::1"}:
            # A local provider must not inherit cloud credentials, proxies or redirects.
            self._loopback_client = httpx.AsyncClient(trust_env=False, follow_redirects=False)
            options["http_client"] = self._loopback_client
            llm_api_key = llm_api_key or "local"
            organization_id = organization_id or ""
            project_id = project_id or ""
        self.client = AsyncOpenAI(
            **options,
            base_url=base_url,
            organization=organization_id,
            project=project_id,
            api_key=llm_api_key,
        )
        transport = getattr(self.client, "_client", None)
        if isinstance(transport, httpx.AsyncClient):
            transport.event_hooks["request"].append(_meter_request)
            transport.event_hooks["response"].append(_meter_response)
        self.support_tools = True
        self.reasoning_capability = capability("openai_compatible_llm", model, str(self.client.base_url))
        self._uses_responses = self.reasoning_capability.route == "responses"
        logger.info('Initialized AsyncLLM with the parameters; payload details omitted.')

    @staticmethod
    def _responses_content(content: Any, role: str) -> Any:
        """Convert Chat blocks only at the Responses boundary, preserving order."""
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            raise ValueError("Unsupported Responses message content shape")
        converted = []
        for block in content:
            kind = block.get("type") if isinstance(block, dict) else None
            if kind == "text":
                if role == "assistant":
                    converted.append({"type": "output_text", "text": block["text"],
                                      "annotations": []})
                else:
                    converted.append({"type": "input_text", "text": block["text"]})
            elif kind == "image_url":
                image = block["image_url"]
                converted.append({"type": "input_image", "image_url": image["url"],
                                  "detail": image.get("detail", "auto")})
            else:
                # Do not expose arbitrary type values or payloads in exceptions/logs.
                raise ValueError("Unsupported Responses content block type (unknown)")
        return converted

    @staticmethod
    def _responses_input(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Translate the agent's existing Chat messages to Responses items.

        Tool call IDs remain unchanged, so the existing MCP executor and
        conversation history can keep their Chat-style internal contract.
        """
        items = []
        for message in messages:
            role = message.get("role")
            if role == "assistant" and message.get("tool_calls"):
                if message.get("content"):
                    items.append({"role": "assistant", "content": AsyncLLM._responses_content(message["content"], role)})
                for tool in message["tool_calls"]:
                    function = tool.get("function") or {}
                    items.append({
                        "type": "function_call",
                        "call_id": tool["id"],
                        "name": function["name"],
                        "arguments": function["arguments"],
                    })
            elif role == "tool":
                output = message.get("content", "")
                if not isinstance(output, str):
                    import json
                    output = json.dumps(output, ensure_ascii=False)
                items.append({
                    "type": "function_call_output",
                    "call_id": message["tool_call_id"],
                    "output": output,
                })
            elif role in {"system", "developer", "user", "assistant"}:
                if message.get("content") is not None:
                    items.append({"role": role, "content": AsyncLLM._responses_content(message["content"], role)})
        return items

    @property
    def last_usage(self):
        return self._usage.get()

    @last_usage.setter
    def last_usage(self, value):
        self._usage.set(value)

    def _responses_input_with_reasoning(self, messages, turn):
        items = self._responses_input(messages)
        # Each batch belongs only to this turn. Replay once per matching batch.
        for ids, encrypted in turn.pending:
            for index, item in enumerate(items):
                if item.get("type") == "function_call" and item.get("call_id") in ids:
                    items[index:index] = encrypted
                    break
        return items

    async def _responses_completion(
        self,
        messages: List[Dict[str, Any]],
        system: str | None,
        tools: List[Dict[str, Any]] | NotGiven, turn, row,
    ) -> AsyncIterator[str | List[ToolCallObject]]:
        """Stream GPT-6 Responses events through the existing agent interface."""
        api_tools = []
        if tools is not NOT_GIVEN and tools is not None and self.support_tools:
            for tool in tools:
                function = tool.get("function", {})
                if not function.get("name"):
                    continue
                api_tools.append({
                    "type": "function",
                    "name": function["name"],
                    "description": function.get("description", ""),
                    "parameters": function.get("parameters", {"type": "object", "properties": {}}),
                    "strict": False,
                })

        params = {
            "model": self.model,
            "input": self._responses_input_with_reasoning(messages, turn),
            "stream": True,
            "store": False,
        }
        if row["mapped"] is not None:
            params["reasoning"] = {"effort": row["mapped"]}
        if api_tools:
            params["include"] = ["reasoning.encrypted_content"]
        if system:
            params["instructions"] = system
        # Set only on a dedicated work-step client. Chat, tool and Speech V3
        # streams retain their existing response protocol.
        if getattr(self, "response_schema", None):
            params["text"] = {"format": {"type": "json_schema", "name": "agent_contribution",
                                         "strict": True, "schema": self.response_schema}}
        if api_tools:
            params["tools"] = api_tools

        stream = None
        calls: dict[int, dict[str, Any]] = {}
        reasoning_items: list[dict[str, Any]] = []
        finished = False

        def update_call(index: int, item: Any) -> None:
            if getattr(item, "type", None) != "function_call":
                return
            row = calls.setdefault(index, {"name": "", "call_id": "", "arguments": ""})
            if getattr(item, "name", None):
                row["name"] = item.name
            if getattr(item, "call_id", None):
                row["call_id"] = item.call_id
            if isinstance(getattr(item, "arguments", None), str):
                row["arguments"] = item.arguments

        try:
            activity = getattr(turn, "public_activity", None)
            if activity:
                activity("provider_wait", "")
            if guard := getattr(turn,"before_submit",None):
                guard()
            stream = await _metered_create(self.client.responses.create, params, row)
            row["sent"] = row["mapped"]
            async for event in stream:
                kind = getattr(event, "type", "")
                if kind == "response.reasoning_summary_text.done":
                    if activity and isinstance(getattr(event, "text", None), str):
                        activity("provider_summary", event.text)
                elif kind == "response.output_text.delta":
                    if getattr(event, "delta", None):
                        yield event.delta
                elif kind == "response.completed":
                    finished = True
                    observe(row, getattr(event, "response", None))
                elif kind in {"response.output_item.added", "response.output_item.done"}:
                    item = getattr(event, "item", None)
                    update_call(getattr(event, "output_index", 0), item)
                    if kind == "response.output_item.done" and getattr(item, "type", None) == "reasoning":
                        value = item.model_dump(mode="json", exclude_none=True) if hasattr(item, "model_dump") else item
                        if isinstance(value, dict) and value.get("encrypted_content"):
                            reasoning_items.append({k: value[k] for k in ("type", "id", "encrypted_content") if k in value} | {"summary": []})
                elif kind == "response.function_call_arguments.delta":
                    index = getattr(event, "output_index", 0)
                    call_data = calls.setdefault(index, {"name": "", "call_id": "", "arguments": ""})
                    call_data["arguments"] += getattr(event, "delta", "")
                elif kind == "response.function_call_arguments.done":
                    index = getattr(event, "output_index", 0)
                    call_data = calls.setdefault(index, {"name": "", "call_id": "", "arguments": ""})
                    arguments = getattr(event, "arguments", None)
                    if isinstance(arguments, str):
                        call_data["arguments"] = arguments
                    update_call(index, getattr(event, "item", None))
                elif kind in {"response.failed", "response.incomplete", "error"}:
                    response = getattr(event, "response", None)
                    observe(row, response)
                    row["status"] = "truncated" if kind == "response.incomplete" else "failed"
                    # A top-level error event's type is the event discriminator,
                    # not the API error type. Only code/param are defined there.
                    metadata = ({key: getattr(event, key, None) for key in ("code", "param")}
                                if kind == "error" else _failure_value(response, "error"))
                    details = _failure_value(response, "incomplete_details")
                    yield _report_responses_failure(
                        kind, metadata, reason=_failure_value(details, "reason"))
                    return

            if calls:
                completed = []
                for index, call_data in sorted(calls.items()):
                    if not call_data["call_id"] or not call_data["name"]:
                        raise RuntimeError("Responses tool call lacks call_id or name")
                    completed.append(ToolCallObject.from_dict({
                        "index": index,
                        "id": call_data["call_id"],
                        "type": "function",
                        "function": {"name": call_data["name"], "arguments": call_data["arguments"]},
                    }))
                if finished:
                    if reasoning_items:
                        turn.pending.append(({call.id for call in completed}, reasoning_items))
                    row["status"] = "tool_requested"
                    yield completed
            if not finished:
                row["status"] = "interrupted"
                yield ProviderFailure("模型串流中斷，未取得完成回執。", "connection")
            elif not calls:
                row["status"] = "completed"
        except (APIConnectionError, RateLimitError, APIError) as exc:
            # Never downgrade the selected model or silently suppress tool support.
            category = ("connection" if isinstance(exc, APIConnectionError) else
                        "rate_limit" if isinstance(exc, RateLimitError) else "api_error")
            failure = _report_responses_failure(
                category, exc, status=getattr(exc, "status_code", None),
                request_id=getattr(exc, "request_id", None))
            failure.model_rejected = stream is None and _model_rejection(exc)
            yield failure
        finally:
            if stream is not None:
                await stream.close()

    def require_local(self, provider: str):
        """Installed by the model factory for explicit local-only actors."""
        from .local_model import tag_endpoint
        if not getattr(self, "_loopback_client", None):
            raise ValueError("local_agent_loopback_required")
        self._local_catalog = tag_endpoint(provider, self.base_url)
        self.local_evidence = dict(state="pending" if self._local_catalog else "loopback")

    async def chat_completion(self, messages, system=None, tools=NOT_GIVEN, *, reasoning=None):
        """One observation per provider call. Legacy direct callers retain task-local usage."""
        self.last_usage = None
        turn = reasoning if reasoning is not None else ReasoningTurn()
        if reasoning is None:
            turn.pending = list(self._legacy_pending.get())
            self._legacy_pending.set(())
        start = time.monotonic()
        cap = self.reasoning_capability
        if (turn.requested is not None or hasattr(self, "desktop_context")) and hasattr(self, "discover_reasoning"):
            cap = await self.discover_reasoning()
        row = turn.begin(cap, messages, tools)
        host = urlsplit(str(getattr(self, "base_url", "") or "")).hostname
        provider = ("ollama" if getattr(self, "ollama_provider", False) and host in ("localhost", "127.0.0.1", "::1")
                    else "openai" if host == "api.openai.com" else "unknown")
        event = meter.start("desktop-agent", provider, cap.model)
        row.update(meter_id=event["id"], meter_at=event["at"], meter_provider=provider)
        terminal = None
        try:
            if row["status"] == "rejected":
                message = ("無法讀取角色推理設定，未送出請求。" if turn.source == "settings_unavailable"
                           else "模型不支援此推理選項或能力未知，未送出請求。")
                terminal = ProviderFailure(message, "reasoning_unavailable")
            else:
                async with aclosing(self._generate(messages, system, tools, turn, row)) as stream:
                    async for item in stream:
                        # The agent stops iterating on a tool or error. Settle the
                        # request and close transport before handing it that event.
                        if isinstance(item, (ProviderFailure, list)) or item == "__API_NOT_SUPPORT_TOOLS__":
                            terminal = item
                            break
                        if isinstance(item, str) and item and row["first_text_ms"] is None:
                            row["first_text_ms"] = round((time.monotonic()-start)*1000, 2)
                        yield item
        except (asyncio.CancelledError, GeneratorExit):
            row["status"] = "cancelled"
            raise
        except (httpx.HTTPError, ConnectionError):
            row["status"] = "interrupted"
            terminal = ProviderFailure("模型串流中斷。", "connection")
        finally:
            if row["status"] == "pending":
                row["status"] = "failed"
            if reasoning is None and row["status"] == "tool_requested":
                self._legacy_pending.set(tuple(turn.pending))
            row["elapsed_ms"] = round((time.monotonic()-start)*1000, 2)
            price(row)
            event.update({k: row.get(k) for k in (*meter.METRICS, "status")})
            event.update(id=row["meter_id"], at=row["meter_at"], retry=row.get("meter_retry"))
            for key in ("elapsed_ms", "first_text_ms"):
                if event[key] is not None and row.get("meter_skip_ms"):
                    event[key] = round(max(0, event[key] - row["meter_skip_ms"]), 2)
            meter.spool(event)
            if row["input_tokens"] is not None and row["output_tokens"] is not None:
                self.last_usage = {k: row[k] for k in ("input_tokens", "output_tokens", "cached_tokens")}
                if row["reasoning_tokens"] is not None:
                    self.last_usage["reasoning_tokens"] = row["reasoning_tokens"]

        if terminal is not None:
            yield terminal

    async def _generate(self, messages, system, tools, turn, row):
        if getattr(self, "_local_catalog", None):
            from .local_model import local_digest
            self.local_evidence = dict(state="pending")
            digest = await local_digest(self._loopback_client, self._local_catalog, self.model)
            if not digest or (row.get("policy") and digest != "aaee06c39dcf2437"):
                self.local_evidence = dict(state="unverified")
                yield ProviderFailure("無法確認本機模型已安裝且在本機執行，未傳送對話。", "local_unverified")
                return
            self.local_evidence = dict(state="ollama_catalog", digest=digest)
            if getattr(self, "response_schema", None) and hasattr(self, "_ollama_work"):
                if guard := getattr(turn,"before_submit",None):
                    guard()
                yield await self._ollama_work(messages, system, row)
                return
        if row["route"] == "ollama" or self._uses_responses:
            source = (self._ollama_stream(messages, system, tools, row, turn) if row["route"] == "ollama"
                      else self._responses_completion(messages, system, tools, turn, row))
            async with aclosing(source):
                async for event in source:
                    yield event
            return

        stream = None
        # Tool call related state variables
        accumulated_tool_calls = {}

        try:
            # If system prompt is provided, add it to the messages
            messages_with_system = messages
            if system:
                messages_with_system = [
                    {"role": "system", "content": system},
                    *messages,
                ]
            logger.debug('Messages; payload details omitted.')

            available_tools = tools if self.support_tools else NOT_GIVEN

            params = dict(messages=messages_with_system, model=self.model, stream=True, tools=available_tools)
            if row["mapped"] is not None:
                params["reasoning_effort"] = row["mapped"]
            if row["evidence"] == "openai_model_card":
                params["stream_options"] = {"include_usage": True}
            if row["capability"] != "supported":
                params["temperature"] = self.temperature
            activity = getattr(turn, "public_activity", None)
            if activity:
                activity("provider_wait", "")
            if guard := getattr(turn,"before_submit",None):
                guard()
            stream = await _metered_create(self.client.chat.completions.create, params, row)
            row["sent"] = row["mapped"]
            finish = None
            async for chunk in stream:
                observe(row, chunk, chat=True)
                # Usage-only events carry no choice and do not terminate a call.
                if not chunk.choices:
                    continue
                finish = getattr(chunk.choices[0], "finish_reason", None) or finish
                if self.support_tools:
                    has_tool_calls = (
                        hasattr(chunk.choices[0].delta, "tool_calls")
                        and chunk.choices[0].delta.tool_calls
                    )

                    if has_tool_calls:
                        logger.debug('Tool calls detected in chunk; payload details omitted.')
                        # Process tool calls in the current chunk
                        for tool_call in chunk.choices[0].delta.tool_calls:
                            index = (
                                tool_call.index if hasattr(tool_call, "index") else 0
                            )

                            # Initialize tool call for this index if needed
                            if index not in accumulated_tool_calls:
                                accumulated_tool_calls[index] = {
                                    "index": index,
                                    "id": getattr(tool_call, "id", None),
                                    "type": getattr(tool_call, "type", None),
                                    "function": {"name": "", "arguments": ""},
                                }

                            # Update tool call information
                            if hasattr(tool_call, "id") and tool_call.id:
                                accumulated_tool_calls[index]["id"] = tool_call.id
                            if hasattr(tool_call, "type") and tool_call.type:
                                accumulated_tool_calls[index]["type"] = tool_call.type

                            # Update function information
                            if hasattr(tool_call, "function"):
                                if (
                                    hasattr(tool_call.function, "name")
                                    and tool_call.function.name
                                ):
                                    accumulated_tool_calls[index]["function"][
                                        "name"
                                    ] = tool_call.function.name
                                if (
                                    hasattr(tool_call.function, "arguments")
                                    and tool_call.function.arguments
                                ):
                                    accumulated_tool_calls[index]["function"][
                                        "arguments"
                                    ] += tool_call.function.arguments

                        continue

                if chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content

            if finish == "tool_calls" and not accumulated_tool_calls:
                row["status"] = "interrupted"
                yield ProviderFailure("缺少完整工具呼叫。", "connection")
            elif finish not in ("stop", "tool_calls"):
                row["status"] = "interrupted" if not finish else "truncated"
                yield ProviderFailure("模型回覆未完成。", "connection" if not finish else "response.incomplete")
            elif accumulated_tool_calls and any(not t.get("id") or not t["function"]["name"]
                                                for t in accumulated_tool_calls.values()):
                row["status"] = "interrupted"
                yield ProviderFailure("工具呼叫缺少識別資訊。", "connection")
            elif accumulated_tool_calls:
                row["status"] = "tool_requested"
                yield [ToolCallObject.from_dict(data) for data in accumulated_tool_calls.values()]
            else:
                row["status"] = "completed"

        except APIError as exc:
            if (available_tools is not NOT_GIVEN and available_tools
                    and not isinstance(exc, (APIConnectionError, RateLimitError))
                    and "does not support tools" in str(exc).lower()):
                yield "__API_NOT_SUPPORT_TOOLS__"
                return
            category = ("connection" if isinstance(exc, APIConnectionError) else
                        "rate_limit" if isinstance(exc, RateLimitError) else "api_error")
            failure = _report_responses_failure(category, exc, status=getattr(exc, "status_code", None))
            failure.model_rejected = stream is None and _model_rejection(exc)
            yield failure

        finally:
            # make sure the stream is properly closed
            # so when interrupted, no more tokens will being generated.
            if stream:
                logger.debug("Chat completion finished.")
                await stream.close()
                logger.debug("Stream closed.")
