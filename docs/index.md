# Kuro 文件入口

Kuro 是長期個人 AI Agent 與持續演進的研究平台。先從 [README](../README.md) 認識現有產品；下列文件依需求查閱，不需要每次開發全部讀完。

| 需求 | 文件 |
| --- | --- |
| 長期目標、複數人格與研究方向 | [ProductVision](product/ProductVision.md)、[OperatingModel](product/OperatingModel.md)、[Roadmap](product/Roadmap.md) |
| 品質、未完成事項 | [QualityBar](product/QualityBar.md)、[ModularImprovementBacklog](product/ModularImprovementBacklog.md) |
| 目前可用入口及操作 | [開始使用](guides/getting-started.md)、[功能導覽](guides/feature-tour.md)、[故障排查](guides/troubleshooting.md) |
| 雙角色、群聊、研究交接與本機角色 | [多角色桌面](guides/DesktopAgents.md)、[驗收與限制](agent-runs/kuro-agent-foundation-autonomy-20261213/Acceptance.md) |
| 開發、正式架構與驗證 | [開發指南](guides/development.md)、[架構索引](architecture/index.md) |
| 正式 owner、資料及記憶 | [OwnershipMap](architecture/OwnershipMap.md)、[DataLineage](architecture/DataLineage.md)、[CorePersistence](architecture/CorePersistence.md)、[PersonalExperience](architecture/PersonalExperience.md) |
| Prompt、persona 及語音 | [Prompts](../Open-LLM-VTuber/prompts/README.md)、[中央語音](central-voice-runtime.md) |
| 研究隔離 | [ResearchBoundary](architecture/ResearchBoundary.md) |
| Calendar 與 Study 整合 | [Calendar 決策](product/GoogleCalendarIntegration.md)、[Study 設定](config/StudyHubOptIn.md) |

## 文件維護

產品文件定義目標；架構與資料文件描述已確認的 source/owner；實際能力以部署及正式讀回為準。歷史任務、失敗與驗收保留於 `docs/agent-runs/`，不再堆疊進現行 Backlog。純文件修改以讀回、引用與 diff 驗證；行為改動依影響選擇測試。本機治理 V2 工作紀錄如有保留，位在 `agent-runs/kuro-governance-v2-20261213/Changes.md`。本次架構調整及驗證請查 [Progress](agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。

公開協作與授權：[CONTRIBUTING](../CONTRIBUTING.md)、[CODE_OF_CONDUCT](../CODE_OF_CONDUCT.md)、[SECURITY](../SECURITY.md)、[第三方聲明](../THIRD_PARTY_NOTICES.md)。
