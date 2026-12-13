"""Calendar intervals are half open and anchored to the speaker's local day."""

import calendar
import re
from datetime import timedelta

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


def recall(question, now):
    """Return None when unrelated or the requested calendar date is invalid."""
    if re.search(
        r"翻譯|幫我(?:寫|做|算|查天氣)|詞義|不要.*(?:記憶|紀錄)|\d\s*[+*=]\s*\d",
        question,
    ):
        return None
    if not re.search(
        r"上次|那天|暱稱|近況|回顧|成果|進展|成長|以前|之前|還記得|記得我|歷年今天|去年今天|"
        r"我.*(?:喜歡|偏好|做了|去過|哪天|何時|什麼時候|叫什麼|經歷|習慣|想過)|"
        r"發生了什麼|更正前|更正歷程|怎麼更正|如何更正|紀錄範圍|同步|"
        r"\b(my (?:progress|nickname)|remember|last time|growth|review|correction history)\b|振り返",
        question,
        re.I,
    ):
        return None
    params = {}
    if "去年今天" in question:
        try:
            start = now.replace(
                year=now.year - 1, hour=0, minute=0, second=0, microsecond=0
            )
        except ValueError:
            return None
        return dict(
            start=start.isoformat(), end=(start + timedelta(days=1)).isoformat()
        )
    period = interval(question, now)
    if period:
        params.update(start=period[0].isoformat(), end=period[1].isoformat())
    elif WHEN.search(question):
        return None
    topic = re.search(r"(?:關於|主題[：:])\s*[「『]([^」』]+)[」』]", question)
    if not topic:
        topic = re.search(
            r"(?:去過?|玩過?|吃過?|喝過?|開始學習?)([^，。？?]{1,40}?)(?:是哪天|是什麼時候|的時間|[？?]|$)",
            question,
        )
    if topic:
        params["topic"] = topic[1]
    return params
