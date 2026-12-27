import asyncio
import base64
from datetime import datetime, timezone
import gzip
import hashlib
import io
import os
from pathlib import Path
import re
import copy
import struct
import tarfile
from typing import Optional, Union, Any, List, Dict
import zipfile
import numpy as np
import json
import time
from loguru import logger

from ..speech_pronunciation import (
    PronunciationEntry,
    apply_pronunciation,
    contains_pronunciation_surface,
)
from .speech_presentation import (
    PresentationEnvelope,
    SPEECH_PLAN_FIXED_JA,
    SPEECH_PLAN_SKIP,
    SPEECH_PLAN_SOURCE,
    SPEECH_POLICY_CODE_JA,
    SPEECH_POLICY_DETAIL_ITEMS_JA,
    SPEECH_POLICY_ERROR_JA,
    SPEECH_POLICY_STOCK_NUMBERS_JA,
    SPEECH_POLICY_TABLE_JA,
    SPEECH_POLICY_URL_JA,
    SpeechPolicyEngine,
    _critical_values, _semantic_numbers, _semantic_flags,
    normalize_speech_plan_for_presentation,
    speech_plan_item,
)

# =========================
# Protocol-2 helpers (tags / zh display / ja tts)
# =========================
_EMO_TAG_RE = re.compile(
    r"\[(?:neutral|joy|happy|sad|angry|surprised|fear|disgust)\]", re.IGNORECASE
)

# =========================
# Route-A: structured event stream (JSON + sentinel)
# =========================
_EOM_SENTINEL = "<<<EOM>>>"

_EMOTION_CANON = {
    "happy": "joy",
    "joy": "joy",
    "smile": "joy",
    "sad": "sadness",
    "sadness": "sadness",
    "angry": "anger",
    "anger": "anger",
    "surprised": "surprise",
    "surprise": "surprise",
    "fear": "fear",
    "disgust": "disgust",
    "neutral": "neutral",
    "smirk": "smirk",
}


def _canonicalize_emotion(tag: str) -> str:
    if not tag:
        return ""
    t = str(tag).strip().lower()
    return _EMOTION_CANON.get(t, t)


class _StructuredEventDecoder:
    """Incremental decoder for Route-A streamed events.
    Accepts arbitrary string chunks; extracts JSON objects delimited by the sentinel.
    """

    def __init__(self, eom_sentinel: str = _EOM_SENTINEL) -> None:
        self._buf = ""
        self._sentinel = eom_sentinel

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        self._buf += chunk

    def pop_events(self) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        if self._sentinel not in self._buf:
            return events
        parts = self._buf.split(self._sentinel)
        # keep remainder (after last sentinel) in buffer
        self._buf = parts[-1]
        for part in parts[:-1]:
            s = (part or "").strip()
            if not s:
                continue
            # Strip code fences if any
            s = re.sub(r"^```(?:json)?\s*", "", s.strip(), flags=re.IGNORECASE)
            s = re.sub(r"```\s*$", "", s.strip())
            obj = self._try_parse_json(s)
            if isinstance(obj, dict):
                events.append(obj)
            else:
                logger.warning(f"Route-A decode failed; dropping segment: {s[:120]!r}")
        return events

    @staticmethod
    def _try_parse_json(s: str) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(s)
        except Exception:
            # Try best-effort: slice from first { to last }
            try:
                start = s.find("{")
                end = s.rfind("}")
                if start != -1 and end != -1 and end > start:
                    return json.loads(s[start : end + 1])
            except Exception:
                return None
        return None


def _extract_emotion_tags(text: str) -> (list, str):
    """Extract [joy]-style tags and return (tags, cleaned_text). Keeps tag order."""
    if not isinstance(text, str) or not text:
        return [], "" if text is None else str(text)
    tags = [m.group(0)[1:-1].lower() for m in _EMO_TAG_RE.finditer(text)]
    cleaned = _EMO_TAG_RE.sub("", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return tags, cleaned


def _strip_emotion_tags_preserve_layout(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ""
    return _EMO_TAG_RE.sub("", text).strip()


def _looks_like_chinese(text: str) -> bool:
    # Very light heuristic for "likely Chinese" (used only to protect Japanese TTS).
    if not text:
        return False
    # common Chinese particles / function words
    zh_markers = [
        "的",
        "了",
        "嗎",
        "吧",
        "在",
        "這",
        "那",
        "也",
        "很",
        "不",
        "我",
        "你",
        "他",
        "她",
        "它",
        "們",
    ]
    return any(m in text for m in zh_markers)


def _contains_kana(text: str) -> bool:
    for ch in text:
        o = ord(ch)
        if (
            0x3040 <= o <= 0x309F
            or 0x30A0 <= o <= 0x30FF
            or 0x31F0 <= o <= 0x31FF
            or 0xFF66 <= o <= 0xFF9F
        ):
            return True
    return False


def _looks_like_json_artifact(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if _JSON_ARTIFACT_RE.search(s):
        return True
    if s.startswith('"') and s.endswith('"') and len(s) > 2:
        return True
    return False


def _is_safe_japanese_tts(text: str) -> bool:
    """Return True if text is likely acceptable Japanese for TTS.

    IMPORTANT: We must avoid sending Chinese (even if it contains a tiny bit of kana like "ゆきゆき")
    into a Japanese TTS engine. The earlier heuristic ("contains any kana") was too permissive.

    This function uses a conservative rule:
    - If it strongly looks like Chinese AND kana proportion is low -> unsafe.
    - Otherwise, if it contains kana -> likely Japanese -> safe.
    - Else, accept kanji-only texts only when they don't look like Chinese.
    """
    if not text:
        return False

    s = text.strip()
    if not s:
        return False

    # Count kana vs. CJK-ish characters to reject "mostly Chinese with a bit of kana".
    kana = 0
    cjk = 0
    for ch in s:
        o = ord(ch)
        if (
            0x3040 <= o <= 0x309F
            or 0x30A0 <= o <= 0x30FF
            or 0x31F0 <= o <= 0x31FF
            or 0xFF66 <= o <= 0xFF9F
        ):
            kana += 1
        elif 0x4E00 <= o <= 0x9FFF:  # CJK Unified Ideographs
            cjk += 1

    denom = max(kana + cjk, 1)
    kana_ratio = kana / denom

    # If it looks like Chinese and kana ratio is very low, treat as unsafe.
    if _looks_like_chinese(s) and kana_ratio < 0.25:
        return False

    if kana > 0:
        return True

    # Kanji-only is risky for the Japanese TTS path; allow only tiny fixed phrases.
    normalized = re.sub(r"[\s\u3000\u3001\u3002,.!?！？、。]+", "", s)
    return normalized in _KANJI_ONLY_TTS_ALLOWLIST


_URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)[^\s，。！？、；;）)\]】>」』]+")
_PAREN_URL_RE = re.compile(r"[（(]\s*(?:https?://|www\.)[^\s）)]+[）)]", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_WINDOWS_PATH_RE = re.compile(r"\b[A-Za-z]:[\\/][^\s，。！？、；;]+")
_POSIX_PATH_RE = re.compile(r"(?<!\w)/(?:[\w.-]+/)+[\w.-]+")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]{1,80})\]\((?:https?://|www\.)[^)]+\)")
_LATIN_PAREN_FRAGMENT_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9\s.,，、;；:&/_+#'\-‐‑–—]*$"
)
_LEADING_LATIN_PAREN_FRAGMENT_RE = re.compile(
    r"^\s*[A-Za-z0-9][A-Za-z0-9\s.,，、;；:&/_+#'\-‐‑–—]{0,120}[）)]\s*"
)
_TRAILING_LATIN_PAREN_FRAGMENT_RE = re.compile(
    r"[（(]\s*[A-Za-z0-9][A-Za-z0-9\s.,，、;；:&/_+#'\-‐‑–—]{0,120}$"
)
_INLINE_CODE_RE = re.compile(r"`([^`]{1,80})`")
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>\n]{1,80}>")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_DIGIT_RE = re.compile(r"\d")
_DATA_SYMBOL_RE = re.compile(r"[{}\[\]<>\\/=|_$`~^]")
_TRADITIONAL_CHINESE_HINT_RE = re.compile(
    r"[這個麼嗎妳們裡讓說話語會應該與為於後臺台檔號訊]"
)
_JSON_ARTIFACT_RE = re.compile(
    r"(?:\\?\"(?:ja|emotion|data|provider|code|errors)\\?\"\s*:|[{}]|\\[nrt\"])",
    re.IGNORECASE,
)
_UNREADABLE_RENDER_RE = re.compile(
    r"(?:テキスト|内容|文字).{0,16}(?:読み取れ|読め|文字化け)"
)
_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")
_LONG_TOKEN_RE = re.compile(r"\b[A-Za-z0-9_-]{24,}\b")
_MARKDOWN_TABLE_LINE_RE = re.compile(r"^\s*\|.+\|\s*$")
_MARKDOWN_TABLE_SEPARATOR_RE = re.compile(
    r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$"
)
_STACK_TRACE_RE = re.compile(
    r"(?i)(traceback|stack trace|^\s*at\s+\S+\(|^\s*file\s+\".+\",\s+line\s+\d+)"
)
_CODE_LIKE_RE = re.compile(
    r"^\s*(?:def|class|function|const|let|var|import|from|if|for|while|return)\b|[{}<>`]"
)
_ERROR_DETAIL_RE = re.compile(
    r"(?i)(exception|traceback|stack trace|permission denied|timeout|timed out|errno|http\s*[45]\d\d)"
)
_STOCK_NUMBER_RE = re.compile(
    r"(?:股價|收盤|開盤|成交量|成交值|漲跌|漲幅|跌幅|法人|外資|投信|自營商|指數|大盤|均線|EPS|本益比|殖利率)"
)
_LIST_MARKER_RE = re.compile(
    r"^\s*(?:[-*+•]|\d+[.)、]|[一二三四五六七八九十]+[、.])\s+"
)
_CHOICE_LIST_CONTEXT_RE = re.compile(
    r"(?:選\s*(?:一項|一個|哪一項|哪一個)|第幾項|哪種|哪個方案|哪個策略|"
    r"(?:方案|策略)\s*[（(]\s*選一個\s*[）)]|"
    r"要我(?:現在)?(?:開始)?(?:抓|查|做|執行)?第幾項)"
)
_DETAIL_LIST_CONTEXT_RE = re.compile(
    r"(?:重點|觀察|注意|注意事項|不同點|差異|原因|包含|如下|整理|說明|補充|"
    r"幾個|幾項|列表|清單)"
)
_SNAKE_CASE_TECH_TOKEN_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_TOOL_STATUS_LINE_RE = re.compile(
    r"(?i)^\s*(?:工具完成|工具呼叫|tool(?:\s+call)?(?:\s+done)?)\s*[:：]"
)
_TECHNICAL_TOKEN_SPEECH_MAP = {
    "market_daily_price": "最新價格與成交量資料",
    "institutional_trade_daily": "法人買賣超資料",
    "margin_trading": "融資融券資料",
    "shareholding_weekly": "股權分布資料",
    "monthly_revenue": "月營收資料",
    "quarterly_financial": "季報財務資料",
    "broker_branch": "券商分點資料",
}
_SPEECH_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])\s*")
_SPEECH_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，、,])\s*")
def _env_int(name: str, default: int, *, min_value: int, max_value: int) -> int:
    try:
        value = int((os.getenv(name, "") or "").strip() or default)
    except (TypeError, ValueError):
        return default
    return max(min_value, min(max_value, value))


_SPOKEN_TTS_SEGMENT_MAX_CHARS = _env_int(
    "KURO_SPOKEN_TTS_SEGMENT_MAX_CHARS",
    140,
    min_value=60,
    max_value=260,
)
_SPOKEN_TTS_MAX_CONTENT_SEGMENTS = _env_int(
    "KURO_SPOKEN_TTS_MAX_CONTENT_SEGMENTS",
    4,
    min_value=1,
    max_value=8,
)
_TRANSLATE_ONLY_TTS_MAX_SOURCE_CHARS = _env_int(
    "KURO_TRANSLATE_ONLY_TTS_MAX_SOURCE_CHARS",
    120,
    min_value=40,
    max_value=400,
)
_TRANSLATE_ONLY_TTS_MAX_OUTPUT_CHARS = _env_int(
    "KURO_TRANSLATE_ONLY_TTS_MAX_OUTPUT_CHARS",
    180,
    min_value=60,
    max_value=500,
)
_SPEECH_DIGEST_SOURCE_MAX_CHARS = _env_int(
    "KURO_SPEECH_DIGEST_SOURCE_MAX_CHARS",
    120,
    min_value=80,
    max_value=420,
)
_SPEECH_DIGEST_TRIGGER_CHARS = _env_int(
    "KURO_SPEECH_DIGEST_TRIGGER_CHARS",
    120,
    min_value=100,
    max_value=700,
)
_SPEECH_HARD_SPLIT_CHARS = (
    " \t,.;:!?"
    "\u3001\u3002\uff0c\uff1b\uff1a\uff01\uff1f"
)
_JSON_LIKE_LINE_RE = re.compile(r"^\s*(?:[{[]|[]}]|\"[^\"]+\"\s*:|'.+'\s*:)")
_RAW_DATA_LABEL_RE = re.compile(
    r"(?i)^\s*(?:raw data|payload|request|response|headers?|body|debug|log|token|uuid|id)\s*[:=]"
)
_DEBUG_LOG_RE = re.compile(
    r"(?i)^\s*(?:\d{4}-\d{2}-\d{2}[ t]\d{2}:\d{2}:\d{2}|\[[^\]]*(?:debug|info|warn|error)[^\]]*\]|(?:debug|info|warn|warning|error)\s*[:|])"
)
_INLINE_DISPLAY_BLOCK_RE = re.compile(
    r"(?P<code>`[^`\n]{1,500}`)"
    r"|(?P<url>(?i:\b(?:https?://|www\.)[^\s，。！？、；;）)\]】>」』]+))"
    r"|(?P<winpath>\b[A-Za-z]:[\\/][^\s，。！？、；;]+)"
    r"|(?P<posix>(?<!\w)/(?:[\w.-]+/)+[\w.-]+)"
)
_EMBEDDED_LIST_BOUNDARY_RE = re.compile(
    r"(?<=[。！？!?；;:：])\s*(?=(?:[-*+•]|\d+[.)、]|[一二三四五六七八九十]+[、.])\s+)"
)
_FOLLOWUP_QUESTION_BOUNDARY_RE = re.compile(
    r"(?<=[。！？!?])\s*(?=(?:要我|你想|是否|要不要|需不需要)[^。！？!?]{1,100}[？?])"
)
_KANJI_ONLY_TTS_ALLOWLIST = {
    "\u5927\u4e08\u592b",  # daijoubu
    "\u4e86\u89e3",  # ryoukai
    "\u78ba\u8a8d\u4e2d",  # kakunin-chuu
}
_JA_TTS_SENTENCE_MARKERS_RE = re.compile(
    r"[\u3040-\u309f](?:\u3067\u3059|\u307e\u3059|\u3060|\u306d|\u3088|\u304b|\u305f|\u308b|\u3066|\u306b|\u3092|\u304c|\u306f|\u3082|\u306e|\u3057)"
)
_JA_GRAMMAR_MARKER_RE = re.compile(
    r"(?:です|ます|でした|ました|ません|でしょう|だった|ください|[ぁ-ん](?:は|が|を|に|で|と|の|も))"
)
_SPEECH_LABEL_RE = re.compile(
    r"^\s*(?:結論|重點|原因|建議|補充|提醒|目前|答案|說明|更新|工具|搜尋結果|資料來源|來源)\s*[:：]\s*"
)
_LEADING_VOCATIVE_RE = re.compile(
    r"^\s*[「『\"]?([\w\u3040-\u30ff\u3400-\u9fff]{1,24})[」』\"]?\s*[，,、]\s*(?=\S)"
)
_VOCATIVE_FALSE_POSITIVE_RE = re.compile(
    r"(?:主要|業務|包含|總部|起源|服務|客戶|公司|產品|資料|工具|結果|內容)"
)
_STAGE_DIRECTION_KEYWORDS = (
    "嘆氣",
    "叹气",
    "喘氣",
    "喘气",
    "呼吸",
    "沉默",
    "停頓",
    "停顿",
    "笑",
    "苦笑",
    "微笑",
    "眨眼",
    "sigh",
    "breath",
    "laugh",
    "pause",
    "silence",
    "ため息",
)
_NON_SPEECH_JA_RE = re.compile(
    r"(?i)(?:^|[\s、。！？,.!?])(?:はぁ+|はあ+|ふぅ+|ふう+|ハァ+|フゥ+|sigh+)(?:[\s、。！？,.!?]|$)"
)


def _count_matches(pattern: re.Pattern, text: str) -> int:
    return len(pattern.findall(text or ""))


def _compact_speech_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"\s+([，。！？、；：,.!?;:])", r"\1", text)
    text = re.sub(r"([（「『【])\s+", r"\1", text)
    text = re.sub(r"[，,、]{2,}", "、", text)
    text = re.sub(r"[；;]{2,}", "；", text)
    return text.strip(" \t\r\n-•*+|")


def _strip_display_only_latin_terms(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> str:
    """Remove visual-only Latin terms from the speech lane.

    Subtitles can keep terms like "(ASE Technology)" or "(wafer probe)".
    The speech lane removes those parenthetical Latin fragments, including
    fragments split across streaming chunks, while keeping the surrounding
    sentence speakable.
    """
    if not text:
        return ""

    def strip_parenthetical(match: re.Match) -> str:
        inner = match.group(1) or ""
        if contains_pronunciation_surface(inner, pronunciation_entries):
            return match.group(0)
        has_cjk = bool(_CJK_RE.search(inner))
        has_kana = any(
            0x3040 <= ord(ch) <= 0x30FF or 0x31F0 <= ord(ch) <= 0x31FF for ch in inner
        )
        if has_cjk or has_kana:
            return match.group(0)
        if _LATIN_PAREN_FRAGMENT_RE.fullmatch(_compact_speech_text(inner)):
            return ""
        return match.group(0)

    s = str(text)
    s = _TRAILING_LATIN_PAREN_FRAGMENT_RE.sub("", s)
    s = _LEADING_LATIN_PAREN_FRAGMENT_RE.sub("", s)
    s = re.sub(r"[（(]([^()（）]{1,80})[）)]", strip_parenthetical, s)
    return _compact_speech_text(s)


def _remove_stage_directions(text: str) -> str:
    """Drop bracketed/non-verbal cues from the speech lane only."""
    if not text:
        return ""

    def replace_if_stage_direction(match: re.Match) -> str:
        inner = (match.group(1) or "").strip().lower()
        if any(keyword.lower() in inner for keyword in _STAGE_DIRECTION_KEYWORDS):
            return " "
        return match.group(0)

    s = str(text)
    s = re.sub(
        r"[（(【\[]\s*([^（）()\[\]【】]{1,40})\s*[）)】\]]",
        replace_if_stage_direction,
        s,
    )
    s = re.sub(r"\*{1,3}\s*([^*\n]{1,40})\s*\*{1,3}", replace_if_stage_direction, s)
    return s


def _strip_speech_prefixes(text: str, *, strip_leading_vocative: bool = False) -> str:
    """Remove labels and leading direct-address names before speech rendering."""
    s = _SPEECH_LABEL_RE.sub("", text or "").strip()
    if not strip_leading_vocative:
        return s
    match = _LEADING_VOCATIVE_RE.match(s)
    if match:
        name = match.group(1)
        rest = s[match.end() :].strip()
        # Treat short comma-prefixed tokens as direct address in the voice lane.
        # The subtitle still keeps the name, but speech avoids making TTS read it as an emotion/sigh.
        if (
            rest
            and len(name) <= 24
            and len(rest) >= 3
            and not _VOCATIVE_FALSE_POSITIVE_RE.search(name)
        ):
            s = rest
    return s


def _is_trivial_speech_text(text: str) -> bool:
    core = re.sub(r"[\s\d\-–—•·.,!?，。！？'\"』」）】\[\]（）:：;；]+", "", text or "")
    return len(core) == 0


def _looks_like_display_only_line(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> bool:
    """Detect lines that should remain visible but not be sent to speech rendering."""
    s = (text or "").strip()
    if not s:
        return True
    has_known_pronunciation = contains_pronunciation_surface(s, pronunciation_entries)

    cjk = _count_matches(_CJK_RE, s)
    latin = _count_matches(_LATIN_RE, s)
    digits = _count_matches(_DIGIT_RE, s)
    symbols = _count_matches(_DATA_SYMBOL_RE, s)

    if _URL_RE.fullmatch(s) or _EMAIL_RE.fullmatch(s):
        return True
    if re.match(
        r"(?i)^\s*(url|uri|file|path|traceback|stack trace|snippet|matched queries)\s*:",
        s,
    ):
        return True
    if re.match(r"^\s*(?:```|[{[\]}]|</?\w+)", s) and cjk == 0:
        return True
    if re.match(r"^\s*\|?[-: ]{3,}\|", s):
        return True
    if cjk == 0 and (latin > 0 or digits > 0) and not has_known_pronunciation:
        return True
    if symbols >= 6 and cjk < 12:
        return True
    if len(s) > 80 and cjk < 8 and (latin + digits) > cjk * 3:
        return True
    return False


def _speech_line_is_useful(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> bool:
    s = _compact_speech_text(text)
    if not s or _is_trivial_speech_text(s):
        return False
    has_known_pronunciation = contains_pronunciation_surface(s, pronunciation_entries)

    cjk = _count_matches(_CJK_RE, s)
    kana = sum(
        1 for ch in s if 0x3040 <= ord(ch) <= 0x30FF or 0x31F0 <= ord(ch) <= 0x31FF
    )
    latin = _count_matches(_LATIN_RE, s)
    digits = _count_matches(_DIGIT_RE, s)

    if cjk + kana == 0 and not has_known_pronunciation:
        return False
    if latin > 24 and cjk < 10:
        return False
    if digits > 24 and cjk < 12:
        return False
    return True


def _sanitize_speech_line(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> str:
    """Remove visual-only fragments from a line while keeping speakable meaning."""
    if _looks_like_display_only_line(text, pronunciation_entries):
        return ""

    s = text or ""
    s = _remove_stage_directions(s)
    s = _strip_speech_prefixes(s, strip_leading_vocative=False)
    s = _FENCED_CODE_RE.sub(" ", s)
    s = _MARKDOWN_LINK_RE.sub(r"\1", s)
    s = _PAREN_URL_RE.sub("", s)
    s = _URL_RE.sub(" ", s)
    s = _EMAIL_RE.sub(" ", s)
    s = _WINDOWS_PATH_RE.sub(" ", s)
    s = _POSIX_PATH_RE.sub(" ", s)
    s = _HTML_TAG_RE.sub(" ", s)
    s = _INLINE_CODE_RE.sub(" ", s)
    had_trailing_latin_parenthetical = bool(_TRAILING_LATIN_PAREN_FRAGMENT_RE.search(s))
    s = _strip_display_only_latin_terms(s, pronunciation_entries)
    s = re.sub(r"\b[A-Za-z][A-Za-z0-9._/-]{12,}\b", " ", s)
    s = re.sub(
        r"(?i)(?:參考資料|資料來源|來源|網址|連結|url|uri|source|reference)\s*[:：]\s*(?=[，,。；;]|$)",
        " ",
        s,
    )
    s = re.sub(r"[:：]\s*([，,。；;])", r"\1", s)
    s = re.sub(r"^\s*[，,、；;。]+", "", s)
    s = re.sub(r"[（(]\s*[）)]", " ", s)
    s = re.sub(r"^\s*[-•*+]\s*", "", s)
    s = _compact_speech_text(s)

    if (
        had_trailing_latin_parenthetical
        and _count_matches(_CJK_RE, s) <= 8
        and not re.search(r"[，。！？、；;:：,.!?]", s)
    ):
        return ""
    if not _speech_line_is_useful(s, pronunciation_entries):
        return ""
    return s


def _finalize_rendered_japanese_for_tts(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> tuple[str, str, list[str]]:
    """Final guard before the Japanese line reaches the TTS engine."""
    s = _compact_speech_text(_remove_stage_directions(text or ""))
    if not s:
        return "", "empty", []
    if _looks_like_json_artifact(s):
        logger.warning(
            f"Rendered speech rejected because it contains JSON artifacts: {s[:120]!r}"
        )
        return "", "json_artifact", []
    if _UNREADABLE_RENDER_RE.search(s):
        logger.warning(
            f"Rendered speech rejected as renderer unreadable placeholder: {s[:120]!r}"
        )
        return "", "renderer_unreadable", []

    s, pronunciation_hits = apply_pronunciation(s, pronunciation_entries)
    s = _compact_speech_text(s)

    # Remove non-verbal sigh/breath tokens that some renderers produce from names or emotion cues.
    previous = None
    while previous != s:
        previous = s
        s = _NON_SPEECH_JA_RE.sub(" ", s)
        s = _compact_speech_text(s)

    s = re.sub(r"^\s*[（(【\[][^（）()\[\]【】]{1,40}[）)】\]]\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^[、。！？,.!?…〜~\s]+", "", s)
    s = re.sub(r"[、,]\s*([。！？!?])", r"\1", s)
    s = _compact_speech_text(s)

    if _looks_like_json_artifact(s):
        logger.warning(
            f"Rendered speech rejected because it contains JSON artifacts: {s[:120]!r}"
        )
        return "", "json_artifact", pronunciation_hits
    if _UNREADABLE_RENDER_RE.search(s):
        logger.warning(
            f"Rendered speech rejected as renderer unreadable placeholder: {s[:120]!r}"
        )
        return "", "renderer_unreadable", pronunciation_hits
    if not s or _is_trivial_speech_text(s):
        return "", "trivial", pronunciation_hits
    kana = sum(
        1 for ch in s if 0x3040 <= ord(ch) <= 0x30FF or 0x31F0 <= ord(ch) <= 0x31FF
    )
    cjk = _count_matches(_CJK_RE, s)
    latin = _count_matches(_LATIN_RE, s)
    digits = _count_matches(_DIGIT_RE, s)

    if kana == 0:
        normalized = re.sub(r"[\s\u3000\u3001\u3002,.!?！？、。]+", "", s)
        if normalized not in _KANJI_ONLY_TTS_ALLOWLIST:
            logger.warning(
                f"Rendered speech rejected because it has no kana: {s[:120]!r}"
            )
            return "", "no_kana", pronunciation_hits
    if kana == 0 and not (
        cjk <= 4
        and latin == 0
        and digits == 0
        and not _TRADITIONAL_CHINESE_HINT_RE.search(s)
    ):
        logger.warning(f"Rendered speech rejected because it has no kana: {s[:120]!r}")
        return "", "no_kana", pronunciation_hits
    if (
        _TRADITIONAL_CHINESE_HINT_RE.search(s)
        and kana / max(1, kana + cjk) < 0.55
        and not _JA_GRAMMAR_MARKER_RE.search(s)
    ):
        logger.warning(
            f"Rendered speech rejected because it still looks Chinese: {s[:120]!r}"
        )
        return "", "looks_chinese", pronunciation_hits
    if latin > 8 and latin > kana:
        logger.warning(
            f"Rendered speech rejected because latin text leaked into TTS: {s[:120]!r}"
        )
        return "", "latin_leak", pronunciation_hits
    if digits > 12 and digits > kana:
        logger.warning(
            f"Rendered speech rejected because dense numbers leaked into TTS: {s[:120]!r}"
        )
        return "", "dense_numbers", pronunciation_hits
    words = [part for part in s.split(" ") if part]
    if len(words) >= 4 and kana < 8:
        logger.warning(
            f"Rendered speech rejected because it looks like fragmented tokens: {s[:120]!r}"
        )
        return "", "fragmented_tokens", pronunciation_hits
    if kana > 0 and len(s) > 8:
        no_space = re.sub(r"\s+", "", s)
        has_sentence_shape = bool(
            _JA_TTS_SENTENCE_MARKERS_RE.search(no_space)
            or re.search(r"[\u3002.!?！？]$", no_space)
            or any(phrase in no_space for phrase in _KANJI_ONLY_TTS_ALLOWLIST)
        )
        if not has_sentence_shape and cjk >= 3 and kana < cjk:
            logger.warning(
                f"Rendered speech rejected because it is not sentence-like Japanese: {s[:120]!r}"
            )
            return "", "not_sentence_like", pronunciation_hits
    if not _is_safe_japanese_tts(s):
        logger.warning(
            f"Rendered speech rejected as unsafe for Japanese TTS: {s[:120]!r}"
        )
        return "", "unsafe_japanese", pronunciation_hits
    return s, "ok", pronunciation_hits


def _sanitize_rendered_japanese_for_tts(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> str:
    return _finalize_rendered_japanese_for_tts(text, pronunciation_entries)[0]


def _build_renderer_failure_fallback_ja(
    guard_reason: str,
    speech_source: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> tuple[str, str, list[str]]:
    if not speech_source:
        return "", guard_reason or "empty_source", []
    if (guard_reason or "").strip().lower() == "ok":
        return "", "ok", []
    fallback = "内容は確認しました。詳しい内容は画面に表示しています。"
    spoken, fallback_guard, hits = _finalize_rendered_japanese_for_tts(
        fallback,
        pronunciation_entries,
    )
    if not spoken:
        return "", f"fallback_rejected:{fallback_guard}", hits
    return spoken, f"{guard_reason or 'renderer_failed'}_fallback", hits


def _choose_renderer_failure_fallback_source(
    *,
    renderer_source: str = "",
    digest_source: str = "",
    adapter_source: str = "",
    speech_source: str = "",
    speech_plan: list[Dict[str, str]] | None = None,
) -> str:
    """Pick the best source for logging/guarding a safe fixed fallback."""
    for candidate in (renderer_source, digest_source, adapter_source, speech_source):
        compact = _compact_speech_text(candidate)
        if compact:
            return compact

    parts: list[str] = []
    for item in speech_plan or []:
        if item.get("kind") != SPEECH_PLAN_SOURCE:
            continue
        text = _compact_speech_text(item.get("text", ""))
        if text:
            parts.append(text)
    if parts:
        return _trim_speech_source(" ".join(parts))
    return ""


def _is_thin_acknowledgement_source(text: str) -> bool:
    value = _compact_speech_text(text)
    if len(value) > 28:
        return False
    return bool(
        re.match(
            r"^(?:我有看到|我看到了|我看到|我知道|了解|好的|可以|沒問題|已確認|我確認了)",
            value,
        )
    )


def _compact_tts_debug_text(text: str, max_len: int = 220) -> str:
    compact = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 1].rstrip(" ，、。,.!?！？；;:：") + "…"


def _tts_debug_enabled() -> bool:
    return os.getenv("KURO_TTS_DEBUG", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _tts_pipeline_log_path() -> Path:
    logs_root = (os.getenv("KURO_LAUNCHER_LOGS_DIR", "") or "").strip()
    base_dir = (
        Path(logs_root)
        if logs_root
        else Path(__file__).resolve().parents[4] / "launcher_logs"
    )
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # open_log handles fallback on write
    return base_dir / "tts_pipeline.jsonl"


def _log_tts_pipeline(
    *,
    speech_source: str,
    rendered_ja: str,
    final_tts: str,
    guard_reason: str,
    provider: str,
    pronunciation_hits: list[str],
    speech_repaired: bool = False,
    presentation: PresentationEnvelope | None = None,
) -> None:
    if not _tts_debug_enabled():
        return
    logger.info(
        "[tts-pipeline] provider={} guard={} repaired={} pronunciation_hits={} source={!r} rendered={!r} final={!r}",
        provider or "unknown",
        guard_reason or "unknown",
        speech_repaired,
        pronunciation_hits,
        _compact_tts_debug_text(speech_source),
        _compact_tts_debug_text(rendered_ja),
        _compact_tts_debug_text(final_tts),
    )
    try:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "provider": provider or "unknown",
            "guard": guard_reason or "unknown",
            "speech_repaired": speech_repaired,
            "pronunciation_hits": pronunciation_hits,
            "source": _compact_tts_debug_text(speech_source, max_len=800),
            "rendered_ja": _compact_tts_debug_text(rendered_ja, max_len=800),
            "final_tts": _compact_tts_debug_text(final_tts, max_len=800),
        }
        if presentation is not None:
            payload["presentation"] = presentation.to_log_dict(max_text_len=800)
        from kuro_launcher.log_lifecycle import append as append_log
        with append_log(_tts_pipeline_log_path()) as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.warning(f"Failed to write TTS pipeline log: {exc}")


def _trim_speech_source(text: str, max_chars: int = 420) -> str:
    text = _compact_speech_text(text)
    if len(text) <= max_chars:
        return text

    pieces = re.split(r"(?<=[。！？!?])\s*", text)
    kept: list[str] = []
    total = 0
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        next_total = total + len(piece)
        if kept and next_total > max_chars:
            break
        kept.append(piece)
        total = next_total

    if kept:
        return _compact_speech_text(" ".join(kept))
    return text[: max(1, max_chars - 1)].rstrip("，、；：,.!?！？ ") + "。"


def _speech_plan_item(kind: str, text: str = "", reason: str = "") -> Dict[str, str]:
    return speech_plan_item(kind, text, reason)


def _is_path_like_only(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if _WINDOWS_PATH_RE.fullmatch(s) or _POSIX_PATH_RE.fullmatch(s):
        return True
    return bool(
        re.match(r"(?i)^\s*(?:file|path|filepath|directory|dir)\s*[:：]\s*", s)
        and (
            _WINDOWS_PATH_RE.search(s)
            or _POSIX_PATH_RE.search(s)
            or _count_matches(_CJK_RE, s) < 4
        )
    )


def _is_token_or_id_line(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if _UUID_RE.search(s) or _LONG_TOKEN_RE.search(s):
        return True
    if re.match(r"(?i)^\s*(?:token|api[_-]?key|secret|uuid|id)\s*[:=]", s):
        return True
    return False


def _is_dense_stock_number_line(text: str) -> bool:
    s = text or ""
    if not _STOCK_NUMBER_RE.search(s):
        return False
    number_groups = re.findall(
        r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?%?)(?![\w.])",
        s,
    )
    return len(number_groups) >= 4 or _count_matches(_DIGIT_RE, s) >= 12


def _line_has_speakable_context(
    text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> bool:
    s = _compact_speech_text(text)
    if not s:
        return False
    return _speech_line_is_useful(s, pronunciation_entries) and (
        _count_matches(_CJK_RE, s) >= 4
        or contains_pronunciation_surface(s, pronunciation_entries)
    )


def _infer_list_context(source: str, list_like_count: int) -> str:
    if list_like_count < 2:
        return "none"

    compact = _compact_speech_text(source)
    if _CHOICE_LIST_CONTEXT_RE.search(compact):
        return "choice"
    if _DETAIL_LIST_CONTEXT_RE.search(compact):
        return "detail"
    return "neutral"


def _replace_technical_tokens_for_speech(text: str) -> str:
    seen_unknown = False

    def repl(match: re.Match[str]) -> str:
        nonlocal seen_unknown
        token = match.group(0)
        replacement = _TECHNICAL_TOKEN_SPEECH_MAP.get(token)
        if replacement:
            return replacement
        seen_unknown = True
        return "其他技術資料"

    adapted = _SNAKE_CASE_TECH_TOKEN_RE.sub(repl, text or "")
    if seen_unknown:
        adapted = re.sub(
            r"(?:其他技術資料\s*[、,，]\s*)+其他技術資料",
            "其他技術資料",
            adapted,
        )
    return adapted


def _is_hard_display_only_for_spoken_adapter(line: str) -> bool:
    text = (line or "").strip()
    if not text:
        return True
    if _TOOL_STATUS_LINE_RE.search(text):
        return True
    if _MARKDOWN_TABLE_SEPARATOR_RE.match(text) or _MARKDOWN_TABLE_LINE_RE.match(text):
        return True
    if _STACK_TRACE_RE.search(text):
        return True
    if _DEBUG_LOG_RE.search(text):
        return True
    if _JSON_LIKE_LINE_RE.search(text) or _RAW_DATA_LABEL_RE.search(text):
        return True
    if _is_token_or_id_line(text) and _count_matches(_CJK_RE, text) < 4:
        return True
    if _is_path_like_only(text):
        return True
    if _is_dense_stock_number_line(text):
        return True
    return False


def _adapt_line_for_spoken_adapter(
    raw_line: str,
    *,
    pronunciation_entries: list[PronunciationEntry] | None = None,
    list_like_count: int = 0,
    list_context: str = "none",
) -> str:
    line = (raw_line or "").strip()
    if not line:
        return ""

    is_list_item = bool(list_like_count >= 2 and _LIST_MARKER_RE.match(line))
    if is_list_item:
        if list_context == "choice":
            return ""
        line = _LIST_MARKER_RE.sub("", line, count=1).strip()

    if _is_hard_display_only_for_spoken_adapter(line):
        return ""

    line = _replace_technical_tokens_for_speech(line)
    line = _sanitize_speech_line(line, pronunciation_entries)
    if not line:
        return ""
    return line


def _build_spoken_adapter_source(
    display_text: str,
    tts_text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> str:
    """Build faithful, speakable Chinese source for the bridge spoken renderer.

    This keeps the bridge as the natural-language adapter while the deterministic
    layer only removes or rewrites display-only spans. It intentionally returns
    empty for explicit choice lists so the older fixed-choice behavior remains.
    """
    source = (display_text or "").strip() or (tts_text or "").strip()
    if not source:
        return ""

    source = _strip_emotion_tags_preserve_layout(source)
    source = _EMBEDDED_LIST_BOUNDARY_RE.sub("\n", source)
    source = _FOLLOWUP_QUESTION_BOUNDARY_RE.sub("\n", source)
    raw_lines = re.split(r"\r\n?|\n", source)
    list_like_count = sum(1 for line in raw_lines if _LIST_MARKER_RE.match(line or ""))
    list_context = _infer_list_context(source, list_like_count)
    if list_context == "choice":
        return ""

    parts: list[str] = []
    in_code_block = False
    for raw_line in raw_lines:
        stripped = (raw_line or "").strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue
        adapted = _adapt_line_for_spoken_adapter(
            stripped,
            pronunciation_entries=pronunciation_entries,
            list_like_count=list_like_count,
            list_context=list_context,
        )
        if adapted:
            parts.append(adapted)

    if not parts:
        return ""
    return _trim_speech_source(" ".join(parts), max_chars=700)


def _build_speech_digest_source_from_plan(
    plan: list[Dict[str, str]],
    *,
    max_chars: int = _SPEECH_DIGEST_SOURCE_MAX_CHARS,
) -> str:
    pieces: list[str] = []
    for item in plan:
        if item.get("kind") != SPEECH_PLAN_SOURCE:
            continue
        text = _compact_speech_text(item.get("text", ""))
        if text:
            pieces.append(text)

    if not pieces:
        return ""
    return _trim_speech_source(" ".join(pieces), max_chars=max_chars)


def _build_speech_digest_source(
    display_text: str,
    tts_text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> str:
    return _build_speech_digest_source_from_plan(
        _build_speech_plan(display_text, tts_text, pronunciation_entries)
    )


def _choose_speech_renderer_source(
    *,
    adapter_source: str,
    digest_source: str,
) -> tuple[str, str]:
    adapter = _compact_speech_text(adapter_source)
    digest = _compact_speech_text(digest_source)
    if adapter and digest and len(adapter) > _SPEECH_DIGEST_TRIGGER_CHARS:
        return digest, "digest"
    if adapter:
        return adapter, "adapter"
    return "", "empty"


def _classify_speech_line(
    raw_line: str,
    *,
    pronunciation_entries: list[PronunciationEntry] | None = None,
    list_like_count: int = 0,
    list_context: str = "none",
) -> Dict[str, str]:
    line = (raw_line or "").strip()
    if not line:
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="empty")

    if list_like_count >= 2 and _LIST_MARKER_RE.match(line):
        sanitized = _sanitize_speech_line(
            _replace_technical_tokens_for_speech(line),
            pronunciation_entries,
        )
        if list_context == "detail":
            if _line_has_speakable_context(sanitized, pronunciation_entries):
                return _speech_plan_item(
                    SPEECH_PLAN_FIXED_JA,
                    SPEECH_POLICY_DETAIL_ITEMS_JA,
                    "detail_items_displayed",
                )
            return _speech_plan_item(SPEECH_PLAN_SKIP, reason="detail_item_display_only")
        if list_context != "choice":
            if _line_has_speakable_context(sanitized, pronunciation_entries):
                return _speech_plan_item(SPEECH_PLAN_SOURCE, sanitized, "list_item")
            return _speech_plan_item(SPEECH_PLAN_SKIP, reason="list_item_display_only")
        if _line_has_speakable_context(sanitized, pronunciation_entries):
            return _speech_plan_item(SPEECH_PLAN_SOURCE, sanitized, "choice_item")
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="choice_item_display_only")

    if _MARKDOWN_TABLE_SEPARATOR_RE.match(line) or _MARKDOWN_TABLE_LINE_RE.match(line):
        return _speech_plan_item(
            SPEECH_PLAN_FIXED_JA,
            SPEECH_POLICY_TABLE_JA,
            "markdown_table",
        )

    if _STACK_TRACE_RE.search(line):
        return _speech_plan_item(
            SPEECH_PLAN_FIXED_JA,
            SPEECH_POLICY_ERROR_JA,
            "stack_trace",
        )

    if _ERROR_DETAIL_RE.search(line) and _count_matches(_CJK_RE, line) < 12:
        return _speech_plan_item(
            SPEECH_PLAN_FIXED_JA,
            SPEECH_POLICY_ERROR_JA,
            "error_detail",
        )

    if _DEBUG_LOG_RE.search(line):
        if re.search(r"(?i)\berror\b", line):
            return _speech_plan_item(
                SPEECH_PLAN_FIXED_JA,
                SPEECH_POLICY_ERROR_JA,
                "debug_error",
            )
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="debug_log")

    if _JSON_LIKE_LINE_RE.search(line) or _RAW_DATA_LABEL_RE.search(line):
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="raw_data")

    if _is_token_or_id_line(line):
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="token_or_id")

    if _is_path_like_only(line):
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="path")

    if _is_dense_stock_number_line(line):
        return _speech_plan_item(
            SPEECH_PLAN_FIXED_JA,
            SPEECH_POLICY_STOCK_NUMBERS_JA,
            "dense_stock_numbers",
        )

    if _URL_RE.search(line):
        sanitized = _sanitize_speech_line(
            _replace_technical_tokens_for_speech(line),
            pronunciation_entries,
        )
        if _line_has_speakable_context(sanitized, pronunciation_entries):
            return _speech_plan_item(
                SPEECH_PLAN_SOURCE,
                sanitized,
                "source_with_display_url_removed",
            )
        return _speech_plan_item(
            SPEECH_PLAN_FIXED_JA,
            SPEECH_POLICY_URL_JA,
            "url",
        )

    code_like = bool(_CODE_LIKE_RE.search(line) or _INLINE_CODE_RE.search(line))
    if code_like:
        sanitized = _sanitize_speech_line(
            _replace_technical_tokens_for_speech(line),
            pronunciation_entries,
        )
        if _line_has_speakable_context(sanitized, pronunciation_entries):
            return _speech_plan_item(
                SPEECH_PLAN_SOURCE,
                sanitized,
                "source_with_inline_code_removed",
            )
        return _speech_plan_item(
            SPEECH_PLAN_FIXED_JA,
            SPEECH_POLICY_CODE_JA,
            "code",
        )

    sanitized = _sanitize_speech_line(
        _replace_technical_tokens_for_speech(line),
        pronunciation_entries,
    )
    if not sanitized:
        return _speech_plan_item(SPEECH_PLAN_SKIP, reason="display_only")
    return _speech_plan_item(SPEECH_PLAN_SOURCE, sanitized, "source")


def _hard_split_speech_unit(unit: str, max_chars: int) -> list[str]:
    unit = _compact_speech_text(unit)
    if not unit:
        return []
    if len(unit) <= max_chars:
        return [unit]

    chunks: list[str] = []
    rest = unit
    min_backtrack = max(1, max_chars // 2)
    while len(rest) > max_chars:
        window = rest[: max_chars + 1]
        split_at = -1
        for idx in range(len(window) - 1, min_backtrack - 1, -1):
            if window[idx] in _SPEECH_HARD_SPLIT_CHARS:
                split_at = idx + 1
                break
        if split_at <= 0:
            split_at = max_chars

        chunk = rest[:split_at].strip()
        if chunk:
            chunks.append(chunk)
        rest = rest[split_at:].strip()

    if rest:
        chunks.append(rest)
    return chunks


def _split_long_speech_unit(unit: str, max_chars: int = 150) -> list[str]:
    unit = _compact_speech_text(unit)
    if not unit:
        return []
    if len(unit) <= max_chars:
        return [unit]

    pieces = [part.strip() for part in _SPEECH_CLAUSE_SPLIT_RE.split(unit) if part]
    if len(pieces) <= 1:
        return _hard_split_speech_unit(unit, max_chars)

    groups: list[str] = []
    current = ""
    for piece in pieces:
        candidate = _compact_speech_text(f"{current}{piece}")
        if current and len(candidate) > max_chars:
            groups.append(current)
            current = piece
        else:
            current = candidate
    if current:
        groups.append(current)
    split_groups: list[str] = []
    for group in groups or [unit]:
        split_groups.extend(_hard_split_speech_unit(group, max_chars))
    return split_groups


def _split_speech_units(text: str, max_chars: int = 150) -> list[str]:
    source = _compact_speech_text(text)
    if not source:
        return []
    units: list[str] = []
    for part in _SPEECH_SENTENCE_SPLIT_RE.split(source):
        part = _compact_speech_text(part)
        if not part:
            continue
        units.extend(_split_long_speech_unit(part, max_chars=max_chars))
    return units


def _select_spoken_tts_segments(
    spoken_text: str,
    *,
    max_content_segments: int = _SPOKEN_TTS_MAX_CONTENT_SEGMENTS,
    max_chars: int = _SPOKEN_TTS_SEGMENT_MAX_CHARS,
    include_truncation_hint: bool = True,
) -> tuple[list[str], bool]:
    units = _split_speech_units(spoken_text, max_chars=max_chars)
    if not units:
        return [], False

    max_content_segments = max(1, max_content_segments)
    selected = units[:max_content_segments]
    truncated = len(units) > len(selected)
    if truncated and include_truncation_hint:
        if not selected or selected[-1] != SPEECH_POLICY_DETAIL_ITEMS_JA:
            selected.append(SPEECH_POLICY_DETAIL_ITEMS_JA)
    return selected, truncated


def _translate_only_block_reason(
    provider: str,
    source_text: str,
    spoken_text: str,
) -> str:
    provider_key = (provider or "").strip().lower()
    if not provider_key:
        return ""
    if "render_spoken" in provider_key or provider_key in {
        "skip-ja",
        "local:speech_policy",
        "local:fallback",
    }:
        return ""
    is_translate_only = (
        "translate_only" in provider_key
        or provider_key in {"bridge:translate", "deeplx"}
    )
    if not is_translate_only:
        return ""

    source = _compact_speech_text(source_text)
    spoken = _compact_speech_text(spoken_text)
    if len(source) > _TRANSLATE_ONLY_TTS_MAX_SOURCE_CHARS:
        return "translate_only_source_too_long"
    if len(spoken) > _TRANSLATE_ONLY_TTS_MAX_OUTPUT_CHARS:
        return "translate_only_output_too_long"

    units = _split_speech_units(spoken, max_chars=_SPOKEN_TTS_SEGMENT_MAX_CHARS)
    if len(units) > 2:
        return "translate_only_too_many_units"
    return ""


def _append_speech_plan_item(
    plan: list[Dict[str, str]],
    item: Dict[str, str],
    seen_fixed_reasons: set[str],
) -> None:
    kind = item.get("kind", "")
    text = _compact_speech_text(item.get("text", ""))
    reason = item.get("reason", "")
    if kind == SPEECH_PLAN_SKIP or not text:
        return
    if kind == SPEECH_PLAN_FIXED_JA:
        dedupe_key = reason or text
        if dedupe_key in seen_fixed_reasons:
            return
        seen_fixed_reasons.add(dedupe_key)
        plan.append(_speech_plan_item(kind, text, reason))
        return
    if kind == SPEECH_PLAN_SOURCE:
        for unit in _split_speech_units(text):
            if unit:
                plan.append(_speech_plan_item(kind, unit, reason))


def _append_mixed_inline_speech_plan(
    plan: list[Dict[str, str]],
    raw_line: str,
    *,
    pronunciation_entries: list[PronunciationEntry] | None = None,
    list_like_count: int = 0,
    list_context: str = "none",
    seen_fixed_reasons: set[str],
) -> bool:
    """Split one visual line into speakable text and display-only blocks."""
    line = raw_line or ""
    matches = list(_INLINE_DISPLAY_BLOCK_RE.finditer(line))
    if not matches:
        return False

    pos = 0
    appended = False
    for match in matches:
        before = line[pos : match.start()]
        if before.strip():
            _append_speech_plan_item(
                plan,
                _classify_speech_line(
                    before,
                    pronunciation_entries=pronunciation_entries,
                    list_like_count=list_like_count,
                    list_context=list_context,
                ),
                seen_fixed_reasons,
            )
            appended = True

        if match.lastgroup == "code":
            _append_speech_plan_item(
                plan,
                _speech_plan_item(
                    SPEECH_PLAN_FIXED_JA,
                    SPEECH_POLICY_CODE_JA,
                    "inline_code",
                ),
                seen_fixed_reasons,
            )
            appended = True
        elif match.lastgroup == "url":
            _append_speech_plan_item(
                plan,
                _speech_plan_item(
                    SPEECH_PLAN_FIXED_JA,
                    SPEECH_POLICY_URL_JA,
                    "inline_url",
                ),
                seen_fixed_reasons,
            )
            appended = True

        pos = match.end()

    after = line[pos:]
    if after.strip():
        _append_speech_plan_item(
            plan,
            _classify_speech_line(
                after,
                pronunciation_entries=pronunciation_entries,
                list_like_count=list_like_count,
                list_context=list_context,
            ),
            seen_fixed_reasons,
        )
        appended = True

    return appended


def _build_speech_plan(
    display_text: str,
    tts_text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> list[Dict[str, str]]:
    """Build speech actions from display text without compressing the answer.

    Normal conversational text becomes source segments. Display-only artifacts are
    skipped or replaced with a short fixed Japanese line before TTS.
    """
    source = (display_text or "").strip() or (tts_text or "").strip()
    if not source:
        return []

    source = _strip_emotion_tags_preserve_layout(source)
    source = _EMBEDDED_LIST_BOUNDARY_RE.sub("\n", source)
    source = _FOLLOWUP_QUESTION_BOUNDARY_RE.sub("\n", source)
    raw_lines = re.split(r"\r\n?|\n", source)
    list_like_count = sum(1 for line in raw_lines if _LIST_MARKER_RE.match(line or ""))
    list_context = _infer_list_context(source, list_like_count)
    plan: list[Dict[str, str]] = []
    seen_fixed_reasons: set[str] = set()
    in_code_block = False

    for raw_line in raw_lines:
        line = raw_line or ""
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_code_block:
                _append_speech_plan_item(
                    plan,
                    _speech_plan_item(
                        SPEECH_PLAN_FIXED_JA,
                        SPEECH_POLICY_CODE_JA,
                        "code_block",
                    ),
                    seen_fixed_reasons,
                )
                in_code_block = True
            else:
                in_code_block = False
            continue
        if in_code_block:
            continue

        if _append_mixed_inline_speech_plan(
            plan,
            line,
            pronunciation_entries=pronunciation_entries,
            list_like_count=list_like_count,
            list_context=list_context,
            seen_fixed_reasons=seen_fixed_reasons,
        ):
            continue

        item = _classify_speech_line(
            line,
            pronunciation_entries=pronunciation_entries,
            list_like_count=list_like_count,
            list_context=list_context,
        )
        _append_speech_plan_item(plan, item, seen_fixed_reasons)

    return normalize_speech_plan_for_presentation(plan)


def _build_speech_source(
    display_text: str,
    tts_text: str,
    pronunciation_entries: list[PronunciationEntry] | None = None,
) -> str:
    """Build the Chinese source text that is safe to translate into spoken Japanese.

    The display lane keeps the original subtitle. This speech lane removes or skips
    visual-only material such as URLs, paths, code, logs, and dense data.
    """
    parts = [
        item["text"]
        for item in _build_speech_plan(display_text, tts_text, pronunciation_entries)
        if item.get("kind") == SPEECH_PLAN_SOURCE and item.get("text")
    ]
    if not parts:
        return ""
    return _trim_speech_source(" ".join(parts))


from ..message_handler import message_handler
from .types import WebSocketSend, BroadcastContext
from .tts_manager import TTSTaskManager
from ..agent.output_types import SentenceOutput, AudioOutput, DisplayText
from ..agent.input_types import (
    BatchInput,
    FileData,
    TextData,
    ImageData,
    TextSource,
    ImageSource,
)
from ..asr.asr_interface import ASRInterface
from ..live2d_model import Live2dModel
from ..tts.tts_interface import TTSInterface
from ..utils.stream_audio import prepare_audio_payload


# Convert class methods to standalone functions
def create_batch_input(
    input_text: str,
    images: Optional[List[Dict[str, Any]]],
    from_name: str,
    metadata: Optional[Dict[str, Any]] = None,
    files: Optional[List[Dict[str, Any]]] = None,
) -> BatchInput:
    """Create batch input for agent processing"""
    return BatchInput(
        texts=[
            TextData(source=TextSource.INPUT, content=input_text, from_name=from_name)
        ],
        images=[
            ImageData(
                source=ImageSource(img["source"]),
                data=img["data"],
                mime_type=img["mime_type"],
            )
            for img in (images or [])
        ]
        if images
        else None,
        files=[
            FileData(
                name=str(file.get("name") or "uploaded-file"),
                data=str(file.get("data") or ""),
                mime_type=str(file.get("mime_type") or file.get("type") or ""),
                kind=str(file.get("kind") or "") or None,
            )
            for file in (files or [])
            if isinstance(file, dict)
        ]
        if files
        else None,
        metadata=metadata,
    )


def _decode_data_url(data: str) -> tuple[str, bytes]:
    raw = str(data or "").strip()
    if not raw:
        return "", b""

    match = re.match(r"^data:([^;,]+)?(?:;[^,]*)?,(.*)$", raw, re.DOTALL)
    if match:
        mime_type = (match.group(1) or "").strip()
        payload = match.group(2) or ""
    else:
        mime_type = ""
        payload = raw

    try:
        return mime_type, base64.b64decode(payload, validate=False)
    except Exception:
        return mime_type, b""


def _audio_bytes_to_float32(data: bytes, mime_type: str = "") -> np.ndarray:
    if not data:
        return np.array([], dtype=np.float32)

    try:
        from pydub import AudioSegment

        fmt = ""
        if "/" in mime_type:
            fmt = mime_type.split("/", 1)[1].split(";", 1)[0].lower()
            if fmt == "mpeg":
                fmt = "mp3"
            elif fmt == "x-wav":
                fmt = "wav"

        audio = AudioSegment.from_file(io.BytesIO(data), format=fmt or None)
        audio = audio.set_channels(1).set_frame_rate(16000).set_sample_width(2)
        samples = np.frombuffer(audio.raw_data, dtype=np.int16).astype(np.float32)
        return samples / 32768.0
    except Exception as exc:
        logger.warning(f"Audio attachment decode failed: {exc}")
        return np.array([], dtype=np.float32)


MAX_TEXT_ATTACHMENT_CHARS = 12000
MAX_ARCHIVE_ENTRIES = 80
MAX_ARCHIVE_TEXT_FILES = 8
MAX_ARCHIVE_MEMBER_BYTES = 256 * 1024
MAX_ARCHIVE_MEMBER_TEXT_CHARS = 1800
MAX_BINARY_STRING_SCAN_BYTES = 4 * 1024 * 1024
MAX_BINARY_STRINGS = 80

TEXT_ATTACHMENT_EXTENSIONS = {
    ".txt",
    ".md",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".csv",
    ".tsv",
    ".log",
    ".env",
    ".gitignore",
    ".xml",
}

CODE_ATTACHMENT_EXTENSIONS = {
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".css",
    ".scss",
    ".c",
    ".cc",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".java",
    ".go",
    ".rs",
    ".php",
    ".rb",
    ".lua",
    ".sql",
    ".swift",
    ".kt",
    ".kts",
    ".dart",
    ".vue",
    ".svelte",
    ".r",
    ".pl",
    ".bat",
    ".cmd",
    ".ps1",
    ".sh",
}

ARCHIVE_ATTACHMENT_EXTENSIONS = {".zip", ".tar", ".tgz", ".tar.gz", ".gz"}
BINARY_ATTACHMENT_EXTENSIONS = {".exe", ".dll", ".bin", ".dat"}
ARCHIVE_ATTACHMENT_MIME_TYPES = {
    "application/zip",
    "application/x-zip-compressed",
    "application/x-tar",
    "application/gzip",
    "application/x-gzip",
}
BINARY_ATTACHMENT_MIME_TYPES = {
    "application/octet-stream",
    "application/vnd.microsoft.portable-executable",
    "application/x-msdownload",
    "application/x-dosexec",
}

PE_MACHINE_TYPES = {
    0x014C: "x86",
    0x0200: "Intel Itanium",
    0x8664: "x64",
    0x01C0: "ARM",
    0x01C4: "ARMv7",
    0xAA64: "ARM64",
}

PE_SUBSYSTEM_TYPES = {
    1: "Native",
    2: "Windows GUI",
    3: "Windows CUI",
    7: "POSIX CUI",
    9: "Windows CE GUI",
    10: "EFI application",
    11: "EFI boot service driver",
    12: "EFI runtime driver",
    14: "Xbox",
}


def _file_extension(name: str) -> str:
    lower_name = str(name or "").lower()
    if lower_name.endswith(".tar.gz"):
        return ".tar.gz"
    dot_index = lower_name.rfind(".")
    return lower_name[dot_index:] if dot_index >= 0 else ""


def _safe_display_name(name: str, fallback: str = "uploaded-file") -> str:
    normalized = str(name or fallback).replace("\\", "/").split("/")[-1].strip()
    return normalized[:160] or fallback


def format_uploaded_file_display_text(
    input_text: str,
    files: Optional[List[Dict[str, Any]]],
) -> str:
    """Build the user-visible message without exposing internal file analysis."""
    base_text = str(input_text or "").strip()
    if not files:
        return base_text

    file_names = [
        _safe_display_name(file.get("name") or f"file-{index}", f"file-{index}")
        for index, file in enumerate(files, start=1)
        if isinstance(file, dict)
    ]
    if not file_names:
        return base_text

    attachment_text = "附件：" + "、".join(file_names)
    return "\n".join(part for part in [base_text, attachment_text] if part)


def _format_byte_size(size: int) -> str:
    value = max(0, int(size or 0))
    if value >= 1024 * 1024:
        return f"{value / 1024 / 1024:.2f} MB"
    if value >= 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value} B"


def _truncate_text(text: str, limit: int) -> str:
    normalized = (
        str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    )
    normalized = normalized.strip()
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip() + "\n...[truncated]"


def _text_control_ratio(text: str) -> float:
    sample = str(text or "")[:4000]
    if not sample:
        return 0.0
    controls = sum(1 for char in sample if ord(char) < 32 and char not in "\n\r\t")
    return controls / max(1, len(sample))


def _decode_text_bytes(raw_bytes: bytes) -> tuple[bool, str, str]:
    if not raw_bytes:
        return True, "", "empty"

    sample = raw_bytes[:4096]
    encodings = ["utf-8-sig", "utf-16", "cp950", "gb18030", "shift_jis"]
    if len(sample) >= 8:
        odd_nulls = sum(1 for index in range(1, len(sample), 2) if sample[index] == 0)
        even_nulls = sum(1 for index in range(0, len(sample), 2) if sample[index] == 0)
        half_len = max(1, len(sample) // 2)
        if odd_nulls / half_len > 0.35 and even_nulls / half_len < 0.1:
            encodings.insert(0, "utf-16-le")

    for encoding in encodings:
        try:
            text = raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
        except Exception:
            continue
        if _text_control_ratio(text) <= 0.08:
            return True, text, encoding

    printable_bytes = sum(
        1 for byte in sample if byte in (9, 10, 13) or 32 <= byte <= 126 or byte >= 128
    )
    if printable_bytes / max(1, len(sample)) >= 0.88:
        text = raw_bytes.decode("utf-8", errors="replace")
        return _text_control_ratio(text) <= 0.08, text, "utf-8-replace"

    return False, "", "binary"


def _classify_uploaded_file(
    file: Dict[str, Any],
    name: str,
    mime_type: str,
    raw_bytes: bytes,
) -> str:
    normalized_mime = str(mime_type or "").strip().lower()
    extension = _file_extension(name)
    if normalized_mime.startswith("image/"):
        return "image"
    if normalized_mime.startswith("audio/"):
        return "audio"
    if extension in CODE_ATTACHMENT_EXTENSIONS:
        return "code"
    if extension in TEXT_ATTACHMENT_EXTENSIONS or normalized_mime.startswith("text/"):
        return "text"
    if (
        extension in ARCHIVE_ATTACHMENT_EXTENSIONS
        or normalized_mime in ARCHIVE_ATTACHMENT_MIME_TYPES
    ):
        return "archive"
    if (
        extension in BINARY_ATTACHMENT_EXTENSIONS
        or normalized_mime in BINARY_ATTACHMENT_MIME_TYPES
    ):
        return "binary"
    if normalized_mime in {
        "application/json",
        "application/xml",
        "application/x-yaml",
        "application/toml",
    }:
        return "text"
    if raw_bytes.startswith(b"MZ") or raw_bytes.startswith(b"\x7fELF"):
        return "binary"

    explicit_kind = str(file.get("kind") or "").strip().lower()
    if explicit_kind in {"image", "audio", "text", "code", "archive", "binary"}:
        return explicit_kind

    is_text, _, _ = _decode_text_bytes(
        raw_bytes[: min(len(raw_bytes), MAX_ARCHIVE_MEMBER_BYTES)]
    )
    return "text" if is_text else "binary"


def _is_audio_upload(file: Dict[str, Any]) -> bool:
    kind = str(file.get("kind") or "").strip().lower()
    mime_type = str(file.get("mime_type") or file.get("type") or "").strip().lower()
    return kind == "audio" or mime_type.startswith("audio/")


def _summarize_text_attachment(
    name: str,
    raw_bytes: bytes,
    kind: str,
    max_chars: int = MAX_TEXT_ATTACHMENT_CHARS,
) -> str:
    is_text, text, encoding = _decode_text_bytes(raw_bytes)
    header = [
        f"[File: {name}]",
        f"- kind: {kind}",
        f"- size: {_format_byte_size(len(raw_bytes))}",
    ]
    if not is_text:
        header.append(
            "- result: binary-looking content; static binary summary is safer"
        )
        return "\n".join(header)

    excerpt = _truncate_text(text, max_chars)
    line_count = text.count("\n") + (1 if text else 0)
    header.extend(
        [
            f"- encoding: {encoding}",
            f"- lines: {line_count}",
            "- excerpt:",
            excerpt or "[empty file]",
        ]
    )
    return "\n".join(header)


def _is_safe_archive_member(name: str) -> bool:
    normalized = str(name or "").replace("\\", "/")
    if (
        not normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized)
    ):
        return False
    return all(part not in {"", ".", ".."} for part in normalized.split("/"))


def _archive_member_kind(name: str, raw_bytes: bytes) -> str:
    extension = _file_extension(name)
    if extension in CODE_ATTACHMENT_EXTENSIONS:
        return "code"
    if extension in TEXT_ATTACHMENT_EXTENSIONS:
        return "text"
    is_text, _, _ = _decode_text_bytes(raw_bytes)
    return "text" if is_text else "binary"


def _sample_archive_member_text(name: str, raw_bytes: bytes) -> Optional[str]:
    kind = _archive_member_kind(name, raw_bytes)
    if kind not in {"text", "code"}:
        return None
    is_text, text, encoding = _decode_text_bytes(raw_bytes)
    if not is_text:
        return None
    return "\n".join(
        [
            f"[Archive text sample: {name}]",
            f"- kind: {kind}",
            f"- encoding: {encoding}",
            "- excerpt:",
            _truncate_text(text, MAX_ARCHIVE_MEMBER_TEXT_CHARS) or "[empty file]",
        ]
    )


def _summarize_zip_archive(name: str, raw_bytes: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
        entries = archive.infolist()
        entry_lines: List[str] = []
        text_samples: List[str] = []

        for info in entries[:MAX_ARCHIVE_ENTRIES]:
            suffix = "/" if info.is_dir() else ""
            entry_lines.append(
                f"  - {info.filename}{suffix} ({_format_byte_size(info.file_size)})"
            )

        for info in entries:
            if len(text_samples) >= MAX_ARCHIVE_TEXT_FILES:
                break
            if info.is_dir() or not _is_safe_archive_member(info.filename):
                continue
            if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                continue
            try:
                with archive.open(info) as member:
                    member_bytes = member.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
            except Exception:
                continue
            if len(member_bytes) > MAX_ARCHIVE_MEMBER_BYTES:
                continue
            sample = _sample_archive_member_text(info.filename, member_bytes)
            if sample:
                text_samples.append(sample)

    lines = [
        f"[Archive: {name}]",
        "- type: zip",
        f"- size: {_format_byte_size(len(raw_bytes))}",
        f"- entries: {len(entries)}",
        "- entry list:",
        *(entry_lines or ["  [empty archive]"]),
    ]
    if len(entries) > MAX_ARCHIVE_ENTRIES:
        lines.append(f"  ...{len(entries) - MAX_ARCHIVE_ENTRIES} more entries")
    if text_samples:
        lines.extend(["- extracted text samples:", *text_samples])
    return "\n".join(lines)


def _summarize_tar_archive(name: str, raw_bytes: bytes) -> str:
    with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:*") as archive:
        members = archive.getmembers()
        entry_lines: List[str] = []
        text_samples: List[str] = []

        for member in members[:MAX_ARCHIVE_ENTRIES]:
            suffix = "/" if member.isdir() else ""
            entry_lines.append(
                f"  - {member.name}{suffix} ({_format_byte_size(member.size)})"
            )

        for member in members:
            if len(text_samples) >= MAX_ARCHIVE_TEXT_FILES:
                break
            if not member.isfile() or not _is_safe_archive_member(member.name):
                continue
            if member.size > MAX_ARCHIVE_MEMBER_BYTES:
                continue
            try:
                extracted = archive.extractfile(member)
                if extracted is None:
                    continue
                member_bytes = extracted.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
            except Exception:
                continue
            if len(member_bytes) > MAX_ARCHIVE_MEMBER_BYTES:
                continue
            sample = _sample_archive_member_text(member.name, member_bytes)
            if sample:
                text_samples.append(sample)

    lines = [
        f"[Archive: {name}]",
        "- type: tar",
        f"- size: {_format_byte_size(len(raw_bytes))}",
        f"- entries: {len(members)}",
        "- entry list:",
        *(entry_lines or ["  [empty archive]"]),
    ]
    if len(members) > MAX_ARCHIVE_ENTRIES:
        lines.append(f"  ...{len(members) - MAX_ARCHIVE_ENTRIES} more entries")
    if text_samples:
        lines.extend(["- extracted text samples:", *text_samples])
    return "\n".join(lines)


def _summarize_gzip_member(name: str, raw_bytes: bytes) -> str:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw_bytes)) as archive:
            member_bytes = archive.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
    except Exception as exc:
        return "\n".join(
            [
                f"[Archive: {name}]",
                "- type: gzip",
                f"- size: {_format_byte_size(len(raw_bytes))}",
                f"- result: unable to inspect gzip payload ({exc})",
            ]
        )

    truncated = len(member_bytes) > MAX_ARCHIVE_MEMBER_BYTES
    if truncated:
        member_bytes = member_bytes[:MAX_ARCHIVE_MEMBER_BYTES]
    inner_name = name[:-3] if name.lower().endswith(".gz") else f"{name}.content"
    sample = _sample_archive_member_text(inner_name, member_bytes)
    lines = [
        f"[Archive: {name}]",
        "- type: gzip",
        f"- compressed size: {_format_byte_size(len(raw_bytes))}",
        f"- sampled payload size: {_format_byte_size(len(member_bytes))}",
    ]
    if truncated:
        lines.append("- note: payload sample was truncated")
    if sample:
        lines.extend(["- extracted text sample:", sample])
    else:
        lines.append("- result: payload is not readable text in the sampled range")
    return "\n".join(lines)


def _summarize_archive_attachment(name: str, raw_bytes: bytes) -> str:
    try:
        if zipfile.is_zipfile(io.BytesIO(raw_bytes)):
            return _summarize_zip_archive(name, raw_bytes)
    except Exception:
        pass

    try:
        return _summarize_tar_archive(name, raw_bytes)
    except tarfile.TarError:
        if _file_extension(name) == ".gz":
            return _summarize_gzip_member(name, raw_bytes)
    except Exception as exc:
        logger.warning(f"Archive attachment analysis failed for {name}: {exc}")

    return "\n".join(
        [
            f"[Archive: {name}]",
            f"- size: {_format_byte_size(len(raw_bytes))}",
            "- result: unsupported or damaged archive; no files were extracted",
        ]
    )


def _unpack_from(fmt: str, raw_bytes: bytes, offset: int) -> tuple:
    size = struct.calcsize(fmt)
    if offset < 0 or offset + size > len(raw_bytes):
        raise ValueError("offset out of range")
    return struct.unpack_from(fmt, raw_bytes, offset)


def _read_c_string(raw_bytes: bytes, offset: int, max_len: int = 512) -> str:
    if offset < 0 or offset >= len(raw_bytes):
        return ""
    end = min(len(raw_bytes), offset + max_len)
    zero_index = raw_bytes.find(b"\x00", offset, end)
    if zero_index >= 0:
        end = zero_index
    return raw_bytes[offset:end].decode("ascii", errors="replace").strip()


def _pe_rva_to_offset(
    sections: List[Dict[str, int]], rva: int, size_of_headers: int
) -> Optional[int]:
    if 0 <= rva < size_of_headers:
        return rva
    for section in sections:
        start = int(section.get("virtual_address") or 0)
        span = max(
            int(section.get("virtual_size") or 0), int(section.get("raw_size") or 0)
        )
        if start <= rva < start + span:
            offset = int(section.get("raw_pointer") or 0) + (rva - start)
            return offset if 0 <= offset < 2**31 else None
    return None


def _parse_pe_imports(
    raw_bytes: bytes,
    sections: List[Dict[str, int]],
    import_rva: int,
    size_of_headers: int,
    is_pe64: bool,
) -> Dict[str, List[str]]:
    imports: Dict[str, List[str]] = {}
    if not import_rva:
        return imports

    descriptor_offset = _pe_rva_to_offset(sections, import_rva, size_of_headers)
    if descriptor_offset is None:
        return imports

    thunk_size = 8 if is_pe64 else 4
    ordinal_mask = 0x8000000000000000 if is_pe64 else 0x80000000

    for descriptor_index in range(64):
        offset = descriptor_offset + descriptor_index * 20
        try:
            original_thunk, _, _, name_rva, first_thunk = _unpack_from(
                "<IIIII", raw_bytes, offset
            )
        except ValueError:
            break
        if not any([original_thunk, name_rva, first_thunk]):
            break

        name_offset = _pe_rva_to_offset(sections, name_rva, size_of_headers)
        dll_name = (
            _read_c_string(raw_bytes, name_offset or -1, 256)
            or f"dll_{descriptor_index}"
        )
        thunk_rva = original_thunk or first_thunk
        thunk_offset = _pe_rva_to_offset(sections, thunk_rva, size_of_headers)
        functions: List[str] = []
        if thunk_offset is not None:
            for function_index in range(80):
                try:
                    if is_pe64:
                        (thunk_value,) = _unpack_from(
                            "<Q", raw_bytes, thunk_offset + function_index * thunk_size
                        )
                    else:
                        (thunk_value,) = _unpack_from(
                            "<I", raw_bytes, thunk_offset + function_index * thunk_size
                        )
                except ValueError:
                    break
                if thunk_value == 0:
                    break
                if thunk_value & ordinal_mask:
                    functions.append(f"ordinal:{thunk_value & 0xFFFF}")
                    continue
                hint_name_offset = _pe_rva_to_offset(
                    sections, int(thunk_value), size_of_headers
                )
                function_name = _read_c_string(
                    raw_bytes, (hint_name_offset or -2) + 2, 256
                )
                if function_name:
                    functions.append(function_name)
                if len(functions) >= 40:
                    break
        imports[dll_name] = functions
    return imports


def _parse_pe_summary(raw_bytes: bytes) -> List[str]:
    try:
        if len(raw_bytes) < 0x40 or raw_bytes[:2] != b"MZ":
            return []
        (pe_offset,) = _unpack_from("<I", raw_bytes, 0x3C)
        if pe_offset <= 0 or raw_bytes[pe_offset : pe_offset + 4] != b"PE\x00\x00":
            return ["- PE: invalid PE signature"]

        coff_offset = pe_offset + 4
        machine, section_count, timestamp, _, _, optional_size, characteristics = (
            _unpack_from("<HHIIIHH", raw_bytes, coff_offset)
        )
        optional_offset = coff_offset + 20
        (magic,) = _unpack_from("<H", raw_bytes, optional_offset)
        is_pe64 = magic == 0x20B
        pe_format = (
            "PE32+"
            if is_pe64
            else "PE32"
            if magic == 0x10B
            else f"unknown optional magic 0x{magic:X}"
        )
        (entry_point_rva,) = _unpack_from("<I", raw_bytes, optional_offset + 16)
        if is_pe64:
            (image_base,) = _unpack_from("<Q", raw_bytes, optional_offset + 24)
            data_directory_offset = optional_offset + 112
        else:
            (image_base,) = _unpack_from("<I", raw_bytes, optional_offset + 28)
            data_directory_offset = optional_offset + 96
        (size_of_headers,) = _unpack_from("<I", raw_bytes, optional_offset + 60)
        (subsystem,) = _unpack_from("<H", raw_bytes, optional_offset + 68)
        import_rva, import_size = _unpack_from(
            "<II", raw_bytes, data_directory_offset + 8
        )

        sections: List[Dict[str, int]] = []
        section_offset = optional_offset + optional_size
        for index in range(section_count):
            current_offset = section_offset + index * 40
            (
                raw_name,
                virtual_size,
                virtual_address,
                raw_size,
                raw_pointer,
                _,
                _,
                _,
                _,
                section_characteristics,
            ) = _unpack_from("<8sIIIIIIHHI", raw_bytes, current_offset)
            section_name = (
                raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace")
                or f"section_{index}"
            )
            sections.append(
                {
                    "name": section_name,
                    "virtual_size": int(virtual_size),
                    "virtual_address": int(virtual_address),
                    "raw_size": int(raw_size),
                    "raw_pointer": int(raw_pointer),
                    "characteristics": int(section_characteristics),
                }
            )

        timestamp_text = "unknown"
        if timestamp:
            try:
                timestamp_text = datetime.fromtimestamp(
                    timestamp, tz=timezone.utc
                ).isoformat()
            except Exception:
                timestamp_text = f"raw:{timestamp}"

        lines = [
            f"- PE: {pe_format} {PE_MACHINE_TYPES.get(machine, hex(machine))}",
            f"- subsystem: {PE_SUBSYSTEM_TYPES.get(subsystem, str(subsystem))}",
            f"- timestamp: {timestamp_text}",
            f"- characteristics: 0x{characteristics:04X}",
            f"- entry point RVA: 0x{entry_point_rva:X}",
            f"- image base: 0x{image_base:X}",
            f"- sections: {section_count}",
        ]

        for section in sections[:12]:
            lines.append(
                "  - "
                f"{section['name']}: "
                f"VA 0x{section['virtual_address']:X}, "
                f"VSZ {_format_byte_size(section['virtual_size'])}, "
                f"RAW {_format_byte_size(section['raw_size'])}"
            )
        if section_count > 12:
            lines.append(f"  ...{section_count - 12} more sections")

        imports = _parse_pe_imports(
            raw_bytes, sections, import_rva, size_of_headers, is_pe64
        )
        if imports:
            lines.append(
                f"- import table: RVA 0x{import_rva:X}, size {_format_byte_size(import_size)}"
            )
            for dll_name, functions in list(imports.items())[:18]:
                preview = (
                    ", ".join(functions[:18]) if functions else "[names unavailable]"
                )
                if len(functions) > 18:
                    preview += f", ...{len(functions) - 18} more"
                lines.append(f"  - {dll_name}: {preview}")
            if len(imports) > 18:
                lines.append(f"  ...{len(imports) - 18} more DLLs")
        else:
            lines.append("- import table: not found or not parseable")
        return lines
    except Exception as exc:
        logger.warning(f"PE static analysis failed: {exc}")
        return ["- PE: parse failed"]


def _extract_printable_strings(raw_bytes: bytes) -> List[str]:
    sample = raw_bytes[:MAX_BINARY_STRING_SCAN_BYTES]
    candidates: List[str] = []
    for match in re.finditer(rb"[ -~]{4,}", sample):
        candidates.append(match.group(0).decode("ascii", errors="replace"))
    for match in re.finditer(rb"(?:[\x20-\x7E]\x00){4,}", sample):
        try:
            candidates.append(match.group(0).decode("utf-16-le", errors="replace"))
        except Exception:
            continue

    interesting_pattern = re.compile(
        r"(https?://|www\.|\.dll\b|\.exe\b|\.bat\b|\.ps1\b|cmd\.exe|powershell|"
        r"CreateProcess|LoadLibrary|GetProcAddress|Reg(Open|Set|Query)|HKEY_|HKLM|HKCU|"
        r"Software\\|AppData|Temp\\|C:\\|/bin/|/usr/)",
        re.IGNORECASE,
    )
    seen = set()
    interesting: List[str] = []
    fallback: List[str] = []
    for candidate in candidates:
        cleaned = re.sub(r"\s+", " ", candidate).strip()
        if len(cleaned) < 4 or cleaned in seen:
            continue
        seen.add(cleaned)
        target = interesting if interesting_pattern.search(cleaned) else fallback
        target.append(cleaned[:240])
        if len(interesting) >= MAX_BINARY_STRINGS:
            break

    result = interesting[:MAX_BINARY_STRINGS]
    if len(result) < min(30, MAX_BINARY_STRINGS):
        result.extend(fallback[: min(30, MAX_BINARY_STRINGS) - len(result)])
    return result[:MAX_BINARY_STRINGS]


def _summarize_binary_attachment(name: str, raw_bytes: bytes, mime_type: str) -> str:
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    md5 = hashlib.md5(raw_bytes).hexdigest()
    magic = raw_bytes[:16].hex(" ")
    lines = [
        f"[Binary: {name}]",
        "- analysis: static only; the file was not executed",
        f"- mime: {mime_type or 'unknown'}",
        f"- size: {_format_byte_size(len(raw_bytes))}",
        f"- sha256: {sha256}",
        f"- md5: {md5}",
        f"- magic bytes: {magic or '[empty]'}",
    ]

    if raw_bytes.startswith(b"MZ"):
        lines.extend(_parse_pe_summary(raw_bytes))
    elif raw_bytes.startswith(b"\x7fELF"):
        lines.append("- format: ELF executable or shared object")

    strings = _extract_printable_strings(raw_bytes)
    if strings:
        lines.append("- notable strings:")
        lines.extend(f"  - {text}" for text in strings)
    else:
        lines.append("- notable strings: none found in sampled bytes")
    return "\n".join(lines)


async def transcribe_audio_files(
    files: Optional[List[Dict[str, Any]]],
    asr_engine: Optional[ASRInterface],
) -> List[str]:
    if not files or asr_engine is None:
        return []

    notes: List[str] = []
    audio_items = [
        file for file in files if isinstance(file, dict) and _is_audio_upload(file)
    ][:3]

    for index, file in enumerate(audio_items, start=1):
        name = str(file.get("name") or f"audio-{index}").strip() or f"audio-{index}"
        mime_hint = str(file.get("mime_type") or file.get("type") or "").strip()
        mime_type, raw_bytes = _decode_data_url(str(file.get("data") or ""))
        mime_type = mime_type or mime_hint
        if not raw_bytes:
            notes.append(f"- {name}: [音檔讀取失敗，沒有可用資料]")
            continue

        audio = _audio_bytes_to_float32(raw_bytes, mime_type)
        if audio.size == 0:
            notes.append(f"- {name}: [音檔格式暫時無法解析，建議使用 WAV/MP3]")
            continue

        try:
            text = (await asr_engine.async_transcribe_np(audio)).strip()
        except Exception as exc:
            logger.warning(f"Audio attachment transcription failed for {name}: {exc}")
            text = ""

        if text:
            notes.append(f"- {name}: {text}")
        else:
            notes.append(f"- {name}: [未辨識到清楚語音]")
    return notes


async def summarize_uploaded_files(
    files: Optional[List[Dict[str, Any]]],
    asr_engine: Optional[ASRInterface],
) -> List[str]:
    if not files:
        return []

    notes: List[str] = []
    audio_files = [
        file for file in files if isinstance(file, dict) and _is_audio_upload(file)
    ]
    audio_notes = await transcribe_audio_files(files, asr_engine)
    if audio_notes:
        notes.append("[Audio file transcription]\n" + "\n".join(audio_notes))
    elif audio_files and asr_engine is None:
        names = ", ".join(
            _safe_display_name(file.get("name") or "audio") for file in audio_files[:3]
        )
        notes.append(
            f"[Audio file transcription]\n- {names}: ASR engine is not available."
        )

    for index, file in enumerate(files, start=1):
        if not isinstance(file, dict) or _is_audio_upload(file):
            continue

        name = _safe_display_name(file.get("name") or f"file-{index}", f"file-{index}")
        mime_hint = str(file.get("mime_type") or file.get("type") or "").strip().lower()
        data_mime, raw_bytes = _decode_data_url(str(file.get("data") or ""))
        mime_type = mime_hint or data_mime
        if not raw_bytes:
            notes.append(
                "\n".join(
                    [
                        f"[File: {name}]",
                        f"- mime: {mime_type or 'unknown'}",
                        "- result: file payload could not be decoded",
                    ]
                )
            )
            continue

        kind = _classify_uploaded_file(file, name, mime_type, raw_bytes)
        if kind == "image":
            continue
        if kind in {"text", "code"}:
            notes.append(_summarize_text_attachment(name, raw_bytes, kind))
        elif kind == "archive":
            notes.append(_summarize_archive_attachment(name, raw_bytes))
        else:
            notes.append(_summarize_binary_attachment(name, raw_bytes, mime_type))

    return notes


async def process_agent_output(
    output: Union[AudioOutput, SentenceOutput],
    character_config: Any,
    live2d_model: Live2dModel,
    tts_engine: TTSInterface,
    websocket_send: WebSocketSend,
    tts_manager: TTSTaskManager,
    translate_engine: Optional[Any] = None,
    defer_sentence_voice: bool = False,
) -> str:
    """Process agent output with character information and optional translation"""
    output.display_text.name = character_config.character_name
    output.display_text.avatar = character_config.avatar

    full_response = ""
    try:
        if isinstance(output, SentenceOutput):
            full_response = await handle_sentence_output(
                output,
                live2d_model,
                tts_engine,
                websocket_send,
                tts_manager,
                translate_engine,
                defer_voice=defer_sentence_voice,
            )
        elif isinstance(output, AudioOutput):
            full_response = await handle_audio_output(output, websocket_send)
        else:
            logger.warning(f"Unknown output type: {type(output)}")
    except Exception as e:
        logger.error(f"Error processing agent output: {e}")
        await websocket_send(
            json.dumps(
                {"type": "error", "message": f"Error processing response: {str(e)}"}
            )
        )

    return full_response


async def handle_sentence_output(
    output: SentenceOutput,
    live2d_model: Live2dModel,
    tts_engine: TTSInterface,
    websocket_send: WebSocketSend,
    tts_manager: TTSTaskManager,
    translate_engine: Optional[Any] = None,
    defer_voice: bool = False,
) -> str:
    """
    Dual-flow pipeline (recommended):

    - Subtitle lane: always Traditional Chinese (display_text.text), streamed to frontend as SILENT payloads.
    - Voice lane: one short spoken Japanese line rendered from a sanitized, speakable Chinese source.
    - Emotion lane: derived from translate_engine (bridge) if available; otherwise fallback to inline tags (legacy).

    This avoids long list/step content being spoken and greatly reduces playback queue / timeouts.
    """
    if output.speech_lane:
        # Display only; speech is queued once after the final tool-free completion.
        visible = output.display_text.text
        tags = []  # Emotion comes from the footer; display/code bytes stay intact.
        display = copy.deepcopy(output.display_text)
        display.text = visible
        await tts_manager.speak("", display, output.actions, live2d_model, tts_engine, websocket_send, display_append=True)
        tts_manager.add_deferred_speech(display_text=visible, tts_text="", display=display,
                                       actions=output.actions, emotion_tags=tags)
        return visible
    speech_policy = SpeechPolicyEngine()
    presentation = speech_policy.create_envelope(response_type="chat")
    full_response = ""
    full_zh = ""
    full_tts = ""
    speech_zh_parts: List[str] = []
    pending_tags: List[str] = []
    last_display = None
    last_actions = None
    pronunciation_entries = (
        getattr(translate_engine, "pronunciation_entries", [])
        if translate_engine
        else []
    )

    async def _emit_emotion_from_key(key: str) -> None:
        k = _canonicalize_emotion(key)
        if not k:
            return
        try:
            await websocket_send(
                json.dumps(
                    {"type": "emotion", "emotion": k, "tags": [k]}, ensure_ascii=False
                )
            )
            logger.info(f"🎭 Emitted emotion tags: {[k]}")
        except Exception as e:
            logger.warning(f"Failed to emit emotion tags: {e}")

    async def _emit_emotion(tags_to_send: List[str]) -> None:
        if not tags_to_send:
            return
        canon_tags = [_canonicalize_emotion(t) for t in tags_to_send if t]
        canon_tags = [t for t in canon_tags if t]
        if not canon_tags:
            return
        try:
            await websocket_send(
                json.dumps(
                    {"type": "emotion", "emotion": canon_tags[-1], "tags": canon_tags},
                    ensure_ascii=False,
                )
            )
            logger.info(f"🎭 Emitted emotion tags: {canon_tags}")
        except Exception as e:
            logger.warning(f"Failed to emit emotion tags: {e}")

    async def _render_spoken_ja(text_zh: str) -> str:
        """
        Call bridge-backed speech renderer if available.
        translate_engine.translate(text) should return Japanese; if engine exposes last_emotion, we use it.
        """
        if not text_zh:
            return ""
        if not translate_engine:
            return ""
        try:
            ja = await asyncio.to_thread(translate_engine.translate, text_zh)
            return (ja or "").strip()
        except Exception as e:
            logger.warning(f"Speech render failed: {e}")
            return ""

    # Stream subtitle updates as silent payloads
    async for display_text, tts_text, actions in output:
        raw_disp = getattr(display_text, "text", "") if display_text is not None else ""
        tags, clean_disp = _extract_emotion_tags(raw_disp)
        if tags:
            pending_tags.extend(tags)

        if clean_disp:
            presentation.append_display(raw_text=raw_disp, display_text=clean_disp)
            full_response += clean_disp
            full_zh += clean_disp
            tts_piece = str(tts_text or "")
            full_tts += tts_piece
            if not defer_voice:
                speech_source = _build_speech_source(
                    clean_disp,
                    tts_piece,
                    pronunciation_entries,
                )
                if speech_source:
                    speech_zh_parts.append(speech_source)
            last_display = display_text
            last_actions = actions
    # Send ONE silent subtitle payload (Chinese) to create/update the assistant bubble.
    # This avoids subtitle duplication caused by progressive append behavior in some frontends.
    if full_zh.strip():
        if last_display is not None:
            dt_show = copy.deepcopy(last_display)
        else:
            dt_show = copy.deepcopy(getattr(output, "display_text", None))
        if dt_show is not None:
            dt_show.text = full_zh.strip()
            await tts_manager.speak(
                tts_text="",
                display_text=dt_show,
                actions=last_actions,
                live2d_model=live2d_model,
                tts_engine=tts_engine,
                websocket_send=websocket_send,
            )

    if defer_voice:
        if full_zh.strip():
            tts_manager.add_deferred_speech(
                display_text=full_zh.strip(),
                tts_text=full_tts.strip(),
                display=last_display,
                actions=last_actions,
                emotion_tags=pending_tags,
            )
        return full_response

    # Final: render ONE short spoken Japanese line from the speech-source lane.
    # Keep display and speech intentionally separate: visual-only details stay visible
    # but do not get fed into Japanese TTS.
    full_zh_text = full_zh.strip()
    speech_plan = _build_speech_plan(
        full_zh_text,
        full_tts,
        pronunciation_entries,
    )
    adapter_source = _build_spoken_adapter_source(
        full_zh_text,
        full_tts,
        pronunciation_entries,
    )
    digest_source = _build_speech_digest_source_from_plan(speech_plan)
    renderer_source, renderer_source_kind = _choose_speech_renderer_source(
        adapter_source=adapter_source,
        digest_source=digest_source,
    )
    speech_zh_text = renderer_source or _trim_speech_source(" ".join(speech_zh_parts))
    speech_policy.set_source(presentation, speech_zh_text)
    presentation.metadata["speech_plan"] = [
        {
            "kind": item.get("kind", ""),
            "reason": item.get("reason", ""),
            "text": _compact_tts_debug_text(item.get("text", ""), max_len=120),
        }
        for item in speech_plan
    ]
    if adapter_source:
        presentation.metadata["speech_adapter_source"] = _compact_tts_debug_text(
            adapter_source,
            max_len=240,
        )
    if digest_source:
        presentation.metadata["speech_digest_source"] = _compact_tts_debug_text(
            digest_source,
            max_len=240,
        )
    presentation.metadata["speech_renderer_source_kind"] = renderer_source_kind
    if full_zh_text and not presentation.speech_source:
        logger.info(
            "Speech-source lane is empty after sanitizing; display-only response will stay silent."
        )

    rendered_ja = await _render_spoken_ja(presentation.speech_source)
    spoken_ja, tts_guard_reason, pronunciation_hits = (
        _finalize_rendered_japanese_for_tts(
            rendered_ja,
            pronunciation_entries,
        )
    )
    if spoken_ja and spoken_ja.strip() == presentation.speech_source:
        logger.warning(
            "Speech renderer returned the original subtitle text; skip voice lane to avoid feeding zh text into ja TTS."
        )
        spoken_ja = ""
        tts_guard_reason = "same_as_source"
    provider = (
        getattr(translate_engine, "last_provider", "") if translate_engine else ""
    )
    speech_repaired = (
        bool(getattr(translate_engine, "last_speech_repaired", False))
        if translate_engine
        else False
    )
    translate_only_block_reason = _translate_only_block_reason(
        provider,
        presentation.speech_source,
        spoken_ja,
    )
    if spoken_ja and translate_only_block_reason:
        logger.warning(
            "Translate-only speech fallback is too long for TTS; keeping details display-only. provider={} reason={}",
            provider or "unknown",
            translate_only_block_reason,
        )
        spoken_ja = ""
        tts_guard_reason = translate_only_block_reason
    if not spoken_ja and tts_manager.can_queue_speech_fallback():
        fallback_source = _choose_renderer_failure_fallback_source(
            renderer_source=renderer_source,
            digest_source=digest_source,
            adapter_source=adapter_source,
            speech_source=presentation.speech_source,
            speech_plan=speech_plan,
        )
        fallback_ja, fallback_reason, fallback_hits = (
            _build_renderer_failure_fallback_ja(
                tts_guard_reason,
                fallback_source,
                pronunciation_entries,
            )
        )
        if fallback_ja:
            logger.warning(
                "Speech renderer produced no usable TTS; queueing one safe fallback line. reason={}",
                tts_guard_reason,
            )
            spoken_ja = fallback_ja
            tts_guard_reason = fallback_reason
            pronunciation_hits = sorted(set([*pronunciation_hits, *fallback_hits]))
            tts_manager.mark_speech_fallback_queued()
    emotion_key = (
        getattr(translate_engine, "last_emotion", "") if translate_engine else ""
    )
    presentation.expression_hint = _canonicalize_emotion(
        emotion_key or (pending_tags[-1] if pending_tags else "neutral")
    )
    presentation.attach_speech_result(
        rendered_text=rendered_ja,
        spoken_text=spoken_ja,
        guard_reason=tts_guard_reason,
        provider=provider,
        pronunciation_hits=pronunciation_hits,
        speech_repaired=speech_repaired,
    )
    tts_segments: list[str] = []
    budget_truncated = False
    if presentation.spoken_text:
        tts_segments, budget_truncated = _select_spoken_tts_segments(
            presentation.spoken_text
        )
        presentation.metadata["tts_segment_count"] = len(tts_segments)
        presentation.metadata["tts_budget_truncated"] = budget_truncated
    _log_tts_pipeline(
        speech_source=presentation.speech_source,
        rendered_ja=rendered_ja,
        final_tts=presentation.spoken_text,
        guard_reason=tts_guard_reason,
        provider=provider,
        pronunciation_hits=pronunciation_hits,
        speech_repaired=speech_repaired,
        presentation=presentation,
    )

    # Prefer bridge-derived emotion; fallback to inline tags; else neutral
    if emotion_key:
        await _emit_emotion_from_key(emotion_key)
    elif pending_tags:
        await _emit_emotion(pending_tags)
    else:
        await _emit_emotion_from_key("neutral")

    if tts_segments:
        # Subtitle has already been updated via 'full-text', so avoid re-sending it here to prevent duplicates.
        if last_display is not None:
            dt2 = copy.deepcopy(last_display)
            dt2.text = ""
        else:
            dt2 = copy.deepcopy(getattr(output, "display_text", None))
            if dt2 is not None:
                dt2.text = ""

        for tts_segment in tts_segments:
            await tts_manager.speak(
                tts_text=tts_segment,
                display_text=dt2,
                actions=last_actions,
                live2d_model=live2d_model,
                tts_engine=tts_engine,
                websocket_send=websocket_send,
            )
    else:
        logger.warning(
            "No spoken Japanese generated; skipping voice lane for this turn."
        )

    return full_response


def _natural_speech_chunks(spoken: str, *, utterance=False, wire_fields=None) -> list[str]:
    """Keep short utterances intact and split long speech at natural boundaries."""
    # The central Voice v1 owner accepts 2000 Unicode characters per POST.
    # A 2000-character all-non-BMP string can also exceed its 16384-byte JSON body.
    def fits(text):
        body = json.dumps(dict(wire_fields or {"voice": "kuro", "language": "ja", "speed_factor": 1.0}, text=text))
        return len(text) <= 2000 and len(body.encode("ascii")) <= 16384

    if not spoken.strip():
        return []
    pairs = {"「": "」", "『": "』", "（": "）", "(": ")", "【": "】"}
    stack, units = [], []
    start = 0
    for i, ch in enumerate(spoken):
        if ch in pairs:
            stack.append(pairs[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
        if not stack and ch in "。！？!?\n" and (i + 1 == len(spoken) or spoken[i+1] not in "。！？!?"):
            unit = spoken[start:i+1]
            if unit.strip():
                units.append(unit)
                start = i+1
    if start < len(spoken):
        if spoken[start:].strip() or not units:
            units.append(spoken[start:])
        else:
            units[-1] += spoken[start:]
    # A 129-character unpunctuated WAV was verified through its audible ending.
    # A legal 2000-character request failed inference twice. For long prose this
    # is a preferred break point: a whole phrase or number may be longer.
    preferred = 129
    has_numeric_fragment = any(not any(ch.isalpha() for ch in part) for part in units)
    if len(spoken) <= preferred and fits(spoken) and (utterance or has_numeric_fragment):
        return [spoken]
    clause_break = re.compile(r"[、，；;：:\s]+|(?<!\d),(?!\d)|(?:ました|でした|ません|でしょう|ます|です)(?!が|から|けれど)")
    chunks = []
    for unit in units:
        while len(unit) > preferred or not fits(unit):
            low, end = 0, min(len(unit), 2000)
            while low < end:
                middle = (low + end + 1) // 2
                if fits(unit[:middle]):
                    low = middle
                else:
                    end = middle - 1
            target = min(end, preferred)
            boundaries = [m.end() for m in clause_break.finditer(unit, 0, end)
                          if m.end() - target < target]
            cut = min(boundaries, key=lambda pos: abs(pos - target)) if boundaries else target
            # A complete grammatical phrase can exceed the preferred size.
            # Keep decimal, signed, grouped and percentage values together.
            numeric = r"[-+−]?\d+(?:,\d{3})*(?:\.\d+)?[%％]?"
            for number in re.finditer(numeric, unit):
                if number.start() >= cut:
                    break
                if cut < number.end():
                    cut = number.start() or number.end()
                    break
            if cut <= 0 or cut > end:
                raise ValueError("unsplittable_numeric_speech")
            chunks.append(unit[:cut])
            unit = unit[cut:]
        if unit.strip():
            chunks.append(unit)
    return chunks


async def queue_generated_speech(
    *, lane: dict | None, settings: dict, tts_manager: TTSTaskManager,
    tts_engine: TTSInterface, live2d_model: Live2dModel, websocket_send: WebSocketSend,
    pronunciation_entries: list[PronunciationEntry] | None = None,
    completed_display: str = "",
) -> None:
    """Deterministic final lane -> existing central TTS owner. No Bridge/LLM IO."""
    deferred = tts_manager.pop_deferred_speech() or {}
    state = (lane or {}).get("state", "missing")
    spoken, reason = "", state
    playable = state in {"ready", "semantic_unverified"}
    if playable:
        # Detailed passages have already been validated independently; the v2
        # single-footer size guard does not bound the whole narrated answer.
        spoken = lane.get("text", "")
        reason = "ready"
    display_ack = (state == "missing" and settings.get("route") == "dual_lane"
                   and settings["locale"] == "ja-JP" and len(completed_display) >= 800
                   and len(re.findall(r"(?m)^[ \t]*(?:[-*•]|\d+[.)、])[ \t]+\S", completed_display)) >= 6)
    if display_ack:
        # An acknowledgment of an already completed on-screen list, never a
        # generated summary or a repair of rejected/malformed semantic speech.
        spoken, reason = SpeechPolicyEngine().validate_lane(SPEECH_POLICY_DETAIL_ITEMS_JA, "ja-JP")
        reason = "missing_display_acknowledgment" if spoken else reason
    # A model can also emit just a stock screen notice. A real ACK for the
    # notice does not establish that the requested answer was spoken.
    notice_only = spoken.strip() in {
        SPEECH_POLICY_CODE_JA, SPEECH_POLICY_TABLE_JA, SPEECH_POLICY_URL_JA,
        SPEECH_POLICY_ERROR_JA, SPEECH_POLICY_STOCK_NUMBERS_JA, SPEECH_POLICY_DETAIL_ITEMS_JA,
    }
    if settings["locale"] != "ja-JP":
        spoken, reason = "", "locale_voice_unverified"
    if spoken and tts_engine is None:
        spoken, reason = "", "voice_unavailable"
    chunks = []
    hits = []
    if spoken:
        units = (lane or {}).get("speech") or [{"text": spoken, "source_ids": []}]
        if display_ack:
            units = [{"text": spoken, "source_ids": []}]
        wire_fields = None
        if isinstance(getattr(tts_engine, "voice_id", None), str) and tts_engine.voice_id:
            if hasattr(type(tts_engine), "voice_payload"):
                wire_fields = tts_engine.voice_payload()
            else:
                wire_fields = dict(voice=tts_engine.voice_id, language=tts_engine.text_lang, speed_factor=tts_engine.speed_factor)
        for n, unit in enumerate(units, 1):
            value, why = SpeechPolicyEngine().validate_lane(unit["text"], settings["locale"])
            if value:
                before = value
                value, replacements = apply_pronunciation(value, pronunciation_entries)
                if replacements and (_critical_values(before) != _critical_values(value)
                                     or _semantic_numbers(before) != _semantic_numbers(value)
                                     or _semantic_flags(before) != _semantic_flags(value)):
                    value, replacements = before, []
                hits.extend(replacements)
                value, why = SpeechPolicyEngine().validate_lane(value, settings["locale"])
            if not value:
                tts_manager.missing_units.add(n)
                reason = why
                continue
            try:
                parts = _natural_speech_chunks(value, utterance=bool(unit.get("source_ids")), wire_fields=wire_fields)
            except ValueError:
                tts_manager.missing_units.add(n)
                continue
            ids = tuple(unit.get("source_ids", []))
            # Dependents share an explicit semantic source. Unanchored sentences
            # can be synthesized independently. Keep price/condition text together.
            group = frozenset(ids) if ids else None
            chunks.extend((part, group) for part in parts)
        if not chunks:
            spoken = ""
    if spoken and reason == "ready" and state == "semantic_unverified":
        reason = state  # Text/pronunciation guards do not verify semantics.
    tts_manager.speech_metrics.update(route="dual_lane", state=reason, bridge_requests=0,
                                     lane_state=state,
                                     speech_ready_at=time.monotonic(), pronunciation_hits=len(hits),
                                     contract=(lane or {}).get("contract", "missing"),
                                     anchors=len((lane or {}).get("anchors", [])) if playable else None,
                                     semantic_segments=len((lane or {}).get("speech", [])) if playable else None)
    diagnostics = (lane or {}).get("diagnostics", {})
    if diagnostics:
        tts_manager.speech_metrics["validation"] = diagnostics
    tts_manager.missing_units.update((lane or {}).get("missing_units", []))
    if not spoken:
        # Silent Display payloads have no synthesis tasks for finalization to
        # await. Drain them before completion clears the existing sender queue.
        await tts_manager._payload_queue.join()
        await websocket_send(json.dumps({"type": "speech-status", "status": "unavailable",
                                         "reason": reason, "locale": settings["locale"],
                                         "validation": diagnostics, "missing_units": sorted(tts_manager.missing_units)}))
        return
    if display_ack or notice_only:
        tts_manager.speech_metrics["delivery"] = "display_acknowledgment"
        await websocket_send(json.dumps({"type": "speech-status", "status": "fallback",
                                         "reason": "missing" if display_ack else "notice_only",
                                         "locale": settings["locale"],
                                         "delivery": "display_acknowledgment"}))
    if reason == "semantic_unverified":
        await websocket_send(json.dumps({"type": "speech-status", "status": "degraded",
                                         "reason": reason, "locale": settings["locale"],
                                         "validation": diagnostics}))
    emotion = _canonicalize_emotion((lane or {}).get("emotion", "neutral"))
    await websocket_send(json.dumps({"type": "emotion", "emotion": emotion, "tags": [emotion]}))
    display = copy.deepcopy(deferred.get("display")) or DisplayText(text="")
    display.text = ""  # Never put the speech transcript in Chat/History/subtitles.
    tts_manager.speech_metrics['tts_chunks'] = len(chunks)
    for index, (chunk, group) in enumerate(chunks):
        await tts_manager.speak(chunk, display, deferred.get("actions") if index == 0 else None,
                                live2d_model, tts_engine, websocket_send, speech_group=group,
                                segment_id=index + 1)


async def flush_deferred_sentence_speech(
    *,
    live2d_model: Live2dModel,
    tts_engine: TTSInterface,
    websocket_send: WebSocketSend,
    tts_manager: TTSTaskManager,
    translate_engine: Optional[Any] = None,
) -> None:
    deferred = tts_manager.pop_deferred_speech()
    if not deferred:
        return

    display_text_source = str(deferred.get("display_text") or "")
    tts_text_source = str(deferred.get("tts_text") or "")
    last_display = deferred.get("display")
    last_actions = deferred.get("actions")
    pending_tags = [
        str(tag) for tag in deferred.get("emotion_tags", []) if str(tag or "").strip()
    ]
    pronunciation_entries = (
        getattr(translate_engine, "pronunciation_entries", [])
        if translate_engine
        else []
    )

    speech_policy = SpeechPolicyEngine()
    presentation = speech_policy.create_envelope(response_type="chat")
    presentation.append_display(
        raw_text=display_text_source,
        display_text=display_text_source,
    )

    async def emit_emotion_from_key(key: str) -> None:
        k = _canonicalize_emotion(key)
        if not k:
            return
        try:
            await websocket_send(
                json.dumps(
                    {"type": "emotion", "emotion": k, "tags": [k]}, ensure_ascii=False
                )
            )
            logger.info(f"🎭 Emitted emotion tags: {[k]}")
        except Exception as e:
            logger.warning(f"Failed to emit emotion tags: {e}")

    async def emit_emotion(tags_to_send: List[str]) -> None:
        canon_tags = [_canonicalize_emotion(t) for t in tags_to_send if t]
        canon_tags = [t for t in canon_tags if t]
        if not canon_tags:
            return
        try:
            await websocket_send(
                json.dumps(
                    {"type": "emotion", "emotion": canon_tags[-1], "tags": canon_tags},
                    ensure_ascii=False,
                )
            )
            logger.info(f"🎭 Emitted emotion tags: {canon_tags}")
        except Exception as e:
            logger.warning(f"Failed to emit emotion tags: {e}")

    async def render_spoken_ja(text_zh: str) -> str:
        if not text_zh or not translate_engine:
            return ""
        try:
            ja = await asyncio.to_thread(translate_engine.translate, text_zh)
            return (ja or "").strip()
        except Exception as e:
            logger.warning(f"Speech render failed: {e}")
            return ""

    speech_plan = _build_speech_plan(
        display_text_source,
        tts_text_source,
        pronunciation_entries,
    )
    adapter_source = _build_spoken_adapter_source(
        display_text_source,
        tts_text_source,
        pronunciation_entries,
    )
    digest_source = _build_speech_digest_source_from_plan(speech_plan)
    renderer_source, renderer_source_kind = _choose_speech_renderer_source(
        adapter_source=adapter_source,
        digest_source=digest_source,
    )
    source_segments = [
        item["text"]
        for item in speech_plan
        if item.get("kind") == SPEECH_PLAN_SOURCE and item.get("text")
    ]
    speech_zh_text = _trim_speech_source(" ".join(source_segments))
    speech_policy.set_source(presentation, speech_zh_text)
    presentation.metadata["speech_plan"] = [
        {
            "kind": item.get("kind", ""),
            "reason": item.get("reason", ""),
            "text": _compact_tts_debug_text(item.get("text", ""), max_len=120),
        }
        for item in speech_plan
    ]
    if adapter_source:
        presentation.metadata["speech_adapter_source"] = _compact_tts_debug_text(
            adapter_source,
            max_len=240,
        )
    if digest_source:
        presentation.metadata["speech_digest_source"] = _compact_tts_debug_text(
            digest_source,
            max_len=240,
        )
    presentation.metadata["speech_renderer_source_kind"] = renderer_source_kind
    if display_text_source.strip() and not speech_plan:
        logger.info(
            "Deferred speech-source lane is empty after sanitizing; display-only response will stay silent."
        )

    queued_spoken_count = 0
    fallback_source = _choose_renderer_failure_fallback_source(
        renderer_source=renderer_source,
        digest_source=digest_source,
        adapter_source=adapter_source,
        speech_source=speech_zh_text,
        speech_plan=speech_plan,
    )
    fallback_guard_reason = ""
    used_renderer = False

    async def queue_spoken_text(spoken_text: str) -> None:
        if last_display is not None:
            dt = copy.deepcopy(last_display)
            dt.text = ""
        else:
            dt = DisplayText(text="")

        await tts_manager.speak(
            tts_text=spoken_text,
            display_text=dt,
            actions=last_actions,
            live2d_model=live2d_model,
            tts_engine=tts_engine,
            websocket_send=websocket_send,
        )

    if renderer_source and translate_engine:
        rendered_ja = await render_spoken_ja(renderer_source)
        spoken_ja, tts_guard_reason, pronunciation_hits = (
            _finalize_rendered_japanese_for_tts(
                rendered_ja,
                pronunciation_entries,
            )
        )
        if spoken_ja and spoken_ja.strip() == renderer_source:
            logger.warning(
                "Speech adapter returned the original subtitle text; falling back to deterministic speech plan."
            )
            spoken_ja = ""
            tts_guard_reason = "same_as_adapter_source"
        provider = getattr(translate_engine, "last_provider", "") if translate_engine else ""
        speech_repaired = (
            bool(getattr(translate_engine, "last_speech_repaired", False))
            if translate_engine
            else False
        )
        translate_only_block_reason = _translate_only_block_reason(
            provider,
            renderer_source,
            spoken_ja,
        )
        if spoken_ja and translate_only_block_reason:
            logger.warning(
                "Translate-only speech adapter is too long for TTS; falling back to deterministic speech plan. provider={} reason={}",
                provider or "unknown",
                translate_only_block_reason,
            )
            spoken_ja = ""
            tts_guard_reason = translate_only_block_reason

        adapter_presentation = speech_policy.create_envelope(response_type="chat")
        adapter_presentation.append_display(
            raw_text=display_text_source,
            display_text=display_text_source,
        )
        speech_policy.set_source(adapter_presentation, renderer_source)
        adapter_presentation.expression_hint = presentation.expression_hint
        adapter_presentation.metadata.update(
            {
                "policy_kind": f"speech_{renderer_source_kind}",
                "policy_reason": (
                    "digest_spoken_adapter"
                    if renderer_source_kind == "digest"
                    else "faithful_spoken_adapter"
                ),
                "segment_index": 1,
                "segment_count": 1,
                "fallback_plan": presentation.metadata.get("speech_plan", []),
                "speech_renderer_source_kind": renderer_source_kind,
            }
        )
        adapter_presentation.attach_speech_result(
            rendered_text=rendered_ja,
            spoken_text=spoken_ja,
            guard_reason=tts_guard_reason,
            provider=provider,
            pronunciation_hits=pronunciation_hits,
            speech_repaired=speech_repaired,
        )
        tts_segments: list[str] = []
        budget_truncated = False
        if adapter_presentation.spoken_text:
            tts_segments, budget_truncated = _select_spoken_tts_segments(
                adapter_presentation.spoken_text
            )
            adapter_presentation.metadata["tts_segment_count"] = len(tts_segments)
            adapter_presentation.metadata["tts_budget_truncated"] = budget_truncated
        _log_tts_pipeline(
            speech_source=renderer_source,
            rendered_ja=rendered_ja,
            final_tts=adapter_presentation.spoken_text,
            guard_reason=tts_guard_reason,
            provider=provider,
            pronunciation_hits=pronunciation_hits,
            speech_repaired=speech_repaired,
            presentation=adapter_presentation,
        )
        if adapter_presentation.spoken_text:
            for tts_segment in tts_segments:
                await queue_spoken_text(tts_segment)
                queued_spoken_count += 1
            used_renderer = True
        else:
            fallback_guard_reason = tts_guard_reason
            fallback_source = renderer_source

    if queued_spoken_count == 0:
        for segment_index, item in enumerate(speech_plan, start=1):
            if queued_spoken_count >= _SPOKEN_TTS_MAX_CONTENT_SEGMENTS:
                logger.info(
                    "Deferred speech budget reached; remaining deterministic segments stay display-only."
                )
                break
            kind = item.get("kind", "")
            segment_text = item.get("text", "")
            policy_reason = item.get("reason", "")
            if not segment_text:
                continue

            rendered_ja = ""
            spoken_ja = ""
            tts_guard_reason = "not_rendered"
            pronunciation_hits: list[str] = []
            provider = "local:speech_policy"
            speech_repaired = False

            if kind == SPEECH_PLAN_FIXED_JA:
                rendered_ja = segment_text
                spoken_ja, tts_guard_reason, pronunciation_hits = (
                    _finalize_rendered_japanese_for_tts(
                        rendered_ja,
                        pronunciation_entries,
                    )
                )
            elif kind == SPEECH_PLAN_SOURCE:
                if (
                    renderer_source_kind == "digest"
                    and renderer_source
                    and _is_thin_acknowledgement_source(segment_text)
                ):
                    if not fallback_guard_reason:
                        fallback_guard_reason = "thin_ack_after_digest_failure"
                    continue

                used_renderer = True
                rendered_ja = await render_spoken_ja(segment_text)
                spoken_ja, tts_guard_reason, pronunciation_hits = (
                    _finalize_rendered_japanese_for_tts(
                        rendered_ja,
                        pronunciation_entries,
                    )
                )
                if spoken_ja and spoken_ja.strip() == segment_text:
                    logger.warning(
                        "Speech renderer returned the original subtitle text; skip voice lane to avoid feeding zh text into ja TTS."
                    )
                    spoken_ja = ""
                    tts_guard_reason = "same_as_source"
                provider = (
                    getattr(translate_engine, "last_provider", "")
                    if translate_engine
                    else ""
                )
                speech_repaired = (
                    bool(getattr(translate_engine, "last_speech_repaired", False))
                    if translate_engine
                    else False
                )
                translate_only_block_reason = _translate_only_block_reason(
                    provider,
                    segment_text,
                    spoken_ja,
                )
                if spoken_ja and translate_only_block_reason:
                    logger.warning(
                        "Translate-only speech segment is too long for TTS; keeping details display-only. provider={} reason={}",
                        provider or "unknown",
                        translate_only_block_reason,
                    )
                    spoken_ja = ""
                    tts_guard_reason = translate_only_block_reason
                if not spoken_ja and not fallback_guard_reason:
                    fallback_guard_reason = tts_guard_reason
                    fallback_source = segment_text
            else:
                continue

            segment_presentation = speech_policy.create_envelope(response_type="chat")
            segment_presentation.append_display(
                raw_text=display_text_source,
                display_text=display_text_source,
            )
            speech_policy.set_source(segment_presentation, segment_text)
            segment_presentation.expression_hint = presentation.expression_hint
            segment_presentation.metadata.update(
                {
                    "policy_kind": kind,
                    "policy_reason": policy_reason,
                    "segment_index": segment_index,
                    "segment_count": len(speech_plan),
                }
            )
            segment_presentation.attach_speech_result(
                rendered_text=rendered_ja,
                spoken_text=spoken_ja,
                guard_reason=tts_guard_reason,
                provider=provider,
                pronunciation_hits=pronunciation_hits,
                speech_repaired=speech_repaired,
            )
            _log_tts_pipeline(
                speech_source=segment_text,
                rendered_ja=rendered_ja,
                final_tts=segment_presentation.spoken_text,
                guard_reason=tts_guard_reason,
                provider=provider,
                pronunciation_hits=pronunciation_hits,
                speech_repaired=speech_repaired,
                presentation=segment_presentation,
            )

            if segment_presentation.spoken_text:
                await queue_spoken_text(segment_presentation.spoken_text)
                queued_spoken_count += 1

    if (
        queued_spoken_count == 0
        and fallback_source
        and tts_manager.can_queue_speech_fallback()
    ):
        fallback_ja, fallback_reason, fallback_hits = (
            _build_renderer_failure_fallback_ja(
                fallback_guard_reason or "empty",
                fallback_source,
                pronunciation_entries,
            )
        )
        if fallback_ja:
            logger.warning(
                "Speech renderer produced no usable deferred TTS; queueing one safe fallback line. reason={}",
                fallback_guard_reason,
            )
            fallback_presentation = speech_policy.create_envelope(response_type="chat")
            fallback_presentation.append_display(
                raw_text=display_text_source,
                display_text=display_text_source,
            )
            speech_policy.set_source(fallback_presentation, fallback_source)
            fallback_presentation.metadata.update(
                {
                    "policy_kind": "fallback",
                    "policy_reason": fallback_reason,
                    "segment_index": 1,
                    "segment_count": 1,
                }
            )
            fallback_presentation.attach_speech_result(
                rendered_text=fallback_ja,
                spoken_text=fallback_ja,
                guard_reason=fallback_reason,
                provider="local:fallback",
                pronunciation_hits=fallback_hits,
                speech_repaired=False,
            )
            _log_tts_pipeline(
                speech_source=fallback_source,
                rendered_ja=fallback_ja,
                final_tts=fallback_ja,
                guard_reason=fallback_reason,
                provider="local:fallback",
                pronunciation_hits=fallback_hits,
                speech_repaired=False,
                presentation=fallback_presentation,
            )
            tts_manager.mark_speech_fallback_queued()
            await queue_spoken_text(fallback_ja)
            queued_spoken_count += 1

    emotion_key = (
        getattr(translate_engine, "last_emotion", "")
        if translate_engine and used_renderer
        else ""
    )
    presentation.expression_hint = _canonicalize_emotion(
        emotion_key or (pending_tags[-1] if pending_tags else "neutral")
    )
    if emotion_key:
        await emit_emotion_from_key(emotion_key)
    elif pending_tags:
        await emit_emotion(pending_tags)
    else:
        await emit_emotion_from_key("neutral")

    if queued_spoken_count == 0:
        logger.warning("No deferred spoken Japanese generated; skipping voice lane.")


async def handle_audio_output(
    output: AudioOutput,
    websocket_send: WebSocketSend,
) -> str:
    """Process and send AudioOutput directly to the client"""
    full_response = ""
    async for audio_path, display_text, transcript, actions in output:
        full_response += transcript
        audio_payload = prepare_audio_payload(
            audio_path=audio_path,
            display_text=display_text,
            actions=actions.to_dict() if actions else None,
        )
        await websocket_send(json.dumps(audio_payload))
    return full_response


async def send_conversation_start_signals(websocket_send: WebSocketSend, *, turn_id: str = "") -> None:
    """Send initial conversation signals"""
    await websocket_send(
        json.dumps(
            {
                "type": "control",
                "text": "conversation-chain-start",
                **({"turn_id": turn_id} if turn_id else {}),
            }
        )
    )
    await websocket_send(json.dumps({"type": "full-text", "text": "Thinking..."}))


async def process_user_input(
    user_input: Union[str, np.ndarray],
    asr_engine: ASRInterface,
    websocket_send: WebSocketSend,
) -> str:
    """Process user input, converting audio to text if needed"""
    if isinstance(user_input, np.ndarray):
        logger.info("Transcribing audio input...")
        input_text = await asr_engine.async_transcribe_np(user_input)
        await websocket_send(
            json.dumps({"type": "user-input-transcription", "text": input_text})
        )
        return input_text
    return user_input


async def finalize_conversation_turn(
    tts_manager: TTSTaskManager,
    websocket_send: WebSocketSend,
    client_uid: str,
    broadcast_ctx: Optional[BroadcastContext] = None,
    *,
    publish_end: bool = True,
) -> None:
    """Finish playback. Single chat publishes readiness after its checkpoint."""
    if tts_manager.task_list:
        await asyncio.gather(*tts_manager.task_list)
        await tts_manager._payload_queue.join()
        await websocket_send(json.dumps({"type": "backend-synth-complete"}))
        if isinstance(tts_manager, TTSTaskManager):
            tts_manager.audio_dispatched()

    if tts_manager.audio_output_count:
        try:
            if callable(getattr(type(websocket_send), "wait_for_playback", None)):
                response = await websocket_send.wait_for_playback()
            else:
                response = await asyncio.wait_for(message_handler.wait_for_response(
                    client_uid, "frontend-playback-complete"), timeout=tts_manager.audio_seconds + 15)
        except asyncio.TimeoutError:
            response = None
            logger.warning(
                f"Playback completion timeout for {client_uid}; forcing turn finalize."
            )

        if not response:
            logger.warning(
                f"No playback completion response from {client_uid}; continuing finalize."
            )
        status = (response.get("status", "completed") if isinstance(response, dict)
                  else "completed" if response else "timeout")
        missing = sorted(tts_manager.failed_segments)
        missing_units = sorted(tts_manager.missing_units)
        if isinstance(response, dict):
            missing = sorted(set(missing).union(response.get("missing_segments", [])))
        if (missing or missing_units) and status == "completed":
            status = "partial"
        if status == "completed" and tts_manager.speech_metrics.get("delivery") == "display_acknowledgment":
            status = "fallback"
        tts_manager.speech_metrics["playback_status"] = status
        await websocket_send(json.dumps({"type": "speech-status", "status": status,
                                         "reason": "playback_result", "missing_segments": missing,
                                         "missing_units": missing_units}))
        logger.info("speech_playback_result {}", json.dumps({
            "request_id": tts_manager.speech_metrics.get("request_id"), "status": status,
            "missing_segments": missing, "missing_units": missing_units,
        }))

    if not tts_manager.audio_output_count and tts_manager.failed_segments:
        await websocket_send(json.dumps({"type": "speech-status", "status": "unavailable",
            "reason": "synthesis_failed", "missing_segments": sorted(tts_manager.failed_segments)}))
    if publish_end:
        await publish_turn_complete(websocket_send, broadcast_ctx)


async def publish_turn_complete(
    websocket_send: WebSocketSend,
    broadcast_ctx: Optional[BroadcastContext] = None,
) -> None:
    await websocket_send(json.dumps({"type": "force-new-message"}))

    if broadcast_ctx and broadcast_ctx.broadcast_func:
        await broadcast_ctx.broadcast_func(
            broadcast_ctx.group_members,
            {"type": "force-new-message"},
            broadcast_ctx.current_client_uid,
        )

    await send_conversation_end_signal(websocket_send, broadcast_ctx)


async def send_conversation_end_signal(
    websocket_send: WebSocketSend,
    broadcast_ctx: Optional[BroadcastContext],
    session_emoji: str = "😊",
) -> None:
    """Send conversation chain end signal"""
    chain_end_msg = {
        "type": "control",
        "text": "conversation-chain-end",
    }

    await websocket_send(json.dumps(chain_end_msg))

    if broadcast_ctx and broadcast_ctx.broadcast_func and broadcast_ctx.group_members:
        await broadcast_ctx.broadcast_func(
            broadcast_ctx.group_members,
            chain_end_msg,
        )

    logger.info(f"😎👍✅ Conversation Chain {session_emoji} completed!")


def cleanup_conversation(tts_manager: TTSTaskManager, session_emoji: str) -> None:
    """Clean up conversation resources"""
    tts_manager.clear()
    logger.debug(f"🧹 Clearing up conversation {session_emoji}.")


EMOJI_LIST = [
    "🐶",
    "🐱",
    "🐭",
    "🐹",
    "🐰",
    "🦊",
    "🐻",
    "🐼",
    "🐨",
    "🐯",
    "🦁",
    "🐮",
    "🐷",
    "🐸",
    "🐵",
    "🐔",
    "🐧",
    "🐦",
    "🐤",
    "🐣",
    "🐥",
    "🦆",
    "🦅",
    "🦉",
    "🦇",
    "🐺",
    "🐗",
    "🐴",
    "🦄",
    "🐝",
    "🌵",
    "🎄",
    "🌲",
    "🌳",
    "🌴",
    "🌱",
    "🌿",
    "☘️",
    "🍀",
    "🍂",
    "🍁",
    "🍄",
    "🌾",
    "💐",
    "🌹",
    "🌸",
    "🌛",
    "🌍",
    "⭐️",
    "🔥",
    "🌈",
    "🌩",
    "⛄️",
    "🎃",
    "🎄",
    "🎉",
    "🎏",
    "🎗",
    "🀄️",
    "🎭",
    "🎨",
    "🧵",
    "🪡",
    "🧶",
    "🥽",
    "🥼",
    "🦺",
    "👔",
    "👕",
    "👜",
    "👑",
]
