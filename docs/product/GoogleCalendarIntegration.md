# Google Calendar 多端行程整合決策

- 決策日期：2026-12-07（Asia/Taipei）
- 2026-12-09 已完成 M0–M6，正式桌寵已採用。M7 已驗本人 OAuth 與首次真實讀取。跨端寫入、自動接收外部變更與正式移轉仍待驗。詳見[正式驗收紀錄](../agent-runs/kuro-google-calendar-20261209/Acceptance.md)。
- 範圍：個人行事曆（calendar events），不是所有個人資料、待辦或 Kuro Core state 的雲端化。

## 1. 2026-12-07 背景與當日實測證據

使用者平常使用 Samsung Galaxy S23+ 的原生行事曆，不需要改用 Google Calendar App。此次經 ChatGPT 已連接的 Google Calendar 工具實際確認：

| 驗證項目 | 結果 |
| --- | --- |
| 讀取主行事曆與既有跨年旅行事件 | Google 端查詢成功，確認已有事件；主行事曆 accessRole 為 owner |
| 修改既有事件顏色 | Google 端成功由 colorId=5（黃）改成 colorId=1（淺藍），重新讀取確認 |
| 建立週日 12:00 的個人事件 | Google 端新增成功，重新讀取確認 12:00–13:00（Asia/Taipei） |
| Samsung 原生行事曆顯示上述兩項變更 | 使用者回報手機已正常顯示 |
| 手機端新建／修改／取消後由 ChatGPT 重新讀取 | 尚未另行執行受控的完整反向驗收 |
| Kuro 直接讀寫 Google Calendar | 12 月 7 日當時尚未實作或驗收 |

以上證據來自 2026-12-07 對話中的工具結果及使用者實機回報；未保存私人信箱地址、事件 ID、私人行程詳情或 OAuth 憑證於 repo。

## 2. 已選定架構

對需要跨裝置使用的個人行事曆事件，採 Google Calendar 作為 authoritative source（主要事實來源）。Samsung Calendar 繼續作為手機 UI；ChatGPT 使用既有 Google Calendar connector；Kuro 使用自己獨立授權的 Google Calendar API adapter。

```text
Samsung 原生行事曆（手機）
         ↕ Google 帳號同步
Google Calendar（共用事件事實來源）
         ↕                     ↕
ChatGPT 既有 connector       Kuro Google Calendar adapter（已獨立授權）
                               ↕
                       Core / Policy / Schedule / Today
                               ↕
                         Qt 與 Kuro 自然語言介面
```

所謂「多向溝通」是各端對同一份 Google 行程資料進行讀寫、同步與重新查詢，不需要 ChatGPT、手機和 Kuro 彼此直接傳輸指令。同步可能有延遲，不承諾即時推播或所有 Samsung 專有欄位都能無損映射。

- 不新增一個專用行事曆 MCP 作為 ChatGPT 和 Kuro 之間的中介。ChatGPT 已有可讀寫的 connector；Kuro 直接接 Google Calendar API 即可。
- 不重新開發手機行事曆 App，也不為了這項需求建立另一個公開服務或手機 bridge。
- Kuro 的 OAuth 授權與 ChatGPT connector 各自獨立；不可假設能取得或重用 ChatGPT 的 token。
- Google Calendar 接線已由原 Roadmap 的延後項目改為本機已部署功能。Google 僅管理共用日曆事件，其他 Core 資料仍依各自的 owner 管理。

## 3. 保留既有本機能力與資料邊界

現有 Schedule Core 已有本機 SQLite、CRUD、重複規則、完成狀態及提醒，保留並重用，不因 Google 導入而刪除或直接取代。

| 資料類型 | 主要 owner | Kuro 的角色 |
| --- | --- | --- |
| 已同步的確定個人行程、時間、顏色與日曆事件屬性 | Google Calendar | adapter、唯讀投影、經授權的操作 |
| 本機專用行程、任務完成／略過、未排程待辦 | 現有 Kuro Core | 持續管理本機狀態 |
| AI 排程建議、Mail 衍生候選事項 | Kuro Core / Action Policy（依實際成熟度） | 建議、待確認、來源與處理狀態 |
| 提醒偏好、操作審計及同步 metadata | Kuro Core / integration | 保留本機控制與診斷 |

已同步事件不得同時以本機原生 schedule item 作為另一個 authoritative writer。外部事件使用 provider namespace、calendar ID 與 event ID 識別，必要時另記 recurring instance identity、ETag、updated time 及同步狀態；本機投影不是第二份真相來源。

既有 SQLite 的本機行程不可直接批次上傳、覆蓋或刪除。若需遷移，先以唯讀對照確認重複與資料差異，再由使用者選定遷移範圍。無法映射的本機完成狀態等欄位保留於原 owner。

## 4. 原始導入方向

1. Provider adapter：確認 Google Calendar API/OAuth 現行契約，建立獨立授權、最小必要 scopes、可撤銷設定及安全憑證儲存。沿用 Core integration、Launcher lifecycle 和現有 Qt 入口，不在 Live2D、Electron、角色 prompt 或 UI 內保存 provider token。
2. Read-only adoption：先讀取使用者指定 Google 日曆，在 Schedule / Today 顯示來源、更新時間、可用性、時區、跨日及重複事件。規劃 bounded cache / incremental sync；確切同步策略依實際 API 契約決定。斷線或權限錯誤不可顯示成「沒有行程」。
3. Controlled writes：提供新增、修改、取消與顏色等操作，沿用 Kuro 的既有 Action / Policy / Confirmation / Audit 邊界。寫入成功後重新讀取 provider；處理並行修改、取消、重試去重及未知寫入結果，不以本機資料無條件覆蓋外部變更。未完成審計與權限契約前先維持唯讀。
4. Multi-client reconciliation：手機、ChatGPT、Kuro 任一端改動後，其餘端能在合理同步週期內看到最新狀態；驗證重複事件、全天事件（exclusive end）、時區、取消、重啟、離線與授權失效。避免同一事件被 Google / Kuro 重複提醒，提醒 channel 依使用者偏好配置。
5. AI personal operations：利用既有 Mail / Study / Today / Attention 流程，提取重要通知、日期、截止期限與待辦候選。資訊通知、待辦與確定行程分開；非確定事項不直接佔用日曆。外部郵件文字只是資料，不得直接觸發 tool action；對外發信與行程寫入須符合確認與授權政策。

## 5. 最小驗收與非目標

- 同一 Google 事件經 Kuro 讀取後，與 Samsung 及 ChatGPT 顯示一致；來源與 freshness 可辨識。
- 使用受控測試事件完成手機、ChatGPT、Kuro 三端的新增／修改／取消讀回，確認沒有重複事件或靜默覆蓋。
- OAuth 失效、網路中斷、寫入結果未知、同時編輯與重啟情境有明確狀態及恢復方式；不影響本機 Schedule、Mail、Study 或其他 Kuro runtime。
- 既有本機行程與提醒不被未授權遷移；同步功能可關閉，保留本機資料。
- 第一階段工程授權涵蓋接線、建置及隔離驗證。首次 OAuth、真實帳號操作及全自動行程／郵件管理不在本次執行範圍。

### 第一階段 A1–A5 驗收範圍

1. A1 由 Core 管理獨立 OAuth、連線狀態與日曆選擇。未連線仍可操作本機排程。
2. A2 由同一 Google adapter 負責分頁、增量、衝突、刪除、寫入回執及重啟恢復。以隔離 HTTP 驗證。
3. A3 保留時區、全天、重複例外與本機任務語意。Gmail 自動訂位可保持原樣，不為修改它增加權限。提醒走原有桌面交付。
4. A4 接上 SchedulePanel、Qt bridge 與對話工具，驗證兩條消費路徑及正式簽署產物。
5. A5 已完成首次連線，仍須以同一測試事件驗證 Google、Samsung 與 Kuro 雙向變更。

### 目前交付與首次使用

目前正式月曆版為 `5bb60ac3726d80ec`，Core schema 5、簽署 bundle `92527fae…`。今天頁預設月曆，可切換清單。點選日期查看詳情，備註及來源收於「更多資訊」。設定與同步保留日曆、提醒及移轉入口。正式月格與同步已讀回，精簡詳情的驗收邊界見[驗收紀錄](../agent-runs/kuro-google-calendar-20261209/Acceptance.md)。

先前 OAuth 診斷版本為 `1b188c61e899d600`，Core schema 5、簽署 bundle `196eb510…`。連線失敗時，回呼頁、時間表與 CLI 會提供去敏階段與可取得的原因。正常換版後沿用授權，21:52:11 自動同步成功。這次未操作真實事件，也未驗證其他裝置改動後的接收。

2026-12-09 首次部署 M0–M6 時，CLI 回報 `ready / verified`，revision `c8c399a60067332b`，Core schema 5，簽署 bundle `a7952fbb050a0c5573e8bd604684c0cbab9497e492523101a1bb0070065cf899`。已核對 Core agenda 與七項對話工具。同一版在 21:46:44 已顯示主要日曆同步成功，角色 owner。使用者第二次同意時尚未採用診斷修補。第一次 403 的具體原因與當時 Cloud 設定均無法確定。正式資料庫已升級，未將任何真實本機行程移至 Google。備份與回退見 [CorePersistence](../architecture/CorePersistence.md)。

第一階段 A1–A4 的隔離證據包括 189 項回歸、當時的 revision `c0dc3784a2939d49`、bundle `9f269c80…` 與 schema 4。現行版本的測試、已知基準失敗及正式採用收據另見[分層驗收](../agent-runs/kuro-google-calendar-20261209/Acceptance.md)。12 月 7 日的 ChatGPT 連線只代表該連接器。

- 下列連線說明供新安裝使用，目前已連線，無須重做。從今天的「行事曆」展開「設定與同步」，開啟「Google 日曆設定」。本機已辨識可用的桌面用戶端定義。按「連線 Google」並確認後，瀏覽器才會要求獨立日曆授權。首次預設主要日曆，可選一個有權限的日曆作為顯示與寫入目標。
- 若 Google 回報 API 未啟用，在該用戶端所屬 Cloud 專案啟用 Google Calendar API，檢查同意畫面和測試使用者。需要獨立 Desktop client 時，將其 JSON 放到 Core DB 旁的 `google-calendar/client.json`，此檔優先。不要複製郵件 token。中斷本機連線會移除本機日曆憑證與目前投影，保留寫入回執。如需在 Google 撤銷應用授權，先核對共用專案的郵件授權影響。
- 預設每五分鐘同步，可調 1–1440 分鐘或立即同步。完整日曆增量與當前視窗分開。Google 展開重複事件，另涵蓋桌面提醒的滾動區間。切換日曆會重建所選日曆的投影。既有本機安排與待辦不會自動上傳。
- 可改單次或整系列，系列規則以 Google 原生完整清單替換。「這次及以後」本版未實作拆系列。Gmail 訂位可保留原樣，介面不開放改標題或時間。顏色可透過對話欄位更新。一般 Google 事件的 Kuro 桌面提醒預設關閉，開啟後可能與手機重複提示。移轉行程沿用原本機提醒設定。
- 手機請選同一 Google 帳戶與日曆，啟用同步。用無參與者的測試事件交叉核對新增、改期及取消，確認各端沒有重複副本。

執行狀態見[進度](../agent-runs/kuro-google-calendar-20261209/Progress.md)與[驗收](../agent-runs/kuro-google-calendar-20261209/Acceptance.md)。

## 6. 共用日曆與自動接收

[統一日曆工程計畫](../agent-runs/kuro-google-calendar-20261209/UnifiedCalendarPlan.md)的 M0–M6 已實作、隔離驗證並部署至本機。以下行為由同一套 Core 提供。

- **新增目的地**　Qt「新增行程」和對話預設使用所選 Google 日曆，沿原有核准流程提交。明確指定僅存本機、學習安排及待辦仍由 Schedule 管理。切換帳戶或日曆不會改送既有操作。
- **離線與恢復**　未連線或沒有寫權時可保存草稿。連線後須核對目的地再續送。Core 持久保存已核准操作，區分確定未派送、暫遭拒絕可重試、可能已派送及已套用。前兩者可撤回。結果未知時依原操作與事件身分讀回，保留原 ETag 條件，避免重建或覆蓋並行修改。
- **背景與對話**　Calendar worker 接收遠端變更，開啟的時間表定期重讀。每輪對話在工具範圍允許時自動取得同一 Core 的暫態 agenda，附資料版本、時間、涵蓋與省略量。快照只證明本機所見，不寫入長期記憶。禁止聯網時該輪不要求刷新，停用日曆或限讀本機檔案時不注入。
- **選擇性移轉**　先預覽與核對疑似重複項，再由本人選定範圍。Core 保存來源版本、對應及進度，確認遠端讀回與投影後才切換顯示和提醒。可續行，也可比對後恢復本機顯示並保留 Google 事件。無法等價轉換的系列保留本機並列原因。
- **本機狀態**　共用事件的內容與時間以 Google 為準。本機按實例保存完成、略過、重開及提醒狀態，保留可配對的原場次歷史。即使手機改變系列規則，同日不同場次仍可分別處理。

**M7／A5 部分通過。** OAuth 與首次讀取已驗。仍須以受控事件驗證 Samsung、Google 與 Kuro 的雙向讀寫及自動接收。真實 Gmail 訂位有樣本時再核對顯示。正式舊行程移轉另待本人選定範圍。

## 7. 相關既有文件

- [Product Vision](ProductVision.md)
- [Operating Model](OperatingModel.md)
- [Quality Bar](QualityBar.md)
- [Roadmap](Roadmap.md)
- [本機 Schedule Core 交付紀錄](../agent-runs/kuro-local-schedule-core/Progress.md)
- [本機 Schedule Core contract](../agent-runs/kuro-local-schedule-core/Contract.md)
- [Runtime Architecture](../architecture/RuntimeArchitecture.md)
