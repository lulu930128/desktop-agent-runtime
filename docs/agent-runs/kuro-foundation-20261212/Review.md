# Kuro 全專案架構與寫入審查

修復前快照。最新處置見 [Progress.md](Progress.md)。

2026-12-12　｜　desktop-agent-runtime　｜　main · 83923e8 與當時未提交內容

**優先修正重複寫入和復原缺口，保留單機 SQLite。** 接著各做一次「新增角色」與「新增唯讀工作來源」的隔離演練。兩者都能只改所屬元件、必要的註冊資料和測試，才算具備獨立升級能力。

## 審查範圍

以 rg --files 列出 727 個 Python、JS、TS、PowerShell 等程式檔，掃描其中 276 個主程式與支援腳本，約 7 萬行。另有 169 個測試相關檔案，按風險挑選測試。其餘 282 個包含第三方、舊前端、升級工具、開發與歷史驗收腳本，未算入主程式。另看產品、架構、角色、專案與模型設定範例。這是全域靜態搜尋配合逐條追查，未逐行人工審核所有檔案。

以下 LLM/ 代表 Open-LLM-VTuber/src/open_llm_vtuber/，Pet/ 代表 pet-electron/，定位以 repo 相對路徑與函式為準。工作目錄有同步變動，行號可能漂移。只使用合成資料做寫入測試，未讀寫正式 DB、私人對話、角色記憶、憑證或 userData，未啟動桌面服務。實際資料量、執行中版本與歷史受影響程度均未知。

## 第一批　先讓寫入與還原可靠

### 1. 已結束行程會持續新增取消稽核紀錄　｜　高，已重現

- kuro_core/schedule_notifications.py:89–146 的 tick 選出仍是 pending 的 occurrence，UPSERT 會把已 cancelled 的 delivery 改回 pending。_active 發現 event 已結束且不追蹤完成狀態，當輪又取消並新增 audit。kuro_core/schedule_api.py:73–92 每輪結束會等最多 5 秒，也可能被提早喚醒。
- 重現方式為建立一筆 09:00–10:00、Asia/Taipei、啟用桌面提醒的 event，先展開，第一次掃描放在 10:01。之後每隔 5 秒推進一次模擬時間。五輪皆只有一筆 cancelled delivery，cancelled audit 依序為 1、2、3、4、5。沒有證據顯示桌面通知重送。
- 讓已過期且不追蹤完成狀態的場次停止重新入列，保留對既有未結案配送的收尾。只有重新符合條件時才允許恢復，避免一律封死 cancelled。比較實際變更再寫入，勿藉由清除歷史掩蓋問題。
- 驗收時涵蓋首次啟動已過期、時間跨過結束、重啟、修改時間後重新有效、來源切換、snooze 與 dispatching 結果不明。第一次進入終態後，無變更再跑 100 輪應新增 0 筆同狀態 audit。

### 2. 記憶備份會通過驗證，仍漏掉中央經歷交接檔　｜　高，已重現

- LLM/memory_maintenance.py:359–373、407–435 的來源清單和還原白名單只包含第一層 .formation-pending/*.json。LLM/personal_experience.py 的 pending_dir、finish、reform_empty 及 LLM/chat_history_manager.py:715–725 另使用三種路徑。
- 用兩段合成對話建立一筆待處理、一筆模擬 no_new_record 收據，再將後者改名。以原 backup 和 restore 還原到全新目錄，結果為 verified=True。兩筆 centrally_managed_turn 均由 True 變成 False。

| 資料 | 備份前 | 還原後 |
|---|---:|---:|
| 對話 JSON | 2 | 2 |
| .formation-pending/experience | 1 | 0 |
| .formation-receipts 直屬收據 | 1 | 0 |
| .formation-receipts/locations | 1 | 0 |

- 對話仍有 central_grant，原 backfill 也會檢查。沒有證據顯示中央紀錄消失或一定會重複寫入。已證實的缺口是本機待處理作業、收據與改名證據無法按原方式恢復。
- 用同一份明確路徑規格產生備份清單與還原驗證，版本化 manifest，對舊版標示未覆蓋項目。禁止遞迴打包整個私有目錄。還原先保持離線，再按原 operation_id 查收據與現有授權，結果不明時保留待核對。禁止為了補償缺漏而自動回填全部歷史。
- 驗收包含未提交、提交結果不明、已完成、無新紀錄、改名、舊備份、缺件、來源已刪與權限撤回。核對每類數量、摘要與延續狀態。

### 3. 對話、事件和形成待辦的生命週期分散　｜　中高，已重現

- LLM/chat_history_manager.py:124–149 有鎖、fsync 和原子換檔。相同 turn 也檢查內容衝突。問題在不同檔案之間。第 261 行先 stage，第 309 行才換入對話。模擬第二步失敗，待辦仍在，deliver 回 source_unavailable。以原 turn 正確重試可找到來源。這個順序有保留意圖的價值，直接對調兩步會形成另一個中斷窗口。
- LLM/chat_event_manager.py:76–85 可獨立追加事件。LLM/chat_history_manager.py:484–499、694–725 刪除時處理兩檔，改名卻只搬對話。用函式測試改名後舊名 1 件、新名 0 件，刪除後呼叫事件寫入仍回 True。未驗證目前 GUI 能否觸發這個交錯順序。
- 近期讓所有相關寫入共用同一對話身分和鎖，晚到事件要驗證對話仍存在，改名要可恢復。長期把顯示名稱和固定 history_id 分開，保留缺來源作業的可見原因。若改成 SQLite，在同一個本機交易寫入訊息、事件、待送操作，網路送出在交易外，中央仍負責正式收據。

### 4. 升版後可接受結構不完整的資料　｜　中高，已重現

- kuro_core/calendar_store.py:43–83 建立關鍵唯一索引和九個版本觸發器。隔離庫移除 schedule_original_binding 與 schedule_items_INSERT 後重跑 initialize，仍可經 ScheduleStore.connect 讀取，版本仍是 5，觸發器剩 8 個。這會失去部分唯一性與變更偵測保證。未查正式庫是否有缺件。
- 保留現有 migration、lease 和升級前備份。補上索引唯一性、欄位、條件、必要 trigger 及 view 契約檢查，在隔離副本驗證增修刪對 generation 的效果。缺件時明確回報並停止依賴該保證的寫入，避免自動改版號。
- LLM/character_memory_repository.py:100–155 有檔案摘要比對、鎖與原子替換，卻接受 version=999、路徑角色與 conf_uid 不符的合成資料，讀回後也能再保存。明確區分可相容的舊版、未支援的新版本與錯置檔案。後兩者禁止覆寫，角色、共享使用者與專案命名空間分別驗證。

## 第二批　讓新增能力有固定入口

| 區塊 | 現況與證據 | 下次升級的最小邊界 |
|---|---|---|
| 專案模板 | kuro_launcher/project_manager.py:30–86 寬鬆讀入，例外直接略過。測試三份設定，一份壞 YAML 消失，另兩份同 ID 且缺 prompt 都列入，其中一份宣告版本 999。目前 repo 兩份實際專案的 prompt 路徑均存在。 | 加 schema_version、revision、唯一 ID、必要與選填 prompt 清單。集中顯示無效原因。kuro_launcher/qt_controller.py:286–308 會取第一個匹配，LLM/character_memory_repository.py:60–65 又用 project_id 產生共享記憶路徑，故 ID 衝突應拒絕選取。允許既有 project_root 指向上層 repo。 |
| 人格、聲音與角色 | LLM/persona/__init__.py:119–157 已支援版本、語言風格及選填範例。LLM/personal_experience.py:158–169 暱稱規則與 Pet/src/main-process/playback.js:36–42 試聽各自寫死兩個角色。 | 讓 Launcher 從受信任的角色設定取得穩定 ID、別名、persona、voice、model 的對應。Pet 只收顯示和試聽所需的允許組合。新角色預設無新增權限，Memory Core grant 仍由原權限系統核准。 |
| Live2D、外觀和動作 | Pet/renderer/src/live2d/performance.ts:22–75 已有模型檢查與動作綁定。Pet/src/main.js:2020–2032 讀共用外觀，Pet/renderer/src/live2d/pet-live2d-renderer.ts:258–270 載入新模型時套回舊參數。 | 音量與視窗位置維持全域，服裝、表情以角色、模型 ID 和模型版本分區，換模型後重新解析參數。動作設定損壞時保留基本模型與語音。測 A→B→A、同名參數不同範圍、缺檔與回退。尚未確認畫面實際錯套。 |
| 口播、翻譯和播放 | LLM/conversations/speech_presentation.py:31、bridges/deeplx_bridge.py:346、711 及 Pet/renderer/src/live2d/performance.ts:3、159 各自維護情緒詞彙。neutral 在 Pet 有單獨處理。LLM/conversations/conversation_utils.py:1939–2453 同時包含附件摘要，2549、3035 另有即時與延後播報。 | 共用版本化語音事件測試資料，檢查情緒、語言、句段、打斷、過期回呼及 fallback。先抽出附件處理，讓現有兩條播報路徑共用事件規格，避免模型動作細節進入角色 prompt。 |
| Today 與來源 | kuro_core/integrations.py:82–123 分兩套來源，背景讀取及狀態又依 HubIntegration 型別；core_app.py:40–47 另外插入 OMI。today_capability.py:76–98 對 Study/Mail 分支，另一組用 work()。合成來源拋 TimeoutError 會中斷整次 read，且不列在 registry.status 的 readonlySources。 | 沿用 IntegrationRegistry，統一來源 ID、契約版本、啟用、健康、快照讀取、必要的背景更新與關閉。對可預期來源故障回傳帶限制的結果，其餘來源照常顯示。GET 只讀現有資料。OMI 仍須保留 MISSING 與 executionAvailable=False，直到上游提供經驗證的唯讀資料。 |
| 工作與提醒 | kuro_core/work_projection.py:23–63、attention.py、today_capability.py 組合當次工作投影。Schedule 已有正式行程及通知狀態，其他來源沒有等價的跨日處理紀錄。 | 先選一項跨來源能力，例如將工作延後到明天。由 Core 保存穩定工作 ID、來源版本、使用者操作與到期，Qt 呈現。重啟和換角後延續，來源失效時保留警示。避免把 Today 每次讀取存成永久任務。 |
| 工具與確認 | LLM/mcpp/tool_executor.py:379–489、697–708 既處理通用確認，也包含 Calendar、Workspace 特例。kuro_launcher/tool_review.py:80–119 以連線內 pending 處理同意。 | 依工具定義預覽、效果種類、參數摘要、作業身分與對帳方法，仍由共同執行器統一裁決。斷線使未使用同意失效，已派送結果未知則回原 owner 查詢。不要把舊同意持久化成可重播權限。 |
| Qt 與啟動 | kuro_launcher/qt_web_adapter.py:16–42 保留 Core 排序和限制；qt_controller.py:598–839 直接牽涉記憶查詢、修改和維護。qt_web_release.py:40–73 驗證 UI bundle。 | Qt 按對話、記憶、工作、設定提供獨立操作介面，沿用現有 controller 對外契約與已驗證 bundle。啟動只組裝能力與回報狀態。可選來源失敗不應阻擋本機行程。 |
| Mail 與設定 | Open-LLM-VTuber/local_mcp/mail_tools_server.py:498–507、560–575 直接覆寫 token 檔；mail_status_handoff.py:107–179 已有序列化與替換範例。kuro_launcher/tool_policy_settings.py:137–171 的排他鎖檔若異常退出可能殘留。 | Mail 在原憑證邊界內序列化更新，以同目錄暫存、同步、原子替換保留上一版。政策編輯採程序退出可釋放的鎖或可驗證的復原流程。只用假資料驗證中斷，禁止盲刪鎖。這兩項為靜態風險。 |

## 儲存選型

| 資料 | 建議 | 決策依據 |
|---|---|---|
| Core 工作庫 | 保留 SQLite 和單一 migration 入口 | 交易、唯一性、行程切換與通知需要一致。kuro_core/storage.py:62–133 同時初始化研究與正式資料，先分開程式責任。若研究需要獨立保留、還原或大量寫入，再評估獨立檔案。 |
| 聊天歷史、事件、待送操作 | 優先評估獨立的本機對話 SQLite，保留 JSON 匯出 | 暫停索引追加後，以 100 則各 200 個 ASCII 字元的合成訊息測試。最後 JSON 為 31,236 bytes，各次完整檔案大小合計 1,608,792 bytes，約 51.5 倍。這是序列化輸出量，未量測實體磁碟寫入或正式延遲。改庫前先量測長對話 p95、衝突和復原時間。 |
| 角色與共享記憶 | 先保留 JSON 原檔，分命名空間批次保存 | LLM/character_memory_manager.py:1250–1278 每個候選可能重讀、保存、刷新索引。先做一次合併和版本驗證，再決定是否需交易式移轉。中央個人經歷仍由 Memory Core 負責。 |
| FTS、向量和回填 | 區分衍生索引與維護紀錄 | LLM/conversation_history_index.py、character_memory_sql_index.py 可由來源重建查詢內容。memory_maintenance.py:309–350 另讀回填與失敗紀錄，不能假設整個 SQLite 檔都可丟棄。 |
| 設定、外觀、來源快照 | 保留 YAML/JSON | 小型設定適合版本化檔案。kuro_core/assistant_settings.py 有 schema、generation 與原子替換。Mail 已有跨檔世代不一致的降級判斷，見 mail_work_adapter.py:39–44。 |

沒有觀察到足以支持全面拆庫、改為 PostgreSQL、另架向量服務或每個功能各跑一個常駐程序的負載證據。若進行移轉，先在合成或獲准的隔離副本驗證數量、身分、摘要、刪除語意、失敗重入與回退。切換時每類資料只保留一個正式寫入入口。

## 可直接套用的模組規格範例

先在現有程式內註冊受信任的元件。以下是設計示例，不會由目前 runtime 自動載入。資料檔只宣告相容性與需求，無法自行授權執行程式或提高權限。

```yaml
id: example.study
revision: 2
owner: core
contract: kuro.core.observations.v1
effects: [read_snapshot]
requires: [study_snapshot_v1]
storage:
  kind: derived_snapshot
  schema_version: 1
  writer: study_provider
failure:
  missing: report_missing
  timeout: report_partial
  unsupported_version: disable_source
compatibility:
  previous_revision: 1
  fixtures: [current, stale, missing, timeout, unsupported_version]
```

每次升級記錄「由誰提供、誰消費、資料由誰寫、升版和退版如何做、故障時剩下什麼」。元件 revision、通訊契約與儲存格式分開管理。若某版改了資料格式，單純退回程式版本未必安全。

### 建議交付順序與完成條件

1. **寫入與復原**。先將上述三個故障情境寫成會失敗的測試，再分別修正。檢查舊資料相容性，無需先做 schema 遷移。
2. **第三個角色演練**。用合成角色包指定既有語音、模型和暱稱別名。新增角色只改設定、資產和測試，工具權限維持原設定，缺語音時文字仍可用，切換兩次後外觀不串用。驗證名稱和 ID 不能取代授權。
3. **新增工作來源演練**。用本機假來源帶入 current、stale、missing、timeout 與未知版本。只新增 adapter、註冊與測試，不修改 Today 聚合、Qt、Pet、persona。關閉來源後無背景請求，其他來源仍可讀。
4. **工作延續與聊天寫入量測**。先做跨角色延後工作的最小閉環。聊天另做同輸入比較，測 100、1,000、10,000 則的 p95、復原與匯出一致性，再決定是否移轉。
5. **更新能力清單**。docs/product/ModularImprovementBacklog.md:244–254 對人格包與 Calendar 的缺項描述已落後現況。以 LLM/persona、kuro_core/calendar_service.py 和 docs/architecture/CorePersistence.md 核對，分欄記錄原始碼、隔離測試、實際載入和桌面驗收。未取得正式證據時保留未知。

## 驗證記錄

- Python 以 repo 的 envs/kuro-llm310/python.exe -B 執行。224 個主程式 Python 檔可用 ast.parse 解析。隔離目錄以 unittest 載入 test_schedule_core、test_schedule_notifications、test_g2_integration_boundaries.ProjectionTests、test_g2_integration_boundaries.JapaneseSummaryTests、test_personal_experience。49 項通過，0 項跳過。
- Node 使用 node --test tests/k09_performance.test.cjs tests/playback_volume.test.cjs，14 項通過。未啟動 Electron 或實際播放。
- 另做本文所列的合成資料故障測試，屬檢查當下的重現結果，尚未加入 repo 測試。通過既有測試無法排除這些缺口。
- 審查期間工作目錄狀態由 48 筆變為 49 筆，另見個人經歷程式碼同步變動。再次執行備份還原仍可重現缺件。未改 repo、未執行 migration 至正式資料、未重啟服務、未發送外部請求。
