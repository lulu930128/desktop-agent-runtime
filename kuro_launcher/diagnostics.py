"""Last guard for process diagnostics, separate from the private speech rejection ledger."""
import re

# The generic log has no reason to preserve part of a credential-bearing event.
# Match assignments (including repr / JSON and environment names), not counts
# such as input_tokens, ids, request timings, or speech rejection reason codes.
# Try the variable-length prefix only at a token start. A separator line
# must not restart that search at every hyphen. Bare -token= still matches.
_PRIVATE = re.compile(
    r"\bsk-[A-Za-z0-9_-]{12,}|\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}|"
    r"""(?:(?<![\w-])[\w-]+[-_]|(?<!\w))(?:api[-_]?key|token|password|passwd|secret|credentials?|"""
    r"""authorization|cookie|code[-_]?verifier|private[-_]?key|agent_config|llm_configs|"""
    r"""persona_prompt|system_prompt|input_value)["'\\\s]*[=:]|"""
    r"[?&](?:code|state|token|sig|signature|key|credential)=",
    re.IGNORECASE,
)


def diagnostic_line(value: str) -> str:
    if _PRIVATE.search(value):
        return "[private diagnostic omitted]" + ("\n" if value.endswith("\n") else "")
    return value


def protect_log_record(record):
    """Loguru patcher shared by stderr and the rotating server file."""
    record["message"] = diagnostic_line(record["message"])
    record["extra"] = {}
    error = record["exception"]
    if error:
        # Exception chains and locals can contain the entire Config. Preserve
        # the exception class and call sites without values or source lines.
        frames = []
        tb = error.traceback
        while tb:
            frames.append(f"{tb.tb_frame.f_code.co_name}:{tb.tb_lineno}")
            tb = tb.tb_next
        record["message"] += f" [{error.type.__name__} {' > '.join(frames)}]"
        record["exception"] = None
