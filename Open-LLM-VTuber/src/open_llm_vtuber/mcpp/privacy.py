"""Safe copies for evidence consumers; never use these to send tool arguments."""
import json
import re

REDACTED = "[redacted]"
_KEY = re.compile(r"^(?:authorization|cookie|set-cookie|password|passwd|pwd|secret|api[-_]?key|access[-_]?token|refresh[-_]?token|id[-_]?token|token|code[-_]?verifier|client[-_]?secret|signed[-_]?url)$", re.I)
_TEXT = re.compile(r"(?:\b(?:authorization|cookie|token|access[_-]?token|refresh[_-]?token|api[_-]?key|password|client[_-]?secret|code[_-]?verifier)\b[\"']?\s*[=:]|[?&](?:code|state|token|sig|signature|key)=|\bBearer\s+|\bsk-[A-Za-z0-9_-]{12,})", re.I)
_MASKED_FIELD = re.compile(r'''["']?(?:authorization|cookie|token|access[_-]?token|refresh[_-]?token|api[_-]?key|password|client[_-]?secret|code[_-]?verifier)["']?\s*[=:]\s*["']\[redacted\]["']''', re.I)
_DIAGNOSTIC_STRING = r'"(?:[^"\\]|\\[\s\S])*(?:"|\\?\Z)'
_DIAGNOSTIC_TOKEN = re.compile(
    _DIAGNOSTIC_STRING + r"|'[^'\r\n]+'(?=\s*[:=])|(?<![\w-])[A-Za-z_][\w-]*(?=\s*[:=])"
)
_DIAGNOSTIC_VALUE = re.compile(
    _DIAGNOSTIC_STRING + r"|'(?:[^'\\]|\\[\s\S])*(?:'|\\?\Z)|[^,}\]\r\n]+"
)
_DIAGNOSTIC_ASSIGNMENT = re.compile(r"\s*[:=]\s*")
_DIAGNOSTIC_SECRET_KEY = re.compile(
    r"(?:[\w-]+[-_])?(?:api[-_]?key|password|access[-_]?token|refresh[-_]?token|client[-_]?secret|"
    r"private[-_]?key|session[-_]?token|credentials|secret)", re.I,
)
_DIAGNOSTIC_INLINE = re.compile(
    r"\bBearer\s+[A-Za-z0-9._~+/=-]+|\bBasic\s+[A-Za-z0-9+/]{12,}={0,2}(?![A-Za-z0-9+/=])|"
    r"\bsk-[A-Za-z0-9_-]{12,}|"
    r"(?<=[?&])(?:code|state|token|sig|signature|key)=[^&#\s\"']+",
    re.I,
)


def _diagnostic_secret_key(literal: str) -> bool:
    return bool(_KEY.fullmatch(literal) or _DIAGNOSTIC_SECRET_KEY.fullmatch(literal))


def redact_diagnostic_text(text: str) -> str:
    """Mask credentials at their original locations without reserializing the payload."""
    parts = []
    offset = 0
    while token := _DIAGNOSTIC_TOKEN.search(text, offset):
        parts.append(_DIAGNOSTIC_INLINE.sub(REDACTED, text[offset:token.start()]))
        literal = token[0]
        decoded = literal.strip("\"'")
        if literal.startswith('"'):
            try:
                decoded = json.loads(literal)
            except ValueError:
                pass
        assignment = _DIAGNOSTIC_ASSIGNMENT.match(text, token.end())
        offset = token.end()
        if assignment and _diagnostic_secret_key(decoded):
            start = assignment.end()
            parts.append(text[token.start():start])
            if text[start:start + 1] in ("{", "["):
                try:
                    _, offset = json.JSONDecoder().raw_decode(text, start)
                except (ValueError, RecursionError):
                    offset = len(text)
                parts.append(json.dumps(REDACTED))
                continue
            value = _DIAGNOSTIC_VALUE.match(text, start)
            if value:
                raw = value[0].rstrip()
                offset = start + len(raw)
                quote = raw[:1] if raw.startswith(("'", '"')) else '"'
                closer = quote if not raw.startswith(quote) or (len(raw) > 1 and raw.endswith(quote)) else ""
                parts.append(quote + REDACTED + closer)
            else:
                offset = start
        elif literal.startswith('"') and (
            _TEXT.search(_MASKED_FIELD.sub("", decoded))
            or _DIAGNOSTIC_INLINE.search(decoded)
            or any(_diagnostic_secret_key(key[0].strip("\"'")) and _DIAGNOSTIC_ASSIGNMENT.match(decoded, key.end())
                   for key in _DIAGNOSTIC_TOKEN.finditer(decoded))
        ):
            parts.append('"' + REDACTED + ('"' if literal.endswith('"') else ""))
        else:
            parts.append(literal)
    parts.append(_DIAGNOSTIC_INLINE.sub(REDACTED, text[offset:]))
    safe = "".join(parts)
    if _TEXT.search(_MASKED_FIELD.sub("", safe)):
        return "[sensitive content omitted]"
    return safe


def secret_values(value, depth=0) -> set[str]:
    if depth > 32:
        return set()
    if isinstance(value, dict):
        found = set()
        for key, item in value.items():
            if (_KEY.match(str(key)) or ({"code", "state"} <= value.keys() and key in {"code", "state"})) and isinstance(item, str) and item:
                found.add(item)
            found.update(secret_values(item, depth+1))
        return found
    if isinstance(value, list):
        return set().union(*(secret_values(item, depth+1) for item in value))
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            return secret_values(decoded, depth+1) if not isinstance(decoded, str) else set()
        except (ValueError, TypeError, RecursionError):
            return set()
    return set()


def project(value, *, secrets=(), depth=0, file_content=False):
    if depth > 32:
        return "[depth limit]"
    if isinstance(value, dict):
        return {str(k): REDACTED if (_KEY.match(str(k)) or ({"code", "state"} <= value.keys() and k in {"code", "state"})) and isinstance(v, str) else
                project(v, secrets=secrets, depth=depth+1, file_content=file_content) for k, v in value.items() if file_content or k not in {"_meta", "metadata"}}
    if isinstance(value, (list, tuple)):
        return [project(v, secrets=secrets, depth=depth+1, file_content=file_content) for v in value]
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError, RecursionError):
            decoded = None
        if isinstance(decoded, (dict, list)):
            return json.dumps(project(decoded, secrets=secrets, depth=depth+1, file_content=file_content), ensure_ascii=False)
        # A second projection must preserve already-redacted structured blocks.
        # Only exact quoted placeholders are excluded from detection.
        if _TEXT.search(_MASKED_FIELD.sub("", value)):
            return "[sensitive content omitted]"
        for secret in secrets:
            if secret:
                value = value.replace(secret, REDACTED)
        return value
    if value is None or type(value) in (int, float, bool):
        return value
    return "[unsupported content]"


def file_text_is_public(text, *, secrets=()):
    """Preserve source spelling only if the privacy projection removes nothing."""
    if _TEXT.search(text) or any(secret and secret in text for secret in secrets):
        return False
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate JSON key")
        return dict(pairs)
    try:
        value = json.loads(text, object_pairs_hook=unique)
    except json.JSONDecodeError:
        return project(text, secrets=secrets) == text
    except (ValueError, RecursionError):
        return False
    return project(value, secrets=secrets, file_content=True) == value


def safe_text(value: str, *, limit=128*1024, secrets=()) -> str:
    text = project(value, secrets=secrets)
    encoded = str(text).encode('utf-8')
    if len(encoded) > limit:
        return encoded[:max(0,limit-64)].decode('utf-8', errors='ignore') + '\n[truncated; evidence incomplete]'
    return str(text)


def argument_summary(arguments) -> str:
    # No values or attacker-chosen argument keys in operational diagnostics.
    return f"Arguments: {len(arguments)} fields" if isinstance(arguments, dict) else "Invalid arguments"
