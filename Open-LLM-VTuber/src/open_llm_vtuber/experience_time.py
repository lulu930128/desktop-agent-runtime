"""Calendar intervals are half open and anchored to the speaker's local day."""

import calendar
import re
from datetime import date, datetime, time, timedelta

from .agent_workspace.intent import work_only

WHEN = re.compile(
    r"(?:(?P<year>\d{4})[年/-]|(?P<relative>前年|去年|今年|明年))?"
    r"(?P<month>\d{1,2})(?:月|[/-])(?P<day>\d{1,2})?日?"
    r"|(?:\d{4}年|前年|去年|今年|明年)(?:春天?|夏天?|秋天?|冬天?)?"
    r"|\d+年前|前天|昨天|昨日|今天|今日|明天|明日|後天|(?:上|這|本|下)週末?"
    r"|(?:上|這|本|下)個?月|半年|\b(?:yesterday|today|tomorrow)\b",
    re.I,
)
YEARS = {"前年": -2, "去年": -1, "今年": 0, "明年": 1}
DAYS = {
    "前天": -2,
    "昨天": -1,
    "昨日": -1,
    "今天": 0,
    "今日": 0,
    "明天": 1,
    "明日": 1,
    "後天": 2,
    "yesterday": -1,
    "today": 0,
    "tomorrow": 1,
}


# Scope the date to an explicit boundary. A standalone date can be the
# subject of a question about what happened afterwards.
_DATE = r"(?<!\d)\d{4}(?:\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日?|[/-]\d{1,2}[/-]\d{1,2})(?!\d)"
_BOUNDARY = re.compile(
    rf"(?P<prefix>截至|截止到?|當時|\bas\s+of|\bon|時点)\s*(?P<first>{_DATE})"
    rf"|(?P<second>{_DATE})\s*(?:為止|時点|まで)", re.I,
)


def _boundary(text):
    """An explicit invalid date must not fall back to an unbounded read."""
    match = _BOUNDARY.search(text)
    if not match:
        return "", False
    try:
        parts = re.findall(r"\d+", match["first"] or match["second"])
        day = date(*(int(value) for value in parts))
        return day.isoformat(), (match["prefix"] or "").lower() != "on"
    except ValueError:
        return None, False


def query_cutoff(text: str) -> str | None:
    """Inclusive local day, empty when unbounded, None on invalid input."""
    return _boundary(text)[0]


def through_cutoff(text: str) -> str | None:
    """Only an explicit as-of request restricts the open conversation.

    A reference to an event "on" a date can still need the current dialogue.
    """
    day, through = _boundary(text)
    return day if through or day is None else ""


def shift_month(day, count):
    year, month = divmod(day.year * 12 + day.month - 1 + count, 12)
    return day.replace(
        year=year,
        month=month + 1,
        day=min(day.day, calendar.monthrange(year, month + 1)[1]),
    )


def interval(text, now):
    match = WHEN.search(text)
    if not match:
        return None
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    word = match[0].lower()
    try:
        if word in DAYS:
            start = today + timedelta(days=DAYS[word])
        elif word == "半年":
            return shift_month(today, -6), now, "approximate"
        elif "週" in word:
            monday = today + timedelta(
                days={"上": -7, "下": 7}.get(word[0], 0) - today.weekday()
            )
            return (
                monday + timedelta(days=5 if "末" in word else 0),
                monday + timedelta(days=7),
                "approximate",
            )
        elif match["month"]:
            year = int(match["year"] or today.year + YEARS.get(match["relative"], 0))
            start = today.replace(
                year=year, month=int(match["month"]), day=int(match["day"] or 1)
            )
            if not match["day"]:
                return start, shift_month(start, 1), "month"
        elif "月" in word:
            start = shift_month(
                today.replace(day=1), {"上": -1, "下": 1}.get(word[0], 0)
            )
            return start, shift_month(start, 1), "month"
        else:
            year = today.year + YEARS.get(word[:2], 0)
            if word.endswith("年前"):
                year -= int(word[:-2])
            elif word[0].isdigit():
                year = int(word[:4])
            season = re.search("[春夏秋冬]", word)
            start = today.replace(
                year=year,
                month="春夏秋冬".index(season[0]) * 3 + 3 if season else 1,
                day=1,
            )
            return (
                start,
                shift_month(start, 3 if season else 12),
                "approximate" if season or word.endswith("前") else "year",
            )
        return start, start + timedelta(days=1), "day"
    except (ValueError, OverflowError):
        return None


def recall(question, now, *, referenced=False):
    """Return None when unrelated or the requested calendar date is invalid."""
    if re.search(
        r"翻譯|幫我(?:寫|做|算|查天氣)|詞義|不要.*(?:記憶|紀錄)|\d\s*[+*=]\s*\d",
        question,
    ):
        return None
    if work_only(question):
        return None
    personal_question = re.search(
        r"我(?:的|在|曾經|曾|平常|通常|最近|這幾天|有沒有|有|最常|都|也|以前|是否|多半|習慣)*"
        r"(?:去|參加|完成|吃|喝|學|練習|讀|看|玩|買|做|參觀)(?:過|了|完|的|(?=什麼|哪些|幾次|哪))"
        r".*(?:嗎|哪|何時|幾|多少|誰|什麼|[？?])", WHEN.sub("", question)
    )
    if not referenced and not personal_question and not re.search(
        r"上次|上一(?:次|回)|上回|那天|暱稱|近況|回顧|成果|進展|成長|以前|之前|還記得|記得我|歷年今天|去年今天|"
        r"我.*(?:喜歡|偏好|做了|去過|哪天|何時|什麼時候|叫什麼|經歷|習慣|想過)|"
        r"發生了什麼|更正前|更正歷程|怎麼更正|如何更正|紀錄範圍|同步|"
        r"\b(my (?:progress|nickname)|remember|last time|growth|review|correction history|when did I)\b|"
        r"振り返|前回|覚えて(?:る|い)|(?:行った|参加した|始めた)のはいつ",
        question,
        re.I,
    ):
        return None
    params = {}
    cutoff, through = _boundary(question)
    if cutoff is None:
        return None
    if referenced and not cutoff:
        return params
    if not cutoff and "去年今天" in question:
        try:
            start = now.replace(
                year=now.year - 1, hour=0, minute=0, second=0, microsecond=0
            )
        except ValueError:
            return None
        return dict(
            start=start.isoformat(), end=(start + timedelta(days=1)).isoformat()
        )
    if cutoff:
        start = datetime.combine(date.fromisoformat(cutoff), time.min, tzinfo=now.tzinfo)
        if start.date() == date.max:
            return None
        params["end"] = (start + timedelta(days=1)).isoformat()
        if not through:
            params["start"] = start.isoformat()
    elif period := interval(question, now):
        params.update(start=period[0].isoformat(), end=period[1].isoformat())
    elif WHEN.search(question):
        return None
    topic = None if referenced else recall_topic(question)
    if topic:
        params["topic"] = topic
    return params


def recall_topic(question):
    """Provide an explicit subject to the owner instead of paging unrelated recent records."""
    quoted = re.search(r"(?:關於|主題[：:])\s*[「『]([^」』]+)[」』]", question)
    if quoted:
        return quoted[1].strip()
    # A named activity and a request for *which* activity have opposite
    # semantics. Never use the question word as a database constraint.
    patterns = (
        r"(?:參加|參觀|完成|開始學習?|練習|(?<!過)去(?!年)|玩|吃|喝|看|讀)(?:過|了)?"
        r"[「『]?([^，。,！？?「」『』]+?)[」』]?"
        r"(?=的?是?(?:哪(?:一)?天|哪(?:一)?年|什麼時候|何時|在哪|跟誰|和誰)|的時間|[，。？?]|$)",
        r"\bwhen did I (?:last )?(?:visit|attend|complete|finish|start learning) (?:the )?([^?,.]+)",
        r"(?:前回|以前|私が|私の)?[、\s]*([^、。！？?]+?)(?:に参加した|[へに]行った|を始めた)のはいつ",
    )
    for pattern in patterns:
        match = re.search(pattern, question, re.I)
        if not match:
            continue
        subject = match[1].strip().removesuffix("嗎")
        if (not subject or len(subject) > 180 or WHEN.search(subject)
                or re.search(r"什麼|甚麼|哪|幾|多少|誰|哪些|怎樣|如何|那個|那件|之前|以前|的時候|嗎$|過$", subject)
                or subject in {"事", "活動", "東西", "的事", "的事情", "的活動", "的作品"}):
            return None
        return subject
    return None
