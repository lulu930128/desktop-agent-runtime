# 中央語音服務

Desktop Agent 與 JLPT 使用 loopback Voice Runtime v1，預設 `http://127.0.0.1:18890`。
18790 已由 japanese-study-mcp 使用。Consumer 不啟動引擎、不讀模型或 reference，不停止共用服務。

## 啟動與使用

正式常駐沿用中央工作區 `SERVICE-LIFECYCLE.md` 的登入捷徑及單一 `scripts/voice_supervisor.py`。先確認 owner、PID 和版本。由原 supervisor 管理子程序，桌寵不另啟第二個引擎。

```powershell
Invoke-RestMethod http://127.0.0.1:18890/health
Invoke-RestMethod http://127.0.0.1:18890/capabilities
```

再開啟桌寵啟動器或 JLPT。此服務不隨 consumer 關閉；自動啟動與 supervisor 由中央工作區的 `SERVICE-LIFECYCLE.md` 定義。
API `available` 表示可接收請求，模型按需載入；`last_inference` 才是當次程序的推論證據。
模型包維持 `staged`，人工聽感待驗。`busy` 回 HTTP 429，稍後由使用者重試，不偷偷切模型或啟動第二個引擎。

## 等待時間、恢復與狀態

- 對話中央 TTS 的連線 timeout 為 1 秒，POST read timeout 為 180 秒，允許首次載入與角色切換完成。health 不保證下一個 POST 仍持有同一個模型，因此已載入模型也使用相同上限。
- 非同步對話只對確定未受理的 health busy 或 HTTP 429 沿用最多三次嘗試、間隔兩秒。同步診斷與試聽不自動重送。同聲線正在 model-only preload 時送出一次 POST，交由 owner 最多等待預載 150 秒。取消時丟棄遲到的音檔，原鎖等已受理的合成結束才釋放。
- 合成逾時可能代表中央仍在處理；不自動重送原句。下一句先檢查 health，服務仍 busy 就略過。
- 連線失敗、discovery timeout、HTTP 錯誤或無效音訊使用 5 秒冷卻，之後可由新句子恢復，不需重新建立 TTS client。
- Launcher 顯示 `cold`（目標模型未載入）、`busy`（正在處理）、`available`（目標模型已載入）、`unavailable`（離線或已知失敗）。`available` 的 reason 區分「預載已完成，首次合成尚未驗證」與「最近一次合成成功」，不能由 model loaded 推定聽感或推論已過。readiness 是當下觀察，不保證下一次推論或 Electron 播放成功。
- 健康輪詢不做 synthesis 或 warm-up。新版 Kuro 只在 Profile fresh start／成功 hot switch 各非阻塞請求一次中央 `/preload`；它只載入模型、不合成假音訊，失敗不阻擋文字啟動。舊中央缺少 capability 時不呼叫假 warming、不重試。
- 診斷記錄 failure reason、階段、voice、耗時、HTTP status 與冷卻秒數，不記錄合成文字、response body 或模型路徑。

修復與驗證範圍見 [本次進度](agent-runs/tts-lifecycle-20260913/Progress.md)。

## 設定與邊界

- Desktop Agent：`kuro_launcher.settings.yaml` 的 `network.tts.mode: central`、host/port 與角色映射。
- `kuro` 對應 `kuro`；persona `yumi` 對應聲音 `yuki`。未配置角色映射會明確阻擋。
- JLPT：`JLPT_TTS_MODE=central`、`JLPT_VOICE_RUNTIME_URL=http://127.0.0.1:18890`。
- listening_audio 保留呼叫 JLPT；不另實作模型管理。JLPT audio cache 包含中央 package digest。
- [1.2.0-controls.1 正式採用](agent-runs/kuro-central-voice-controls-20261215/Acceptance.md) 仍用 protocol 1。以 health 的 `voice-controls-v1`、service_version、source_sha256 和 GET /capabilities 為準。舊中央只走未指定控制的原四欄，明確新設定遇舊服務會拒絕合成並保留文字。重啟時先確認兩角色、Pet 及共用 consumer 閒置。
- 單一推論鎖涵蓋模型切換與完整音訊生成；重建模型時清除上個角色的 reference cache。

## 角色聲線與即時試聽

在「普通對話」選 Kuro 或 Yuki，開啟「設定 → 語音與感知 → 角色聲線」。清空欄位會移除該欄覆寫。「查詢有效值」只送不含文字的 POST /tts/resolve。「試聽草稿」使用固定短句、當前草稿及原 Pet 音量，經完整 WAV 和播放狀態回讀。兩者都不寫入偏好。「儲存聲線」先解析並比對角色、版本，再寫入原設定檔，下一回合生效。舊的音量試聽仍使用本機樣本。

| 選擇 | Launcher 的 voice_controls | 中央收到的覆寫 |
| --- | --- | --- |
| 未曾設定或「沿用舊語速」 | 無該角色項目 | 只送既有角色設定合併後的語速，這台機器兩者均為 1.2 |
| 「回中央預設」 | 角色值為 `{}` | 無。Kuro 1.2，Yuki 1.0，兩者目前均 cut5 |
| 選用組合或自訂欄位 | 如 `yumi: {preset: practice, speed_factor: 1.05}` | 只送明確欄位。中央依引擎、模型、登錄組合、明確值依序套用 |

可選項目由聲線登錄資料提供。目前 preset 有 natural、practice、exam。參考只開放各自的 default ID。沒有任意音檔、prompt、輔助參考、音高、情緒強度、串流或 batch 控制。參數為 speed_factor、fragment_interval（每片段含末尾的靜音秒數）、top_k、top_p、temperature、repetition_penalty、seed、text_split_method。溫度只調取樣。固定種子不保證 GPU 位元組相同。V3 對話仍按原語言、語義、發音和數字保護決定能否朗讀，Live2D 表情與聲音參數分開。

Launcher profile → GPTSoVITSConfig → TTSFactory 及回合快照共用 [wire 與回條檢查](../kuro_launcher/voice_controls.py)。明確設定用角色 YAML 檔名綁定聲線，並列入 adoption 的 nextRead。一般對話不逐句查 resolve。成功的中央回應需通過身分、參數來源、實際種子、尾段樣本與 mono PCM16 WAV 驗證。診斷以 `speech_synthesis` 的 request_id、segment、seq 聯查 speech_delivery、speech_playback_segment、speech_pet_receipt、qt_speech_result。未取得播放 ACK 時不能宣稱播放成功。

## 舊資料清理與人工驗收

2026-09-12 依使用者要求清理舊 `gpt_sovits/`：10,347 個檔案在中央工作區找到 SHA-256 相同副本，約 16.25 GiB；唯一不同的 Python 快取也另存，沒有覆蓋中央引擎或模型。

本機保存清單：`C:\project\voice package\GPT-SoVITS\inventory\legacy-gpt-sovits-20260912\manifest.json`。每筆包含來源、保存位置、大小與 SHA-256；`result.json` 和 `removed.jsonl` 記錄完成結果與刪除項目。

舊目錄已移除，不能只把 mode 改成 legacy 就回退。`envs/kuro-tts310`、repo 其他音檔與資料夾不在本次清理範圍。舊 `00_kuro_bootstrap.ps1` 與 `compose.yaml` 不適用目前中央模式，請使用上方中央服務啟動入口，不要用它們重建舊引擎。歷史訓練設定與 manifest 的 source 路徑保留作追溯，並非目前執行路徑。

2026-09-12 清理時，Kuro/Yuki 中央資源與 hash 檢查、桌寵中央語音 5 項測試通過；當次未執行模型推論、未啟停服務。2026-09-13 的合成與播放驗證另見上方修復進度；模型包仍為 staged，人工聽感與完整桌面互動仍待驗收。

## 桌寵音量試聽

設定 → 語音與感知 → 語音播放使用原機 `local_state/voice-preview/{yuki,kuro}.wav`。
檔案不進版控。新安裝、檔案遺失或聲線更新時，在 Kuro 閒置且中央語音就緒時，
於專案根目錄執行 `.\envs\kuro-llm310\python.exe -B devtools\prepare_voice_previews.py`。
此命令透過既有本機合成介面先準備 Yuki（yumi），最後準備 Kuro。
兩者都讀「このくらいの音量で、大丈夫？」。按試聽只播放已準備的合成檔，
不即時呼叫服務。試聽中可調音、靜音或停止。0% 仍會正常走完正式語音的播放流程。
音量與恢復值保存在 Pet 的 pet-shell-state.json，由所有角色共用。
