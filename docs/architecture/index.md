# 架構文件索引

本頁導航現行架構、正式契約及證據；不是即時 health、完整工具 inventory 或產品願景。

- [現況架構](RuntimeArchitecture.md) 說明 Qt、Core、Conversation、Pet 及啟動路徑。
- [多角色桌面](../guides/DesktopAgents.md) 說明個別交談、研究、交接、成長及本機角色設定。
- [責任地圖](OwnershipMap.md)：能力 owner、truth、consumer、外部資料邊界。
- [資料流](DataLineage.md)：對話、工具、Schedule、Core Today、記憶與語音。
- [Runtime services](RuntimeServices.md)：process identity、port、啟停及 shared-service 邊界。
- [Core persistence](CorePersistence.md)：現行單庫 schema v5、migration owner、交易、備份／還原。
- [個人經歷與角色交接](PersonalExperience.md)：Memory Core grant、來源 turn、中央收據及本地記憶分工。
- [研究邊界](ResearchBoundary.md)：可能影響正式 state 的研究 worktree／DB／IPC 隔離及安全實驗證據。
- [中央語音](../central-voice-runtime.md)：共用 ownership、mapping 及語音驗收。
- [產品願景](../product/ProductVision.md)、[目標運作模型](../product/OperatingModel.md)、[Roadmap](../product/Roadmap.md)、[QualityBar](../product/QualityBar.md)：目標而非已實作聲明。

Qt 擁有主視窗、tray 及通知。Conversation Runtime 同時運行多個角色、保存協作進度，Electron 按角色呈現 Live2D，Core 管 Schedule 和 Today。跨角色個人經歷限 Memory Core 有效 grant。角色、語音、研究、第三個本機模型和長期記憶的測試環境及限制見[本輪驗收](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。

10/10 [G7 最終複查](../agent-runs/qt-ui-convergence-20261007/G7PostDeleteAcceptance-20261010.md) 已驗 35/35 legacy 檔案刪除。12 月 Calendar、CLI、persona、K09 與 [12/12 foundation](../agent-runs/kuro-foundation-20261212/Progress.md) 保留各自的驗收範圍。改善方向見 [Backlog](../product/ModularImprovementBacklog.md)。

依任務讀取相關文件及 source、config、schema、policy；正式採用仍需核對實載身分及受影響 consumer。歷史計畫及測試留於 `docs/agent-runs/`，不取代現行契約。返回 [文件入口](../index.md)。
