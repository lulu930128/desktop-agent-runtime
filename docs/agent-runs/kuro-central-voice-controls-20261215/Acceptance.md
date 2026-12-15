# K09 中央聲線控制驗收

2026-12-15。雙角色控制、正式 GPU 合成、真實桌面試聽與單輪對話均有完成回條。[實作進度與回退基線](Progress.md) · [設定用法](../../central-voice-runtime.md) · [變更清單](files.json)

## 正式桌面

在原 Qt 主窗切換角色，填寫聲線草稿。試聽後儲存，核對讀回與下回合生效提示。每位角色各開一段新對話，送出相同無工具算術題一次。路徑經 gpt-6-luna Responses、V3 dual_lane 日文、中央 /tts 到 Electron Pet。公開版僅記錄結果，原始回條與音檔留在本機。

| 正式回條 | 試聽與對話均採用 | 對話 WAV | Pet 及 Qt |
| --- | --- | --- | --- |
| Kuro | natural，指定 1.10、seed 42，組合間隔 0.22 秒，naive | 116480 frames，3.64 秒，尾段 7040 | playing → ended，completed |
| Yuki | practice，指定 1.05、seed 43，組合間隔 0.40 秒，batch | 117760 frames，3.68 秒，尾段 12800 | playing → ended，completed |

- 桌面可及性文字與兩次 renderer 終態可核對試聽結果。以 [desktop_probe.py](desktop_probe.py) 比對 Qt、History、模型用量、角色 revision、逐段序號、完整 WAV 摘要、WS、speech_delivery、Pet ACK 及 Qt 完成狀態。兩角色均無缺段。
- 未指定時兩角色沿用舊語速 1.2，Yuki 的中央預設為 1.0。每人測後均以儲存時的 revision 復原，設定檔雜湊均回到原值，兩角色生成檔的 voice_controls 均為 null。
- 正式單聊與試聽完成後，補上舊群聊缺少 TTS 引擎時的相容處理。最後一次啟動確認兩角色 ready、idle，Pet ready，adoption aligned，restartRequired=false，未重送付費對話。已簽章 Qt fingerprint 為 `13843a0ddfcc49e5dca83f34c0620c4b5b571c10b747c1ef18548fcab9f7261b`，manifest SHA-256 為 `84bfe0a8660e218fa93ec6529aa61f484dcea1c745d79767b978385afd88fed9`。

## 中央 GPU

正式中央版本 1.2.0-controls.1，能力 voice-controls-v1。兩聲線 last_inference=passed，狀態 staged，人工聽評待辦。正式 capabilities 和回條均為 v2Pro 1.0.0、cuda、FP16。RTX 4080 全卡使用量在冷啟前 2386 MiB，各 POST 後抽樣 4106–4167 / 16376 MiB，未量測峰值。

[PCM 校驗程式](verify_waves.py)核對 14 份同稿 32 kHz mono PCM16 WAV，逐筆 resolve 和回應設定相符。跨角色 reference 和未登錄 preset 兩次 resolve 都是 HTTP 400。日文時長如下，單位為秒。

| 聲線 | 1.00、seed 42 | 1.25 | 間隔 0.65 | seed 43 | 原條件重跑 | practice 聯合取樣 | 舊四欄 1.2，隨機 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Kuro | 5.40 | 4.46 | 6.10 | 6.44 | 5.40 | 21.28 | 4.86 |
| Yuki | 4.28 | 3.58 | 4.98 | 4.32 | 4.28 | 5.50 | 3.86 |

兩者從 0.30 改 0.65 後均多兩段 11200 frames 靜音，移除後與各自暖機重跑逐樣本相同。Kuro 首次與重跑相同。Yuki 首次與重跑時長相同，80383 樣本不同，最大絕對差 796，相關係數 0.999991，不能承諾固定種子逐位元重現。practice 聯合取樣另指定 top_k=12、top_p=0.85、temperature=0.8、repetition_penalty=1.2、cut5、seed=42、各自登錄 reference。Kuro 異常延長，僅能證實參數採用與波形差異，無法判定單項成因或聽感。未將此組設為偏好。

## 測試和重跑

Python 412 + 11，Node 42 + 22，全部通過，無 skip，exit 0。TypeScript check、release verify、離屏 DOM 17/17 exit 0。涵蓋 V3、發音與數字保護、分段、舊服務、非法輸入、回條漂移、BUSY、取消、timeout、History、K10 單回合與群聊、角色隔離、Live2D 動作、播放失敗／跨角色 ACK。離屏使用暫存 YAML、模擬 Central 與 Pet，Chromium 有 D3D context lost 訊息。正式單聊與試聽另如上。未在正式使用中故意製造忙線、取消或故障，未重跑付費群聊、麥克風、非日語對話及各種 Live2D 表情。未經人工聽評自然度、完整性、重音或實體喇叭音質。Listening MCP schema 與 Trainer 採用不在本次範圍。

以下為原驗收命令。音檔核驗須另備本機量測輸出。

```powershell
$py='.\envs\kuro-llm310\python.exe'
$run='docs/agent-runs/kuro-central-voice-controls-20261215'
$web='devtools/original-git-web-host-20261010'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='.;Open-LLM-VTuber;Open-LLM-VTuber/src;Open-LLM-VTuber/tests;tests'
$env:QT_QPA_PLATFORM='offscreen'
& $py -B -X utf8 -m unittest -v test_agent_profiles test_agent_workspace test_gpt6_responses_routing test_mcp_m0_privacy test_desktop_agents test_multilingual_speech test_chat_speech_settings_qt test_qt_web_transport test_qt_web_w4_w5 test_work_transport test_reasoning_control test_responses_failure_diagnostics test_responses_content_mapping test_qt_web_candidate test_qt_web_disposable test_speech_pipeline_v3 test_work_isolation test_qt_owner_publish test_qt_web_security test_mcp_m0_consumers test_central_voice test_central_voice_client test_concise_tool_speech test_speech_vnext test_speech_semantic_alignment test_tts_pronunciation_pipeline test_voice_control_consumer test_attributed_speech test_desktop_speech_order test_speech_failure_log test_first_speech_latency test_playback_volume test_qt_voice_controls test_runtime_revision
& $py -B -m unittest -v test_presentation_receipts
npm.cmd --prefix "$web/frontend" run check
node --test tests/playback_volume.test.cjs tests/qt_web_frontend.test.cjs tests/multilingual_speech_frontend.test.cjs tests/work_commands.test.cjs
node --test tests/k09_performance.test.cjs tests/g3_presentation.test.cjs tests/pet_capabilities.test.cjs
$id=[guid]::NewGuid().ToString('N')
& $py -B "$web/build_owner_bundle.py" --release --verify --output "$web/.runtime/release-$id.json"
& $py -B tests/multilingual_speech_surface.py
& $py -B "$run/verify_waves.py" .tmp/voice-controls-20261215/gpu
```

另開正常環境，正式服務確認獲授權及空閒後，`& $py -B "$run/gpu_probe.py" ".tmp/gpu-$id"` 會依序使用 Yuki 和 Kuro。桌面驗收依 desktop_probe.py 頂部說明，對每一角色用新目錄執行 before、saved、verify、restored。只在原設定未指定時使用本腳本。驗收失敗也要還原，若 revision 改變先核對並保留他人修改，避免重送原問題。

## 回退

1. 只撤自訂值時，原設定頁選「沿用舊語速」後儲存，下一回合讀回。需要模型預設時選「回中央預設」。本次已復原。
2. 程式回退先核對清單和後續變更，保留 K10 的共同修改，還原相符的已簽章資產與 pin。核驗 release 後由 Launcher 依目前 boot 受控重啟。
3. 舊版桌面可對新版中央使用原四欄。中央服務由原 owner 協調所有 consumer 後另行處理。
