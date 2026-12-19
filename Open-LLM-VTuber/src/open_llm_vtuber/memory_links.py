"""Extract explicit, local joins. Never treat association as a new fact."""
from __future__ import annotations

import re
from .character_memory_retriever import query_terms

_ASK = re.compile(
    r"\b(?:how (?:much|many|long)|which|whose|where|when|who|cost|price|what (?:date|time))\b|"
    r"金額|多少|幾|哪|誰|何時|之前|後來|之後|負責|相關|關係|進度|截止|地點|日期|"
    r"どれ|いくら|いくつ|どこ|いつ|その後|担当|どうなった|何日", re.I)
_CODE = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Z0-9-]*[A-Z])(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{2,30}(?![A-Za-z0-9_-])")
_NAME = re.compile(
    r'[「『《“"]([^\n「」『』《》“”"<>]{2,32})[」』》”"]|'
    r'(?:代號|代称|代碼|名稱|負責人|聯絡人|窗口|暱稱|担当者?|コード名|名前)(?:叫做|是|為|叫|は|が|[:：])\s*'
    r'([一-鿿ぁ-んァ-ヶA-Za-z0-9_-]{2,24})(?=$|[。、，,\s！？!?；;])|'
    r'(?:\b[Nn]amed|\b[Cc]alled|\b[Cc]odename)\s+([A-Z][A-Za-z0-9_-]{2,24})\b')
_IGNORED = {"之前", "後來", "當時", "現在", "上次", "那個", "どこ", "いつ", "請問", "我的", "怎麼", "什麼", "幫我"}


_GENERIC = re.compile(
    r"\d{1,4}[年月日號]|負責人?|聯絡人|姓名|窗口|聯繫|哪裡|哪裏|多少|費用|客戶|目前|當時|查一下|關於|請問|截至|"
    r"企[劃畫画]|專案|項目|訂單|代號|代碼|編號|公寓|的|花了|怎麼|什麼|那個|上次|"
    r"プロジェクト|担当者?|連絡先|コード名|その後|について|は|の|"
    r"\b(?:manager|contact|responsible|project|order|named|called|please|tell|where|about|from|how|many|much)\b",
    re.I)
_TOKEN = re.compile(r"[一-鿿ぁ-んァ-ヶ]{2,}|[a-zA-Z][a-zA-Z0-9_-]+")
_EDGE = r"一-鿿ぁ-んァ-ヶA-Za-z0-9_"


def _focus(query):
    # A generic relation (e.g. '負責' or 'project') and overlapping date
    # digits are not a subject. Keep a named phrase intact, not its bigrams.
    text = _ASK.sub(" ", _GENERIC.sub(" ", query))
    terms = query_terms(text) - _IGNORED
    return {v for v in _TOKEN.findall(text.casefold()) if v in terms}


def related_terms(query, text):
    return {word for word in _focus(query) if matches(text, (word,))}


_FIELD = re.compile(
    r"^\s*(?:(?:訂單(?:編號|號碼)?|單號|編號|代號|代碼|名稱|負責人|聯絡人|窗口|暱稱|"
    r"担当者?|コード名|名前)\s*(?:叫做|是|為|叫|は|が|[:：])|"
    r"(?:order(?: number)?|code(?:name)?|contact|manager)\s*(?:is\b|was\b|:|#))", re.I)


def references(query, text):
    if not _ASK.search(query):
        return ()
    text = text[:1200]
    # A topic in one utterance does not authorize borrowing a name from
    # another utterance or sentence. Only the user's own text can be a seed.
    lines = text.splitlines()
    if text.startswith("user: "):
        lines = [line[6:] for line in lines if line.startswith("user: ")]
    values = []
    focus = _focus(query)
    if not focus:
        return ()
    for line in lines:
        for sentence in re.split(r"[。！？!?；;]|\.(?=\s|$)|\b(?:whereas|but)\b", line, flags=re.I):
            relevant = False
            for part in re.split(r"[，,、]", sentence):
                # "Garden, order: BK-5" is one attribution. "Garden pending,
                # Harbor order: BK-5" contains two different subjects.
                relevant = matches(part, focus) or bool(relevant and _FIELD.match(part))
                if not relevant:
                    continue
                values.extend(_CODE.findall(part))
                values.extend(m[m.lastindex].strip() for m in _NAME.finditer(part))
    return tuple(dict.fromkeys(v for v in values if v not in _IGNORED and query_terms(v)
                              and v.casefold() not in query.casefold()))[:3]


def matches(text, refs):
    for ref in refs:
        if ref.isascii():
            if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(ref) + r"(?![A-Za-z0-9_-])", text, re.I):
                return True
        elif re.search(rf"(?:(?<![{_EDGE}])|(?<=[是由叫為和跟找問向給與、のがはをに]))"
                       + re.escape(ref)
                       + rf"(?=$|[^{_EDGE}]|企[畫劃画]|公寓|專案|項目|小組|プロジェクト|住|在|要|說|的|負責|來自|擔任|去|於|已經|有|把|會|是|和|叫|給|は|が|の|と|を|に|で|も|さん|くん|です)", text):
            return True
    return False


def unambiguous(query, candidates, content):
    """One follow-up must not win a tie merely through recency or BM25."""
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    support = [len(related_terms(query, content(row))) for row in candidates]
    best = max(support)
    if best and support.count(best) == 1:
        return candidates[support.index(best)]
    return None
