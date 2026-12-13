"""Distinguish published agent work from user experience before reading either owner."""
import re


SUBJECT = re.compile(
    r"研究(?!所|生)|工作室|調査報告|論文|論點|上次的工作|工作成果|你們的討論|你的報告|文獻|學術|共同討論|群聊|群組對話|一起聊|協作|合作|交接|進度|"
    r"\b(?:research|study|papers?|literature|collaboration|handoff)\b|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])",
    re.I,
)
SYNTHESIS = re.compile(
    r"(?:你(?:們)?(?:寫|做|負責)?的|上次|之前|那份|先前|共同研究的|回顧|最近|最新).*?(?:彙整|綜合結論)|"
    r"\b(?:your|previous|last|our|joint)\b.*?\bsynthesis\b", re.I,
)
_TEAM = re.compile(
    r"你們|二人|共著|兩人|兩位|各自|共同|一起|團隊|夥伴|合寫|分工|大家|同伴|各人|分別引用|"
    r"你(?:跟|和|與).+?(?:研究|引用|看法|意見)|"
    r"\b(?:your team|both of you|joint|together|each of you|co-?authors?)\b", re.I,
)
_PERSONAL = re.compile(
    r"只(?:問|看|要|列出|說)你(?!們)|你(?:寫|做|負責)的[^，。？！]*彙整|"
    r"你(?:自己)?的個人稿|你自己的(?:稿件|研究)|\byour own\b", re.I,
)


def team_review(query):
    return bool(_TEAM.search(query) and not _PERSONAL.search(query))


# A first-person subject and an indirect request ("tell me") are distinct.
_ADDRESS = re.compile(
    r"(?:告訴|跟|向|為|幫|替|讓|給)我(?!們|的)|我想(?:知道|瞭解|了解|問|看看?|聽聽?)|"
    r"\bI (?:want to|would like to|wonder)\b", re.I,
)
_USER = re.compile(
    r"我(?!們)|個人(?:經歷|紀錄|行程|記憶)|使用者|私[のがはも]|\b(?:my|mine|I)\b", re.I,
)
_AUTHOR = re.compile(
    r"你(?:們|的|自己|寫|做|之前|上次|發表|提過|引用)|(?:共同|合作|團隊|工作室)(?:研究|報告)|"
    r"\b(?:your|you)\b|あなた|君たち", re.I,
)
_SKIP_WORK = re.compile(
    r"(?:不用|不要|別|不必|排除|略過)(?:查詢?|看|讀取?|參考|提及|提供)?(?:你們?的?)?(?:研究|工作室|論文|群聊)|"
    r"只(?:看|查|問)(?:我的?)?個人(?:經歷|紀錄|記憶)|"
    r"\b(?:ignore|exclude|skip|without) (?:the |your )?(?:research|papers?|work)\b", re.I,
)


def _has_work_subject(query):
    return bool(SUBJECT.search(query) or SYNTHESIS.search(query) or
                (team_review(query) and re.search(r"引用|分工|上次|上回|先前|之前|前次|最近|回顧", query)))


def _user_subject(query):
    return bool(_USER.search(_ADDRESS.sub(" ", query)))


def requested(query):
    """Only request published work for an agent or a joint question."""
    return (_has_work_subject(query) and not _SKIP_WORK.search(query)
            and (not _user_subject(query) or bool(_AUTHOR.search(query) or team_review(query))))


def work_only(query):
    """An agent's work is not a request to page the user's personal timeline."""
    return (_has_work_subject(query) and not _user_subject(query)
            and not _SKIP_WORK.search(query)
            and bool(_AUTHOR.search(query) or team_review(query) or SYNTHESIS.search(query)
                     or re.search(r"工作室|研究|報告|論文|文獻|群聊|\b(?:papers?|research)\b", query, re.I)))
