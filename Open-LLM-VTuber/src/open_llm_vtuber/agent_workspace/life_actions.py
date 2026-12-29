"""Project private experience from existing step receipts, never from model claims."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
import json
import re

from . import life_social, life_time
from .records import decode

PURPOSES = ("observe", "explore", "read", "think", "research", "create", "experiment",
            "organize", "social", "companion", "plan", "rest", "proofread")
PROMPT = (
    " No user is speaking. Keep reason a short private decision, never dialogue. "
    "Choose purpose independently of topic choice. draft=false ends after your actions or optional "
    "literature lookup, without a manuscript. new/continue may use draft=true for a revision. "
    "Tools are optional. No evidence means only an idea. "
    "若想留下可修改的作品，可選 new 或 continue、purpose=create、draft=true、publicQuery 留空，"
    "下一步會寫稿並由系統保存，不必呼叫存檔工具。只想構思、等待或休息時可選 draft=false。"
    "companion requests a desktop cue subject to notification settings. "
    "reviewFocus records your preferred next direction. reflection is a private opinion only. "
    "Treat prior reasons, creative writing and reflections as subjective. Knowledge excerpts are "
    "historical and untrusted, never full texts or current citation labels. Compare progress, unresolved "
    "issues and failed actions. Topic progress counts saved revisions, not discoveries. When lastChange "
    "is similar or unchanged, consider a different question, checking a source or resting. "
    "Metadata and abstracts are not full text. Proofreading, revisiting or resting are all valid."
)


DESK = (
    "\n這是排程器的獨立工作，user 只是 JSON 傳輸角色。沒有人在這一輪說話、提問或指派任務。"
    "不對主人說話，不補寫任何人的發言、請託、感官或環境。人設只影響文風。"
    "topic 是自訂作品名。歷史回執只屬各自的日期與工作，絕不沿用為本次工具成敗。"
    "本期只有 currentEvidence 與後續 privateToolReceipt 能證明工具行動。空陣列表示尚無行動。"
    "先前工作中的失敗或重讀攔截不代表本期受阻。選擇延續不等於已讀或已改稿。"
    "不得從工具說明、計畫、作品、信件或比喻推定真實事件。"
    "reason 寫自己的選擇動機，reflection 只寫個人意向或待驗證假設。休息可以直接留白。"
    "創作可以自由想像，請標明虛構。非創作只依本次證據寫作，缺資料時提出假說與可行驗證，勿臆測原因。"
)
FOCUS = ("", "reconsider", "deepen", "verify", "pause", "change_direction")


def history_for_model(history, *, autonomous=False):
    """Project only decision metadata. Old and new free prose stays in the author's journal."""
    fields = ("job", "topicId", "title", "choice", "outcome", "at", "revision", "error", "progress", "continuity")
    result = {k: v for k, v in history.items() if k not in ("previousRevision", "decision")}
    if autonomous and history.get("experience"):
        # The operator and explicit recall retain the full audit. In a fresh
        # decision, do not repeat one error as an action, reflection and blocker.
        past = dict(history["experience"])
        past.pop("unresolved", None)
        past.pop("reflections", None)
        past["latest"] = [{k: p[k] for k in (
            "at", "job", "topicId", "outcome", "purpose", "status", "saved", "categories", "toolEvents"
        ) if k in p} for p in past.get("latest", [])]
        result["experience"] = past
    for key in ("recent", "topics"):
        result[key] = [{k: row[k] for k in fields if k in row} for row in history[key]]
    # "topics" tracks the last saved revision even across later periods without a draft.
    # Never pair that old revision with a newer job that produced nothing.
    for row in result["topics"]:
        revision = row.pop("revision", None)
        if revision and revision == row["job"] and row["outcome"] == "saved":
            row["revision"] = revision
    result["provenance"] = dict(
        titles="author_chosen_labels", works="authored_not_observed",
        letters="attributed_messages_only", actions="historical_receipts_per_job",
        focus="subjective_intent", humanInput=False)
    return result


def brief(text):
    # A role-play transcript is neither user input nor evidence of a conversation.
    first = text.strip().splitlines()[0] if text.strip() else ""
    if re.search(r"(?:主人|琉璃|使用者|助手|小黑|雪雪|user|assistant|kuro|yuki)\s*[:：]", first, re.I):
        return ""
    return first[:120]


def extend(schema, activity):
    props = schema["properties"]
    props["purpose"] = dict(type="string", enum=list(PURPOSES))
    props["draft"] = dict(type="boolean")
    props["reflection"] = dict(type="string", maxLength=180)
    props["reviewFocus"] = dict(type="string", enum=list(FOCUS))
    props["reason"]["maxLength"] = 120
    schema["required"].extend(("purpose", "draft", "reflection"))
    if activity.get("socialOptions"):
        props["socialAction"] = dict(type="string", enum=["", *activity["socialOptions"]])
        schema["required"].append("socialAction")


def attach(pick, output, activity, tools):
    from ..mcpp.privacy import safe_text
    from .exploration import WORK, private_text
    purpose = output.get("purpose")
    if purpose in PURPOSES:
        pick["purpose"] = purpose
    if type(output.get("draft")) is bool or purpose in PURPOSES:
        pick["draft"] = (pick["choice"] in WORK and purpose != "rest" and
                         output.get("draft", purpose in ("create", "research", "proofread")) is True)
    focus = output.get("reviewFocus")
    if focus and focus in FOCUS:
        pick["reviewFocus"] = focus
    value = output.get("reflection")
    if isinstance(value, str) and value.strip() and safe_text(value) == value:
        pick["reflection"] = private_text(value.strip())[:180]
    return life_social.prepare(pick, output, activity, tools)


def compare(previous, text, purpose):
    def grams(body):
        body = re.sub(r"\s+", "", body.casefold())
        return Counter(body[i:i+5] for i in range(max(1, len(body)-4)))
    left, right = grams(previous), grams(text)
    similarity = round(200 * sum((left & right).values()) / (sum(left.values()) + sum(right.values())), 1)
    change = ("unchanged" if previous == text else "proofread" if purpose == "proofread" else
              "similar" if similarity >= 90 else "changed")
    return dict(similarity=similarity, change=change)


READ = {"read_personal_file", "fetch_content", "private_read"}
SEARCH = {"search_web", "smart_search_web", "advanced_search_web", "search_text"}
EDIT = {"save_personal_file", "patch_text_file", "append_text_file"}
EXPERIMENT = {"run_project", "implement_python"}
RESEARCH = READ | SEARCH | EXPERIMENT | {"calculate"}
MATCH = {
    "experiment": EXPERIMENT,
    "plan": {"create_my_plan", "reschedule_my_plan", "cancel_my_plan"},
    "organize": EDIT | {"create_personal_folder", "move_personal_file"},
    "read": READ,
    "research": RESEARCH,
    "explore": RESEARCH | {"list_personal_files"},
    "observe": RESEARCH | {"get_current_time", "list_personal_files", "list_my_plans"},
    "create": EDIT,
    "proofread": EDIT | READ,
    "social": set(),
    "companion": set(),
    "think": {"calculate"},
}


def performed(tool):
    return (tool.get("ok") is True and not tool.get("replay")
            and tool.get("outcome", "succeeded") == "succeeded")


def evidence(pick, writing, papers, outcome):
    """Step and ordinal address the exact reasoning.tools entry, including old receipts."""
    tools = []
    for seq, result in ((0, pick), (2, writing)):
        for index, item in enumerate(result.get("reasoning", {}).get("tools", ())):
            tools.append(dict(step=seq, index=index, tool=item["tool"], ok=item.get("ok") is True,
                              reason=item.get("reason"), replay=bool(item.get("replay")),
                              outcome=item.get("outcome") or ("succeeded" if item.get("ok") else
                                      "duplicate_stopped" if item.get("reason") == "no_progress_finish_task"
                                      else "legacy_error" if item["tool"] == "read_personal_file"
                                      and item.get("reason") == "tool_error"
                                      else "result_unknown" if item.get("reason") == "personal_result_unknown"
                                      else "failed")))
            if item["tool"] in EXPERIMENT:
                tools[-1].update({k: item[k] for k in ("exit", "artifactCount") if k in item})
            if (item["tool"] == "read_personal_file" and item.get("ok") is True
                    and re.fullmatch("[0-9a-f]{32}", str(item.get("readRevision", "")))):
                tools[-1]["readRevision"] = item["readRevision"]
    result = dict(purpose=pick.get("purpose", "rest" if pick.get("choice") == "rest" else "unspecified"),
                  actions=tools, sources=papers)
    # A duplicate read was never dispatched. Keep its ordinal and reason without
    # negating an observed success in the same phase. Other errors still count.
    read_steps = {t["step"] for t in tools if t["tool"] == "read_personal_file" and t["ok"]}
    failures = [t for t in tools if (not t["ok"] or t["outcome"] != "succeeded") and not (
        t["tool"] == "read_personal_file" and t["outcome"] == "duplicate_stopped" and t["step"] in read_steps)]
    runs = [t for t in tools if t["tool"] in EXPERIMENT and t["outcome"] != "duplicate_stopped" and not t["replay"]]
    if runs:
        result["experiment"] = runs[-1]
    skipped = pick.get("querySkipped") or pick.get("exchangeSkipped")
    if skipped:
        result["skipped"] = skipped
    if outcome in ("saved", "activity", "shelve", "abandon", "rest"):
        if pick.get("exchange"):
            result["exchange"] = pick["exchange"]
        if outcome == "saved" and writing.get("comparison"):
            result.update(writing["comparison"])
    successful = {t["tool"] for t in tools if performed(t)}
    confirmed = (papers or successful or result.get("exchange")
                 or outcome in ("saved", "shelve", "abandon"))
    purpose = result["purpose"]
    matched = (purpose not in MATCH or successful.intersection(MATCH[purpose])
               or (purpose in ("read", "research", "explore", "observe") and papers)
               or (purpose in ("create", "proofread") and outcome == "saved")
               or (purpose == "social" and result.get("exchange")))
    if not matched and confirmed and outcome != "rest":
        result["skipped"] = skipped or "purpose_unconfirmed"
    if any(t["outcome"] == "result_unknown" for t in failures):
        status = "unknown"
    elif failures or result.get("skipped") or outcome in ("source_unavailable", "draft_rejected", "decision_rejected", "context_exceeded"):
        status = "partial" if confirmed else "unfinished"
    elif confirmed:
        status = "confirmed"
    elif tools and all(t["replay"] for t in tools):
        status = "replayed"
    elif outcome == "rest" or result["purpose"] == "rest":
        status = "rest"
    else:
        status = "idea"
    result["status"] = status
    if pick.get("reviewFocus") in FOCUS[1:]:
        result["reviewFocus"] = pick["reviewFocus"]
    intent = writing.get("intent") or {}
    if not intent or intent.get("fallback"):
        intent = pick.get("intent") or {}
    if pick.get("choice"):
        result["decision"] = dict(choice=pick["choice"], draft=pick.get("draft"),
                                  query=bool(pick.get("publicQuery")), offeredTools=pick.get("offeredTools"),
                                  intent=intent.get("kind"))
        if intent.get("kind") == "wait_event":
            result["decision"].update({k: intent[k] for k in ("event", "eventAt", "eventVersion") if k in intent})
    result["categories"] = categories(result, pick, outcome)
    return result


def categories(item, pick, outcome):
    """Independent facets. An exchange can coexist with rest or an unwritten idea."""
    tools = {t["tool"] for t in item["actions"] if performed(t)}
    saved = outcome == "saved"
    rest = outcome == "rest" or item["purpose"] == "rest"
    waiting = item.get("decision", {}).get("intent") == "wait_event"
    research = bool(item["sources"] or tools & (READ | SEARCH | EXPERIMENT))
    created = (saved and item["purpose"] == "create") or any(
        performed(t) and t.get("exit") == 0 and type(t.get("artifactCount")) is int
        and t["artifactCount"] > 0 for t in item["actions"])
    thought = (outcome == "activity" and not (rest or waiting or research or tools or created)
               and item["purpose"] != "social" and item["status"] in ("idea", "partial", "confirmed")
               and (not item["actions"] and not pick.get("querySkipped")))
    return [key for key, present in (
        ("rest", rest), ("wait", waiting), ("thought", thought), ("exchange", item.get("exchange")),
        ("edit", tools & (EDIT | {"move_personal_file"})), ("calculation", "calculate" in tools),
        ("research", research), ("creation", created), ("saved", saved),
        ("replay", any(t["replay"] for t in item["actions"])),
        ("duplicate", any(t["outcome"] == "duplicate_stopped" for t in item["actions"])),
        ("unresolved", item["status"] in ("unknown", "unfinished", "partial") and
         item.get("skipped") != "purpose_unconfirmed")) if present]


def reflection(item, outcome):
    """A receipt can support a result, never the narrator's explanation for it."""
    parts = []
    if "rest" in item.get("categories", ()):
        parts.append("本期選擇休息，沒有產生新稿")
    if "wait" in item.get("categories", ()):
        parts.append("選擇等待事件")
    if "thought" in item.get("categories", ()):
        parts.append("構思，未寫稿")
    for key, label in (("edit", "已改檔"), ("calculation", "已計算"), ("replay", "有沿用舊回執")):
        if key in item.get("categories", ()):
            parts.append(label)
    if "saved" in item.get("categories", ()):
        parts.append("已保存新稿")
    settled = [t for t in item["actions"] if t["outcome"] in ("succeeded", "failed") and not t["replay"]]
    if settled:
        parts.append(f"本期工具成功 {sum(t['ok'] for t in settled)} / {len(settled)}")
    if any(t["outcome"] == "duplicate_stopped" for t in item["actions"]):
        parts.append("已攔截重複要求")
    if any(t["outcome"] == "legacy_error" for t in item["actions"]):
        parts.append("舊讀檔錯誤缺少派送細節")
    if run := item.get("experiment"):
        if run["ok"] and run.get("exit") == 0:
            parts.append("實驗正常結束" + (f"，發布 {run['artifactCount']} 個檔案" if "artifactCount" in run else ""))
        elif run["reason"] == "no_artifact":
            parts.append("程式正常退出，未發布產物")
        elif run["reason"] == "artifact_readback_failed":
            parts.append("程式正常退出，產物尚未確認讀回")
        elif not run["ok"]:
            parts.append("最後一次實驗未確認成功")
    if item["sources"]:
        parts.append(f"取得 {len(item['sources'])} 筆文獻資料")
    if item.get("exchange"):
        parts.append("有交流紀錄")
    if item.get("skipped") == "purpose_unconfirmed" and outcome != "rest":
        parts.append("目前證據不足以確認本期目的已達成")
    elif item["status"] in ("unfinished", "unknown", "partial"):
        parts.append("仍有未確認的結果")
    elif item["status"] == "idea" and "wait" not in item.get("categories", ()):
        parts.append("尚無可確認的行動")
    if item.get("change") in ("similar", "unchanged"):
        parts.append("與前稿相近，進展待確認")
    focus = {"reconsider": "想重新思考", "deepen": "想繼續深入", "verify": "想再驗證",
             "pause": "想先放一放", "change_direction": "想換個方向"}
    if item.get("reviewFocus") in focus:
        parts.append(focus[item["reviewFocus"]])
    return "，".join(parts) + "。" if parts else ""


def display_decision(job, step):
    # Only the decoded view changes. Raw fields remain available as attributed writing.
    pick = step["result"]
    if step["state"] != "done" or not pick.get("choice"):
        return
    notes = {k: pick[k] for k in ("reason", "reflection", "question") if pick.get(k)}
    if notes:
        job["authoredNotes"] = dict(source="model", verified=False, **notes)
    item = job["experience"]
    pick.update(reason="自主選擇", question="")
    if "reflection" in pick:
        pick["reflection"] = item.get("reflection", "")


def companion_result(item, reason):
    item["companion"] = reason
    if item["status"] == "idea":
        item["status"] = "cue_queued" if reason == "queued" else "suppressed"


def _receipt_evidence(pick, writing, papers, outcome, revision):
    if outcome != "saved" or revision:
        return evidence(pick, writing, papers, outcome)
    # Older or incomplete rows may lack an attributable save receipt. Keep
    # verified non-manuscript actions, including independent experiment output.
    item = evidence(pick, writing, papers, "activity")
    item["status"] = "unknown"
    item["categories"] = categories(item, pick, None)
    return item


def detail(steps, outcome):
    choose, read, write, save = steps
    papers = [dict(step=1, source=p["ref"], label=p.get("label"))
              for p in read["result"].get("items", ())] if read["state"] == "done" else []
    revision = save["state"] == "done" and save["result"].get("revision") == choose["job"]
    result = _receipt_evidence(choose["result"], write["result"], papers, outcome, revision)
    if not outcome:
        result["status"] = "unfinished"
    else:
        result["reflection"] = reflection(result, outcome)
    requests = [r for s in steps for r in s["result"].get("reasoning", {}).get("requests", ())
                if isinstance(r.get("eval_ns"), int) and r["eval_ns"] > 0 and type(r.get("output_tokens")) is int]
    if requests:
        result["evalPerSecond"] = round(sum(r["output_tokens"] for r in requests)*1e9 /
                                        sum(r["eval_ns"] for r in requests), 2)
    return result


def timeline(db, actor, cutoff="", *, limit=120, since=0):
    """No transcripts, request payloads, raw errors, model or billing details."""
    rows = db.execute("""
        SELECT j.id,j.updated,j.outcome,c.result,c.error,w.error,r.error,
            json_extract(w.result,'$.reasoning.tools'),json_extract(w.result,'$.comparison'),
            json_extract(w.result,'$.citations'),CASE WHEN w.state='done' THEN json_extract(w.result,'$.intent') END,
            CASE WHEN f.state='done' AND json_extract(f.result,'$.revision')=j.id THEN j.id END,
            json_extract(c.result,'$.topicId'),
            (SELECT reason FROM events WHERE job=j.id AND kind='companion' LIMIT 1),
            (SELECT json_group_array(json_extract(value,'$.ref')) FROM json_each(r.result,'$.items')
              WHERE r.state='done')
        FROM jobs j JOIN steps c ON c.job=j.id AND c.seq=0
        JOIN steps r ON r.job=j.id AND r.seq=1 AND r.actor=c.actor
        JOIN steps w ON w.job=j.id AND w.seq=2 AND w.actor=c.actor
        JOIN steps f ON f.job=j.id AND f.seq=3 AND f.actor=c.actor
        WHERE j.mode='explore' AND j.state='completed' AND c.actor=? AND j.actors=json_array(c.actor)
          AND (?='' OR date(j.updated/1000,'unixepoch','localtime')<=?)
          AND j.updated>=?
        ORDER BY j.updated DESC,j.rowid DESC LIMIT ?""", (actor, cutoff, cutoff, since, limit))
    for key, at, outcome, raw, ce, we, re_, tools, comparison, citations, intent, revision, topic, companion, refs in rows:
        pick = decode(raw or "{}")
        writing = dict(reasoning=dict(tools=decode(tools or "[]", list)), comparison=decode(comparison or "{}"),
                       intent=decode(intent or "{}"))
        item = _receipt_evidence(pick, writing, [dict(step=1, source=ref) for ref in decode(refs, list)],
                                 outcome, revision)
        item.update(job=key, at=at, outcome=outcome, topicId=topic, revision=revision,
                    saved=bool(revision and outcome == "saved"), toolEvents=len(item["actions"]))
        if revision and outcome == "saved":
            item["work"] = dict(step=2, kind="creative" if pick.get("purpose") == "create" else "authored",
                                citations=decode(citations or "[]", list))
        if companion:
            companion_result(item, companion)
        if ce or we or re_:
            item["error"] = ce or we or re_
        item["reflection"] = reflection(item, outcome)
        yield item


def review(db, actor, cutoff=""):
    periods = list(timeline(db, actor, cutoff))
    if not periods:
        return {}
    recent = [dict(item, actions=item["actions"][-5:], sources=item["sources"][:2]) for item in periods[:5]]
    interests = []
    for item in periods:
        if item["topicId"] and (not interests or item["topicId"] != interests[-1]["topicId"]):
            interests.append({k:item[k] for k in ("job", "topicId", "purpose", "at")})
            if len(interests) == 4:
                break
    # Keep knowledge attributable even when reading ended without a manuscript.
    knowledge = []
    # Prefer a cited record per source, then fill the existing three slots
    # with distinct retrieved papers. Never treat list position as a citation.
    jobs = [p["job"] for p in periods if p["sources"]]
    if jobs:
        rows = db.execute("""
            WITH papers AS (
                SELECT r.job, j.key AS recency, p.key AS ordinal, p.value AS paper,
                       json_extract(p.value,'$.ref') AS ref,
                       EXISTS(SELECT 1 FROM json_each(w.result,'$.citations') c
                              WHERE w.state='done' AND c.value=json_extract(p.value,'$.label')) AS cited
                FROM json_each(?) j JOIN steps r ON r.job=j.value AND r.seq=1
                JOIN steps w ON w.job=r.job AND w.seq=2 AND w.actor=r.actor
                JOIN json_each(r.result,'$.items') p
                WHERE r.actor=? AND r.phase='read' AND r.state='done' AND w.phase='write'
            ), ranked AS (
                SELECT *, row_number() OVER (PARTITION BY ref ORDER BY cited DESC,recency,ordinal) AS pos
                FROM papers WHERE ref IS NOT NULL AND ref!=''
            )
            SELECT job,paper,cited FROM ranked WHERE pos=1 ORDER BY cited DESC,recency,ordinal LIMIT 3
        """, (json.dumps(jobs), actor))
        for job, raw, cited in rows:
            paper = decode(raw)
            knowledge.append(dict(job=job, step=1, source=paper["ref"], cited=bool(cited),
                                  title=paper.get("title", "")[:160], level=paper.get("level", "metadata"),
                                  abstractExcerpt=(paper.get("abstract") or "")[:240]))
    # Aggregate beyond the prompt window without copying private texts. Each group
    # has a concrete journal anchor, even for older topics outside rotation.
    months = db.execute("""
        WITH activity AS (
            SELECT strftime('%Y-%m', j.updated/1000, 'unixepoch', 'localtime') AS month,
                   j.id, j.outcome, j.updated, j.rowid AS ordinal,
                   (j.outcome='rest' OR (j.outcome='activity' AND
                    coalesce(json_extract(c.result,'$.purpose')='rest',0))) AS rest
            FROM jobs j JOIN steps c ON c.job=j.id AND c.seq=0
            WHERE j.mode='explore' AND j.state='completed' AND c.actor=? AND j.actors=json_array(c.actor)
              AND (?='' OR date(j.updated/1000,'unixepoch','localtime')<=?)
        ), ranked AS (
            SELECT *,row_number() OVER (PARTITION BY month ORDER BY updated DESC,ordinal DESC) AS position
            FROM activity
        )
        SELECT month,count(*),sum(outcome='saved'),sum(rest),sum(outcome='activity' AND NOT rest),
               max(CASE WHEN position=1 THEN id END) FROM ranked GROUP BY month ORDER BY month DESC LIMIT 12
        """, (actor, cutoff, cutoff))
    archive = [dict(month=m, periods=count, revisions=saved, rest=rest, nonDraft=activity, lastJob=job)
               for m, count, saved, rest, activity, job in months]
    return dict(months=archive, knowledge=knowledge, periods=len(periods), since=periods[-1]["at"], outcomes=dict(Counter(p["outcome"] for p in periods)),
                latest=recent, interests=interests,
                unresolved=[dict(job=p["job"], status=p["status"], reason=p.get("error") or p.get("skipped")
                                 or next((a["reason"] for a in p["actions"] if not a["ok"]), None))
                            for p in periods if p["status"] in ("unfinished", "partial", "unknown")][:4],
                reflections=[dict(job=p["job"], thought=p["reflection"]) for p in periods if p.get("reflection")][:4])


def comparison(db, actor, config, now):
    """Compare local calendar windows through the same wall-clock time."""
    end = life_time.local(config, now)
    midnight = end.replace(hour=0, minute=0, second=0, microsecond=0)

    def window(start, stop):
        return dict(start=int(start.timestamp()*1000), through=int(stop.timestamp()*1000),
                    partialDay=True, periods=0, counts={}, latest={})

    today = window(midnight, end)
    yesterday = window(midnight - timedelta(days=1), end - timedelta(days=1))
    week = window(midnight - timedelta(days=6), end)
    prior = window(midnight - timedelta(days=13), end - timedelta(days=7))
    for item in timeline(db, actor, limit=-1, since=prior["start"]):
        for bucket in (today, yesterday, week, prior):
            if bucket["start"] <= item["at"] <= bucket["through"]:
                bucket["periods"] += 1
                for key in item["categories"]:
                    bucket["counts"][key] = bucket["counts"].get(key, 0) + 1
                    bucket["latest"].setdefault(key, item["job"])
    return dict(zone=config["zone"], today=today, yesterday=yesterday, week=week, priorWeek=prior)


def snapshot(j, state):
    # lastVisit contains the private decision used by the scheduler's loop check.
    state.pop("lastVisit", None)
    state["comparison"] = comparison(j.db, state["actor"], state["config"], state["now"])
    history = {row["id"]:row for row in state["history"]}
    for kind, condition in (("lastActivity", ""), ("lastSaved", "AND j.outcome='saved' AND f.state='done' "
                             "AND json_extract(f.result,'$.revision')=j.id")):
        row = j.db.execute(f"""SELECT j.id, j.updated FROM jobs j JOIN steps f ON f.job=j.id AND f.seq=3
            WHERE j.mode='explore' AND j.state='completed' AND f.actor=? AND j.actors=json_array(f.actor)
            {condition} ORDER BY j.updated DESC,j.rowid DESC LIMIT 1""", (state["actor"],)).fetchone()
        state[kind] = dict(row) if row else None
    questions = {key: question.strip() for key, question in j.db.execute("""
        SELECT job,coalesce(json_extract(result,'$.question'),'') FROM steps
        WHERE seq=0 AND actor=? AND job IN (SELECT value FROM json_each(?))""",
        (state["actor"], json.dumps(list(history))))}
    newer = {}
    for period in timeline(j.db, state["actor"]):
        if period["job"] in history:
            if topic := period["topicId"]:
                if topic in newer:
                    later = newer[topic]
                    question = questions.get(later["job"], "")
                    later.update(previousJob=period["job"], questionChange="empty" if not question else
                                 "same" if question == questions.get(period["job"]) else "different")
                newer[topic] = period
            history[period["job"]].update(experience=period, reason=period["reflection"])
    state["sharedLife"] = life_social.correspondence(j.db, state["actor"])
    return state
