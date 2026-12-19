"""Read-only subscription to the existing workspace turn and history owner."""
import asyncio
import json

FORMAT_HINT = """This Web reader supports GFM, fenced source examples and $TeX$. When useful,
use a fenced agent-ui JSON object with type stats/chart/timeline/flow/details/options,
optional title and items [{"label":"...", "value":"..."}] (chart values numeric).
For a requested interactive standalone preview use an agent-html fence with self-contained
HTML/CSS/JS and no external resources. Plain html fences are code examples.
Leave simple cards auto-sized; for a full site you may suggest inline JSON on the opening
fence, e.g. ```agent-html {"display":"expanded","title":"…"}, with optional width/height "auto" or positive pixels.
Keep these formats in the public display lane only. Existing speech rules still apply."""


async def watch(owner, first):
    actor, request = first["actor"], first["request"]
    event = asyncio.Event()
    listeners = owner.turn_listeners.setdefault(request, set())
    listeners.add(event)
    previous = None
    deadline = asyncio.get_running_loop().time() + 48
    try:
        while True:
            event.clear()
            row = await owner.receipt(actor, request)
            text = row["text"]
            frame = dict(row)
            if previous is not None and text.startswith(previous):
                frame["append"] = text[len(previous):]
                del frame["text"]
            yield (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
            previous = text
            if row["state"] != "pending":
                break
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                await asyncio.wait_for(event.wait(), min(12, remaining))
            except asyncio.TimeoutError:
                if asyncio.get_running_loop().time() >= deadline:
                    break
                yield b"\n"
    finally:
        listeners.discard(event)
        if not listeners:
            owner.turn_listeners.pop(request, None)
