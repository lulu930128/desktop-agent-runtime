# Kuro Agent Foundation & Autonomy｜Persistent 長期架構演進

更新：2026-12-13。本文件是使用者自行開啟 GPT-6.3 Astra Persistent 長專案時的研究、規劃與實作目標入口，不是一次性 Plan-only 工作，不是固定技術架構，也不代表功能已實作。由使用者在 Codex Persistent 工作中決定實際執行範圍；依當次有效授權進行調查、真實 API 實驗、設計、分階段實作與驗收。本文件不要求另開 Codex Job、不指定 Bridge 模式、不因研究階段結束而終止整個專案。

> 2026-12-14 執行索引。下文保留開工前的問題、假設與成功條件。請先看[驗收與收尾](Acceptance.md)、[進度與試驗](Progress.md)及[操作指南](../../guides/DesktopAgents.md)。其中包括正式雙角色桌面、三人協作、本機研究模型的測試範圍，以及仍需外部帳戶持有人處理的問題。

## 1. 產品方向與不可降級的目標

Kuro 是長期與使用者相處、協助生活、工作、學習與研究的個人 AI Agent 系統，也是使用者持續研究 AI 的載體。使用者會在真實生活中使用、觀察、研究及改善它，而非只把它當成桌寵動畫或工作清單。

這次演進的主要產品目標，是從單一活動角色轉為真正可同時運作的多 Agent。以已有 Kuro 與 Yuki 作為首版，之後應能增加第三個乃至更多角色（包含使用者自行研究的純本地模型角色），而不再大規模修改底層。兩個角色必須能同時出現在桌面、保有各自上下文與工作，能被單獨交談、共同討論與分工協作；不得以角色熱切換、同一 Agent 扮演兩個人格或只顯示兩張 Live2D 模型取代此目標。

每個 Agent 有穩定身分、獨立人格、專屬記憶、模型配置、會話、研究興趣、工作狀態、成果及工作區。使用者的個人資訊、個人經歷、行程、規劃與正式工作事實依現有及有效授權供角色共享；保存原始來源角色、conversation/turn、事件時間、版本與更正，分辨親身經歷、轉述、假設、角色觀點及使用者事實。共享資料不等於共享角色記憶。

角色可自主選擇研究題目（不必迎合使用者興趣）、追蹤資料、保存成果、跨日續跑、彼此交流或交接，值得交流時再主動發言，沒有新內容不強制通知。保留使用者掌控的原始人格設定，允許角色在自身人格範圍演進觀點、興趣及表達，版本與成長歷程可回溯及回復；不藉人格修改工程程式、系統政策、工具權限、其他角色或正式共享事實。模型、語音、Live2D、工具及記憶能力可獨立演進。

長期目標見 [ProductVision](../../product/ProductVision.md) 與 [OperatingModel](../../product/OperatingModel.md)；本計畫把它們具體化為可驗收的工程工作。首版雙 Agent 是主要交付目標，不能降級成未來預留；不要求首版同時完工所有前沿研究。

## 2. 現況證據與既有成果（2026-12-12～13 基線）

以當前 checkout、effective config、正式 owner 與 Runtime 重新核對。下列為已取得的歷史證據，不代表所有項目至今未變。

- [12/12 基礎 Review](../kuro-foundation-20261212/Review.md) 掃描 276 個主要程式及支援腳本、約七萬行；[Progress](../kuro-foundation-20261212/Progress.md) 第一版修復 10 項、184 項隔離測試通過。包括重複取消稽核、v5 schema 檢查、經歷備份缺件、記憶版本與身分、形成待辦、History 事件一致性、專案模板、Today 單一來源故障、Mail 原子更新與設定鎖。昨天記錄尚未正式採用；今天 Launcher 已換版，實際載入及正式資料讀回仍須逐項確認，不重做有效修復。
- [12/13 Speech V3](../kuro-speech-pipeline-v3-20261213/Progress.md) 已有正式採用 revision 9b33da4a7cfe3029 證據：281 Python、23 Node 測試，8/8 隔離 Qt Chat→真實中央 TTS→正式 Pet、13/13 段播放 ACK，包含 4 自然模型回合、1 故障注入、3 重播。舊失聲 12 種同測資由 1/12→12/12；非普遍成功率，正式主視窗長期自然對話、其他角色及聽感仍待驗。保留 Speech V3 精簡口語、純口語 recovery、舊格式相容、私有失敗 Log、音訊回執及安全語意，不再重造已修的 V2 問題。
- [12/12 K09](../kuro-k09-20261212/Progress.md) Kuro 情緒、動作、試聽已正式採用；其他情緒／Yuki 動作／正式切角及長期表現未全驗。現有 Yuki persona、模型與聲線映射沿用，不重建原始角色素材。
- 12/13 Reviewer 觀察 Conversation PID 54440、Pet 25680、Voice 47592、Kuro last_inference=passed、qt-primary 已連線；此為快照，後續重新讀回，不以服務在線代替全部業務驗收。
- Personal History V2 有 12/12 正式採用證據。12/13 `/launcher/status?experience_probe=true` 讀回四組 capture/read grant 一致，但 Kuro/Yuki × casual-chat/desktop-agent-runtime 首頁皆 0 筆；這不代表中央資料全空。真實經歷形成、提交、讀回、來源歸屬及跨角色使用尚需確認。LLM log 同時有 memory-core 未在 Server Manager 警告，現有 mcp_servers.json 未列 memory-core。中央經歷 Host API 與記憶 MCP 是不同路徑，應查其預期用途、是否刻意分離及實際缺口，不推定整個記憶失效或擅增權限。
- Core GET /health 未帶憑證回 401，不能判定掛掉；Workspace 的唯讀 SQLite 檢查因 WAL_SIDECAR_UNAVAILABLE 無法完成，正式庫完整性未知。沿既有合法 owner／診斷能力核對，不能把工具限制當成程式缺陷。
- 本次基線 main 83923e89；上一輪健檢 118 個未提交變更，建立本文件後讀回 119 個，均為工作中狀態而非乾淨 release。保留現有 WIP；開始時重新核對 HEAD、其他進行中工作、實際設定及受管服務身分。歷史證據依賴當時 source/config，不任意 reset 或從舊 HEAD 覆蓋。

## 3. 已知問題、風險及需要加強的方向

分類：Confirmed Defect/Gap 是已取得的缺陷或功能缺口；Architecture Risk 是有 source/重現依據但未證明現行正式資料受損；Unverified 是尚缺 E2E；Research Goal 是尚待實作的產品目標。以下優先順序是依影響與依賴的起始建議，Astra 可根據新證據修正。

| ID／初始優先 | 類型與現況 | 真正改善成果 |
| --- | --- | --- |
| F01 高：基礎修復採用 | 12/12 十項已修，今天有換版，但部分正式資料、遺留稽核、鎖、backup/restore 與正式 consumer 未驗 | 確認已載入哪些修復，逐項讀回必要正式契約，檢驗可恢復性；不是再修一輪已好的程式。 |
| F02 高：對話持久化 | History/事件/形成待辦與收據分散於檔案，跨檔 crash consistency 風險；100 則合成訊息最終 JSON 31,236 B，歷次完整序列化合計 1,608,792 B（51.5 倍，非實體 IO） | 穩定 conversation/turn/message/operation identity、可靠寫入與 recovery、長對話效能、索引一致性；量測 100/1000/10000 則等代表性規模、並行與中斷後再決定 JSON journal、SQLite 或其他方案。 |
| F03 高：長期記憶 | 已有本地角色／共享／專案記憶、索引及中央授權形成；真實跨角色 E2E 未證、四組首頁空、memory-core MCP 路徑待查 | 正式 capture→形成→原 owner→receipt→召回→更正，正確來源角色、版本、時間及刪除語意；查是否有未處理作業、資料過濾、授權或 recall 問題；不盲目回填或造假記憶。 |
| F04 高：多角色核心 | Confirmed architecture gap：Qt 單主連線、單 active context/turn、Pet 單視窗；現有 hot switch 不能代表多 Agent | 兩個以上 Agent 同時存在、獨立思考/工作、各自 Live2D/TTS、共同討論及分工；第 4 節具體化。 |
| F05 高：工具生命週期 | K01 已有 discovery、schema、動態 tools、Workspace 等；確認與恢復、跨步驟、重連、結果未知對帳尚需驗。通用與 domain 特例需核對 | 已授權能力正常調用、可完成多步工作；用原 operation/receipt 恢復、不重複副作用；工具 identity、參數、實際執行/結果、角色與工作可追溯。 |
| F06 高：工作與排程 | Core Schedule／Today 有 owner；其他來源多為當次投影，長期 task、handoff、跨日延續與 proactive 未完整 | 真正可持續工作，保存目標、計畫、owner、來源、結果、待辦、checkpoint；兩角色可分工與接續，遇阻清楚保留工作而非遺失。 |
| F07 中高：OMI／外部整合 | OMI 對話分析已有；Core OmiIntegration.work() 曾查仍 MISSING、executionAvailable=False，canonical cache consumer 未接通。Mail/Study/Calendar 背景與 freshness/來源狀態依實際設定 | 實際接通合法來源並讀回可用工作／研究資料；沿 OMI、學習 Hub、Calendar、Mail 等正式 owner，不複製市場、日曆或學習 truth；來源缺失時其餘工作不被拖垮。 |
| F08 中高：角色設定與外觀 | 昨日 source 指出暱稱、試聽映射曾綁定兩角色；服裝、表情、模型參數與共用 presentation state 可能互相串用，尚未確認正式錯套 | 角色 registry、persona、voice、model、資產與呈現狀態可配置及獨立載入；新角色主要新增設定/資產，不修改大量分支；驗 A/B 同時出現、切換/關閉/恢復。 |
| F09 中：記憶及推理效能 | 歷史 LoCoMo 混合召回 53.16%、多跳 19.65%、precision 10.70%，不代表最新效果；記憶候選多次讀寫、全量 context、tool discovery 成本待量測 | 代表性自然語料、來源歸屬、跨日期/關係/multi-hop、誤召回、更正及 p95、token、成本；改善可證瓶頸及批次，不預設新資料庫或硬上限。 |
| F10 中：語音／互動 | V3 已修失聲主路徑並驗收局部真實播放；雙角色聲線、輸出 routing、實際自然成功率、聽感與不同 Provider 未驗 | 沿 V3、實際 voice/ACK 與 request 關聯；擴展多角色呈現，不因 metadata 或某一角色故障讓全體無聲。 |
| F11 中：Runtime 與工程治理 | source_revision 未完全涵蓋 prompt、persona、project pack、資產及所有 effective config；Qt controller、附件及語音責任較集中；先前有疑似憑證輸出問題，另案核對 | 正確識別實載版本、模型及配置、release/adoption 與恢復；依實測拆分真正耦合，保留語音錯誤診斷；不把治理文件更新當行為完成，不輸出憑證與私人內容。 |
| F12 研究：自主活動與人格演進 | Research Goal，未完成完整持久化研究與 persona 自主演進 | 自主選題、工具探索、成果、日後回顧、自然通知；角色自身人格版本可更新、可比較與回復；與使用者事實及工程 policy 分離。 |

證據入口：[Backlog K01–K11](../../product/ModularImprovementBacklog.md)、[Roadmap](../../product/Roadmap.md)、[架構索引](../../architecture/index.md)、[個人經歷契約](../../architecture/PersonalExperience.md)、[Core Persistence](../../architecture/CorePersistence.md) 及 12/12、12/13 工作紀錄。依實際需要擴查。若發現已改善或新缺陷，保留舊證據與更新分類，不把這份清單當永久事實。

## 4. 多 Agent 目標架構（邏輯責任，非指定實作）

### 4.1 必須先處理的現有接縫

下列位置已透過 Source 確認，行號為 12/13 查核時，實作前重新定位：

| 位置 | 現行行為與演進要求 |
| --- | --- |
| Open-LLM-VTuber/src/open_llm_vtuber/websocket_handler.py:940–944 | qt-primary 連線具有排他性。保留 Qt 唯一管理 UI 不成問題，但不要以連線唯一性限制 Agent 數量；可在同一 UI multiplex 多個 Agent，或選擇其他經證實可行的方式。 |
| 同檔 :1119–1145 | conversation identity 綁目前 client/context/history；qt-primary 的 GROUP 訊息直接返回。原有 group code 不等於正式多 Agent 已可用，需追實際分派及權限。 |
| 同檔 :1414–1460 | current_conversation_tasks、client_contexts、primary_outputs 以 client_uid 查找；同一主 client 有 active turn 時拒絕新 turn；PrimaryConversationOutput 取得全部 pet-presentation 連線。多角色需要明確作用域、目標與相關回執，不能直接複製廣播或移除檢查造成串角。 |
| Open-LLM-VTuber/src/open_llm_vtuber/routes.py:76 | switch-profile 以活動 frontend session/default context hot switch；未來把焦點、角色載入、會話、Agent 存活及模型設定分離，保留必要的相容入口。 |
| pet-electron/src/main.js:1626 | 現行 createWindow 建立單一 mainWindow。要支援 Kuro/Yuki 同時在桌面出現，評估同 renderer 多 model instance、獨立視窗／renderer 或混合方案；不要把兩個角色變成兩套完整桌寵服務。 |
| kuro_launcher/qt_controller.py、qt_chat_client.py、project_manager.py、presentation state、tool_review | 核對 profile、角色資產、設定、會話、工作、tool confirmation 與 lifecycle 所有依賴單 active role/client 的路徑。保留單一 Qt owner 與原業務授權。 |

### 4.2 核心邏輯與資料權責

```mermaid
flowchart TD
    UI["Qt：管理、個別對話、群組、工作與診斷"] <--> R["Agent Runtime：身分、路由、生命週期、協作"]
    R <--> A["Kuro：人格／模型／會話／工作／專屬記憶"]
    R <--> B["Yuki：人格／模型／會話／工作／專屬記憶"]
    R <--> C["其他 Agent：同一契約，可純本地模型"]
    A <--> W["共享工作／事件／成果引用"]
    B <--> W
    C <--> W
    A <--> M["Memory Core：使用者共享事實及來源"]
    B <--> M
    C <--> M
    R <--> T["已授權 MCP／API、Core、既有 Provider"]
    R --> P["Presentation 路由：角色、語音、動作、播放回執"]
    P --> K["Kuro Live2D"]
    P --> Y["Yuki Live2D"]
    P --> X["其他 Live2D／可選 headless"]
```

圖中責任不是要求每格新增 class、服務、資料庫或程序。對比同 Host 多 context、獨立 worker／process、混合運行與資源共享，用實際程式能力、隔離需求、並行吞吐、故障及恢復成本選擇。Qt 可保持唯一管理主 UI；每個 Agent 的核心身分不綁 UI session、active profile、某個模型或 renderer 的生命週期。

| 責任 | 設計要求 |
| --- | --- |
| Identity & lifecycle | 穩定 Agent ID 對應原角色 UID（沿現有識別，不任意遷移）；角色顯示名、人格版本、模型配置、conversation ID、turn/request、task/operation、presentation instance 各有明確用途。UI 焦點不是 Agent owner；角色顯示/隱藏不必停止其工作；單角色可暫停/恢復/取消/重啟，故障不必連帶停止其他角色。 |
| Session & execution | 每個角色獨立上下文、工具執行和會話／工作狀態；同一 Provider/工具共用能力但 request 身分與資料分開。非衝突工作合理並行；同一會話、共享 writer 或模型的必要序列化應有契約或測量依據。 |
| Shared facts & private memory | 中央 Memory Core 是獲授權共享經歷 owner，原始 History、角色專屬記憶及研究成果沿適合 owner 保存；角色間交換資訊留作者、來源與用途。不能將 A 的私人經歷、觀點、假設或研究當 B 親身記憶／使用者事實。修訂及撤回可追蹤，不重複形成。 |
| Collaboration | 支援委派、接受、進度、結果、交接、取消、共同討論。每個工作具有穩定身分、執行角色、相關來源及目前狀態；交接不能讓兩角色重做相同副作用。可針對同一問題討論與互相批判，但須有真實目的及停止/完成語意，不為維持活躍無限互相回覆。 |
| UI & Presentation | 一個 Qt 主入口管理多角色，使用者可選擇個別聊天或群組、查看發言者與工作狀態。至少 Kuro、Yuki 可同時在桌面顯示，獨立位置、縮放、服裝、表情、動作、顯隱及選取；同一 Agent 可在沒有 Live2D 或 TTS 時繼續文字/工作。角色 A 的輸出不驅動 B 的嘴型、音訊、表情或狀態。 |
| Voice routing | 沿既有 Speech V3 和中央 TTS owner，語音與播放回執明確對應角色、turn/request/segment、presentation instance。允許兩角色先後自然發言、合理調度音訊，並行推理不要求兩段聲音強制重疊。模型載入、語音合成、播放、取消及遲到 ACK 分開處理；保留聲線與模型映射，不為每角色複製 Voice runtime。 |
| Tools & domains | 共享工具基礎設施、現有 MCP/API、source-specific policy、正式 owner、交易與回執；Agent 身分不是額外權限。兩角色可各自使用允許的工具，不因熱切換丟失 task 或令另一角色取得授權。UI/role/prompt 不代替業務執行 owner。 |
| Agent workspace & evolution | 各自保存研究資料、筆記、來源、目標與版本，允許分享；persona 原始基線由使用者掌控，現行自身人格可有界更新，保留版本、理由、時間及回復。指定本地角色推理不暗中切雲端，網路／工具權限另依實際配置。 |

事件契約可使用 agent_id、conversation_id、turn_id、request_id、operation_id、task_id、source_agent_id、presentation_instance 等現有或等價身分欄位；此處是責任示例，不強迫所有事件帶所有欄位或重新命名已正常運作的契約。路由、過期事件、取消及權限以真正 owner 可驗證為準。

### 4.3 必須能真正使用的雙角色情境

1. 同一桌面顯示 Kuro 和 Yuki，各自有外觀及位置；選擇 Kuro 對話時 Yuki 仍存在，可直接向 Yuki 發話，不以換角模擬。隱藏／停用一個角色，另一個仍可使用。
2. Kuro 執行真實公開論文查詢、等待工具或模型期間，Yuki 同時完成自己的工作或使用者對話。驗證兩個獨立 request、實際重疊執行及各自結果；若有共享 TTS/GPU 序列化，記錄真實瓶頸，不以整體串行作默認。
3. 使用者指定兩人共同研究；各自得到真實資料、保留來源／作者、互相交接、討論或彙整。任務關閉再開或重啟後可依原身分續接，不重複外部操作。
4. 用授權或隔離合成使用者事件驗證 Kuro 接收、形成、保存、Yuki 召回時明確知道來源是 Kuro，而不把 Kuro 的角色專屬經歷當自己的。更正與後續讀回一致。
5. 各自正確的 persona、語音及 Live2D；A 發言/停止/故障/遲到 ACK 不串用 B。測實際 Pet 呈現及獨立控制，保留文字與 History。共同討論的語音可以正常輪流，不必同時播兩人。
6. 用第三個設定化角色／隔離 fixture 驗證擴充路徑不被兩角色名稱或固定數量寫死。純本地模型角色為後續真實研究方向，不強制本次先訓練新模型。

## 5. 工作包（可重新排序及修正）

| 包 | 方向 | 可驗收交付 |
| --- | --- | --- |
| E01 基礎可靠性 | 重新核對 F01/F02/F11 | 已修採用確認、資料完整性、恢復、版本識別與合理 persistence 選擇，保存既有資料與回退。 |
| E02 記憶與經歷 | F03/F09 | 形成與回執、跨角色共享／專屬記憶、召回品質與更正、批次及長期成本，正式 consumer 的真實讀回。 |
| E03 Agent 核心 | F04/F08 | 可擴充 identity、context、model、role/assets、session、工作與 presentation 路由；能同時存在，而非 active profile singleton。 |
| E04 工具與執行 | F05/F07 | 真實 MCP/API 工作、多步驟／回執／未知結果／重連、有效授權與來源責任，至少代表性新來源不需改一堆核心分支。 |
| E05 持久工作與自主研究 | F06/F12 | 可保存及跨日續跑的工作生命週期、角色工作區、真實公開研究、自然主動交流與成果。 |
| E06 雙／多 Agent 產品切片 | 第 4 節 | Kuro/Yuki 正式雙角色同時出現、獨立工作、對話、共享事實與協作；具體 UI/Voice/Memory/Task E2E；不能只有概念圖或 mock。 |
| E07 人格演化 | F12 | 基線、現行自我設定、版本及成長研究、回復與權責；角色可在獲授權自身範圍自主調整，不需每次人工重複審查。 |
| E08 模型與互動 | F09/F10 | 真實模型/本地適配、prompt/context、語音/Live2D/工具/效能，觀測自然使用、延遲、tokens 與可靠性。 |

依依賴與可交付功能組合工作包。優先完成雙 Agent 可用的端到端路徑，並逐步接入持久工作、研究與人格演進。不要預先讓所有研究成為首版上線條件，也不要把需要的底層改革永久延期。設計發現更有效做法可直接調整，保留原因及原始成功條件。

## 6. 真實 API、模型與 Runtime 實驗

使用者明確希望 Codex 實際 call 外部 API 驗證，不是只看 Source、tools/list、mock 或生成概念圖。沿既有有效授權、已設定 Provider、MCP 與正常 owner，使用真實呼叫與可讀回結果。使用既有額度和可用服務，充分發揮批次及併發；不自行設定任意很小的固定工作量／請求上限，不自行開通額外付費服務。實際可用能力依服務、模型及授權檢查。

| 類別 | 代表性真實驗收 |
| --- | --- |
| Model API | Kuro、Yuki 以各自 persona/context 進行實際 completion、必要工具呼叫、不同模型或現有可用 Provider 對照；並行請求、角色辨識、失敗恢復、自然語音與 tokens/延遲。先確認現有真實模型契約，不能把工程 Codex 模型等同桌寵模型。 |
| MCP / Domain | 真實 OMI 唯讀研究與 canonical evidence、日英 Hub、Project Workspace、公開資料查詢等；按設定與實際需求選擇，分辨 endpoint、Agent tool call、正式 consumer、來源與結果。MCP 名稱／schema 存在不證明功能可用。 |
| Memory Core / Calendar / Mail | 沿 Host/adapter/owner 核對 scope、grant、freshness、回執及讀回。採合成／隔離資料或獲准範圍驗證寫入、形成、跨角色與回復；不未授權回填私人歷史、不改正式行程或對外發信。 |
| Autonomous research | 實際透過既有網路/搜尋工具或公開論文 API（如 arXiv、Crossref、OpenAlex，依契約選擇）取得研究題目、摘要、時間與來源；兩個角色各自研究／合作、保存可追溯成果。不要用模型假裝查過資料。 |
| Voice / Live2D | 真實中央 TTS 與既有聲線、實際 renderer/playback ACK、兩角色路由；測試不破壞現有資料或干擾正式互動，正式採用由有效授權與受管 owner 處理。 |
| Persistence / concurrency | 可重現壓測、異常中斷與恢復、雙 Agent 非衝突工作、共同 writer 競爭、角色關閉/重開、長對話及重啟讀回；資料正確與任務完成同時驗證。 |

記錄實際 API/模型/owner、樣本、來源、目的、時間、耗時、並行重疊、成功/失敗、回執、tokens/成本（能取得時）、資料品質與限制。區分正式 API、真實 Provider 的隔離實驗、正式桌面、synthetic replay/mock 及未測；不輸出憑證、token 值、非必要私人原文。單次成功不替代完整真實流程。

可在已有授權及實際能力內直接研究、讀取、測試與完成合理工作；本文件不授予交易、發信、對外發布、額外付費、改權限、清除／覆蓋正式私人資料等額外副作用權限。正式遷移、實載採用、commit/push 等依使用者在 Persistent 中的實際授權及既有 owner。遇權限或不可取得資料，保留具體終態及可獨立完成部分，不繞過、不默默降級模型。

## 7. Persistent 長計畫工作方式與工程交付

使用者會自行開啟 Persistent 長專案，本文件不綁定一次性 Turn、Job、模型 effort、Speed 或 Plan-only 模式。Codex 依使用者實際選定的工作模式、工具與授權，持續進行證據調查、制定／修訂計畫、依依賴實作並驗收。研究到收斂即可進入已授權實作，不需為普通工程操作增加額外人工關卡；未取得的高風險授權不從本文推定。

- 先核對當前 checkout、[AGENTS.md](../../../AGENTS.md)、產品願景、舊驗收及本文件，建立目前 Source／載入／資料／Consumer 狀態，補證真正缺口。
- 以既有 agent-runs 位置維護必要的 Current State、決策及實測結果、Completed/In Progress/Pending/Blocked/Unverified、下一步；可以按工作量擴充具體 Plan/Progress/Evidence，但不要因形式複製大量文件。中斷或 context compact 後沿現有紀錄和同一工作身分續接。
- 以資料權責、正式路徑、真實業務功能為成功基準。拆分可恢復工作，保持整體完成目標；限制、併發、timeout、retry、batch、測試範圍及新增架構由契約或實測支持。保留現有 WIP、資料、權限與健康功能，不無故新增平行 service/manager/queue/store。
- 每一個實作工作包要有 source diff、適當 targeted tests、實際 API／consumer 證據、必要的 migration、正式採用與回退方式（依授權執行）。不以 Job success、HTTP 200、mock、restart 或單元測試通過代替全部功能完成，不強制每次全量回歸。
- 重大設計可以由 Astra 自由研究、推翻本文件建議、提出更簡潔可靠方法並實作。不能任意縮小產品目標或把需要完成的功能改為僅預留；若取捨會改變使用者需求，清楚記錄具體原因與影響。

最終交付應能回答：原始問題哪些已真正解決？Kuro 與 Yuki 是否已同時可見並各自獨立工作、協作、召回與發聲？是否沿真實正式路徑？加入第三角色需要改什麼？哪些前沿能力已落地、哪些待研究？真實量測、驗收、既有未驗、限制、回退及下一個工作包是什麼？

## 8. 參考入口

- [ProductVision](../../product/ProductVision.md)、[OperatingModel](../../product/OperatingModel.md)、[Roadmap](../../product/Roadmap.md)、[QualityBar](../../product/QualityBar.md)、[ModularImprovementBacklog](../../product/ModularImprovementBacklog.md)。
- [RuntimeArchitecture](../../architecture/RuntimeArchitecture.md)、[OwnershipMap](../../architecture/OwnershipMap.md)、[DataLineage](../../architecture/DataLineage.md)、[PersonalExperience](../../architecture/PersonalExperience.md)、[CorePersistence](../../architecture/CorePersistence.md)、[ResearchBoundary](../../architecture/ResearchBoundary.md)。
- [Foundation Review](../kuro-foundation-20261212/Review.md)、[Foundation Progress](../kuro-foundation-20261212/Progress.md)、[K09 Progress](../kuro-k09-20261212/Progress.md)、[Speech V3 Progress](../kuro-speech-pipeline-v3-20261213/Progress.md)。

此版取代先前的短期 Plan-only 工作包。使用者已停止之前 Bridge 派送的計畫 Turn，並將自行啟動 Persistent 長專案；無須另開 Codex Job。
