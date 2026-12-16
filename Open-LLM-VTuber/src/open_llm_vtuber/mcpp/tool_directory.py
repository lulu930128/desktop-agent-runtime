"""Browsable projection of admitted tools. Guidance never replaces an owner wire name."""
import re
from .tool_identity import legacy_canonical, split_identity

INTENTS = {
    "web_research": ("搜尋", "搜索", "ウェブ検索", "ネット検索", "ウェブを検索", "網頁", "网页", "web search"),
    "local_files": ("工作區", "工作区", "ワークスペース", "專案檔案", "workspace"),
    "personal_files": ("個人空間", "个人空间", "個人フォルダ", "個人ファイル", "personal files"),
    "media_parser": ("字幕", "動画", "影音", "影片", "subtitles"),
    "document_parser": ("文件解析", "文書", "文档", "document"),
    "mail": ("郵件", "邮件", "メール"),
    "schedule": ("行程", "日曆", "日历", "カレンダー", "予定"),
    "japanese_study": ("日語", "日文", "日本語", "japanese study"),
    "english_study": ("英語", "英文", "英语", "english study"),
    "listening_audio": ("聽力", "听力", "聞き取り", "listening"),
}
WORKSPACE = {
    "inspect_project": ("專案概覽", "项目概览", "プロジェクト概要", "project overview"),
    "analyze_code": ("依賴", "定義", "依存関係", "シンボル", "symbol", "dependency"),
    "search_text": ("搜尋文字", "搜索文本", "文字列検索", "literal text"),
    "investigate": ("綜合調查", "综合调查", "総合調査", "combined report"),
}
OLD_FILES = {"kuro-filesystem::" + name for name in ("list_allowed_roots", "list_directory", "search_files", "read_text_file")}
TW = "omi-search::omi_open_tw_workspace"


class DirectoryPage:
    def __init__(self, rows, catalog, phrase, peers):
        self.categories = {}
        self.guides = {}
        self.recommended = set()
        self.alternatives = {}
        for category, definition in catalog.categories.items():
            defaults = [legacy_canonical(n) for n in definition.get("default_tools", [])]
            for owner in {split_identity(n)[0] for n in defaults}:
                self.categories.setdefault(owner, []).append(category)
            for item in definition.get("tools", []):
                if isinstance(item, dict) and item.get("when"):
                    self.guides[legacy_canonical(item["name"])] = item["when"]
            keys = [*definition.get("intent_keywords", []), *INTENTS.get(category, ())]
            if phrase and any(k and k.casefold() in phrase for k in keys):
                self.recommended.update(defaults)
                for item in definition.get("tools", []):
                    if isinstance(item, dict) and any(k.casefold() in phrase for k in item.get("intent_keywords", []) if k):
                        self.recommended.add(legacy_canonical(item["name"]))
                if category == "web_research":
                    self.recommended.update(("kuro-web::search_web", "kuro-web::fetch_content"))
        for name, keywords in WORKSPACE.items():
            if any(k in phrase for k in keywords):
                self.recommended.add("project-workspace::" + name)

        # Only accept a current recommendation from the observed owner. A
        # numeric suffix by itself says nothing about the preferred surface.
        peers = peers or {}
        instructions = getattr(peers.get("omi-search"), "instructions", "") or ""
        match = re.search(r"for a new workspace use (omi_open_tw_workspace(?:_v\d+)?)\b", instructions, re.I)
        family = [r for r in rows if re.fullmatch(re.escape(TW) + r"(?:_v\d+)?", r["name"])]
        current = [r["name"] for r in family if r["allowed"] and
                   (r["name"] == "omi-search::" + match[1] if match else
                    "current taiwan workspace for new tasks" in r["description"].casefold())]
        self.preferred = current[0] if len(current) == 1 else None
        if self.preferred:
            compatible = {TW, TW + "_v2", TW + "_v3"}
            self.alternatives = {r["name"]: self.preferred for r in family
                                 if r["name"] in compatible and r["name"] != self.preferred}

    def describe(self, row, full):
        name = row["name"]
        view = {"name": name, "operation": row["operation"]}
        if not row["allowed"]:
            view.update(allowed=False, reason_code=row["reason_code"])
        if name in OLD_FILES or name in self.alternatives:
            view["legacy"] = True
        if name in self.alternatives:
            view["alternative"] = self.alternatives[name]
        if name in self.recommended or name == self.preferred:
            view["recommended"] = True
        desc = row["description"]
        view["description"] = desc if full or len(desc) <= 110 else desc[:109] + "…"
        if full:
            view["choices"] = row["choices"]
            view["parameters"] = row.get("parameters", [])
            if name in self.guides:
                view["usage"] = self.guides[name]
        return view

    def page(self, options, query, offset, full):
        def priority(row):
            name = row["name"]
            return (name.casefold() not in query, name in self.alternatives or name in OLD_FILES,
                    name != self.preferred and name not in self.recommended, name)
        ordered = sorted(options, key=priority)
        return [self.describe(row, full) for row in ordered[offset:offset + 12]]
