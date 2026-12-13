# 功能導覽

Kuro 是長期個人 AI Agent 與研究平台，目前將生活／研究／工作資訊與角色互動整合在桌面。以下為現有入口，來源內容仍取決於本機設定、權限與服務可用性。

| 需求 | 入口 | 限制 |
| --- | --- | --- |
| 開始或回到主畫面 | Qt 主 UI | VBS 啟動；關閉視窗通常只隱藏到 tray。 |
| 對話、歷史、附件 | Qt Chat／History | 長內容保留文字，語音是另一條處理流程。 |
| 掃描當日摘要 | Qt Today／Schedule | Connected 不代表 current，缺漏與 stale 要一起看。 |
| 與不同角色交談 | Qt 角色列 | 選 Kuro 或 Yuki，保留各自草稿、回覆和語音狀態。 |
| 共同討論與長期研究 | [研究室](DesktopAgents.md) | 開始群聊、委派查詢、閱讀引用、交接或追蹤、管理角色及成長版本。 |
| 常駐短互動 | Live2D 桌寵 | 表情、動作與音訊呈現，不是市場分析或工作資料庫。 |
| 管理記憶 | Qt Memory | 長期記憶與 snapshot／工具結果分開，按有效授權與來源範圍形成及更正。 |
| 查看市場結果 | OMI 工具 | OMI 擁有資料與判斷；Kuro 保留 stale、partial、missing。 |
| 排查啟動 | Qt 控制台 | 主 UI 與 lifecycle 診斷入口。 |

## 既有實際畫面

![工作面板設定頁](../assets/readme/kuro-v1-work-panel-settings.jpg)

![Live2D 桌寵](../assets/readme/kuro-v1-desktop-pet.jpg)

以上為舊 Electron UI／Pet 的 2026-08-24 runtime 歷史截圖，使用設定頁與角色裁圖避開私人內容，不是本次重新驗證的 1.1.0 畫面。

## 現況與目標

Core `/v1/today` 統一提供當日來源投影。Google Calendar 已有正式讀取證據。研究室另有持久工作與跨日驗收。正式跨端寫入、各來源時效和長期成果品質分別在[改善清單](../product/ModularImprovementBacklog.md)及[路線圖](../product/Roadmap.md)追蹤。

工具確認、scoped automation 與實際可執行性由有效 policy／owner 決定；Calendar、Workspace 等局部確認證據不等於通用確認已完整驗收。中央語音仍有人工聽感待驗收，見[語音文件](../central-voice-runtime.md)。

返回[文件入口](../index.md)。
