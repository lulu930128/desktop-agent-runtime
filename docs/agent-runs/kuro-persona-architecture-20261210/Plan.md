# Kuro／Yuki 分層人格架構實作計畫

## 0. 文件狀態與原始目標

| 欄位 | 內容 |
| --- | --- |
| Work Item | ENG-20261210-KURO-PERSONA |
| 專案 | desktop-agent-runtime |
| 類型 | ARCHITECTURE／FEATURE，含已確認載入缺陷修正 |
| 規格狀態 | READY_FOR_CODEX：檢查與實作規格已整理；此狀態不代表已授權開工 |
| 執行狀態 | NOT_STARTED；使用者明確要求「把計畫寫下來，先不執行」 |
| 查核日期 | 2026-12-10，Asia/Taipei |
| Source 基線 | main，d0bbd98ba75c2b6b5380a874ec5d5ca3fb7cac75 |
| 查核開始的工作目錄 | clean，沒有既有未提交變更 |
| 專案絕對路徑 | C:\project\desktop-agent-runtime |
| 正式計畫位置 | docs/agent-runs/kuro-persona-architecture-20261210/Plan.md |
| 風險 | MEDIUM：跨設定、對話狀態、角色切換與語音接縫；不需資料遷移 |

**可驗收目標：Kuro 與 Yuki 在正式 Qt 對話流程中，能由可版本化的人格包穩定載入核心個性、語言表達與情境範例；每輪文字、工具往返與語音使用一致的人格版本，切換或重載時保留正確的對話／記憶身分，並維持既有工作能力與資料事實。**

本文件是本次工作的單一實作規格。這輪只做唯讀 Source／狀態查核與文件建立，沒有修改程式、角色設定或正式資料，沒有執行測試、啟動 Codex Job、重啟、部署、Commit 或 Push。

本次查核涵蓋人格相關的正式入口與相依路徑，不代表已完成整個桌寵所有功能的全面驗收。

### 0.1 已確定的使用者方向

- 活躍角色以 Kuro、Yuki 為主；Mao Pro、Shizuku 暫不投入設計。
- 現有 Yumi 實際是 Yuki／雪雪，需要改正使用者可見名稱。
- Kuro 的角色來源由使用者指定為《櫻花萌放》的小黑；Yuki 來源為《星塵戀曲的白色永恆》的雪雪。本次未讀取完整原作文本，不宣稱已驗證原作性格或完成角色還原。
- 人格設計參考夏目藍實驗室「核心、行為、語域、範例、評估分開」的方法，不將夏目藍的內容直接套成 Kuro 或 Yuki。
- 實用功能優先；前端視覺與 Live2D 改版延後。名稱資料映射與必要診斷屬本次最小整合。
- 後續希望 Kuro 讀取 OMI 每日自選股／程式推薦並協助分析；人格層需要能承接這些工作，但本計畫不實作新的 OMI producer、掃股、排程或交易功能。
- TTS 長短句不穩定仍需另案定位；人格工程必須避免回歸，不將聲音問題假定成 prompt 長度問題。

## 1. 採用方案與責任分配

**在現有 Conversation Runtime 中新增一個小型人格模組，沿用現有 Agent、記憶、工具與語音 Owner。**

模型最後仍會收到 prompt；程式負責的是讓這份 prompt 的來源、版本、個別角色身分、情境與記憶接入可以穩定管理及驗證。單純增加 prompt 段落不足以解決版本失效、角色狀態共用或語音另有來源等問題。

| 責任 | 正式 Owner／接法 | 本次處理 |
| --- | --- | --- |
| 人格內容 | 每個角色的人格包 | 新增結構、版本與來源標記 |
| 解析與靜態編譯 | Conversation Runtime 的 persona 模組，由 ServiceContext 採用 | 新增小型純資料／函式模組 |
| 本輪人格情境 | 正式對話入口＋BasicMemoryAgent | 每輪建立不可變快照，工具迴圈沿用 |
| 模型與工具執行 | 既有 AgentFactory、BasicMemoryAgent、ToolExecutor | 接入人格資料，不改工具授權或 domain truth |
| 長期／共享記憶 | 既有 character_memory_repository／manager／formation | 沿用；不新增人格記憶庫 |
| 對話與索引 | 既有 History Manager／Conversation History Index | 沿用 conf_uid／history_uid，不遷移 |
| 語音表達 | 同輪人格快照提供 expression；既有 speech lane／recovery／bridge 執行 | 合併語氣來源，不重寫 TTS |
| 設定、切換、名稱 | Launcher records／runtime_conf／Qt adapter＋既有 WS 切換 | 補欄位傳遞、可見名稱與有效版本診斷 |
| 工作／主動提醒 | Kuro Core 既有 Owner | 本次不改；未來以現有事件與工作脈絡供對話使用 |
| 模型資產與播放 | model_dict／中央 Voice／Pet | 保留資產與播放責任 |

不新增常駐服務、Port、資料庫、第二個工具路由器或人格專用 LLM。persona 模組內可按資料契約、載入、編譯與情境選擇分檔，但不要求為每一層建立 class 或 service。

## 2. 已查核的正式資料流

### 2.1 設定與角色切換

Qt getProfile／applyProfile → CharacterRecord → QtController.start_profile／_prepare_runtime_profile → build_runtime_conf → write_runtime_conf → 既有 /launcher/switch-profile → validate_config → ServiceContext → AgentFactory → BasicMemoryAgent。

- runtime_conf 以字典 deep merge 合併設定，並沒有逐欄過濾 persona 的 allowlist。
- CharacterRecord、_load_character_records 則手工摘取欄位；YAML 新增欄位不表示所有 Launcher consumer 都會取得。
- CharacterConfig 是 typed 邊界，現在僅認識 persona_prompt／persona_prompt_path。
- 熱切換會先處理 default context，再處理 active session，最後依 conf_uid 恢復 History。
- _should_restart_tts_for_switch 的 UID 比較只決定 TTS 行為，不能用來推論同 UID 不會重載人格。[S01–S05]

### 2.2 Prompt 與對話

ServiceContext.construct_system_prompt 已組合 System Contract、Runtime Policy、Response Policy、Conversation Strategy、Character Persona、Project Context、Tool Use Policy、Response Style、Expression Contract。

BasicMemoryAgent._compose_tool_system_prompt 再加入本輪工具事實規則、agenda、相關記憶、route 與 speech contract；它是目前 BasicMemoryAgent 的 OpenAI native tools、OpenAI prompt mode、Claude tools 與普通無工具聊天共用的組合點。

兩個例外要保留其職責：

- 工具不可用時的部分市場錯誤使用 deterministic 文案，不需另叫模型做人格修飾。
- render_speech_only 是獨立、無工具的語音 rendering 呼叫，使用既有 instructions 參數即可。[S04–S07]

本次正式支援範圍是 Kuro／Yuki 現在使用的 BasicMemoryAgent。AgentFactory 的 mem0、Hume、Letta 分支維持相容，不擴大為所有 Agent 的重構。

### 2.3 記憶、History 與語音

記憶 namespace 已包含角色、shared/user、shared/project；canonical 長期記憶是 JSON，SQLite 提供索引投影。History 與記憶皆以 conf_uid 為主要角色鍵值。

日文語氣目前另外取自 model_dict.json；single_conversation 的 BridgeSpeechEngine 與 speech recovery 會使用它。正常 speech lane 與 recovery 並非同一個生成時點，因此必須明確傳遞同輪人格版本。[S08–S12]

## 3. 發現、分類與影響

所有程式判斷以下列 Source 基線為準。E1 表示靜態查核，沒有冒充本輪測試或正式桌面重現。

| ID | 分類／等級 | 已確認的內容與實際影響 | 證據與限制 |
| --- | --- | --- | --- |
| F01 | Confirmed Defect／P2 | 設定 persona_prompt_path 後，construct_system_prompt 無條件以檔案內容取代 inline；空內容接著被 _append_prompt_section 丟掉。yumi.txt 實際只有 1 byte 空白行，因此這組 Source 設定不會保留原本 inline 人格。 | E1；S04、S13。尚未切到正式 Yuki 做桌面重現，不宣稱目前正在運行的 Kuro 也受影響。 |
| F02 | Confirmed Defect／P2 | _prompt_signature 只記錄內容路徑，不含檔案內容 digest；refresh_system_prompt 也沒有同步 _agent_signature。更新同一路徑的檔案不能由現有 signature 正確辨識。 | E1；S04。其他呼叫可能因重建 executor 順帶重載，因此不能說所有 reload 都失效。 |
| F03 | Architecture Risk／P2 | load_cache 先共用 default agent，只有有 tool_executor 才重新 init_agent。Yumi 的 use_mcpp=false；BasicMemoryAgent 內有可變 _memory、_system、memory identity 與 speech 設定。 | E1；S04–S07、S13。正式入口限制單一 qt-primary，尚無跨角色污染事故證據。 |
| F04 | Legacy Debt／P2 | 文字人格與日文語氣分散於 persona prompt、model_dict。只換文字人格包，recovery／legacy Bridge 仍可能使用舊語氣。 | E1；S08、S12。需合併已遷移角色的正式語氣來源。 |
| F05 | Architecture Risk／P2 | _load_speech_style_prompt 找不到自己的語氣時，會取第一個有語氣的其他角色。 | E1；S08。Kuro／Yumi 本來都有專屬語氣，未證明現在踩到 fallback。 |
| F06 | Architecture Risk／P2 | load_from_config 在 prompt 建立前先處理多個引擎；hot switch 先改 default 再改 active。若把 package validation 放太晚，新功能可能產生半套切換。 | E1；S04、S05。這是新增 package 的整合風險，未做正式故障注入。 |
| F07 | Architecture Risk／P2 | display name、conf_name、conf_uid、YAML stem、Live2D name、voice ID 用途不同。只保留 UID，仍不足以保證直接改檔名後聲音可用。 | E1；S01–S03、S09–S12。必須使用明確身分對照。 |
| F08 | Observation／P2 | 目前 Qt 選單／部分 Memory 標題直接使用 conf_name；只改 character_name 不會改到所有可見名稱。CharacterRecord 也未載入 character_name／人格包資訊。 | E1；S01、S03。屬本次改名整合缺口，不是既有資料損毀。 |
| F09 | Legacy Debt／P3 | read_prompt_preview 直接讀檔並加記憶預覽，與 Runtime composer 不同；在本次相關程式搜尋只找到定義，沒有找到正式 caller。 | E1；S03。不能宣稱正式 Qt 預覽已錯；不因此新增預覽頁。 |
| F10 | Legacy Debt／P2 | Yuki inline 包含禁止程式碼／日文等任務限制，也將作品世界觀寫成與使用者曾共同經歷的敘述。恢復 fallback 時若照單全收，會把舊內容問題帶回工作流程。 | E1；S13。本次應做結構化遷移與來源標示，不進行未驗證的原作性格創作。 |
| F11 | Observation／P2 | 部分工具測試將 composer mock 成固定字串；通過不能證明人格真正送進 LLM。 | E1；S15。需在正式組合接縫捕捉實際模型輸入。 |

### 3.1 必須保留的狀態區分

- **K02 記憶：** Source 已有長期記憶、共享 scope、formation 與持久化能力；不能把舊文件中的正式採用待驗收解讀成「沒有上線」。本次不重新部署或重做記憶。正式自動形成規則目前開啟範圍，仍需以實際設定與功能讀回證據另行判定。
- **TTS：** 2026-11-23 有正式 Qt 短答、長答、停止與下一輪等採用證據，但不能覆蓋使用者最近的新症狀。當前長短句不穩定的根因仍為 UNKNOWN。[S16]
- **當前 Runtime：** 本輪唯讀 /launcher/status 回 HTTP 200，active 為 kuro／kuro_01、project 為 desktop-agent-runtime，qt-primary 與 pet-presentation 連線、idle。此觀測沒有包含 persona digest，也不證明 Source HEAD、記憶形成或語音品質已在該程序驗收。
- **舊產品文件：** ProductVision／OperatingModel／Roadmap 保留已退役 Work Panel／Reader／Briefing 等描述；正式 UI Owner 依目前 Source、AGENTS 與 OwnershipMap 為 Qt。本計畫不恢復舊 UI，也不順便重寫整份產品文件。[S17]

## 4. 人格資料與身分契約

### 4.1 身分只依用途管理

| 欄位／用途 | Kuro | Yuki 第一版 | 原則 |
| --- | --- | --- | --- |
| 角色 YAML | characters/kuro.yaml | characters/yumi.yaml | 保留檔名，聲音映射仍使用 stem |
| conf_name | kuro | yumi | 保留內部設定鍵值 |
| conf_uid | kuro_01 | yumi_01 | 不改，不搬移／複製記憶或 History |
| live2d_model_name | kuro | yumi | 保留素材與 emotion mapping |
| 中央 voice ID | kuro | yuki | 沿用既有映射 |
| persona_id | kuro | yuki | 人格包識別，不作 storage key |
| character_name | Kuro／クロ | Yuki／雪雪 | 重用既有欄位作可見名稱來源 |
| History 中既有 name | 保留 | 保留舊值 | 不批次重寫歷史，新訊息使用新名稱 |

CharacterConfig 持有 Runtime binding；manifest 不重複宣告 conf_uid、voice ID 或 Live2D ID，避免兩份權威身分。Launcher 若需要 display helper，只從 character_name 取得，缺值才 fallback 到 conf_name，不另建可獨立編輯的 display_name 真相。

human_name 是另一個語意欄位，不得為了改角色名稱連動改寫它；必要時記錄為後續資料校準。

### 4.2 建議資料包

下列為預定新增路徑，現在尚不存在：

| 路徑 | 內容 |
| --- | --- |
| Open-LLM-VTuber/prompts/persona/kuro/manifest.yaml | 格式版本、persona_id、revision、來源／研究狀態與元件路徑 |
| 同目錄 core.md | 相對穩定的價值、互動姿態、角色定位 |
| 同目錄 behavior.md | 不同任務中的反應方式，保留工作完成要求 |
| 同目錄 style_zh_TW.md | 繁中表達，不塞權限或 domain 演算法 |
| 同目錄 style_ja.md | 日文表達；供日文回覆與 spoken expression 選用 |
| 同目錄 examples.jsonl | 自寫情境多輪範例、語言、情境標記、來源說明 |
| Open-LLM-VTuber/prompts/persona/yuki/ | 同結構，保留舊角色設定檔名 yumi.yaml |

manifest 示意，確切欄位以實作中的 schema 為準：

~~~yaml
schema_version: 1
persona_id: yuki
revision: 1
research_status: baseline
reference:
  work_title: 星塵戀曲的白色永恆
  character_name: 雪雪
  origin: user_specified
components:
  core: core.md
  behavior: behavior.md
  expression:
    zh-TW: style_zh_TW.md
    ja-JP: style_ja.md
  examples: examples.jsonl
~~~

新元件路徑相對 manifest；persona_package_path 仍遵循現有本機設定的路徑解析方式。不要因這次新增 package 而禁止原本允許的本機絕對路徑。

schema 驗證用來確保可正確解析，不新增授權 Gate。未知 schema version、必要檔案缺失、重複例句 ID、錯誤語言對應需給可定位的設定錯誤；沒有 examples 可以採空集合，不因尚未蒐集範例阻止核心人格使用。

人格內容的語言鍵與 Speech wire locale 分開：manifest 的 zh-TW 與既有語音使用的 zh-Hant 應對應到同一繁中 expression，保留原 Speech 契約的 ja-JP／zh-Hant／en-US。不能因人格包使用 zh-TW，就把語音封包的 locale 改成未支援的值；需要其他語言時依既有語音能力回報，不將內容語言支援冒充語音支援。

### 4.3 初始內容遷移

第一版 research_status 固定標示 baseline，表示來自現行設定的結構化整理，不代表原作研究完成。

- Kuro 以現有 kuro.txt 為基線；將核心、行為、語言分開。
- Yuki 取現有 inline 與自己的日文語氣為基線，修正會阻礙明確任務的「一律不寫程式碼／一律不出日文」限制；具體輸出格式由當次任務與既有系統契約處理。
- 原作世界觀與示例中的假想事件，明確標示為 fictional reference／example。不得編譯成「與這位使用者已經一起經歷過」的事實。
- 原作全文、遊戲素材、私人對話、記憶、語音模型不放進新 package 或 Git；原文研究與語音資產沿用各自位置。
- 詞尾、稱呼、撒嬌程度等內容品質可後續逐版調整；本次不設機械式口頭禪頻率，不硬造親密度／情緒分數。
- 已遷移的 Kuro／Yuki 每種表達只有一份正式內容來源。legacy 檔保留作相容或回退時，不再同時參與新包合成。

## 5. 載入、編譯與生效規則

### 5.1 單一 resolver

1. 有 persona_package_path：解析指定 manifest、載入元件、驗證並編譯；指定錯誤須回報，不能悄悄換成另一份 legacy 人格。
2. 沒有 package、外部 persona_prompt_path 內容有效：使用外部檔。
3. legacy 外部檔是空白／僅 BOM：使用非空 inline persona，並留下 legacy fallback 診斷。
4. 明確指定的檔案不存在或不可讀：保留明確設定錯誤，不將所有讀取失敗吞成 inline。
5. 完全沒有有效人格內容：回報設定無效；不要產出看似成功但角色段落消失的結果。

需先正確處理 UTF-8 BOM，再判斷空白。不要單純把「路徑有值」當「內容存在」。

編譯輸出建議包含 persona_id、revision、schema_version、compiler_version、source_kind、static_text、各語言 expression、可選 examples、content_digest 與使用到的元件清單。使用不可變資料或等價的唯讀結構即可。

### 5.2 版本與快取

- digest 以實際讀取內容與編譯規則版本計算；不得只使用檔名、mtime 或人工 revision。
- 相同檔案路徑內容改動後，在既有 profile apply／明確 refresh／restart 入口重新解析，必須辨識新版本。
- 本版不新增檔案 watcher，不承諾使用者編輯磁碟後無操作即自動套用。
- init_agent 與 refresh_system_prompt 共用 resolved snapshot 與有效 signature 更新，不各算一套。
- 同角色只有人格內容更新時，沿用 set_system／現有 provider client，保留對話狀態；不要為重載人格清空 _memory 或重建全部服務。
- 角色／專案切換仍依既有正式身分與 History 恢復流程，不能當成單純文字重載。
- 既有 project／tool／response-style 內容也應納入實際編譯結果的版本辨識，避免只修 persona 後留下同一種檔案快取問題。
- 不在每個 token、每次工具迴圈或每個語音片段重新讀整包。

### 5.3 預檢與採用

Launcher 在覆寫 generated config 前，使用同一 loader／compiler 預檢本機人格包，避免明確壞檔直接成為下一次啟動設定。

Backend 收到切換設定後，須在修改 default／active context 與引擎設定前，取得並驗證此次實際要採用的 immutable snapshot。Launcher 預覽 digest 只是預檢證據，Backend 的 adopted digest 才是 Runtime 事實。Backend 在一次切換中不可為 default、active 或 speech 各重讀不同版本。

若預檢到送達間檔案改變，採用 Backend 實際捕獲的完整有效版本並回報有效 digest；若變成無效內容，保持原有效角色／快照與 History identity，回傳失敗。在既有 Launcher lifecycle 內補齊本次切換失敗的 generated config 與所選 profile 回復，使用本次寫入前像；目前只確認既有程式先寫設定，不能假定已具備完整回復能力。不新增第二份正式設定庫。

失敗語意：

| 情況 | 預期結果 |
| --- | --- |
| 正常套用有效包 | default／active 與新 session 的有效版本一致 |
| 同角色重載失敗 | 原有效版本繼續可用，診斷明確區分 requested 與 effective |
| 切另一角色的人格包無效 | 保留原角色與 History，不出現 UI 已切新角色但 Agent 還是舊角色 |
| 冷啟且沒有有效包 | 明確設定錯誤，不借用其他角色人格 |
| 對話正在進行 | 沿用現有 idle／turn boundary 的行為，不增加新冷卻或額外確認 |

此處只處理人格載入帶來的一致性，不擴大為全部 TTS／MCP 引擎的通用交易系統。若其他既有引擎失敗另有問題，必須附具體證據再判斷必要改動。

## 6. 每輪情境與 Agent 狀態

### 6.1 本輪快照

在既有正式 turn boundary 建立 PersonaTurnContext；沿用 server-owned conf_uid、history_uid、project_id、turn_id 與語言設定。不要接受任意前端 metadata 指定新的 package path 或改寫有效角色。

快照至少持有：

- 本輪 static system／compiled persona 的不可變引用與 digest。
- persona_id、character_uid、history_uid、project_id、turn_id。
- display_locale、speech_locale、既有 speech route／policy。
- interaction context／scene hint；無法判定時使用一般情境。
- 選中的 example IDs 與內容。
- 本輪 spoken expression。

不能只 freeze 動態欄位，卻仍在每次 OpenAI tool loop 讀會變動的 self._system；那仍可能同一輪混用版本。工具 retry、prompt-mode fallback 與 recovery 必須沿用同一快照。

### 6.2 情境選擇

先重用已存在的任務意圖、專案、語言、工具 route、主動事件 metadata。日常、工程、學習、市場摘要、支持性對話可以作資料標記，不把它們做成互斥的權限路由。

第一版以確定性規則選合適範例，沒有適合就省略；不另叫模型分類場景，不新增向量資料庫。scene hint 只影響表達，不決定能否用工具或是否完成任務。

同樣是工程解釋，仍能保留自然人格；不必固定切成完全制式助手。需要完整證據時，範例不能把回答壓縮成缺少關鍵資訊的短句。

### 6.3 Session ownership

- 每個可對話 ServiceContext 擁有自己的可變 Agent state，包含 use_mcpp=false 的情況。
- 經確認可共享的模型／語音資源與 immutable compiled persona 可共享；對話列表、memory identity、speech turn settings 不可隱含共享。
- 重用 load_cache／AgentFactory 接縫，不另造 session manager。
- 新 session 使用已接受的 default persona 版本；refresh default 不得改到已在執行的其他輪次。
- 短期情境／範例保持函式參數或等價的本輪局部狀態，不寫回全域 persona，不作為額外真實對話輪次。

### 6.4 Prompt 合成不是權限控制

沿用既有 composer 插入本輪 persona context；保留系統契約、工作需求、工具證據、記憶來源與 speech protocol。

Prompt 順序／標題只能表達語義，不能當成實際工具權限保障。ToolExecutor、既有政策與外部 Owner 繼續執行原有規則；本次不新增 gate、不調整 allow／deny／confirm、不因人格偏好改動資料新鮮度或工具成功狀態。

Kuro use_mcpp=true、Yumi use_mcpp=false 是目前角色設定差異，不應假裝兩者工具能力已一致。本次架構同時支援有工具／無工具路徑，不順便啟用 Yuki 的工具清單；之後要統一能力屬明確設定工作。

## 7. 記憶與關係延續

直接沿用三個 namespace：

| 資料 | 使用方式 |
| --- | --- |
| shared/user | 跨角色共用的使用者事實與穩定偏好 |
| shared/project | 同一專案的工作偏好與狀態背景 |
| character／thread | 各角色互動與特定對話脈絡，維持既有隔離 |

人格核心以版本化 package 管理；互動中形成的稱呼、偏好、共同工作經驗繼續由既有 memory Owner 管理。不新增 intimacy 資料表，不讓自動記憶直接修改 core.md，也不為人格功能變更 formation-policy、scoped_auto 或外部 Memory Core 停接決策。

現有 formation 並非完全 user-only：character_memory_manager 會從部分 assistant completion 擷取 project_state 候選，但非 explicit 候選會設為 pending_confirmation／disabled／unverified。規格不能錯寫成「助手輸出從不進記憶」。[S10]

新包與範例不得經 _add_message、store_message 或 finish_pending_turns 偽裝成真實互動。真實模型回答仍正常保存；因此還需要評估回答是否把範例／原作經歷講成與使用者真實發生過的事，不能只靠資料路徑測試就宣稱語言行為完全可靠。

本次保留原 conf_uid，所以沒有長期記憶與 History 搬移需求，也沒有理由重建 SQLite 索引或清庫。

## 8. 文字與語音使用同一人格版本

### 8.1 最小整合

- 已遷移 Kuro／Yuki 的日文 expression 由同輪 package snapshot 提供。
- 正常 dual lane 的 instructions、BridgeSpeechEngine 及 recover_speech_lane 使用同輪語氣。
- recover_speech_lane 已有 style 參數；render_speech_only 已有 instructions 且 tools=None，優先直接使用，沒有必要為形式新增 API。
- model_dict 繼續管 Live2D 資產、emotion mapping、相關既有素材 metadata。對已遷移角色不再保留第二份正式 speech_style_prompt_ja。
- 未遷移角色仍可讀自己的 legacy style；缺少時採中性／空 style 並可診斷，不借另一角色語氣。不為 Mao／Shizuku新增內容。

### 8.2 不增加正常回合成本

正常 speech lane 有效時，不因人格導入再叫一次 LLM 改寫。只有既有 recovery 條件成立時使用既有 rendering 路徑。

保留數字、否定、來源限制、未確認及工具失敗語意。角色表達不能將「尚未驗證」講成「已完成」，也不能讓語音比畫面更確定。

### 8.3 TTS 症狀與本次驗收的界線

single_conversation 會先累積並保存 display，再進行部分 speech recovery／finalize；這支持文字與語音內容已有分流，但不能證明任何語音故障都不會延後 turn completion 或記憶形成。[S08]

本次必須驗證新增人格整合沒有破壞完整文字、History、停止與下一輪。若同一基線重現既有 TTS 問題，記錄原 request、路由、語句、失敗階段與版本，列為既有缺陷，不靠新的字數門檻／更保守 silence gate 掩蓋。

TTS 本身目前的長短句根因另案處理；本計畫不承諾只完成人格架構就能解決發聲不穩。

## 9. 正式診斷與名稱呈現

沿用 /launcher/status、既有 switch receipt 與本機結構化紀錄，新增必要且向後相容的有效人格 metadata：

- persona_id、revision、content_digest、source_kind、compiler_version。
- conf_uid／history identity／project identity，沿用原有欄位。
- default 與 active 的有效版本，必要時能區分。
- 最近載入結果與錯誤摘要；錯誤時區分 requested 與 effective。
- 本輪 trace 記 persona digest、example IDs、語言與輸出路徑，不記完整私人 system prompt。

不能只讀目前磁碟檔案再宣稱那就是模型正在使用的版本。至少驗證三件事：磁碟編譯結果、ServiceContext 採用結果、送往模型的本輪快照。

沿用 Qt getProfile 既有 name 欄位輸出 character_name，可避免無必要的畫面重做。聊天與 Memory 中必要的名稱映射一併對齊。若需要新增 WS 可見名稱欄位，保留 conf_name／conf_uid 原語義與相容性。

read_prompt_preview 目前正式可達性未證實，不列成首版必做頁面。若繼續維護或重新接入該 helper，必須共用 loader/compiler 並標示為 preview；不能混入記憶後冒稱「完整實際 system prompt」。

現有 ServiceContext 已有完整 system prompt debug logging。修改該路徑時以版本、digest、字數等 metadata 取代新增／受影響的全文 dump，避免人格與私人背景被新診斷重複保存；不擴大成全專案 logging／security audit。

## 10. 檔案修改地圖

「新增」為計畫路徑；「既有」為已查核存在的來源。實作可合併小模組，但不得略過責任。

| 預計檔案／區域 | 類型 | 修改責任 |
| --- | --- | --- |
| Open-LLM-VTuber/src/open_llm_vtuber/persona/ | 新增 | contracts／loader／compiler／context／example selection；檔案數依實際規模決定 |
| .../config_manager/character.py | 既有必改 | persona_package_path、package-only validation、序列化相容 |
| .../service_context.py | 既有必改 | 預檢／adoption、resolved snapshot、content digest、refresh signature、no-tools state ownership |
| .../agent/agent_factory.py | 既有預計改 | 對 BasicMemoryAgent 傳可選人格依賴；不強迫其他 agent 新介面 |
| .../agent/agents/basic_memory_agent.py | 既有必改 | 本輪快照、共用 composer、工具迴圈一致性 |
| .../conversations/single_conversation.py | 既有必改 | server-owned turn context、同輪 speech style、修正借別人語氣 fallback |
| .../websocket_handler.py | 既有預計改 | 切換前預檢、default／active 一致性、有效人格診斷與名稱事件 |
| .../routes.py | 視需要 | 僅既有端點資料契約需要變更時調整，不新增人格服務 |
| kuro_launcher/records.py、qt_controller.py | 既有必改 | character_name／包資訊進 Record、套用預檢與相容切換 |
| kuro_launcher/runtime_conf.py | 既有先驗證 | 深度合併原本可傳新欄位；僅在實測有缺口時補最小程式 |
| kuro_launcher/qt_web_adapter.py | 既有預計改 | 正式可見名稱重用 character_name，不重畫 UI |
| kuro_launcher/qt_chat_client.py | 視需要 | 若 WS 增加 character_name 等 metadata，讓 _handle_payload 接收並交給 adapter，保留 conf_name 原語義 |
| Open-LLM-VTuber/characters/kuro.yaml、yumi.yaml | 既有必改 | 指向人格包、設定可見名稱，保留所有 storage／asset／voice 鍵值 |
| Open-LLM-VTuber/prompts/persona/kuro/、yuki/ | 新增 | baseline 包、例句與語言內容 |
| Open-LLM-VTuber/model_dict.json | 既有預計改 | 已遷移角色的語氣 owner 移出；不動資產映射 |
| Open-LLM-VTuber/prompts/README.md | 既有預計改 | 修正文檔仍稱 persona 只在 YAML 的說法，說明 loader／reload |
| targeted tests 與本工作目錄驗收紀錄 | 新增／擴充 | 見第 12 節 |

原則上僅回歸、不主動修改：ToolExecutor／工具政策、character_memory_repository／manager、memory_formation、History／索引、Core storage／Today／Scheduler、OMI integration、speech recovery 內容演算法、TTS queue、中央 Voice、Pet／Live2D。

若必須改上述區域才能完成已列 AC，先在本計畫記錄實際根因與必要範圍；不要以「順便整理」擴張工作。

## 11. 實作順序與各階段成果

| 階段 | 內容 | 進入下一階段前可觀察成果 |
| --- | --- | --- |
| M0 基線與回歸樣本 | 保存相關 Source／設定 metadata，建立 legacy blank、reload、switch、speech style 樣本 | 對 F01／F02 有可失敗的隔離案例；新測試未把核心 composer mock 掉 |
| M1 人格包與相容 resolver | package schema、loader/compiler、BOM／空白處理、content digest | legacy 與 package-only 皆可解析，錯誤可定位，顯式壞包不靜默 fallback |
| M2 正式設定與生命週期 | typed config round trip、Launcher 預檢、Backend adoption、no-tools session ownership | 同 UID 重載有效、壞包保留原狀、新 session 版本正確、History 不被清空 |
| M3 本輪情境與模型整合 | immutable snapshot、情境例句、所有 BasicMemoryAgent LLM 路徑共用 | 工具多圈與無工具都捕捉到正確版本；當輪不混版、範例不入真實 History |
| M4 Kuro／Yuki遷移與語音 | baseline包、顯示名稱、日文expression同源、legacy speech fallback | 兩角色可切換，yumi→yuki voice 映射保留，正常 lane 無額外 LLM |
| M5 正式採用與品質比較 | 既有正式 Qt 路徑讀回、重啟、代表性工作／語音案例、baseline對照 | 技術 AC 有足夠證據；角色品質與原作研究狀態分開標示 |

每階段是同一工作項目的推進，不要求為每一階段另開 Job。此輪沒有執行 M0 的測試；上表所有程式與驗收工作均待使用者後續開始實作。

## 12. Acceptance Criteria

證據等級：E1 靜態／Diff；E2 可重現隔離測試；E3 真實模型或外部依賴；E4 正式桌面／實際使用者操作。E4 不會自動代表整個專案都已驗收。

| AC | 預期行為／失敗訊號 | 必要證據 | 是否阻擋本次架構封版 |
| --- | --- | --- | --- |
| AC01 載入相容 | package-only、inline、非空 legacy 檔均有效；空白／BOM legacy 檔保留 inline；明確壞包不靜默成功 | E2 loader＋CharacterConfig integration | 是 |
| AC02 設定完整傳遞 | YAML→Record／builder→typed Config→switch 保留人格包、UID、project、model、voice；顯示名不取代內部 key | E2完整round trip；E4正式角色選擇 | 是 |
| AC03 有效版本更新 | 同路徑內容變動可經正式 reload 生效；相同內容不無故重建 client；refresh後signature與effective一致 | E2模型input捕捉＋E4 status／switch讀回 | 是 |
| AC04 切換失敗保留 | 壞包或載入期間內容變壞，不留下新default／舊active、錯誤History或半套可見角色；Backend拒絕後generated config與所選profile保持／恢復原有效值，重新初始化仍讀原profile／UID；下一次有效套用可恢復 | E2故障與冷啟fixture；E4正常切換流程 | 是；不要求在正式資料上破壞檔案 |
| AC05 每輪一致 | OpenAI native／prompt mode、Claude、no-tools 的模型輸入使用同輪快照；兩圈之間更新不混版，下一輪可用新版本 | E2真實composer＋fake LLM收件驗證 | 是 |
| AC06 Session隔離 | no-tools A／B與default不共用可變對話／identity／speech state；reconnect與refresh不污染另一session | E2兩個synthetic context＋正式連線回歸 | 是 |
| AC07 身分保存 | Kuro→Yuki→Kuro及重啟後讀原UID下history／memory；不建立yuki_01或複製資料；新訊息顯示Yuki | E2合成持久化fixture＋E4正式Qt讀回 | 是 |
| AC08 記憶來源 | raw package／example／turn context不直接當真實訊息或formation來源；實際user／assistant display仍循原有記憶流程；模型誤述原作／範例為真實共同經歷另以品質樣本評估 | E2 sentinel與persistence spies；E3/E4品質樣本 | 是；語言行為限制需揭露 |
| AC09 工作能力 | 人格不吞掉明確任務、工具證據、否定／未知與來源限制；不改route／policy；OMI錯誤仍是錯誤 | E2 fixtures＋E4一個既有唯讀工具工作案例 | 是 |
| AC10 語音同源 | normal lane／Bridge／recovery使用同輪expression；zh-TW內容正確映射既有zh-Hant speech locale；缺自己style不中途借別人；yumi→yuki映射不變 | E2 call capture與existing voice tests＋E4兩角色短／較長回覆 | 是 |
| AC11 發聲故障回歸 | 新增人格不造成display／History缺字、下一輪不可用或新的等待；停止後可繼續；正常lane不多一次LLM／tool call | E2錯誤／中斷fixtures＋E4停止與下一輪 | 是；既有TTS缺陷與新增回歸分開 |
| AC12 診斷可信 | status／receipt反映已採用版本；preview不冒稱effective；default／active可核對；不新增私人全文dump | E1 Diff＋E2＋E4實際讀回 | 是 |
| AC13 成本與品質 | 同模型／effort／輸入比較baseline，記prompt tokens、首字／文字完成時間、repair次數與首音；保留品質案例 | E3/E4對照報告 | 報告必須有；不設無依據的硬分數 |
| AC14 回退 | 回退本次程式與設定後，原profile／History／Memory可讀；不清庫、不重新建立UID | E2回退fixture／patch檢查；E4必要的正式恢復證據 | 是 |
| AC15 原作還原 | 對完整文本／角色動機／長期關係一致性做研究與評估 | 本次未具備原作研究證據 | 否，屬後續內容工作，不可宣稱已完成 |

### 12.1 真正需要新增的測試

預定名稱可依既有 suite 調整，以下尚未建立：

- Open-LLM-VTuber/tests/test_persona_package.py：解析、BOM／空白、錯誤、版本。
- Open-LLM-VTuber/tests/test_persona_runtime.py：真實 composer、工具多圈、no-tools isolation、refresh／switch失敗。
- tests/test_persona_profile.py：Record／runtime config／名稱與身分round trip。
- tests/test_persona_speech.py：同輪style、legacy fallback、normal lane呼叫數、display／memory邊界。

測試應抓到「用了錯角色、沒載入、混用版本、遺失歷史、語音另用舊來源」等實際失敗，避免只比對自己剛寫的函式實作或使用整段prompt的易碎快照。

### 12.2 可繼承的既有測試接縫

| 既有檔案 | 用途與限制 |
| --- | --- |
| Open-LLM-VTuber/tests/test_no_tool_query_truth.py | FixtureLLM 可保存真正收到的 messages／system／tools |
| Open-LLM-VTuber/tests/test_dynamic_tool_turn.py | 工具迴圈可重用；部分composer被mock，需補真正合成測試 |
| Open-LLM-VTuber/tests/test_project_workspace_cutover.py | build_runtime_conf fixture方法可用，不讀真實密鑰 |
| Open-LLM-VTuber/tests/test_companion_memory.py | 角色／project／thread隔離、版本與formation |
| tests/test_central_voice.py | 明確測試 yumi→yuki、中央Voice owner與generated config |
| tests/test_multilingual_speech.py | process_single_conversation、fake LLM／TTS、History／Memory spies |
| tests/test_concise_tool_speech.py | normal lane無額外rendering、recovery、timeout／interrupt |
| tests/test_speech_semantic_alignment.py、test_speech_vnext.py | 語意、長句／partial／停止回歸 |
| tests/test_r2_settings_parity.py、test_qt_web_candidate.py、test_qt_web_existing_window.py | profile／memory／history identity |
| tests/test_g3_conversation.py、test_r4_history_transport.py | Qt owner與History transport；部分context使用mock |

以下是日後實作階段可用的命令範例，本輪沒有執行。以已存在的 unittest suite 為基礎，新增 test_persona_* 須先建立再跑：

~~~powershell
Set-Location "C:\project\desktop-agent-runtime"
.\envs\kuro-llm310\python.exe -m unittest discover -s .\tests -p "test_persona_*.py"
.\envs\kuro-llm310\python.exe -m unittest discover -s .\Open-LLM-VTuber\tests -p "test_persona_*.py"
.\envs\kuro-llm310\python.exe -m unittest discover -s .\tests -p "test_central_voice.py"
.\envs\kuro-llm310\python.exe -m unittest discover -s .\tests -p "test_multilingual_speech.py"
.\envs\kuro-llm310\python.exe -m unittest discover -s .\tests -p "test_concise_tool_speech.py"
git diff --check
~~~

這些命令需由執行者沿用 repo 環境與既有 import bootstrap；本文件沒有驗證目前 Python dependency 安裝狀態。若某套不是當前變更會影響的路徑，不為湊完整而全跑；若發現具體回歸再擴測。

### 12.3 正式 Qt 驗收

沿用既有 Launcher／qt-primary／Pet production path，記錄 Source、啟動來源、active profile、persona digest、模型／effort與必要的發行身分。

代表性操作包含：

1. Kuro普通對話及一個實際唯讀工具任務。
2. 切到Yuki，核對可見名稱、原UID的History／Memory與voice映射。
3. 無工具對話，確認不是靠Kuro殘留context產生回答。
4. 切回Kuro，再做同角色有效人格重載，讀回revision／digest且歷史保留。
5. 短答、較長回答、停止及下一輪；若走recovery，核對同一人格版本。
6. 正常重啟後再讀有效設定與歷史，證明不是僅記憶體狀態。

短／長語句要包含目前使用者遇到的代表性輸入與既有回歸樣本；不自行創造「超過某字數禁止說話」的新規則。

模型／speech品質比較使用固定模型、effort、任務資料與memory fixture。先檢查任務是否完成、事實是否保留，再比較自然度、角色差異、口頭禪、假造共同經歷與語音自然性。初始內容不足時標baseline，不能因loader測試通過就宣稱原作還原成功。

現有正式語音驗收可繼承未變的證據，但人格／speech style受影響的部分必須重驗。中央readiness、WAV產生、WS送達、Pet播放ack與真人聽感分開記錄。完整安裝包是否自動納入新package尚無證據，本次先驗現有本機checkout的正式啟動路徑。

## 13. 效能、限制與替代方案

本次不先增加固定token上限、範例數上限、timeout、cooldown、低併發或每輪額外LLM。

| 項目 | 依據／處理 |
| --- | --- |
| persona編譯與檔案讀取 | 發生在載入／明確reload；工具多圈與語音片段重用快照 |
| 每輪例句選擇 | 先確定性選擇，無外部模型；先量測再決定是否需更複雜檢索 |
| 上下文容量 | 沿用實際模型契約與既有context機制；記錄增加的tokens，不捏造通用硬上限 |
| 容量不足 | 先縮減可選範例／重複表達，不能默默砍工具證據、必要事實或使用者工作範圍 |
| 熱切換時機 | 沿用既有idle／turn boundary，來源為現行lifecycle；不疊加另一輪批准／等待機制 |
| 程式資源共用 | 只分離可變Agent狀態；不為角色隔離重複載入共用TTS／ASR模型 |
| 原有記憶budget | 本次先維持，若量測顯示人格擠掉必要脈絡再依證據調整，不視為不可更改契約 |

取捨：

- 只延長單一prompt：成本低，但無法解決已確認的版本、載入與語音來源問題，不採作完整方案。
- 完整persona微服務／情緒引擎／獨立DB：目前沒有必要，增加同步與維護成本，不採。
- 本計畫的小型模組：改動集中在既有資料流；增加typed schema、digest與少量本輪資料傳遞，可測且可回退。

## 14. 回退與恢復

實作開始時保存此次變更的前像／後像或等價可逆patch與相關設定metadata，涵蓋同一批程式、角色YAML、model_dict語氣移轉與新增package。

回退原則：

- 依當前Diff只回退本工作相關修改，保留之後其他人的變更；不使用reset --hard。
- 回到legacy模式時恢復相應persona_prompt_path／inline及舊speech style來源，避免只退程式而留package-only設定。
- 保留conf_uid、YAML檔名、voice映射、History、Memory與formation policy；不清庫、不重新建UID。
- active reload失敗時先繼續使用原有效snapshot；不要讓錯誤觸發無限重啟或額外LLM fallback。
- 使用既有Launcher的載入／重啟流程採用回退版本；不停止共享中央Voice。
- 回退後實際讀回原角色、History／Memory與必要語音映射，不能只看Git diff已消失。

## 15. 交付與封版規則

使用者後續說開始時，從此文件與當時最新Git狀態續接，不重建另一份競爭規格。若Source基線已變，只複查受影響路徑。

未派工的建議工作設定：Project ID desktop-agent-runtime；Execution implementation；Model gpt-6.2-astra；Effort high；Speed Standard。理由是工作涉及跨模組狀態與切換一致性。這只是後續工作包建議，不表示本輪已呼叫、已選用或已驗證該模型。續接既有Job時先讀取其設定並繼承，使用者當次指定優先。

Codex完成後需回傳：

- 基線、實際修改檔案與Diff。
- F01／F02等問題的before／after證據。
- 每個AC的結果、證據等級、具體命令／操作、來源版本。
- 已採用persona digest與正式Qt／speech讀回。
- 尚未通過、既有缺陷、新回歸與原作內容品質狀態。
- 回退方式及驗證範圍。

Reviewer獨立看Diff與正式consumer證據，不以Codex的「完成」或test全綠代替驗收。

本次整體只可在阻擋AC具備足夠證據後判斷封版。若技術整合通過但原作研究仍為baseline，可標「架構可封版，角色內容仍為baseline」。若Source／隔離測試通過但正式桌面未驗，標PARTIAL／Unverified；不能宣稱正式可用。

## 16. Source與證據索引

所有路徑相對 C:\project\desktop-agent-runtime。行號是本次main基線的查核定位，後續修改後可能移動；以symbol與內容共同核對。這些是Source引用，不是已執行測試的收據。

| ID | 路徑／定位 | 支持內容 |
| --- | --- | --- |
| S01 | kuro_launcher/records.py；qt_controller.py::_load_character_records，約240–265；qt_web_adapter.py:getProfile／applyProfile／Memory，約337–367 | Record欄位、名稱來源、profile入口 |
| S02 | kuro_launcher/runtime_conf.py::build_runtime_conf，約49–77；qt_controller.py::_prepare_runtime_profile，約1753 | deep merge與generated runtime設定 |
| S03 | qt_controller.py::read_prompt_preview，約505；voice查詢約1536／1693／1793；_try_hot_switch_profile約1810；_should_restart_tts_for_switch約1851；services.py約183／310 | preview、熱切換、YAML stem與voice依賴 |
| S04 | Open-LLM-VTuber/src/open_llm_vtuber/service_context.py::load_cache 228–281；load_from_config 282–333；_prompt_signature 384–401；init_agent 403–454；refresh_system_prompt 486–499；construct_system_prompt 515–628 | 共享state、signature、空白覆蓋、編譯順序 |
| S05 | 同src/websocket_handler.py::launcher_status約520–570；launcher_refresh_memory約653；hot_switch_runtime_config 694–787；qt-primary限制829–844；_init_service_context 923–946；routes.py約65 | 正式狀態／切換／session路徑 |
| S06 | 同src/agent/agents/basic_memory_agent.py：state約82–106／143–151；render_speech_only約126–142；_format_relevant_memory_prompt約456；_compose_tool_system_prompt 525–554；tools loops約573／704–736；chat_with_memory約933–1065 | 共用composer、可變state與真實模型輸入 |
| S07 | 同src/agent/agent_factory.py約41–94；agent/input_types.py::BatchInput 79–96 | Agent支援範圍與metadata接縫 |
| S08 | 同src/conversations/single_conversation.py::_load_speech_style_prompt 252–260；Bridge約467；metadata約499–506；display／History／recovery／finalize／memory約545–672 | 語氣來源、同輪身分與文字／語音時序 |
| S09 | 同src/character_memory_repository.py::memory_namespaces約60–65；repository約93；chat_history_manager.py約113–132／281–287；conversation_history_index.py約72–104／160 | conf_uid、canonical JSON、History／索引 |
| S10 | 同src/memory_formation.py約37–57／113–217；character_memory_manager.py::_extract_assistant_outcome_candidates約580–617；build_memory_write_plan約637–680；pending handling約1362–1422 | 既有formation與assistant衍生候選 |
| S11 | Open-LLM-VTuber/src/open_llm_vtuber/conversations/speech_recovery.py：style約47–51；normal lane／rendering約119–146；同目錄speech_presentation.py 235–236；BasicMemoryAgent.render_speech_only | 可沿用語音參數、語言契約與無額外呼叫路徑 |
| S12 | Open-LLM-VTuber/model_dict.json：Yumi style／display約37–38、Kuro約57–58；kuro_launcher/presentation.py約11–25；tests/test_central_voice.py約61 | 語氣第二來源、資產及voice映射 |
| S13 | Open-LLM-VTuber/characters/kuro.yaml、yumi.yaml；prompts/persona/kuro.txt／yumi.txt；prompts/prompt_loader.py；src/open_llm_vtuber/config_manager/character.py 13–37／122–132 | 目前角色內容、空白檔、工具開關、typed validation |
| S14 | launcher_qt.py約8–24／257–261；kuro_launcher/qt_web_release.py | 本機checkout與正式Qt owner bundle邊界 |
| S15 | 第12.2節列出的既有tests，特別是test_dynamic_tool_turn.py約61與test_no_tool_query_truth.py::FixtureLLM | 測試可重用點與mock盲區；本輪未執行 |
| S16 | docs/agent-runs/kuro-speech-reliability-vnext-20261123/FormalAdoption.md；docs/agent-runs/kuro-long-term-companion-20261125/Progress.md／Evidence.md；docs/product/ModularImprovementBacklog.md K02／K04／K09 | 歷史證據與不能擴張的驗收範圍 |
| S17 | AGENTS.md；docs/product/ProductVision.md／OperatingModel.md／QualityBar.md／Roadmap.md；docs/architecture/OwnershipMap.md | 產品方向、現行Owner與舊文件落差 |

本輪亦讀取C:\project\AGENTS.md與使用者全域AGENTS；本計畫文件遵循使用者本輪planning-only指示。正式計畫資料夾上層的docs及docs/agent-runs清單未見額外AGENTS。

### 16.1 本輪完成／未執行

| 項目 | 狀態 |
| --- | --- |
| 相關Source、正式設定鏈、角色身分、memory／speech接縫查核 | Completed，E1 |
| Git基線與既有Runtime狀態唯讀觀測 | Completed；不等於新架構驗收 |
| 架構、修改地圖、順序、AC、驗收與回退規格 | Completed |
| 程式、角色設定、model_dict與private state修改 | Not started |
| 新測試、現有測試執行、模型品質評估 | Not started |
| Codex Job、正式重啟、部署、Commit、Push | Not started |

下一步是使用者確認開始實作後，依本文件M0–M5執行。這份計畫本身不啟動任何工程工作。
