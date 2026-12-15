# K10 驗收與重跑紀錄

2026-12-15，Asia/Taipei。對應[原計畫](Plan.md)及[進度、契約與回退](Progress.md)。下列正式紀錄更新首輪驗收狀態。

## 正式採用與外部 API 驗收

2026-12-15。沿既有 Launcher、桌面與 Provider 進行。公開版保留測量、判定與限制，原始回條、操作識別碼與工作紀錄留在本機。

### 已載入的版本

1. 驗證簽章與兩角色閒置狀態，透過原 Launcher 套用，以單次工作列模式進行桌面操作。
2. 正式畫面發現原生推理控制項在深色主題出現白底淺字。改用既有 --deep、--paper、--line，調整用量文字大小，重新建置並驗證簽章。重載修正後在 Yuki 對話實機確認選項可讀。Kuro 個別兩題在這次純 CSS 調整前測，Yuki 個聊與兩筆工作在調整後測。
3. 恢復原視窗模式後，實載 fingerprint 為 `e410cce993dee341f06f8127caa027eb4d9b74fc6284ebf1c3db6698710075b5`，manifest SHA-256 為 `39457f557e5bcd3fa5176e9593a432017e94c593bb74feaf3b6b2323f38887fe`。adoption aligned，restartRequired=false，兩角色 ready 且 idle。未重複送題。後續 [K09](../kuro-central-voice-controls-20261215/Acceptance.md) 更新了共同 UI。

### 正式 Qt → Runtime → Luna → Qt

實際操作桌面，核對畫面與可及性文字、History 的 model_usage 及 Journal 的 commands、jobs、steps。下表取自兩段合成對話與兩筆工作。

| 入口 | 要求與回報 | 已核對結果 |
| --- | --- | --- |
| Kuro 新對話 | high → high | 算術正確，44 reasoning tokens。送出後回到角色預設 |
| Kuro 同對話第二輪 | 無覆寫 → none | 算術正確，回報 0 reasoning tokens |
| Yuki 新對話 | low → low | 算術正確，58 reasoning tokens，覆寫清空 |
| 一起聊 | Yuki high，Kuro medium | 兩個 write 都 done，回報吻合 |
| 討論與分工 | Yuki xhigh，Kuro 無覆寫 | 個別意見並行，Yuki 在 write 及 synthesis 均回報 xhigh，Kuro 回報 none。3 步 done，整體 completed |

群聊與討論各只提交一次，原命令儲存各角色覆寫。未啟用朗讀、成長或排程。個別意見生成時曾提前提及主責總結及另一位角色，內容沒有依從「一句話」格式，不能把它視為已整合對方意見。驗收以後續獨立 synthesis 和工作終態為準。正式工作未刻意重送，重播去重由隔離測試驗證。

### 既有 OpenAI Provider 同模型對照

[cloud.py](cloud.py) 讀取現行 Launcher 解析的設定，限官方端點與 gpt-6-luna，沿原 LLMFactory 和串流 Responses adapter，關閉 SDK 重試，store=false。使用既有八題、相同 corpus hash，每題先 low 再 high。合成唯讀工具只在腳本內回值。逐題紀錄的 HTTP hook 只留選定欄位，不存 header、輸入或回覆內容。

| 強度 | 正確／完成 | 請求 | 輸入 | 輸出 | 其中推理 | 總秒數 | 每題中位秒 | 估算 USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Low | 8/8 | 9 | 463 | 377 | 298 | 10.078 | 0.6875 | 0.0002348 |
| High | 8/8 | 9 | 463 | 504 | 421 | 8.750 | 0.7030 | 0.0002983 |

18/18 都是 HTTP 200，wire effort、requested、mapped、sent、effective 及模型逐筆一致。工具兩組均先 tool_requested，續接 function_call_output，再完成答案。此次未觀察到 opaque item，該分支只有隔離測試證據。單輪固定順序，沒有證據認定 High 更快或品質更好。若要另行重跑，先依下方設定環境，在有外部 API 額度授權時執行 `& $py -B "$run/cloud.py" --paid ".tmp/cloud-$id.json"`。不覆蓋原始紀錄。

**限制**。正式角色偏好未更改。角色預設儲存只在隔離資料驗證。未實測正式麥克風、正式中途取消、具副作用的 MCP、max、其他雲端 provider 或外層 Auto 升級。新 CSS 版本的離屏 DOM 5/5、Python 224/224、Node 27/27、TypeScript check 及簽章驗證均 exit 0。較早的 W6 失敗另見下方。

## R4 與 R5 同模型對照

最終逐題收據由 [benchmark.py](benchmark.py) 經 LLMFactory 和現有 OllamaLLM 執行。Ollama 0.40.22，Python 3.10.12，openai 1.109.1，`qwen3.8:latest`，digest 前綴 `aaee06c39dcf2437`，Q4_K_M，temperature 0。端點限 `127.0.0.1:11434`。`/api/show` 列 off、low、medium、xhigh，預設 medium。本輪實測 low 和 medium，另測 Auto。沒有從模型名稱或 Codex 清單推算級別。

| 設定 | 正確 | 完成 | 請求 | 輸出 tokens | 總秒數 | 每題中位秒 | 生成 tokens/s | 峰值 MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| low | 8/8 | 8/8 | 9 | 1356 | 85.125 | 7.204 | 18.76 | 15303 |
| medium | 8/8 | 8/8 | 9 | 1497 | 92.297 | 6.633 | 18.18 | 15291 |
| Auto | 8/8 | 8/8 | 9 | 1256 | 75.624 | 7.492 | 18.44 | 15296 |

- 同一組自編合成題，題目與答案在腳本 `CASES`。時間推算、繁中用詞、日文變化、天文知識、虛構偏好更新、工具選擇、排列推導、工程未知寫入判斷各一題。扣除首尾空白後完全相符才算正確。工具題另要求從兩個函式中恰好選一次 `read_status` 且參數為 A7，收到合成唯讀結果後正確回覆 K81。工具第一步 `tool_requested`，下一步 `completed`。沒有連接正式 MCP 或執行任何真寫入。
- 每題固定 low → medium → Auto。HTTP 回應 hook 只取原請求路徑、模型、think、串流旗標、工具數量及狀態碼。27 次 HTTP 與收據逐筆比對。另一次在首段可見文字後關閉真串流，收據 `cancelled`，無最終用量。這證明用戶端關閉，無法從中推斷伺服器實際停止時間。Ollama 未回報 effective、reasoning tokens、cached tokens 或單價，相關欄位為 null。
- 初次 R4 工具兩格因建構 ToolCallObject 缺 type 而 KeyError，修正後工具重跑兩格皆過。首次 Auto 及前一輪並列對照 留作追溯，前一輪之後曾補設定錯誤拒絕及串流防護。上表只用最終完整重跑的資料。
- R4 的排列題 medium 用 470 tokens，low 用 570，工程題分別為 452 與 229。策略 `qwen38-r4-v1` 僅接受已測同名、同 digest 前綴、仍列 low 和 medium 的模型。使用者選 Auto 時以最後一則使用者訊息的多步線索選 medium，其餘選 low，工具分支另記原因。決策凍結在本回合，手動選值優先。沒有額外分類、驗證或重送。工作以原 operation 查重，未知寫入仍須查原收據。
- 此樣本中 Auto 總耗時最短，單題中位時間卻最長。三組全對，沒有證據區分品質。題目亦用於選策略，沒有獨立保留集、使用者評價、隨機順序或成本資料。模型暖機、快取和共用 GPU 會影響結果。未證明節費、一般任務優勢或額外路由的收益。

## R6 本機模式對照

最終開關收據使用同一引擎和 `qwen3.5:9b-q4_K_M`，digest 前綴 `56671c2ab9385f9c`，只宣告布林 think。取日常、工具、分析、工程四題，先 off 再 on。兩組均以 HTTP 投影查證實際布林值。

| 模式 | 正確 | 完成 | 請求 | 輸出 tokens | 總秒數 | 每題中位秒 | 生成 tokens/s | 峰值 MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| off | 2/4 | 4/4 | 5 | 43 | 9.874 | 0.367 | 105.60 | 15277 |
| on | 3/4 | 3/4 | 5 | 8249 | 82.080 | 20.375 | 101.12 | 8946 |

本輪開啟思考答對了關閉時答錯的排列題，但日常題耗時 40.204 秒後截斷，4051 個輸出 token 沒有可見回答。關閉思考的日常題正常結束但答案錯誤。開關均完成工具續接。
初次紀錄保留工具 KeyError 及日常題開啟思考後輸出 4051 tokens、可見 0 字、終態 truncated 的案例。修正後工具紀錄兩組皆過。上述評分只用最終同批四題。總輸出包含模型生成的各種 token，不能據此拆分思考量。這次未設定 reasoning-only budget，也未強制插入停止標記。

硬體為 RTX 4080 16GB。`nvidia-smi` 每約 0.8 秒讀 GPU 0 全卡已用 MiB，取各組實測峰值，包含其他程序和切換時殘留的模型。吞吐採總 eval_count 除以總 eval_duration。時間為各題從 turn 建立到終態的牆鐘，含模型載入與本機檢查，首段文字時間見逐請求。300 秒 timeout 僅用於實驗。未下載模型、清空 GPU 或關閉共享服務。

## 正式入口的隔離證據

- Qt 候選使用原 owner build、Qt WebEngine、QtRuntimeChatClient、暫存設定及合成 WS。無痕 profile、Luna 選項、角色 medium 寫回、單回合 high 送出後清空、未回報顯示未知，共 5/5。離屏環境有 Chromium D3D context lost 訊息，驗收只涵蓋 DOM 和事件，不涵蓋實體畫面或人工操作。
- 候選 fingerprint 為 `1123abe2426befdaf3d26c8cdb66d2f131ca1a382f4a997813c35c461fd05298`，manifest SHA-256 為 `48a76f6bfb079fb30ec8fa28b37f5b8f6b75f8ccdbae1b951a18ea34cbbd5a3b`。原 build owner 的 `--release --verify` 通過。`releaseVerified=true`，`productionAdoption=false`。
- 本機 consumer 用暫存 History 事件、Journal 及既有 ConversationTests 合成上下文。BasicMemoryAgent 對話結果含 43，覆寫 medium，WS 和 History 請求一致。討論工作 author.compose 結果含 12，讀取角色 low，step done，重播原 operation 得 replay。此處只檢查數字出現。ASR、TTS、記憶寫入、一般訊息儲存及網路傳輸由 fixture 替代。
- Qt 到真本機模型再回到 Qt 7/7，exit 0。使用實際 /show 選項、候選包 DOM 和 Qt client。經合成傳輸把同一個 text-input 與測試 YAML 交給 [consumer.py](consumer.py) 的 handle_conversation_trigger，沿 process_single_conversation、Agent、Factory 到真本機 /api/chat。HTTP 請求 think=medium，回傳狀態 200。以原 turn ID 將事件帶回 Qt，讀到送出 medium、輸出 91、回報未知，與 History 相同。同一份設定的工作回合送出 low。這條路徑以子程序替代正式 socket 和作用域封裝，未啟動第二個 Launcher。

## 回歸

- Python 最終相關集 224/224 通過，含 K10 15 項，跳過 0，exit 0。覆蓋端點、布林與分級分離、unsupported 和 unknown 不派送、預設設定衝突、麥克風／文字欄位、並行角色、相同 call ID 隔離、工具續接、語音、用量尾包、截斷、中斷、取消及工作查重。
- 較早的擴大集 229 項含 `test_qt_web_w6`，226 通過、1 失敗、2 錯誤、0 跳過，exit 1。`test_graph_includes_actual_widget_observers_and_attributes`、`test_inventory_is_blocked_and_preserves_owners` 找不到 `kuro_launcher/qt_work_companion_view.py`。`test_formal_entry_uses_reviewed_pin_and_retains_explicit_widgets_rollback` 要求已移除的 `self.work_companion = WorkCompanionView(`。核對開工 HEAD 的檔案樹與 qt_app.py 即不存在。未改這些測試，最終相關集不含 W6。
- 前端 `npm run check` exit 0。Node 27/27，跳過 0，exit 0。重建驗證和離屏 DOM exit 0。

## 重跑

從 repo 根目錄使用既有環境與已安裝的兩個本機模型，先核對名稱和 digest，確保 Ollama、nvidia-smi、原 Qt toolchain 可用。命令建立唯一輸出，避免覆蓋存檔。原始 JSON 留在本機。重算時指定本次產出的 matrix 和 modes 檔案。

```powershell
$py = '.\envs\kuro-llm310\python.exe'
$run = 'docs/agent-runs/kuro-reasoning-control-20261214'
$web = 'devtools/original-git-web-host-20261010'
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = '.;Open-LLM-VTuber;Open-LLM-VTuber/src;Open-LLM-VTuber/tests;tests'
$env:QT_QPA_PLATFORM = 'offscreen'
$id = [guid]::NewGuid().ToString('N')
$bundle = "$web/.runtime/k10-$id.json"
& $py -B -X utf8 -m unittest test_agent_profiles test_agent_workspace test_gpt6_responses_routing test_mcp_m0_privacy test_desktop_agents test_multilingual_speech test_chat_speech_settings_qt test_qt_web_transport test_qt_web_w4_w5 test_work_transport test_reasoning_control test_responses_failure_diagnostics test_responses_content_mapping test_qt_web_candidate test_qt_web_disposable test_speech_pipeline_v3 test_work_isolation test_qt_owner_publish test_qt_web_security test_mcp_m0_consumers
npm.cmd --prefix "$web/frontend" run check
node --test tests/qt_web_frontend.test.cjs tests/work_commands.test.cjs
& $py -B "$web/build_owner_bundle.py" --release --verify --output $bundle
& $py -B tests/reasoning_surface.py $bundle
& $py -B tests/reasoning_surface.py $bundle --local
& $py -B "$run/consumer.py" ".tmp/consumer-$id.json"
& $py -B "$run/benchmark.py" qwen3.8:latest low,medium,auto ".tmp/matrix-$id.json" --cancel
& $py -B "$run/benchmark.py" qwen3.5:9b-q4_K_M off,on ".tmp/modes-$id.json" --cases daily,tool,analysis,engineering
& $py -B "$run/summarize.py" --matrix ".tmp/matrix-$id.json" --modes ".tmp/modes-$id.json"
```

[重算腳本](summarize.py) 檢查題集、選值、線上請求欄位、工具終態和取消，再列計數。[Qt 腳本](../../../tests/reasoning_surface.py) 的結果位於 `.tmp/k10-ui-*/Result.json`。新 checkout 若缺本機候選資產，由原 build owner 以 `--release` 建立，仍須符合現有 pin。工作目錄、設定、假角色及測試事件以本 repo 暫存路徑隔離。正式 ToolPolicy、私人記憶與外部服務未參與。
