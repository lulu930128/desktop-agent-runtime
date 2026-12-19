# A ｜ Runtime 回歸與本機採用交接

2026-12-15 15:19 +08。Kuro main `bb8ef38c952ddaec5e3e4d5aafdc3de3d99a9e7b` 加本機多人 WIP。Python 3.10.12、Node v24.14.1。[介面](contract.md) · [隔離回執及程式雜湊](runtime-evidence.json) · [測試](../../../tests/test_lululab_runtime.py) · [Qt](qt.md) · [語音](voice.md) · [Pet](pet.md)。W 依完整站的 docs/agent-api-handoff.md。A 未發布、提交、重啟或寫正式資料。

## 本機載入

15:18 唯讀 `kuro.cmd status --json` exit 0。Launcher 和 Pet 顯示 ready，restartRequired=true。以下指紋是此刻的 owner 狀態，實際換版前請重讀。Qt bundle 的 owner 雜湊與 E 發行的 RELEASE_PIN 分別核對。

| owner | boot | disk | 狀態 |
| --- | --- | --- | --- |
| launcher | f8f864f893420581 | 7187ab76f5479146 | changed |
| conversation | 459c8487c4cda264 | a58865ba6d99a833 | changed |
| qtBundle | 62727e934576913d | e9103d9848892865 | changed |
| pet | 80314a2f9b9996e9 | 3da37bcdef5c5055 | changed |
| core | 7b59b8879b138fa5 | 4ff594e6fea79d94 | changed，非 A 變更 |

## 採用順序，交由主審執行

1. 核對當下 boot、owner 狀態、原啟用與顯示設定、在途工作及舊版回復來源。確認其他組的 changed 已納入整合決定。驗 E 的 pin 與資產、G 的主程序、D 語音及 A 的 Python 檔案均在同一個 Kuro checkout。保留現有資料、對話與分類。
2. 主審核准且閒置後由原 Launcher 的受控換版流程採用，核對新 boot、ready、adoption.owners、restartRequired 和兩角色。Launcher 的 services.py 會同時傳 KURO_AGENT_WORK_FILE 與 KURO_PROJECTS_DIR。既有 Workspace lifespan 持原 journal 單一寫入鎖，另開同目錄 workspace.workspace.sqlite3 保存請求簽章、進度、綁定及偏好。不改既有 workspace.sqlite3 schema。只在該路徑首次建立 %LOCALAPPDATA%/Kuro/workspace.token。不要印出或轉交瀏覽器。
3. 確認 B 的 Gateway 使用相同 Windows 帳號及 W 的 gateway/desktop.mjs，固定 IPv4 loopback 23456。先經 W 的 tests/agent-live 唯讀預檢，核對聲音 remote=false、選取、角色與裝置。舊 combined 不具備這條路徑。若 API 回 OFFLINE，先查 Workspace 啟動錯誤、token 可讀性及該角色的 qt-primary。不要重派原請求或回退到切換全域角色。
4. 獲正式測試授權後，再以合成新歷史驗兩角色、續聊、斷線讀回、工具重新探索及盤後行情、語音與外觀。保留原 request、actor、history、revision、speech_request_id 及 Pet 回執。Web 切頁不得改 Qt focus。實體裝置、主畫面與聽感另驗。應用程式重啟後未完成的請求為 unknown，只核對原工作。
5. 若異常，先停用新寫入，依一致的前版 Launcher、Conversation、Qt pin 與 Gateway 還原。保留 History、原分類、workspace.sqlite3、同目錄的回執庫及工程定義。升級舊分類只建立獨立穩定綁定，原映射維持可讀。未演練正式回退。

## 執行與邊界

- [Gateway](../../../Open-LLM-VTuber/src/open_llm_vtuber/agent_workspace/gateway.py) 與 [Turns](../../../Open-LLM-VTuber/src/open_llm_vtuber/agent_workspace/turns.py) 在同角色的 qt-primary 及既有 process_single_conversation 上執行。相同角色一次一輪，其他角色可交錯。每輪複製代理和設定、重綁模型呼叫，以指定歷史載入記憶。歷史仍由 History 寫入。以 workspace-changed 通知兩端讀回。UUID 對相同內容只執行一次，內容衝突拒絕。停工作與停朗讀分開。
- 工程沿用 ProjectDefinition 和 revision，先寫新版提示，再原子替換 project.yaml。刪除保留舊檔，仍有歷史綁定時拒絕。專案核心指令在本輪系統提示，白名單與原工具政策交集生效。路徑僅作參照。references 支援帶來源的文字摘錄與逐題選取，沒有新增本機任意檔案讀取或 PDF 解析入口。用量無來源為 null。模型覆寫受既有 provider 與能力限制。
- OMI 案例以主審提供的 compact 欄位建構合成回覆。工具執行、回執與歷史均走實際 Runtime。只組合同一 snapshot 的價格與時間，標的混雜時拒絕。cache_only、整體未就緒或缺即時證據時保留有效價格、時間與缺項並標記非即時。無回執時不放行模型猜價。未查正式市場、未呼叫交易或帳戶工具。模型若沒有選取工具，使用缺證回答。
- 語音設定與通知沿用 D。read 先驗可信通道、裝置、參數、任務及事件版本。9 組無效輸入均未呼叫 journal.execute，正確 UUID 重送兩次只寫一次。手動朗讀只取相符 actor、history、message_id 的已保存助理內容。Web 語音預設靜音，只有使用者明確變更 remote 才可能觸發自動播音。
- 角色外觀由主 Qt socket 定向至 E 的 apply_device，再經 controller 及 ai.deviceAck 讀回。實測隔離 loopback 的 B Node adapter → Runtime → E Python adapter → Runtime，模擬 Qt socket、Pet controller、模型與 MCP 傳輸。重複 UUID 只生成一次、只發一次外觀命令。兩端同訊息 ID 和回答，語音模式由 Web 寫、Qt 讀。此測試未操作實際視窗或播放。Web 目前逐筆 bind，整批 upgrade 可由 Qt 送出。
- 工具更新以角色現有 ToolManager 局部刷新，下一輪先按允許的服務處理已標記改變的定義。隔離測試涵蓋 omi-search、project-workspace、japanese-study 和額外註冊但未探索的服務。真實各服務版本及連線尚待採用後核對。

## 重跑

從 Kuro 根目錄執行。需 W 同層 checkout 與 Node 才會執行跨 adapter 測試。測試使用臨時資料夾、臨時憑證、隨機 loopback 埠。A 的 13 項均通過。E 更新通知 read 後重跑下列 22 個模組合計 223 項，221 通過，0 失敗，2 跳過，exit 0。兩項為 test_native_tool_review 中需 KURO_TEST_NATIVE_REVIEW=1 的本機 Qt 與 stdio 工具審批測試。另重跑隔離紀錄的三個情境，3 通過，0 跳過，exit 0，與前述集合重疊。核對 22 份來源 SHA-256 及跨端讀回，Yuki 的 request 為 743024de-b6f2-4b26-8ff2-de3996b1b331，兩端 message_id 均為 330fd456c54b418a98f1cdfb88d85f42。A 範圍 git diff --check 通過。

```powershell
$env:PYTHONPATH="tests;Open-LLM-VTuber/tests;Open-LLM-VTuber/src;Open-LLM-VTuber"
$env:LOGURU_LEVEL="CRITICAL"
.\envs\kuro-llm310\python.exe -B -X utf8 -m unittest -v test_lululab_runtime test_agent_workspace test_desktop_agents test_history_projects test_r4_history_transport test_workspace_voice test_qt_workspace test_multilingual_speech test_native_tool_review test_dynamic_tool_turn test_mcp_m0_omi_path test_mcp_m0_policy test_mcp_m0_discovery test_mcp_m0_results test_mcp_m0_privacy test_mcp_m0_identity test_no_tool_query_truth test_tool_catalog_market_routing test_persona_runtime test_persona_journey test_mcp_m0_consumers test_g3_conversation
```

## 15:36 +08 P2 修正，F 統一採用

A 本機 source 基線仍為 bb8ef38c952d 加多人 WIP。上方 15:18 指紋與 runtime-evidence.json 僅供前次隔離驗證追溯。本次沒有重送 F 的原 request，沒有重啟、換版或變更 OMI。

### 行情證據

- 經正式 Kuro ServerRegistry、ToolAdapter、ToolManager、ToolSelection、MCPClient、ToolExecutor 與原 policy，唯讀公開 2330。market=tw、realtime_policy=cache_only、refresh_if_missing=false、include_intraday=false。分別讀 compact 與 summary。真實 schema 預設 compact、prefer_live，未提供 outputSchema。該工具有選填刷新能力，沒有改寫其 read_only 提示或跳過探索。沒有送帳戶、持倉、交易或原對話內容。
- 修正前可重現。OMI v4 的 evidence.data 使用單一能力鍵 ["quote.snapshot"]。原實作只讀取巢狀 quote → snapshot。structuredContent、JSON 文字與經 Kuro 隱私投影的鍵一致。OMI projection.truncated=true 仍保有報價，省略 news.events。Kuro 模型視圖約 29 KB，未達 128 KiB 上限。狀態摘要的 2 KiB 上限不作為行情取值來源。
- ToolExecutor 在建立文字視圖前由同一份 owner 回應取證，仍經隱私投影及欄位白名單。兼容 literal key、巢狀、單份原始 JSON 文字及單一 result 包裝。不跨標的、市場或資料列補值。無額外 OMI 重試。資料時間只取同一報價列。summary 可用 last_trade_price 和 last_trade_time。整體 answer_ready=false 與報價 facts_usable=true 分別處理。
- 修正後兩種密度都讀到最後成交價 2000.0 TWD、2026-12-15T13:30:00+08:00、來源 twse_mis、盤後快照、stale、非即時。兩者都含 decision 受限及 news.events 省略。數字只記錄這次公開回傳。
- 另以腳本模型、臨時 ASGI Runtime、工程及 History，搭配真實 MCP 和原政策，依序執行 kuro_discover 和 omi-search::omi_read_stock_context。隔離 request 99db29f4-bf94-441e-9d87-9f349e9ebd79、kuro、revision 1、finished，工具均 completed，報價及時間與原始同列相符。Qt 及 Web 授權入口讀回同一 message_id 0796e08ff4e14625bf743e09ae529d2b，1/1 通過，exit 0。正式生成與使用者端驗收由 F 另用新問題確認。

### 啟動指紋

runtime_revision 只分離工作台生成的 user-UUID 工程檔與版本提示。保留 Launcher 啟動工程、角色預設或明確引用、無設定時的候選回退工程、既有靜態工程、角色與其他未識別檔。發音字典仍由 pronunciation 檢出，動態工程每輪以 revision 與 promptDigest 核對。未修改 adoption 比對或 restartRequired 判斷。當下以唯讀 inventory 計算 profiles 為 06875d0bbff39aab，與記憶體內移除本次動態工程輸入的對照一致。正式換版後以當下 boot 和 disk 重核。

本次 SHA-256 前 16 碼為 market.py 841aeeaba26faea0、tool_executor.py 24e03738cc06b925、runtime_revision.py 18f1aac1a82f5234、test_lululab_runtime.py 1985553202aa206d。F 請一併核對 Launcher 與 Conversation，mcpp 也在 Core 指紋範圍。

最終測試沿用上方清單另加 test_runtime_revision、test_runtime_capabilities。共 240 項，238 通過、0 失敗、2 項原生審批依原環境條件跳過，exit 0。含全部 16 項 test_lululab_runtime。真實 MCP 與腳本模型的隔離整合另計。修改檔語法、空白及 git diff --check 通過。
