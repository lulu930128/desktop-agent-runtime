"""Reconcile explicit execution claims against receipts from this turn only."""

import re


_LITERAL_REQUEST = re.compile(
    r"(?:請|幫我|麻煩|只要|直接|^)(?:把[^。\n]*)?(?:翻譯|翻成|譯成)|逐字|照念|原文照抄|複誦|翻訳して|\b(?:translate|repeat verbatim)\b",
    re.I,
)
_REPORTED = re.compile(
    r"上一?次|上回|上一輪|昨天的|當初|那時|上個回合|之前|先前|當時|過去|曾經|昨天我|歷史|原話|引述|引用|轉述|"
    r"例如|比方|假設|如果|若是|可能|也許|不確定|無法確認|不能說|不能證明|不代表|不該說|不能宣稱|不表示|無從判定|"
    r"不能斷言|無法證明|無法判斷|未曾|並沒有|不等於|不表示|不一定|沒有|並未|並非|不是|否認|不曾|未必|是否|據說|你說|他說|她說|有人說|"
    r"前回|以前|とは限ら|と言った|仮に|"
    r"\b(?:previously|earlier|yesterday|quoted?|said|example|if|might|not|never|whether)\b",
    re.I,
)
_CURRENT = re.compile(
    r"(?:，|,|但|不過|然而|而)\s*(?:本輪|這一?輪|這次|本次|剛剛|這回|今回|this turn)",
    re.I,
)
# The same literal starts determine both matching and the earliest unsafe
# streaming offset. Adding a phrase cannot expose its first chunk by accident.
_SUBJECT = (
    "查詢",
    "搜尋",
    "檢索",
    "讀取",
    "請求",
    "呼叫",
    "存取",
    "操作",
    "工具",
    "API",
)
_DENIALS = (
    (
        _SUBJECT,
        r"(?:已經|已|遭到|遭|被|因為?|受到|由|\s)*"
        r"(?:服務端?|來源端?|伺服器|系統|工具|API|的|\s)*"
        r"(?:權限(?:不足|限制)?(?:而|被|遭到?)?(?:擋下|阻擋|拒絕|封鎖)|"
        r"拒絕(?:授權|存取|訪問|執行)?|拒收)(?!原因|紀錄|記錄|清單|條件|規則|服務)",
    ),
    (
        ("服務", "伺服器", "來源", "API"),
        r"端?(?:已經|已)?拒絕了?(?:我的|這次的?|本次的?)?(?:查詢|請求|呼叫|存取|授權)",
    ),
    (
        ("我被", "我遭", "這次被", "這次遭"),
        r"(?:外部)?(?:服務|伺服器|來源|API)(?:拒絕|拒收)",
    ),
    (
        ("我的", "我查詢", "我請求", "這次"),
        r"的?(?:查詢|請求|呼叫)?(?:被|遭到?)(?:外部)?(?:服務|來源|伺服器|API)拒絕",
    ),
    (
        ("アクセス", "リクエスト", "検索"),
        r"(?:は|が)?(?:権限不足で|権限により)?拒否されました",
    ),
    (
        ("my ", "the ", "query ", "request ", "lookup ", "tool call ", "access "),
        r"(?:(?:query|request|lookup|tool call|access) )?(?:was |has been )(?:denied|rejected|blocked)\b",
    ),
)
_SENT = (
    (
        ("我已", "我剛", "我也已", "我確實", "本輪已"),
        r"(?:才|剛)?(?:已經|已|經)?(?:"
        r"(?:查過了?|查了|查詢過了?|查詢了|查完了?|查到了?|搜尋過了?|搜尋了)(?=[\s，。！？、,.!?]|$)|"
        r"(?:向|透過|用)(?:外部)?(?:服務|工具|API)(?:送出請求|查詢了?|查過了?|查了)|"
        r"(?:呼叫|調用|使用)(?:過了?|了)?(?:外部)?(?:工具|服務|API))",
    ),
    (("検索", "照会", "問い合わせ"), r"(?:を)?しました"),
    (
        ("I ",),
        r"(?:have |already |just )?(?:queried the (?:service|API)|called the (?:tool|API)|ran the (?:query|search))\b",
    ),
)


def _pattern(branches):
    return "|".join(
        ("(?P<subject>" if starts == _SUBJECT else "(?:")
        + "|".join(map(re.escape, starts))
        + ")"
        + tail
        for starts, tail in branches
    )


_CLAIM = re.compile("(?P<denial>" + _pattern(_DENIALS) + ")|" + _pattern(_SENT), re.I)
_FOOTER = "<<<KURO_SPEECH_"
_STARTS = {word for starts, _ in _DENIALS + _SENT for word in starts} | {_FOOTER}
_PARTS = {word[:i] for word in _STARTS for i in range(1, len(word))}
_HOLD = re.compile(
    "|".join(map(re.escape, _STARTS))
    + "|(?:"
    + "|".join(map(re.escape, _PARTS))
    + r")\Z",
    re.I,
)
_END = re.compile(r"[。！？!?；;\n.]")
_MARK = re.compile(r"(?P<ticks>\x60+|~{3,})|[「」『』“”‘’\"«»]")
_PAIRS = {"「": "」", "『": "』", "“": "”", "‘": "’", '"': '"', "«": "»"}


class ExecutionEvidence:
    """One turn, including discovery and subsequent provider rounds."""

    def __init__(self, request=""):
        self.literal = bool(_LITERAL_REQUEST.search(request))
        self.retrospective = bool(
            re.search(
                r"(?:回顧|回想|重述|討論|解釋).*(?:上次|上一輪|之前|當時)|"
                r"(?:上次|上一輪|當時).*(?:說了什麼|發生什麼|怎麼說|為什麼被拒)",
                request,
            )
        )
        self.possible = False
        self.local_denial = False

    def observe(self, event):
        if (
            event.get("type") != "tool_call_status"
            or event.get("tool_name") == "kuro_discover"
        ):
            return
        if event.get("status") == "running":
            return
        self.possible |= bool(
            event.get("may_have_executed")
            or event.get("result_received")
            or event.get("outcome")
            in ("result_unknown", "reply_received", "owner_denied")
        )
        self.local_denial |= (
            event.get("outcome") == "policy_denied"
            or event.get("reason_code") == "policy_disabled"
        )

    def sentence(self, sentence, quotes):
        if self.possible or self.literal:
            return sentence
        protected = []
        start = 0
        for mark in _MARK.finditer(sentence):
            token = mark[0]
            if quotes and quotes[-1] == token:
                quotes.pop()
                if not quotes:
                    protected.append((start, mark.end()))
            elif not quotes or (quotes[-1] in _PAIRS.values() and token in _PAIRS):
                if token in _PAIRS or mark["ticks"]:
                    if not quotes:
                        start = mark.start()
                    quotes.append(_PAIRS.get(token, token))
        if quotes:
            protected.append((start, len(sentence)))
        if sentence.lstrip().startswith(">") or sentence.endswith(("?", "？")):
            return sentence

        def repair(match):
            if any(left <= match.start() < right for left, right in protected):
                return match[0]
            prefix = sentence[: match.start()]
            if self.retrospective and not re.search(
                r"本輪|這一?輪|這次|本次|剛剛|今回|this turn", sentence, re.I
            ):
                return match[0]
            if _REPORTED.search(_CURRENT.split(prefix)[-1]) or re.match(
                r"(?:並非|是不對|是錯|這句|這種說法|並不|嗎|という|わけでは|[，,]?(?:這|那)?(?:並非|不是事實|是錯的|只是引述|只是例子))",
                sentence[match.end() :],
            ):
                return match[0]
            if (
                match["denial"]
                and self.local_denial
                and not re.search(
                    r"服務|伺服器|來源|API|server|service", match[0], re.I
                )
            ):
                return match[0]
            if re.search(r"[ぁ-ヿ]", match[0]):
                return "今回は外部への問い合わせを行っていません"
            if match[0].isascii():
                return "No external request was sent this turn"
            if match["denial"] and not match["subject"]:
                return "本輪未向服務送出請求"
            if match["subject"]:
                return match["subject"] + "尚未送出"
            return "本輪尚未查詢"

        corrected = _CLAIM.sub(repair, sentence)
        if corrected != sentence:
            corrected = corrected.replace("查詢尚未送出，本輪尚未查詢", "尚未查詢")
        return corrected

    async def stream(self, events, *, prompt_json=False):
        """Pass safe prefixes immediately. Defer only a possible claim to sentence end."""
        emitted = []
        pending = ""
        quotes = []
        raw = self.possible or self.literal
        first = True
        claude = False

        def chunk(text):
            return dict(type="text_delta", text=text) if claude else text

        def finish(tail):
            prefix = "".join(emitted)
            emitted.clear()
            line = prefix + tail
            if raw or (line.startswith(_FOOTER) and not quotes):
                return tail
            return self.sentence(line, quotes)[len(prefix) :]

        async for event in events:
            delta = isinstance(event, dict) and event.get("type") == "text_delta"
            if isinstance(event, dict) and event.get("type") in (
                "message_start",
                "content_block_start",
                "content_block_stop",
                "message_delta",
                "ping",
            ):
                yield event
                continue
            # ProviderFailure is a str subclass and must retain its typed receipt.
            if (
                raw
                or not (delta or type(event) is str)
                or event == "__API_NOT_SUPPORT_TOOLS__"
            ):
                if pending:
                    yield chunk(finish(pending))
                    pending = ""
                yield event
                continue
            claude = delta
            text = event["text"] if delta else event
            if first and text.strip():
                raw = prompt_json and text.lstrip().startswith(("{", "["))
                first = False
            start = 0
            for end in _END.finditer(text):
                tail = pending + text[start : end.end()]
                pending = ""
                start = end.end()
                raw |= not emitted and tail.startswith(_FOOTER) and not quotes
                yield chunk(finish(tail))
            pending += text[start:]
            raw |= not emitted and pending.startswith(_FOOTER) and not quotes
            if raw and pending:
                yield chunk(pending)
                pending = ""
            elif pending:
                match = _HOLD.search(pending)
                safe = match.start() if match else len(pending)
                if safe:
                    emitted.append(pending[:safe])
                    yield chunk(pending[:safe])
                    pending = pending[safe:]
        if pending:
            yield chunk(finish(pending))

    def check_speech(self, lane):
        if not lane or self.possible or self.literal:
            return lane
        for value in (lane, getattr(lane, "candidate", None) or {}):
            spoken = [value.get("text", "")]
            spoken.extend(
                item.get("text", "")
                for item in value.get("speech", [])
                if isinstance(item, dict)
            )
            for text in spoken:
                if not isinstance(text, str):
                    continue  # Malformed fields cannot be spoken. Check the actual repair again.
                quotes = []
                for sentence in re.split(r"(?<=[。！？!?；;\n.])", text or ""):
                    if self.sentence(sentence, quotes) != sentence:
                        return dict(
                            type="speech_lane",
                            state="execution_conflict",
                            text="",
                            emotion="neutral",
                        )
        return lane
