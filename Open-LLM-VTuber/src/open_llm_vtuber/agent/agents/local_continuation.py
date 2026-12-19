"""Continue unfinished local chat inside one user turn, before speech and history."""
from contextlib import aclosing
from hashlib import sha256
import re

from ..stateless_llm.openai_compatible_llm import ProviderFailure
from ..stateless_llm.reasoning import completion

MARK = "[[CONTINUE_TASK]]"
POLICY = """
Finish the entire user request, including all requested steps and verification.
Proceed with routine authorized work without asking whether to continue. Use available
tools when needed. Never infer consent, repeat an uncertain action, or exceed scope.
If blocked, awaiting approval, or missing a user decision, explain and stop.
When a segment ends with work still to do, append [[CONTINUE_TASK]] on its own
line after substantive progress. Omit it when done. Never extend a completed task.
"""
HANDOFF = re.compile(
    r"(?:^|[。！.!\n])\s*(?:是否(?:要|需要)?|需要|要不要|要|想要|想|需不需要|請問是否要)"
    r"(?:我|讓我|幫你|我幫你)?(?:繼續|接著)(?:嗎|呢|往下|完成|進行|處理|做|第|剩下|後續|下一|接下來|步驟|[\d\s]|(?=[？?]))[^？?。\n]{0,48}[？?]\s*$"
    r"|(?:^|[.!\n])\s*(?:shall I|should I|would you like me to) continue[?]\s*$", re.I)
BLOCK = re.compile(r"授權|許可|批准|敏感|刪除|覆寫|付款|發布|下單|待確認|approval|permission|delete|publish|payment", re.I)


def chat_completion(llm, turn, messages, system, **kwargs):
    if not getattr(llm, "_local_catalog", None) or not (hasattr(llm, "desktop_context") or hasattr(llm, "workspace_options")):
        return completion(llm, turn, messages, system, **kwargs)
    return continue_local(llm, turn, messages, system, **kwargs)


def compact(history):
    # Drop only previous exchanges. Keep the entire current request, media,
    # native tool call/result pairs and permission evidence together.
    last = max((i for i, m in enumerate(history) if m["role"] == "user"), default=0)
    # The desk adds a private note immediately before the current user message.
    if last and history[last - 1].get("role") == "user" and str(
            history[last - 1].get("content", "")).startswith("AGENT_NOTE_JSON "):
        last -= 1
    pinned = [m for m in history[:last] if m["role"] == "system"]
    return pinned + history[last:]


async def continue_local(llm, turn, messages, system, **kwargs):
    history = list(messages)
    progress = ""
    seen = set()
    while True:
        instructions = (system or "") + POLICY
        if progress:
            instructions += ("\nContinue directly from the prior assistant segment. Complete only "
                             "the remaining requested work. Do not repeat prior steps or infer approval.")
        request = history + ([dict(role="assistant", content=progress)] if progress else [])
        stream = completion(llm, turn, request, instructions, **kwargs)
        parts = []
        tail = ""
        truncated = retry = False
        async with aclosing(stream):
            async for event in stream:
                if isinstance(event, ProviderFailure):
                    row = turn.requests[-1] if turn and turn.requests else {}
                    if event.code == "local_context" and row.get("continuable") and parts:
                        truncated = True
                        break
                    if not parts and row.get("http_status") == 400 and row.get("ollama_error") == "context_length":
                        shorter = compact(history)
                        if len(shorter) < len(history):
                            history = shorter
                            retry = True
                            break
                        if len(progress) > 512:
                            progress = progress[-len(progress)//2:]
                            retry = True
                            break
                    if tail:
                        yield tail
                    yield event
                    return
                if not isinstance(event, str) or event == "__API_NOT_SUPPORT_TOOLS__":
                    if tail:
                        yield tail
                    yield event
                    return
                parts.append(event)
                tail += event
                # Stream completed sentences immediately. Retain only a possible
                # final handoff question or a partial continuation tag.
                boundary = max(tail.rfind(c) for c in "。！!\n")
                if boundary > 0 and MARK not in tail and not tail.rstrip().endswith(("?", "？")):
                    yield tail[:boundary]
                    tail = tail[boundary:]
                elif len(tail) > 128:
                    yield tail[:-96]
                    tail = tail[-96:]
        if retry:
            continue
        raw = "".join(parts)
        text = raw.rstrip()
        handoff = HANDOFF.search(text)
        if handoff and not BLOCK.search(text[-240:]) and handoff.start() >= len(raw) - len(tail):
            end = handoff.start() + (text[handoff.start()] in "。！.!")
        elif text.endswith(MARK) and (text == MARK or text.endswith("\n" + MARK)):
            end = len(text) - len(MARK)
        elif truncated:
            end = len(raw)
        else:
            if tail:
                yield tail
            return
        segment = raw if truncated else text[:end].rstrip()
        fingerprint = sha256(" ".join(segment.split()).encode()).digest()
        if fingerprint in seen or not segment.strip():
            yield ProviderFailure("續作沒有新進度，已停止。", "local_no_progress")
            return
        seen.add(fingerprint)
        remaining = segment[len(raw)-len(tail):]
        if remaining:
            yield remaining
        separator = "" if truncated else "\n\n"
        if separator:
            yield separator
        progress = (progress + segment + separator)[-4096:]
