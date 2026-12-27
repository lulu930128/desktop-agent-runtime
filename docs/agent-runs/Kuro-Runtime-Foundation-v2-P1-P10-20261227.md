# Kuro／Yuki Runtime Foundation v2｜P1～P10 詳細修改計畫

**驗收目標**　兩角同時對話及自主研究時，任一角色的寫入、索引或維護不拖住另一角。中斷後能依原身分接續，歷史不缺不重、外部操作不重送、成長量可解釋，且能由相容版本與回復集合重建可用環境。

| 欄位 | 內容 |
|---|---|
| 工作識別 | KURO-RF2-20261227 · revision 1 · REP 1.1 · L2，涉及正式資料切換時依 L3 分段 |
| 專案 | `C:\project\desktop-agent-runtime` · 2026-12-27 · 台灣時間 |
| 基線 | `main` / `2bc45e571e2790745a66436193623dd5c8fb0a4e`，撰寫前 Git 列出 86 個已有差異路徑 |
| 進度 | 計畫 READY_FOR_CODEX，P1～P10 均未實作。本文只記錄設計與驗收條件，不授權換版、清除、遠端派工或外部操作 |
| 判斷 | 可沿用原架構開發。先修兩個可重現的復原順序缺陷，效能改動依對照實測採用。現階段建議再修一輪 |

## 1. 依據、基線與優先順序

本文件的 P1～P10 指 **RF2**。舊案使用 **DL-Pn** 表示，避免把舊 P6 事件寫入誤派給新 P6 Launcher。以 [原技術債](Kuro-Data-Lifecycle-Debt-20261227.md)、[驗收收據](Kuro-Data-Lifecycle-Acceptance-20261227.md)、[回復收據](Kuro-Data-Lifecycle-Recovery-20261227.md) 為原始證據。原計畫 `Kuro-Data-Lifecycle-P1-P8-20261227.md` 是現場未追蹤檔，乾淨 checkout 可能沒有。

核對 [專案指引](../../AGENTS.md)、[產品方向](../product/ProductVision.md)、[Runtime 架構](../architecture/RuntimeArchitecture.md)、[責任地圖](../architecture/OwnershipMap.md)、[資料流](../architecture/DataLineage.md)、[Core 持久化](../architecture/CorePersistence.md)、[個人經歷](../architecture/PersonalExperience.md)、[研究邊界](../architecture/ResearchBoundary.md)、[開發指南](../guides/development.md) 與 [品質要求](../product/QualityBar.md)。文件與現場不一致時，附當前 caller、設定、版本與回應，先釐清差異。

### 1.1 能確認的事與不能推定的事

- 上輪收據記錄程式 `a450985`、實載 `7a1bc409b7d28c90`、11/11 指紋及兩角握手。其後提交為驗收和債務文件。前次審查 12:04 讀到工作 79 筆，完成 76、取消 1、兩筆 explore 到期 14:00，Gateway 214 筆，待刪除 0。這些是當時快照，不能證明自然續跑或本次實載完全相同。
- 11:31 盤點的 History 約 2 MiB，Qt 606 檔約 19 MiB，591 檔待查。前次驗收的事件檔最長 93 筆。大量歷史測試驗證未來擴充能力，不推定正式資料已過大。cache 仍有約 251 MiB，先分辨模型回退依賴，不能按目錄名稱清空。
- 前次以 Linux Python 3.12 擷取現行函式、替代無關依賴並使用合成資料，重現事件復原衝突、分頁誤判與二進位開檔略過輪替。沒有證實正式資料損壞。Windows 完整模組、長駐子程序及 UI 行為仍要重驗。
- D03、D06～D08 已有成本來源的程式證據，正式延遲、CPU、向量重算次數與可節省幅度尚未量得。不可用合成 p95 推算每回合必然延遲。

### 1.2 實作順序

1. 先保存工作樹與現有實載對照，建立相同輸入、失敗案例與效能基線。P1 先於 P2 與 P4。P3 可獨立開始。P2、P4 同時涉及 History，整合時只保留一組復原入口。
2. P5 可先量測。與 P4 共用索引模組時分開檢查 schema、查詢及相容性。P6 先確認版本偵測，再讓 P7 依實載證據分類。P8 的基線收集從開工就開始，整合時納入 P3、P7 的收據。
3. P9 在 P2、P5 後比較雙角互動，P10 在 P1～P9 整合後做長時間驗收。自然時間點一到就保存相關證據，不等排到 P10 才開始追。
4. 每一階段附受影響檔案、舊入口處置、測試及回退界線。單一工作可按可逆範圍分批提交，提交和發布依當次授權。研究室、角色前端、工具政策及測試已有 WIP，先辨識重疊行，保留既有改動與未追蹤依賴。

## 2. 原始架構相容性審查

路徑縮寫以 repo root 為準。`L` 為 `kuro_launcher/`，`V` 為 `Open-LLM-VTuber/src/open_llm_vtuber/`，`A` 為 `V/agent_workspace/`，`T` 為 `tests/`，`VT` 為 `Open-LLM-VTuber/tests/`。

| 已有權責 | 初稿若直做會遇到的衝突 | 本版決定 |
|---|---|---|
| Qt Launcher 管啟停、主 UI 與 qt-primary。DesktopSessions 管角色上下文 | Pet 直接連角色決策或取得中斷權會跨界 | Electron 只做 presentation、明確擷取和播放 ACK。Qt 仍決定焦點。Web 走原 Gateway |
| Conversation 管 History、工具及記憶 | 把所有 `_write_history` 呼叫都當成對話交易會誤動政策、收據與 pending，亦可能重複取鎖 | 復原只在對話交易邊界執行。共用原子寫檔工具維持通用 |
| JSON 主檔和 JSONL 事件是正式來源 | 把記憶召回表直接當 UI 時間軸會漏事件、排除部分原文並混入 episode | 同一索引模組內分開閱讀投影與召回資料。只有一套正式寫入 |
| Agent Workspace Journal 管研究與自主工作。Core 管 Schedule、Today、通知 | 將 explore、提醒和 Google 操作合成一條工作佇列會破壞原 lease、期次與去重 | 兩個 owner 各自判定，跨域僅關聯原 ID。Today GET 仍唯讀 |
| CharacterMemoryRepository、History、Memory Core 分掌事實 | 共用搜尋結果會串角或繞過撤回 | 只重用同輪等價查詢向量。各來源各自驗證可見性、時間、授權、來源及排序 |
| Launcher 擁有子程序，Central Voice 和 Mail 協定各自獨立 | 全部 stdout 轉日誌會破壞協定。只取快取指紋會誤判換版 | 只接管診斷輸出。保留 Mail 私有握手、不重啟共享語音，採用前完整驗證 |
| Qt signed bundle 及發行工具 | 另建 Registry 或只看磁碟 pin 會多一個版本裁決者 | 直接取得已驗證 bundle 的載入證據，引用清單只做分類 |
| Qt v2/v3 封存、三庫快照與外部狀態各自獨立 | 宣稱一次 ZIP 能回復整機或跨庫原子交易會誤導 | 同一份集合清單關聯各 owner 的快照、時間差與缺口，維持原格式 |
| Compute Hub 擁有遠端執行 | 另設桌寵派工器或讓 F17 寫正式記憶會產生雙寫 | 僅評估可重算的離線工作。正式採用及寫入永遠回到桌寵原 owner |

## 3. P1～P10 修改與驗收

下列 AC 均為各階段結案條件。E1 為靜態路徑及差異證據，E2 為可重現測試，E3 為 Windows 實際依賴的隔離整合，E4 為正式採用與操作回讀。高層級證據需涵蓋原症狀，未到場景時標未驗。

### P1　修復 History 交易與版本順序｜最高｜D01、D02、DL-P2／P6

**根因**　`V/event_append.py` 把主檔與事件檔的檔案身分寫入 intent。`chat_history_manager._indexed_change` 只先復原 transcript，`update_metadate`、`modify_latest_message`、`history_transcript.publish` 的標頭擴充和 `memory_maintenance` 回填可能先 replace 主檔。`get_history_page` 在 `read_history_events` 復原前已取得 revision。既有 `history_lifecycle._locked` 的改名／刪除已有雙復原，應抽其共用步驟。

**修改**

1. 延續既有路徑鎖順序。目錄配對交易先由 `history_lifecycle.recover/changing` 協調，多檔依既有排序取得鎖。在已持有 transcript lock 的內部函式依序執行 `history_transcript.recover_locked`、`event_append.recover`，再取得 stat、簽章、頁面版本或修改。不得從鎖內再取目錄鎖或同一把檔案鎖。
2. 逐一接回一般寫入、metadata、編輯、歷史選取、回填、備份、改名與刪除。避免單純讀取就建立 index pending。一般讀取僅依原 owner 完成已發布的 intent。把不存在檔案且仍有 intent 的情況列為異常，不能先回空頁或重建已刪主檔。
3. `A/web_archive._delete` 的 prepared 簽章須與復原後的主檔一致，提交前在原鎖內重驗，保留 `erasures`、request ID、主檔消失提交點及 `resume_links` 補關聯語意。已失配的舊 intent 封存證據、交原 owner 對帳，不改寫檔案身分強行通過。
4. 回填若鎖外計算後發現來源已變，廢棄舊計算再依新來源處理。版本摘要在兩檔復原後的同一鎖內產生，讀取同一快照。避免先拿舊版本再讀新事件。

**AC-01｜E2＋E3**　在 `VT/test_history_append.py` 先寫出可失敗測試。注入「intent 已發布、事件只寫半筆 → touch_history_opened → 嚴格讀兩次」，修前出現 `event recovery conflict`，修後原 ID 恰一筆。另一例在半筆後讀第一頁，以其 revision 再讀應保持穩定，真正新增後必須回 `changed`。覆蓋標頭擴充、同時 pending、損毀、改名、刪除、重啟、備份重入與多行程競爭。跑 `test_work_archive`、`test_r1_history_parity`、`test_r4_history_transport`，驗兩角不串資料。

**回退**　保留格式。切回前由新版處理所有可驗 intent，失配者保留待查。禁止只刪 marker 或回填已刪對話。

### P2　移出阻塞 I/O 並減少追加成本｜最高｜D03、DL-P6

**入口**　`V/conversations/single_conversation.py` 的 `_store_tool_status_event`、`publish_usage`、記憶結果，以及 `group_conversation.py` 的模型用量，均收斂至 `chat_event_manager.store_history_event`。目前一般訊息已有背景執行能力。

1. 在 await 前凍結 actor、history、project、turn、事件身分及安全投影。重用原背景執行方式和同步 writer。每條對話按邏輯順序等待完成；跨角色可重疊。不得從背景執行緒取得變動中的 Qt 焦點、WS context 或搬用既有 SQLite connection。
2. 明確區分未寫入、intent 已發布但結果未知、已完成。取消 await 後底層執行緒可能仍在寫入，追蹤原操作至終態或可復原狀態，避免另產 ID 重送。檢查各 caller 的 False 回傳及例外。先完成或明示保存狀態再送 idle，保留 `skip_history`、工具 running 過濾及原順序。
3. 分開量測 lock wait、意圖序列化／同步／replace、重新開檔、事件同步、移除 intent、尾讀與解碼。正常寫入可共用已驗資料及同一段補尾邏輯，重啟仍由磁碟 intent 驗證。保留完整性與同步保障。只有量測證實值得才做同對話合併提交，每筆需有可還原的順序與結果。

**AC-02｜E2＋E3＋E4**　擴充 `T/event_cost.py`，在相同 Windows Python、磁碟及固定輸入下並列 `1463073`、本次基線與候選。舊收據 1,000 筆寫入量 589,483,996 → 2,607,835 bytes、p95 19.1468 → 31.0184 ms、末 80 筆單次 7.8138 → 9.4194 ms。保留原單次數據，另交錯重測分布及噪音，行程 I/O 與實體磁碟分列。目標為維持追加寫入量優勢、寫入 p95 與末頁相對同機舊版不退步、有序摘要一致。增加雙角工具密集、群聊、取消與關閉案例，量事件迴圈延遲、首字、工具狀態送達、最後一筆至 idle。若只改善互動，DL-P6 仍保留未達項。

**回退**　先收斂在途寫入，再切回 P1 的同步入口。不可同時使用兩套 writer。

### P3　長駐子程序日誌與回補｜高｜D04、D05、DL-P3

**根因**　`L/log_lifecycle.open_log` 的 ab 分支直接開檔。`core_runtime.py` 與 `qt_controller.py` 讓子程序長持 stdout handle，單改 open 時的檢查仍無法處理跨日。`procs._pump_stream` 已能匯流，`Sink` 已能接到 E 槽及 C 槽 spool。`maintain` 主要處理 spool 和到期 debug。

1. 抽出既有串流收集能力供 Core、Pet 使用，保留各自啟停、PID、instance 與 close 順序。處理半行、非 UTF-8、突發大量輸出、EOF、關機 drain、異常離開及回報失敗，避免 pipe 堵住程序。沿用遮罩及診斷規則。LLM、Bridge 已經單寫 combined，不恢復三份輸出。
2. 由同一日誌路由在寫入時檢查日期、大小與目的地；新日期目錄和舊檔案都可追。`ManagedProc.combined_path`、`_recent_process_log_excerpt` 及啟動診斷讀取實際落點，尾端查詢避免整檔解碼。Mail 私有握手、中央語音、使用者音訊不併入。
3. 延用 `archive_one/closed_copy/verified_copy`、排他 handle、雜湊及衝突分存。核對複製途中、已移動但 verified 尚未落盤、殘留 .part、重複回補及持續離線。依原 operation 判定兩端存在性與摘要，無法證實則保留，不能因來源消失直接宣布完成。
4. 區分活躍檔、.closed、結束的 instance、debug、事故引用、離線、回復副本及收據自身。debug 沿用現有 30 日與 hold／引用保護。其餘依實測成長與回復需求提保留規則，未核定先出候選量，壓縮後可核對與讀回再退場。不得全類別套同一 TTL。

**AC-03｜E2＋E3＋E4**　擴充 `T/test_log_lifecycle.py`、`test_runtime_diagnostics`、`test_pet_lifecycle`、`test_tts_log_paths`。舊隔離例設門檻 4 bytes，寫入 5 後改舊日期再追加 1，文字模式輪替，ab 留下 6。新驗收看實際 Core／Pet 子程序不重啟跨日與跨量、斷線到恢復、同名異內容、檔案占用、兩次維護及可核對尾行序號。對照 `logLifecycle` 和實檔，無輸出的端點列未驗。正式 E 槽故障只取自然事件或另有授權的演練。

**回退**　先 drain、記錄未回補清單，再恢復原 capture 與路由。保留離線及衝突檔，避免同一子程序雙重捕獲。

### P4　真正的歷史分頁及搜尋｜高｜D07

**正式路徑**　`L/qt_web_adapter.py` 的 `historyPage` 操作 → `qt_chat_client.request_history_page` → `V/websocket_handler._handle_fenced_history` → `chat_history_manager.get_history_page`。目前每頁讀完整 JSON、所有 JSONL，再排序與搜尋。`event_append.lines` 已有尾端分塊讀取，末 80 筆測試不能代表翻頁成本。

1. 在 `conversation_history_index.py` 既有衍生庫內建立可重建的閱讀投影，沿用連線、來源比對及重建流程。召回表含合成 episode 且略過部分原始列，不能直接拿來顯示。優先比較額外內容儲存與定位原文的成本，落實其中一種，避免兩套同步投影。
2. 每個角色／對話記錄主檔和事件雙版本、投影格式、來源種類與原序號、穩定識別、時間排序鍵和顯示欄位。無 ID 的舊資料用來源內穩定位置識別，不能寫回主檔。沿用 `_timeline` 的同時戳順序及事件摘要，排除 metadata、system 與合成 episode。頁面只讀所需列，保留 page=0 最新、-1 最舊、120 筆、total／last／number／contextPage 及 changed 語意。
3. 既有 `.index-pending` 有召回用途，必須單獨檢查事件版本，不可假設僅追加事件也更新主檔。追加採增量，回復、重命名、編輯、刪除、格式變更與授權失效時按來源失效。鎖內取一致輸入，鎖外建置，發布前重驗，原子切換已完成版本。嚴禁舊索引復活已刪內容。
4. 搜尋維持既有 trim、casefold 及任意子字串，FTS 只能在不漏召回時加速。中日文、符號、短字串、空查詢採相同結果契約。冷建、損壞或版本不符時只用原 owner 的正確讀取或明示不可用。保留 `A/turns.timeline` 專供操作回執的訊息欄位與識別，不混入展示事件。

**AC-04｜E2＋E3＋E4**　固定 1,000／10,000／100,000 筆混合資料，舊實作作離線比對基準。比對首尾、中頁、搜尋、相同時間、缺時間、跨角相同 ID、Unicode、事件單獨增加、冷建及重建競態。量冷／熱耗時、讀取量、解碼列數、索引膨脹。熱翻頁不再逐頁解析完整來源。實際 Qt 翻頁和選取保持一致，Gateway 回執及既有 Web 使用端不退步。

**回退**　切回 P1 修正後的來源讀法。只重建衍生投影，不降級正式主檔。驗收後移除完全相同的舊分頁計算，保留有測試的修復讀法。

### P5　記憶推論重用與批次取回｜高｜D08

**正式路徑**　`V/agent/agents/basic_memory_agent._format_relevant_memory_prompt` → `character_memory_manager._visible_hits` → `character_memory_sql_index.lookup` 與 `conversation_history_index._query_scores` → `memory_semantics.vector_hits`。多個有效 namespace 可能重複呼叫 `encoder.encode`，語意候選仍逐筆查詢 entry。

1. 先記每輪實際查詢次數、編碼次數、候選數、SQL 次數、FTS、重排及模型耗時。只記統計，不持久化私人查詢文字。區分缺 store、模型停用、短路與真實命中。
2. 由單輪 recall 傳遞可選的查詢向量，僅對相同 actor／turn、相同編碼器與 tokenizer 修訂、前處理、截斷及最終輸入重用。歷史搜尋會清理和截短查詢，關聯查詢也可能換字，實際輸入不同必須重算。取消、換模型或回合結束即釋放。
3. 以批次 SQL 取回候選，保留 namespace、scope、project、history、時間、撤回、superseded 與來源授權判定。延續原 FTS 與向量合併、同分排序及 token 預算。保留模型不可用時的既有可見範圍文字路徑，禁止跨角色共用命中清單。
4. 不移動 Memory Core 的正式事實或 grant，不重複保存中央已持有的經歷。`conversation_history_index._replace_source` 已批次編碼，先量現行效益再決定是否改變重建策略。

**AC-05｜E2＋E3＋E4**　跑 `VT/test_turn_recall.py`、`test_character_memory_manager`、`test_memory_scope_time`、`test_memory_links`、`T/test_retrieval_release.py`。兩角、共享及專案資料，同文不同時間、撤回、無權限、長文截斷、兩模型及停用情境。等價輸入每輪一次編碼，不等價分開。比較命中 ID、排序、引用及最終可見內容，跨角未授權命中為零。回報首字與 recall 延遲分布。

**回退**　還原各查詢自行編碼及原批次前讀法。沿用同一組模型與正式來源，不保留兩套長期快取。

### P6　Launcher 健康與版本檢查解耦｜高｜D06

**現況**　`L/qt_app.py` 的 2.5 秒狀態更新及 10 秒 reconcile 是既有設定。`qt_web_host` 已合併同時查詢，隱藏時跳過 refresh_data。`qt_controller.reconcile_runtime` 先執行 `runtime_revision.inventory`、容量及日誌維護，才進行健康判斷。小於 1 MiB 的輸入目前重讀，大檔已有快取。

1. 量每個 owner 的遍歷檔數、實讀 bytes、雜湊與 YAML 耗時、快取命中、健康探測間隔、UI 顯示／隱藏及維護尖峰。先消除同輪重複讀取，例 `kuro_dpapi.py` 與共用 mcpp 來源；各 owner 的相對路徑和摘要組合仍獨立。
2. 重用 `runtime_revision` 的檔案清單及 hash 規則。依證據擴充小檔快取與異動失效，保留 YAML 排除熱設定、split service、模型及 pin 契約。同大小同時間覆寫、增刪改名、通知遺失、權限錯誤均需驗。偵測不可靠時標未知或需重驗，完整校驗仍可強制繞過快取。
3. 在原 worker 分開健康探測與重型掃描的執行時機，沿用 single-flight。啟動、換版採用及異常重查使用完整核對。較舊世代結果不得覆寫新 boot。沒有可靠指紋時不可用舊 ready 自動重啟新程式，不改 `desired_running`、suppressed、所有權與 closing 規則。

**AC-06｜E2＋E3＋E4**　`T/test_runtime_revision.py`、`test_runtime_capabilities`、`test_owner_recovery`、`test_runtime_diagnostics`。同一檔案變更序列的完整與增量指紋一致。比較閒置與忙碌 CPU、讀取量、健康延遲、版本偵測時間，驗隱藏、退出、重啟及服務異常。成本未下降則保留簡單路徑，記錄實測結論。

**回退**　清掉衍生指紋，啟用原完整 inventory，保持原服務控制途徑。

### P7　Qt 發行資產、舊實驗、共用暫存｜中｜DL-P5／P7／P8

1. `launcher_qt.py` 取得 `VerifiedOwnerBundle`，由 `qt_app` 傳到 host。`qt_control.desktop_status` 目前取 `RELEASE_PIN`，`asset_inventory.capacity` 沒傳入 loaded。從本次成功裝載的 bundle 保存 boot 及 pin 證據，另列磁碟候選、實載、回退、建置與引用。不能把磁碟 pin 當作切換成功。
2. 延用 `qt_web_release.py`、`build_owner_bundle.py` 的 lineage、簽章與 manifest。以版本為單位彙總，逐檔保留原因。88 個指紋格式目錄不等於 88 個有效版本。允許同一版同時有多種保護原因。591 檔未查明以前維持 review。可退場版本先驗封存可還原、同 pin 可開啟，再依實際授權處理。
3. 用 `A/store.py` 的 `Journal.reconcile_lab`、`lab_manifest` 及原工作 operation 查 3 筆舊實驗。比對 actor、project、完整產物、previous、發布及收據，缺證保留原 ID 與原因。不可補造 checkpoint、以預覽清單代替完整成果或重跑未知操作。
4. 共享維護者另處理 `C:\work\engineering\_shared\project-test-temp`。現有登記含 `C:\project\F17 Monitor`，查核當時根目錄未列出，先分辨已搬遷、退役、暫時離線與可選 temp 缺失。缺失不可一律吞掉。每次保存 run ID、模式、時間、逐根狀態、檔數／bytes、busy、保留理由及退出碼。10 個重解析點逐項列歸屬，不跨根追蹤或重計。桌寵不新增同用途排程。

**AC-07｜E2＋E3＋E4**　跑 `T/test_asset_inventory.py`、`test_qt_owner_publish`、`test_qt_web_assets`、`test_lab_manifest`、`test_lab_runner`。實測 pin 已變但舊程序仍載入、缺 manifest、回退及重跑。看後續自然 03:00 同一 run 的全根及桌寵收據。前次 LastTaskResult=1 的原始原因仍未知。共享工具未完成時獨立列外部待辦，不宣稱已修復或阻止無關桌寵功能。

**回退**　恢復對應 bundle、pin 和相容 source，重新驗證載入。已退役資料依每項 manifest 回原位，遇衝突保留兩份。共用登記由其 owner 還原。

### P8　容量趨勢、跨模組快照與回復｜高｜D09、D10、DL-P8

**根因**　`L/asset_inventory.capacity` 讀上一份後原子取代 `local_state/lifecycle/inventory.json`。現有差額不足以重建多日趨勢。`owner_counts` 在寫完 inventory 後才補 DB 計數至 status。`L/data_snapshot.snapshot` 有三庫快照及回讀，`V/memory_maintenance.backup` 則提供記憶與選配工作庫，兩者涵蓋範圍不同。

**容量與狀態**

1. 沿用原 reconcile worker 與本機私有清單，保留最新完整明細與可追溯的變更摘要。以 scan ID、boot、起訖時間、範圍版本、根目錄與 owner 關聯 status。將檔案 pending、DB pending、review、gaps 分列，分清檔案數與工作數。以同輪資料產生清單與狀態，包含回復證據日期及上次成功／本次失敗。
2. 每根記錄檔數、logical／allocated bytes、新增、移除、改寫、改名、未讀、跨槽回補及工作量。以路徑和穩定檔案身分辨識變動，分類由 review 改 keep 不計真實寫入。相同範圍才比對。未知容量不當零，根位置／範圍改變建新基線。測試、工程備份、外部 parser、業務資料分開。保留足以由前期總量與增減重算本期的證據。
3. 長期只保留必要摘要與變更，按實測成長制定摘要彙整及明細退場。監控 `local_state/lifecycle` 自身的快照、收據與殘件，避免把正在寫入的報告計入當輪並造成遞迴成長。檢查中斷後暫存、寫滿磁碟、E 槽不可達與下一輪續行。

**回復集合**

| 內容 | 沿用能力與驗證 |
|---|---|
| History、事件、形成待辦、角色和共享記憶 | `memory_maintenance` 原 v2／v3 匯出及隔離還原。保留舊檔相容，核對來源摘要與兩角實際讀取 |
| Agent Workspace、Gateway、Core | `data_snapshot.STORES` 對應 `agent-work/workspace.sqlite3`、`agent-work/workspace.workspace.sqlite3`、`core/work.sqlite3`，皆位於 local_state。用 SQLite online backup，檢查 schema、完整性、外鍵、摘要、工作關聯、收據、erasures、期次及 unknown |
| AgentSpaces、角色設定、模型、Qt | 由原 owner 產生可驗 manifest，列需複製、可重建、已另存、缺失、回復順序與相容版。核對研究 previous／產物、兩角色模型與 signed bundle，不能單靠存在判定可回復 |
| 外部及機器綁定狀態 | Memory Core、Google、中央語音及授權由原服務負責。記錄重連／重新授權與對帳需求，不能把機密放入一般封存或視為已本機備份 |

4. 完整集合只指定一份權威工作庫快照。可用記憶 v2 加三庫集合；保留 Qt 原 v3 匯出。若同時含 v3 與三庫工作快照，需比對邏輯摘要及時點，差異顯式列出，不任選較新者。記錄 skew、開始與結束版本、來源變更、備份後增量及不完整原因。跨 owner 有變動則重取受影響快照並重驗關聯，無法取得一致切點時標部分完成，正式切換採可核對的停寫快照。
5. 還原至空目錄，先唯讀對帳，禁止為了檢查而實例化會 recover 的 Journal。以隔離依賴啟動相容版本驗兩角讀取、翻頁、研究成果、日程與未決操作。正式回復前另核對備份後已執行的操作及外部結果，不能將舊帳本直接重新派送。

**AC-08｜E2＋E3＋E4**　跑 `T/test_work_archive.py`、`test_asset_inventory`、`test_owner_recovery`、`test_schedule_core`、`test_schedule_notifications`。隔離故障測試含 WAL 未 checkpoint、跨庫變更、缺成員、損毀、未知結果與重入。正式驗收取連續自然盤點與跨日樣本，對照 status 和檔案，逐期重算差額與未解部分。須有實際隔離還原收據。正式覆寫資料庫不作為一般測試。

**回退**　保留舊 inventory 可讀格式及最後已驗集合。新摘要失敗不抹掉舊成功時間。正式回復需相容程式、schema、WAL／SHM 處置及切換後增量對帳，不能只 revert 程式。

### P9　雙角色前景互動與背景排程｜高｜DL-P4／P8

**現況**　`A/runtime._drive/_dispatch/_retire`、`store.Journal` 與 `life_budget` 已有 wake、deadline、claim、attempt、前景忙碌判定及本地作者占用。現行特定自主 choose／write 路徑有單一 local_inference，占用時可見 1 秒延後；部分 chat 延後為 3 秒。它們是既有策略，並無證據適合所有模型。

1. 先分段記錄 due、喚醒、排隊、claim、模型等待、執行、落盤、通知及完成。區分 actor、模型實際執行位置、共享 GPU、外部工具等待、播放占用及使用者設定的預算／休息窗口。不改角色自主決策、模型偏好和原有權限。
2. 延伸現有 wake／touch，於資源釋放、對話結束、解除暫停或模型恢復時重判。整合重複的 busy 判定函式，保留派工前與真正推論前兩次檢查，中途狀態可能改變。以量測選擇本地同時執行數及必要定時喚醒，避免忙等或遺失喚醒。未取得資源前不虛耗推論預算。
3. 用原 job、series、step、attempt、operation ID 與 Journal 交易維持單次認領。前景優先時保留背景進度與等待理由，測長時間連續聊天後能否恢復。非衝突工作可重疊，共享播放依原順序。不得因切換焦點而切換作者，不把等待中的操作當已取消。
4. 2026-12-27 14:00 的兩筆 explore 依原期次查 jobs、steps、events、commands、成果及 nextJob。若時間已過，從歷史讀回當次 ID；有延後或取消則列證據。未發生的外部副作用不可為補驗收而手動重送。Core Schedule 通知另驗 lease、ack 及未知狀態。

**AC-09｜E2＋E3＋E4**　跑 `T/test_agent_workspace.py`、`test_autonomous_life`、`test_life_v3_wake`、`test_work_isolation`、`test_work_transport`。覆蓋 Kuro 聊天＋Yuki 研究、反向、同角搶占、同時到期、切焦點、模型失聯、取消、跨日、重啟與 UI 斷線。比較前景延遲、背景最久等待、有效完成量與預算，無錯角、重複認領、漏期或不明失聯。自然案例與模擬案例分列。

**回退**　還原原調度判斷與喚醒策略，保留已完成步驟、外部回執和下一期。不可清表重排。

### P10　長期穩定性與 Compute Hub 評估｜中，跨階段驗收

1. 比較整合前後同一使用情境，涵蓋閒置、隱藏、兩角文字與工具、播放、定時探索、維護撞期、離線恢復及跨日。收集 CPU、記憶體、handles、執行緒、I/O、WAL、待辦年齡與新增／釋放量。以工作量和快取暖機解釋成長，保留能看到多個自然週期的證據；一次啟動不能代表長期穩定。
2. 正式採用時沿用 `kuro.cmd status`、`boot`、`restartRequired`、`adoption.owners`、`capacity`、`logLifecycle` 與兩角 session。比對 source、installed、running、consumer，分列 Chat、History、記憶、研究、Core、Pet、Voice 的實際結果。只看端口或程序存活不足。
3. 對照 `C:\work\engineering\Compute Hub\verification\Compute-Hub-F17-Handoff-20261227.md` 的 Hub P2／P4，先核對該專案當前檢查、相容映像與已完成工作。只評估獨立實驗、參數比較及離線向量重建。`A/lab_runner`、`lab_guest`、`lab_manifest` 保留 Docker 與成果契約。即時決策、語音、正式記憶、Journal、排程、授權及正式寫入留原端。
4. 用同環境摘要、固定輸入與種子，比較本機最佳化批次、F17 整批，必要時再比較分片。總時間含序列化、傳輸、排隊、啟動、運算、回傳、驗證與寫入。以總完成時間、前景改善、有效工作量和品質判定是否值得。遠端只用允許跨機的必要資料，隔離測試先用合成樣本。
5. 依原工作與輸入 revision、模型版本、產物摘要核對。中途撤回、刪除或來源變更則拒收過期結果。回應不明先查原收據，重複回傳只採用一次。節點不可用時可回到本機可重算工作，保留原操作身分，不讓兩端競爭發布。

**AC-10｜E3＋E4**　交付長時間趨勢、完整週期事件、故障與恢復收據、版本採用矩陣及分流判定。真機比較需雙端收據與本機 consumer 查回。無收益時保留本機可結案；缺真機或資料授權時標未驗，不能宣稱已加速。分流評估不阻擋獨立的本機修復發布。

**回退**　不再提交新遠端工作，查完在途任務與採用紀錄，恢復本機重建。保留 Hub 原服務及其他專案設定。

## 4. 重複及舊邏輯退場清單

每項在相應 P 階段一併實作、測試與清理。交付時列出原 caller、現用 owner、移除符號、剩餘引用及保留理由。沒有可達性證據的歷史檔案不列入批刪範圍。

| 範圍 | 合併或移除 | 保留及驗證 |
|---|---|---|
| P1 主檔與事件 | 合併多處重複持鎖復原順序，移除先算 revision、後復原的分支 | 須留目錄配對鎖、路徑鎖、意圖校驗及通用原子寫入。`memory_formation` 和 `personal_experience` 也使用 `_write_history` |
| P1／P4 舊 WS | 盤點 `_message_handlers` 的 list、fetch、create、delete 與 `_handle_fenced_history`。共用讀取與投影，去掉同次重讀；逐角色核對註冊與路由後才刪無 consumer 的 handler | qt-primary 提前分流，其他連線仍可能使用一般 handler。保留舊 delete 的 `history_protocol_required` 拒絕、Gateway 唯一刪除與重試收據。不能把拒絕分支改成直接刪檔 |
| P2 事件 | 單聊、群聊與記憶結果改用同一非同步提交入口，刪除事件迴圈中的同步直寫及重複錯誤處理 | 各事件專屬內容、工具狀態過濾、usage 去重與既有同步 writer 仍有用途 |
| P3 日誌 | 遷移 Core、Pet 直綁 ab 的診斷路徑，清查 reader 後移除無人使用的特例與舊檔定位 | `out_path/err_path` 若有相容呼叫可別名到同一實檔，不重新分寫。Mail、Voice、事故檔另有契約 |
| P4 閱讀 | 合併時間軸排序、revision、查詢和失效規則，移除每次暖頁全讀重排 | UI、召回 episode、Gateway 文字回執用途不同，不共用錯誤資料形狀 |
| P5 記憶 | 合併等價 encode、逐筆 SELECT 與重複 JSON 解碼 | 分開資料可見性、模型與查詢修訂、文字降級、連結與重排 |
| P6／P7 版本 | 去除同輪重複檔案讀取及各處另猜載入版本的判斷 | 共用檔案仍屬多個指紋群組。保留 signed bundle 驗證、啟動 pin 與回退關聯 |
| P7／P8 盤點與備份 | 共用分類與資料庫檢查，合併集合內重複工作庫副本。清理未被使用的臨時程式與過渡雙寫 | 手動完整 audit 與每小時子集範圍不同。v2／v3 還原、歷史驗收文件及正式備份不能當作死碼 |
| P9／P10 排程 | 資源判斷回原 life_budget、工作派送回 Journal、遠端回 Hub，刪驗證完成後的平行試驗入口 | 不合併 Core 和 Workspace 的工作狀態。保留發布前再驗、舊版本必要 reader 與未知回執查詢 |

**刪除判準**　先查 imports、動態 dispatch、Qt Signal／Slot、WS 角色、Gateway op、CLI、設定、排程、建置、測試及實載 bundle。以相同輸入比對新舊輸出，驗正式 caller 已轉接且只有一個 writer，再移除舊分支、無效設定與過時測試替身。需相容者保留薄轉接與明確移除條件，不留永久雙軌。原驗收文件、故障回退資料、未追蹤 WIP 與無權處理的外部資料不屬於程式去重。

## 5. 執行、證據與封版

- **開工**　核對最新 HEAD、Git status／diff、工作區依賴和有效版本。沿用現有測試環境與 `C:\work\engineering\_shared\project-test-temp\ProjectTestTemp.ps1`。隔離 History、記憶、AgentSpaces、SQLite、log 和 port，測試暫存只進本專案 temp。私有資料及驗證大檔不進 Git。
- **量測**　記錄硬體、Python、模型摘要、工作負載、觀測時段、冷暖、樣本數、耗時分布與錯誤。相同輸入交錯比對，先驗輸出一致再比較速度。樣本規模為壓測點。新增併發、間隔、重試或保留限制需附契約或量測與代價。資源分批後由原 owner 續作至完整結果或有證據的失敗終態。
- **整合**　對照各 AC 做差異審查。為 P1、P2、P4、P5 同時改到的資料路徑加一組跨階段回歸，驗「工具事件中斷 → 重啟 → 翻頁 → 續聊 → 記憶檢索 → 改名 → 封存還原 → 隔離刪除及重入」，原 ID、順序、作用範圍與回執全程一致。另測雙角、跨日、跨槽與長時間業務。
- **發布**　依後續授權使用既有 Launcher。換版前確認實載 boot、兩角活動、在途操作及可回退版本，必要時走 `kuro.cmd restart --expected-boot <原 boot>`。Qt 資產變更需核對發行與簽章。發布後由受影響 consumer 讀回，Git／Build／Installed／Running／Consumer 分列。沒有變更的網站或共享服務不跟著發布。
- **回報**　每項提供 task_id、revision、build、基線與實載、AC、狀態、失敗前後證據、差異、重複入口處置、測試命令與收據位置、剩餘未知及回退點。自然時點未到、需外部 owner 或未授權的演練分列，不能算通過。受影響資料一致性、角色隔離、已確認事件遺失、重複外部動作或無法回退時不封版。
- **本次文件驗收界線**　僅核對計畫、責任邊界、引用及本機落盤。任何程式改善、刪除舊分支、Windows 回歸、正式切換及長期效益都需另有實作證據。
