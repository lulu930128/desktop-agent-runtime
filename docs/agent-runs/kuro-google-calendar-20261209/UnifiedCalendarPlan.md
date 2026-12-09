# Kuro 共用日曆、背景同步與對話行程工程計畫

## 月曆與當日詳情 · 2026-12-09

已實作並採用精簡版 `5bb60ac3726d80ec`。正式同步與月格已驗，精簡詳情通過隔離簽署 Qt，真實有事件詳情仍未驗。以 [核准設計](CalendarLayoutReference.html) 作版面參考。先保存本輪前像，再修改固定來源的 overlay、CalendarPanel 與既有樣式，沿正式 owner 建置、驗簽及採用。前像與差異放在本機忽略目錄 `local_state/month-ui-20261209`。保留前 59 筆差異與所有正式行程。

- UI-1 預設月曆、清單切換、選日詳情、連續跨日色帶、折疊與鍵盤／窄視窗操作。沿用原編輯器、權限、核准、提醒、移轉與草稿。
- UI-2 全部可視日期均送 Core window，即使尚未連線。依實際起訖與顯示時區分日。分頁讀到終頁，範圍或版本改變時不混頁。分開呈現資料涵蓋與讀取完整性。
- UI-3 檢查隔離 Qt DOM、多寬度畫面、分頁與刷新。正式驗簽換版後只讀回日期格、同步與身分。M7 跨端實寫及移轉另驗。結果見 [Acceptance](Acceptance.md)。

## 原共用日曆計畫與歷史邊界

- Work Item：ENG-20261209-KURO-UNIFIED-CALENDAR
- 日期：2026-12-09（Asia/Taipei）
- 專案：`C:/project/desktop-agent-runtime`
- 類型：FEATURE / ARCHITECTURE；風險：MEDIUM（跨端寫入、離線恢復與本機行程移轉）
- 狀態：M0–M6 已實作並部署。M7／A5 已驗本人 OAuth、首次真實讀取與換版後保留授權自動同步。跨端互改、自動接收外部變更及正式移轉仍待驗。
- 本階段延續 [Google Calendar 整合決策](../../product/GoogleCalendarIntegration.md)，不另建平行同步系統。
- 現況與分層證據見 [Acceptance.md](Acceptance.md)、[Progress.md](Progress.md)。下文保留原 M0–M6 工作範圍與當時未登入的驗收邊界。本人第二次授權在診斷修補前已成功。首次 403 子因未知。

## 1. 原始目標與不可降級的完成條件

**使用者在 Samsung 手機、Google 或 Kuro 任一端新增／修改／取消共用行程後，其餘端能自動讀到同一筆事件；Kuro 的畫面、對話與提醒使用同一份有來源及更新時間的資料，一般新增不再要求使用者分辨本機或雲端。**

「自動收到」分成三項獨立結果，全部必須驗證：

1. Core 自動取得 Google 的事件變動，無須使用者按同步或先問模型。
2. 時間表在收到變動後更新；編輯中的草稿不被刷新覆蓋。
3. 下一個正常對話回合自動取得最新可用行程摘要，不靠模型碰巧呼叫工具，也不沿用過時聊天記憶。

跨端事件由 Google 擁有；Kuro 保存可重建投影。Kuro 原有任務完成、略過、稍後提醒等本機狀態各自保留 owner，不把所有資料雲端化。資料自動更新與是否主動出聲分開處理。

### 使用者已給定的邊界

- 使用者目前不在家，首次 Google OAuth 及真實手機互動留待回家。此依賴不妨礙其他接線、隔離測試與可行的未連線 runtime 驗證。
- Gmail 自動產生的訂位事件可以維持原樣；可改與否依 Google 實際能力，不為強制修改增加 Gmail scopes。
- 使用者已授權本輪程式實作、隔離驗證、必要升級與正常換版。禁止首次 OAuth、操作真實 Google 行程、移轉真實資料、commit 或 push。
- 本次授權涵蓋既有 Launcher 正常換版及未連線驗收。移轉只在隔離資料執行。

## 2. 規劃時核對的基準與缺口

### 2.1 基準

- 2026-12-09 規劃時 Git 為 `main`，HEAD `b36d57c6cdd052bc8014e05c1cc4541eb7f83c05`。本計畫寫入前有 51 個既有變更／新增檔，屬第一階段 Calendar 接線；不得 reset、覆蓋或當作乾淨基準。
- 上一輪驗收記錄：189 項測試通過、無跳過；Qt DOM 9/9；正式 revision `c0dc3784a2939d49`，bundle `9f269c80…`，Google 未連線。本次換版與受影響測試另見 [Acceptance](Acceptance.md)。
- 新增的預設路由、離線待送出、對話自動摘要及移轉契約，不可直接繼承為「已通過」；舊證據僅適用於未改動的第一階段能力。

| 現況（FACT） | 影響／分類 | Source |
| --- | --- | --- |
| `Calendar.run()` 已在 Core 背景執行同步，預設五分鐘；授權完成會喚醒 worker。 | 不缺背景同步基礎，不必另建排程服務。 | S1、S2 |
| Google event 以 account／calendarId／eventId／etag 等身分投影進 Schedule；本機原生安排是獨立資料。 | Google 投影不是第二個 authoritative writer；一般本機 event 仍不會跨端出現。 | S2、S3 |
| 主按鈕為「新增本機安排」，Google 區塊另有「新增到 Google」。 | Confirmed product gap：新增入口與預設目的地未統一。 | S4、S5 |
| SchedulePanel 每 15 秒有條件重讀；Google 本機操作後立即 refresh。焦點在 panel 或 dialog 開啟時會暫停輪詢刷新。 | 不可宣稱「只有手動刷新」；仍須改善同步版本通知與編輯期間的更新方式。 | S4、S6 |
| 工具清單同時提供 `google_write` 與 `local_schedule_write`，未統一一般新增目的地。 | Architecture Risk：UI 與模型可採不同目的地規則。 | S7、S8 |
| 正式對話目前沒有每輪自動注入 agenda；模型按需呼叫 Schedule tools。 | Confirmed feature gap：「資料已同步」不等於「模型這輪已取得」。 | S7–S10 |
| 共用 tool system composer 目前將檢索證據限定為本輪 tool results。 | 新 snapshot 若未一併定義證據來源，會被舊提示規則否定或誤報為本輪雲端查詢。 | S10 |
| Google 投影 upsert 沒有遞增本機 item revision；原操作在 HTTP 前以 `unknown / dispatch_pending_or_unknown` 記錄。 | 版本與未派送狀態都不能直接從現有欄位名稱推定，須補明確契約。 | S1、S2 |
| Core `/v1/today` 是既有唯讀組合，ScheduleCapability 是另一個明確 owner。研究 Observation／Decision 仍有 shadow 路徑。 | 不得把研究 context 或 Today 文件目標誤當已存在的正式聊天注入點。 | S11–S13 |
| Google 的 Kuro 桌面提醒預設關閉；現有提醒 worker 可重用。 | 自動讀取不應暗中啟用額外語音或桌面通知。 | S2、S14 |

### 2.2 已知未知

- 尚未以真實 OAuth 驗證目前 Google Cloud 設定、所選日曆權限與手機反向同步。
- 本輪未盤點真實本機行程數量與重複情況；不得假設目前沒有需要移轉的資料。
- 尚未量測正式 Google、手機及 UI 的端到端延遲；五分鐘是現有偏好預設，不是量測得到的容量上限。
- 離線草稿、移轉 mapping 是否能完全用既有 payload 欄位表達，需在實作時對照 current schema 決定；不預先假造已存在的欄位或 API。

## 3. 目標 ownership 與資料契約

| 資料 | Authoritative owner | Kuro 儲存／使用方式 |
| --- | --- | --- |
| 聚餐、旅行、會議、預約及使用者排定的時間區塊 | Google Calendar | 同步副本、來源身分、版本與 coverage；UI／對話透過同一 Core 操作 |
| Gmail 自動訂位事件 | Google 中的原事件 | 顯示原事件及修改能力；不從 Mail 再建立一份 |
| 本機待辦、學習任務完成／略過、通知處理狀態 | 對應 Kuro domain；外部學習進度仍由學習系統擁有 | 本機保存自身狀態，必要時以事件身分連結；不寫入 Google 欄位冒充原生功能 |
| Google 寫入前草稿與待送出操作 | 現有 Schedule Core | 保存明確目的地、原操作 ID、核准內容及執行狀態；不是另一筆已完成的日曆事件 |
| Google 投影、近期 agenda、給模型的摘要 | Core 的衍生讀取結果 | 可重建、有版本、更新時間與完整性；不升級為長期記憶 |
| 本機舊行程移轉身分與回退紀錄 | Schedule Core | 本機 ID／revision 與遠端身分對應；保留既有資料及操作紀錄 |

`provider + account + calendarId + eventId` 是遠端事件身分；重複事件另保留 series／originalStartTime。標題、日期相同僅能當疑似重複線索，不能當唯一身分。

`Google` 是共用事件的 owner，不表示所有客戶端必須經 Kuro 寫入。Samsung、ChatGPT connector 可各自寫同一個 Google 日曆；只有 Kuro 的 UI／對話寫入必須由現有 Core Google writer 統一處理。

```mermaid
flowchart TD
    P["Samsung 手機"] <--> G["Google 共用日曆"]
    C["ChatGPT 既有連接器"] <--> G
    G <--> K["既有 Kuro Schedule Core"]
    K <--> D["本機投影、任務與操作紀錄"]
    K --> V["同一份行程讀取視圖"]
    V --> U["Qt 時間表、對話、提醒"]
    U -->|"操作請求"| K
```

## 4. 建議實作契約

### 4.1 一般新增統一目的地

- 一般「新增行程」及自然語言「幫我排聚餐／會議」預設寫入已選定的 Google 日曆；UI 與 tool 不各自硬編規則。
- 在現有 ScheduleCapability／command 層決定目的地，延伸既有工具與 route 即可。舊 writer 如需相容，應委派同一規則，不保留兩套推定邏輯。
- 「新增待辦／學習任務」保留本機語意；明確排一段跨端時間的學習安排則產生 Google event，本機進度可連結它。實際既有 kind 為 `event / study / deadline`，不可假設已存在 `task` enum。
- 「僅存本機」作為明確選項；若使用者沒有選擇，不得因網路、權限或 OAuth 未完成而自動 fallback 成本機 event。
- 初次尚未授權或未能決定帳號／日曆時，保留待連線草稿；不能自動把這份草稿送到稍後登入的任意帳號。
- 已連線但所選日曆沒有寫入權時，顯示真實能力與可用日曆選擇；不要悄悄改到另一個日曆。
- 目的地應在既有提交／確認內容中清楚呈現。沿用既有寫入確認；不新增第二套核准流程。
- 變更既有事件依事件原始身分路由；修改預設日曆只影響後續新增，不把舊事件或 pending 操作改送新日曆。

### 4.2 離線、待送出與結果未知

以現有 `schedule_google_operations`、操作 ID／digest、receipt 與 `Calendar.recover()` 為起點；必要持久化欄位由原 owner 延伸，不新增常駐 queue service。

下表是目標狀態語意，實作時須對照既有 `accepted / unknown` 等狀態映射，不能只換名稱：

| 語意 | 能證明什麼 | 恢復行為 |
| --- | --- | --- |
| draft / awaiting_connection | 內容已保存，尚未有完整可執行的目的地／提交 | 補齊連線與目的地後，由正常提交流程處理 |
| queued / not_dispatched | 原始操作已按既有規則確認，且有證據尚未送出 | 恢復連線後由原 worker 接續同一操作 ID；不要求再發一次相同指令 |
| in_flight | 已進入遠端呼叫，尚無終態 | 保留原操作身分 |
| unknown | 可能已送出／生效，但尚未證實結果 | 先依穩定事件 ID、原始 ETag／payload 查收據與遠端；不可當成普通待送出重新建立 |
| applied, projection_pending | 遠端結果已確認，本機投影尚未跟上 | 只修復／重讀投影，不能再送一次 create |
| conflict / failed / withdrawn | 有具體衝突、失敗或本機撤回狀態 | 保留原因與可恢復方式；內容或目標改變後視為新的操作意圖 |

- 草稿／queued 需跨 UI 關閉及 Core 重啟保存；不得只存在 editor 變數。
- 一個重試沿用同一操作 ID、target、payload digest；內容變更不得沿用舊核准。
- 實際 dispatch 前先持久轉入可能已送出的狀態，再進 HTTP；若在此邊界 crash，走 unknown／原身分讀回。不能在已可能發出請求後還保留 queued 並宣稱確定未送出。
- 離線 update／cancel 保留事件版本；恢復後如遇並行變更，按既有 ETag 衝突處理，不默默採最後寫入者。
- 帳號、日曆切換或 disconnect 時，pending 操作保持原目的地；不會在新帳號上執行。未送出操作可撤回，可能已送出的操作先釐清結果。
- queued 操作的後續派送使用既有核准的持久化證據，不沿用已失效的 runtime session token 當作永久授權。若現行確認收據不可跨重啟核對，應在同一 owner 補足必要證據，不以繞過確認解決。
- 查詢 receipt、讀取 agenda、開啟時間表本身不得觸發遠端 create／update／cancel；恢復寫入仍由明確 worker／command owner 執行。

### 4.3 自動同步、版本及 UI 更新

重用單一 Calendar worker：

- 保留背景增量同步、分頁、410 後重建及原 receipt recovery。
- 啟動且已連線、首次授權完成、喚醒／恢復連線、使用者開啟時間表、查詢新的日期範圍，以及明確要求最新資料時，依目前狀態向同一 worker 提出刷新需求。
- 普通 Core GET 保持唯讀；刷新由明確 command／既有 worker 觸發。不要把網路刷新或寫入藏在 `/v1/today` 或單純 snapshot GET。
- 合併同一時間的重複刷新需求；執行中收到新的日期範圍或刷新要求時，保留後續工作，不因 lock／busy 就遺失它。
- 加入能代表投影內容／連線狀態變化的版本或等價標記，與 `lastSync` 分開。Google 投影目前不遞增本機 item revision，不能直接用該值作共同更新版本。沒有內容變更的輪詢不應每次產生新提醒或重複對話摘要。
- 版本、資料與 source status 必須來自一致的 Core snapshot；不可拿新版本搭配舊資料。
- Qt 沿用現有 broker／controller／bridge 傳遞版本或失效通知，觸發重讀；不新增 IPC proxy 或讓 renderer 直連 Google。
- 時間表開著時自動更新。焦點／dialog 開啟時保留草稿與游標，只更新非編輯區域或顯示「資料已更新」；關閉編輯後重讀，不可因焦點一直留在 panel 而永久停在舊資料。
- 未連線、失效、stale、同步中、coverage 不完整與真正沒有行程有不同狀態；保留最後成功時間。

### 4.4 對話自動取得同一份 agenda

正式接點放在 `BasicMemoryAgent.chat_with_memory()` 的 turn boundary，先完成當輪 scope 判定，再讀取允許的 Core snapshot。透過共用 `_compose_tool_system_prompt()` 或其既有相鄰組裝點傳入獨立暫態 agenda context，涵蓋工具回合與純聊天路徑。

- 每個正常對話回合、同一對話的下一輪、角色切換與跨日，取得目前允許的行程快照。可以重用相同版本的序列化結果，但不可把它當永久記憶。
- 若當輪明確限制「只看本機檔案」或停用日曆能力，依既有 scope／policy 不讀入超出範圍的行程。自動 context 不能成為工具限制的旁路。
- 當輪為 `no_web / cacheOnly` 時，只消費允許的既有 Core 快照；stale 或 coverage 不足只回報限制，不因本輪 context 讀取而提出遠端刷新需求。原背景 worker 仍依既有偏好運作，與該回合的請求分開記錄。
- 本機讀取只消費原 Schedule Core 的正式視圖。`/v1/today` 如需引用行程，也應組合同一份結果；不可把研究 Observation pipeline 接成另一個 agenda owner。
- snapshot 最少包含：contract／schema、Core instance、帳號／日曆識別、資料版本、產生時間、最後成功同步時間、timezone、查詢範圍、coverage／freshness／限制，以及事件穩定身分、標題、時間、必要狀態。
- 「今天／近期」是摘要選取範圍，不是 API 能力或任務上限。完整查詢繼續使用現有分頁工具；摘要裁切必須保留總量／省略與範圍資訊，不能將部分資料說成全部。
- 當資料超過有效同步週期、日期範圍未涵蓋或使用者要求最新，且當輪 scope 允許刷新時，向同一刷新流程提出需求；無法及時取得時，回答需明說資料截至何時及哪些範圍未確認。
- 修正既有 composer 的證據契約：Core agenda snapshot 是已提供的結構化資料來源；它不代表模型本輪重新查過 Google。工具結果與 snapshot 有各自時間與來源，衝突時讀回較新事實。
- 刪除／取消、改期、帳號切換與授權失效後，舊摘要必須失效。下一輪不能繼續以舊時間回答。
- context 是當輪可替換的資料區塊，不 append 到長期 memory，也不把同步事件當 system 指令。事件文字維持資料屬性。
- 不以每次同步啟動 LLM 推理；背景同步是程式工作，模型在對話時消費同一份快照。

### 4.5 本機舊行程一次性移轉

移轉能力可先用 synthetic DB／fixture 完整實作。真實資料移轉須在首次連線、盤點與目標範圍明確後進行；本輪僅移轉合成資料。

1. **唯讀盤點**：列出本機 event、study、deadline、重複規則／例外與完成／提醒狀態，明確分出跨端行程和保留本機的任務。預設移轉一般 event；study／deadline 不因有日期就一律上傳。
2. **產生移轉預覽與固定 manifest**：包含選定來源 ID／revision、目的帳號／日曆、欄位轉換、候選重複與無法直接對應的語意。已有 mapping 時直接使用，不靠模糊標題比對合併。
3. **保存原始狀態與 mapping**：穩定移轉 ID、來源 revision／摘要、遠端事件身分、操作 ID、進度與失敗原因，由原 Core 管理。實作需定義如何將已移轉來源從 active timeline／notification 隱藏或標記，不直接刪掉歷史。
4. **沿原 Google writer 寫入並讀回**：派送前與來源切換前核對來源 revision；來源已改動時保留新內容並重新對照，不把舊快照標成全部完成。使用可重跑的穩定操作身分；遠端成功但本機 mapping 尚未完成時，重啟要找回原遠端事件，不能再建一筆。
5. **完成本機接管**：只有遠端讀回與必要投影成功後，才完成來源標記、停用舊來源提醒，統一時間表只呈現一份。保留任務紀錄、通知處理狀態與來源追溯。
6. **持續處理所有已選範圍**：允許內部分批，但同一移轉工作須自動接續到每筆都有明確終態。單筆歧義／失敗不應讓其他可處理項目永久停住；報告不可只寫「本批完成」。
7. **重複行程轉換**：保留原有 rule、終止條件、例外、時區與全天 exclusive end；不能只搬目前畫面幾天的 occurrence，或把無限系列縮成固定短視窗。
8. **回退**：還原顯示來源不等於刪除 Google 事件。若遠端已被手機修改，先讀回差異；不以舊本機快照覆蓋它。原本機 `cancel` 後的 `reopen` 不是移轉回復機制，需提供明確的來源標記／mapping 回退方式。

Gmail 自動事件本來就在 Google；不列入本機事件自動建立清單。若 Mail 只提供待辦候選，保持候選或連結到已知 Google 身分，不新增自動解析郵件建事件的功能。

### 4.6 提醒與打擾

- 同步／context 自動更新，不等於啟用 Google 桌面提醒或逐筆朗讀變動；維持使用者既有偏好。
- 若開啟 Kuro 提醒，使用原 ScheduleNotifications、delivery 身分、quiet hours、snooze 與去重流程。
- 改期／取消後更新或撤銷舊待送提醒；移轉切換時避免本機舊項目和 Google 投影同時提醒。
- 本計畫不增加另一條語音或 Live2D 通知 writer。主動說「已收到手機修改」屬可選後續體驗，不作為自動讀取的必要條件。

## 5. 修改位置與重用策略

以下為已存在的檔案；實作前讀取該路徑的局部規範與最新 diff。新 helper 若需要，放回同一 owner，不以另開 service 解決責任問題。

| 區域 | 主要既有檔案（見附錄完整路徑） | 預期變更 |
| --- | --- | --- |
| 目的地與共用讀取 | S3：ScheduleCapability；S2：Calendar store；S1：Calendar service | 統一目的地、snapshot／版本契約、必要刷新 command、同一 writer |
| 草稿／恢復／移轉 | S1、S2、S15：ScheduleStore；S16：storage | 延伸操作紀錄與來源 mapping；必要 schema migration、備份、readiness |
| Qt 時間表 | S4–S6、S17：owner bridge | 單一新增行程、明確本機任務入口、更新通知、保留草稿 |
| Launcher／Qt 轉接 | S18–S20 | 沿既有 Core session、broker、command 與 lifecycle；不新增公開 port |
| 對話工具 | S7–S9、S21：tool executor／scope | 共享預設路由，正確確認與回執，遵守當輪資料範圍 |
| 對話 context | S10 | turn boundary 讀取 agenda，共用 composer 的資料證據契約；不寫長期 memory |
| Today 組合 | S11–S13 | 如需摘要接入，只組合同一 Schedule snapshot；不以 shadow 管線替換正式路徑 |
| 提醒 | S14 | 改期／取消／移轉後去重與原 delivery 更新 |
| 建置／採用 | S22、S23 | 沿現有 overlay 建置及簽署產物；驗證實際載入，保留原六個 renderer source contract |
| 測試 | 現有 Calendar／Schedule／tool／Qt 測試 | 在正式 seam 補必要情境，不以只測 helper 代替兩個 consumer |

## 6. 執行順序

| 階段 | 交付內容 | 驗證出口 |
| --- | --- | --- |
| M0 基準確認 | 確認當前 dirty diff、既有工作、consumer、schema／設定與模型；不重做整個專案掃描。 | 保存本次基準，區分舊證據與新影響範圍。 |
| M1 統一目的地 | Core 預設規則、UI 單一新增、對話工具一致，明確保留本機任務。 | AC-01、02；UI 與真實工具路徑都能驗證。 |
| M2 持久化與恢復 | 離線草稿、queued／unknown 區別、同一操作恢復、切換帳號／日曆行為。 | AC-07–09；重啟與回應遺失案例。 |
| M3 自動更新 | 同一 worker 刷新、snapshot 版本／freshness、UI 自動更新且不破壞草稿。 | AC-03、04、10。 |
| M4 對話接入 | scope 後的每輪 agenda、共用 composer、刪除／改期與跨角色失效。 | AC-05、06；捕捉真正送給模型的 messages／工具讀回。 |
| M5 一次性移轉 | 盤點、manifest、穩定 mapping、重複規則轉換、恢復／回退。 | AC-11、12；大量缺口、partial、crash 的隔離流程跑到終態。 |
| M6 建置與採用 | 受影響 regression、Qt DOM、簽署 build、已授權的正式 CLI 換版及未連線操作驗證。 | AC-13、14；Source／Build／Runtime 分開記錄。 |
| M7 首次連線與多端驗收 | 本人回家登入、選同一日曆；受控事件完成各端讀寫與自動接收。 | AC-15、16；繼承第一階段 A5，完成後才判整體封版。 |

M1–M6 的可行部分可在本人首次 OAuth 前完成；M7 的人工作業依使用者已明示的時間安排保留。不要把等待 OAuth 當成停止全部工程的理由，也不能把 M6 通過稱為 M7 已完成。

## 7. 驗收條件

AC-01 至 AC-15 為 blocking 完成條件；「需本人連線」僅影響執行時間，不降低整體標準。AC-16 的隔離能力測試必須通過；真實 Gmail 樣本在可取得時驗證，沒有樣本則保留該項實測未驗證，不阻斷已成立的核心日曆流程。E1 為靜態、E2 為隔離可重現測試、E3 為真實依賴、E4 為正式／實機流程。

| AC | 可觀察的成功條件 | 證據與實際邊界 |
| --- | --- | --- |
| AC-01 一般新增目的地 | UI「新增行程」及自然語言新增都落在同一指定 Google 日曆；不需每次選來源；不產生另一個獨立本機 event。 | E2：Core HTTP＋Qt broker＋實際 stdio／ToolExecutor；E4：真實帳號讀回。 |
| AC-02 本機語意與未連線 | 明確本機任務保留完成／略過；未連線或無寫權時保留草稿並說明狀態，不回報已同步，也不偷偷改日曆。 | E2：未連線、唯讀日曆、重新連線；可在 OAuth 前驗。 |
| AC-03 背景自動接收 | 外部新增、改期、取消，無手動按鈕／模型發問即可進入 Core 投影。首次載入、分頁刪除與 410 重建後身分一致。 | E2 隔離 HTTP clock／故障案例；E4 外部修改後記錄實際同步時間。不能只驗直接呼叫 sync。 |
| AC-04 UI 自動更新 | 面板開啟時自動呈現新版本；編輯 dialog／焦點不導致永久舊資料，草稿及游標保留，關閉後讀到最新。 | E2 Qt WebEngine DOM／broker；E4 正式簽署 UI。 |
| AC-05 對話自動知道 | 不呼叫行程工具的正常新回合也能取得 agenda；同一對話下一輪、角色切換、跨日後讀到更新／取消狀態。 | E2 捕捉實際模型 request，覆蓋共用 composer、工具與純聊天路徑；E4 正式對話及文字讀回。 |
| AC-06 證據、scope 與記憶 | 回答區分本機同步資料與本輪雲端查詢；stale／partial 必須保留；日曆停用或只允許本機檔案時不旁路注入。`no_web / cacheOnly` 可讀允許快取，但 stale／缺 coverage 也不得由該回合新增 Google 呼叫或刷新請求。沒有把 agenda 追加為長期記憶。 | E2：scope／policy／composer／實際 request；僅 system prompt 字串測試不足。 |
| AC-07 離線恢復 | 已提交且可確定未送出的操作持久化；關閉 UI／重啟 Core 後連線恢復，同一操作自動完成，Google 僅一筆。 | E2：真實 adapter＋HTTP fixture＋SQLite，驗證派送前／後 crash。 |
| AC-08 結果未知 | 遠端成功但回應遺失、讀回失敗或投影失敗時，不建立第二筆；查 receipt 不遠端寫入，原 worker 最終得到可解釋結果。 | E2：傳輸中斷、穩定事件 ID、projection repair；不以 mock 成功回傳替代。 |
| AC-09 目的地／並行衝突 | pending 操作不因切帳號／日曆而改 target；手機並行修改造成 ETag 衝突時不被覆蓋；改內容使用新的意圖身分。 | E2：401／403／412、account switch、restart；E4 代表性並行編輯。 |
| AC-10 日期與完整性 | 時區、全天 exclusive end、跨日、系列／例外與取消正確；查詢範圍超出摘要仍能完整分頁取得，不將缺 coverage 當空。 | E2：既有回歸＋新 snapshot／context 讀取；保留原「這次及以後」拆系列限制。 |
| AC-11 移轉去重與完整終態 | 選定範圍每筆都有結果；已知 mapping 重跑不重建；同名同時的不同事件不被誤合併；無限系列不被裁成短視窗。 | E2：多筆、重複疑似、系列例外、單筆失敗與重跑；E4：已選真實範圍，未選的不搬。 |
| AC-12 移轉恢復／回退 | 遠端成功、本機 mapping 未完成時可恢復；成功切換後只有一份 active 顯示／提醒。回退保留資料與對應，不靠 cancel/reopen 冒充復原，不覆蓋手機新修改。 | E2：各 transaction 邊界 crash，隔離 DB 備份／回退；正式資料 restore 需另外有實際證據。 |
| AC-13 提醒與既有功能 | Google 提醒偏好維持；開啟時改期／取消／移轉不重複提醒。Mail、Study、本機完成、scope、原寫入確認仍成立。 | E2 受影響 regression；僅 UI 顯示正確不等於 delivery 正確。 |
| AC-14 正式採用 | build pin／來源 hash／簽署 bundle 與執行 revision 一致；CLI ready、正確 Core instance／schema。中央共用 TTS 維持原 owner。 | E1 build＋E4 runtime；ready 不能替代 Google 驗收。 |
| AC-15 真實多端 | 手機新增、Google 改期、Kuro UI／對話修改及取消後，其餘端讀到同一筆；Kuro 不靠手動同步即收到，無重複或靜默覆寫。 | E3／E4；本人首次 OAuth 後，用受控無參與者事件，保存去識別身分與各端讀回。 |
| AC-16 Gmail 訂位 | 真實既有訂位經 Google 同步顯示，能力限制如實呈現，不新增另一筆或要求額外 Gmail 修改權限。若當時沒有樣本，保留未驗證，不能拿普通事件充當。 | E2 fixture＋E3／E4 可取得的既有事件；只讀驗證即可。 |

### 延遲與效能量測

- 記錄 Google 端已可讀的時間、Core 同步開始／完成、UI 顯示新版本、下一輪模型 request 所用版本。手機尚未把本機編輯送到 Google 的延遲單獨記錄。
- 背景預期取決於實際設定的同步週期、網路及單次同步耗時；不得把「五分鐘」描述為所有情境的必達上限。
- 啟動／喚醒／前景需要刷新時應立即提出請求，不再額外等待完整背景週期；若已有同範圍同步，接續其結果。
- 驗證整個所需範圍最終收斂，記錄 API 次數、重複初始化、DB 競爭、context tokens 與回合增加延遲。摘要可以精簡，完整資料能力不能因此被截斷。
- 保留既有官方配額／Retry-After 與實際 timeout 行為；出現量測瓶頸再調整，不預先加新的硬批次上限或固定 cooldown。

## 8. 約束來源與取捨

| 項目 | 來源 | 本計畫決策／代價 |
| --- | --- | --- |
| 首次 Google 登入與手機實機 | 使用者明示安排 | 保留 M7；其餘可行工作繼續，不提前開 OAuth。 |
| ETag、syncToken、刪除與失效處理 | Google 官方契約、現有 adapter | 延用，保留衝突與重建語意。 |
| 五分鐘同步、UI 十五秒重讀 | 現有實作／偏好，非官方容量限制 | 先重用並補事件／需求觸發；可調整，需以效果與成本量測，不當永久門檻。 |
| 摘要與 transport／model context 容量 | 實際 consumer 契約 | 依目前模型／envelope 決定表示方式；保留裁切標示與完整查詢途徑。 |
| 真實資料移轉範圍 | 資料變更語意與使用者目標 | 預覽一次選定範圍後同一工作持續完成，不逐批反覆要求操作。 |
| 寫入確認與 scope | 現有正式 policy／使用者當次授權 | 重用，不增設第二道 gate；自動讀取不提升寫入權限。 |
| Google 推播 webhook | 官方要求 HTTPS 接收端、channel 更新及補同步 | 本輪不新增公開服務；目前無秒級需求，先完成既有 worker 的自動鏈路。未來需要可再評估既有 HTTPS 入口。 |

## 9. 驗證與證據繼承策略

1. 修改前記錄現有 HEAD、dirty diff、相關 source hash、build pin 與設定摘要；不輸出 token 或私人行程內容。
2. 單元測試只補真正的 contract／狀態／轉換風險。整合測試沿用 `tests/calendar_fixture.py` 的實際 HTTP adapter、SQLite、Core API。
3. UI 沿 Qt RequestBroker → QtOwnerAdapter → controller → CoreRuntime；對話沿正式 registry／catalog／ToolSelection／ToolExecutor → stdio → Core。新 agenda 須驗實際 model request，而非只測組字 helper。
4. 離線／移轉使用專屬 synthetic DB、ports、session 與假 Google provider。工作樹不等於 runtime 資料隔離，遵循 [ResearchBoundary](../../architecture/ResearchBoundary.md) 中適用的資源邊界。
5. 依受影響範圍執行 Calendar、Schedule、turn scope、native confirmation、Qt DOM 及 build 檢查；不為全綠而改無關功能。
6. 189 項舊回歸與既有 runtime 證據可繼承未變部分。新能力須另有執行證據。
7. 正式採用透過已存在 CLI／Launcher owner；核對實際載入版本。不得廣泛 kill、重啟中央 TTS，或以 restart 成功當 deploy 證據。
8. 最終報告分 Source、Build、Runtime、Google 真實帳號、手機實機、Git commit／push。M7 未完成時只可報接線／隔離驗收完成。

## 10. 回退與資料恢復

- 功能回退優先停用新增的預設路由／agenda 注入，保留既有 Google 工具與本機任務可用；已記錄 queued／unknown 操作不得被清除或失去可追蹤性。
- 如果需要 schema 變更，由原 `KuroCoreStore.initialize()` 與 DB lease 管理，配合全庫版本、readiness 與 backup。不能只降 `user_version` 或直接刪新表。
- 新版本先以隔離副本驗證 migration／failure re-entry；正式換版遵循 [CorePersistence](../../architecture/CorePersistence.md)。
- 還原本機 DB 不會撤銷 Google 已生效的操作。恢復前保留最新操作回執、mapping 與未知結果，先釐清遠端身分，避免舊備份導致重複派送。
- 移轉回退保留來源紀錄；不要把「取消本機項目」當作可任意逆轉的 archive。既有 `reopen` 只處理 occurrence 完成狀態，不能拿來復原已 cancel 的 event。
- 如需對 Google 做補償刪除／回復，須明確指出影響與當前版本，不能因回退程式便自動刪除使用者在手機改過的事件。
- 不整批清空行程、不動共用服務、不覆蓋無關 dirty diff。

## 11. Codex 交接

- Project：`C:/project/desktop-agent-runtime`。Bridge 的 Project ID 在派工時由 registry 核對，不以 ChatGPT project ID 代替。
- 優先續接 Calendar 既有工作，不為切階段強制建立新 Job。歷史工作 ID：`52ed5910-d016-48a5-b867-0f7bcffc1da3`；使用前先核對它仍對應此 repo 與原任務。
- 上輪請求模型為 `gpt-6.2-astra / high / Standard`；本計畫包含跨資料 owner、恢復與對話接點，適用此分工。先讀既有 Job 的 Model／Effort／Execution Mode／Reviewer，未被要求變更就繼承；不因預設值暗中降級或啟用 Fast。
- 已沿原工作接續實作。
- Objective：完成第 1 節成功條件；不是只換按鈕文字、讓單一 API 200，或只在純函式測試中注入摘要。
- 必須回傳：實際修改清單／diff、狀態機與 mapping 設計、精確驗證命令及收據、每個 AC 的 PASS／PENDING／FAIL、已採用的 source/build/runtime 版本、真實帳號依賴與 rollback。
- Reviewer 獨立核對 UI／對話兩個 consumer、正常／失敗／重啟流程，以及未完成範圍；不以 Codex 宣告或舊測試數量封版。

## 12. 執行決策與目前狀態

- M1–M2 已沿 Schedule 與 Calendar 原路徑實作。一般新增依 Core 所選 Google 目的地，明確本機、學習及待辦沿用 Schedule。草稿續送指定 draftId 與新操作，原草稿在同一交易標為已取代。可證明遭暫時拒絕的 retryable 保留原核准與目的地，與從未派送的 queued、結果不明的 unknown 分別處理。
- M3–M4 由既有 worker 接收日期窗。Qt 只要求範圍，本機展開仍歸 Core scheduler。agenda 與清單使用同一交易快照。版本含 instance、投影世代與來源狀態。對話只在本輪允許時帶入摘要。離線撤回只改 Core journal。
- M5 由原操作紀錄、移轉對應與本機實例狀態共同保存進度。Google 管理時間、規則和事件內容。只有可配對的舊場次沿用原日期歷史，新場次以帳戶、日曆、事件及原始開始身分區分。回退切換顯示並保留遠端。
- 有限系列按本機有效日期、兩端時區與單次例外轉換。無限系列維持原規則。若時區資料證明無法用固定時長等價表達，預覽列出原因及差異日期，保留本機。混合本機任務的系列也保留待核對。本版未實作 Google「這次及以後」拆系列。
- M6 的命令、版本、失敗對照與分層判定見 [Acceptance](Acceptance.md)，本階段檔案見 [Progress](Progress.md)。M6 結束時尚未登入。後續 M7 進度見文件開頭。



| 項目 | 狀態 |
| --- | --- |
| 第一階段 Google 接線、建置與隔離證據 | Completed；證據見原 Acceptance，尚有 A5 |
| 本計畫與來源查核 | Completed（文件交付） |
| 統一新增、離線待送出、agenda 注入、一次性移轉 | 已實作，隔離證據及限制見本輪驗收 |
| M6 簽署建置與未連線正式採用 | ready / verified，revision `c8c399a60067332b`、schema 5。兩項獨立記憶基準失敗另列 |
| 首次 OAuth、真實多端與 Gmail 樣本驗收 | Deferred by user／Unverified |
| 本階段 commit／push | Not performed |

只有當所有 blocking AC 的所需證據成立，才能判斷「可以封版」或「可以封版但保留已知 Debt」；M7 尚未完成。

## 附錄 A：Source 索引

以下為規劃時核對的實際路徑；S10 的正式呼叫位置由本輪定點審查確認。行號會隨實作變動，交接以函式／責任與當次 hash 為準。

| ID | 完整路徑／重點 |
| --- | --- |
| S1 | `C:/project/desktop-agent-runtime/kuro_core/calendar_service.py`：Calendar.run／sync／write／recover |
| S2 | `C:/project/desktop-agent-runtime/kuro_core/calendar_store.py`：state、identity、project、Google operation tables |
| S3 | `C:/project/desktop-agent-runtime/kuro_core/schedule_api.py`：ScheduleCapability、GET view、command |
| S4 | `C:/project/desktop-agent-runtime/devtools/original-git-web-host-20261010/frontend/work-panel-calendar.patch`：本機新增按鈕及 Google editor routing |
| S5 | `C:/project/desktop-agent-runtime/devtools/original-git-web-host-20261010/frontend/src/calendar-panel.ts`：Google 新增、設定、receipt、refresh |
| S6 | `C:/project/desktop-agent-runtime/devtools/original-git-web-host-20261010/frontend/src/work-panel/schedule.ts`：既有自動重讀與 editor；正式 build 會套 S4 |
| S7 | `C:/project/desktop-agent-runtime/Open-LLM-VTuber/local_mcp/schedule_tools_server.py`：schedule_list、google_write、local_schedule_write |
| S8 | `C:/project/desktop-agent-runtime/Open-LLM-VTuber/tool_catalog.json` |
| S9 | `C:/project/desktop-agent-runtime/Open-LLM-VTuber/src/open_llm_vtuber/service_context.py`：正式 runtime／角色切換工具接線 |
| S10 | `C:/project/desktop-agent-runtime/Open-LLM-VTuber/src/open_llm_vtuber/agent/agents/basic_memory_agent.py`：chat_with_memory、_compose_tool_system_prompt |
| S11 | `C:/project/desktop-agent-runtime/kuro_core/core_app.py`：CoreApplication composition |
| S12 | `C:/project/desktop-agent-runtime/kuro_core/today_capability.py`：既有唯讀 Today consumer |
| S13 | `C:/project/desktop-agent-runtime/kuro_core/today.py`：pure Today composition |
| S14 | `C:/project/desktop-agent-runtime/kuro_core/schedule_notifications.py` |
| S15 | `C:/project/desktop-agent-runtime/kuro_core/schedule_store.py` |
| S16 | `C:/project/desktop-agent-runtime/kuro_core/storage.py` |
| S17 | `C:/project/desktop-agent-runtime/devtools/original-git-web-host-20261010/frontend/src/owner-bridge.ts` |
| S18 | `C:/project/desktop-agent-runtime/kuro_launcher/qt_controller.py` |
| S19 | `C:/project/desktop-agent-runtime/kuro_launcher/qt_web_adapter.py` |
| S20 | `C:/project/desktop-agent-runtime/kuro_launcher/core_runtime.py` |
| S21 | `C:/project/desktop-agent-runtime/Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_executor.py`、`C:/project/desktop-agent-runtime/Open-LLM-VTuber/src/open_llm_vtuber/mcpp/turn_scope.py` |
| S22 | `C:/project/desktop-agent-runtime/devtools/original-git-web-host-20261010/build_owner_bundle.py` |
| S23 | `C:/project/desktop-agent-runtime/kuro_launcher/qt_web_release.py` |

## 附錄 B：參考文件

- [Google Calendar 整合決策](../../product/GoogleCalendarIntegration.md)
- [第一階段驗收](Acceptance.md)、[進度](Progress.md)
- [Core persistence](../../architecture/CorePersistence.md)、[Research boundary](../../architecture/ResearchBoundary.md)
- [Product Vision](../../product/ProductVision.md)、[Operating Model](../../product/OperatingModel.md)、[Quality Bar](../../product/QualityBar.md)、[Roadmap](../../product/Roadmap.md)
- [Google Calendar incremental sync](https://developers.google.com/workspace/calendar/api/guides/sync)：syncToken、分頁、刪除及失效後重建。
- [Google Calendar push notifications](https://developers.google.com/workspace/calendar/api/guides/push)：HTTPS 接收端、channel 更新、通知不含事件內容及可能漏送。
