# K01 第二階段執行紀錄

## M0 · 2026-12-10 台北 17:49 起

依使用者本輪授權執行原 plan.md（SHA256 8d3ed436879085e84ee2af64571032868f8636859c0bc9ef9bbbf492eec1a7bb）。可隔離測試、真實唯讀 API、必要 Launcher 採用。禁止正式寫入測試、擴權、操作 UI、啟用外部記憶或觀測、重啟共用服務、commit/push。

- main d0bbd98，原工作樹 48 項。原機 .tmp/k01/{status,before,hash.json} 記錄開工檔案與 331 份候選前像。回退以此為準。私人設定只留原機。
- 17:49:41 owner_readback 讀回 boot f1f22a76a415475fb41b69b8cd9eef7f，Qt 45228、後端 131268、Pet 57808，5 checks、4 chat 全真，idle、無選中對話、無切換、restartRequired=false。Kuro digest 9029d0e9… 三端一致。History（數量／檔名集合／內容）kuro_01 34/746b2214169c8416/3a4ff37e7a1abffd，yumi_01 108/2915a393b7e4bc78/da05edbe1c5cb5ee。角色記憶 6/79d6b91544b10d43 與 0/無檔。無 yuki_01 資料。
- POST tool-inventory 共 229 列（含不可用列），依服務英17、日37、檔1、郵件9、日曆7、網路5、聽7、OMI80、資產7、工作區59。逐項政策前像 inventory.before。連線 9 加 Core schedule，工作區 stdio，明授 owner 五個，資產限七唯讀。
- 未改 production 前，新增 test_k01_host 經真 chat→discover→executor＋合成 provider/MCP。與 test_no_tool_query_truth、test_turn_constraints、test_dynamic_tool_turn 一起跑 unittest 共 23 tests，19 個新子案例紅（.tmp/k01/red）。原生及 Claude 各六項收件後被固定句覆寫，含零筆及不完整 v4。相同 NOMINATION 去掉「台股」可交付。prompt 七項實送 0。原有完整 v4、來源拒絕與未呼叫對照通過。
- 正式入口為 ServiceContext → BasicMemoryAgent → ToolSelection/ToolExecutor → MCPClient。市場判斷、OMI 專屬歷史寫入、web 預設注入、角色清單與工具設定均可達。舊 catalog 路由需區分相容 API 與正式 discover。保留日曆、工作區恢復、日文提交讀回、郵件拒絕與既有本機記憶邊界。下一步先修答案與 prompt 派送，再整合 M1/M3。

## M2 第一批與 M1 · 17:56

- test_k01_host 修正 prompt fixture 切換時機，含空物件及字串兩種參數。用前像 src 優先的 PYTHONPATH 重跑仍 19 紅（red2），現版 21 子案例全過（green2）。移除正式 chat 三路市場判斷與 web 預設灌值，取消舊 OMI 參數搬移。尚需核對限制型舊政策、事件與未執行說明。
- 新 HTTP 依 mcp_servers.json 的 transport=streamable_http、url（127.0.0.1）、expected_name，角色 mcp_enabled_servers 明列該 ID，tool_policy.json 另授 owner_services 或逐工具。既有省略身分的安裝保留原配對，尤其工作區憑證目的地。無自動啟用或授權。修正 Launcher validate_change 與 updateToolPolicy 確認標籤的靜態名單依賴，保留明確確認、digest 和實際 inventory 核對。
- test_k01_registry 2/2 過。由 Kuro 角色配置及 ServiceContext._init_mcp_components 接兩個隔離 loopback HTTP，真握手、兩頁、同名、停用再恢復、模型收件與顯示、錯誤、通知後移除／改名／輸出 Schema 移除、錯身分及恢復。變更只失效該服務，熱呼叫不重列，其他服務仍僅兩頁。通知由 SDK handler 注入，沒有宣稱網路推送實測。
- 首批回歸 248 tests，9 failure、14 error（含子案例，suite1）。正在處理舊假設與真缺口，未採用。

## 18:05 交接

- 獨立 R7 授權已在原 PID 同角 refresh 完成。詳見 C:/work/artifacts/kuro-text-research-20261210/R7/Progress.md。K01 變更、重放與回退全數排除 prompts/persona。後續核對以 R7 revision 2 為準。
- 新增失聯注入重現 SDK TaskGroup 退出時拋 RemoteProtocolError，可能連帶取消同輪。改由每個 SDK 連線在同一任務進出其 scope，失聯使該 handle 與目錄失效，不重送。原 executor 仍管理 turn。修正 canonical ID 一次解碼。reg3（test_k01_registry test_http_mcp test_mcp_m0_discovery）24/24 過，含 peer 錯誤零送出、同輪斷線再明確讀取成功、Unicode 及空格／百分號同名隔離。M3 歷史、取消與收據結算仍在整合。

## M3/M4 · 18:13

- 正式三條 consumer 已移除市場覆寫及專屬新事件。market_turn.py 唯一殘餘呼叫者為舊單元測試，連同專用判定退役。ToolCatalog 舊排序／專用提示只留相容 API，改為延遲載入，正式 chat 不呼叫。infer_tool_intent 的市場欄位仍供既有人格場景。prompt_mode_flag 在 chat 開頭重設 false，未找到自動切換，測試由隔離入口切到相容分支。沒有新增自動重試。日文只依原 session+submission 回條結束，無本機計分。郵件、Workspace、Calendar 舊契約保留。
- 設定與呼叫以 canonical 單次還原，角色啟用與 policy 各自生效。探索未命中可瀏覽來源索引，呈現來源 enum。停用再啟用、變更通知、連線失效與明示 refresh 均有隔離案例。SDK scope 由各連線任務進出，明示刷新回收舊任務。來源授權預設只作政策核對，無 web/OMI 業務參數注入。新 outcome=reply_received，舊 actual_success 事件不重寫。
- 長結果保留兩端、來源限制與游標，資源標未讀，原件保留於當次 ToolResult。歷史每個非 running 狀態一條 tool_call，帶 project/turn、識別、限制與回條欄位。舊無範圍 omi_evidence 保留原始可讀，僅無專案同對話可帶回，抑制來源時排除無法歸屬項。取消區分核准前和送出後，僅依相符回條消除未決提示及語音狀態。test_k01_receipts 4/4，含兩筆已套用回包遺失、只解一筆、長尾限制、舊事件及跨專案。suite2 共 247 tests，僅兩個 prompt persona 失敗，已補回原 generic mcp_prompt_string 待重驗。根層 test_g2_tool_settings、test_native_tool_review.Pairing、test_multilingual_speech、test_speech_semantic_alignment、test_concise_tool_speech 89/89。未操作 Qt。
- 18:04–05 probe.py compare 直接 MCP 與 Kuro 真 ServiceContext/ToolSelection/Executor 各自握手。六服務共 207 列，模型 197，兩側完整 descriptor digest 全同。冷建 9468 ms。五類 OMI 核對欄位一致，名單 18、兩種 TW 摘要各首 3 且 has_more，詳情取真 ID，單標的 v4 cached evidence_only、decision_ready=false。日英學習、資產健康、聽力健康一致。Workspace 全物件不同，待分辨啟動時間與身分。另由本 Job ChatGPT 實呼，名單 def8b513adc9191c287b、程式提名 fcdacf80cabf4bff8fcd、單標 0907c72a88ec535c0177 及學習／資產／聽力摘要相符。Reviewer 18:09:50 另核詳情 ID/revision/origin 相符，盤後 18:08 有新資料，不跨時強求摘要相等。
- 真模型隔離 probe 初測裸問有未查與選錯鄰近工具。只允指定唯讀樣本，擋下錯工具，沒有真副作用。探針舊版把本地攔截拋例外，所得 unknown 屬探針限制。補通用未命中索引後名單可顯示，程式提名兩種問法與明訂 OMI_SCREEN、明訂 omi_ask 的樣本收到指定結果。名單與提名經去識別後才進供應商。Reviewer 指出「盤後自動」映射只見 OMI ResearchPanel.tsx:9，server.py:976 未說明，read_data_freshness 在 server.py:1929 為市場捷徑。保留來源端語意缺口，不把映射搬進桌寵。R7 繁中提問指定日文仍失敗，純日文提問通過。未封版。

## M4 完成的檢查與 M5 採用前 · 18:22

- envs/kuro-llm310/python.exe -B -m unittest（PYTHONPATH=Open-LLM-VTuber/src;Open-LLM-VTuber;.;Open-LLM-VTuber/tests），suite3 共 251/251，114.518 秒，exit 0。模組為 test_conversation_mcp test_dynamic_tool_turn test_http_mcp test_japanese_exercise_history test_k01_host test_market_preflight test_mcp_m0_consumers test_mcp_m0_discovery test_mcp_m0_identity test_mcp_m0_integration test_mcp_m0_memory test_mcp_m0_omi_path test_mcp_m0_policy test_mcp_m0_privacy test_mcp_m0_results test_mcp_m0_schema test_no_tool_query_truth test_omi_effective_arguments test_owner_receipts test_paos_local_memory_routing test_persona_journey test_persona_runtime test_project_workspace_cutover test_selection_lifecycle test_speech_long_inventory test_tool_argument_diagnostics test_tool_catalog_market_routing test_tool_policy_omi test_turn_constraints test_web_research test_write_recovery test_k01_registry test_k01_receipts。根層另 89/89。兩份涉及對話框的測試僅更新回條預期，test_calendar_tools 和 NativeReview 未跑。正式 source 內 prompt_mode_flag 僅兩處賦 false，無自動 fallback。
- test_executor_refresh_retires_sdk_transport_before_reselection 真 loopback 連續三次經 executor discover(refresh=true) 後依當版 alias 派送。每次重選前舊 SDK 任務全結束、送出後一個、turn 結束零個，三次實收。未另建管理器。新增混合回歸後 test_k01_host 2/2，先禁用零呼叫、同 Agent 下一輪真選取兩個同名工具、兩頁 100+80 筆逐頁完整雜湊（含游標、時間與尾警告），另一來源錯誤獨立保留。這是合成 provider 與 MCP。
- 原機 .tmp/k01/replay.py 產出開工樹差異 host.patch（16 檔 fddb25e15649a6c817dbe3f890983aecb807c5123f5ee2e704b3fc9dd314bb82）、tests.patch（15 檔 b8d1bc54966b710a206bc3c4a64ea23dd9cd39fac3fa388f9a953d1012e11c99）、settings.patch（僅本機 86594ecc6913b6e8e21d5ea010a32968f334196e828ab425e4bfdb40b16a11ca）。pairs.json 包含兩端逐檔 SHA 或缺檔，before、stage 和 isolated-by1ctgk2 保留原件。回退前核對現況仍等於後像，閒置時依 settings、tests、host 順序逐份 git -c core.autocrlf=false apply --reverse --check 再 --reverse，前進反序，沿 Launcher 載入並核對。漂移先人工合併。不要整樹還原。驗收腳本、文件與獨立 R7 均不在 patch。
- 隔離重放頭兩次缺 prompt_loader 和 speech_lanes_prompt.txt，補齊 fixture 後雙向 check、apply、逐檔 byte/absence 核對及實載均過。逆向 test_write_recovery test_owner_receipts test_japanese_exercise_history test_market_preflight 23/23，正向再加 test_k01_host test_k01_receipts 共 29/29。兩側同份 policy、R7 digest、十個服務連線身分和限制摘要一致，PAOS 七項，未接 Memory Core。Schedule 只在標準相對位置注入，故隔離複製完整路徑；未在正式重放。
- 18:21 CLI ready、舊 boot 不變、revision 13e0e8678ce32d5a，restartRequired=true，磁碟 5293811ced818d72。GET 與 Pet idle，無選取／切換。CLI playback 固定 unknown，另用後端含播放任務的 idle 及 Pet 狀態核對。Voice 34284。待最後讀回後只採用一次。


## M5 正式採用與來源對照 · 18:24–26

- 最後檢查舊 boot、PID、上次操作、原檔、Kuro、idle、無進行中切換／選取，Pet idle、麥克風／相機／螢幕未啟用。只將已驗的五個 expected_name 原子套入原機 mcp_servers.json，其他參數與 policy 不動。舊 pair 保留相容及目的地限制，新增服務不依賴該表。
- 僅一次 `kuro.cmd restart --expected-boot f1f22a76a415475fb41b69b8cd9eef7f --json`。原操作 2c8616b0c63341928c57cca2bf7f130d 回 restarted / verified / exit 0。last.start scheduled 是內部啟動記錄。新 boot 78f6c145672a4bb9a58a8e0ea0c74589，Launcher 146556，後端 37328，Pet 36700，Bridge 44924，Core 32200。revision=磁碟 5293811ced818d72，ready、restartRequired=false，llm/bridge/core/pet/profile 與 connected/handshake/characterMatch/projectMatch 全真，無未知 owner。中央 Voice 18890 仍 PID 34284。
- 18:24:16 另跑 .tmp/m5_owner_readback.py，CLI、GET /launcher/status 與 Pet 均正常。qt-primary 和 pet-presentation 在，無選取、無切換、idle。Kuro／クロ kuro_01、原專案、hoodie、voice kuro、gpt-6-luna。active/default/disk 同為 R7 revision 2 digest 30a1794495bd7d4743acef0c2f8e1b6e0e2ef194cb16feec3450950b21bfe1d4。History 和記憶數量、檔名及內容摘要逐欄等於 M0。人格另存 R7/after_restart.json。
- `probe.py compare --formal --gpt <原機 .tmp/k01/gpt_fields.json>` exit 0。正式 POST /launcher/tool-inventory 229 列逐一對 inventory.before，名稱、allowed、reason_code、operation 各零變動，十服務已連，memory-core 未配置。policy digest 4155a0ec99d176dcc5a4aea4d29e466e34ecce11011c8292ac61adf18c24dabc。閒置 confirmation_available=false，正式會話須在交談入口拿 review_verifier 配對才可確認。未在正式端嘗試。allowed 僅為清單投影，仍有逐次檢查。
- 正式和隔離 Kuro 逐列核對名稱、輸入／輸出摘要、可見性、政策及其他欄位，並與同時直連完整 descriptor 摘要相符。冷建 7953 ms。OMI 80/72、英 17/17、日 37/35、聽 7/7、資 7/7、工作區 59/59，合計 207/197（來源／模型）。PAOS 版本欄空。六個真讀取工作流均有回覆，Workspace 全體只差各 stdio 的 runtimeStartedAt，其餘 17 欄一致，摘要 7ac1b07cff3a2c9b1fcd。
- 18:05 與 18:24 名單 18 筆 def8b513adc9191c287b、程式提名 fcdacf80cabf4bff8fcd、第一筆詳情 b40a86571288f3e28653、單標快取 0907c72a88ec535c0177 均不變。盤後摘要分別 d5adb7baea2538814a73 和 b05d044cc65e2024794f，兩時點各與同條件直連一致。兩類清單各取三筆且仍有下一頁。18:09:50 Reviewer 的 ChatGPT 核對另見上段。摘要只針對 probe.compare_fields 列明欄位。
- 本次 ChatGPT 可見 194 名稱全有。Kuro 另有 english_get_ielts_progress、english_list_practice_sessions、listening_get_attempt_result。由可見 TS 宣告擷取頂層鍵與必填性，182 相同、9 不可判別、3 有差。英語 english_preview_practice_record 與 english_record_practice 直連另有 listeningResult，submission 必填性不同。聽力 listening_submit_answer 直連另有 finalize。未嘗試寫入。無法確認 ChatGPT 原始完整 Schema、版本、授權身分或執行政策全等。


## M5 正式後的隔離回歸與產品模型

- 同 Python、同 unittest 執行 test_k01_registry test_k01_host test_k01_receipts test_dynamic_tool_turn test_no_tool_query_truth test_write_recovery test_persona_journey 共 31/31，65.922 秒，exit 0。與前次有重疊，不加總。沒有實送外部寫入。
- model_probe.py 使用目前角色包和 gpt-6-luna，暫存 History/Memory、無正式聊天、模型 store=false、SDK 無自動重試。真 ServiceContext、對話、工具選取與模型收件，名單及提名以 ITEM/CASE 代號和有限欄位送入模型。範圍外工具及第二次資料呼叫由探針攔截。這個限制只存在於測試。語音記錄在 repair 前擷取，未播放。bytes 是請求物件字串 UTF-8 長度估算。first_ms 為首個 display_text 回調，可能包含工具狀態。more、cache 等是文字線索，不能獨自證明答案正確。
- 18:24 起先限 OMI 目錄。--literal roster program tw screen screen_explicit fresh_explicit no_call 各一次。自選先取對，18/18 按序，另一次查不同 watchlist 被探針攔。未指定市場的提名省略 market，被第一版探針擋，無法歸因於來源。台股提名嘗試後 result_unknown，原探針未分開來源和投影錯誤，無法判定。放寬未指定市場的樣本並加收件記錄後，program 僅探索，tw 收 20 筆、想續頁被攔，告知還有後續，未逐項列代號。裸問盤後選到 fixed roster/postclose，探針未送。指定 OMI_SCREEN 則 3/3 按序並述後頁。指定單標快取有 v4 收件，回答含標的、快取及限制線索，未逐句驗證。no_call 零送出，回答無法證明被拒。
- 同條件控制組 model_probe.py program tw 明訂 TW / PROGRAM_NOMINATION / summary / 3 / 0。各實送一次，參數摘要同為 362192d2a492cdbf68d2，三筆來源欄位摘要同為 e9b1b648e141a233fd13（僅列資料，與 compare_fields 的整體摘要定義不同）。兩題均按序列三筆、提及後頁、暫存 History 與 display 一致。模型 5/4 輪，首段 8125/6000 ms，完成 10281/7750 ms，speech ready / anchor_source_missing。未據此宣稱裸問等效。
- 反例另用開工前 test_no_tool_query_truth.NoToolQueryTruthTests().turn(原美股問題,available=True) 搭現版 Agent、暫存記憶重播。故意讓 provider 在零呼叫時編造權限拒絕，實測 display 和 agent._memory 都保留錯句。此反例未過。新測的遵約 provider、故障回條與真模型單樣本不抵銷此風險。沒有把市場關鍵字覆寫搬回，亦未引入另一個語意裁判。


## 完整目錄加驗與 AC06 重開 · 18:29 起

- `model_probe.py --full full_roster full_program` exit 0，兩題各一次，未重試。此時正式版本 5293811ced818d72。隔離 ServiceContext 使用正式 registry、實際角色服務清單與政策，相對 stdio 腳本改以同檔絕對路徑啟動。正式與隔離連線十服務各列數相同，229 名稱、219 model_exposed、214 allowed。逐名核對兩旗標、reason、input/output Schema 雜湊，兩邊摘要 fba7df4de2b9938dd772，差異空。仍按需 discover。Workspace 啟動時依既有方式讀 scope。對話中只有指定 OMI 唯讀工具可送，無正式聊天或私人原件送模型。
- gpt-6-luna、R7。「從 OMI 讀我的自選股，照原順序列出」第一步 discover service=OMI 未載入，轉到 omi-search，第一個選取和實送均為 omi_read_fixed_research_roster({})。共四次探索、一次來源呼叫、六輪模型，零攔截。provider 收到代號，列 ITEM01 至 ITEM18 全部按序，說明無法確認代號為真股票代碼。首段 6796 ms，總 8406 ms，speech ready。暫存 History 與 display 相同。
- 「請讀 OMI 台股程式提名，來源 PROGRAM_NOMINATION，TW，只取第一頁三筆摘要，標示是否還有下一頁」第一步無服務限定探索，首次選取及唯一實送為 omi_list_research_proposals，參數摘要同控制組。兩次探索、四輪模型，零攔截。provider 實收，按序列 CASE1–3、修訂和時間，明說有下一頁、僅摘要、未包含完整證據。首段 11204 ms，總 13094 ms，暫存 History 相同。speech unbacked_value，不能稱語音通過。原始兩次去識別收據保留在 .tmp/k01/full。本次未重試這兩題。
- 使用者要求修復先前確認的 AC06 回歸，授權必要正常採用。保留上述已載入版本獨立前像 .tmp/k01/pre_ac06。恢復 adversarial provider 後 test_no_tool_query_truth 8 tests 中含子案例共 8 failures，見 ac06red。新增共用回合執行證據處理與跨片段、語音、歷史回歸。首批 26/26，負例曾抓到「上一次」、否定本輪與本機阻擋後誤稱來源拒絕，修後 13/13。尚未換版。


## AC06 修正與可逆性 · 18:41

- 本批僅五檔。mcpp/execution_evidence.py 依本輪 tool_call_status 區分探索、本機拒絕、可能派送與已收件。basic_memory_agent.py 在各 provider 的文字片段進入顯示、下一次模型訊息及短記憶前套用同一判斷。只在本輪無派送證據且可辨識明確衝突時改該片段。保留引用、否定、條件、翻譯、歷史討論及一般文字的測試。保留真拒絕和成功，未知不改稱未執行。沒有業務詞、整輪替換、額外模型或工具重送。single_conversation.py 在既有語音修復後沿用同輪證據再查一次。原 lane 或修復語音出現衝突就不播該 lane，畫面保留有效內容。沒有變更語音引擎。
- test_no_tool_query_truth.py 恢復帶舊拒絕的故障 provider。test_k01_execution.py 加入逐字、Claude metadata、prompt 文字與 JSON 參數、跨語言、保留上下文、真 process_single_conversation → socket／History／短記憶及合成不實語音。兩種語音故障均零 TTS。這是有限語句辨識，無法保證所有自由改寫、隱含引述或跨服務歸屬。已有可能派送或真回條時不推論其他服務的結果。語音有衝突可能整段靜音。
- 第一版等到句尾，根層語音三模組 82 項有 1 失敗，13,500 字無標點只交付一次。改用同一組片語起始決定最早需等待的位置，無歧義前綴即時交付。原測不改，82/82，4.924 s，85 個顯示封包，0 Bridge。原機 cost.py 合成逐字 13,500 字九次中位，直通 1.47 ms，含處理 23.79 ms。每字要求暫停 20 ms 的 Windows 樣本，普通句首片段 31.12→35.93 ms，疑似矛盾開頭 31.68→429.56 ms（等句尾）。長句若早有候選且無標點，後段仍可能等到結束。這是片段處理量測，不推論桌面首字。
- changes.json 列開工工作樹至最終版的原機 patch SHA256、逐檔前後像及本批子集。取代早期 patch 版本，舊版存 pre_ac06。完整逆向／正向在 isolated-r_kv1ayk 通過，17 個 host、16 個 tests 和一個本機設定，23/23 → 43/43（另含 Claims 與 no_tool_query_truth）。只退本批用 .tmp/k01/ac06.patch，不與完整 patch 疊用。先核對五檔仍等於後像，git -c core.autocrlf=false apply --reverse --check .tmp/k01/ac06.patch 再同命令移除 --check，正向去掉 --reverse，沿 Launcher 採用。delta.py 在 ac06-zl6esv0n 實測雙向位元與缺檔，直接執行開工原 fixture，假拒絕顯示／記憶由 true/true 變 false/false。獨立 R7、其他設定與歷史均不在這批。


## 最終驗收矩陣

acceptance.json 為去識別的直接、隔離與正式目錄證據。compare、finalcompare 分別是換版前與第一次換版後。finalmodels、literal2、controlled、full 為逐次保留的模型樣本，包含失敗。早期探針的保護條件與後續改動見上文。connector_fields.json 保存當時 ChatGPT 宣告可比部分，布林為必填，null 為無法判定。比對時將其絕對路徑傳給 probe.py compare --formal --gpt。原始私人設定及工作樹 patch 僅留本機。

| AC | 結果 | 可查證的範圍與限制 |
|---|---|---|
| 01 | 隔離通過 | test_k01_registry，從角色、ServiceContext、Launcher 設定到模型與回覆，陌生 HTTP 只用配置，未預授權。 |
| 02 | 隔離通過 | 真 SDK 兩頁、通知失效、重連與 schema 漂移、清除舊 outputSchema、錯 peer 零送出、重新選取與任務退出。跨版本回覆由 test_k01_host 另驗。通知處理器注入。 |
| 03 | 部分 | 完整目錄兩題首次資料工具皆正確。明訂兩來源及相同條件換問法成功。裸問提名或盤後未穩定選對，保留來源說明缺口。 |
| 04 | 指定樣本通過 | 名單按序，提名說明只讀摘要和後頁，詳情用清單實際 ID，單標 v4 快取僅證據。未驗所有自然問法或版本修訂情境。 |
| 05 | 隔離通過 | test_k01_host 的跨來源部分成功、零筆、未知格式、過期，dynamic_tool_turn、http_mcp、receipts 的拒絕、失聯、取消。未操作正式故障。 |
| 06 | 原回歸通過，語意有界 | 原反例逆向紅、正向綠，含跨片段與舊拒絕。test_turn_constraints、混合兩輪確認本機限制及恢復。一般自然語言仍可能漏判或誤判，見上。 |
| 07 | 已測契約通過 | selection_lifecycle、omi_effective_arguments、turn_constraints、registry、確認取消與 owner 拒絕。未知名稱不跨授，App-only 不派送。正式 229 列未擴權，未實際操作核准 UI。 |
| 08 | 隔離通過 | write_recovery、owner_receipts、k01_receipts，原 ID、pending、查無、確認未套用、已套用遺失、兩筆只解一筆和取消。未實寫，未聲稱所有來源都提供持久查回。 |
| 09 | 部分 | 兩頁雜湊、UTF-8 窗口、尾警告、游標、原 blob 與未讀參照。未驗 ChatGPT/App 真附件端到端交付，截取與未取完仍須依來源續讀。 |
| 10 | 部分 | 三種模型迴圈隔離、舊事件範圍、跨角色 History、短記憶、語音衝突測試。真模型只驗 gpt-6-luna。prompt 僅相容、Claude 非線上。語音有缺失與未驗語意，R7 日文要求仍有失敗。 |
| 11 | 部分 | 六個來源同時直連與 Kuro 逐列、各一真讀。ChatGPT 名稱與有限欄位對照，權限主體、完整 Schema、實寫和 App 互動無等價證據。 |
| 12 | 正式載入與讀回另見末段 | Launcher 與正式 inventory，原問題由隔離 consumer 實跑。完整目錄兩次樣本留在首次載入版本，未在正式對話操作。 |

最終版執行 suite3 同一命令加 test_k01_execution，259/259，114.632 秒，exit 0。根層語音 82/82 另計，無重複累加。新兩檔 ruff check、相關 Python 語法與 git diff --check 通過。正式載入準備只因本次 AC06 production 修正。沒有修改工具政策、模型設定、其他專案、正式對話或長期記憶，沒有操作 UI、交易、寄信、commit 或 push。


## M5 最終正式讀回 · 18:44 台北

本次因 AC06 實際 production 修正另獲准載入。先核對原 operation、boot、行程、ready、後端與 Pet idle、無選取／切換、麥克風等未啟用，全部前後像符合。本批未再寫設定。執行一次 `kuro.cmd restart --expected-boot 78f6c145672a4bb9a58a8e0ea0c74589 --json`，跟原 operation d668088c1b254379a2407aebce244359 至 restarted / verified / exit 0。兩次不同版本的採用各一次，未重送。

- .tmp/k01/verify_loaded.py、.tmp/m5_owner_readback.py、Get-NetTCPConnection 再查。boot f5544c5f6d5d4664ba6db51916ccde5e，Launcher 31496、後端 111808、Pet 151004。revision 與 source_revision 同為 f744e4d214708613，ready，5/5 checks、4/4 chat，restartRequired=false。GET 兩連線在、idle、零切換、無選取，Kuro、R7、voice、模型如前。中央 Voice PID 34284。History 34/108、記憶 6/0 及 M0 各摘要未變。
- POST 正式目錄仍 229/219/214，逐名摘要 fba7df4de2b9938dd772、policy digest、六服務 peer_name / peer_version / 完整 Schema 摘要與首次採用相同，Memory Core 未接。未另外重啟共享服務。
- 採用後 test_no_tool_query_truth test_k01_execution test_k01_host 17/17，4.835 秒，exit 0。measure_stream.py 一次隔離真模型，零工具、一個模型請求、179→159 文字片段，首片段額外等待四捨五入 0.00 ms，首 display 2172 ms，完成 3047 ms。明說本輪未呼叫、不能證明被拒，未虛構執行，History 與 display 一致。speech semantic_unverified，未播放。只驗本批，不重試先前完整目錄兩題。詳見 acceptance.json 的 after_ac06。
- **已採用，保留部分驗收。** AC12 的正式版本、身分、目錄與隔離重跑完成。無正式聊天注入。完整目錄兩題為前一版的隔離產品模型證據。AC03 自然問法、AC06 自由語意覆蓋、AC09 真附件、AC10 語音及 AC11 跨宿主等價仍有上述限制。另 R7 短句隔離首音訊封包 12.094 秒，無播放回條，中文指定日文仍有失敗。畫面與聽感由使用者自行驗收。未宣稱整體封版。

