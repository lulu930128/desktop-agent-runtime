# ENG-20261209-kuro-cli 遠端啟停工程計畫

2026-12-09，先建計畫再改程式。交付標準是目前 Codex Bridge 能在互動桌面反覆控制正式 Kuro。所有 AC 都是必要條件，缺證據就保留待驗。主 Reviewer 可依 Acceptance.md 和本機差異獨立重查。

## M1 現場與保護範圍

- main 5ab4730b0c9b210ab19478167a5cc5cf238d69dc，原有 47 筆修改或未追蹤項目，包含 qt_controller.py、services.py、Qt Web、工具與測試。已在忽略的 .tmp/kuro-cli-20261209 保存 status.before、目標原檔 base、baseline.patch、process.before.json。新增修改面先補快照。保留所有工作，不 stash、reset、commit、push。
- Bridge Node 152312 → App Server 131256 → 本輪 PowerShell，與 Explorer 17228、舊 Qt 68592 同使用者、Session 1。初始 Core 145848、Bridge 142552、LLM 148236、Pet 118868，外部中央 TTS 34284。啟動設定 auto_start 開，無 pet_enabled，預設開。核對視窗、忙碌與舊版退出入口後才換版。用精確身分操作既有「結束 Kuro」，確認舊樹退出。無法證實就記阻擋，不掃殺。
- 遵循 workspace、repo AGENTS 與產品四文件，關閉 Live2D 仍可使用核心。僅改本 repo 的必要程式、文件、測試。禁改工具權限、DB、整合、共用服務、系統設定、啟動捷徑。禁讀印秘密、私人對話，禁外部測試寫入。只用指定 Astra high Standard，未知提交查原回執，不另送。

## M2 控制契約與實作

1. 根目錄 kuro.cmd 以 envs/kuro-llm310 的 Python 執行輕量 client，冷啟委派正式 launcher_qt.py。既有 Local mutex 是單例邊界，Event 保留喚回。Event 無法傳回結果，故用 Qt owner 內限本機使用者、區分 checkout 與 Session 的 QLocalServer named pipe，固定動詞、版本、請求 ID、有限 JSON。拒絕不明身分、非互動 Session、舊協定與殘留。不開 HTTP 23568、不建常駐服務或第二個 controller。
2. start 只補啟動，已 ready 就回原世代，不切換 profile、不改歷史。stop 走 owner cleanup，核對 PID、世代與自有子程序退出；已停回 already-stopped。restart 等驗證退出後才冷啟。show/hide 在 Qt 主執行緒改同一視窗並讀回。status、pet status 唯讀，未開不啟動。pet stop 可離線保存，pet start 可冷啟。CLI 的互斥涵蓋換代空窗，Qt 共用現有 worker、RuntimeLifecycle.lock 與 pet lock，停止後封住排隊中的啟動、reconcile 和舊回呼。停止錯誤保留 handle 供重試。
3. 沿用 config.py 的 Launcher YAML 與原子寫入，預設開。只改 pet_enabled，避免這個即時偏好誤觸 source_revision 的 restartRequired 導致 recovery 失效。兩條 profile 成功路徑與自動復原共用同一判斷。中央 TTS 永遠不列入自有停止目標。
4. stdout --json 單一物件，意圖與實況分列，含 PID、Session、世代、可驗證的服務、視窗、原因與操作 ID。區分 stopped/starting/ready/degraded/failed/unknown，未測能力 unknown。成功、失敗、未完成及用法錯誤有文件化 exit code。依 Core 8 秒、LLM 35 秒、Pet 15 秒、legacy 語音 120 秒與現場調整總等待，可覆寫。逾時保留可追查身分，不因 ack、spawn、單一 port 就宣告成功。記錄鎖、等待及訊框上限理由。

## M3 局部驗證

用專用 Python -m py_compile、相關 unittest/pytest、git diff --check 與 task-only patch 檢查。測預設與離線保存、格式及失敗、重複啟動、停用後 recovery、停止失敗保留、啟動交錯停止、錯誤 session、未完成回執與 JSON。失敗先定位修正，既有失敗獨列。無關前端不重建。

## M4 正式 Bridge 循環與驗收矩陣

記錄時間、命令、退出碼、Bridge 父鏈、桌面 Session、原始去敏回執及獨立程序/視窗讀回。E1 為原碼，E2 隔離測試，E3 正式執行，E4 遠端至桌面端到端。每一步若身分不明、退出未證實或有進行中工作，先釐清，不強殺或重送。

|條件|必要驗證|
|---|---|
|AC-01 E3/E4|完全停止後從 Bridge start，唯一正式 owner、預期桌面、選定 profile 與服務就緒|
|AC-02 E2/E3|重複及並行 start 保持世代、LLM，重複 stop 已停|
|AC-03 E3|stop 與 restart 驗舊樹退出、新世代就緒、中央 TTS 不變|
|AC-04 E2/E3|pet stop 保留 LLM/Core，模擬 recovery 及正式 restart 仍關，pet start 恢復|
|AC-05 E2/E3|status/JSON、意圖、失敗、未知、退出碼與去敏|
|AC-06 E2，補可行 E3|啟動中停止、逾時、並行、未知 owner、錯誤 Session 不假成功或復活|
|AC-07 E3|同 HWND 顯示與隱藏，owner 不退出|
|AC-08 E1/E3|基線、差異、自有與外部邊界逐項核對|
|AC-09 E3|可從完全停止再跑，記錄環境、指令、還原結果|

## M5 交付與回滾

更新 README、Progress.md、Acceptance.md，附本機 task-only patch、測試與實測明細、未驗項目。最後恢復 running、原 pet 偏好與視窗狀態，若期間另有指示則遵循新指示。回滾先正常退出，對本次 patch 做反向 check，無衝突才局部撤回；遇其他修改逐檔三方比對 base，不覆寫新工作。只還原本次偏好，再用既有入口啟動。
