# D｜桌寵語音介面 v1.1

**通知 A/B/C/E，主審已確認 v1.1。** 已驗證 owner Web 可讀 status、lookup，可寫 settings / policy / pin / unpin / stop / play / read，Web 寫入須傳 device="desktop"。Qt 可省略 device，變更 remote 時仍須指定 device。只有隨本機頁面移動的 focus 限 Qt。Web 換頁不呼叫 focus，不自動 pin，不播放音訊。A 依可信通道傳 local=False, owner=True，拒絕 args.source/local。Web 來源自動發言預設關閉，明確開 remote=true 後仍受模式、焦點、靜音限制。手動 play 視為 owner 主動單次指令，在所有模式可用，僅桌寵播放。ai.stop 只停工作，ai.voice stop 只停朗讀。使用 A 的 workspace-changed 讀回，非當前頁不變更焦點。D 接 workspace_turn_id。

A 與 E 請使用同一個 Runtime owner。D 在 open_llm_vtuber.agent_workspace.voice 匯出下列介面，傳入既有 DesktopSessions 實例 desktop。沿用 desktop.speech、desktop.playback、PrimaryConversationOutput、Central Voice，無新服務。

* A 在建立每次 PrimaryConversationOutput 後呼叫同步 bind_turn(desktop, output, *, actor, history, request, project="", source="local", kind="direct")。source 必須來自可信上下文，Web 用 "web"，本機 "qt" 或 "local"，自主 "proactive"。請帶同一個 output 到 single_conversation。勿把 Web 瀏覽設為 focus。若已有事件版本可傳 version= 整數。
* A 在 Runtime 授權後 await voice_call(desktop, args, *, local=False, owner=False, message=None)。ai.voice 預設 action="status"。ai.stop 只停工作。local=True 只來自可信 Qt。play 由 A 用 actor/history/message_id 核對並讀單則已保存 assistant 文字，傳 message=該字串，禁止轉傳 client text。回值為 dict，由 A 包 envelope。local=False, owner=True 為已驗證 owner Web，不冒充 Qt。
* A 在任務狀態變化時同步 notify(desktop, *, actor, history, task, version, status, project="", source="local", expires_at=None, read=False)。version 單調 int，expires_at 為 Unix 秒。含 running/completed/waiting/failed/resumed/cancelled，已讀或更新亦須通知。不接收模型自訂優先度。追問使用 voice_call action="lookup" + summary_id，回傳 items 含 actor/history/task/version/status。
* E 經 A 的 ai.voice 傳下表 args。停播請用 ai.voice action="stop"。不要以終止對話代替停播。

| action | args |
|---|---|
| status | 無，回傳 mode, device, remote, background_enabled, current, pinned, focus, active, policies, receipts, notifications, summaries |
| focus / pin | actor, history, project 選填。focus 追蹤目前頁，pin 固定 |
| unpin | 回復 current |
| settings | mode=daily/focus/study/game/dnd/remote，remote=bool 需 device="desktop"，background_enabled=bool，urgent_tasks 或 watched_tasks 為 task id 字串陣列 |
| policy | project 或 actor + history，foreground/background 各為 full/summary/notify/mute，reset=true 清除 |
| stop | request 可指定 speech_request_id 或原 request，省略停目前發言 |
| play | actor, history, message_id，單次，不改設定 |
| read | task, version |
| lookup | summary_id |

焦點物件為 {actor,history,project} 或 null。active 為單一 receipt 或 null。receipt 包含 actor, history, request, speech_request_id, source, mode, decision, reason, status。status 值 queued/synthesized/sent/playing/played/interrupted/skipped/failed/unconfirmed。play 非同步回傳 receipt，輪詢 status。設定異動回傳最新 status。以 Pet 分段 ACK 為準，無回執不能宣稱已聽到。若 A 的封裝、命名不同，由 A 做薄轉接。D 不改 A/E 檔案。

## D 交接與接線狀態

已驗證 A 的 read 順序修正。使用 WorkspaceTest 暫存 DB、ASGI transport、owner 通道重現，正確 task、version 搭配 device="different" 原先回 HTTP 400 INVALID_DEVICE 卻將 unread 改為 0。Gateway.voice 現先執行 validate_call，15:12 重測回 400 且 DB unread 維持 1，獨立測試 1/1 通過。

* 已核對 [A 的 Runtime 契約](contract.md) 與 [E 的 Qt 接點](qt.md)。Gateway.voice 用 ai.get.timeline.message_id 在相同 actor/history 選取 AI 回覆，傳 message 字串。ai.voice play 回 {receipt}，原 UUID 重送由 Gateway 的 requests 去重。Web 不收 TTS 音訊。只有目前 Qt 選取送 focus，workspace-changed 只觸發資料刷新。
* Turns.run 設 workspace_turn_id 後呼叫 bind_turn，policy 可為同步零參數函式，回傳 {foreground,background}。single_conversation 使用同 turn_id，先完成文字串流及存檔，語音工作另有可取消的子任務。Gateway 的本機新問題先 await before_question(desktop, actor, request)，僅收束已進語音階段的同一個舊回答。Gateway.close 在關閉 store 前 await shutdown(desktop)。ai-speak-signal 使用 proactive。既有 Workspace speak 仍走 present。
* 語音裝置偏好、固定對話、閱讀覆寫沿用 Gateway.store 的 preferences 鍵 ("voice","desktop")。本機選取、最近 100 筆回執、32 次摘要、待播片段僅在本次 Runtime 保留。Qt 關閉重連不會重播，程序重啟不復播或還原待播佇列。設定損毀時自動播放停用。可用 settings {device:"desktop",background_enabled:false} 暫停背景播報。
* 前景以固定或目前 actor/history 判定。裝置內對話覆寫、專案覆寫、A 的共用政策、原角色 Chat 設定依序取值。full 對應 Speech V3 detailed，summary 對應 summary。未設定時沿用原前景語音，背景對話靜音。notify 的一般回覆只出角標，任務合併播報。按專案 ID 設定，未從專案名稱猜測用途。原始發言、手動、緊急及工作播報仍經 Central Voice 的設定快照、合成鎖及播放鎖。
* 手動單則以已存的日文正文朗讀。其他語言可使用同角色、同歷史、相同正文摘要值對應的既有日文語音稿，限本次 Runtime 最近 32 則有稿回覆。重新通過 Speech V3 檢查後，以 summary 標示。原文不能直接朗讀又無可用稿時保留失敗或部分回執，不重跑模型、工具或翻譯。稿件不放入 status、歷史、日誌或跨角色 prompt。
* Workspace.publish → Gateway.notify_task → notify，以事件版本去重。合併窗 350 ms，優先順序為停播、使用者指定 urgent、直接／焦點／手動、watched、一般任務、自主。學習發言期間先累積，單獨 running 保留角標。模式及讀取狀態變化撤銷待播，未送出的合併稿若過期，只重建仍有效部分。報價類事件須由可信來源提供 version 與 expires_at，D 未接額外市場服務。
* 通知有 id/task、actor、history、project、source、version、status。舊工作沒有聊天 history 時用 ai.tasks {job:id}。摘要的 summary_id、speech_request_id 關聯播放結果。lookup 回 items 當時事件及 latest 目前狀態，可找 status=waiting。摘要播報只含狀態統計。自然語言追問由 consumer 選該次 summary_id，D 不把其他角色對話送給模型。
* 播放狀態由 PrimaryConversationOutput 綁定原 Pet 和片段，sent 不代表 played。中斷送 Pet interrupt-signal，不送 Qt 的整輪 interrupt。回執含 synthesized、sent、ended、interrupt_acks、stages、mode、focus、reason。ACK 缺失為 unconfirmed，不自動重送。heard="unknown" 保留真人聽感未驗證。

**A 可重跑**。single_conversation._turn_id 已限 32 位 hex 或標準帶連字號 UUID 字串；AsyncMock、None、UUID 物件及其他無效值回原 uuid.uuid4().hex。已在 test_workspace_voice.TurnIdentityTests 增加正反例。

**E/C 請注意跨角色 read。** Gateway 已加 actor 屬於任務的核對。ai.voice read 建議僅傳 action、device、task、version，略過 actor。E workspace.ts 的 speak 目前預設帶所看角色，若在 Yuki 畫面標記 Kuro 的工作，可能被拒 CONFLICT。可將 actor:t.identity?.actor 改為 actor:action==="read"?undefined:t.identity?.actor，確保序列化略過該欄。不要帶其他角色身分繞過 Qt check_scope。

## 2026-12-15 D 隔離驗證

15:13 使用專案 envs/kuro-llm310，合跑 241 項，通過 241、略過 0、exit 0，42.429 秒。包含 D 的 24 項 [test_workspace_voice](../../../tests/test_workspace_voice.py) 與原先失敗的 test_persona_journey.PersonaJourney.test_dialogue_across_profiles。後者與 UUID 正反例另單跑 2/2 通過，不重複加總。既有 test_multilingual_speech 補合成設定 projects_dir 並核對傳遞，test_g3_conversation 補錯歷史拒絕與正確歷史中斷。Ruff 檢查語音核心、D 新測試及舊檔錯誤類別通過，git diff --check 通過。測試仍見 websockets deprecation 及 stream_audio.py 模擬 WAV 的 ResourceWarning。

在 repo 根目錄重現合跑，使用臨時 History、偏好與任務資料，模擬模型和音訊，PersonaJourney 使用本機唯讀工具。

```powershell
$env:PYTHONPATH="$PWD;$PWD\tests;$PWD\Open-LLM-VTuber\src;$PWD\Open-LLM-VTuber\tests"
$env:PYTHONUTF8="1"
.\envs\kuro-llm310\python.exe -B -m unittest test_workspace_voice test_lululab_runtime test_desktop_speech_order test_presentation_receipts test_voice_control_consumer test_speech_vnext test_multilingual_speech test_first_speech_latency test_tts_reliability_phase1 test_agent_workspace test_desktop_agents test_concise_tool_speech test_speech_semantic_alignment test_g3_conversation test_persona_journey
```

| 情境 | 隔離結果 |
|---|---|
| P0 Web、重連、錯來源 | Web 文字和歷史完成，Pet 未收控制或音訊；舊版本和更換連線不重播 |
| P1 固定、手動、停播 | 保留課程，解除固定回目前對話；操作去重，停播保留完成的回答及記憶收尾，缺 ACK 未確認 |
| P2 朗讀政策 | 測過專案、對話覆寫與重設、手動播放、notify 角標、靜音零合成，完整朗讀語意沿用既有 Speech V3 測試 |
| P4 多工 | 跨角色互斥，指定緊急插播，勿擾保留手動，未固定切頁只送第一段，下一問收束既有語音，離線或失敗可繼續下一位 |
| P5 通知 | 6 完成、1 執行中、1 待決合併，lookup 定位待決工作；已讀、更版、過期和重建只保留有效部分 |

未部署，未操作正式 DB 或更新版本。真人聽感、正式 Electron 實體裝置、Web 到 Qt 的實際跨端操作留主審換版後驗收。正式驗收時記錄同一 request、speech_request_id、summary_id、任務終態、模式與焦點、各段 ACK 及聽到的內容，避免用模擬回執取代聽感。
