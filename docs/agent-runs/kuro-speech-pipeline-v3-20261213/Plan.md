# Kuro Speech Pipeline V3｜可靠、自然、可替換模型的語音管線

日期：2026-12-13。使用者已授權開始實作，指定 GPT-6.3 Astra（high）。本計畫定義問題、成果與工程邊界；不是固定演算法或新增 gate。Astra 可自由修正假設、選擇及簡化架構，以實際成果為準。

## 1. 原始需求與完成條件

Kuro 是長期相處的個人 AI Agent 與研究平台。正常需要說話的回合，應可靠、自然地以角色的設定語言及聲線回應；文字內容完整保存、工具真實結果及必要的事實限制不能因口語化而變造。支援一般聊天、長答摘要、詳細朗讀、工具任務、不同角色與可替換模型。模型輸出附加 metadata／結構錯誤不能無理由阻斷核心發聲。真實 TTS／播放故障與刻意靜音可如實降級，不假裝完成。

由正式 Chat → Agent → Speech → TTS → Pet 播放／回執反推修復，不以局部 PASS 或成功生成 WAV 取代完整使用流程。

## 2. 已查證的故障與證據

- 2026-12-13 01:39:47，正式 conversation 日誌 `launcher_logs/llm/2026_12/12/2026-12-12_23-07-13_kuro_01/llm.combined.log`：request `cd5b997876e544dc8bf676dfc0e5bf91`、route=dual_lane、lane_state=missing、repair_requests=1、repair_state=invalid_anchor、state=missing、bridge_requests=0、無 tts_chunks；Qt speech result unavailable。contract v1 是 parser 預設值，不證明模型實際輸出了 v1。原始被拒絕 JSON 未保存，不推測是哪個欄位。
- 同次檢查 Conversation PID 5736，角色 kuro_01，模型 gpt-6-luna，speech locale ja-JP；中央 voice HTTP 200、Kuro preload ready、last_inference=not_run；Pet ready、WS connected、volume 10%，非靜音。這證明該回合在上游未送合成，不能由 health 推定 TTS／聽感全面正常。
- 2026-12-09 `launcher_logs/launcher-qt/2026_12/09/launcher.combined.log` 的 11 筆 qt_speech_result：completed 5、partial 2、unavailable 4（完整率 45.5%，樣本有限）。對應 `launcher_logs/llm/2026_12/09/2026-12-09_14-41-40_kuro_01/llm.combined.log`：四次 unavailable 為 anchor_source_missing（主／repair 同錯）1 筆，missing→technical_payload 3 筆。另兩筆 partial 伴隨 repair technical_payload。本問題在治理文件改版與 12/12 情緒擴充前已存在；不可直接歸因後者。
- Codex 原診斷摘要：thread 01a26b57-a607-7651-ab58-d0f25d8ce8bc；只診斷未修復。Reviewer 已獨立核對上述 11 筆統計及 source／正式 log。

## 3. 目前路徑與待驗證假設

`Open-LLM-VTuber/src/open_llm_vtuber/` 內：

| 元件 | 已觀察問題／可重用能力 |
| --- | --- |
| agent/agents/basic_memory_agent.py | chat 輸出經 route_speech_lanes；render_speech_only(display, instructions) 已有獨立、無 tools、無 memory 的渲染能力 |
| conversations/speech_presentation.py | marker／JSON parser；V2 schema、anchor id、exact source、kind、importance 等附加資料可整段拒絕；主 lane missing 時尚不能判定 marker 真缺或未辨識 |
| conversations/speech_recovery.py | summary/brief 的全段 rewrite 再要求 V2 JSON；一次 invalid_anchor 可回原 missing；已有 passage 純口語路徑；usable 比較全 Display 的重要值集合，可能與摘要目的衝突 |
| conversations/single_conversation.py | 已完成 Display 保存，接 recovery、queue、finalization；檢查 missing lane object、真正空結果、取消及錯誤的分流 |
| conversations/conversation_utils.py、tts_manager.py | queue_generated_speech 接有效口語才合成；現有音序、分段、pronunciation、terminal playback receipt、部分失敗及 display-only 機制可沿用 |
| prompts/utils/speech_lanes_prompt.txt | 主模型被要求同一回答產出完整 Display + 嚴格 V2 JSON＋anchors＋emotion；Prompt 補強未能保證輸出契約 |
| Qt / WebSocket / pet-electron / central voice | 正式 consumer、角色、情緒、動作與播放回執，先確認其實際契約；不要假定其為本次根因 |

架構風險：將可選語意標註／格式遵循與可發聲性耦合；復原仍依賴相同失敗格式；主輸出、語意校驗、合成及播放的成功語意沒有充分獨立。不得把所有語意限制一律刪掉，也不把 JSON schema 本身視為根因結論，須以實際路徑和重播確認。

## 4. 建議方向（可由 Astra 修改、取代）

- 保留完整文字為使用者可讀的正式回答；可讓主模型同輪生成自然口語作為低延遲 fast path，但不強求必須是 dual_lane。比較簡化 footer／原生結構化輸出（若實際 Provider 支援）、獨立純口語 renderer 等方案，選擇符合現有 Provider、模型替換及未來本地角色的架構。不要讓某一模型特有能力成為唯一途徑。
- 語音的核心契約盡量是可朗讀文字。Runtime 已知的 request、turn、角色、locale、policy、voice、segment identity 等由程式組裝；不要要求模型重複編造。情緒／動作／anchors 等可獨立解析、正規化或降級，不讓無關 metadata 單獨使語音消失。
- 主語音缺失／不合格時，優先重用既有 render_speech_only 與 passage 能力，從已完成的文字和真實工具回執產生自然口語；不重新執行工具、改寫 History 或修改記憶。恢復不應只重試同一複雜格式。可對可驗證段落局部修復，保留語境、否定、關鍵數字、單位、對象與狀態，不拆散限制與其依附的主張。
- 將格式檢查、語意一致性及 TTS transport 分開。一般聊天天然口語不需強制 anchors；精確財務／工具結果等仍應保證有被說出的事實正確、重要限制不省略，不因摘要省略無關數值而拒絕。保留具證據的 checks，重新審視舊詞表、全段拒絕、全量數字等硬條件。不要將語音模型自稱完成替代真實工具 receipt。
- 若確實無法生成可信語音，可使用忠實、適合該 locale 的短告知或部分口語；明確標記 fallback／partial，不能把固定提示語或朗讀一串代碼當作完整語音完成。使用者主動關閉語音、取消、無須發言時維持合理靜音，不強制每輪產生聲音。
- 盡量沿用現有 TTS、emotion／motion、WebSocket、queue、Pet playback 及中央 voice Owner；需要架構變更可做，但避免平行 Speech Server／額外模型／provider／cache／硬限制，除非有實際必要。依量測比較首音延遲、額外模型呼叫、token、合成及播放成本，正常路徑不無故增加一次模型請求。

## 5. 語音失敗 Log 與既有工作銜接

前置 Log 工作：Bridge Job `0df9d8e2-ad57-4180-8a8f-c9bd56ff396d`（6.2 Sol high），發出本計畫時仍在執行。它新增私有 speech failure log、原始拒絕內容（必要機密遮蔽）、turn/request、階段／欄位、recovery 終態，不改語音策略。保留此實作及其測試、其他未提交 WIP；若仍未完成，先與原工作協調，避免同時編輯相同檔案，Astra 可先做 source review／測試設計等非衝突工作，確認前置工作退出後整合或接續。不得以等待前置為由無限縮小 V3 的完成目標。可延伸或重構該 Log，但不失去原始錯誤可追溯能力，也不將私人 payload／秘密輸出至一般 console、MCP、WS、History、Memory 或 Git。

以原生程序、實際受管 owner 與正式 consumer 為準，保留已有健康的 TTS 與其他共享服務。這輪授權實作及必要驗證；涉及正式桌寵換版／重啟時，先確認 owner 和是否有正在進行的對話、採用既有 launcher 的正常流程；不得停止中央共用語音服務或破壞資料。若當前授權或工具不支持正式採用，記錄明確未驗，勿冒稱完成。

## 6. 端到端 Acceptance Criteria（不是固定測試數）

- 日常對話正常發聲，包含短句、普通自然聊天、非固定模板、多語輸入及角色設定語言；文字完整、角色與語音保持一致。
- 長答／技術與 MCP 結果可自然摘要，完整 Display 保留，錯誤／拒絕／未知／stale／partial 及重要數字不被扭曲；詳細朗讀保留使用者要求的可朗讀內容與結尾。
- 對原缺失 footer、malformed／invalid_anchor、anchor_source_missing、technical_payload、情緒錯誤與部分段落失敗，用正式入口或等價重播證明不再因無關格式整輪失聲；可用口語需真正被合成、投遞和播放，失敗內容能追溯。
- 正常路徑不重新執行工具、不重複寫 History／Memory、不讀出控制標記、JSON、程式碼或工具 raw payload；現有工具權限、人格、情緒、角色聲線與展示流程不回歸；取消、靜音及真實 TTS 故障狀態不被偽裝成語音成功。
- 模型可替換：至少在正式現用模型可驗時測試；用代表性不同輸出形態／Provider fixture 或已有其他模型做對照，明確區分真實模型與重播。不得新增雲端依賴來阻礙純本地角色。
- 對照歷史 5/11 完整播放的有限樣本，選取可重現的等價題組與原始故障類型。記錄分階段成功率、真實 playback result、首音延遲、模型請求、token、TTS 耗時、錯誤原因與樣本分母；不要把測試集有限成功率說成普遍保證。
- 依新版 AGENTS.md 做最小充分驗證：現有有關測試（例如 test_speech_semantic_alignment.py、test_speech_vnext.py、test_speech_long_inventory.py、persona／TTS／playback tests）按實際修改選擇，區分 baseline 與 regression，不強制全 repo pytest。需要部署／正式實機則分開驗證 source、loaded revision、LLM response、TTS synthesis、Pet playback ACK、使用者實際聽感；有權限與可行性就完成正式路徑，遇真阻擋保留精確原因。
- 交付 root cause、所選架構與理由、實際 diff／測試／runtime 收據、未解問題、backward compatibility／rollback、更新正式契約／Backlog（依影響而定）；不以多寫文件代替功能。保留現有 WIP，不 commit/push 除非另有授權。

## 7. 自由實作原則

以上僅是 Reviewer 建議。Astra 先驗證根因、確認既有架構及模型／工具真實能力，若發現更簡潔可靠的作法，可直接採用、調整 V2 或改用其他設計，無需先回報等待審批。以恢復核心發聲、自然性、真實事實、可靠性及模型無關為最終成功基準，不以照圖實作為成功。遇到既有不合理限制，說明依據並直接修正，而非新增保守 gate。
