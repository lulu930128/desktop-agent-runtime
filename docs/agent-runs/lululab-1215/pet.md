# Pet · A/B/C/E 外觀接點

A/B 沿用 device patch，C 以 actual.appearance 顯示，E 沿用 run_pet_command。介面與 [A 合約](contract.md)、[E 接點](qt.md) 一致。

- action="set-appearance"，頂層至少一欄。opacity 數字 0..100（0 全透明），scale 數字 20..800（100 為 1x），alwaysOnTop 嚴格 bool，x、y 可各自傳，整數、可負，為 petAnchor 的虛擬桌面 DIP，非視窗左上。部分更新保留未指定設定。
- E 從 GET /status?agent_id=<actor> 核對 agentId、presentationInstance、instanceId，POST /command 必傳 agentId、expectedPresentation、expectedInstanceId，另帶 action 及扁平欄位。缺身分、過期或找不到時停止，不回退到焦點或第一位角色。身分只由本機 E 加入。
- GET /status?agent_id=<actor> 讀頂層 appearance，agents[] 也帶 appearance。成功 POST /command 回 actual.appearance。E 請透傳至 ai.deviceAck 的 actual.appearance。形狀為 {opacity,scale,alwaysOnTop,requestedAlwaysOnTop,x,y,scope:"actor",agentId,presentationInstance,instanceId}。以實際讀回為準，無資料不要以 desired 補值。
- 正式 fleet 共用程序及 :23567，每個 actor 有自己的 BrowserWindow 和 Live2D。外觀只影響該 actor，沿用角色與 revision 保存；音量沿用原本的桌面共用行為。未綁定的 legacy 視窗不接受此寫入。

## 讀回與失敗處理

- opacity 是 BrowserWindow 的不透明度，alwaysOnTop 取原生視窗當下值，requestedAlwaysOnTop 是保存的偏好。0% 不會變更 hidden、遊戲模式或強制穿透偏好，全透明時讓滑鼠穿透。舊檔預設 100% 和置頂。
- scale、x、y 來自 Live2D inspector。需模型 ready、modelUrl 及 transformRevision 與目標一致，否則三欄為 null。拖曳或滾輪縮放後，讀回的錨點可能有小數。寫入座標限 JS 安全整數。指定位置可能在螢幕外，可用原有排版操作復位。
- GET 指定角色及 POST 讀回都即時查詢，其他 agents[] 的幾何沿用最長 6 秒的現有觀測。驗收請使用指定角色 GET。ok 表示命令已送出，E 依同一身分再次核對各指定欄位。讀回不符或不明時保留 unknown，不自動重送。
- 幾何與拖曳或滾輪操作衝突時整筆拒絕 pet-interaction-active。空 patch、額外欄位或型別範圍錯誤回 invalid-appearance。未知、缺漏或過期身分會拒絕，機器碼為 unknown-presentation-actor、stale-presentation 或 PET_IDENTITY_MISMATCH。

## 驗證及正式切換

2026-12-15 完成 Pet 原始碼。從 repo root 執行 Node 測試，涵蓋 pet-electron/tests/appearance.test.cjs、tests/pet_*.test.cjs、tests/pet_*.test.mjs、desktop_agent_placement、g6_pet_shell、playback_volume 與 k09_performance，共 115 通過、0 失敗、0 跳過。8 個 JS/CJS 語法檢查及 npm.cmd --prefix pet-electron run check:renderer 通過。

用專案 Electron、臨時 userData 和隨機 loopback 埠執行 [雙視窗測試](../../../pet-electron/tests/appearance-smoke.cjs)，exit 0。實測隱藏 BrowserWindow、preload、IPC、HTTP、角色隔離、還原、新舊 presentation、寫檔失敗及滑鼠政策。測試頁模擬 Live2D inspector，未驗證真實模型畫面、實際音訊、Qt/Web 端到端或正式程序。

正式路徑為 Qt controller → pet-electron 的 electron.exe . → package.json 的 src/main.js。本次 Pet 只改 main process，無須重建 renderer-dist 或調整 Qt RELEASE_PIN。下列步驟供後續獲准切換時使用，本次未執行。

1. 從 repo root 執行 `.\kuro.cmd status --json` 核對 boot、原啟用狀態及工作，等對話和播放結束。
2. 若 Launcher 已 ready 且原先已啟用 Pet，僅換 Pet 可依序執行 `.\kuro.cmd pet stop --json`、確認 stopped、`.\kuro.cmd pet start --json`。會重載所有角色視窗。若同時採用 A/E 的 Runtime 和 Qt 變更，由整合方完成各自發行，再由 Launcher 執行 `.\kuro.cmd restart --expected-boot <目前 boot ID> --json`。
3. 核對 `.\kuro.cmd status --json` 的 adoption.owners.pet.state 為 match、boot 與 disk 相符。再驗證指定角色 /status 的新 instanceId、presentationInstance、appearance、操作後的讀值和另一角色未變。其他 owner 的 pending 仍需各自確認。
