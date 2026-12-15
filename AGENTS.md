# Kuro 工程指引

繼承全域與 C:\project\AGENTS.md。預設繁體中文回報。Kuro 的已確認方向見 [ProductVision](docs/product/ProductVision.md)：長期個人 AI Agent、複數獨立人格、自主研究與持續演進的研究平台，不限於工作管理。

- 依使用者當次目標完成已授權工作；先找既有 owner、能力與正式 consumer，避免平行實作。限制、額外確認及測試成本須有權限、契約或實際證據。
- 一般讀取、研究、診斷及已授權修改直接完成；權限、機密、付費、破壞性操作、外部副作用、commit/push 依上層與有效授權。已有 scoped 授權不重複逐次確認；未知結果查原操作回執，不繞過拒絕。
- 角色可在未來專責授權內自主演化自身人格與研究，不修改工程、權限或共享正式事實；不以 persona 修補業務、policy 或 runtime 缺陷。
- 保留現有 WIP、私有資料及回退能力。產品目標、source、實載 runtime 與正式驗收分開，不能以歷史測試、health 或 build 代替完成。
- 現行 Qt 管主 UI／lifecycle，Conversation Runtime 管對話／工具／記憶，Core 管 Schedule／Today，Electron 為 Pet presentation；外部 domain 及 Central Voice 維持自身 owner。退役路徑不作隱性 fallback。未來 Multi-Agent 架構依實證演進。

## 依任務查閱

| 範圍 | 參考 |
| --- | --- |
| 產品與研究方向 | docs/product/ProductVision.md、OperatingModel.md、Roadmap.md |
| 正式架構、工具與 owner | docs/architecture/index.md、OwnershipMap.md |
| DB、migration、備份與恢復 | docs/architecture/CorePersistence.md |
| 經歷、記憶、資料流 | docs/architecture/PersonalExperience.md、DataLineage.md |
| Prompt、persona、模型及語音 | Open-LLM-VTuber/prompts/README.md、docs/central-voice-runtime.md |
| 可能影響正式 state 的實驗 | docs/architecture/ResearchBoundary.md |
| 驗收與缺口 | docs/product/QualityBar.md、ModularImprovementBacklog.md、docs/guides/development.md |

只改 Markdown：UTF-8、相關連結與 diff；不啟動 GUI、LLM、TTS 或全套測試。行為改動依受影響正式路徑採最小充分驗證。一次性計畫及歷史證據留 docs/agent-runs/。secrets、生成設定、私人 history/memory、logs、模型、私人聲音與本機 state 不入 Git。Skills/subagents 按需使用。
