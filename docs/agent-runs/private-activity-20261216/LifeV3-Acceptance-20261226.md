# 自主生活 v3 桌寵換版與驗收

2026-12-26，台北時間。對應 [v3 計畫](Autonomous-Life-v3-20261226.md)。本機去識別化收據放在 `C:/work/engineering/desktop-agent-runtime/verification/20261226-life-v3-integration/`，以下簡稱驗收目錄。只列角色代碼、操作識別、狀態、計數與雜湊，不保存信件、原稿內容或工具原始回覆。

## 整合範圍

- 基線為 `b271dddd0ff714909ac650551901df6c2d806ec0` 加工作目錄變更。P0 提供個人工具、相對位址、結果分類，P1 提供喚醒、預算、模型診斷及 Ollama。P2–P5 沿 Workspace → Journal → life → author / PersonalTurn → 原工具 → complete → advance。只有既有排程能派發工作。
- 選題和寫作使用同一角色的 `revision_reference`。整理含 append，報時不構成研究證據。工具的未送出、已失敗、結果未知、重複中止與成功分開保留。經歷由舊步驟與回執投影，反思與創作不升格為主人事實。沿 Companion 召回與 pet-activity 顯示。
- 對方在自己的工作選擇是否回應。另一次無工具推論只看作者、行動及已通過檢查的信件。可另起主題，無回應不堵塞新信。接受、參與、雙方確認完成各有獨立回執。參與需有實際工具證據，行動與共同題目的關聯仍依角色自述。
- Qt owner 位在 `devtools/original-git-web-host-20261010/frontend`。網站有獨立前端。桌面介面只更動生活卡、研究詳情與正式 pin。私人站由網站工作另行發版。未變更 Gateway、3D 或角色設定，未對外發訊息。

## 隔離與實機

使用 ProjectTestTemp.ps1、專案 envs/kuro-llm310/python.exe -B -X utf8、PYTHONPATH 含根目錄、tests、Open-LLM-VTuber/src 與其 tests。以下均由專案根執行，資料與快取在獨立 temp/run-* 下。

```text
python -m unittest test_agent_workspace test_autonomous_life test_private_activity test_local_lab test_web_health test_web_work test_life_v3 test_life_v3_wake test_personal_tool_contract
python -m unittest test_qt_owner_publish test_qt_workspace
node --test tests/life_panel_v3.test.cjs
npm.cmd --prefix ./devtools/original-git-web-host-20261010/frontend run check
python tests/life_surface.py <candidate.json>
```

- 首輪整合 145 項，138 通過、7 跳過。涵蓋舊資料、故障與重啟、兩角同時到期、真實 stdio 隔離目錄、跨角拒絕、無稿、回顧、交流、31 天無聊天模擬（62 條不同後繼、兩筆待執行）。正式既有原稿加開 `KURO_LAB_READ_EXISTING=1` 執行 `test_personal_tool_contract.PersonalToolContract.test_existing_revisions_read_only`，兩角唯讀通過。
- `KURO_LIFE_V3_OLLAMA=1`、`KURO_LIFE_V3_TAG=qwen3.5:9b-q4_K_M` 執行 `test_life_v3.LocalGrammar.test_real_v3_grammar` 通過。9B 思考關閉，實際選 rest，用量 1750 / 101，測試 10.644 秒。僅隔離 Journal，沒有手動派送正式工作。
- Qt Python 14 項、Node 1 項及 TypeScript 檢查通過。離屏試跑出現 GPU 訊息，移除覆寫後用原生 Qt 跑簽署包，`qt-native-dom.json` 六項通過（含隔離喚醒一次）。正式驗收只做讀取。
- 補測 `test_life_v3.LocalGrammar.test_real_two_letter_bodies`，控制動作採合成提問與回覆，兩封內文由兩角各自的 9B 產生。初次未發布，原因未保留。診斷重跑三次有兩次未發布，分別見段落換行與敏感格式攔截，失敗清理另遇一次 WinError 32。修正短段落提示、換行格式與跨行敏感詞防護後，三次皆通過，字數分別 63/59、70/91、96/75。沒有放寬敏感詞、空信或來源限制。保留拒絕發表的可能。

## 簽章與正式採用

`build_owner_bundle.py` 建置簽署並以 VerifiedOwnerBundle 驗證，更新 `kuro_launcher/qt_web_release.py` 後執行 `--verify --release`。驗收目錄 `candidate.json`、`release.json` 記錄 5 個資產、releaseVerified=true。舊 pin `4cb5c61db330a8ba2599af172246e562bdaa80cdccb648b6d41e8fc81b0519e5`，新 pin `a5f01d64c728137d49611d9a3f20baf78d46463c667561e3b8953a00b2c1ad93`，manifest SHA-256 `4039366ef16f3e114f8b520dc29957ff821a33275ae36f2da50ae78a0be9b9b3`。

換版前 `before-*`、`preflight-db.json` 無執行中或未知步驟。13:51 由 `kuro.cmd restart --expected-boot <原 boot> --json` 執行，操作 `e125befaa3ed48e986d469b7dc269cca`。13:52 `restart-status.json` 與獨立 `after-status.json` 取得新 boot，五項檢查及聊天握手通過。原隱藏狀態經 `kuro.cmd hide --json` 恢復。Launcher 管理的 Bridge、Mail 隨原生命週期重啟。

| 讀回 | 換版前 | 13:52 |
| --- | --- | --- |
| boot | d8270de8991c45b1866aecc237b9aef8 | 96a0c198d50d4bab99574188632445cb |
| revision | db1fd721e0dc2479 | 1c4d41047c235124 |
| Qt / Conversation / Core / Pet PID | 33168 / 3580 / 26136 / 53420 | 36372 / 40844 / 50400 / 32180 |

`after-work.json` 透過現有 gateway/desktop.mjs 呼叫正式 ai.roles、ai.workRead。兩角的 v3 五欄依序為 life.history、最近已結束詳情、目前詳情、library 活動列、revision 的 experience。兩角均有 sharedLife 陣列。聊天 GPT-6.3 Astra，生活 9B 思考 off、各 500000 tokens，設定版本 5 / 4。原 14:00 兩筆 ID 保持不變。

## 回退

本機忽略目錄 `local_state/rollback/life-v3-20261226/` 保存換版前 SQLite 線上備份、設定、policy、舊 pin 與基線 source。基線為 Git 內容經 checkout filters 輸出，不保證與先前程序逐位元相同。舊簽署包保留。若需回退，先核對原操作、活動與未決回執，另存最新資料，僅還原本次程式與對應 pin，驗簽後由同一 Launcher 依當下 boot 換版。舊版對無稿 activity 的理解有限，須核對相容性，禁止以舊庫覆蓋新活動或重派未知工作。

## 14:00 自然排程與第二次採用

`initial-receipts.json` 記錄 13:59:41 尚在排隊的兩筆原工作。原 Qt 隱藏，未從桌面或 API 喚醒。`start-receipts.json`、`natural-receipts.json`、`natural-work.json`、`natural-db.json` 的本機時間與後繼如下。

| 角色 | 14:00 原工作 | 自然完成 | 後繼與台北時間 |
| --- | --- | --- | --- |
| Kuro | 59a2e4f573314046b6ab12d5d765fd26 | 14:00:00–13，research / saved / partial | 98a52485f71b447e8739d83d0c259984，12/27 09:00 rest_until |
| Yuki | 68108ca03a2c40b69df513e8a46871f1 | 14:00:13–18，continue / activity / rest | 629346647dc645acaac606802e72275a，12/26 20:00 base |

- Kuro 沿用 09:01 model_unavailable 的原工作。選擇與寫作各 79.14、82.57 tokens/s，合計 81.16。新稿和前稿五字片段相似度 11.3%。讀取步驟跳過，沒有實際研究工具事件，詳情為 purpose_unconfirmed。Yuki 保留主題且選擇休息，80.31 tokens/s，無稿，read/write/save 都跳過。三次推論 context 16384，回執 size_vram = size = 6165301820。
- SQLite quick_check 通過，user_version 1。換版前 56 份歷史修訂逐筆相同，加 1 份新稿共 57 份，E 槽 SHA-256 與原回執全符。已關聯後繼 62 → 64，distinct 64。兩筆各有一個上游和一個下游。兩個新工作均 queued，未見 running、unknown。另存 `after-1400.sqlite3`，與換版前備份分開。
- 信件修正後整合 147 項，139 通過、8 跳過。14:00:47 等兩筆完成後按原 boot 換版，僅 Conversation 待採用。14:01:44 回執 `9801e34c4a4b44f7b0e07b7b35d8cd9c`。boot `1a5f67db09644b849878a8da0e881f6a`，revision `d32c65e54667cad7`，Qt / Conversation / Core / Pet PID 740 / 69024 / 65908 / 68876。見 `restart2-status.json`、`hide2.json`、`final-*.json`。11 個元件載入一致，兩角都 ready、idle、hidden，五處 experience 與兩筆後繼再讀一致。
- 整合審查透過已登入的 Edge 在正式站「AI Agent → 背景工作」讀取 14:00 兩角的真實工作詳情，Kuro 81.16、Yuki 80.31 tokens/s。切版期間曾出現 OFFLINE，最終版重載後恢復。14:13 換版後再次逐角讀回，Kuro 的回顧為「已保存新稿，目前證據不足以確認本期目的已達成。」Yuki 為「本期選擇休息，沒有產生新稿。」兩人的下一期與資料庫一致。
- 私人站 `https://lululab-site.vercel.app/workspace/ai` 已發布 `dpl_ETvPbTRzvh8fsawuibUYgCQEbFN5`，上版 `dpl_J4yJZjWV6sA61thchwZxRrtDCuuC`。367 項輸入僅 3 項 Agent 產品檔不同，網站測試 21/21。網站收據與回退注意事項見 `C:/work/engineering/lululab-site/verification/autonomous-life-v3-ipdrmh38/README.md`。其中未登入驗收的限制限於網站分工，後續由上述整合審查補驗。

## 模型對照

讀取 P1 的 `temp/run-6b6013766e7f4cb1a78663755725c988/p1-p6.json`，保留去識別化統計、來源雜湊與選項在 `p1-comparison.json`。v3_final 同一情境各一次，temperature 0、seed 42，依序為 Qwen3.5 9B 62.71、Gemma4 12B 73.39、Qwen3.8 latest 12.05、27B IQ3S 36.32、27B Q3KXL 32.34 tokens/s。五筆 HTTP 200、valid_wake=true。初次 9B 的 valid_wake=false 也保留。Q3KXL context 8192，其餘 16384。這是 P1 的單次比較，無法據此決定長期品質或更換模型。

## 14:00 敘述溯源與修正

使用者在正式消費端發現 Kuro 把人類提問、檔案受阻寫成當期經歷，Yuki 將牆面光影寫成感知。回查 `natural-receipts.json`、`provenance.json` 及原 owner。

1. 兩角當期工具陣列皆空，沒有本次檔案操作失敗、實體感知或人工輸入的證據。Kuro 另有系統成功保存修訂，沒有模型讀檔事件。此判定限本期輸入鏈，未查閱使用者的私人聊天史。
2. 同題舊稿與近期理由已有相似敘述。Kuro 前一期未呼叫工具，更早期曾有 read_personal_file 的 tool_error 及重複中止。Yuki 之前的休息理由與作品也含牆面描寫。溯源收據 i=0 代表本期，i=1 至 6 為前期。markers 的 0、3、4、7 分別記錄主人稱呼、近期語氣、檔案存取與牆面詞形的出現位置。詞形用於追查重疊，不作真偽判定。
3. runtime 的 local lab 清空 roleMemories、全域 traits 與對話 handoff。author 仍曾把自由理由、問題和回顧隨 JSON 放在 user 訊息，續稿另帶前稿全文。Ollama 的 user 是傳輸欄位。可確認有混入途徑，無原始推論逐字記錄可證明單一成因。
4. 現在依來源分流。實際當期動作由原工具回執取得，歷史回執各綁 job。聊天、下期決策與回顧只採決策欄位、可核對結果和結構化意向 reviewFocus。非創作續稿保留引文及 actorRelativePath，需要全文可依權限自行讀取。創作仍可帶前稿，標明僅屬作品。詳情另以 authoredNotes 保留未驗證原話，日誌和作品原文不改寫。
5. 隔離重播使用 `KURO_LIFE_V3_REPLAY=<上述回退目錄>` 與 `KURO_LIFE_V3_OLLAMA=1`，執行 `python -m unittest test_life_v3.LocalGrammar.test_receipts_do_not_promote_generated_prose test_life_v3.LocalGrammar.test_local_period_replay`。取前後 SQLite 備份建立記憶體副本，核對兩角 persona digest、9B 與思考設定，經原 Workspace 執行選擇與 Kuro 原決策續稿。工具攔在測試替身，沒有實際派送。另用不同主題的合成內容驗證創作和研究分流。
6. BasicMemoryAgent 由隔離聊天擷取真實 AGENT_NOTE_JSON，交本機 9B 自由回答並另作五項結構化核對。初測 Yuki 誤將同題前稿算為本期保存。修正題目修訂歸屬，增加 latestPeriod 與 saved、toolEvents 後相同判準通過。Kuro 有保存且未休息，Yuki 休息未保存。兩角皆判定無本期讀檔失敗、人類請託或環境觀察證據。重播選擇分別為 research 與 rest，工具事件 0 / 1（後者為隔離替身），Kuro 沿原選擇續寫的模型用量為 7617 / 324。重播回答不等於正式 GPT 聊天或未來自然輸出。

## 最終正式驗收與尚待觀察

14:12:14 換版前只有 Conversation 有差異。確認兩角 idle、沒有待決操作或未結算步驟，兩筆後繼均未到期。14:13:13 依原 boot 換版成功，操作 `8ff7f5db3f8044d2b04fc96aac31d69a`，隱藏操作 `8325caa05a994b57b451532bd45960c2`。以這組最新收據為準。

- `preflight3-db.json`、`restart3-status.json`、`hide3.json`、`verified-status.json`。boot `24b9ecb02c734bffa048585e6aaa5078`，revision `3a3f792d2c609582`，Qt / Conversation / Core / Pet PID 59476 / 19800 / 36024 / 53356。獨立 status 顯示 11 項 boot 與 disk 相符，adoption=aligned、restartRequired=false。Launcher / Qt bundle / Core / Conversation 分別為 ac76b9e3da605fdd、487dfe5de3c33ee5、6061f2b42fa9f892、a0ecb1f522654dc1。Core 的首次差異包含 P0 的工具回執。五項健康檢查、聊天連線、握手、角色與專案比對全通過。兩角 ready、idle、hidden，Qt 隱藏，兩角對話設定與換版前相符。
- `verified-work.json`。兩角 ai.workRead/life、detail、library、revision 的五處經歷欄皆存在，agreement、reviewVerified、notesIsolated 皆 true。回顧與步驟顯示、生命週期歷史、修訂一致。未驗證原話保留在詳情獨立欄位。已存文章仍是作者原文，不代表文中事件發生。
- `verified-receipts.json`、`verified-db.json`、`unchanged-steps.json`。14:00 原工作各步、用量與後繼仍與自然完成時相同。正式 SQLite quick_check=ok，64 份已完成自主工作共 256 筆步驟結果與 14:00 後備份逐筆一致。兩條後繼、57 份原稿、兩個設定檔及 policy 均通過核對。三版後端來源雜湊見 source.json、source2.json、source3.json。第二版相應來源另存於回退目錄 second/。
- `tests.json` 保存執行目錄、測試日誌雜湊與結果。最終整合 149 項，140 通過、9 跳過，退出碼 0。另啟用真實 v3 grammar、雙向信件及既有原稿唯讀 3 項，12.182 秒通過。前述案例重播與合成測試合計 2 項，30.204 秒通過，合成項與整合清單重疊。其餘可選 Docker、公開網路、舊版研究室 smoke 與長上下文寫作／審查未在這批整合另啟用。
- 14:00 自然工作發生在後續兩次修正前。修正後已驗證正式回讀、隔離 9B、聊天資料入口，尚未自然觀察下一輪、跨日雙向交流或滿月。兩角 sharedLife 目前為空。未向正式 GPT 送聊天、未提前喚醒、未改正式模型，亦未新增排程。此次不 commit、不 push。
