# ENG-20261209-kuro-cli 驗收

2026-12-09，Windows，Asia/Taipei。使用原 Codex Bridge turn，沒有另派工作、改模型或變更權限。所有命令都由 Bridge Node 152312 → App Server codex.exe 131256 → PowerShell 執行。CLI、Explorer 17228、正式 Qt 同使用者、Session 1。未做跨帳號或 Session 0 啟動。main 基線為 5ab4730b0c9b210ab19478167a5cc5cf238d69dc。

## 結論

|條件|結果與證據|
|---|---|
|AC-01|通過 E3/E4。01→02、28→29→30 從無 owner 到唯一正式桌面 owner。檢查實際 Qt WS 握手、角色、專案、LLM listener、自有 Core 身分、翻譯 API 契約、桌寵 renderer 與 WS。|
|AC-02|通過 E2/E3。04、26 重複啟動，19/20 並行冷啟同 boot、LLM、Core，13/28 重複停止。|
|AC-03|通過 E3。09、21 換代，12、16、27 完整停止。舊 PID 與所記錄子樹讀回無殘留。所有樣本中央 TTS 18890 仍是 34284。|
|AC-04|通過 E2/E3。07 保留 LLM/Core，09 與 21 重啟仍停用，18 離線停用，11、23 恢復。reconcile、冷啟與熱切分支有隔離回歸。沒有刻意讓正式 LLM 崩潰。|
|AC-05|通過 E2/E3。每次 stdout 單行 JSON，process exit 等於 payload exit。00 舊版拒絕，31 查詢逾時，32 缺少 pet 動詞。未測推論和播放標 unknown。|
|AC-06|通過 E2/E3。15 啟動中被 16 的 stop 取代，17 仍停，operation 與退出紀錄相符。19/20 並行。停止失敗保留 handle、逾時、跨 Session、多 owner、PID 重用及非自有 900 的案例以隔離測試驗證。|
|AC-07|通過 E3。05/06 同 HWND 217322828，24/25 同 HWND 145558894。Win32 獨立讀回隱藏再顯示且未最小化。|
|AC-08|通過 E1/E3。原有 47 筆 status 均保留。qt_controller.py 以事前原檔為差異基準。未提交、推送或停止外部 TTS。|
|AC-09|通過 E3。最後從 stopped 冷啟恢復 running、桌寵開、主視窗可見且未最小化，HWND 66324928。設定檔與基線逐位元相同，載入 revision 與磁碟相同。|

以上是本次工程驗證結果，主 Reviewer 可獨立複核。未宣稱人工視覺驗收、實際語音播放、模型回答、郵件或其他外部業務成功。沒有送出測試聊天、交易或外部寫入。正常 Launcher 啟動仍沿用原先的服務與背景行為。

## 首次換版與判定邊界

舊 owner 68592、Core 145848、翻譯 142552、LLM 148236、Pet 118868。舊協定只有喚回，X 會縮至托盤。托盤未出現在可操作視窗清單。在同版 PySide6 隔離驗證 WM_QUIT 會觸發 aboutToQuit 且退出碼 0。核對 executable、Qt 視窗類別、HWND 122557654、GUI thread 114652、Session、Pet sourceRoot 和 idle 後，14:30:22 僅向該執行緒送一次 WM_QUIT，走既有 cleanup。原樹共 15 個 PID 與建立時間均已退出，mutex 消失。idle 只能佐證當時桌寵回報，無法排除所有外部工作。此過渡沒有加入日常 CLI。

Qt 仍是唯一 owner。保留原 Event，另以限使用者、同 Session、分 checkout 的 QLocalServer 傳送白名單 JSON，雙向核對程序、版本與請求。CLI 的 Local mutex 序列化變更和換代空窗，start 排程後釋放，讓 stop 能先封住舊 worker 與 recovery。UI restart 帶原 boot 防止過期重啟。Qt 使用既有 worker 與 lifecycle.lock，讀取時釋鎖探測，樣本改變就捨棄重讀。

- 240 秒總等待涵蓋既有 Core 8 秒、LLM 35 秒、Pet 15 秒、legacy 語音 120 秒與 Qt 初始化、停止及換代餘裕。第一次冷啟含獨立讀回約 67 秒。期限可調，WMI 等同步系統呼叫可能稍晚返回。逾時查原 operation 和狀態，不重送。
- 16 KiB 用來限制單一控制訊框與緩衝，足以容納本機所見程序樹。5 秒只清理未送完請求或未取走回覆的連線。20 ms 輪詢 pipe，250 ms 重讀狀態，沿用 4 秒 child wait。沒有加入操作冷卻或額外審批。
- 停機前在鎖內以自有 handle 和 Qt 子樹記錄 PID、建立時間到忽略的 local_state/desktop-exit.json，供退出後與逾時後比對。僅保存最近一次，沒有永久操作歷史。清理沿用 Core 正常 shutdown、既有子程序 tree stop，增加等待與保留失敗 handle。不同目錄或同目錄的其他 listener 都不因 port 而取得所有權。可沿用的翻譯 Bridge 檢查 OpenAPI 路由，未實際送翻譯。
- 開發中 10 的 restartRequired 為 true，當時磁碟已有下一版修改。21 與最後冷啟採用定稿。早期換版紀錄沒有後來新增的 lastExit.operation。以 21–30 與最後讀回判斷交付版。

## 可重現驗證

根目錄使用 Python 3.10.12、PySide6 6.11.1、pywin32 311。下列三項退出碼皆 0。unittest 88 項通過，0 失敗、0 錯誤、0 略過。QT_QPA_PLATFORM 僅在測試 shell 設定，正式 smoke 使用正常桌面。

```powershell
$py = '.\envs\kuro-llm310\python.exe'
& $py -m py_compile launcher_qt.py kuro_launcher/cli.py kuro_launcher/desktop_ipc.py kuro_launcher/qt_control.py kuro_launcher/qt_app.py kuro_launcher/qt_controller.py kuro_launcher/config.py kuro_launcher/procs.py kuro_launcher/runtime_lifecycle.py tests/test_desktop_cli.py tests/test_runtime_capabilities.py tests/test_mail_poller_runtime.py
$env:PYTHONPATH="$pwd;$pwd\tests;$pwd\Open-LLM-VTuber\local_mcp"
$env:QT_QPA_PLATFORM='offscreen'
& $py -X utf8 -m unittest -v test_launcher_entrypoint test_desktop_cli test_pet_lifecycle test_g1_bridge_ownership test_runtime_capabilities test_g5_desktop test_chat_speech_settings_qt test_mail_poller_runtime
git diff --check
```

初跑 79 項有 2 failures、5 errors。修正測試 Qt scheme 初始化順序、補 lifecycle 與 voice_ids fixture、加入既有 local_mcp import path 後重跑，再納入審查回歸。涵蓋 failed-live 未監聽重走清理、ready 且缺 Pet 時依 true/false 分流、無熱切、停機不改偏好。未跑無關前端 build 或全套整合。

## 正式命令與回執

每列實際命令為根目錄 `.\kuro.cmd <參數> --json`。時間是當地開始到獨立讀回完成。舊欄為原 PID 與追蹤子程序數。每筆換代或停機的 oldRemaining 皆空。完整逐筆 JSON、Win32 視窗與 listener、父鏈、時間及退出碼在 `.tmp/kuro-cli-20261209/NN-*.json`，同目錄 smoke.ps1 可重現。15/16 和 19/20 分別在兩個 Bridge shell 交錯執行。31/32 是預期的非零退出。

|編號|時間|參數|退出碼、結果與狀態|Qt/LLM/Core/Pet PID|舊 PID / 子程序數|operation|
|---|---|---|---|---|---|---|
|00|14:30:04.795–14:30:09|status|1 owner_control_unavailable / unknown|68592/-/-/-|– / 0|686306a87cad4030926d1a79bfcb0973|
|01|14:30:36.912–14:30:42|status|0 observed / stopped|-/-/-/-|– / 0|70f32814c85d43168640f4e84e189047|
|02|14:30:42.258–14:31:49|start --timeout 100|0 ready / ready|28764/154280/102056/101632|– / 0|878094cc33f14c39a6228aebb26b1471|
|03|14:33:32.808–14:34:39|restart|0 restarted / ready|57652/91904/116880/137240|28764 / 12|c327bf150bf24d018a025f87948eb715|
|04|14:34:54.279–14:34:59|start|0 already-ready / ready|57652/91904/116880/137240|– / 0|4b8fec851a4a44f4ac3b223e62aa4d0c|
|05|14:34:59.755–14:35:05|hide|0 hidden / ready|57652/91904/116880/137240|– / 0|0d9b23bfac094e4aae1460a4db1e31be|
|06|14:35:05.308–14:35:10|show|0 shown / ready|57652/91904/116880/137240|– / 0|3a4a01e565d7420880a6f0283154de7e|
|07|14:35:10.709–14:35:17|pet stop|0 disabled / ready|57652/91904/116880/-|– / 0|cac112e2ce8a4f9e8fe680bc9345947f|
|08|14:35:17.376–14:35:22|pet status|0 observed / ready|57652/91904/116880/-|– / 0|e907c5d916af4bb983e27ff75bef6da6|
|09|14:35:22.223–14:36:28|restart|0 restarted / ready|32264/147328/151696/-|57652 / 9|fdceeba88d054178af37e30fa230bf31|
|10|14:36:28.553–14:36:34|status|0 observed / ready|32264/147328/151696/-|– / 0|ff7b60c32d5f4b838df2fe1d1d94c46e|
|11|14:36:34.065–14:36:42|pet start|0 enabled / ready|32264/147328/151696/140180|– / 0|13e952ea90da4635bef520874d7d8cf0|
|12|14:36:47.680–14:37:04|stop|0 stopped / stopped|-/-/-/-|32264 / 13|c17ead1fd89e49bd9a9c4d38636b1216|
|13|14:37:04.177–14:37:08|stop|0 already-stopped / stopped|-/-/-/-|– / 0|a48b3b3e3a1447faab899101a3afb64f|
|14|14:37:08.562–14:37:13|status|0 observed / stopped|-/-/-/-|– / 0|0714b5e6caa143a188f752e14128decc|
|15|14:37:22.514–14:37:34|start|1 superseded_by_stop / degraded|157312/-/-/-|– / 0|da7ad0918d7448cc97239ffe77daf8e7|
|16|14:37:28.451–14:38:04|stop|0 stopped / stopped|-/-/-/-|157312 / 9|cd392457f4cf41c49c7ae7343f736a31|
|17|14:38:17.776–14:38:22|status|0 observed / stopped|-/-/-/-|– / 0|7536f81ea1224b929953db7f4c0a3614|
|18|14:38:22.310–14:38:27|pet stop|0 disabled / stopped|-/-/-/-|– / 0|ee292bd90a514b63a75c5e62289b9093|
|19|14:38:32.909–14:39:25|start|0 ready / ready|57808/143836/148820/-|– / 0|032d6b7b7c2444548424e14962d4c78e|
|20|14:38:32.913–14:39:25|start|0 ready / ready|57808/143836/148820/-|– / 0|bdbf773d3bd941e7af86ff89a896400c|
|21|14:39:44.364–14:40:45|restart|0 restarted / ready|155520/138316/147452/-|57808 / 9|d30c028d717042c184994fe3dbf64952|
|31|14:39:50.783–14:39:55|status --timeout 0.001|3 timeout / unknown|-/-/-/-|– / 0|88079fa42ee6423ab4c21269274cd586|
|32|14:39:55.281–14:39:56|pet|2 invalid_arguments / unknown|-/-/-/-|– / 0|–|
|22|14:40:45.079–14:40:49|pet status|0 observed / ready|155520/138316/147452/-|– / 0|a57fdc2bf52b46ceae3ed41b5151eafa|
|23|14:40:49.687–14:40:57|pet start|0 enabled / ready|155520/138316/147452/115828|– / 0|9c690428c7af46f68d6aa9a8e9411060|
|24|14:40:57.894–14:41:03|hide|0 hidden / ready|155520/138316/147452/115828|– / 0|03e116b8649f4be3bab23b5a3d219bfe|
|25|14:41:03.718–14:41:09|show|0 shown / ready|155520/138316/147452/115828|– / 0|8350f13ff388457cb1972e006960b92d|
|26|14:41:09.398–14:41:13|start|0 already-ready / ready|155520/138316/147452/115828|– / 0|879aeb79c17e4740860a086a84de7305|
|27|14:41:13.921–14:41:26|stop|0 stopped / stopped|-/-/-/-|155520 / 13|c30baedc93b34193bc526e4a1346d6d4|
|28|14:41:27.010–14:41:31|stop|0 already-stopped / stopped|-/-/-/-|– / 0|3ca3bface7b5466abde82ea2556ea59b|
|29|14:41:31.306–14:42:26|start|0 ready / ready|36672/51788/115384/127944|– / 0|de07cf1888994069a744aa0f3fa0a78a|
|30|14:42:26.019–14:42:30|status|0 observed / ready|36672/51788/115384/127944|– / 0|9b041bced0fd4d7380fd31563ada5172|

最後一次正式 status 回執如下。

```json
{
  "desired": {
    "running": true,
    "pet": true
  },
  "phase": "ready",
  "restartRequired": false,
  "voice": "available",
  "inference": "unknown",
  "playback": "unknown",
  "bridge": {
    "pid": 148288,
    "ownership": "owned",
    "contract": true
  },
  "pids": {
    "llm": 51788,
    "bridge": 148288,
    "core": 115384,
    "tts": null,
    "pet": 127944,
    "mail": 141412
  },
  "checks": {
    "llm": true,
    "bridge": true,
    "core": true,
    "pet": true,
    "profile": true
  },
  "pet": "ready",
  "chat": {
    "connected": true,
    "handshake": true,
    "characterMatch": true,
    "projectMatch": true
  },
  "state": "ready",
  "reason": "verified",
  "v": 1,
  "id": "9b041bced0fd4d7380fd31563ada5172",
  "pid": 36672,
  "session": 1,
  "boot": "4b9de88f64954612bb513e90303fbbb9",
  "revision": "0a517bf2a357d37d",
  "hwnd": 66324928,
  "visible": true,
  "last": {
    "id": "de07cf1888994069a744aa0f3fa0a78a",
    "action": "start",
    "result": "scheduled"
  },
  "operation": "9b041bced0fd4d7380fd31563ada5172",
  "action": "status",
  "result": "observed",
  "previous": null,
  "unownedOrUnknown": [],
  "exit": 0
}
```

## 審查與回滾

本機忽略目錄 `.tmp/kuro-cli-20261209` 保存 base、status.before、baseline.patch、transition.json、task-only.patch、manifest.json 和 review.zip。審查包只含本次差異、文件、去敏回執與驗證資料。差異已在原檔副本正向套用並逐檔比對 SHA-256，也在目前工作樹通過反向 check。

回滾時先以新 CLI 正常 stop 並核對退出。若使用期間偏好已改，先記錄，按需要用 pet stop 或 pet start 還原，後者會啟動，需再次 stop。此次交付已還原原始 YAML。從根目錄執行下列檢查，僅在無後續衝突、已另存想保留的新增檔時才執行第二行。若衝突就比對 base 手動撤回本次 hunks。保留其他工作與本機證據，最後用原桌寵啟動器.vbs 啟動。

```powershell
git -c core.autocrlf=false apply --reverse --check .tmp/kuro-cli-20261209/task-only.patch
git -c core.autocrlf=false apply --reverse .tmp/kuro-cli-20261209/task-only.patch
```
