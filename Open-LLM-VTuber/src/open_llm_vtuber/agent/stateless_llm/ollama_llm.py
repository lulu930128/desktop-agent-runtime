import atexit
import requests
import httpx
from urllib.parse import urlsplit
from loguru import logger
from .openai_compatible_llm import AsyncLLM, ProviderFailure


class OllamaLLM(AsyncLLM):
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

    async def _ollama_work(self, messages, system):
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
        invalid = ProviderFailure("本機研究模型未回傳完整結果。", "local_response")
        try:
            reply = await self._loopback_client.post(
                self._local_catalog.removesuffix("/tags") + "/chat",
                json=payload, timeout=self.client.timeout,
            )
            data = reply.json()
        except httpx.HTTPError:
            return ProviderFailure("本機研究模型連線中斷。", "connection")
        except (ValueError, RecursionError):
            return invalid
        if not isinstance(data, dict):
            return invalid
        if data.get("done_reason") == "length" or "context length" in str(data.get("error", "")).lower():
            return ProviderFailure("本機模型無法在目前的上下文中處理完整研究資料。", "local_context")
        message = data.get("message")
        if (not reply.is_success or data.get("error") or data.get("done") is not True
                or data.get("done_reason") != "stop" or not isinstance(message, dict)
                or message.get("role") != "assistant" or not isinstance(message.get("content"), str)):
            return invalid
        counts = (data.get("prompt_eval_count"), data.get("eval_count"))
        if all(type(n) is int and n >= 0 for n in counts):
            self.last_usage = dict(input_tokens=counts[0], output_tokens=counts[1], cached_tokens=None)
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
