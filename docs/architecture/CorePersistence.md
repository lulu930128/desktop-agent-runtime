# Core persistence 與 migration 邊界

## Core 現行契約（2026-12-13）

本文件區分 Core 的行程資料庫和 Conversation Runtime 的[角色工作紀錄](#角色工作紀錄)。兩者的版本、備份和恢復程序各自獨立。

Core 保留單一 SQLite DB、固定 table namespace 與原 migration owner。正式預設路徑為 `${ROOT}/local_state/core/work.sqlite3`。全庫版本為 `PRAGMA user_version=5`，由 `kuro_core/storage.py` 的 `SCHEMA_VERSION` 定義。正式 Calendar 換版已經正常入口完成 v4 → v5。沒有批次移轉正式行程，也沒有演練正式 DB 還原。

`ScheduleCapability` 在服務啟動時取得 DB lease，再呼叫 initializer。ScheduleStore 每次連線檢查 schema 5。Launcher 的 Core readiness 核對受管 PID、instance、來源根目錄、process contract `kuro.core.api.v1` 與內層 `kuro.core.schedule.v1` 的 schema 5。API contract 版本與 DB 版本分開管理。

[正式驗收紀錄](../agent-runs/kuro-google-calendar-20261209/Acceptance.md)保存 revision `c8c399a60067332b`、Core instance、schema 5、唯讀 agenda、升級前備份及隔離重入證據。正式版本依原 initializer、readiness 與 API 回證，未直接逐表稽核正式 SQLite。

### G0–G8 歷史邊界

G0–G8 當時只調整邏輯責任，沒有拆庫、搬檔、新增 schema 或對正式 DB 執行 migration。這項紀錄限於該階段，後續 Calendar 已有正式升級。

Core Work／Attention／Today 已接管 `/v1/today`，使用 bounded handoff 的 in-memory projection。該階段沒有新增 TaskStore、Today table 或正式 Observation ingest。Core GET 不 refresh、不呼叫 `KuroCoreStore.ingest()`。Mail writer 仍屬明確 producer，Study snapshot 由學習 domain 維護。Electron briefing-store 已退出正式資料來源，當時未讀取、遷移或刪除既有 private userData。

## Table 與 migration owner

| 階段 | Owner／入口 | Tables／責任 | 正式依賴 |
| --- | --- | --- | --- |
| 0 → 1 | `storage.KuroCoreStore.initialize()` | `observations`、`decision_traces`、相關 indexes | 新 DB bootstrap；table 存在不等於 Observation 已採用 |
| 1 → 2 | `schedule_store.migrate_schedule()` | `schedule_items`、`schedule_occurrences`、`schedule_revisions`、`schedule_mutations`、`schedule_notification_deliveries` | 正式 Schedule state、audit／revision、idempotency |
| 2 → 3 | `schedule_notifications.migrate_notifications()` | delivery lease／snooze 等 columns；`schedule_preferences`、`schedule_notification_audit` | 正式 notification scheduler／delivery |
| 3 → 4 | `calendar_store.migrate_calendar()` | `schedule_google_state`、`schedule_google_events`、`schedule_google_operations` | Google 同步游標、投影來源、持久化原操作與回執。OAuth 憑證獨立於 DB |
| 4 → 5 | `calendar_store.migrate_calendar()` | `schedule_transfers`、`schedule_instance_metadata`、`schedule_generation`、唯一索引、版本 triggers 與 `schedule_visible` view | 移轉對應、每場本機狀態、快照版本及顯示／提醒來源 |
| 全部編排 | `storage.KuroCoreStore.initialize()` | 版本檢查 → v1 → v2 → v3 → v4 → v5，拒絕較新 schema | `ScheduleCapability.__init__()` 在 service DB lease 內呼叫；`CoreApplication` 只負責 composition |

ScheduleStore 的 read 使用既有 DB 的 `mode=ro`，write 使用 `mode=rw` 與 transaction。Observation store 另外提供 ingest／trace persistence，但其 `initialize()` 同樣會跑上述 schedule migrations。

`kuro_core.service.KuroCore` 的 public import path 留存，功能仍限於 shadow Observation／Decision。不能以該類別名稱推論它就是正式 service entrypoint，也不能把 schedule 寫入 `Observation.details`。

### v5 的來源切換與版本

- `schedule_transfers` 以原本機 `source` 為主鍵，保存已核准的帳戶、日曆、遠端事件或系列、目前生效來源 `active` 與移轉內容。內容含來源 revision、選取摘要、處理步驟與結果。遠端寫入沿用 v4 的 `schedule_google_operations`，由同一 Calendar writer 依原操作讀回及恢復。
- `schedule_instance_metadata` 以 `(source, projection, original)` 為主鍵，`source` 參照移轉對應。投影識別含帳戶、日曆與事件 ID，原始場次區分單次、全天日期或原始時間點。完成／略過狀態保存在本機。可配對原歷史時才填 `local_date`。部分唯一索引 `schedule_original_binding` 僅對非空的 `(source, local_date)` 生效，避免同一天的兩個 Google 實例共用同一筆舊歷史。
- `schedule_visible` 依對應隱藏其中一個來源。Google 生效時隱藏舊本機項目，本機生效時隱藏該帳戶、日曆及事件或系列的 Google 投影。Schedule 清單與提醒共用這份視圖。切換不刪除原歷史，也不以取消事件代替回退。
- `schedule_generation` 僅有 `id=1` 一列，版本從 0 起算。`schedule_items`、`schedule_occurrences`、`schedule_transfers` 各有 INSERT、DELETE、UPDATE 三個觸發器。新增和刪除會遞增版本。更新只在下表所列欄位實際變化時遞增。

| 表 | 觸發遞增的 UPDATE 欄位 |
| --- | --- |
| `schedule_items` | `payload`、`cancelled`、`revision` |
| `schedule_occurrences` | `payload`、`cancelled`、`state`、`reason` |
| `schedule_transfers` | `active`、`payload` |

Schedule 在同一讀取交易取得世代、資料與來源狀態。清單及 agenda 的公開版本另結合 Core instance、帳戶、日曆、角色、同步涵蓋與操作狀態等資訊。單純推進展開游標或更新最後同步時間不會單獨遞增世代。Google 並行寫入仍以遠端 ETag 為準。

## Transaction、backup 與恢復限制

- v1 DDL 在 transaction 內逐 statement 建立，避免 `executescript` 隱式 commit。
- v2／v3 升級前使用 SQLite backup API，分別產生 `.pre-v2-<id>.bak`／`.pre-v3-<id>.bak`；DDL failure rollback 該階段。
- v4 同樣由 initializer 先建立 `.pre-v4-<id>.bak`。回復 v3 前先保留完整 v4 狀態與後續操作回執，核對遠端已生效或未知的寫入。還原 DB 不會復原 Google 事件，也不會保留備份後的本機變更。
- v4 → v5 先以 SQLite backup API 在同目錄建立 `work.sqlite3.pre-v5-<id>.bak`。接著 `BEGIN IMMEDIATE`，重查版本仍為 4 才建立上述結構，在同一交易設定版本 5 並提交。
- 2026-12-12 的原始碼另核對 `schedule_original_binding`、九個世代觸發器與 `schedule_visible`。初始化與建庫共用 SQL 定義，僅容許空白分隔差異。世代列須為非負整數。缺件或手動改寫時中止啟動並指出物件名稱，不自動補建或降版。這次未檢查正式庫。
- 通知掃描對已結束且不追蹤完成狀態的場次停止建立或重新啟用配送。既有未結案配送仍進入狀態判斷，保留派送結果不明、取消及稽核語意。
- 各階段分別提交。若 v5 DDL 失敗，先前已提交的 v4 仍可保留。若提交後 readiness 失敗，先查實際版本與缺失結構。修復後走原 initializer，不手動改 `user_version`。
- 必要 tables／columns 有 readiness 檢查，不能以版本號代替 schema 完整性。
- SQLite backup 包含整庫，不是單一 table 備份；檔案包含私人工作資料，與 DB／WAL／SHM／lease 都不進 Git。
- Service lease 只約束遵守此協定的 `ScheduleCapability`；直接建立 KuroCoreStore 或 SQLite connection 能繞過 lease，因此 DB 路徑隔離是研究前置條件。

## Backup／restore 與 rollback contract

單筆移轉可在時間表比對本機與 Google 後切回本機顯示。這會保留遠端事件、對應與操作紀錄。它不會降版，也不會撤銷已生效的 Google 操作。

全庫回退沒有一鍵自動降版。正式升級時已觀察到一份 pre-v5 備份，隔離測試已驗 v4 副本重入 initializer。正式還原尚未執行。若另有還原授權，依下列順序處理。

1. 先確認 source commit、DB schema、Core instance／listener 與一致性，透過 SQLite backup API 建立含 WAL 已提交資料的一致副本；不可在 writer 活躍時只複製 `.sqlite3` 主檔。
2. 對副本執行 integrity／schema／代表性 schedule、notification、revision、idempotency 檢查，記錄備份時間與版本。
3. 以 Launcher 關閉 exact Core owner，確認 worker／connection 結束、service lease 釋放。保留原 DB 與 sidecars 的 recovery 副本，不覆蓋唯一原始資料。
4. v5 回到 v4 前，保留最新 journal、移轉對應、實例狀態、授權狀態及備份後的本機變更。核對 queued、retryable、unknown 和已套用操作的原身分與遠端結果，避免舊帳本再次派送。v4 備份不含 v5 的對應及實例表，須另行處理差異。配套恢復當時相容的程式、簽署 bundle 與 pin，包含未提交的第一階段程式。
5. 將備份還原到隔離路徑，使用相容版本驗證；較新 schema 不可配舊 source 強行啟動。正式替換須在無 writer 狀態下連同 WAL／SHM 一致處置，避免舊 journal 污染還原檔。
6. 重新啟動後核對 identity、schema、read/write、occurrence／completion、audit／unknown delivery 與不重送語意。需要回退時恢復先前完整備份與相容 source；不得以刪庫、降低 `user_version` 或僅 revert code 代替資料還原。

相關既有測試入口：`tests/test_schedule_core.py`（migration／backup／restore／idempotency／concurrency）、`test_schedule_notifications.py`、`test_schedule_api.py`、`test_schedule_runtime.py`，另有 `test_kuro_core_store.py`、`test_calendar_core.py` 與 `test_unified_calendar.py`。這是驗證範圍索引，不表示本輪文件修改已重跑全部或驗證正式 restore。

## 後續 schema 變更規則

每次變更都先回答：受影響 table owner、全庫版本、升降級策略、所有 consumer gate、migration failure 重入、private backup 與 runtime adoption。研究一律使用獨立 DB；Git worktree 不會自動隔離 env、absolute config、Electron userData 或中央服務。

已知耦合仍存在於共享 bootstrap，不能宣稱實體 persistence 解耦完成。未來是否拆 Observation DB，須根據正式 Observation cutover、資料敏感度與 recovery 成本決定。

## 角色工作紀錄

`agent_workspace.store.Journal` 持有 `local_state/agent-work/workspace.sqlite3`。Launcher 以 `KURO_AGENT_WORK_FILE` 將路徑交給受管 Conversation Runtime。這份 SQLite 的 `user_version` 為 1，使用 WAL、synchronous FULL、外鍵和 BEGIN IMMEDIATE。開啟時驗 schema、拒絕不同用途或未知版本的現存資料庫。工作、步驟和事件保存作者、嘗試及來源，commands 保存命令回執，evidence 防止追蹤期重複納入相同來源。成長版本和暫停狀態按角色分開。使用者行程、Mail、OMI、中央記憶與正式授權仍各自由原服務保存。

啟動會執行 recover。中斷的公開讀取可以再查，播放無終態時標示未確認並略過自動重播。無法確認模型結果的工作會顯示阻塞，保留原嘗試。具外部效果的工具須以原操作和 owner 回執對帳。還原較舊的本機 DB 無法取消已送出的操作。

### 記憶與工作封存

- Qt 記憶管理的備份操作在工作庫存在時會建立 v3 封存。新桌面尚未建立工作庫時沿用 v2。命令列 `python -m open_llm_vtuber.memory_maintenance backup ROOT ARCHIVE --workspace DB` 可明列工作 DB，省略選項會保留 v2 的記憶範圍。ROOT 對應 Open-LLM-VTuber 資料目錄。確認回傳 `workspace`、`archive_version`、檔數和 SHA-256。
- 同一封存內的 History、角色與共享記憶、形成待辦和收據按來源清單核對，過程中若檔案有改變就中止。工作庫用 SQLite backup API 取得已提交快照，驗完整性後去除 WAL 依賴。兩個 owner 之間沒有分散式交易。正式切換前仍需核對備份時點後的活動與回執。此檔不含 Core 行程 DB、中央 Memory Core、OAuth 或模型資產。
- 用 Qt 還原或 `python -m open_llm_vtuber.memory_maintenance restore NEW_DIRECTORY ARCHIVE` 解到尚不存在的路徑。逐項驗清單、雜湊和 schema，工作檔保留為 `agent-work/workspace.snapshot.sqlite3`。用唯讀連線檢查工作、成長、來源及操作回執。勿為了檢查直接啟動 Journal，這會執行恢復和後續排程。
- 真正回退時先停受管 writer、保存現在的完整狀態、對帳後再由有權限的 owner 採用相容版本。工作庫、WAL、SHM 和新舊檔要分開一致處理。重開後檢查未完成步驟、下一次到期時間、重複來源及外部未知操作。測試見 [test_work_archive](../../tests/test_work_archive.py)，正式資料只讀演練見 [Progress](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。
