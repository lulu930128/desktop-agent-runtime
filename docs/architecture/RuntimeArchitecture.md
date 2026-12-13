# Kuro 現況架構

Qt、Core、Conversation 和 Pet 分別擁有桌面、排程、角色執行和呈現。Kuro 和 Yuki 的同屏、對話、工作、群聊證據及環境差異見[本輪驗收](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。設定指南見[使用多角色桌面](../guides/DesktopAgents.md)。

## 唯一責任鏈

```mermaid
flowchart LR
    Qt["Qt 主 UI／Launcher lifecycle"] --> Runtime["Conversation Runtime<br/>qt-primary 與各角色通道"]
    Runtime --> Actors["每位角色的 ServiceContext<br/>model／tools／memory／policy"]
    Runtime --> Workspace["agent_workspace<br/>工作、群聊、具名成果與版本"]
    Actors <-->|grant、來源與收據| Memory["Memory Core"]
    Qt --> Core["Core<br/>Schedule／Work／Attention／Today"]
    Qt -->|pet-local control :23567| Pet["Electron Pet<br/>Live2D／input capture／audio"]
    Runtime -->|presentation WS| Pet
    Pet -->|correlated playback ack| Runtime
    Pet -->|explicit capture result| Qt
    Poller["Launcher Mail poller"] --> Handoff["bounded Mail handoffs"]
    Handoff --> Core
    Study["外部 Study snapshot"] --> Core
```

- Qt 提供 Chat、Today、Schedule、Settings、History、Memory、Diagnostics；同時擁有 tray、native confirmation 與通知顯示。
- Conversation Runtime 擁有對話、history、tools、memory 與執行政策。Qt WS role 為 `qt-primary`；Pet role 為 `pet-presentation`，不能觸發對話、history/config/tool 操作或 interrupt。
- Core 的 `/v1/today` 為唯一 Today projection。來源的 missing/stale/disabled 不可被空集合或健康狀態取代；有設定與有可用資料是不同證據。
- Electron 維持一個應用程式實例，每個有畫布的角色使用一個 Pet BrowserWindow、自己的 WebSocket、位置、縮放與控制狀態。沿用同一個 pet-local 控制埠，管理端指定 agent_id。舊的 Electron 業務 UI、tray、Schedule consumer 與 HTTP proxy 維持退役。
- 主連線承載個別邏輯會話。DesktopSessions 對每位已載入角色建立獨立 client、context、History 和執行狀態。切換 Qt 焦點只改輸入及顯示目標。角色的 tool selection、待確認動作、TTS 與回執仍屬原作者。非衝突對話與研究可以重疊，播放由共享輸出設備逐人進行。
- 工作使用 Conversation 內的 agent_workspace 和既有生命週期。研究系列、群聊和人格版本以原操作身分續接，與 Core 行程及個人經歷各自保存。詳見[資料流](DataLineage.md)。

## 啟動與狀態

`桌寵啟動器.vbs` → `launcher_qt.py` → visible Qt。Windows mutex 仍為 `Local\KuroDesktopAgentLauncher`，第二次啟動使用 `Local\KuroDesktopAgentQtActivate` 喚回 Qt。X 隱藏至 tray；無 tray 時保留可見視窗。Quit/restart 走 Qt cleanup。

Launcher 保留既有 Core/Mail/Conversation/Pet lifecycle owner；Core/Mail startup 不再附屬於 Pet spawn。Pet child 不取得 Core bearer、Mail handoff 或 Launcher Control token。中央 Voice 為外部共用服務，Kuro 不停止或重啟它。

12/09 已加入受 Launcher 管理的 `kuro.cmd` 控制入口，支援 status、start、stop、restart、show/hide 及 pet 狀態／啟停；命令語意、exit code 與採用證據見 [README](../../README.md) 及 [CLI 驗收](../agent-runs/kuro-cli-20261209/Acceptance.md)。正式設定及實載身分才是執行狀態來源。

Pet status 每五秒只讀本地 renderer/inspector，輸出 missing/loading/failed/offscreen/ready。模型 descriptor 由 Launcher 單向推送；不輪詢已刪除的 `:23568`。shell identity、renderer ready、模型可見、Qt conversation ready 各自判定，不能以 port 200 互相代替。

## API 與 IPC

| 表面 | 現況 |
| --- | --- |
| Qt activation | Windows named event，沒有 HTTP listener |
| Conversation `:23456` | Runtime WS 與既有 launcher endpoints |
| Pet `:23567` | GET /status、/live2d-inspector、/live2d-preview.png；POST /command、/backend-config |
| 舊 Launcher Control `:23568` | 無 canonical listener；server source 已刪除 |
| Core `:23569` | authenticated Core API；Schedule、integrations、Today |

Pet commands 僅 allowlisted presentation、geometry、local playback、input capture。舊 business routes 回 404，send-text／conversation interrupt 等在 dispatch 前拒絕；command instance fencing 保留。Pet status 不輸出 history ID 或對話文字。

Qt 送出文字與附件不依賴 Pet。需要 camera/screen/microphone 時，Pet 只回傳明確擷取結果，由 Qt 綁定目前 history 後送出。麥克風最多 60 秒 PCM16；不確定的傳送失敗關閉 WS、不自動重播。Live2D rendering、motion、expression、lipsync 與真正播放結束的 ack 保留原有責任。

## 資料與工具

Mail provider classification/preferences/rules 保留原政策。Launcher 單一 poller 呼叫 `mail.refresh`，透過既有 bounded status/work writer 發布，沒有 Electron dashboard delivery。工具名稱、identity registry、catalog 與 policy 同步替換舊 UI 名稱，不保留 alias。`mail.daily_brief` 是明確的 provider query，描述與返回 source 均表明不是 Core Today；沒有 dashboard failure → live refresh fallback。

Study producer 保有學習資料真相；Core adapter bounded read。Core GET 不刷新 provider、不寫正式 Today DB。工具探索、schema、實收參數及業務結果由現有 tool manager／executor 與外部 Owner 負責；Calendar／Workspace 等已有各自的確認、回執及讀回路徑。是否支援通用 confirm、scoped automation 或特定外部動作，依實際有效 policy／owner，不以 Qt dialog、persona 或產品願景推定。12/09 Google Calendar 採用與 schema v5 見 [Calendar 決策](../product/GoogleCalendarIntegration.md)；跨端寫入、同步及 restore 尚待獨立驗收。

## 保存與限制

- Core schema v5、migration 及備份見 [CorePersistence](CorePersistence.md)。12/09 有 v4→v5 升級紀錄。12/12 基礎修復保留原隔離驗收，12/13 補上正式唯讀核對和隔離復原。
- private state、history、memory、OAuth、models、voices、userData 與 logs 不進 Git；此次未搬移或刪除。
- [G7 最終複查](../agent-runs/qt-ui-convergence-20261007/G7PostDeleteAcceptance-20261010.md) 於 10/10 已驗 35/35 實體刪除；早先 10 檔權限阻擋已屬歷史，不是現行 fallback。
- 10 月桌面、12/10 persona、12/12 K09、12/13 Speech V3 各自有採用證據。新版驗收以工作操作、角色、播放 ACK 及當時載入指紋為準。未驗事項見 [改善清單](../product/ModularImprovementBacklog.md)。
