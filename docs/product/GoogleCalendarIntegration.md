# Google Calendar 多端行程整合決策

- 決策日期：2026-12-07（Asia/Taipei）
- 狀態：使用者已選定方向；ChatGPT → Google Calendar → Samsung 手機已驗證；Kuro 端尚未實作。
- 範圍：個人行事曆（calendar events），不是所有個人資料、待辦或 Kuro Core state 的雲端化。

## 1. 背景與實測證據

使用者平常使用 Samsung Galaxy S23+ 的原生行事曆，不需要改用 Google Calendar App。此次經 ChatGPT 已連接的 Google Calendar 工具實際確認：

| 驗證項目 | 結果 |
| --- | --- |
| 讀取主行事曆與既有跨年旅行事件 | Google 端查詢成功，確認已有事件；主行事曆 accessRole 為 owner |
| 修改既有事件顏色 | Google 端成功由 colorId=5（黃）改成 colorId=1（淺藍），重新讀取確認 |
| 建立週日 12:00 的個人事件 | Google 端新增成功，重新讀取確認 12:00–13:00（Asia/Taipei） |
| Samsung 原生行事曆顯示上述兩項變更 | 使用者回報手機已正常顯示 |
| 手機端新建／修改／取消後由 ChatGPT 重新讀取 | 尚未另行執行受控的完整反向驗收 |
| Kuro 直接讀寫 Google Calendar | 尚未實作或驗收 |

以上證據來自 2026-12-07 對話中的工具結果及使用者實機回報；未保存私人信箱地址、事件 ID、私人行程詳情或 OAuth 憑證於 repo。

## 2. 已選定架構

對需要跨裝置使用的個人行事曆事件，採 Google Calendar 作為 authoritative source（主要事實來源）。Samsung Calendar 繼續作為手機 UI；ChatGPT 使用既有 Google Calendar connector；Kuro 未來使用自己獨立授權的 Google Calendar API adapter。

```text
Samsung 原生行事曆（手機）
         ↕ Google 帳號同步
Google Calendar（共用事件事實來源）
         ↕                     ↕
ChatGPT 既有 connector       Kuro Google Calendar adapter（待實作）
                               ↕
                       Core / Policy / Schedule / Today
                               ↕
                         Qt 與 Kuro 自然語言介面
```

所謂「多向溝通」是各端對同一份 Google 行程資料進行讀寫、同步與重新查詢，不需要 ChatGPT、手機和 Kuro 彼此直接傳輸指令。同步可能有延遲，不承諾即時推播或所有 Samsung 專有欄位都能無損映射。

- 不新增一個專用行事曆 MCP 作為 ChatGPT 和 Kuro 之間的中介。ChatGPT 已有可讀寫的 connector；Kuro 直接接 Google Calendar API 即可。
- 不重新開發手機行事曆 App，也不為了這項需求建立另一個公開服務或手機 bridge。
- Kuro 的 OAuth 授權與 ChatGPT connector 各自獨立；不可假設能取得或重用 ChatGPT 的 token。
- 本決策將原 Roadmap 中「Google Calendar 帳號與同步接入延後」改為已選定的後續整合方向。這是限定於 calendar domain 的雲端事件 owner，不代表將整個 Kuro 改為 cloud-first，亦不代表立即變更現有程式或執行優先順序。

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

## 4. 後續 Kuro 導入方向（提案，未實作）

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
- 此文件只記錄選定方向及本次外部同步證據，不是實作授權、上線驗收或全自動行程／郵件管理的授權。

## 6. 相關既有文件

- [Product Vision](ProductVision.md)
- [Operating Model](OperatingModel.md)
- [Quality Bar](QualityBar.md)
- [Roadmap](Roadmap.md)
- [本機 Schedule Core 交付紀錄](../agent-runs/kuro-local-schedule-core/Progress.md)
- [本機 Schedule Core contract](../agent-runs/kuro-local-schedule-core/Contract.md)
- [Runtime Architecture](../architecture/RuntimeArchitecture.md)
