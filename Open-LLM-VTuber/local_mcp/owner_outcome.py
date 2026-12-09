"""Preserve local text helpers and report explicit terminal outcomes over MCP."""

from functools import wraps
import inspect
import json


class Failure(str):
    def __new__(cls, text, code):
        value = super().__new__(cls, text)
        value.code = code
        return value


def outcome_tool(server, *, mail=False, **options):
    def register(fn):
        @wraps(fn)
        async def invoke(*args, **kwargs):
            if inspect.iscoroutinefunction(fn):
                text = await fn(*args, **kwargs)
            else:
                import anyio
                from functools import partial

                text = await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))
            if mail:
                data = json.loads(text)
            else:
                data = {"ok": not isinstance(text, Failure), "result": str(text)}
                if isinstance(text, Failure):
                    data["code"] = text.code
            return data

        # FastMCP derives the wire output schema from the registered signature.
        invoke.__signature__ = inspect.signature(fn, eval_str=True).replace(
            return_annotation=dict[str, object]
        )
        server.tool(structured_output=True, **options)(invoke)
        return fn

    return register
