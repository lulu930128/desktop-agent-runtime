# Kuro 責任地圖

現行 source 的責任分工。實載狀態依 Launcher 的 boot、revision、adoption 及實際受影響路徑判斷，詳見[本輪驗收](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。

| 能力 | Canonical owner／source | Consumer 與邊界 |
| --- | --- | --- |
| 啟動、second launch | launcher_qt.py | visible Qt、QtActivate event；無 WorkPanel activation |
| Tray、close、quit、restart | qt_app.py | Qt；無 Electron tray |
| Service lifecycle | qt_controller.py、CoreRuntime、MailPollerRuntime | 既有 owned child handles；不操作共享中央 Voice |
| 角色設定 | Launcher agent_profiles.py、角色 YAML 及 desktop_agents.yaml | 按 UID 組合各自的 model、voice、persona 及工具選擇，別名不授權 |
| Chat、attachments、history UI | Qt、qt_chat_client.py、AgentViews | qt-primary 多路傳輸，切換焦點保留各角色輸入與未讀 |
| 角色執行 | Conversation 的 DesktopSessions、ServiceContext | 每位角色獨立會話、身分檢查與中斷，文字不依賴 Pet |
| 研究、群聊、交接與成長 | Conversation 的 agent_workspace | Qt 研究室透過具身分的命令和回執操作，成果以作者、來源、版本回查 |
| Conversation、tools、policy | Open-LLM-VTuber runtime／tool executor | Qt 依連線和角色查可用工具，政策另由共用設定管理。tool result 和 persona 均不給權限 |
| 角色歷史／本地角色與共享記憶 | History／CharacterMemoryRepository | 依角色、專案與來源身分讀寫；索引可重建 |
| 已選定共享個人經歷 | 外部 Memory Core | Host 依 grant、來源 turn、版本及收據；本地不再重複寫入中央已持有來源 |
| Core API host | core_app.py、api_server.py | Launcher/Qt；token 不給 Pet |
| Schedule state、quiet、lease、retry | schedule_* | Core SQLite schema 5；版本與 migration 見 [CorePersistence](CorePersistence.md) |
| 跨端同步行程 | Google Calendar；Core Calendar adapter／operation writer | Google 事件 truth；本地完成／略過與本機專用行程仍由 Core 管理 |
| Notification display | qt_notifications.py | claim → authorize → Qt showMessage → ack；unknown 不重播 |
| Work、Attention、Today | Core work_*、today_*、attention_* | /v1/today → Qt Today；無 Electron classifier |
| 公開來源研究、文件與媒體解析 | web_research、document_parser、media_parser | Web 驗證 URL 及下載來源。角色直接解析限各 parser 的 inbox。見[本機採用與回退](../guides/split-mcp-services.md)。 |
| Calendar MCP | calendar_service | 只接受 Launcher 配對的 Core instance。讀寫、確認與 operationId 仍由既有 Runtime／Core 路徑處理。 |
| Mail provider、rules、preferences | mail_service/mail_tools_server.py | MCP、單封信 reader 共用既有私有根目錄與政策。 |
| Mail background polling | mail_poller_runtime.py → mail_service/mail_poller.py | Launcher 管理單一背景子程序，以原私有鎖、PID 與 boot stamp 核對。 |
| Mail status/work handoff | mail_status_handoff.py、mail_work_handoff.py | bounded atomic writers；Core bounded readers |
| Study truth／projection | external producer／Core adapters | Core GET 不 refresh，不複製 progress algorithm |
| Live2D、motion、expression、audio、geometry | pet-electron | 每個視覺角色一個 BrowserWindow，使用同一 pet-local :23567 |
| Media capture | Pet capture → Qt submit | Pet 無 conversation trigger；history binding、防 replay |
| 模型 descriptor | Launcher presentation_state → set-presentation | local-model path allowlist；無 :23568 poll |
| Market truth | OMI | Kuro 保留來源限制，不自行重判市場 |
| Central Voice | 外部 runtime | Kuro 只用既有 consumer，不 stop/restart |

## 已移除與未完成

WorkPanel/Reader/Briefing renderer/HTML/preload/IPC/control routes、Qt dead methods、Launcher Control server、Electron business startup 均沒有可達 production consumer。完整 imports/require/routes/HTML/preload/IPC/config/tests/fallback/bridges inventory 見 [G7Checkpoint](../agent-runs/qt-ui-convergence-20261007/G7Checkpoint.md)。

10/10 [G7 最終複查](../agent-runs/qt-ui-convergence-20261007/G7PostDeleteAcceptance-20261010.md) 已確認 35/35 實體刪除。早期 10 個 access denied 為歷史。Core Today、Mail/Study bounded contracts、Schedule fencing、Qt history/memory 路徑維持；12 月 Calendar、CLI、persona 與 K09 的新增能力以各自 owner 和驗收證據判定。

Rollback 必須恢復同一組 source/consumer，不能同時啟用雙 owner。使用本機 ignored source archive 保留被刪除檔案的既有 WIP；歷史 Git HEAD 本身不足以還原本輪起點。
