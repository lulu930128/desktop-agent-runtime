# E · Qt 工作台與本機發行交接

2026-12-15，main 基線 `bb8ef38c952ddaec5e3e4d5aafdc3de3d99a9e7b` 加本機 WIP。E 已按後續授權完成本機資產發行、來源 pin 與隔離實載。未重啟正式程序，未 commit 或 push，未變更公開站。

[對話主頁](qt-home.png) · [桌寵語音](qt-voice.png) · [工程設定](qt-project.png) · [合成資料重現程式](qt_preview.py)

三張 PNG 為 1440 × 1080，採臨時 QMainWindow、正式 create_existing_window_host、Qt WebEngine、QWebChannel、原 broker 和合成 dispatch。圖中角色、對話、設定、回執皆為測試資料。未接使用者帳號或正式歷史。離屏渲染使用軟體繪製，Chromium 有 GPU context 警告，已檢視實際影像。

## 15:19 跨角色通知修正與 F 交接

新版已在本機發行，正式程序尚未重啟。F 整合時請一起載入新版 Qt 資源與 `kuro_launcher/qt_workspace.py`。沿用前版三張合成截圖，這次只改標記已讀的身分傳遞及缺欄位提示。

- Qt 取通知本身的 `actor / task / version`，不附目前對話 history。只對 `ai.voice` 的 `action=read` 允許不同角色，必須有完整身分、desktop 與唯一寫入 UUID。其他語音命令、broker 的視窗與 context 驗證、Gateway 的任務角色及版本檢查均維持原樣。
- 已用新版候選及正式 pin 分別實載隔離 Qt 主窗。Yuki 焦點下點擊 Kuro 的 job-k 第 7 版，只送出一次，通知消失，未切換角色、歷史、語音焦點，草稿保留。另用 A 的臨時 journal 和 ASGI Gateway 做一次隔離驗證，錯帶 Yuki 回 409 且仍未讀，經 Qt scope 核對後帶 Kuro 成功，journal 已讀且 focus 仍是 Yuki。
- 本次重跑 Python Qt 111、W10 17、Node 41、A 的三項整合回歸（上版兩項加 test_agenda_and_workspace_notifications）共 172 項通過，0 跳過，exit 0。另計上方單次 ASGI 驗證、兩次隔離 Qt 實載、TypeScript check、release verify。未操作正式歷史或正式通知。
- 建置來源差異僅 `src/workspace-panels.ts`，建置器與工具鏈不變。發行驗證收據在 `devtools/original-git-web-host-20261010/.runtime/lululab-e-read-242801fdd17b40baaf9d74fc2d227633.json`，releaseVerified=true。前版及先前 K09 版原資產與 pin 備份均保留。

## 發行與回復

| 項目 | 已核對值 |
| --- | --- |
| 新 RELEASE_PIN | `62728a56950ea7cd430cd42049976181272ad342eca053738a6a8fdc14a2f119` |
| 新 manifest SHA-256 | `0c78263355ef0bba1ccb61c49c78fd2377eef80f497de29fdf990f345f9b379f` |
| 前版 fingerprint | `75d377d354f4558fbc0e0ccf05ca282701f45ec689d58116655762a3be1f87d7` |
| 前版 manifest SHA-256 | `3e5d39033ec769822051102b1272336fc837d728f5d0bd05832358c57149fb0e` |
| K09 fingerprint | `13843a0ddfcc49e5dca83f34c0620c4b5b571c10b747c1ef18548fcab9f7261b` |
| K09 manifest SHA-256 | `84bfe0a8660e218fa93ec6529aa61f484dcea1c745d79767b978385afd88fed9` |

[K09 證據](../kuro-central-voice-controls-20261215/Acceptance.md)與原 pin、原目錄驗簽一致。沿用 [建置器](../../../devtools/original-git-web-host-20261010/build_owner_bundle.py) 的一次性 Ed25519 簽署與 [來源 pin](../../../kuro_launcher/qt_web_release.py) 的 VerifiedOwnerBundle.load。建置器不保存私鑰。未修改驗證條件。先驗 lineage、manifest、簽章、CSP、5 個資源，再用相同 Qt host 載入候選；核對未變更後只更新 pin 的四欄，重跑 release verify 與隔離實載。

三版均保留在 `assets/qt-owner/<fingerprint>`。前版 pin 原檔保留在 `devtools/original-git-web-host-20261010/.runtime/lululab-pin-before-75d377d354f4558fbc0e0ccf05ca282701f45ec689d58116655762a3be1f87d7.py.bak`。若需回復，先確認無後續 pin 變更，由整合方依授權還原前版 pin 並以 VerifiedOwnerBundle.load 驗舊目錄，同時核對配套 adapter。若需重建舊版，使用原版建置來源及工具鏈。不要清除使用者歷史或分類。回復與正式重啟未執行。

## 介面

- 沿用 qt-primary、AgentViews 與 history.v1。角色切換與工程抽屜可選角色、查詢舊對話、建立或編輯工程、綁定、升級原分類。移動前顯示下一輪使用的工程。草稿、附件及 Today 引用依角色與歷史分開保存在視窗內。
- [A 的契約](contract.md) 由 Python 固定 loopback、Bearer 和 Qt 來源，renderer 僅可提交白名單操作。原 text-input 與 mic-audio-end 附 UUID，Runtime 依歷史解析設定版本與工程。workspace-changed 僅觸發讀回，使用 ai.get 的 timeline、receipts 及進度。其他歷史只提示，不改焦點。未知寫入不自動重試。工具中心展示服務、政策可用性、參數、局部刷新差異與本輪回執。設定可管理各層覆寫及恢復繼承。
- [D 的語音契約](voice.md) 由本機選取觸發 focus，固定不被切頁取消。ai.voice stop 停朗讀，ai.stop 依工作 request 停工作，原本機未取得工作回執時保留 scoped interrupt。單次讀取用已保存的 message_id。支援裝置模式、前景與背景、通知 read 版本、合併通知 lookup 和任務詳情。只有有來源 actor/history 的項目提供返回對話。
- [G 的外觀契約](pet.md) 由主 socket 接 workspace-device，核對 actor、instanceId、presentationInstance，走 controller.run_pet_command 一次，以該角色 GET 再讀回。ai.deviceAck 僅供 Python，帶原 request。外觀按角色，音量為桌面共用。實際值不符或缺證保留 unknown。重新連線或 Pet 就緒只報讀值，不重送舊命令。Qt 設定可調角色外觀、重新查詢遠端狀態。

## 前版驗證紀錄

前版 170 項通過，0 跳過，以下各組 exit 0。TypeScript check、diff --check、建置及 release verify、Qt 隔離實載另計。

- Python 110 項，test_qt_workspace、test_qt_owner_publish、test_work_companion_source_encoding、test_qt_web_candidate、test_qt_display_stream、test_qt_web_security、test_qt_web_transport、test_qt_web_existing_window。
- Python test_qt_web_w10 全 17 項。補齊測試的空角色映射，依現行 ensure_profile_running 檢查唯一啟動路徑與禁止直接 start_profile。含竄改拒絕與原主窗生命週期。
- Node 41 項，qt_display_history_frontend.test.cjs 和 qt_web_frontend.test.cjs。同步 owner 額外方法名稱清單，新增同角色不同歷史草稿與附件隔離。
- A 的 test_lululab_runtime.WorkspaceTest 兩項，test_real_loopback_gateway_and_qt_adapter 與 test_owner_auth_device_and_voice。真實臨時 loopback、W Gateway 到 A 再以 E adapter 讀回同一 Yuki request，重複送達僅一次執行。模型、Pet、帳號及資料為隔離替身。
- 合成視窗核對朗讀、停止朗讀未觸發停止工作、其他角色事件不移焦、當前歷史只出現一次且保留草稿。原本因 pin 不一致失敗的發行重建和 Node 來源檢查已整組重跑通過。

從 Kuro 根目錄重驗，使用新的 evidence 路徑。建置器輸出只在本機留存。

```powershell
$owner = 'devtools/original-git-web-host-20261010'
$py = '.\envs\kuro-llm310\python.exe'
$receipt = "$owner/.runtime/lululab-e-$([guid]::NewGuid()).json"
& $py -B -X utf8 "$owner/build_owner_bundle.py" --release --verify --output $receipt | Out-Null
Get-Content -Raw $receipt | ConvertFrom-Json | Select-Object status, fingerprint, releaseVerified
& $py -B -X utf8 docs/agent-runs/lululab-1215/qt_preview.py 62728a56950ea7cd430cd42049976181272ad342eca053738a6a8fdc14a2f119 --release --no-shots
```

正式 Qt / Runtime / Pet 的換版、私人網站真實登入、真實 MCP 更新、音訊聽評、跨端實機操作及最終版本採用由整合方驗收。此處未作正式換版或正式資料寫入。
