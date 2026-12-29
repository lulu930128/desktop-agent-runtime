# Kuro 與 Yuki 自主生活及可靠性驗證

[原計畫](Kuro-Yuki-P1-P8-20261229.md) · 2026-12-29，Asia/Taipei，main 770ce94ff2fc613170f8b1e4b7c8b330784f5f10 加本機差異。未 commit、push。既有四檔 mcpp WIP、未追蹤資料及模型保留。沒有資料遷移、新排程或授權變更。

## 正式換版

- 13:49:15 至 13:50:09，確認兩角及播放端閒置、無執行中工作，未見並行訓練。以 `kuro.cmd restart --expected-boot ae69e2d6bc88453eafcb938b084d84c7 --json` 執行一次，operation `64b2b6644d29401288579aef9c761581`，exit 0。共用 Ollama PID 67704 延續。
- `c544b9615438a5b7` → `f91e28a0014c60b3`，新 boot `0f3dcc6de7ea4c389e00703fee8b609a`。launcher `fccd713e899d6739`、qtBundle `6301e08c541d2f3d`、Core `85c4a372878c20e6`、Conversation `581ad1380ef6e96b`。11 個 owner 全部 match，restartRequired=false，Core 82488、Conversation 78464、Pet 20552，7 項 lifecycle ready。
- Qt 經既有 build_owner_bundle.py、候選 DOM、RELEASE_PIN、--release --verify，releaseVerified=true。新簽章目錄 `dcafe9ae8f5f7df01dcbc577fae9d76c046032f0f1a8cc135a68b68754dbf2ff`。原入口 life-panel.ts、research-desk.ts 直接顯示資料。正式 Qt workspace_call 讀 workRead 的 life、profile、revision、health 及 calendarRead 的 notifications。兩角 ready，雲端對話模型 gpt-6.3-astra 無快取目錄，health 該項 unknown，沒有為驗收呼叫雲端或發起使用者對話。
- 換版前後 Kuro／Yuki（yumi_01）設定版本 5／4，14:00 同一批 job `8a507500`／`4573a09b`、due 1798524000000、模型 qwen3.5:9b-q4_K_M。下列工作 ID 皆為前八碼。

## 14:00 自然執行後的正式讀回

沒有手動觸發。14:00:04 Kuro 執行、14:00:16 已結案且 Yuki 執行，14:00:20 兩者均完成。兩角實際使用 qwen3.5:9b-q4_K_M，choose 各有 22 個可用工具、0 次派送、selfVersion=0。各一筆 accepted、started、done 與結案事件。

- 8a507500 → rest。正式 life 在 Kuro 端將 591ca1b3、5726d442、380c0aa6 連到本輪，via=context。沒有回應或參與證據。自述談及研究，不能當成本期查研。
- 4573a09b 等候 local_inference 後完成 activity。冬夜星圖 continue、purpose=create、draft=false，問題文字不同，正式回執為 idea，沒有新增作品。
- 兩角當日分別休息 2 輪、構思 2 輪，最近保存仍為 98a52485／be6185b7。20:00 由原排程續接 beedc090／d8627c42，每角只有 1 筆 queued，errors 空。後續自然創作、實際採用或婉拒、正式到期通知與長期趨勢仍待觀察。

## P1、P2、P3、P8 原始事件與讀回

六筆均只完成 choose，工具 0、文獻查詢空、draft=false。歷史未記錄當輪完整可用工具清單，不能推斷工具停用。改後由 author 記錄可用工具名，life_actions 分離本期與歷史，exploration 連結同題的上次工作並比較提問文字。理由與回顧只是作者自述。

| 時間 | 角色／工作 | 結案與證據 |
| --- | --- | --- |
| 28 日 09:00 | Kuro ebbc3bb7 | rest_today，回覆 62934664。舊版標記研究目的未確認，新版列休息及交流。 |
| 28 日 09:00 | Yuki 5726d442 | 延續冬夜星圖，構思星圖場景、另有分享。 |
| 28 日 14:00 | Yuki 591ca1b3 | 比較尋寶和解謎玩法、另有分享，沒有遊戲稿。 |
| 28 日 20:00 | Yuki 7b0f81a6 | 構思起點星，無交流或工具，時間意向無效後沿原排程。 |
| 29 日 09:00 | Yuki 45575570 | 轉向神話與雲層的關聯，純構思。四次問題文字均有變化，沒有新稿或查研回執。 |
| 29 日 09:00 | Kuro 9d50c55a | 自選休息。自述剛讀檔並遇攔截，當期沒有相符回執，無法證明歷史事件造成休息。 |

- P2 12/27 14:00 c65ddddf、14:30 69704acd 各一次成功讀檔、兩次 no_progress_finish_task 未派送。Kuro 另有 private_context 限制。去重沿同 job／step checkpoint，下一輪重建。personal_turn、author 將大小寫與分隔符視為同一讀取，無關寫入不清除該讀取，同檔成功修改或版本衝突可重讀。隔離 one → 攔重 → append → onetwo，跨輪仍可讀。舊錯誤留在查核頁，未帶入自主工作當輪。
- P3 12/27 Kuro 09:00 98a52485、Yuki 20:00 be6185b7 均有 write、save，正式 revision 各一份，檔案 digest 讀回一致。兩角累計各 24、37 版。Yuki 同題 dde27f2e 最近稿沒有引用，無法由標題確認可玩性。隔離案例主動選 create + draft，原保存入口重放同稿只留一版。七星從第一格起每回合走一或二格、先恰抵第七格勝，續稿增加超過終點退回原位。另以合成選擇與真 9B 生成兩版 861／1498 字，均可讀回，第二版 changed。未放入正式作品。
- P8 13:50 正式 life 比較，今日未完，今日／昨日同期兩角各 1／1 輪。近七日／前七日同時刻 Kuro 19／13 輪、保存 13／9，Yuki 27／19 輪、保存 15／19。分類可重疊，按當地日界，活動比較數字可回到該欄最近工作。最近活動與最近保存分列。未以 completed 或作品標題計入創作。

## P4、P5 成長與交流

- store、runtime 沿用按工作授權的 growth。正式 profile 每角 3 個適用工作，0 個允許更新，0 版。探索、群聊不更新。隔離測試含無效提案、發表 v1、下一輪讀取與表達差異、重複及過期、還原原始 v2、恢復 v1 內容為 v3，另一角仍 v0。local lab 排除成長內容時 selfVersion=0。
- life_social 正式 6 串 7 封，1 串有回覆、5 串尚無回覆。三筆 peer_cue=queued 只證明排入。歷史沒有 letterContext，只有 62934664 → ebbc3bb7 可由回覆佐證。新 letterContext 只標記本輪提供給接收角色的來信，不能推定已讀、同意或採用。join 要有本人的成功非重播工具回執。隔離驗過提供後仍休息、延後、婉拒原因、接受、雙方參與和完成，重播未重複派工。角色與成長、活動回執分別呈現。

## P6 通知

- Qt 舊日誌 10:33:10、10:33:15、10:33:20、11:02:00 均 TimeoutError。舊 Core ebc3d011… 在 10:33:21 三次及 11:02:01 一次於回 200 時 WinError 10053，後續又嘗試 503。舊記錄缺 route 與關聯 ID，無法逐一配對或確定延遲根因。
- 正式 ScheduleStore mode=ro + query_only，schema 5，12/29 到期 **0**，全庫 1 筆 dismissed、7 筆 audit，末筆 9/12 UTC，當日無 claimed。依 Qt 順序與無取件紀錄，四次均定位在 claim 尚未取件，無可對應通知 ID。無持久化漏送證據，無從反推歷史實際顯示。換版前後兩角 notifications 均空。
- qt_notifications、Core schedule_notifications／schedule_api／api_server 改空輪詢先讀、免額外 tick、分段診斷、斷線不二次回覆。authorize 回覆遺失且尚未排 UI 時撤銷同 lease，ack 僅補同回執，顯示未知不重播。隔離 Qt worker → Core HTTP → SQLite → 模擬系統匣，正常及遺失回覆皆顯示一次、delivered 一筆。未人工 claim 正式提醒。

## P7 語音

- 12/28 17:38 request c5688b5c、speech 575140d3，郵件工具成功，文字 573 字。primary 缺語音，補寫含獨立網址，移除後全形百分號誤判缺兩個關鍵值，停在 Central 之前。speech_presentation 統一數值格式、speech_recovery 記錄二次失敗與避免同句重寫。原失敗回執離線回放一次補寫，缺值 0，semantic_unverified，未宣稱已驗語意。隔離工具各一次、模擬 Central WAV 與 Pet ACK 一次，另驗靜音 Electron 播完。
- 13:50–13:51 正式 Qt previewVoiceControls 固定日文問候，Central Voice 各回 kuro／yuki identity，兩個 Pet 各一次 starting → playing → ended，instance 未換、音量 10、revision 0，health 均回試聽播放完成。未用私人文字試播，未聽驗。正式工具對話端到端仍待自然使用。

## 回歸與回退

- 全部測試透過 ProjectTestTemp，無正式角色派工。Python 整合 383 項、381 通過、2 略過，exit 0。原首輪 11 個選用案例中補跑 5 個真 9B、3 個既有 Docker、1 個正式作品唯讀。另以 12/26 前後備份的記憶體副本及 9B 補驗第 10 個，1/1 通過。唯一保留是 test_public，避免外網查詢，改驗離線 web 與 Qt 發布 50/50。另加 9B 兩版草稿 1 項，去重共 **433 通過、1 略過**。Node 14/14，TypeScript check、簽章重建、Qt offscreen DOM 9/9、git diff --check 通過。DOM 驗的是隔離視窗，未操作正式使用者畫面。
- 測試定位於 tests/test_life_progress.py、test_growth_status.py、test_life_v3.py、life_panel_v3.test.cjs、life_surface.py、test_g5_desktop.py、test_g8_runtime.py、test_schedule_notifications.py、test_speech_pipeline_v3.py。短期測試目錄前綴 27918b71、ac25b1fb、80883e6b、e64b6dc3、c9e428f7。
- 回退點 `local_state/rollback/ky-p18-20261229/receipt.json`。核對目前 boot、18 個檔案 new SHA-256、WIP 和備份 old SHA-256；有其他變更就停。閒置時只回復清單內同路徑檔案及原 pin，保留舊 bundle a5f01d64…、資料庫與工作紀錄。舊檔代入 runtime_revision 已重算出 c544b9615438a5b7。驗舊簽章後用 kuro.cmd restart --expected-boot 加當時 boot，讀 status、life 與通知確認。未實施回退。
