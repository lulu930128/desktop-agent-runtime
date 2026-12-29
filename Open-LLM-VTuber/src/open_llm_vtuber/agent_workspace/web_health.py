"""Owner-facing, read-only status. Never synchronize, infer, speak or reconnect on a probe."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import time

from . import life
from .store import stamp


def _time(value):
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
            value = int(when.timestamp() * 1000) if when.tzinfo else None
        except (OSError, ValueError, OverflowError):
            return None
    if type(value) is int and 0 < value < 253402300800000:
        return value
    return None


def _row(key, group, name, state, detail, action="", *, success=None, observed=None, due=None):
    return dict(id=key, group=group, name=name, state=state, detail=detail, action=action,
                lastSuccess=_time(success), observedAt=_time(observed), nextAt=_time(due))


def _gmail():
    from kuro_core.mail_adapter import build_mail_status
    from kuro_launcher.config import load_config
    from kuro_launcher.mail_environment import mail_enabled, mail_paths

    config = load_config(Path(os.environ["KURO_LAUNCHER_SETTINGS_FILE"]))
    if not mail_enabled(config):
        return _row("gmail", "external", "Gmail", "off", "未啟用郵件狀態來源")
    path = mail_paths(config)[0]
    # A changed launcher setting is not evidence that the producer has adopted it.
    if os.environ.get("KURO_MAIL_STATUS_FILE") and Path(os.environ["KURO_MAIL_STATUS_FILE"]) != path:
        return _row("gmail", "external", "Gmail", "unknown", "啟動時與現在的狀態來源不一致",
                    "核對郵件服務實際載入的設定。")
    item = build_mail_status(path, as_of=datetime.now(timezone.utc),
                             ttl_seconds=config.core_mail_ttl_seconds, max_bytes=config.core_mail_max_bytes)["item"]
    return _mail_row(item)


def _mail_row(item):
    fields = item["metrics"]
    ok = fields.get("lastAttemptOk")
    result = dict(success=item.get("observedAt"), observed=fields.get("lastAttemptAt"))
    # A valid, possibly current cache can outlive an invalid OAuth grant.
    if item.get("availability") == "auth_required" or (ok is False and fields.get("errorType") == "auth_required"):
        reason = {"oauth_invalid_grant": "授權已失效", "oauth_client_rejected": "授權用戶端遭拒",
                  "oauth_scope_denied": "缺少郵件讀取權限"}.get(fields.get("errorCode"), "需要重新授權")
        if item.get("freshness") == "stale":
            reason += "，快照已過期"
        return _row("gmail", "external", "Gmail", "auth", reason, "請重新連接 Gmail。", **result)
    if ok is False:
        reason = {"mail_rate_limited": "郵件服務暫時限流", "mail_transport": "郵件連線中斷",
                  "mail_permission_denied": "讀取郵件遭拒"}.get(fields.get("errorCode"), "上次讀取失敗")
        return _row("gmail", "external", "Gmail", "error", reason, "檢查郵件服務最近的讀取結果。", **result)
    if item.get("freshness") == "stale":
        return _row("gmail", "external", "Gmail", "stale", "上次成功的快照已過期", "檢查郵件輪詢程序。", **result)
    if ok is True and item.get("status") == "current" and _time(result["success"]):
        return _row("gmail", "external", "Gmail", "ok", "上次讀取成功，快照仍有效", **result)
    return _row("gmail", "external", "Gmail", "unknown", "尚無完整讀取結果", "檢查郵件狀態來源。", **result)


def _calendar():
    from ..mcpp.schedule_transport import request
    return _calendar_row(request("overview", timeout=1.5))


def _calendar_row(result):
    if result.get("ok") is False or not isinstance(result.get("calendar"), dict):
        return _row("calendar", "external", "Google Calendar", "unknown", "無法確認本機行事曆服務",
                    "檢查 Core 連線後再查。")
    data = result["calendar"]
    status, auth = data.get("status"), data.get("authorization")
    times = dict(success=data.get("lastSync"))
    name = "Google Calendar"
    auth_errors = {
        "authorization_expired": "授權已過期", "authorization_required": "尚未取得授權",
        "missing_scope": "缺少日曆權限", "credential_unavailable": "本機授權無法使用",
        "calendar_access_lost": "已失去這份日曆的存取權", "google_forbidden": "Google 拒絕存取",
        "account_changed": "授權帳戶已變更", "desktop_client_required": "未設定授權用戶端",
        "offline_access_required": "未取得離線存取權",
    }
    reason = auth_errors.get(status) or auth_errors.get(auth)
    if auth == "waiting_for_browser":
        return _row("calendar", "external", name, "warn", "正在等待授權", "在授權瀏覽器完成連接。", **times)
    if reason:
        if data.get("stale") and times["success"]:
            reason += "，同步資料已過期"
        return _row("calendar", "external", name, "auth", reason, "請檢查行事曆授權。", **times)
    if auth:
        return _row("calendar", "external", name, "warn", "最近一次授權未完成", "檢查行事曆連線。", **times)
    if status == "stale" or (status == "synced" and data.get("stale")):
        return _row("calendar", "external", name, "stale", "超過同步間隔", "檢查行事曆同步程序。", **times)
    if status in ("unconnected", "disconnected", "disabled", "local_only"):
        return _row("calendar", "external", name, "off", "尚未連接 Google 帳戶", **times)
    if status in ("syncing", "pending"):
        return _row("calendar", "external", name, "busy", "同步中或等待同步", **times)
    if status == "synced" and _time(data.get("lastSync")) and data.get("credentialPresent") is True:
        if any(r.get("state") == "unknown" for r in data.get("operations", ())):
            return _row("calendar", "external", name, "warn", "已同步，仍有寫入結果未確認",
                        "先查原操作回執，避免重送。", **times)
        return _row("calendar", "external", name, "ok", "上次同步成功，仍在同步間隔內", **times)
    return _row("calendar", "external", name, "error" if status and status != "synced" else "unknown",
                "無法確認同步成功", "檢查行事曆同步結果。", **times)


def _history(actor=""):
    from .. import personal_experience as xp
    config = xp.settings()
    if not config:
        return _row("history", "memory", "Memory Core", "off", "未設定個人經歷服務")
    # Only compare this Host's metadata. Never return a grant, credential or timeline.
    try:
        session = xp.client(config)
    except ValueError:
        return _row("history", "memory", "Memory Core", "auth", "尚無可用的服務授權",
                    "核對 Memory Core 的桌寵授權。")
    with session as client:
        params = {"params": {"include_own_grants": True}} if actor and config.get("history_v2") is True else {}
        response = client.get("experiences/status", timeout=2, **params)
        if response.status_code in (401, 403):
            return _row("history", "memory", "Memory Core", "auth", "服務拒絕目前身分",
                        "核對 Memory Core 的桌寵授權。")
        response.raise_for_status()
        identity = response.json()
        if identity.get("contract") != "personal_experience.v1":
            raise ValueError
    if not params:
        return _row("history", "memory", "Memory Core", "ok", "狀態服務可連線，未讀取個人經歷")
    if not xp.grants_match(config, identity):
        return _row("history", "memory", "Memory Core", "auth", "主機與服務的經歷接收授權不一致",
                    "核對角色、專案及生效時間，避免遺漏新經歷。")
    projects = {rule["project_id"] for rule in config.get("read", []) if rule["character_id"] == actor}
    if not projects:
        return _row("history", "memory", "Memory Core", "idle", "連線正常，這位角色尚未設定個人經歷讀取範圍")
    scope = f"{len(projects - {''})} 個專案" if projects - {""} else ""
    if "" in projects:
        scope += ("及" if scope else "") + "普通聊天"
    return _row("history", "memory", "Memory Core", "ok",
                f"主機接收授權一致。此角色已設定讀取{scope}，可在「記憶與關係」切換。")


def _retrieval():
    from ..memory_profile import retrieval_status
    values = retrieval_status()
    labels = {"off": ("off", "未啟用"), "pending": ("idle", "等待首次檢索"),
              "loading": ("busy", "正在載入"), "loaded": ("ok", "已載入"),
              "unavailable": ("error", "模型檔無法讀取"), "failed": ("error", "載入失敗")}
    rows = []
    for key, name in (("encoder", "記憶向量檢索"), ("reranker", "記憶相關性排序")):
        state, detail = labels.get(values[key]["state"], ("unknown", "尚無狀態"))
        rows.append(_row(key, "memory", name, state, detail, "檢查本機檢索模型。" if state == "error" else ""))
    return rows


def _docker():
    from . import lab_runner
    result = subprocess.run([*lab_runner.DOCKER, "image", "inspect", lab_runner.IMAGE, "--format", "{{.Id}}"],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=2.5,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not result.returncode and re.fullmatch(rb"sha256:[a-f0-9]{64}", result.stdout.strip()):
        return _row("docker", "lab", "Docker 研究環境", "ok", "可讀取研究映像，未執行容器")
    return _row("docker", "lab", "Docker 研究環境", "error", "無法確認研究映像",
                "檢查 Docker Desktop 與本機研究映像。")


def _model_name(model):
    if not isinstance(model, str) or not re.fullmatch(r"[\w.:-]{1,100}", model):
        return ""
    return model[7:].replace("::", "/") if model.startswith("ollama:") else model


def _work(journal, actor, label, now):
    """Count saved revisions and confirmed actions, never intent alone."""
    from .exploration import CITATION_ERRORS
    # Reuse the scheduler's day/reset-aware reason and its verified active lock.
    # Never return this snapshot: it also contains plans, topics and receipts.
    status = life.snapshot(journal, actor, now)
    current = status["current"] or {}
    locked = status["locked"] if current and current["id"] == status["job"] else None
    configured = status["config"].get("model") if status["enabled"] else None
    active = locked["config"]["model"] if locked else configured
    state = current.get("state")
    why = status.get("reason")
    success = journal.db.execute("""
        SELECT max(s.finished) FROM steps s JOIN jobs j ON j.id=s.job
        WHERE s.actor=? AND s.phase='save' AND s.state='done'
            AND j.mode='explore' AND j.state='completed' AND j.outcome='saved'
    """, (actor,)).fetchone()[0]
    failure = journal.db.execute("""
        SELECT s.error, coalesce(s.finished,j.updated) AS at, j.outcome
        FROM steps s JOIN jobs j ON j.id=s.job
        WHERE s.actor=? AND j.mode='explore' AND j.state!='cancelled'
            AND s.state IN ('unknown','failed')
        ORDER BY at DESC LIMIT 1
    """, (actor,)).fetchone()
    blocked = journal.db.execute("""
        SELECT count(*) FROM jobs j WHERE j.mode!='explore' AND j.state='blocked'
            AND EXISTS (SELECT 1 FROM steps s WHERE s.job=j.id AND s.actor=?)
    """, (actor,)).fetchone()[0]
    due = current.get("due") if state == "queued" else None
    failure_text = ""
    if failure:
        failure_text = ("草稿引用未通過，未保存" if failure[0] in CITATION_ERRORS else
                        "草稿驗證未通過，未保存" if failure[2] == "draft_rejected" else
                        "模型容量不足，本輪未完成" if failure[2] == "context_exceeded" else
                        "選題格式未通過，已保留下一期" if failure[2] == "decision_rejected" else
                        "研究來源暫時無法使用" if failure[2] == "source_unavailable" else "工作步驟失敗或結果未確認")
    action = ""
    if state == "blocked" or (status.get("unknown") and state != "running"):
        level, detail = "error", "本輪停在未確認的步驟"
        action = ("到研究室的「自主生活」核對用量，再查看原工作。" if status.get("unknown")
                  else "到背景工作檢查原步驟與回執，勿重複送出。")
    elif state == "running":
        level, detail = "busy", "正在處理本輪工作"
    elif not status["enabled"] and not state:
        level, detail = "off", "未啟用自主排程"
    elif status.get("paused") or status["globalPaused"] or state == "paused":
        level, detail = "off", "自主工作已暫停"
        due = None
    elif state != "queued":
        level, detail, action = "unknown", "已啟用，未找到待執行工作", "檢查研究室與背景排程。"
    elif why in (*life.MODEL_WAITS, "activity_space_unavailable", "activity_revision_unavailable"):
        level = "warn"
        detail, action = {
            "model_connection_unavailable": ("模型無法連線", "檢查模型服務。"),
            "model_catalog_unavailable": ("等候模型清單", "確認服務回應。"),
            "model_capability_unavailable": ("模型能力未確認", "核對模型及思考設定。"),
            "model_unavailable": ("等待模型恢復", "檢查研究模型與服務連線。"),
            "activity_space_unavailable": ("無法開啟角色工作區", "檢查工作區所在磁碟。"),
            "activity_revision_unavailable": ("無法讀取原稿", "檢查研究成果與工作區。"),
        }[why]
    elif due is not None and due < now - 300_000:
        level, detail, action = "warn", "已超過預定時間 5 分鐘，仍在排隊", "檢查背景工作是否等待其他任務。"
    else:
        level, detail = "idle", {
            "tokens": "等待額度恢復", "time": "等待可用時段", "chat": "等待對話結束",
            "resume": "等待續作",
            "window": "等待工作時段", "rest_until": "自行安排休息", "rest_today": "今天休息",
        }.get(why, "下一輪已排定")
    from .life_actions import timeline, comparison
    saved_at = success
    last = next(timeline(journal.db, actor, limit=1), None)
    if last and "unresolved" in last["categories"] and (last["actions"] or last.get("skipped")):
        detail += "。上期有未完成或未確認的行動"
        if level == "idle":
            level = "warn"
    if last and last["status"] == "confirmed" and last["outcome"] == "activity":
        success = max(success or 0, last["at"])
    if blocked and level != "error":
        level, detail = "error", f"{detail}，另有 {blocked} 項背景工作受阻"
        action = "到背景工作核對受阻步驟。"
    if failure and failure[1] > (success or 0) and level == "idle":
        level = "warn"
    if locked and configured and active != configured:
        detail += f"。本輪使用 {_model_name(active) or '已鎖定模型'}，下期設定為 {_model_name(configured) or '其他模型'}"
    if last:
        def local_time(value):
            return life.clock.local(status["config"], value).strftime("%m/%d %H:%M") if value else "無"

        windows = comparison(journal.db, actor, status["config"], now)
        current_counts = windows["week"]["counts"]
        prior_counts = windows["priorWeek"]["counts"]
        labels = {"rest":"休息", "wait":"等待", "thought":"構思", "exchange":"交流",
                  "edit":"改檔", "calculation":"計算", "research":"查研", "creation":"創作", "saved":"保存",
                  "replay":"沿用回執", "duplicate":"攔重", "unresolved":"未決"}
        detail += f"。最近活動 {local_time(last['at'])}，最近保存 {local_time(saved_at)}。"
        detail += "近七日／前七日同期（今日未完，可重疊）" + "、".join(
            f"{label_text} {current_counts.get(key, 0)}/{prior_counts.get(key, 0)}"
            for key, label_text in labels.items())
    detail += "。" + journal.growth_status(actor)["detail"]
    row = _row("work-" + actor, "runtime", label + " 自主工作", level, detail, action, success=success, due=due)
    row.update(lastActivity=last["at"] if last else None, lastSaved=saved_at)
    if failure:
        row.update(lastFailure=_time(failure[1]), failureReason=failure_text)
    return row, active


def _role_row(gateway, actor, name, role):
    try:
        latest = gateway.store.db.execute("""
            SELECT max(updated) FROM requests WHERE actor=? AND op='ai.send' AND state='finished'
        """, (actor,)).fetchone()[0]
    except Exception:
        latest = None
    if actor in gateway.desktop.paused or role.get("paused"):
        level, detail, action = "off", "角色已暫停", ""
    elif role.get("status") != "ready":
        level, detail, action = "error", "角色未就緒", "檢查桌寵啟動狀態與角色連線。"
    elif role.get("busy"):
        level, detail, action = "busy", "對話中", ""
    else:
        level, detail, action = "ok", "對話服務已就緒", ""
    return _row("role-" + actor, "runtime", name, level, detail, action, success=latest)


def _last_model_use(journal, actor, model):
    # Success here means that this actor completed a model step. A successful
    # choose step is not evidence that a report was saved by the write step.
    local = model.startswith("ollama:")
    name = model[7:].replace("::", "/") if local else model
    row = journal.db.execute("""
        SELECT max(s.finished) FROM steps s JOIN jobs j ON j.id=s.job
        WHERE j.mode='explore' AND s.actor=? AND s.state='done' AND s.phase IN ('choose','write')
          AND json_valid(s.result) AND json_extract(s.result,'$.reasoning.status')='completed'
          AND json_extract(s.result,'$.model')=? AND json_extract(s.result,'$.provider')=?
    """, (actor, name, "ollama_llm" if local else "openai_llm")).fetchone()
    return _time(row[0])


def _last_playback(gateway, actor):
    # A settled step can mean that playback could not be confirmed. Require
    # an actual completed receipt, never volume settings, a request or a preview.
    times = []
    try:
        times.append(_time(gateway.desktop.workspace.journal.db.execute("""
            SELECT max(finished) FROM steps WHERE actor=? AND phase='speak' AND state='done'
              AND error IS NULL AND json_valid(result) AND json_extract(result,'$.status')='completed'
        """, (actor,)).fetchone()[0]))
    except Exception:
        pass
    try:
        times.append(_time(gateway.store.db.execute("""
            SELECT max(updated) FROM requests WHERE actor=? AND op='ai.send' AND state='finished'
              AND json_valid(result) AND json_extract(result,'$.speech.status')='completed'
        """, (actor,)).fetchone()[0]))
    except Exception:
        pass
    return max(filter(None, times), default=None)


def _services(context):
    # Read the published discovery snapshots. executor.inventory() can reload policy.
    manager = context.tool_manager
    enabled = set(getattr(manager, "enabled_servers", ()) or ())
    registered = set(getattr(getattr(context, "mcp_server_registery", None), "servers", {}) or {})
    dirty = getattr(manager, "_dirty", ())
    results = getattr(getattr(manager, "adapter", None), "discovery_results", {})
    rows = []
    for key in sorted(registered | enabled):
        result = results.get(key)
        success = getattr(result, "cache_observed_at", None)
        observed = getattr(result, "observed_at", None)
        action = ""
        if key not in enabled:
            state, detail = "off", "未啟用"
        elif key in dirty:
            state, detail, action = "stale", "工具清單待更新", "到 MCP 中心更新清單。"
        elif not result:
            state, detail = "unknown", "尚無探索紀錄"
        elif not result.complete:
            state = "auth" if result.reason == "source_auth_denied" else "error"
            detail = {"source_auth_denied": "服務拒絕授權", "timeout": "探索逾時",
                      "discovery_timeout": "探索逾時", "transport_offline": "服務連線中斷",
                      "schema_changed": "工具清單已變更"}.get(result.reason, "工具探索失敗")
            action = "到 MCP 中心檢查授權。" if state == "auth" else "到 MCP 中心檢查服務與連線。"
        else:
            success = observed
            state, detail = "ok", f"上次探索成功，共 {len(result.tools or ())} 個工具"
        # No arguments, paths, raw exceptions or peer-supplied schemas leave this process.
        label = key if re.fullmatch(r"[\w.-]{1,80}", key) else "服務 " + str(len(rows) + 1)
        rows.append(_row(f"mcp-{len(rows)}", "mcp", label, state, detail, action,
                         success=success, observed=observed))
    return rows or [_row("mcp", "mcp", "MCP 工具", "off", "目前沒有已登記的服務")]


def _tts(engine):
    from kuro_launcher.voice_client import readiness
    url = getattr(engine, "api_url", "")
    if not re.fullmatch(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):\d{1,5}/tts/?", url) or not engine.voice_id:
        return _row("tts", "voice", "語音合成", "unknown", "角色未綁定可查詢的本機語音服務")
    result = readiness(url.rsplit("/tts", 1)[0], engine.voice_id, timeout=2)
    state = {"cold": "idle", "busy": "busy", "unavailable": "error", "available": "ok"}[result["state"]]
    if result.get("lastInference") == "failed":
        return _row("tts", "voice", "語音合成", "error", "上次合成失敗", "檢查中央語音服務與角色聲音。")
    return _row("tts", "voice", "語音合成", state, result["reason"])


async def _playback(gateway, actor):
    from . import web_speech
    data = await web_speech.handle(gateway, actor, "playback", {}, None, False)
    playback = data.get("playback", {})
    if not data.get("ok") or playback.get("connected") is not True:
        return _row("playback", "voice", "桌寵播放", "error", "未確認播放裝置連線", "檢查桌寵視窗與播放連線。")
    preview = playback.get("preview")
    if preview == "failed":
        return _row("playback", "voice", "桌寵播放", "error", "上次試聽失敗", "檢查音訊輸出裝置。")
    if preview in ("starting", "playing") or playback.get("busy"):
        return _row("playback", "voice", "桌寵播放", "busy", "播放裝置使用中")
    if playback.get("volume") == 0:
        return _row("playback", "voice", "桌寵播放", "off", "裝置已連線，目前靜音")
    if not playback.get("previewAvailable"):
        return _row("playback", "voice", "桌寵播放", "idle", "裝置已連線，角色目前無法試聽")
    detail = "裝置已連線，試聽播放完成" if preview == "ended" else "裝置已連線，未驗證實際播放"
    return _row("playback", "voice", "桌寵播放", "ok", detail)


def _active_model(context):
    llm = getattr(getattr(context, "agent_engine", None), "_llm", None)
    model = getattr(llm, "model", None)
    if not model:
        return None
    if hasattr(llm, "desktop_context") or getattr(getattr(context, "config", None), "local_only", False):
        from .local_choices import identity
        if not model.startswith("ollama:"):
            return identity(model)
    return model


def _catalog_cache(context):
    """Use only the role's own live client snapshot, never another role's account."""
    if (context is None or getattr(context, "qt_profile_switching", False)
            or getattr(getattr(context, "config", None), "local_only", False)):
        return None
    llm = getattr(getattr(context, "agent_engine", None), "_llm", None)
    client = getattr(llm, "client", None)
    cached = getattr(llm, "_model_list_cache", None)
    if (client is None or not isinstance(cached, tuple) or len(cached) != 4
            or cached[0] is not client or cached[2] is None):
        return None
    return cached[1:]


async def _models(selected):
    # Do not refresh cloud credentials, submit prompts or trigger a paid provider.
    local = {}
    if any(name and name.startswith("ollama:") for _, name, _, _ in selected):
        from .local_choices import discover
        try:
            local = {m["id"]: m for m in await asyncio.wait_for(discover(), timeout=2.5)}
        except Exception:
            local = None
    result = []
    for label, model, last, cached in selected:
        action = ""
        name = _model_name(model)
        if not model:
            state, detail = "unknown", "尚無選用模型紀錄"
        elif model.startswith("ollama:"):
            if local is None:
                state, detail, action = "error", "無法讀取本機目錄", "檢查 Ollama 連線。"
            elif model not in local:
                state, detail, action = "error", "本機未列出這個模型", "核對已安裝的本機模型。"
            elif not local[model].get("selectable"):
                state, detail, action = "warn", "已安裝，未確認支援", "檢查模型能力與設定。"
            else:
                state, detail = "ok", "本機可選用，未執行推論"
        elif cached is None:
            state, detail = "unknown", "尚無服務目錄，未向供應商發出請求"
        elif cached[0] <= time.monotonic() or cached[2]:
            state, detail = "stale", "服務目錄已過期"
        elif model not in cached[1]:
            state, detail, action = "warn", "供應商目錄未列出", "檢查模型存取權。"
        else:
            state, detail = "ok", "服務目錄可見，未執行推論"
        result.append(_row(f"model-{len(result)}", "model", label, state,
                           (name + " · " if name else "") + detail, action, success=last))
    return result


async def _probe(key, group, name, check):
    try:
        result = await asyncio.wait_for(check, timeout=3.5)
        return result if isinstance(result, list) else [result]
    except asyncio.TimeoutError:
        detail = "讀取狀態逾時"
    except Exception:
        # A missing local dependency or denied service must not obscure other failures.
        detail = "無法取得狀態"
    return [_row(key, group, name, "unknown", detail, "檢查服務連線後再試。")]


async def health(gateway, actor):
    """Only public status fields leave this module. Keep DB access on the owner loop."""
    workspace = gateway.desktop.workspace
    now = stamp()
    try:
        desktop = gateway.roles()
        roles = {role["id"]: role for role in desktop["roles"]}
    except Exception:
        desktop = {}
        roles = {}
    try:
        _, context = gateway.target(actor)
    except Exception:
        context = None

    rows = [_row("runtime", "runtime", "桌寵 Runtime", "ok", "對話服務已回應")]
    if desktop.get("qt") is False:
        rows.append(_row("qt", "runtime", "Qt 桌面", "error", "桌面控制通道未連線", "檢查桌寵主視窗。"))
    config = getattr(context, "config", None)
    headless = getattr(config, "headless", False)
    if context is not None and not headless:
        try:
            if not gateway.desktop.recipients(actor):
                rows.append(_row("pet", "runtime", "桌寵視窗", "error", "目前角色沒有顯示連線",
                                 "檢查桌寵視窗是否已開啟。"))
        except Exception:
            rows.append(_row("pet", "runtime", "桌寵視窗", "unknown", "無法確認顯示連線"))
    available = workspace.journal is not None and not workspace.failure and not workspace.stopping
    if not available:
        rows.append(_row("scheduler", "runtime", "背景工作服務", "error", "排程或工作紀錄無法使用",
                         "檢查桌寵工作服務與啟動紀錄。"))
    try:
        chat = _active_model(context)
    except Exception:
        chat = None
    models = [("桌面對話模型", chat, None, _catalog_cache(context))]
    for identity, profile in workspace.configurations().items():
        role = roles.get(identity, {})
        name = role.get("name") or profile.character_config.character_name or identity
        rows.append(_role_row(gateway, identity, name, role))
        if available and identity in life.SPACE_ACTORS:
            try:
                row, model = _work(workspace.journal, identity, name, now)
                rows.append(row)
                if model:
                    try:
                        last = _last_model_use(workspace.journal, identity, model)
                    except Exception:
                        last = None
                    cached = None
                    if not model.startswith("ollama:"):
                        try:
                            owner = context if identity == actor else gateway.target(identity)[1]
                            cached = _catalog_cache(owner)
                        except Exception:
                            pass  # No role context is not evidence of a denied account.
                    models.append((name + " 研究模型", model, last, cached))
            except Exception:
                rows.append(_row("work-" + identity, "runtime", name + " 自主工作", "unknown",
                                 "無法讀取排程或回執", "檢查研究室工作紀錄。"))
    try:
        rows.extend(_services(context))
    except Exception:
        rows.append(_row("mcp", "mcp", "MCP 工具", "unknown", "無法取得角色的服務清單",
                         "檢查角色連線與 MCP 中心。"))
    checks = [
        _probe("gmail", "external", "Gmail", asyncio.to_thread(_gmail)),
        _probe("calendar", "external", "Google Calendar", asyncio.to_thread(_calendar)),
        _probe("history", "memory", "Memory Core", asyncio.to_thread(_history, actor)),
        _probe("retrieval", "memory", "記憶檢索", asyncio.to_thread(_retrieval)),
        _probe("docker", "lab", "Docker 研究環境", asyncio.to_thread(_docker)),
        _probe("models", "model", "模型", _models(models)),
    ]
    if headless or getattr(config, "silent", False):
        rows.append(_row("tts", "voice", "語音合成與播放", "off", "此角色已設為靜音或無視窗模式"))
    elif context is not None:
        checks.extend([
            _probe("tts", "voice", "語音合成", asyncio.to_thread(_tts, getattr(context, "tts_engine", None))),
            _probe("playback", "voice", "桌寵播放", _playback(gateway, actor)),
        ])
    else:
        rows.append(_row("tts", "voice", "語音合成與播放", "unknown", "角色未連線"))
    for batch in await asyncio.gather(*checks):
        rows.extend(batch)
    for row in rows:
        if row["id"] == "playback":
            row["lastSuccess"] = _last_playback(gateway, actor)
    return dict(ok=True, actor=actor, roleName=roles.get(actor, {}).get("name") or life.SPACE_ACTORS.get(actor),
                checkedAt=now, rows=rows)
