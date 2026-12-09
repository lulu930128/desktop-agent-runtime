# Google Calendar 整合進度

## 成果接受與本機提交

使用者以「完美，我們commit吧」接受目前成果並授權將整套日曆整合、月曆、相依程式、測試及文件合為一筆本機提交，不推送。沿用已部署的 `5bb60ac3726d80ec` 與簽署 bundle `92527fae…`。本次只補提交紀錄，沿用既有測試結果及未驗範圍，詳見 [Acceptance](Acceptance.md)。下方本機前像與差異反映收尾前的月曆工作。

## 月曆與當日詳情 · 2026-12-09

正式已採用精簡版 `5bb60ac3726d80ec`，簽署 fingerprint `92527fae…`。本輪基準為 main `b36d57c6cdd052bc8014e05c1cc4541eb7f83c05` 加 59 筆原差異（包含核准參考 HTML）。參考檔及固定上游來源保持原樣。前像、可獨立比對的 changes.diff、逐檔 SHA-256 和增刪數 changes.json 均在本機 `local_state/month-ui-20261209/`。

| 工作 | 狀態與依據 |
|---|---|
| UI-1 月曆、清單與詳情 | 首版採用後依本人回饋收合備註、來源與次要狀態。保留操作、逾期、同步及未知警告。跨日、折疊、日期順序、選取、穩定焦點與展開狀態已驗。 |
| UI-2 整窗與分頁 | 同一 Core owner。跨國際換日線的全天查詢經紅綠修正。Node 28/28、Schedule Core/API 26/26、面板 DOM 26/26。 |
| UI-3 採用 | 最終簽署完整 Qt 29 項通過，含側欄與四種寬度。正式 ready / verified，憑證及共享 TTS 保留。真實 35 格、6 筆與同步已讀回。最終有事件詳情因 UIA 觀察不完整列 Unverified。 |
| 後續 | M7 真實跨端互改、外部變更自動接收、正式移轉仍待驗。 |

變更集中在 frontend 月曆模組、CalendarPanel、兩份 overlay、owner CSS、建置來源清單與 Launcher pin。Core 只修 ScheduleStore 全天範圍。測試涵蓋日期與分頁、簽署 shell、既有 Today 結構、lineage、面板及 ScheduleStore。命令、採用前後身分、截圖與最小回退見 [Acceptance](Acceptance.md)。月曆驗收結束時尚未提交或推送，後續授權見上方紀錄。

## 歷史狀態 · 月曆 UI 之前的 M7／A5

本人 OAuth 與首次真實讀取先在原版成功，之後才修補連線診斷。初次 403 子因未知。正常 CLI 已採用 revision `1b188c61e899d600`、簽署 pin `196eb510…`，獨立讀回 ready / verified。Core schema 5 保留憑證，21:52:11 自動同步，正式時間表、CLI 與 Core 一致。跨端真實寫入、外部變更自動接收及正式移轉均未驗。詳見[換版收據](Acceptance.md)。

本次只改既有授權錯誤分類、狀態與視圖版本、Qt／CLI 顯示、必要測試與簽署 pin。隔離 27 項及 Qt DOM 18/18 通過。另更新本檔、Acceptance、UnifiedCalendarPlan 和產品整合文件。以下 SHA-256 取代下方歷史清單中的同名項目。

```text
6b0d8e3bc3d41166a4dd90399bccdcbf00276c1209938ee93335de4a8f455f81  kuro_core/calendar_google.py
86f3d84ed1225c43451e9c872a8a50e06826dc4f5a665ec94649bf6d4303bce9  kuro_core/calendar_service.py
fa81b1fe31b79be5797dac8dcdcb237e14984c6ff770a2d4d16d5eb67e085c34  kuro_core/schedule_api.py
4de8e9d5bf5b1499219ba495be40d4880a125d8bf4134f860d02fa2d2a644016  kuro_launcher/qt_control.py
f02dd7bda3091790fcc97c2ab3b0f0cec826662666774ad45df898b01da914c7  kuro_launcher/qt_web_release.py
36299b50ae3814b6f72f7dc2a9829aa4d3157516f81d6aaacd9050eb8df0ed70  devtools/original-git-web-host-20261010/frontend/src/calendar-panel.ts
bbe424251cec89e2258a8bd33e2ab83f2ab4bc422adcddefe9566dfe0f9ad6e8  tests/calendar_fixture.py
eab8de939486f2f944bcc994c36aa10f2e6d646d8f61b7c94883d26cdc0ab245  tests/test_calendar_core.py
452e3e4f2cf22ad78f3c7b634c17503ad8ce1511b3f6ee5e9a17cedce4606ff0  tests/calendar_panel_smoke.py
```

## 首次實際同步 · 2026-12-09

使用者自行再連線後，原 Qt 86820 時間表明示「已同步 · 上次成功 2026/12/9 21:46:44」。CLI synced、stale=false、syncing=false、agenda coverage=complete。Core SQLite mode=ro 僅投影狀態與計數，lastSync=2026-12-09T13:46:44.075280Z、coverage 原值 2026-12-07..2027-01-10 與 12-09..12-10、主要日曆 owner、週期 5 分鐘。憑證檔存在，快取 361 筆，操作與移轉各 0。未讀出私人內容。無須再次登入。成功不解釋先前 403。

## 首次連線診斷 · 2026-12-09

換版前先保存舊行程中的失敗證據。revision `c8c399a60067332b`，Qt 86820、Core 132616。CLI 顯示 unconnected、clientConfigured=true、clientSource=mail_desktop_client，Calendar 憑證檔不存在。舊 CLI 未投影 authorization。已配對的 Qt 時間表透過正式 Core 視圖顯示「尚未連線」及「Google 拒絕此操作」。依當版 panel 與 Core 唯一對應，authorization 為 google_forbidden，即上游 HTTP 403。這是由正式畫面反查的欄位，未直接擷取 JSON。無憑證查 Core 的 401 是本機保護，與該 403 無關。

舊 callback 只保存通用錯碼，token exchange 和 calendarList 共用分類。calendarList 成功後才存憑證，檔案不存在無法區分階段。無從還原本次 provider 子原因，Cloud 啟用狀態未確認。未擷取記憶體、重送授權碼或操作 Cloud 設定。後續只修診斷，沿用原 client 與 scopes。

## 歷史基準 · 共用日曆 M0–M6

2026-12-09 已依授權實作並換版。詳見 [執行計畫](UnifiedCalendarPlan.md) 與 [分層驗收、命令、回退及回家步驟](Acceptance.md)。下方第一階段記錄保留歷史狀態。

- M0 保留 main b36d57c 與 52 筆原差異。工作樹目前展開 58 筆。未提交、推送或發布。
- M1–M2 共用 Core 目的地及 journal。原生核准綁定實際目標。可續送草稿、查收據及在離線時撤回未套用操作。待派送、暫拒、可能已送與已套用分開。Google 僅由原 adapter 寫入。
- M3 視窗需求交現有兩個 worker 處理本機展開與 Google 同步。保留 renderer 直接 materialize 禁令。正式 Qt 有序 request ID 按 session 保存已處理序號，避免背景輪詢耗盡原重播紀錄。保留非序號請求的防重。面板可保留編輯與分頁。
- M4 讀取有版本、時效、涵蓋與省略量的 Core agenda。只送入當輪共用 composer。已用實際模型 HTTP request 核對。禁網不要求刷新。
- M5 schema 5 由原 initializer 升級。預覽、選定摘要、來源 revision、穩定遠端 ID、例外步驟與 active 對應均可讀回。以實例身分保留本機提醒及完成狀態。回退不覆寫雲端。已在隔離環境模擬手機改規則後新增場次、同日兩場、410、重啟、衝突、部分失敗及移轉前後通知。無限規則若有可證明的時長或結束落空差異，保留本機並指出日期。
- M6 簽署 pin a7952fbb…，CLI 正常重啟一次，21:22:31 再讀 ready / verified，revision c8c399a60067332b，Core schema 5。共享 TTS 34284 未變。未登入，沒有操作真實行程。21、121、2 三組測試均通過，組別重疊。Qt DOM 17/17。兩次因測試攔截舊等待點中止的合併執行不算通過。兩個 getMemories 失敗在 HEAD 重現，保留原狀。
- 當時 M7／A5 尚未開始。後續已完成同意與首次讀取，真實跨端寫入及外部變更自動接收仍待驗。正式本機資料移轉待選擇。未驗真實 Gmail 訂位。

### 本階段差異

以 M0 檔案內容比對，另列本次新增的三個程式／測試檔。含繼續修改的第一階段未追蹤檔。舊工作樹其他差異保留。本目錄更新 UnifiedCalendarPlan.md、Progress.md、Acceptance.md。後續只校正文件，另更新[產品決策](../../product/GoogleCalendarIntegration.md)的正式採用狀態與[持久化契約](../../architecture/CorePersistence.md)的 schema 5、備份和回退邊界。此次文件校正未修改程式、測試、建置產物或執行環境。下列為診斷修補前 M6 的程式、設定、overlay 及測試 SHA256，可用 Get-FileHash 獨立核對。

~~~text
369cb12ef566318df1c030b973269dfaae346c6a6013212bbdbc829f760874a4  Open-LLM-VTuber/local_mcp/schedule_tools_server.py
8833ca5b61dd8e5bdb1e5feb1a4f4a4fc78ec1d4a78f31617177dab070817dde  Open-LLM-VTuber/src/open_llm_vtuber/agent/agents/basic_memory_agent.py
054407f5adae197e39973085a93f7fafdc23cfb00b65360ffe98739f031eb641  Open-LLM-VTuber/src/open_llm_vtuber/mcpp/schedule_transport.py
febf4ac6936d5d923c70d02c0954b73af638ca30e300957bad335b05105afd00  Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_executor.py
9c58f1089ff1b24fb5a7a4ea2554095c57388816dca95febab7dcf28e56728f4  Open-LLM-VTuber/src/open_llm_vtuber/mcpp/turn_scope.py
539b1f9839981229e134b60f5d26837881ab9428d2c7315848532ebb19a6d736  Open-LLM-VTuber/tests/test_turn_constraints.py
73da9d88cd0f2baa0fccd650eb6e5285f66936cd458c7bf7c76cb4a1f0a59ddd  Open-LLM-VTuber/tool_catalog.json
97988ff6067e14c794c413974a7505fe438f7b5a5cf3b346ce97845fad6c01bd  Open-LLM-VTuber/tool_policy.json
07ee7549151d2a5382274cac49f5209e555d557eb7481f819357cc37fa74dd6d  devtools/original-git-web-host-20261010/frontend/src/calendar-panel.ts
3c28e98d042f760a7bb0ccd8edd460c90ae9eab79f93867904e9bd91c5579614  devtools/original-git-web-host-20261010/frontend/work-panel-calendar.patch
aec912c9bf01944b1c64ce179e8c8ef24bad4e9157df4b6676767c9c5840a41c  kuro_core/calendar_google.py
92714f73bf63e6b97c975ae244cfe84d64f6425d7876f3d9812e6456b26218b2  kuro_core/calendar_service.py
cf0776607a09cea65a998b06e1ec11c3418f891bb99349882a59a6b66d79ce37  kuro_core/calendar_store.py
2f4e1c3c6ea23acdc355f7b80c5d2765dd6278ba182c9f03b4412d9625a065ab  kuro_core/calendar_transfer.py
c109cf0fffeb569b71e25a0e79697d8169c0ea61d44b1b0cffce04d59dc275a4  kuro_core/core_app.py
c9cdcdeec8e3f2db24c2ba83653bbcbb4367ed9d24e046bd0f6ddbd823926652  kuro_core/schedule_api.py
c783e321194d0591e565ea3c0c81509bfcfe1f84d09c15869896bd70663d35f9  kuro_core/schedule_notifications.py
38479e694f4a584ff07a1dbd722d3630759b9c09e95d4a40e8ea7752b5f648f9  kuro_core/schedule_store.py
0f2c778ca4a9029d28e496fe561dbb828c477834cf7d478e37e5eb0a63702b5b  kuro_core/storage.py
badc44c0a289525786a9345c042f22385aeaa51ee110156c033801ee54db9de4  kuro_launcher/core_runtime.py
870d7b01cb0ca4dae4b881476515b2c232e20388f3a8b8e753a6729cff7abbb0  kuro_launcher/qt_control.py
8c00540ea1784cce977b5a039e18565d26a5090a2204dd4a0d0a6493638ad693  kuro_launcher/qt_web_adapter.py
4b34bf57989f7134fedadbf32c3a80bd7ea484edff1acac84772975f50089793  kuro_launcher/qt_web_protocol.py
ebf275c5ebd2b9c62eaf9dba847a80dd753a71a5c8c553d9e81f16cf23bcb59f  kuro_launcher/qt_web_release.py
fa01a39252156c5b42b1676e3a8c0c2c64f00732ab354c012b40d32c111ba98e  kuro_launcher/tool_policy_settings.py
2c556f9170fe324b48f1a3bc0e874ced386b218c948bf02e7c049f8a13f93734  tests/calendar_fixture.py
1edaef60e6b6169d15829639591e83e7137336fc25724710811e2544b2cef459  tests/calendar_panel_smoke.py
9eb541eb34e7c011b4a5b2b667e2adeca05b34be32b50b864368bfe2e73578ca  tests/test_calendar_core.py
bb83fc55dd167586abd44d759fa693aba65cfd4b6033c32aab3ec0601ec4f24c  tests/test_calendar_tools.py
40dec9701b773f74a867a932e4292de5e1e34c910b50ccb21bef1d8e62267267  tests/test_kuro_core_api_host.py
e2b39fdc1fe2cf618e601934ef9acaff25a4974f479a1859bf96005ba8eed8c4  tests/test_kuro_core_store.py
1261f14e47507d8b14525e544f8237c9f643e12921457f89d0a650f25aa84122  tests/test_qt_web_candidate.py
e0ef139675c3c29b0bdc690312de5322593dbeaa75747e02df61300051ec5a0c  tests/test_schedule_api.py
b775cf2fb8d3d4bac876024a192aba8ec05165e359416e13d2260b9394c89955  tests/test_schedule_core.py
79de0b1ab499b716a79b5b8faede871a15f165349bb158cab4fa37abe81cce73  tests/test_schedule_runtime.py
d2a9e6c7670e2795854ec610ddd2eaa459935f82ecfe12c587609844f88556a1  tests/test_unified_calendar.py
~~~

## 第一階段歷史紀錄

基準 main b36d57c。依產品文件 A1–A5 執行。開工時工作樹乾淨。首次登入與真實資料操作暫緩。

## 已執行

1. 先更新產品計畫。讀過 CorePersistence 與 ResearchBoundary，沿用 Core 的 DB lease、migration、Schedule API 和通知交付。
2. 接上獨立 PKCE、DPAPI、Google HTTP、投影和原操作回執。修正 403 分類、顏色參數、主辦人與來賓能力、原生系列規則、寫入後投影失敗及重啟續行。唯讀查收據只讀回。背景恢復按既有同步週期執行。
3. Launcher 傳目前 session 至 LLM，再由指定 stdio child 取用。修正參數順序並通過 py_compile。停用時剔除舊值，暫時離線仍保留同 session。工具以實際預設參數計算防重身分。Qt 以對話身分、操作 ID 和完整請求摘要結算未知寫入。
4. 初次測試遇到過時的測試 controller、選配整合假設及 2048 字狀態摘要。改用明確隔離設定，驗證 final_tool_results 供模型讀回再修改。Qt DOM 驗證失敗留稿、重新送出換 ID、跨年全天結束日。
5. 保留原版六個 renderer 來源，建置時套用 overlay。已完成 TypeScript、Vite 和簽章核對。最終採用與測試見 [Acceptance](Acceptance.md)。

## 正式採用

原 Qt 36672 的 revision 為 0a517bf2a357d37d。兩次正常換版後，Qt 39040 使用 c0dc3784a2939d49，正式清單有六項 Schedule 工具。中央語音 PID 34284 保持，視窗仍可見，桌寵 ready。Core 有可沿用的 Desktop client，但 Google Cloud 端 API 啟用、同意與帳戶權限仍待本人確認。沒有發起登入。

最終 189 項回歸全過，無跳過。另驗 Qt DOM 9/9、簽署產物、來源與執行版本。schema 4 備份、回退步驟、未直接讀取正式 DB 的限制及回家後操作見 [Acceptance](Acceptance.md)。本輪無真實 OAuth、無真實 Google 行程讀寫、無 commit／push。「這次及以後」拆系列延後。

## 後續共用日曆計畫（2026-12-09）

使用者要求再製作一份計畫，已完成 [UnifiedCalendarPlan](UnifiedCalendarPlan.md)。規格涵蓋 Core 統一新增目的地、背景更新傳遞、每輪暫態行程 context、離線操作恢復，以及本機舊行程的一次性移轉與回退。

本次僅新增計畫並更新文件索引；沒有啟動新 Codex 工程 turn、修改程式、重啟 runtime、執行 OAuth、搬動真實行程或 commit／push。第一階段 189 項與 Qt DOM 9/9 是既有驗收證據，不代表新計畫的功能已通過。接續實作與 M7／A5 真實多端驗收依該計畫追蹤。

## 相對基準的檔案

包含未追蹤檔案。簽署產物另見驗收紀錄。

- `Open-LLM-VTuber/local_mcp/mail_tools_server.py`
- `Open-LLM-VTuber/local_mcp/schedule_tools_server.py`
- `Open-LLM-VTuber/src/open_llm_vtuber/mcpp/mcp_client.py`
- `Open-LLM-VTuber/src/open_llm_vtuber/mcpp/server_registry.py`
- `Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_executor.py`
- `Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_result.py`
- `Open-LLM-VTuber/src/open_llm_vtuber/mcpp/turn_scope.py`
- `Open-LLM-VTuber/src/open_llm_vtuber/service_context.py`
- `Open-LLM-VTuber/tests/test_turn_constraints.py`
- `Open-LLM-VTuber/tool_catalog.json`
- `Open-LLM-VTuber/tool_policy.json`
- `devtools/original-git-web-host-20261010/build_owner_bundle.py`
- `devtools/original-git-web-host-20261010/frontend/check-owner.cjs`
- `devtools/original-git-web-host-20261010/frontend/src/calendar-panel.ts`
- `devtools/original-git-web-host-20261010/frontend/src/owner-bridge.ts`
- `devtools/original-git-web-host-20261010/frontend/work-panel-calendar.patch`
- `devtools/original-git-web-host-20261010/frontend/work-panel-history.cjs`
- `docs/agent-runs/kuro-google-calendar-20261209/Acceptance.md`
- `docs/agent-runs/kuro-google-calendar-20261209/Progress.md`
- `docs/agent-runs/kuro-google-calendar-20261209/UnifiedCalendarPlan.md`
- `docs/architecture/CorePersistence.md`
- `docs/product/GoogleCalendarIntegration.md`
- `kuro_core/calendar_google.py`
- `kuro_core/calendar_service.py`
- `kuro_core/calendar_store.py`
- `kuro_core/schedule_api.py`
- `kuro_core/schedule_notifications.py`
- `kuro_core/schedule_store.py`
- `kuro_core/storage.py`
- `kuro_dpapi.py`
- `kuro_launcher/core_runtime.py`
- `kuro_launcher/qt_control.py`
- `kuro_launcher/qt_controller.py`
- `kuro_launcher/qt_web_adapter.py`
- `kuro_launcher/qt_web_host.py`
- `kuro_launcher/qt_web_protocol.py`
- `kuro_launcher/qt_web_release.py`
- `kuro_launcher/runtime_conf.py`
- `kuro_launcher/runtime_lifecycle.py`
- `kuro_launcher/services.py`
- `kuro_launcher/tool_policy_settings.py`
- `tests/calendar_fixture.py`
- `tests/calendar_panel_smoke.py`
- `tests/test_calendar_core.py`
- `tests/test_calendar_tools.py`
- `tests/test_desktop_cli.py`
- `tests/test_kuro_core_api_host.py`
- `tests/test_kuro_core_store.py`
- `tests/test_schedule_api.py`
- `tests/test_schedule_core.py`
- `tests/test_schedule_runtime.py`
- `tests/test_web_notification_commands.py`

## 共用日曆 M0

已核對計畫 SHA256 b28d7073bb47ff77a7e797c74b513875cd342f6a27ca2aedae77c91c7f3f8c84、main b36d57c 與 52 筆既有差異。正式 CLI ready，revision c0dc3784a2939d49，Qt 39040、Core 132172，未連線。原 189 項只作基準。

- kuro_core/calendar_service.py e34ca238c8bd8db4
- kuro_core/schedule_store.py bd0cca2c3faf30ff
- kuro_launcher/qt_web_release.py bff2e27bfbc47aa2
- Open-LLM-VTuber/src/open_llm_vtuber/agent/agents/basic_memory_agent.py 66b164d02ba52031
