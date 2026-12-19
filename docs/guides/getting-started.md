# 開始使用 Kuro

Kuro 目前是 Windows 個人本機 runtime，沒有經本文件驗證的完整新機安裝流程或可攜安裝包。Clone 不包含 Python 環境、模型、私人語音、憑證或中央服務。

以下命令預設從 checkout 根目錄執行，範例路徑請換成實際位置。先確認已有工具與設定，避免覆蓋既有環境。

## 啟動方式

這個 repo 目前假設本機 runtime 已準備完成，還不是一鍵安裝的公開產品。

主要需求：

- Windows 與 PowerShell。
- `envs/kuro-llm310`：Launcher、Bridge 與 Open-LLM-VTuber 使用的 Python 3.10 環境。
- `envs/kuro-tts310`：歷史 legacy 環境，中央模式不使用。
- `pet-electron/node_modules` 與 `pet-electron/renderer/node_modules`，分別提供 Electron／Vite 工具與 [3D 渲染套件](pet-3d.md)。
- 對應角色的 Live2D model，以及已啟動且提供對應 voice ID 的中央 Voice Runtime。

建立本機 env 檔：

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

安裝 Qt launcher dependency（環境已完成時可跳過）：

```powershell
.\envs\kuro-llm310\python.exe -m pip install -r .\requirements-qt.txt
```

在新的開發副本安裝 Electron 和渲染套件。保留正在運作的桌面相依套件。

```powershell
Set-Location .\pet-electron
npm.cmd ci
npm.cmd --prefix renderer ci --ignore-scripts --no-audit --no-fund
npm run build:renderer
Set-Location ..
```

從 repo root 啟動：

```powershell
Set-Location "C:\project\desktop-agent-runtime"
.\envs\kuro-llm310\python.exe .\launcher_qt.py
```

也可以從 Explorer 執行：

```text
桌寵啟動器.vbs
```

`桌寵啟動器.vbs` 與直接執行 `launcher_qt.py` 都顯示 Qt 主 UI。再次執行只送 Qt activation event，由 primary Qt reveal。X 隱藏到 tray；Quit 走 owned child cleanup；沒有 tray 時保留視窗。

`startup_profile.auto_start` 決定是否自動啟動 profile，不決定 Qt 是否顯示。Electron 只顯示 Pet，不再建立 WorkPanel／Reader／Briefing。

既有 `kuro.cmd status --json` 可先唯讀檢查狀態；啟停、重啟與 Pet 管理見 [README](../../README.md)。10 月 [G8 人工 checklist](../agent-runs/qt-ui-convergence-20261007/G8ManualAcceptance.md) 是歷史驗收參考，不是普通使用的固定前置步驟；最新未驗範圍見 [Backlog](../product/ModularImprovementBacklog.md)。

## 第一次準備環境

- `requirements-qt.txt` 只涵蓋 Qt／WebSocket，不是整套 runtime 依賴。對話依賴見 `Open-LLM-VTuber/pyproject.toml` 與該目錄 lockfile；Bridge 與角色資產也要各自準備。上述局部安裝命令不代表可完整重建新機。
- 檢查 `kuro_launcher.settings.yaml` 的 paths、ports、startup profile 與 voice mapping；不要直接沿用其他機器路徑。
- `.env`／`.env.local` 保存本機 provider 設定，不放入 Git、截圖或公開 issue。
- 依[中央語音服務](../central-voice-runtime.md)準備獨立服務；consumer 不停止共用引擎。舊引擎已移除，不能只改回 legacy mode 就回復。
- Pet 使用 `pet-electron/renderer-dist/index.html`，安裝 dependencies 後需要 build；不再產生 work-panel.html。

## 啟動確認

先看 Qt 角色列。選 Kuro 開始對話，回覆期間也可選 Yuki。兩個桌寵的位置、可見性和語音狀態分開控制。若只需要文字，可用不載入模型素材的角色。群聊、共同研究和新增本機模型見[多角色桌面](DesktopAgents.md)。

`.\kuro.cmd status --json` 可查啟動識別、版本與角色。分別確認角色的設定、就緒狀態、回覆、播放器及嘴型。若狀態顯示待採用，單純開啟既有視窗不會重載變更。

既有 Pet shell 運行時可唯讀檢查（port 以 settings 為準）：

```powershell
Invoke-RestMethod http://127.0.0.1:23567/status
```

結合 service identity、PID 與畫面判讀，不只看 HTTP 200。遇到問題見[故障排查](troubleshooting.md)，返回[文件入口](../index.md)。
