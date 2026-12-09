# Kuro Google Calendar 驗收 · 2026-12-09

## 成果接受與本機提交

使用者回覆「完美，我們commit吧」，接受目前成果並授權本機 Git 提交。這是使用者回覆紀錄，未據此新增測試判定。正式版沿用 revision `5bb60ac3726d80ec`、簽署 bundle `92527fae…`。精簡詳情的正式 UIA 驗證仍為 Unverified，三端真實互改、自動接收外部變更與正式移轉仍待驗。未授權推送。

## 月曆與精簡詳情 · 2026-12-09

### E1 程式與簽署

Today 採用同一 SchedulePanel。原始 main.ts、schedule.ts 與 styles.css 仍由既有 lineage 核對。透過 history 與 calendar 兩份 patch 調整位置及呈現。月格與當日詳情共用同一批 view 資料，新增沿所選日預填。設定、提醒、草稿、收據及原生寫入確認仍走原 owner。沒有更換授權、建立第二條同步路徑或升級 schema。

使用者看過第一版後要求簡化。當日詳情與清單預設保留完整標題、時間及可用操作。備註、原始起訖、來源、時區、狀態及 Gmail 限制放入「更多資訊」，依 entry.id 保留展開及焦點。逾期、失敗、待確認、涵蓋不足仍有可見提示。移除 Gmail 事件只影響日曆。未修改雲端內容。

- 日期窗為週日至週六的完整 5 或 6 週，end 不含。無帳戶也要求 window／refresh，由既有 Core 推進本機展開。每頁 100 筆，直到 hasMore=false 且 total 相符。核對範圍、時區、generation、instance、version 與 offset。變動先從零重讀，持續變動明示不完整並交正常輪詢。讀完頁面仍需核對 Core coverage 和已連線日曆的狀態。
- 依實際時刻分日，跨午夜取結束前一毫秒，全天依日期與不含結束日顯示。例外原日期只作身分。跨週逐段畫帶，逐日分配兩列，其他筆數可點開。日期型期限與視窗前逾期待辦分開保留。
- 跨國際換日線的全天查詢曾實測漏件，原 UTC 重疊條件回傳空清單。ScheduleStore.view 現按全天民用日期選取，定時與逾期分支保留 UTC。回歸含 Kiritimati／Honolulu 雙向邊界。

在專案根目錄使用 `envs/kuro-llm310/python.exe`。下列 F 代表 `devtools/original-git-web-host-20261010/frontend`。Python unittest 的 PYTHONPATH 包含根目錄與 tests。

| 實跑命令 | 最終結果 |
|---|---|
| `node F/check-owner.cjs` | 通過，檢查正式 overlay |
| `node --test tests/calendar_month.test.cjs tests/qt_web_frontend.test.cjs` | 28/28，含 612 筆七頁、版本及 instance 切換、錯窗、游標、跨日與 pin |
| `python -B -m unittest test_schedule_core test_schedule_api` | 26/26，5.327 秒。精簡版沿用相同 Core |
| `python -B tests/calendar_panel_smoke.py`，Qt offscreen | 26/26，含未連線完整、初載、週五兩色帶與週一單筆、改名保焦、展開、草稿、逾期及未確認 |
| `python F/../build_owner_bundle.py --output <新收據>`，另加 `--verify` 再跑至另一份收據 | 兩者 STAGING_VERIFIED，正式四欄 pin、來源雜湊及 prepare_owner_presentation 驗簽相符 |
| `python -B tests/calendar_month_surface.py <fingerprint> <新輸出目錄>` | 完整簽署 Qt shell 29 項檢查通過，8.423 秒 |

最終 fingerprint 為 `92527faed0276cd59dd8a2aab397f267993e5c45dfee75be15cb56b96702446d`，manifest SHA-256 為 `5e73db96797286959c351f6f80488451612ab860da2fdc0934eae21241aa50f0`。迭代中曾因舊 pin 不符而紅，更新簽署產物後原檢查及新增來源核對均通過。未略過驗簽。

### E2 隔離完整 Qt

證據在專案本機 `local_state/month-ui-20261209/surface-4e97c5/`。見 dom.json、month-1366.png、month-1024.png、month-736.png、month-520.png、drawer.png、expanded.png。畫面使用合成行程。真 Qt WebEngine、簽署 shell、bridge、Core HTTP、SQLite，Google 與日期使用 fixture。隔離測試控制同步時點，刻意保留一月待同步，驗證不誤報空白。未對外寫入。

| 視窗寬 | 月曆容器寬 | 詳情 | view-root 橫向溢出 |
|---:|---:|---|---:|
| 1366 | 1104 | 右側 | 0 |
| 1024 | 883 | 右側 | 0 |
| 736 | 595 | 下方 | 0 |
| 520 | 395 | 下方 | 0 |

Today 側欄開啟後另驗 843 px 容器。十二月查 [2026-11-29, 2027-01-03)，offset 0、100 共 107 筆，密集日點「還有 99 筆」可看全部 101 筆。已驗清單、鍵盤順序、窄版定位、同日時間、Gmail 原文及長網址收合／展開、事件編輯與新增預填、設定、跨年切月及全天結束日。最初空位誤藏的色帶及測試工具同名函式衝突均已修正。完整 shell 以正常 Qt 執行，未使用遭拒的 Chromium override。

### 正式採用

- 起點 `1b188c61e899d600`，boot `17a4be6a7d91409890f1679fa0455ae8`，Qt 137240、Core 146636。22:47:18 已同步，當時只要求七日視窗。
- 首版月曆 `9c375a7d843813fa`，boot `d918336863bf474bbafe2f4a4a874d8f`，Qt 147852、Core 139352。23:01:21 已同步，35 格、6 筆、9 天有安排，選取後詳情標題比對相符。使用者在此版提出精簡要求。
- 兩次均用 `kuro.cmd restart --expected-boot <前一 boot> --timeout 300 --json`，再獨立 `kuro.cmd status --json`。以下為最終精簡版讀回。

### E4 正式讀回與限制

最終精簡版 revision `5bb60ac3726d80ec`，boot `c7d2e3c5e93c4899bccfafa2ee7bf86c`，Qt 139412、LLM 3116、Core 144372（23569）、Pet 137844。Core instance `bb4daeb37c254981b022bfabe9ad8673`，schema 5。兩次 restart 均結束碼 0。最後獨立 status 為 ready / verified，五項檢查全真、restartRequired=false。共享 TTS 18890 仍為 34284。

- **正式月格及同步已驗。** credentialPresent=true、role=owner、synced、stale=false、syncing=false。採樣 lastSync 為台北 2026-12-09 23:06:46.605823。Core coverage 含 [2026-11-29, 2027-01-03)。此 PID 的 Qt 可及性樹曾讀到 35 格、6 筆、9 天有安排、0 格待確認，畫面範圍 11/29 至 1/2。這批真資料不足一頁。多頁及跨年切換證據採上述隔離測試。
- **精簡詳情正式畫面 Unverified。** 第一次月曆版曾選到真事件，當時尚未精簡。最終版後續 UIA 仍能讀取 Today 標題及優先處理區，有時無法列出月曆子樹。0 格是該次工具觀察值。Windows 對全桌面 FromPoint 回覆「アクセスが拒否されました」。一次原生視窗截圖在本機辨識出行事曆、已同步、當日詳情與「沒有安排」，當時未顯示有事件的詳情。私人截圖已刪除。觀察差異原因未定位，沒有證據判定程式故障。依指示停止 UI 自動化。精簡時間、預設收合與展開全文以最終簽署 Qt 的 E2 證據為準。
- **既有邊界。** 本輪未新增、修改、取消真實行程，未移轉、重新授權或變更 Cloud。未驗三端真實互改、背景接收外部變更或正式移轉。上述驗收當時尚未提交、推送或發布。

### 本輪證據與最小回退

本機 `local_state/month-ui-20261209/` 下的 final-runtime.json 為 CLI 白名單投影，final-grid-first.json 依首次成功讀回逐欄轉錄，final-grid.json 是後續子樹缺失的樣本，live-native.json 僅存辨識布林。live-detail.json 屬精簡前。合成截圖及 DOM 以 surface-4e97c5 為準。before/ 保存本輪前像，first-month/ 保存精簡前相關檔案。changes.diff 與 changes.json 比對本輪前像，獨立於更早未提交差異。

若只退精簡呈現，先比對雜湊及後續改動，按 first-month/ 還原該批有差異的前端、測試與配套 pin `1e1d5dce…`。若退整輪，依 changes.json 逐檔合併 before/，僅移出本輪新增且仍相符的檔案，配套 pin `196eb510…`。先保留當下工作，避免覆蓋並行編輯。核對舊簽署產物與 source lineage，使用前述正常 CLI 搭配當下 boot 重啟，再查 ready、revision、Calendar 與共享 TTS。兩種回退都保留 schema 5、正式 DB、OAuth 憑證與既有工作樹，不需撤銷 Google 操作。未實際演練回退。

---

以下是月曆 UI 之前的歷史驗收。

## M7／A5 部分通過 · 2026-12-09

**本人 OAuth 與首次真實讀取已驗。** 使用者第二次同意後，原版 `c8c399a60067332b` 同一 boot 的正式時間表顯示已同步，上次成功為台北 21:46:44。CLI 為 synced、stale=false、syncing=false、agenda coverage=complete。Core 唯讀狀態確認主要日曆、owner、憑證檔存在與快取 361 筆。快取筆數不等同特定日期窗內的行程數。換版前最近成功更新至 21:49:15。

第一次回呼通過本機驗證，已配對 Qt 的錯誤文字對應上游 403。當版未保存交換授權或列出日曆的階段與細因。使用者未回報當時 Cloud 按鈕或是否啟用服務。第二次成功早於診斷修補，無法回推第一次原因。

**仍待驗證**　尚未對正式事件新增、改期或取消，未以外部變更驗 Qt 與下一輪對話自動更新，未做 Samsung 反向驗收或正式移轉。owner 角色只證明日曆權限。真實 Gmail 訂位未驗。已連線裝置不需重新同意。

### 連線診斷回歸

- Core 沿用既有 scope、PKCE、DPAPI 和 callback。失敗保留於記憶體，重啟前可在時間表或 `kuro.cmd status --json` 的 calendar 查 authorization 與 authorizationFailure。只公開固定階段、已知原因、可取得的 HTTP 狀態及固定提示。新嘗試清除舊錯誤。未保存授權碼、原始錯誤內容或回呼網址作診斷。
- 403 的 [Google ErrorInfo](https://docs.cloud.google.com/java/docs/reference/proto-google-common-protos/latest/com.google.api.ErrorReason) 須具正確型別、googleapis.com 網域及 SERVICE_DISABLED 才判 api_disabled。[舊版 accessNotConfigured](https://docs.cloud.google.com/resource-manager/docs/core_errors) 單獨出現時只提示檢查專案與 API。一般拒絕、限流與非主辦人分開。
- 隔離 HTTP、loopback、SQLite、Core view 與 CLI 投影回歸先因缺欄位失敗，Qt 新文字檢查亦先失敗。修補後，以專案 Python、tests 與原專案路徑執行 `python -B -m unittest test_calendar_core test_desktop_cli.Commands`，27 項通過（16.196 秒）。涵蓋 token_exchange 與 calendar_list 同為 403、錯誤網域／類型、舊原因、拒絕、限流、儲存失敗、去敏及下次成功清除。未刻意讓真實連線失敗。
- `QT_QPA_PLATFORM=offscreen` 執行 `python -B tests/calendar_panel_smoke.py`，Qt WebEngine DOM 18/18。frontend 的 `node check-owner.cjs`、變更 Python 的 `ruff check --select F` 通過。沿用下方歷史回歸，未重跑無關測試。

### 已連線正式換版與讀回

1. 既有 `build_owner_bundle.py` 建置及 `--verify` 兩份結果均為 STAGING_VERIFIED。第一次建置的 stdout 混有建置文字，另讀兩份獨立 JSON 核實。簽署 fingerprint `196eb510a6ad84504297fc68b0d0b69470d6d45716531d1c8e9e626364ca6862`，manifest SHA-256 `b8b5e6589e8895ad7365be151f52e17062e212c10361b29066c45f1c6c3c627b`。panel 雜湊與 lineage 一致。以四欄 pin 驗簽並用正式 prepare_owner_presentation 載入。磁碟 revision 與執行中一致。
2. `kuro.cmd restart --expected-boot 8d933d6eead0463fb6545cbda1e0e012 --timeout 300 --json` 結束碼 0。初期握手未完成，最終命令與另一次 `kuro.cmd status --json` 均 ready / verified、五項 checks 全真、restartRequired=false。revision `1b188c61e899d600`，boot `17a4be6a7d91409890f1679fa0455ae8`，Qt 137240、LLM 56108、Core 146636、schema 5、instance `b67eff5d286144f8b099d7695688b012`。23569 對應新 Core，18890 仍為共享 TTS 34284。
3. 未再次發起 OAuth、未手動觸發同步。換版後正式時間表顯示 21:52:11，CLI 與 Core 唯讀時間相符。相較換版前 21:49:15 已推進。以下為 12 月 9 日採樣，僅列允許欄位。

```json
{"status":"synced","stale":false,"syncing":false,"credentialPresent":true,"clientConfigured":true,"clientSource":"mail_desktop_client","role":"owner","lastSync":"2026-12-09T21:52:11.089372+08:00","coverage":[["2026-12-07","2027-01-10"],["2026-12-09","2026-12-10"]]}
```

Core 的 agenda coverage 為 complete，限當次查詢。SQLite 唯讀核對仍為主要日曆、快取 361 筆、Google 操作與本機移轉各 0。這證明保留授權後能再讀取。沒有注入外部改動，無法據此驗證變更接收或三端寫入。此修補未變更 schema、client、scope 或 Google Cloud 設定。回退診斷版時應成套還原前版程式與 a7952fbb… 簽署 pin，沿正式 CLI 採用，保留 schema 5 和憑證。下方 schema 4 回退僅屬先前升級紀錄。未實做回退，未 commit 或 push。

## 第二階段未連線時的歷史驗收 · 2026-12-09

依 [統一計畫](UnifiedCalendarPlan.md) 執行 M0–M6。程式、隔離流程與未連線換版已完成。當時尚未登入。該階段沒有啟動真 OAuth、讀寫真 Google 事件或移轉正式資料。未 commit、push 或發布。第一階段的數字與舊 pin 保留在下方供追溯。

### 正式換版收據

- main `b36d57c6cdd052bc8014e05c1cc4541eb7f83c05` 加工作樹。完整本階段路徑與雜湊見 [Progress](Progress.md)。
- 原始 UI lineage `995c23c7c8d1be62000229d58610d2214f3bb745`。在原 overlay 建置，未改被固定的 schedule.ts。TypeScript、build、--verify 與新 Python 程序的 prepare_owner_presentation 驗簽成功。RELEASE_PIN 四欄取自通過 VerifiedOwnerBundle.load 的 owner-build.json。builder、bridge、panel、patch 與 lineage 相符。
- 本機安裝目錄為 `assets/qt-owner/a7952fbb050a0c5573e8bd604684c0cbab9497e492523101a1bb0070065cf899`，manifest SHA256 `6f3b14bf964da89b98886c62cc1d4fdd2b277074c75d150fc941e9dd65a0a49e`。產物留在本機。
- 以原 boot 執行一次 `.\kuro.cmd restart --expected-boot 8640096069604476ae76f827c8f934c4 --timeout 300 --json`，exit 0。啟動中一度 profile 未握手，終態及另讀 status 均 ready / verified。21:22:31 +08:00 再讀，chat.connected、handshake、characterMatch、projectMatch 全為 true，boot、agenda version 與兩個 listener 未變。原視窗仍顯示，Pet ready。共享 18890 仍為 PID 34284。
- 啟動時使用固定簽署 bundle，CLI revision 與磁碟 source_revision 相同。正式未連線驗的是程序、契約與唯讀快照。互動及核准用下面的隔離正式程式路徑驗證。

~~~json
{"boot":"8d933d6eead0463fb6545cbda1e0e012","revision":"c8c399a60067332b","restartRequired":false,"qt":86820,"llm":145388,"bridge":156808,"core":132616,"pet":49740,"mail":121512,"checks":{"llm":true,"bridge":true,"core":true,"pet":true,"profile":true}}
{"corePort":23569,"instanceId":"00d54cc375114c5b85a476fb983f478c","schema":5,"calendar":{"status":"unconnected","clientConfigured":true,"clientSource":"mail_desktop_client","stale":true,"syncing":false}}
{"contract":"kuro.core.agenda.v1","schema":5,"instanceId":"00d54cc375114c5b85a476fb983f478c","version":"79f9a9fa5988a88b2d5954c3cdf4680a7afa2d02259bc5d3e8640fe9faf5f4aa","asOf":"2026-12-09T21:20:05.750695+08:00","coverage":"complete"}
~~~

此處 complete 只涵蓋可讀本機視圖。Launcher 經已配對 Core 讀取 agenda，只對 CLI 回傳白名單欄位。LLM 正式 inventory 顯示 kuro-schedule connected，schedule_status、schedule_list、google_event、calendar_receipt 為 read_only，google_write、local_schedule_write、calendar_withdraw 為 confirmation_required。未在使用者私人會話送訊息。

### AC 分層判定

| AC | 已驗 | 證據與待驗 |
| --- | --- | --- |
| 01 | E2 PASS | Qt broker 與正式 ToolExecutor 分別經 HTTP Core 共用目的地與 writer。真帳號預設寫入待驗。 |
| 02 | E2 PASS | 未連線與唯讀能力、明確本機、草稿重開與新核准原子取代。撤回可在 no_web / cacheOnly 執行，原生取消與同意均零 provider 請求。 |
| 03 | E2 PASS | 真 worker 讀 loopback HTTP、SQLite，啟動及受控喚醒接收新增、改期、取消，含空頁、刪除、410。未量手機自然延遲。 |
| 04 | E2 PASS | WebEngine 載入套用 overlay 的 SchedulePanel，觸發實際輪詢 callback，驗焦點、更新提示、草稿、游標、關閉重讀。DOM 使用受控 bridge。另經 RequestBroker 到真 Core。正式登入後畫面待驗。 |
| 05 | E2 PASS | BasicMemoryAgent 實送 loopback Chat Completions，擷取無工具呼叫的模型 messages，覆蓋下一輪、角色、跨日、改期、刪除及共用 composer。未驗真模型回答。 |
| 06 | E2 PASS | snapshot 含版本、時間、範圍與省略量。停用及限檔案不注入，禁網只讀允許快取，不新增刷新。暫態內容未寫入 agent 記憶。背景仍依原偏好。 |
| 07 | E2 PASS | 派送前 journal、離線 queued、程序重建、同 ID 續行。429 已拒進 retryable，恢復後僅一筆。來源 revision 改變的未送操作終止。 |
| 08 | E2 PASS | 遺失回覆、失敗讀回、投影失敗與重啟。receipt 不派送。unknown 保留原 ID、marker、ETag。取消後僅確認不存在時保留歸因限制。 |
| 09 | E2 PASS | 帳號／日曆隔離、401、403、412 及原版本衝突。未拿新 ETag 重送舊修改。真手機並行待驗。 |
| 10 | E2 PASS | 全天不含結束日、時區、跨日、例外、分頁、範圍外不完整提示。未連線 Qt 要求 45 天後資料，Core scheduler 完成展開。 |
| 11 | E2 PASS | 33 筆同名各自收斂，保留任務。混合失敗、單次修改／取消、切分 cutoff、非錨點週一、月底及 DST 以獨立 HTTP 展開結果比對。實際選定範圍未移轉。 |
| 12 | E2 PASS | 遠端成功後中斷、重啟、重跑、來源改變、手機刪除與修改、回退不再 POST／DELETE。驗隔離備份可重入升級。未在正式 DB 還原或做斷電測試。 |
| 13 | E2 PASS | 保留停用、自訂時刻／提前量／通道及稍後提醒。移轉前後不重送。Google 改週一為每日、同日兩場，完成狀態獨立且 410 後仍在。Qt 與 stdio 的完成／略過／重開不寫 Google。Mail、Study 沿用既有回歸。記憶測試另列。 |
| 14 | E1/E4 PASS | 簽署、pin、已載入 revision、Core instance、schema、agenda、CLI、TTS 如上。 |
| 15 | E3 部分通過，E4 待驗 | 後續本人 OAuth 與首次讀取已驗，三端互改仍待驗。 |
| 16 | E2 PASS，真樣本未驗 | fromGmail 隔離能力與顯示限制。只核對既有訂位，不造樣本、不擴 Gmail scope。 |

### 隔離量測與實際限制

- 冷快取四筆預覽（紐約及台北）經正式 Core HTTP 為 3447 ms，重讀 399 ms。Qt broker 單一紐約無限系列冷讀 1781 ms，另一次 1896 ms，低於既有 Calendar transport 65 秒與 broker 75 秒。按時區／年份重用轉換日。大量不同時區或非常長的系列仍可能較慢，未量真實資料集。
- 同一套 loopback 測試中，含 instance 核對的 agenda 十次為 8.3–40.0 ms，中位約 8.7 ms。首個完整合成模型回合 625 ms，摘要估算 383 tokens。這包含模型 fixture 的時間。自動 context 各本機 HTTP 請求使用 1 秒等待，無法取得時提示快照不可用或最新未確認。背景同步繼續，完整 schedule_list 可分頁重讀。沒有把這個等待套到 Google 工作或整個對話。
- worker 首次觀察到合成新增約 70 ms，當時 fixture 累計 8 頁查詢。後續測試以受控 wake 觸發。正式預設每 5 分鐘同步，可在日曆設定調整。可見面板每 15 秒重讀，回前景與新日期窗也可發出需求。這些數字不保證手機上傳或 Google 回應時間。
- 本機 COUNT 計入不存在的時段，有限系列按原截止邊界、EXDATE 與必要實例 PATCH 保留日期及實際長度。獨立 HTTP evaluator 僅涵蓋測例所需規則。測試含 1/31 月規則、非錨點隔週、切分、首時段落空、移動後 originalStart、Kiritimati 與 Honolulu 的全天邊界。
- 紐約自 2026-03-07 每日 01:30–02:30 與 01:30–03:30 的無限系列，首個差異均在 03-08。前者結束時間不存在，後者當天實長一小時。預覽分列 infinite_end_gap、infinite_duration_change 並留本機。紐約 09:00–10:00 及台北等價系列保留無限規則。依目前安裝的時區資料判斷，未預測未來法規。混合本機任務例外需核對。Google 單次與整系列可操作，本版未做「這次及以後」拆系列。
- 移轉進度按來源分列。已核准尚未送出、暫拒可重試、可能已送出分別保存。不要用新 ID 重建結果未明的事件。若遭並行修改、遠端消失或資料無法等價轉換，先查看原因與來源差異。無跨 Google／SQLite 的原子交易。

### 可重跑命令與結果

在 repo 根目錄執行。下列組別有重疊，不相加。測試使用暫存 SQLite、loopback OAuth／Google／模型與受控原生按鈕。正式狀態指令僅投影中繼資料。

~~~powershell
$v='Open-LLM-VTuber'
$py='envs/kuro-llm310/python.exe'
$b='devtools/original-git-web-host-20261010'
$env:PYTHONPATH="$pwd;$pwd/tests;$pwd/$v/src;$pwd/$v;$pwd/$v/tests"
$env:KURO_TEST_NATIVE_REVIEW='1'
$env:QT_QPA_PLATFORM='offscreen'
& $py -B -u -X faulthandler -c "import unittest,faulthandler;faulthandler.dump_traceback_later(90);unittest.main(module=None)" -v test_calendar_core.CalendarTests.test_bridge_and_oauth test_unified_calendar test_calendar_tools
& $py -B -m unittest -v test_schedule_api test_schedule_runtime test_kuro_core_api_host test_desktop_cli test_schedule_notifications test_schedule_core test_web_notification_commands test_turn_constraints test_calendar_core test_qt_web_candidate.CandidateTests.test_long_lived_renderer_sequence_preserves_replay_protection test_qt_web_candidate.CandidateTests.test_materialize_is_denied_even_with_renderer_confirmation test_qt_web_candidate.CandidateTests.test_original_refresh_sequence_never_writes test_qt_web_candidate.CandidateTests.test_schedule_mutate_requires_native_confirmation_revision_and_key
& $py -B -m unittest test_unified_calendar.Unified.test_read_only_destination_keeps_draft test_unified_calendar.Unified.test_batch_and_backup
node "$b/frontend/check-owner.cjs"
& $py -B tests/calendar_panel_smoke.py
& $py "$b/build_owner_bundle.py" --output "$b/.runtime/calendar-$([guid]::NewGuid()).json"
& $py "$b/build_owner_bundle.py" --verify --output "$b/.runtime/calendar-$([guid]::NewGuid()).json"
& $py -B -c "from pathlib import Path;from kuro_launcher.qt_web_release import prepare_owner_presentation as load;from kuro_launcher.runtime_lifecycle import source_revision as rev;print(load(Path.cwd()).pin.fingerprint,rev(Path.cwd()))"
.\kuro.cmd status --json | ConvertFrom-Json | Select-Object state,reason,boot,revision,restartRequired,pids,chat,checks,coreIdentity,agenda,calendar
Get-NetTCPConnection -State Listen -LocalPort 23569,18890 | Select-Object LocalPort,OwningProcess
$i=Invoke-RestMethod http://127.0.0.1:23456/launcher/tool-inventory -Method Post -ContentType application/json -Body '{}'
$i.tools | Where-Object service -eq kuro-schedule | Select-Object name,operation,reason_code
git diff --check
~~~

1. 第一組當時 21 項，79.292 秒，OK。第二組 121 項，45.529 秒，OK，含 worker failure、CLI、Qt broker、通知、scope。最後補唯讀目的地與 34 筆分頁，第三組 2 項，6.043 秒，OK。均 exit 0、無跳過。第一組現在重跑也會包含新增的唯讀案例。
2. Qt WebEngine DOM 17/17，TypeScript、建置、簽署驗證、指定新增 Python 的 ruff F 檢查均成功。第一階段 189 項與 DOM 9 項是歷史數字。
3. 較早 260 項探索回歸有 4 失敗。兩個 materialize 邊界已恢復，renderer 直接展開仍被拒。後續 84 項有 82 通過，僅剩 test_qt_web_candidate.CandidateTests 的 test_memory_digest_and_actor_from_displayed_snapshot 與 test_worker_never_reads_chat_qobject 在 getMemories 路徑失敗。將 HEAD 的 adapter、protocol、host、測試及 fixture 載入隔離目錄重跑該兩項，兩項同樣失敗，exit 1。保留既有問題，未修改記憶功能或斷言。
4. 另兩次合併執行因 worker failure 測試仍攔截舊 stop_event.wait 而無法結束。已核對且只終止本次隔離程序 133744、149792，兩次均不算通過。測試改攔截實際 window_requested.wait，保留注入故障、身分與狀態斷言，第二組已重跑。

### 資料保存與回退

原 initializer 在 lease 內將 schema 4 升至 5。新增轉移對應、每實例本機狀態、可見來源與版本。正式觀察到 pre-v5 備份由 0 變 1，`local_state/core/work.sqlite3.pre-v5-bdd44d2a836d44feaf96446746623591.bak`，131072 bytes，SHA256 `c9e2acc8739a9326f9df6e5158f2d548501b5716805f14df46d517cf536c37db`。透過 CLI readiness 與 agenda 確認 schema，未直接編輯正式 DB。備份是本機私有資料，不加入 Git。

個別移轉可在「本機行程移轉」先比對再恢復本機顯示，保留 Google 與 mapping。完整版本回退需先用正常 CLI 停受管 writer，另存最新一致備份、憑證狀態及 journal，核對未結操作和備份後新增資料。在隔離副本驗證舊 schema 4 與配套舊工作樹、原 pin 9f269c80… 後，才由原 owner 成套恢復。僅切回 HEAD 會遺失第一階段未提交程式。不得手改 user_version、以舊帳本重送或把回退當作撤銷雲端寫入。正式還原尚未演練。

### 新安裝連線與後續多端驗收（現有裝置已完成首次連線）

1. 現有 Mail Desktop client 設定可供 Calendar 使用。先在該 Google Cloud 專案確認已啟用 Calendar API，若同意畫面仍為測試模式，確認自己的帳戶可登入。通常不用另建 client。若改用獨立 Desktop client，將下載的 JSON 留在 Core DB 旁的 google-calendar/client.json。
2. Kuro「今天」內開時間表 → Google 日曆設定 → 連線 Google。由本人選帳戶並同意日曆清單與事件讀寫。等瀏覽器回到本機並顯示成功。Calendar 使用獨立授權，無須貼上 token。
3. 在設定確認預設 primary 或選可寫日曆並儲存。Samsung 啟用同一帳戶的日曆同步與該日曆顯示，新增時選該 Google 日曆。先確認首次同步成功及範圍。
4. 以無參與者測試事件依序從手機新增、Google 改期、Kuro 面板與對話讀改及取消。比對同一事件、各端自動更新時間、下一回合答案及並行衝突。若已有 Gmail 訂位只查顯示及能力。另行確認移轉範圍後才勾選舊行程。尚未對正式行程做這些操作。

---

## 第一階段歷史紀錄

基準 main b36d57c6cdd052bc8014e05c1cc4541eb7f83c05。產品決策與首次連線步驟見[整合文件](../../product/GoogleCalendarIntegration.md)。本輪未發起真實登入，未讀寫 Google 行程，未提交或推送。

## 驗收範圍

| 項目 | 結果 | 證據與限制 |
| --- | --- | --- |
| A1 未連線 | E2 通過 | 正式 Core 回報 unconnected。本機 CRUD、通知、未連線對話與設定入口在隔離環境實跑。假的授權碼只送到 loopback，驗 PKCE、缺 scope、refresh、失效及本機中斷連線。 |
| A2 同步與寫入 | E2 通過 | 真 HTTP adapter、Core API 和暫存 DB 對可控端點。空頁續讀、尾頁缺 token 不提交、增量刪除、410 重建、401、403 限流與非主辦人、412、遺失回覆、重啟及投影失敗均有回歸。 |
| A3 身分與提醒 | E2 通過 | 帳戶、日曆、事件及移動後的原始場次，全天不含結束日、跨日、等價時間、系列規則、主辦與來賓能力。刷新、換窗及 410 後待發可領取，已交付不重送，取消使舊授權失效。未驗手機通知。 |
| A4 正式消費程式 | E1/E2 通過 | RequestBroker → QtOwnerAdapter → controller → CoreRuntime → HTTP Core。模擬使用者同意／取消，1.1 秒延遲、遺失回覆和逾時後原收據結算。另一條經正式 registry、catalog、ToolSelection、ToolExecutor、stdio 到同一 Core API。兩條使用各自隔離 DB。Qt WebEngine 元件 DOM 另驗 9 項。正式 Launcher 已換版並讀回 inventory。未用私人聊天或正式帳戶做端到端寫入。 |
| A5 真實三端 | E3/E4 待驗 | 本階段結束時尚未登入。後續已驗首次同意與主要日曆讀取，三端寫入仍待驗。現有 ChatGPT 連線不授權 Kuro。 |

對話以「明天有哪些行程」「把測試行程改到下午」驗路由。從 final_tool_results 取標題、起始時間、帳戶、日曆、場次與原始時間，依 ID 再讀 ETag，改單次並核對遠端 fixture。最終測試啟用 KURO_TEST_NATIVE_REVIEW，隔離 Qt 自動點選原生核准／取消，經 decide 簽章及 ToolReviews 配對驗證。傳輸由測試接線，沒有真人點擊。另跑既有原生審核回歸。未用生成模型評分。只讀檔案優先於離線快取例外。

## 寫入與恢復

- Google 為遠端唯一寫入方，Core 先記錄原 UUID、目標、請求摘要、原內容與 ETag。新增以穩定十六進位 ID 送出。PATCH 只送變更欄位和私有操作標記，保留未編輯欄位。色碼用 eventLabelVersion 0，標籤用 1。412 需要重新檢視。整系列使用 master 與完整規則陣列，單次使用 instance。此後拆系列暫不支援。
- 查收據只向 Google 讀回。背景同步或同操作重入先核對結果，再以同 ID 或原 If-Match 安全續行。持續失敗按同步間隔處理。取消後目標消失而未取得成功回應時，stateMatches 可為真，applied 仍未知。投影失敗保留已套用回執並等待同步。未知時請保留原 ID，避免另建操作。
- 對話將省略值、預設值及 null 按實際工具輸入處理。未確認前換 ID 仍受阻。Google 收據須匹配原摘要。本機經既有 idempotencyKey 交易重播。Qt 逾時只由原身分、原 ID、原摘要及確認結果解除，其他查詢無效。無法歸因的寫入仍可能維持保護。
- [同步](https://developers.google.com/workspace/calendar/api/guides/sync)使用未展開全日曆 feed，僅完整成功後提交 token。另請 Google 展開使用者日期窗和今天前 2 天至後 32 天的半開提醒窗。預設 5 分鐘。單次 Google HTTP timeout 12 秒，Calendar Core 呼叫 65 秒。多頁或慢網路可能超過前端等候時間，應核對收據或同步狀態。
- 依 [PATCH](https://developers.google.com/workspace/calendar/api/v3/reference/events/patch)、[條件更新](https://developers.google.com/workspace/calendar/api/guides/version-resources)、[重複事件](https://developers.google.com/workspace/calendar/api/guides/recurringevents)、[錯誤分類](https://developers.google.com/workspace/calendar/api/guides/errors)及[桌面授權](https://developers.google.com/identity/protocols/oauth2/native-app)實作。請求 calendar.events 與 calendar.calendarlist.readonly。只沿用桌面 client 設定，Calendar 憑證由目前 Windows 使用者 DPAPI 獨立保存。

## 版本與運行

兩次均由 .\kuro.cmd restart --expected-boot <前一 boot> --timeout 300 --json 正常換版，exit 0。第一版 revision 139e18e83f278ad6。補上只讀檔案優先、角色重載及編輯錯誤處理後，再次採用如下。

~~~json
{"phase":"ready","reason":"verified","boot":"8640096069604476ae76f827c8f934c4","revision":"c0dc3784a2939d49","restartRequired":false,"qt":39040,"llm":148120,"core":132172,"pet":103444,"visible":true,"sharedTtsPidBeforeAndAfter":34284}
{"status":"unconnected","clientConfigured":true,"clientSource":"mail_desktop_client","stale":true,"syncing":false}
{"connected":true,"count":6,"confirmation_available":false,"read_only":["schedule_status","schedule_list","google_event","calendar_receipt"],"confirmation_required":["google_write","local_schedule_write"]}
~~~

這是正式 CLI 和 /launcher/tool-inventory 的欄位投影。LLM、bridge、Core、Pet、profile checks 均為真。工具清單在尚未送出 Qt 對話時回報 confirmation_available=false。websocket_handler 在 qt-primary 開始一輪時才依 review_verifier 配對。此欄位不能證明正式對話已可核准。沒有接管真人對話或請模型操作正式帳戶。正式連線後仍需用一筆新測試行程核對畫面、核准與 Google 回讀。

正式簽署目錄 assets/qt-owner/9f269c80b8ecbbe117776fdae662f8eeda4378d262fcebe5e746d892634ea0d3，manifest SHA256 9bb650e67d7a6ee5a04b321314b642d600ade61a088317f3c50677dc4e1d8e8d。builder 驗六個原始檔對 Git 995c23c7，納入 overlay 與工具鏈。建置和 --verify 都回 STAGING_VERIFIED。qt_web_release.RELEASE_PIN 與 VerifiedOwnerBundle 一致，launcher_qt 正常啟動會核驗簽章。本機產物受忽略規則管理，其他機器需取得匹配的已簽產物或按正式流程重建及更新 pin。未發布。

Reviewer 另核對 RELEASE_PIN 四欄與 owner-build.json、calendar-panel.ts SHA256 `f8f160ad5b8ea53bdd693e27753e3be42770edf6b980782746f531318feca28b` 與 lineage 一致。23569 listener 對應 Core 132172，18890 仍為共享 TTS 34284。

Core v3 → v4 經原 DB lease 與 initializer，已看到一份 pre-v4 備份。版本證據來自 initializer、Launcher 對 schema 4 的 readiness 核對與隔離 migration 測試。Reviewer 的額外 SQLite 讀取因工具要求 WAL sidecar 而未執行，本輪未為此建立 sidecar 或直接修改 DB，也未演練正式資料還原。回退前停受管 writer，保留完整現況與回執，先在隔離路徑驗備份。需配對舊來源、舊 pin e757edd5… 與相容 DB，備份後變更須另行核對。不可直接降 user_version。見 [CorePersistence](../../architecture/CorePersistence.md)。

## 回家後的 A5

1. 手機 Samsung Calendar 選同一 Google 帳戶，確認行事曆同步開啟。
2. Kuro「今日」→「時間表」→「Google 日曆設定」→「連線 Google」，確認原生提示後，在瀏覽器選帳戶並同意日曆清單與事件讀寫。保持 Kuro 開啟，讓瀏覽器回到本機 callback。現有桌面 client 已辨識，無須先建立新 client。若 Google 拒絕，依[設定說明](../../product/GoogleCalendarIntegration.md)核對 Cloud API、測試使用者與 scope。
3. 回到設定選目標日曆，預設為主要日曆。按「立即同步」，核對最近成功時間與權限。用無參與者的唯一測試事件，依序由 Kuro 新增、手機改期、Google 網頁核對、Kuro 對話核准修改與取消，各步在其餘兩端讀回。再由手機新增另一筆，反向檢查與清理。記錄有無重複，不保存私人內容。
4. 「這次及以後」仍是後續工作。若要拆系列，需處理截短 master、建立後繼、保留例外與中斷恢復。本版只提供單次與整系列，不自動拆分。

## 可重現檢查

在 repo 根目錄使用 PowerShell。測試只用合成行程。若本機未配置既有 Qt 與 stdio 工具，原生測試需另標未驗。

~~~powershell
$v='Open-LLM-VTuber'
$py='envs/kuro-llm310/python.exe'
$d='devtools/original-git-web-host-20261010'
$env:PYTHONPATH="$pwd;$pwd/tests;$pwd/$v/src;$pwd/$v;$pwd/$v/tests"
$env:KURO_TEST_NATIVE_REVIEW='1'
$env:QT_QPA_PLATFORM='offscreen'
& $py -B -m unittest test_calendar_core test_calendar_tools test_schedule_api test_schedule_core test_schedule_notifications test_schedule_runtime test_web_notification_commands test_kuro_core_store test_kuro_core_api_host test_write_recovery test_turn_constraints test_qt_web_assets test_qt_web_security test_g2_tool_settings test_native_tool_review test_kuro_core_mail_adapter test_kuro_core_study_adapter test_desktop_cli test_selection_lifecycle
node "$d/frontend/check-owner.cjs"
& $py -B tests/calendar_panel_smoke.py
& $py "$d/build_owner_bundle.py" --output "$d/.runtime/build-$([guid]::NewGuid()).json"
& $py "$d/build_owner_bundle.py" --verify --output "$d/.runtime/verify-$([guid]::NewGuid()).json"
git diff --check
.\kuro.cmd status --json | ConvertFrom-Json | Select-Object phase,pid,revision,restartRequired,calendar
$i=Invoke-RestMethod http://127.0.0.1:23456/launcher/tool-inventory -Method Post -ContentType application/json -Body '{}'
$i.tools | Where-Object service -eq kuro-schedule | Select-Object name,operation,reason_code
~~~

最終 unittest 共 189 項，78.027 秒，OK，無跳過，exit 0。另跑 py_compile、ruff check --select F（新增 Python）、overlay TypeScript、Qt WebEngine DOM 9/9、建置與簽章驗證、git diff --check，均通過。DOM 測試使用合成回應，與 RequestBroker 實際 Core HTTP 測試分開。回歸包含既有 Mail、Study、通知、工具選擇和 Launcher 測試，未對私人資料或外部帳戶做 smoke。

完整變更清單見 [Progress](Progress.md)。
