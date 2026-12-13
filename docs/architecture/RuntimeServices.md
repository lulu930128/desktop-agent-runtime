# Runtime services

2026-12-13｜現行服務責任與診斷入口，實際運作以讀回為準。10 月 G8 的 release verdict 是歷史證據，不代表最新整體 Runtime 已驗收或仍存在相同故障。

| 服務 | 設定入口／預設 port | Lifecycle owner | Readiness 證據 |
| --- | --- | --- | --- |
| Qt Desktop | launcher_qt.py，named mutex/event | 本機使用者／Qt | visible window、second launch、tray／quit 必須實機驗收 |
| Conversation Runtime | Open-LLM-VTuber，23456 | Launcher | 啟動身分、qt-primary、各角色的會話、工作執行與文字回應 |
| Pet Electron | pet-electron/src/main.js，23567 | Launcher child | shell 的 PID／instance／root，逐角色驗 renderer、模型、畫面與回執 |
| Core | kuro_core_service.py，23569 | CoreRuntime | kuro.core.api.v1、PID/instance/root、nested Schedule schema 5（見 [CorePersistence](CorePersistence.md)） |
| Mail poller | local_mcp/mail_poller.py | MailPollerRuntime | configured enabled、owned handle、private OS lock |
| Bridge | 既有 bridge config | Launcher | 既有 health/contract |
| Central Voice | 外部設定，18890 | 外部管理者 | Kuro 不 stop/restart，不把 TCP listener 當推論 readiness |

`:23568` 已沒有 canonical listener 或 config。Pet 每五秒 capability refresh 不連此 port；Pet child 不接收 Core/Launcher token 或 Mail handoff env。

## Startup 與 teardown

Qt 首次啟動可见，second launch 喚回同一 Qt。startup_auto_start=false 仍顯示 Qt，但不自動啟動 profile。Core/Mail 在現有 profile startup owner 啟動，不隨 Pet window 建立而偷偷啟動。Qt Chat 透過 Runtime，Pet crash/absent 不改成 Electron conversation frontend。

X 隱藏至 tray；tray unavailable 時保留視窗。明確 Quit/restart 停止 Qt timers、notification worker、chat connection 與 owned child handles。Central Voice 共享服務不在 teardown 範圍。

Core 先 bind、再檢查 DB lease/schema；unknown listener 不 adopt/kill。Core/Mail settings 是 handoff enabled/path/TTL/size 的唯一 config；Mail／Study 是否啟用及實際可用取決於當前設定、來源與 freshness，勿把歷史 disabled 當目前狀態。驗收必須分開記錄 disabled、configured missing、current、stale、provider failed；不得為展示而啟用私有 provider。

## 通知

Core 擁有 notification eligibility、preferences、quiet hours、lease、revision fence 與 audit。Qt 只執行 claim/authorize/display/ack；showMessage 返回只證明 OS API handoff，不能證明使用者看見通知。Crash、timeout 或未知送達不得直接重播。

## 近期驗收與診斷

可先用既有 `kuro.cmd status --json`（不啟動服務）讀回 profile、boot、owned PID、Core 與 Pet readiness，依 [CLI 驗收](../agent-runs/kuro-cli-20261209/Acceptance.md) 判讀；start／restart 按實際需求使用，不為文件整理啟停。

以 `adoption` 檢查啟動輸入、簽署的 Qt bundle、角色與呈現設定。啟動時讀取的項目若已改動，須再經 Launcher 換版。每次操作讀取的設定另列 nextRead。檢索模型由首次使用載入。模型、voice、MCP 與暫停狀態依角色核對。重新載入角色會更新該角色的 context，不能代替程序換版。

歷史 [G8Checkpoint](../agent-runs/qt-ui-convergence-20261007/G8Checkpoint.md)、Calendar、persona、K09 各有獨立驗收。基礎修復的正式唯讀核對、雙角色同屏與回執見[本輪驗收](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。主機整機重開、長期穩定性和自然使用仍須另查。

Qt 啟動讀取 [RELEASE_PIN](../../kuro_launcher/qt_web_release.py)，驗證原始碼與工具鏈對應的發行內容。建置的公開簽章可在相同輸入的乾淨 checkout 中重用。路徑、指紋或資產內容不符即停止採用，保留現場。參閱[開發與重建](../guides/development.md#從-git-重建已簽署的-qt-介面)。對話服務另在啟動時載入工作與記憶程式碼。檢查桌面發行版本時兩者要分別核對。
