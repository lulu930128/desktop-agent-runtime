# 開發與驗證

命令從 repo root 執行，依變更影響選最小充分檢查。先確認 owner，沿既有能力完成已授權工作；不將 domain 邏輯放進 renderer 或角色 prompt。產品方向見 [ProductVision](../product/ProductVision.md)，工程品質見 [QualityBar](../product/QualityBar.md)。

## 開發與驗證

只改文件時：讀回 UTF-8、核對相對連結與引用，再檢查 diff；不啟動 GUI、LLM、TTS 或全量測試。

```powershell
git diff --check
```

Launcher / Python syntax：

```powershell
.\envs\kuro-llm310\python.exe -m py_compile `
  .\launcher_qt.py `
  .\kuro_launcher\qt_app.py `
  .\kuro_launcher\qt_controller.py `
  .\kuro_launcher\qt_chat_client.py
```

Electron main process：

```powershell
node --check .\pet-electron\src\main.js
node --check .\pet-electron\src\state.js
node --check .\pet-electron\src\main-process\control-server.js
```

Electron renderer 在新的開發副本需分別安裝 Electron 工具與[3D 渲染相依套件](pet-3d.md)。已在使用的桌面請沿用既有工具，只執行檢查與建置。

```powershell
Set-Location .\pet-electron
npm.cmd ci
npm.cmd --prefix renderer ci --ignore-scripts --no-audit --no-fund
npm run check:renderer
npm run build:renderer
```

Runtime 或 UI 的行為變更按實際受影響入口檢查，不能只看 build。需要驗證採用時用 `kuro.cmd status --json` 核對載入身分；Pet、Core Today／Schedule、Qt／Live2D、語音按本次修改選取，不要求每個任務都檢查無關服務或重啟。Prompt、模型及 persona 改動用相同代表性任務比較前後行為，保留實際模型及證據，不盲刪既有能力。

## 從 Git 重建已簽署的 Qt 介面

完整 checkout 需可讀取 `995c23c7c8d1be62000229d58610d2214f3bb745` 的六份原始檔。建置工具會以 Git blob 核對，再套用桌面適配層。保留 `.gitattributes` 的換行設定。在 Windows 已驗過 Node v24.14.1、Vite 8.0.13、TypeScript 6.0.3 及已提交的 `pet-electron/package-lock.json`。只在新的開發副本安裝相依項，避免取代正在運行的桌面依賴。

```powershell
npm.cmd --prefix .\pet-electron ci
npm.cmd --prefix .\devtools\original-git-web-host-20261010\frontend run check
$owner = '.\devtools\original-git-web-host-20261010'
$evidence = Join-Path $owner ('.runtime\release-' + [guid]::NewGuid().ToString('N') + '.json')
& .\envs\kuro-llm310\python.exe -B -X utf8 "$owner\build_owner_bundle.py" --release --output $evidence
```

`--release` 核對來源、工具鏈、manifest 和已提交的公開簽章。建置先在隔離目錄完成，通過驗證才發布到本機 `assets/qt-owner/<fingerprint>`，不覆蓋已有目錄。驗證已有 bundle 可加 `--verify` 並換新的 evidence 路徑。核對 `releaseVerified` 及 `fingerprint`。若不符，先比對 checkout、lockfile、建置工具及版本，保留原件。新 UI 發行另需驗證候選及更新 [RELEASE_PIN](../../kuro_launcher/qt_web_release.py)。單純重建不需要私鑰。

## 多角色驗收

```powershell
$run = '.\docs\agent-runs\kuro-agent-foundation-autonomy-20261213'
& .\envs\kuro-llm310\python.exe -B -X utf8 "$run\regression.py" test_agent_workspace test_work_isolation test_turn_recall test_experience_time test_qt_owner_publish
.\kuro.cmd status --json
```

測試使用臨時 History、記憶及工作資料。讀取正式狀態時，核對 boot、`restartRequired`、`adoption.owners` 和每位角色的 provider、模型及語音。額外的真實對話、研究或語音實驗可能耗用模型額度，須在授權內使用。私有的角色 YAML、MCP 服務名單、個人設定、音色及模型不隨 Git 分發。驗收的環境需求與限制見[測試紀錄](../agent-runs/kuro-agent-foundation-autonomy-20261213/Acceptance.md)。

## 既有測試入口

| 範圍 | 測試 |
| --- | --- |
| Launcher／Pet lifecycle | `tests/test_launcher_entrypoint.py`、`tests/test_pet_lifecycle.py` |
| 工作面板 API | `tests/test_work_panel_api.py` |
| 中央語音 consumer／文字降級 | `tests/test_central_voice.py`、`tests/test_central_voice_client.py`、`tests/test_runtime_capabilities.py` |
| Shadow Core | `tests/test_kuro_core_contracts.py`、`tests/test_kuro_core_store.py`、`tests/test_kuro_core_shadow_probe.py` |
| Production Schedule／notification／migration | `tests/test_schedule_core.py`、`tests/test_schedule_notifications.py`、`tests/test_schedule_api.py`、`tests/test_schedule_runtime.py` |
| Electron Core consumer | `tests/core_client.test.cjs`、`tests/schedule_notifications.test.cjs`、`tests/schedule_cutover.test.cjs` |
| 桌寵幾何 | `tests/pet_*.test.cjs`、`tests/pet_*.test.mjs` |
| OMI consumer／policy | `Open-LLM-VTuber/tests/test_market_preflight.py`、`Open-LLM-VTuber/tests/test_tool_policy_omi.py` |

例如工作面板 API：

```powershell
.\envs\kuro-llm310\python.exe -m unittest discover -s tests -p test_work_panel_api.py
```

這些是可用入口，不是本次執行的測試報告。Root 目前沒有 `.github/workflows/`；子專案上游設定不代表整套 Kuro CI 已通過。

## 交付原則

- `VERSION` 是 Kuro 產品版本；Electron 與上游 runtime package 版本各有用途。
- 上游／vendor 升級須記錄來源、Kuro patches 與回歸範圍，目前沒有已驗證的自動同步流程。
- 不提交 secrets、生成設定、history、memory、logs、模型、私人音訊或 dependency/build output。
- Source／測試、runtime 採用、provider 回應、桌面體驗與 Git 發布分開驗收。
- 公開截圖先移除私人內容。Kuro 自有內容採 Apache-2.0，第三方元件與素材另依[授權範圍](../../THIRD_PARTY_NOTICES.md)，不能推定整套產品或模型可再散布。

詳見[現況架構](../architecture/RuntimeArchitecture.md)與[品質門檻](../product/QualityBar.md)。

Core 改動先核對[責任地圖](../architecture/OwnershipMap.md)與[persistence contract](../architecture/CorePersistence.md)。`storage.py` 是正式 Schedule 啟動依賴；shadow 測試或研究不得用正式 `work.sqlite3`。只改文件／註解依前述最小充分驗證，不因本表列出測試就啟動整套服務。可能影響正式 state 或共用服務的研究另讀[研究邊界](../architecture/ResearchBoundary.md)；建立 worktree 本身不保證 runtime 隔離。

## Qt convergence 隔離回歸

```powershell
.\envs\kuro-llm310\python.exe -B tests/run_qt_convergence.py --group python
.\envs\kuro-llm310\python.exe -B tests/run_qt_convergence.py --group node
```

runner 使用 repo-root disposable TEMP/TMP、offscreen、synthetic fixtures，阻擋 shared/live ports；不啟動正式桌面。需要模型／裝置／Windows tray 驗收時可參考歷史 [G8 人工 checklist](../agent-runs/qt-ui-convergence-20261007/G8ManualAcceptance.md)。
