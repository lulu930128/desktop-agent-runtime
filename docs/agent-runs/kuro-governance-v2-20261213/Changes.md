# Kuro Governance V2｜2026-12-13

## 使用者確認的方向

Kuro 為長期個人 AI Agent 與持續演進的研究平台。未來複數獨立 Agent 可同時存在，擁有各自人格、專屬記憶、工作分工、研究興趣及工作區；共享使用者的正式個人資訊，保留來源角色及原始經歷歸屬。允許自主研究與自然主動交流，不要求固定通知；角色可在自身人格範圍自行演進，保存原始設定及版本，不自行改工程或權限。模型可替換，另規劃使用者主導的純本地推理角色。實作與研究方式不預先固定。

## 文件改版

以 [ProductVision](../../product/ProductVision.md) 為願景唯一入口，[OperatingModel](../../product/OperatingModel.md) 描述長期目標責任；[QualityBar](../../product/QualityBar.md) 依影響驗收，[Roadmap](../../product/Roadmap.md) 以 K01–K11 及研究主軸管理方向，[Backlog](../../product/ModularImprovementBacklog.md) 僅保留現行問題、成熟度與證據。現況架構、Owner、資料流、Runtime services 及索引同步 schema v5、35/35 legacy 刪除、Calendar、CLI、persona、K09 與 foundation 的分層驗收紀錄。README、文件入口、四份 guides 及 prompts README 同步產品定位、按需驗證及 prompt／policy 責任。

原始檔逐份備份於本機 `local_state/governance-v2-doc-backup-20261213/`，包含改版前 dirty 版本、完整 Backlog 原文，修改前驗證 raw-byte SHA-256 與原檔一致。既有 agent-runs、詳細 migration／Memory Core／Calendar／研究隔離契約與其他 WIP 保留。使用 Project Workspace 的精準 hash patch；未啟動 Codex Job。

## 尚未套用與範圍

根目錄 `AGENTS.md` 的 patch operation `ca52c741-b710-4dc3-b808-261213001002` 被 Workspace 拒絕，`PATH_DENIED`；讀回仍為舊版 SHA-256 `cd204e088e6f12657db785b67d91662be6768b4fbc5aae1f8ac7ab25da2fac3c`。有效根 AGENTS 仍有舊定位與確認規則；不得宣稱整體治理已完全收斂。以下提案僅供後續有權限的正常修改使用，不是已啟用指令，不改全域／Workspace AGENTS 或其他 repo。實際 runtime-loaded prompt、persona、model config、policy、scheduler、程式、資料庫、角色資產及工具權限均未變更；未啟停服務、執行測試套件、commit 或 push。未完成全量 scoped AGENTS、Skills、hooks、模型設定及真實 prompt 行為鏈的逐條審查，需另依實際權限與能力處理；不將本次文件更新等同模型行為改進。

## 根 AGENTS.md 建議替換稿（未套用）

```markdown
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
```

## 本輪驗證結果

- 17 份既有 Markdown 已改寫，新增本紀錄一份；根 AGENTS.md 仍為舊版（PATH_DENIED）。18 份改版文件完整 UTF-8 讀回、SHA-256 與寫入回執一致，無替代字元或行尾空白。
- 依 Markdown 相對連結／圖片引用檢查 166 處、48 個唯一目標，全部存在。未發現錨點引用；不含 fenced code 中的未套用提案。
- Workspace Git diff 逐群組讀回 18 份文件，無截斷、無新增行尾空白與衝突標記。這是唯讀 diff 檢查，不是實際執行 git diff --check 命令。
- main HEAD 83923e89bae14bd21a59f14b3d4d36b965fe24ed 未改變，工作樹仍有原有未提交項目。未 commit/push、未變更或重啟 runtime；未執行全量測試。治理文件改版局部完成，根工程指令與有效行為規範仍待各自正式處理。
