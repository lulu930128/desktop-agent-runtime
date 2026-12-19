"""Restrictions belong to the current user turn, never to a transport or history."""

from dataclasses import dataclass
import re

from .tool_identity import split_identity, legacy_canonical


def instructions(text):
    return re.sub(r"""「[^」]*」|『[^』]*』|“[^”]*”|"[^"]*"|`[^`]*`|(?<!\w)'[^']*'""", " ", text.casefold())


# Workspace exposes network probes and service operations alongside files.
_LOCAL_FILES = frozenset(
    """
workspace_info list_projects project_context list_dir read_file read_files find_files
search_text git_status_summary git_diff git_diff_file find_symbol find_references
import_graph project_map inspect_asset fetch_asset read_audio read_image read_spreadsheet
read_document read_presentation inspect_pdf read_pdf_text read_pdf_page inspect_zip fetch_zip
list_listening_ports inspect_port_owner inspect_runtime list_zip_entries read_zip_entry inspect_sqlite inspect_git get_segmented_transfer
list_segmented_transfer get_write_operation
""".split()
)
_NETWORK = {"http_health_check", "resolve_dns", "ping_host", "check_tcp_port"}


@dataclass(frozen=True)
class TurnScope:
    disabled: bool = False
    no_web: bool = False
    no_search: bool = False
    local_only: bool = False
    omi_only: bool = False
    cached: bool = False
    project_tools: tuple[str, ...] = ()

    def allows(self, name, args):
        owner, tool = split_identity(legacy_canonical(name))
        if self.project_tools and owner not in self.project_tools and f"{owner}::{tool}" not in self.project_tools:
            return False
        if self.disabled or (self.omi_only and owner != "omi-search"):
            return False
        if self.local_only:
            return (
                (owner == "project-workspace" and tool in _LOCAL_FILES)
                or (owner, tool) in {("document-parser", "parse_document"), ("media-parser", "parse_media")}
                or (
                    owner == "kuro-filesystem"
                    and tool in {"list_allowed_roots", "list_directory", "search_files", "read_text_file",
                                 "list_personal_files", "read_personal_file", "create_personal_folder",
                                 "save_personal_file", "move_personal_file",
                                 "list_my_plans", "create_my_plan", "reschedule_my_plan", "cancel_my_plan"}
                )
                or (owner == "kuro-web" and tool == "get_current_time")
            )
        if owner == "kuro-schedule" and (self.no_web or self.cached):
            if tool=="local_schedule_write" and isinstance(args,dict) and args.get("action")=="create":
                item=args.get("item") or {}
                return isinstance(item,dict) and (item.get("kind") in ("study","deadline") or args.get("localOnly") is True)
            return tool in {"schedule_status", "local_schedule_write","calendar_withdraw"} or (
                tool == "schedule_list" and (not isinstance(args, dict) or args.get("cacheOnly", True) is True)
            )
        if self.no_web and owner == "project-workspace" and tool in _NETWORK:
            return False
        if owner == "kuro-web" and tool != "get_current_time":
            return not self.no_web and (not self.no_search or tool == "fetch_content")
        if owner == "omi-search" and (self.cached or self.no_web):
            if not isinstance(args, dict):
                return False
            refresh = args.get("refresh_policy", {})
            return (
                args.get("refresh_if_missing", False) is False
                and args.get("realtime_policy", "cache_only") == "cache_only"
                and isinstance(refresh, dict)
                and refresh.get("mode", "off") == "off"
            )
        return True

    def prepare(self, name, args, schema):
        if (not self.local_only and name == "kuro-schedule::schedule_list"
                and (self.no_web or self.cached) and isinstance(args, dict)):
            args = {"cacheOnly": True, **args}
        if name.startswith("omi-search::") and (self.cached or self.no_web) and isinstance(args, dict):
            args = dict(args)
            for key, value in (("realtime_policy", "cache_only"), ("refresh_if_missing", False)):
                if key in schema.get("properties", {}):
                    args.setdefault(key, value)
            if "refresh_policy" in schema.get("properties", {}) and isinstance(
                args.get("refresh_policy", {}), dict
            ):
                args["refresh_policy"] = {"mode": "off", **args.get("refresh_policy", {})}
        return args


def turn_scope(text):
    text = re.sub(
        r"(?:不是|並非|沒有說|並沒有要求)\s*(?:要你)?\s*(?:不要|禁止|不用|別)|"
        r"(?:不要|不用|不必)\s*(?:特別|特地|刻意)|\bnot (?:asking you to )?(?:avoid|forbid)\b",
        " ",
        instructions(text),
    )
    neg = r"(?:不要|不用|不得|禁止|別|不准|不可|不必|無需|請勿|勿|不)\s*"
    use = r"(?:使用|用|呼叫|調用|動用|透過|啟用)?\s*"
    quant = r"(?:任何|所有|一切|全部)?\s*"
    only = r"(?:只|僅)(?:能|可|允許)?(?:使用|用|讀取|讀|查|靠|從|限)?\s*"
    text = re.sub(neg + use + quant + r"外部工具", "只讀本機", text)
    return TurnScope(
        disabled=bool(
            re.search(
                neg
                + use
                + quant
                + r"(?:工具(?!列|欄|箱|書|人)|tools?\b)|(?:所有|全部)工具(?:都)?(?:禁用|不用)|"
                r"\b(?:no|without|disable|(?:do not|don't|never)\s+(?:use|call|invoke))\s+(?:(?:any|all|the)\s+)?tools?\b",
                text,
            )
        ),
        no_web=bool(
            re.search(
                neg
                + r"(?:再|去)?(?:查詢?|搜尋|使用|用|連接|訪問|瀏覽)?(?:上網|聯網|連網|網路|外網|網站|網頁內容)|"
                r"\b(?:offline only|no internet|without internet|(?:do not|don't|never) (?:browse|access the internet))\b",
                text,
            )
        ),
        no_search=bool(
            re.search(
                neg
                + r"(?:上網)?(?:搜尋|搜索|搜網)|\b(?:no search|do not search|don't search|without searching)\b",
                text,
            )
        ),
        local_only=bool(re.search(only + r"(?:本機|本地|局部檔案|專案檔案)|\blocal (?:files )?only\b", text)),
        omi_only=bool(re.search(only + r"omi(?![a-z0-9_])|\bomi only\b", text)),
        cached=bool(re.search(only + r"(?:既有)?快取|讀快取|cache[_ -]only|不刷新", text)),
    )


def task_clauses(text):
    """Remove quoted material and file operands before classifying each request."""
    text = re.sub(
        r"(?:[a-z]:)?(?:[\w.-]+[/\\])+[\w./\\-]+|\b[\w-]+\.(?:md|txt|json|py|csv)\b",
        " FILE ",
        instructions(text),
        flags=re.ASCII,
    )
    for part in re.split(
        r"[，,。；;！!?\n]|另外|同時|以及|順便|並(?:且)?|再(?:幫我)?查|\band (?:also )?(?=check|look|fetch|read)",
        text,
    ):
        if part.strip():
            yield part.strip()


def reference_task(part):
    return bool(
        re.search(
            r"字典|詞典|單字|字義|詞義|翻譯|怎麼拼|什麼意思|檔案|讀檔|\b(?:file|dictionary|define|translate|meaning|spelling)\b",
            part,
            re.I,
        )
    )
