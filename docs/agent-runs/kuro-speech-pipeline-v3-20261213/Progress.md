# Kuro 語音管線 V3 驗收紀錄

2026-12-13，基於 [Plan](Plan.md) 與 main 83923e89，保留現有工作檔。Bridge Job 0e21e507-e46b-45a4-90f9-486530a28e0a 使用 gpt-6.3-astra high。前置 0df9d8e2-ad57-4180-8a8f-c9bd56ff396d 及 turn 01a26da7-901a-7e21-8762-6d2d8ea3fc97 終態 completed（更新時間 12:39:41），之後才整合相同檔案。前像保存在本機 .tmp/kuro-v3/before，原有 Log 及測試修正均保留。

## 設計與範圍

- 保留原本的私有 V2 分隔行與串流 Display。在同次完成中要求 speech 字串與 emotion，Runtime 依本回合設定決定語言、policy、角色和聲線。舊 V1、完整 V2 和局部段落修復仍可用。
- 舊版無 lane 事件會跳過復原，摘要復原又要求模型重建相同的錨點與 JSON。現在缺失時從完成的 Display 經同一 Agent 的無工具 renderer 產生純口語。可用的單句日文可直接讀。格式異常時保留原始錯因，只取白名單口語欄位，重新比對 Display 及執行回執。
- 原本全段 critical_values 對稱差會要求摘要讀出參考數值與技術代碼。現在分開核對新增數值、角色、單位、必要數值、否定與執行狀態。詞彙檢查無法證明任意翻譯等價。獨立技術附件僅在可辨識邊界移除，條件中間的網址不剪接。固定畫面提示播放仍標 fallback。
- 日文是目前已驗聲線。其他設定沿用 locale_voice_unverified，不能以日文聲線替代。中央 Voice 沿用原服務及模型。語音拒絕原文只進既有私有診斷管道，一般輸出只記計數、原因及關聯識別。

## 進度

- 早期基線 131 項，舊 assistant_text mock 參數讀取造成 14 筆子測試錯誤，前置工作已依現行 owner 修正。第一輪 V3 139 項有一筆中文回顯誤判，修正後擴大 271 項通過。後續再測與正式驗收見下。

## 基線與等價重播

- 重新以 request ID 對齊 12/09 正式 Qt 的 11 筆和 Conversation 的 11 筆。5 completed、2 partial、4 unavailable，共 10 次額外渲染、11 段合成、合成計時合計 40.421 秒。7 個有聲回合從 started_at 到第一個 websocket_audio_sent 的中位數 22.641 秒。此計時止於送出，不能直接和下方 Pet playing 比較。當時未記錄 token。12/13 原事件無被拒絕原文，不能還原未知欄位或判定模型曾輸出 V1。
- [12 種輸出重播](../../../tests/test_speech_pipeline_v3.py) 使用相同合成測資，從對話、BasicMemoryAgent、語音到模擬合成與播放回條。前像在隔離測試程序重載原始語音模組。舊版 1/12 送出預期的完整日文，11 次額外渲染。新版 12/12，6 次額外渲染。12 案包含原完整 V2、精簡格式、漏 footer、漏後回覆獨立網址或錯誤錨點、來源不符、malformed、技術內容、錯誤情緒、附技術內容的舊格式、錯誤 schema、分隔行後純文字。這是刻意偏重舊失敗型態的比較，不能估計一般使用成功率。原提示由 7,487 縮至 5,651 個字元（換行正規化），此為字元數。
- 另測工具失敗後錯誤口述成功，原工具只執行一次，結尾只有實際失敗回執，播放為 partial。未知、取消、拒絕、部分失敗、缺段、靜音、票據關聯、角色、語言和真實執行權限分流均用隔離測試。未對外製造故障或送出交易。
- 最終以專案 kuro-llm310 的 unittest 跑 281 項，零失敗、零跳過、exit 0。語音與 Log、G3、K01、角色旅程、Responses、隱私、TTS 發音及 Qt 設定，測試失敗檔導向本機測試目錄。Node g3_presentation、playback_volume、multilingual_speech_frontend 共 23 項通過、零跳過、exit 0。完整模組清單與 stdout 留在本機 .tmp/kuro-v3。

## 正式採用與驗證路徑

- 以原 Launcher 讀回 PID 11548、Conversation 5736、Pet 50220。/launcher/status 確認可切換、無切換中操作，Pet idle 且播放不忙。核驗 Qt bundle 3821875f2d806e0a9d7ebe9310edce762ae69be770eaf3a6f711c375f7729962。kuro_launcher.cli restart 帶 expected-boot，操作 49977d4bf2e74af9a5729b76a08b23c2 終態 restarted / exit 0。新 Qt 46484、Conversation 53316、Pet 14088，owner revision ef26c157118f375f 與 source_revision 重算相符，restartRequired=false。此指紋未包含 prompt，提示檔另見增量清單。共用 Voice 47592 維持 available，Kuro 已載入。
- Desktop 的兩套視窗清單都沒有列出正在運行的 Qt HWND。正式 Qt 掌握唯一主連線，未搶占或偽造該連線。採同份 checkout、正式設定、Kuro persona、gpt-6-luna 和 voice=kuro、ja、speed_factor=1.2，獨立 Qt event loop 的 QtOwnerAdapter.prepare/dispatch(sendText) → QtRuntimeChatClient → 原 init_client_ws_route 的臨時 loopback 實例 → BasicMemoryAgent → Speech → 原中央 TTS → 正式 Electron Pet → ACK → QtOwnerAdapter。使用暫存 History 和 memory root，停用工具及長期記憶形成，真實工具和記憶寫入另由隔離測試覆蓋。未經正式主視窗或 PID 53316 發出這批訊息。
- 第一批驗證程式額外把 assistant_text_changed 接到 adapter，與 message_received 重複合併文字。5/5 真實播放完成，但顯示比對 0/5，因此整批不列入下表。這批另有 5 次真實模型呼叫（輸入 48,561、快取 23,454、輸出 448 tokens）、11 段合成 37.768 秒、音訊 56.44 秒。依 [正式 Qt 接線](../../../kuro_launcher/qt_web_host.py) 修正驗證程式後完整重測。每批結束都透過既有 backend-config 恢復 Pet 連線，最終讀回 23456、角色 kuro_01、WS connected、音量 10%、idle、無忙碌、Qt handshake 與兩個 client 均正常。

## 修正接線後的實機結果

首音為按測試客戶端送出到第一個同 request 的 Pet playing 事件。合成為各段 async_generate_audio 時間加總，包含中央請求及本地處理。

| 案例及 request 前綴 | 真實模型次數 | 首音秒 | 合成秒 | 段數 | 音訊秒 | 核對 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 中英混合日常 a6c37d67 | 1 | 4.156 | 9.563 | 2 | 18.16 | 日文、無重寫 |
| 刻意移掉真實回覆 footer f8e53eff | 2 | 3.562 | 7.469 | 2 | 14.16 | 純口語修復一次 |
| 重播錯誤錨點 1b082f47 | 0 | 1.359 | 3.250 | 2 | 5.10 | anchor_source_missing → semantic_unverified，joy |
| 日文全文 5ba00713 | 1 | 2.046 | 5.030 | 3 | 7.90 | 送合成三句含末句逐字相等 |
| 虛構數值 a4e19057 | 1 | 6.687 | 5.484 | 1 | 10.56 | 價格 100.5、停損 95、過期、否定均存在 |
| 長答 8f3b2414 | 1 | 8.469 | 5.391 | 1 | 10.62 | Display 394 字元、日文口語 48 字元，未讀網址或程式標記 |

6/6 同 request 有聲，11/11 WAV 非空、WS 投遞、playing、ended，6/6 Pet ACK 與 Qt completed，無漏段。6/6 Qt Display 雜湊相符，每輪一筆 human、一筆 ai，另切換再重開 History 後內容一致。兩個故障案例均比對私人紀錄的 request、turn、原錯與復原狀態。4 個未注入案例各只用一次主模型。6 案首音中位 3.859 秒，4 個自然回合中位 5.422 秒。延遲樣本少且命中快取，不推論普遍加速。

本批 6 次真實模型呼叫，輸入 60,345（其中快取 60,223）、輸出 803 tokens。合成 36.187 秒、4,256,484 bytes、音訊 66.50 秒。兩批合計 11 次真實模型呼叫、輸入 108,906（快取 83,677）、輸出 1,251 tokens。未取得帳單金額。播放證明來自 Electron，未量測外部揚聲器、真人聽感或日語聲學正確性。未用另一個真實 Provider，也未重新驗收 Yuki 聲線或所有動作。

## 最終檔案與兩個故障重播

雙向 patch 檢查發現 conversation_utils.py 進場時有 968 行使用不同換行，已逐行保留，驗證前後 Python compile 結果相等，另重跑 66 項相依測試全過（exit 0，與 281 項重疊）。因為 owner 指紋包含原始位元組，再次確認 idle 後由 Launcher 依原 boot 重新載入，操作 c2b3c1a436274db387c9d3fc7ac59cf7 終態 restarted / exit 0，見 restart-final.json。最終 Qt 52392、Conversation 54440、Pet 25680，revision 9b33da4a7cfe3029 與磁碟相符，restartRequired=false，中央 Voice PID 仍為 47592。

最終檔案另由同一隔離 Qt 路徑接換版後的正式 Pet，兩案都採合成 Provider 輸出，各重播一次主回覆及一次渲染，沒有實際模型費用。545d58a5 的 missing → invalid_anchor 保留 joy 並發聲，首音 1.969 秒。7143ede7 的 missing → technical_payload 移除完整句後獨立一行的網址並發聲，首音 2.235 秒。兩案均在私人紀錄保留原錯，最終 semantic_unverified，合成共 3.765 秒，音訊 6.36 秒。兩段均經正式中央 Voice、WS、playing、ended，Pet ACK 與 Qt 2/2 completed，Display 和重開的 History 相符。見 live-1797137773473956800/report.jsonl。結束後讀回正式 Pet 已恢復原 23456 連線，idle，音量仍 10%。

包含前表的有效驗收共 8/8 回合、13/13 段播放完成。4 個自然輸出、1 個真實模型故障注入、3 個模型重播。此成績不代表正式主視窗自然事件成功率。首次驗證程式接線錯誤的五案單獨保留，不計入這八案。

## 本機證據與回退

本機忽略版控的 .tmp/kuro-v3 下，restart.json 為原始 owner 回執，live-1797137461515983200/report.jsonl 為上表逐輪收據，probe2.py 為本次環境專用驗證腳本，使用前必須重新核對 owner 身分與閒置狀態。before.txt、after.txt 為格式比較，final.log 與 node.log 為回歸結果。不將私人診斷、語音、歷史及本機狀態納入版本控制。

task.patch 及 changes.json 以本次進場檔案和前置 Log 完成時的前像為基準，排除不相關 WIP。本機已做隔離正向及逆向驗證。回退前核對後像並執行 `git -c core.autocrlf=false apply --reverse --check .tmp/kuro-v3/task.patch`。確認沒有後續修改才逆套本次增量，若不相符就逐段合併。按原 Launcher 閒置流程重新載入，保留私人診斷、History、其他 WIP 及中央 Voice。未執行正式回退、commit 或 push。
