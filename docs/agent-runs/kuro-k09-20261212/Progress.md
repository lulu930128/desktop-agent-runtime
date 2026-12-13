# K09 執行進度

2026-12-12。第一批目標與後續里程碑見[計畫](Plan.md)。

基線檢查發現 Conversation Runtime 已發出情緒，Pet 投影與播放器尚未消費。Kuro 模型的 cdi3 列出 114 個參數。現有手動表情會寫入本機狀態，需要獨立的暫時播放層。使用者同意在 Kuro 閒置時直接測試。

## 第一批交付

- [Runtime 投影](../../../Open-LLM-VTuber/src/open_llm_vtuber/websocket_handler.py)在每次 PrimaryConversationOutput 範圍內取出有效的 emotion，僅附於有音訊的 Pet 封包。保留 Qt 原事件。v2 每輪一個情緒，播放時可逐段套用。neutral 或缺值自然回到原姿勢。
- [播放端](../../../pet-electron/renderer/src/backend/backend-client.ts)依實際 playing、ended、error、停止和換角切換表情。手動指定的非一般表情優先，切回「一般」恢復自動控制。音量試聽支援嘴型與可選情緒，走獨立預覽通道。
- [共用控制器](../../../pet-electron/renderer/src/live2d/performance.ts)讀取同目錄的 [Kuro](../../../Open-LLM-VTuber/live2d-models/kuro/performance.json) 或 [Yuki](../../../Open-LLM-VTuber/live2d-models/yumi/performance.json) 設定。Yuki 模型素材仍由使用者本機提供。Inspector 的 snapshot.model.performance 可查 status、expressions、emotion 與 activeParameters。
- 設定 version 為 1，model 必須對應該目錄的模型檔名。bindings 對照控制名與參數 ID，expressions 以情緒選取控制組合。0 代表該參數的原生預設值，正負 1 分別代表上限及下限，省略則交回原動畫。載入時排除嘴型與已登錄的眨眼通道。無檔、錯誤或缺少綁定時保留原有展示。編輯後重新載入模型才會生效。

## 驗證

- 專案 Python 以 unittest discover -s tests 分別跑 test_g3_conversation.py、test_speech_*.py、test_multilingual_speech.py，25、51、33 項通過。另以模擬模型輸出與 TTS 跑完整單輪，Qt 顯示正確，Pet 文字封包不帶情緒，有聲段收到 joy 與正確角色。
- node --test tests/g3_presentation.test.cjs tests/playback_volume.test.cjs tests/k09_performance.test.cjs 通過 21 項。Python py_compile、Node 語法、renderer typecheck 和 Vite build 通過。Vite 對既有非模組 Cubism Core 提示警告，實際包可載入。
- 系統 Python 使用 Playwright 跑 tests/k09_performance.py 與 tests/playback_volume_media.py。離線真模型、模擬 WS、靜音 WAV 下，Kuro 和 Yuki 分別驅動 5 和 4 個 joy 參數，播完復原。試聽、音量、兩段播放和單次完成回執通過。
- 正式 Kuro 第一次試聽觀察到低幀率下表情衰減慢，5.4 秒檢查仍有殘值，稍後歸零。已改用單調時鐘計算表情過渡。修正後載入 pet-C2lsatrH.js，以既有 3.72 秒 Kuro 試聽檔和 joy 重測，Param6 由 0 到 0.6393，左右笑眼 0.6098、嘴角 0.3147、臉頰 0.2951，嘴巴開合峰值 1。開始後 4.41 秒讀回 ended，五項及嘴型歸零，帽 T 維持 1。以 Pet 本身的預覽圖核對畫面。

## 正式採用

原程序自然退出後透過 kuro.cmd start 啟動。試聽調整後先測候選包，再沿原 Pet 控制通道重新載入。Launcher 需要更新版本指紋，確認閒置且未選對話後，以原 boot 執行一次受身分約束的 restart。2026-12-12 再次讀回 revision 7a2704e346c1f0c3，ready / verified，restartRequired=false。Qt 載入 qwindows.dll，5 個服務及設定檢查、4 個 Chat 連線檢查通過。後端與 Pet 同為 kuro_01，實載 pet-C2lsatrH.js，Inspector 回 ready、7 個表情、閒置 0 個暫時參數。原 renderer 與 WebSocket 修改前檔案保存在本機忽略版控的 local_state/k09-3a5a9fd9cf50484eb5d5358ff716b33d。

## 尚待驗收

正式 Qt 自然提問的模型選情緒頻率、表情的主觀調校、正式切角、音色與聽感仍待驗證。分段意圖、角色風格與調校 UI 依計畫後續批次執行。

## 第二批 Kuro 細部動作第一版

2026-12-12 已套用。調整[模型設定](../../../Open-LLM-VTuber/live2d-models/kuro/performance.json)的 gestures.cues 即可改各軸的節奏與幅度，重新載入模型後生效。明確的 neutral 輕點頭，缺值不觸發語音動作。七組臉部表情外有十組動作，對應八個語音情緒與聆聽、思考。各動作由[控制器](../../../pet-electron/renderer/src/live2d/performance.ts)按經過時間取樣。頭部、眼球與眼皮在 Cubism 物理之前處理，眉毛、笑眼、臉頰與嘴角在物理後處理。分段沿用同一 request_id 的動作時鐘。原本 Yuki 設定不含 gestures。

- renderer 型別檢查及候選包建置通過，保留既有 Cubism Core script 警告。G3、playback_volume、k09_performance 共 25 項 Node 測試通過。檢查實際 physics3 輸出無重疊、閉眼與視線極值、切段不重播單眼、手動重設和異常設定。
- Playwright 離線真模型重播思考與 joy，再以靜音預覽跑另七種語音事件、手動優先、復原、切至 Yuki、音量和雙段回執。聆聽只模擬事件，尚未以實體麥克風驗收。
- 確認閒置、未選取對話後，以原 boot 執行 kuro.cmd restart。Launcher 回報 ready / verified，revision cc7543fd5ef96daa，restartRequired=false，Qt 載入 qwindows.dll。後端與 Pet 同為 kuro_01，正式 pet-CTGnoOAA.js 回報 10 組動作。
- 正式 preview-voice 使用既有 Kuro 試聽檔指定 joy。Inspector 讀到 smiling-double-nod，當幀 10 項控制生效，左右眼開度 0.4193，笑眼 0.5986，臉紅 0.6275，嘴巴開合 0.9393。107 次讀取中嘴巴開合峰值 1，頭部 Z 角最大值 6.08 度，帽 T 維持 1。試聽 ended，表情與動作釋放，嘴巴開合回到 0。原設定、原 renderer、試聽讀值與截圖留在本機忽略版控的 local_state/k09-fine-cbce2957904745e888d3fe291f8c7be7/。
