"""Opt-in live Hub reads and Mail handoff into a disposable signed Qt window."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import threading
from time import monotonic
from types import SimpleNamespace


@contextmanager
def inputs(cfg, out, report):
    from kuro_core.api_server import CoreApiServer
    from kuro_core.assistant_settings import AssistantSettings
    from kuro_core.hub_integration import PATHS
    from kuro_core.integrations import IntegrationRegistry
    from kuro_core.omi_integration import OmiIntegration
    from kuro_core.today_capability import TodayCapability
    from kuro_launcher.core_runtime import CoreRuntime
    from kuro_launcher.qt_controller import QtLauncherController

    reg = IntegrationRegistry(mail_enabled=cfg.core_mail_enabled, mail_status_path=cfg.core_mail_status_path,
        mail_ttl_seconds=cfg.core_mail_ttl_seconds, mail_max_bytes=cfg.core_mail_max_bytes, hubs=cfg.core_hubs)
    stop = threading.Event()
    def read(source):
        for _ in PATHS:
            source.tick(stop)
    runtime = CoreRuntime(SimpleNamespace(), lambda _: None)
    api = CoreApiServer(port=0, token=runtime.token)
    runtime.cfg.core_port = api.port
    before = monotonic()
    try:
        with ThreadPoolExecutor() as pool:
            list(pool.map(read, reg.readonly_sources.values()))
        # No market observation or setting update. OMI's real reads use live_omi.py.
        reg.register_readonly("omi", OmiIntegration(AssistantSettings(out / "empty.sqlite3")))
        today = TodayCapability(reg, default_timezone=cfg.core_timezone, mail_work_path=cfg.core_mail_work_path,
                                mail_work_max_bytes=cfg.core_mail_work_max_bytes)
        today.register_routes(api)
        api.start()
        result = report["today"] = dict(hubSeconds=round(monotonic() - before, 3), deliveries=[])
        owner = SimpleNamespace(_core_request=runtime.request)
        def read_scrubbed():
            started = monotonic()
            data = QtLauncherController.read_today(owner)
            result["deliveries"].append(dict(seconds=round(monotonic() - started, 4),
                count=len(data["items"]), wireBytes=len(json.dumps(data, ensure_ascii=False).encode("utf8"))))
            # Preserve all counts, ordering and limitations. No titles, dates from
            # items, IDs, summaries or references reach the capture surface.
            names = {}
            for n, row in enumerate(data["items"], 1):
                key = names[row["workId"]] = f"work:{n}"
                row.update(title=f"學習範例 {n:02d}", summary="測試視窗的示範文字", workId=key, dedupKey=key,
                           evidenceRef=f"example:{n}", dueAt=None)
            for group in data["sections"]:
                group["itemIds"] = [names[k] for k in group["itemIds"]]
            return data
        yield read_scrubbed
    finally:
        stop.set()
        api.stop()
        reg.close()


async def verify(window, report):
    from kuro_launcher.qt_control import desktop_status
    result = report["today"]
    js, until = window.js, window.until
    await js("q('[data-mode=today]').click()")
    await until("q('.owner-source-strip') && q('.source-list .source-item')", "source-list")
    status = result["native"] = desktop_status(window.port)["today"]
    assert status["ok"]
    sources = status["sources"]
    jp = sources["japanese_study"]
    assert jp["returnedCount"] == jp["itemCount"] and jp["returnedCount"] > 18
    assert sources["omi"]["enabled"] is False
    await until("q('.owner-source-overview')?.querySelectorAll('article').length===4", "overview")
    await window.capture("today")
    window.frame.resize(760, 540)
    await until("innerWidth<=760 && q('.source-filters')", "small-today")
    await js("q('.source-filter[data-source-id=japanese_study]').click();"
             "q('.sources-block').scrollIntoView({block:'start'})")
    await window.capture("sources")
    assert await js("return q('.source-list').scrollWidth<=q('.source-list').clientWidth+1 && "
                    "q('.source-status-line').scrollWidth<=q('.source-status-line').clientWidth+1")
    seen = []
    while True:
        page = await js("""return JSON.stringify([...document.querySelectorAll('.source-item-title')].map(
            row=> Number(row.textContent.match(/[0-9]+/)[0])))""")
        seen.extend(json.loads(page))
        assert len(seen) <= jp["returnedCount"]
        if await js("return q('.owner-source-pages button:last-child').disabled"):
            break
        await js("q('.owner-source-pages button:last-child').click()")
    assert len(set(seen)) == len(seen) == jp["returnedCount"]
    result["unique"] = len(set(seen))
    if jp["staleItemCount"]:
        assert await js("return q('.source-list').textContent.includes('過期')")
    await window.capture("sources-end")
    prior = await js("return q('.owner-source-range').textContent")
    calls = len(result["deliveries"])
    window.port.refresh_data()
    for _ in range(150):
        window.qt.processEvents()
        if len(result["deliveries"]) > calls and not window.port.data_inflight:
            break
        await asyncio.sleep(.025)
    assert len(result["deliveries"]) > calls and not window.port.data_inflight
    assert await js("return q('.owner-source-range').textContent") == prior
    await js("q('.source-item').click()")
    await until("q('.detail-title')?.textContent.includes('學習範例')", "open-work")
    await window.capture("source-detail")
    await js("q('.detail-topline button').click()")
    for name in ("english_study", "mail", "omi"):
        source = sources[name]
        await js(f"""q('.source-filter[data-source-id={name}]').click();
            q('.sources-block').scrollIntoView({{block:'start'}})""")
        assert await js("return document.querySelectorAll('.source-item').length") == source["returnedCount"]
        if source["availability"] == "auth_required":
            assert await js("return q('.source-status-line').textContent.includes('需要授權') &&"
                            " q('.source-filter.is-active small').textContent==='—'")
        if name == "english_study" and source["freshness"] == "unknown":
            assert await js("return q('.source-status-copy').textContent.includes('觀察時間')")
        await window.capture("source-" + name)
    assert not window.evidence["errors"], window.evidence["errors"]
