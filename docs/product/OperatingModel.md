# Operating Model

> 2026-12-13｜目標運作模型。現行實作以 [RuntimeArchitecture](../architecture/RuntimeArchitecture.md) 及原始 owner 為準；不把規劃中的 Multi-Agent／自主研究／人格演化當成已可用。

## 1. 邏輯責任

| 責任 | 目標 |
| --- | --- |
| Agent identity | 每個角色獨立身分、人格、上下文、專屬記憶、工作責任、研究與模型配置；可同時存在、分工與協作。 |
| Shared user context | 使用者經歷、規劃、行程、偏好與工作事實按有效授權共享；保存來源角色、turn、時間、版本及更正。 |
| Agent-owned context | 角色自身經歷、觀點、研究筆記、計畫及工作區按角色分界；分享時保留作者與來源，不混同使用者事實。 |
| Shared infrastructure | MCP、API、模型／TTS／Live2D、排程、資料與事件基礎能力可重用，不為每個角色複製業務 owner。 |
| Interaction | Qt 選取聊天與工作，Live2D 分別呈現每位角色，文字和語音保留發言者。播放、推理和工作進度分開回報。 |

Agent 身分與模型可獨立演進。一般角色使用使用者選定前沿或其他模型；指定純本地角色的推理不得暗中使用雲端 fallback。其他工具或服務的網路／資料範圍由實際設定決定。邏輯責任不強制單／多程序、特定 DB 或框架。

## 2. 記憶與人格

共用事實與角色親身互動分離：一個角色讀到另一角色接收的使用者經歷時，仍知道原來源而不是聲稱自己與使用者聊過。原始 History、形成來源、版本及有效狀態可回查；角色知識、研究內容與使用者真實資訊不互相覆蓋。

保存由使用者掌控的原始人格設定；目標是讓各角色在自己人格範圍自主更新興趣、觀點、表達、互動及設定，留版本、理由及回復能力。不得藉人格或工具輸出改變工程、系統政策、權限、其他角色或共享正式事實。Persona 演化的具體資料結構、節奏與評估是研究課題；本文件不強制四層模型。

長期記憶形成遵循來源、類型、scope、有效授權及生命週期。已授權的形成可自動進行，不將工具輸出、模型推測、一次性市場資料無條件變成使用者事實。保留可檢視、更正、停用、刪除與召回控制；現況見 [PersonalExperience](../architecture/PersonalExperience.md) 及 [DataLineage](../architecture/DataLineage.md)。

## 3. 任務、工具與自主活動

Agent 可接受使用者任務，也可自行規劃研究、追蹤資訊、整理未完成事項、選擇工作區及與其他 Agent 協作。長期工作需能保存身分、狀態、來源、進度與結果；跨日或中斷以原工作續接，不以單次 request 成功冒充完成。

- 已授權的一般讀取、搜尋、資料整理及專屬工作區操作，以完成目標為優先，讓 Agent 自行選擇工具、合理分批及續讀。
- 使用 MCP／API 的實際能力和契約；domain owner 保留正式資料、分析、寫入及回執責任。Core／UI／persona 不複製 domain truth。
- 依有效使用者授權區分觀察、通知、逐次確認及 scoped automation。現有 `observe`、`notify`、`confirm`、`scoped_auto` 等語意以實際 policy 為準，不能從目標文件推論全部已支援。
- 對外發送／發布、交易、付款、不可逆操作及憑證／權限等須符合對應有效授權與 Owner 契約；未授權不執行，未知結果查原操作回執。沒有明確授權時不以 prompt 或替代工具繞過。
- 資源、頻率、並行及時限依使用者配置、供應商契約和實測容量；不以任意硬上限降低任務完成率。

自主研究可定期或由事件觸發，題目可為使用者需要或角色自身興趣；允許無結果、等待、無通知。工作區、研究資料、成本及外部行動的實際授權由使用者設定，不把願景當成全域放行。

## 4. 互動與主動性

主動交談以價值、情境和打擾成本判斷，而不是每日固定訊息量。可以像研究生、同事或朋友分享觀察、研究、進度及建議；沒有值得說的事情就保持安靜。長內容先概述並可展開，不強迫以語音播完整報告。

使用者可理解是哪個 Agent 在發言、資料從哪裡來、誰正在處理工作及進度。角色聲音、情緒、動作與文字一致；語音、Live2D 或部分服務失效時保留可用的文字、核心工作與真實狀態。

## 5. 正式資料與恢復

Calendar、OMI、學習、Mail、Memory Core 等保有既有 owner，依來源時效、權限及證據使用。Kuro 自有工作資料有明確 writer；source-owned projection 不成為第二份正式資料。已選定共享個人經歷由中央 Memory Core 依 grant 管理；角色歷史與本地記憶沿原 repository 管理。完整寫入、恢復與去重依 [CorePersistence](../architecture/CorePersistence.md) 等實際契約。

Source、部署、讀回與使用者可見成效分開驗證。外部資料缺失、stale、partial、拒絕或結果未知要保留，不把空集合或模型推論當正式狀態。

## 6. 演進方法

沿現有可用系統持續改進，不為了未來 Multi-Agent 願景立即重寫全部程式。依實際需要選擇最小有效架構變更；研究若會影響正式 state 或共用服務，按 [ResearchBoundary](../architecture/ResearchBoundary.md) 隔離。實測決定 adoption、資料遷移、回復與資源策略。持續評估使用效益、記憶品質、主動性、模型與人格延續性。

參考 [ProductVision](ProductVision.md)、[QualityBar](QualityBar.md)、[Roadmap](Roadmap.md) 與 [Backlog](ModularImprovementBacklog.md)。
