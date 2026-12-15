# Kuro 跨模型推理控制與自適應運算計畫（K10）

> 2026-12-14 開工前規劃。2026-12-15 的進展與限制見[施工紀錄](Progress.md)和[正式驗收](Acceptance.md)。
> 上層方向：[Roadmap](../../product/Roadmap.md) · [Backlog K10](../../product/ModularImprovementBacklog.md#k10-工具模型效能) · [OperatingModel](../../product/OperatingModel.md)。

## 1. 原始目標與完成條件

讓 Kuro／Yuki 及其他角色能在單次對話或工作回合選擇模型實際支援的原生推理強度，逐步提供可觀測、可評估、可自適應的推理資源分配。現有 Qt 與未來 LuluLab Web 使用同一 Runtime 契約；MCP／工具的實際執行仍由本機 Agent 與原 domain owner 負責。不得將單純 Prompt 要求「深入思考」視為已實現模型原生 Effort，亦不以增加任意固定的反思輪數代替推理能力。

預期人類操作體驗為 Auto／Low／Medium／High／XHigh／Max 等選擇；實際可選等級由 Provider／模型能力決定，不能承諾每個模型都支援全部等級。無原生分級的模型應顯示真實能力（例如 Thinking On／Off 或無支援），Agent 額外研究與驗證模式另外命名，不能假裝是模型原生 Effort。

## 2. 已知 Source 證據（2026-12-14）

已唯讀檢查 `Open-LLM-VTuber/src/open_llm_vtuber/agent/stateless_llm/openai_compatible_llm.py`：

- 約 L124–129：Responses API 路由判斷採固定模型集合（gpt-6-astra、gpt-6.1-sol、gpt-6.1-terra、gpt-6-luna，且有 endpoint 條件）；`_responses_reasoning_effort` 對前兩者指定 low，其餘指定 none。不能據此推定其他模型無能力；新模型可能走 Chat Completions，實際相容性待驗。
- 約 L231–236：Responses request 帶有 `reasoning.effort`，並使用 streaming。已有原生參數入口，不必從零發明推理引擎。
- 約 L270–280：記錄 input/output/cached tokens，但未見獨立 reasoning token 統計。實際 Provider 是否回傳此欄位仍待測。
- 約 L396–407：Chat Completions request 使用 model、messages、temperature、tools 及 stream；此段未傳送推理強度。
- 本輪搜尋未發現跨 Provider 的每回合推理強度設定、Auto 推理策略或統一 reasoning-token 收據。這是搜尋範圍內的 Source 觀測，不是完整 Runtime 驗收。
- 現有 Provider／Model Factory、角色配置、工具迴圈、對話 streaming、工作與 History、UI 狀態是優先重用的 owner；開工時從正式呼叫路徑重新定位其現況，保留其他正在進行的 WIP。

## 3. 技術研究基礎

區分三層能力：① Agent 任務調度；② 模型原生 Effort（可能由後訓練及模型專屬訊息格式實現）；③ inference engine 的生成／思考 Token 預算。Effort 不是固定 Token 數，也不保證特定延遲或正確率。總 output token 上限與 reasoning-only budget 不可混稱。

以下為本次討論中已整理的研究入口，開工時依當時的官方文件、安裝版本及實際 model/provider 契約核對參數與支援級別，不把此表當成正式 Runtime 已支援的證明。

| 來源 | 研究重點 |
| --- | --- |
| [OpenAI Reasoning guide](https://platform.openai.com/docs/guides/reasoning) | Responses reasoning.effort、reasoning usage、incomplete 與輸出限制；實際模型支援 |
| [Claude adaptive thinking](https://docs.anthropic.com/en/docs/build-with-claude/adaptive-thinking) | Adaptive Thinking 與 output_config.effort；舊版／新版契約區別 |
| [Gemini thinking](https://ai.google.dev/gemini-api/docs/thinking) | thinking_level、thinking_budget 及版本差異 |
| [gpt-oss](https://github.com/openai/gpt-oss)、[Model Card](https://deploymentsafety.openai.com/gpt-oss/post-training-for-reasoning-and-tool-use)、[Harmony](https://github.com/openai/harmony) | Variable Effort Reasoning Training、模型訊息格式；原生 low/medium/high 的概念 |
| [llama.cpp reasoning-budget.cpp](https://github.com/ggml-org/llama.cpp/blob/master/common/reasoning-budget.cpp) | 推理區段 token 計數、Sampler、停止與切換到回答的狀態機 |
| [vLLM Reasoning Outputs](https://docs.vllm.ai/en/latest/features/reasoning_outputs/) | reasoning parser、思考預算與模型適配 |
| [Qwen3](https://github.com/QwenLM/Qwen3)、[Ollama Thinking](https://github.com/ollama/ollama/blob/main/docs/capabilities/thinking.mdx) | thinking mode、模型模板、能力探索與本機推理參數 |
| [s1: Simple test-time scaling](https://arxiv.org/abs/2501.19393)、[實作](https://github.com/simplescaling/s1) | Budget Forcing、test-time compute scaling；品質與過度推理的取捨 |

## 4. 待實作工作包

| 階段 | 工作內容 | 交付與驗收重點 |
| --- | --- | --- |
| R1 能力與原生契約 | 在現有 Model Provider／Factory 中建立可查詢的模型能力、API 路由與 Effort 映射；依 Provider 契約、已知模型 metadata／能力探索及測試建立證據。移除以少數模型名稱決定全套推理行為的脆弱假設。 | 核對已支援的原生設定、預設值、Unsupported 與 Unknown；既有模型不因能力清單擴充而回歸。無靜默降級或更換模型。 |
| R2 每回合手動控制 | Qt 提供模型實際支援的推理強度選擇，使用者可設定角色預設並逐回合覆寫；既有 API、群聊、工作與未來 Web 共用參數及狀態。 | 所選模型與 Effort 正確傳至 Provider；並行角色、回合和工具迴圈不互相覆蓋；舊設定相容；本機角色無暗中雲端 fallback。 |
| R3 執行收據與效能觀測 | 沿現有 usage／turn receipt 擴充 requested、mapped/sent、provider-reported effective（若有）、input/cached/output/reasoning tokens、首字延遲、總耗時、完成／取消／截斷／工具執行、成本估計依據。 | 缺失欄位標 Unknown，不以零或請求值代替；不保存隱藏原始推理內容、不新增敏感 prompt/tool result 日誌；檢查各 UI 與正式讀回。 |
| R4 代表性品質評估 | 固定模型與題目，分別測原生 Effort；涵蓋日常、繁中／日文、知識問答、記憶與工具選擇、多步分析及工程判斷；用客觀答案、證據覆蓋、任務完成率及使用者評價。 | 保留重跑條件、版本、實際 token、延遲、成本、失敗與過度思考案例；不以單題或更長輸出宣稱較佳。 |
| R5 Auto 調度 | 依任務、上下文、工具需求、不確定性與 R4 證據選擇 Effort；必要時使用可觀測的再次驗證或提升強度。比較同一模型自適應 Effort 與外層路由／升級策略。 | 對照固定 Effort baseline，量測品質、完成率、成本及延遲；使用者可覆寫；跨工具步驟避免重複具副作用的操作，未知寫入先讀原收據。 |
| R6 本機推理研究 | 依本機實際 Ollama／llama.cpp／vLLM、模型模板與能力，研究原生等級、thinking budget、Budget Forcing 與 overthinking。優先用現有可用的推理引擎能力，必要時才考慮引擎擴充。 | 與正式 Runtime 隔離的可重跑實驗；量測 VRAM、吞吐、品質、延遲與中止／完成語意；強制結束思考不應使可見回答缺失或破壞工具契約。實驗通過不代表已正式採用。 |

R1–R4 為首批正式開發，R5 依量測演進；R6 是後續研究包，可獨立進行。本次沒有硬性要求所有 Provider 同時上線，未接入的 Provider／引擎不列為已完成。優先以既有正式模型和已安裝的本機模型作代表性驗收，再按實際需求擴展。

## 5. 工程邊界與驗收

- 保留原有 Provider、角色、History、MCP Host、工具政策與領域 owner；不建立平行 Agent／JobStore／工具執行鏈。UI 僅傳遞每回合偏好、顯示真實狀態。
- 模型原生推理與 Agent 的多輪研究分開；使用者明確手選優先，Auto 不是強迫每回合多呼叫分類模型。是否額外分類、重試、限制 budget、並行或路由，依實際契約與量測決定；不預設未有依據的硬上限。
- 原生 Effort 若未支援，明示不支援或 Unknown；若提供等效外層策略須明示差異及取捨。不可將 API 200 或 UI 選單當成實際套用證據。
- 保留每次請求與整體任務完成的區分。長推理／工具工作由既有 Runtime 延續，頁面斷線或切換不應重新派發任務。
- 遵守 [ResearchBoundary](../../architecture/ResearchBoundary.md)、[QualityBar](../../product/QualityBar.md)。隔離測試先行；正式採用時核對 Source、測試、部署、實載版本、實際 Provider 回覆與正式 UI／Consumer。
- 最終驗收：至少以實際支援多級 Effort 的既有 Provider 做真實同模型對照，證明每回合設定確實送達、收據正確、工具與正常回答完整；可用本機模型驗證其真正支援的控制方式；同時驗證不支援參數、串流中止、跨角色／回合、工具續接與既有對話相容性。沒有實際觀測的模型能力不得列為已驗。
- 回滾：保留原設定相容及舊有預設行為，依既有 release/Runtime owner 回退；不得為新增推理欄位破壞既有 History／資料。若涉及 migration，使用原資料庫的備份與驗證流程。

## 6. 開工前狀態

- Current State：Planned / Deferred；Source 缺口已定向觀察，外部技術參考已整理。
- Completed：規劃文件及 K10 Backlog 入口（以實際文件讀回為準）。
- Pending：R1–R6；開工時先確認最新 Source、正式模型能力、現有工作與額度。
- Unverified：所有新功能、真 Provider 多級推理、Auto 品質／成本、本機引擎支援與正式採用。
