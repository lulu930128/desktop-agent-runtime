# K10 施工紀錄

2026-12-15，Asia/Taipei。沿用[原計畫](Plan.md)和[研究邊界](../../architecture/ResearchBoundary.md)。計畫末段為開工前快照。本次進度以本頁與[驗收紀錄](Acceptance.md)為準。

## 最新進度

2026-12-15 已套用正式桌面，詳見[驗收與限制](Acceptance.md)。R1–R4 已取得正式單回合、雙角色群聊、討論工作及真實 OpenAI 同模型多級對照。正式角色偏好維持原設定，寫入僅隔離驗證。R5、R6 仍限下表所列範圍。

K10 以 `13e20ac` 為基準，40 檔含正式畫面對比修正、簽章 pin 與測量腳本。後續 [K09](../kuro-central-voice-controls-20261215/Progress.md) 沿用相同 UI 與建置入口，更新了共同的簽章 pin。

## 首輪開發快照（正式採用前）

| 階段 | 已有證據 | 未驗範圍 |
| --- | --- | --- |
| R1 | Factory 與 adapter 查詢、endpoint 限制、預設與明確選項、拒絕未知或不支援的覆寫。Ollama 本機實測，OpenAI 官方契約和模擬串流 | 正式帳號、各別快照模型與其他供應商 |
| R2 | 已簽章 Qt 候選、角色預設與單回合控制、工作各角色設定、同一 Runtime。隔離 Qt DOM 經合成傳輸連至真本機模型並讀回，工作以暫存 Journal 驗證 | 正式桌面完整操作、真麥克風、跨角色群聊實機和未來 Web |
| R3 | 單次請求、對話與工作終態、History、WS、Journal、Qt 顯示。隔離取消、截斷、並行與工具續接 | 雲端實際用量、帳單、正式 UI 讀回和真 MCP 副作用 |
| R4 | 既有 Ollama 的 Qwen3.8 同模型 low／medium 固定八題對照，保留 HTTP 投影與逐題收據 | xhigh、私人記憶、使用者評價及不同題集 |
| R5 | 依 R4 製作可選 Auto，與固定強度同題比較，工具回合沿用決策 | 未證明泛化或優勢，未比較額外模型路由或升級，未開放給雲端角色 |
| R6 | Qwen3.5 開關實驗和 Qwen3.8 分級實驗，含吞吐、整卡顯存、品質、截斷與中止 | 引擎未提供已驗的思考專用預算，未做 Budget Forcing、llama.cpp 或 vLLM 擴充 |

## 執行契約

- `agent/stateless_llm/reasoning.py` 將模型與實際端點一併判斷。`supported`、`unsupported`、`unknown` 分列，`default` 為舊應用程式預設，`provider_default` 為供應商宣告，空值不推定。OpenAI 以已查證家族與日期快照映射 Responses `reasoning.effort` 或 Chat `reasoning_effort`。官方端點的 Luna、Terra 保留 none，Astra 6、Sol 保留 low。自訂代理不因同名就取得官方能力。其他 adapter 保留無覆寫的舊呼叫，未接入者無法宣稱實際用量。
- 本機端點沿 Factory 的 `local_only`、loopback catalog 與 digest 驗證。`/api/show` 宣告的列舉或布林分開處理。明確選值走 `/api/chat` 的 `think`，保留舊預設路由。無模型替換或外送。驗證失敗拒絕該次要求。
- Runtime 的 `set-model-and-conf.reasoning` 提供能力。Qt `getProfile.reasoning` 加入偏好與版本，`updateReasoning` 帶 `model / level / expectedRevision`，寫回 Launcher 同一 YAML 的 `reasoning_defaults`，鍵為角色／模型，空選項清除。`text-input` 和 `mic-audio-end` 的 `reasoning_effort` 是選填字串。群聊、討論、研究工作在 `create` 帶同名的 actor 到選項映射，經既有命令檢查及原 operation 收據，僅綁該工作。舊策略 `thinking_power` 與 speech-only rendering 獨立。
- 順序為本回合明選、角色與模型偏好、既有應用程式預設、供應商預設。`ReasoningTurn` 持有請求及暫存的加密續接資料，按工具 call ID 批次匹配，結束清除。舊 `last_usage` 以 ContextVar 隔離。收據只投影使用量和狀態，不保存推理文字、加密續接內容、私人輸入或工具輸出。
- `model-usage`、History `model_usage` 和工作 step `reasoning` 區分整回合及 `requests[]`。`requested` 可能空缺，`source` 提供來源，`mapped` 是轉換結果，`sent` 在取得傳輸回應後填入，缺值不能證明沒有送出。`effective` 僅採回報，無法獨立證明內部運算量。`tool_requested` 仍需工具與後續模型回合。傳輸或執行不確定先查原操作，不自動重送。
- 成本採 2026-12-15 可辨識的 OpenAI Standard 文字單價，每百萬 token 依未快取輸入、快取輸入、輸出分列，推理量已含於輸出。缺欄、無單價或輸入超過 272000 時不估算。此估計不涵蓋外部工具、其他服務等級或實際帳單。本機缺價和 reasoning/cached 拆分均為 null。

能力依據見 [OpenAI reasoning](https://developers.openai.com/api/docs/guides/reasoning)、[Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)、[Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)、[Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol)、[Astra](https://developers.openai.com/api/docs/models/gpt-6-astra)、[6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)、[Ollama thinking](https://docs.ollama.com/capabilities/thinking) 與 [Ollama tools](https://docs.ollama.com/capabilities/tool-calling)。本機級別以當前 daemon 回應為準。

## 回退

只取消推理偏好時可選「原設定」，單回合選項會在送出後清空。回退程式前核對後續變更及相依的聲線控制，保留既有 History、Journal 與設定，透過原 Launcher 採用與來源相符的已簽章版本。
