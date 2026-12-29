# Kuro／Yuki Core P0～P10 整合驗收

2026-12-29（台北）｜[工程計畫](Kuro-Yuki-Core-P0-P17-20261229.md)｜桌寵 main `770ce94ff2fc613170f8b1e4b7c8b330784f5f10`

**本輪完成來源整合與隔離驗收。沒有正式換版。** 正式資料、設定、pin、服務和排程未切換，未 commit 或 push。前輪 `f91e28a0014c60b3` 只作歷史識別。本輪未用正式兩角或真實信件驗收。直接從 checkout 匯入的程序將來可能自然載入修改。P11～17 未動。

## P0 與協作

- 本機驗證目錄 `C:/work/engineering/desktop-agent-runtime/verification/ky-core-20261229/` 存放 `status.txt`、`hash.json`（951 個檔案）、`before/`（34 個既有檔）、`after.json`、`rollback.patch`。月曆 patch 另有 Core 改前指紋 `3a0e33c879e9`。現場 35 項為原 33 項、計畫與 `memories/` 目錄，未展開私人內容。計畫提到的 Engineering Audit 檔在 checkout 缺席，逐項依計畫、P0 原檔和測試回放。
- 同時最多主整合者加三人。Core 組順序處理 P1／5／6，前端組獨佔 `workspace.ts` 和 P3／8 焦點。另一槽依次做 P8 數值、P10、P9。整合者負責 P0／4／7、共用 `qt_controller.py`、實機隔離入口、建置及回退。另以唯讀審查找出跨系列重派，由原 Core 組修正。該組結束後整合者接手通知 SQL 效能修正。前端與 Core 各寫獨立檔。期間一次來源變動被建置工具攔下，等寫入完成後重建。無同時覆寫。
- 原 33 項仍全數可見。其中 10 項疊加本輪差異，餘 23 項指紋一致。原 mcpp 四項中只增修 `tool_executor.py`，原 discovery、manager 和測試未覆寫。Qt pin、原通知消費者、前輪驗收保持原樣。沒有新增權威庫、服務、排程、人格授權或強制工作。所有數字來自同機合成資料或另標來源。

## P1、P5、P6　提醒與行事曆

- P1 沿用 delivery ID、rule、租約及稽核。改標題或備註保留原回執。審查另重現「這次及以後」拆分問題，補 6 案時 4 敗 1 錯，修後全過。同時段同規則在原交易移交子系列，授權前立即讀到新標題，顯示後舊 ID 可 ACK，已送達、稍後提醒及重啟不重派。改時間另建派送。取消、授權前逾時、授權後未知、丟失 authorize／ACK 回覆、競爭領取、拒絕陳舊 revision 均有覆蓋。無法確認已顯示的結果不當作尚未派送。
- 依到期時間降序、ID 升序續頁。101 筆同時到期，Qt WebEngine「今天」展開提醒，點「載入較早提醒」經 owner bridge、Qt broker、controller 和隔離 Core HTTP，100 → 101 筆，末頁按鈕消失。另以 Web calendar 讀回相同 ID、revision 和 cursor，無租約外露。已開頁面刷新會重讀已展開頁，以便取得最新狀態。
- 初版全表 JOIN 在萬筆樣本反而變慢。最終先取當頁 101 筆再 JOIN。相同 DB 與 P0 原讀取交錯各 20 次，比對首 100 列與偏好相同。中位數 14.49 → 12.95 ms，p95 16.35 → 15.72 ms。另翻 100 頁共 10,000 個唯一 ID。
- P5 沿現有 cursor、generation 及交易，僅展開範圍內的工作。暖閒置重判到期、靜音、結束與租約。重啟、時鐘倒退或世代改變重新判定。跨日、DST、例外、延後、靜音結束、租約與重建對帳通過。世代變動時仍有 SQL 掃描與規則解析。
- P6 沿原 token、交易和 cache.project，處理新增、日期變動、取消、例外移動、視窗進出、提醒設定、映射轉移、完成及 snooze。與全建比較，投影失敗可回滾並保留原 token，410 走原全建。空增量兩次寫入為原同步進度，仍讀取視窗、系列及綁定。私有 `projectionConfig` 放在既有 state，舊版忽略，未改 schema。

每格為 SQL trace 次數／total_changes／毫秒，左為 P0，右為整合版。單次暖測含 trigger，不推論固定延遲。Google API 使用替身。

|筆數|空步進|閒置 tick|通知清單|Google 空增量|
|---:|---|---|---|---|
|0|3/0/2.53 → 3/0/3.22|4/0/2.67 → 4/0/3.95|3/0/4.29 → 3/0/2.59|12/2/60.85 → 12/2/45.25|
|100|203/100/5.58 → 3/0/3.56|304/0/13.30 → 4/0/3.30|103/0/6.17 → 3/0/5.88|612/202/90.36 → 12/2/51.74|
|1,000|2003/1000/25.03 → 3/0/4.13|3004/0/121.26 → 4/0/5.05|103/0/8.23 → 3/0/7.38|6012/2002/235.94 → 12/2/35.93|
|10,000|20003/10000/260.47 → 3/0/16.02|30004/0/1087.13 → 4/0/18.73|103/0/15.17 → 3/0/13.38|60012/20002/1868.32 → 12/2/132.86|

## P2　Mail 外部交接

本輪由獨立 Mail 工作組完成，整合審查已核對該專案的差異與驗收文件，見 `C:\GPT_MCPtool\mail_service\P2-acceptance.md`。基線 `8396ea6`，磁碟 revision `a5ba42d8990f3c38`。28/28，0 skip，`git diff --check` 及隔離 Core `read_mail_work` 通過。第 13／501／1001 封可送達。單封正文未知、404、畸形 metadata 不阻斷其他信件。partial 可重試，全域認證、限流或整頁失敗保留舊 work。1,001 封合成樣本首次 1,005 次模擬讀取，原樣重跑 1 次。v1 交接上限 500 項／2 MiB，超量保留缺口，候選掃描不受此截斷。真 Gmail 延遲與配額未驗，新程序可能自然載入。桌寵整合者未操作 Mail，測試數另計。

## P3、P8 焦點　Qt 對話讀取

沿用既有 gateway、receipt、revision、unchanged 與歷史頁。新舊 ASGI 路徑同一合成對話，各跑首讀、三次等待及完成。舊路徑共 5 請求，新路徑共 6 請求，含終態查詢及補讀。成本為回應 bytes 與累計耗時，不含使用者手動讀取舊頁。

|輪數|舊 bytes → 新 bytes|舊 ms → 新 ms|
|---:|---:|---:|
|1|67,401 → 14,292|59.04 → 27.36|
|100|7,433,542 → 534,188|196.30 → 35.72|
|1,000|60,992,788 → 534,373|1,705.56 → 40.14|

- 真實 Qt HTTP client 接臨時 loopback gateway，舊 12,197,417 bytes 命中 10 MiB 上限，60 則首讀 532,652 bytes，前後頁邊界及完成回執正確。ASGI 補查其餘 33 頁，17,420,665 bytes／781.81 ms，逐一核對 2,000 則及 1,000 個工具回執。待回覆 231 bytes／次，unchanged 369 bytes。單則過大仍明示失敗。
- 真實 Qt WebEngine 搭合成 workspace 回覆，點「載入較早訊息」，確認聊天順序及 MCP「目前對話的執行紀錄」保留兩頁工具。另以 TypeScript owner／可控 transport 跑切角、重連、跨頁、舊回應、pending → terminal、補讀失敗或 unchanged、未知請求、清除與下一則送出。沒有自動重送。
- 語音焦點把請求中與 current 已確認分開。回覆逾時先讀 status，已送達不重送，未送達才重試。固定焦點保留，切角後的舊回應失效。測試涵蓋狀態轉移，無正式播放。

## P4、P7、P8 數值

- P4 在 Windows 綁四個真實本機 listener，HTTP 和版本判定用替身。各 10 輪，健康檢查 netstat 60 → 0 次，鎖內中位數 616.416 → 0.898 ms，最大 746.645 → 2.383 ms。狀態讀取 30 → 0 次，中位數 274.618 → 0.820 ms，最大 320.261 → 16.703 ms。原生 IPv4／IPv6 表僅同輪共用，失敗可退回 netstat，修復前重查。多 PID、未知占用、程序替換和停用均測過，舊 TTS 停止路徑不再按埠殺外部程序。
- P7 沿用 ToolPolicy 的 load_default、digest、check、check_defaults，於 executor 合併同一同步階段重驗，不跨 yield、核准或連線快取許可。20 次隔離讀取均只送一次，policy 載入 140 → 60，executor schema 驗證 80 → 60，約 156 → 113 ms。另計 MCP peer 的 schema 防線，未拿掉。修前核准中及連線後換成另一個合法值會送出，修後送出 0 次。政策變更、拒絕、引數異動、連線後攔截、最終 guard 才 reserve、原 key 查回、未知結果與程序中斷不重派均有驗證。實際本機 stdio 經隔離 Core HTTP 跑核准與回覆遺失鏈，未連正式工具。
- P8 正規化中日價格、停損、停利、幣別前後綴、全形數字與百分比。9 正 10 反 × recovery／required anchor，原 17/38，錯拒 14、錯放 7，新 38/38，正例不補寫。包含停利 108／利確、USD 108／108 米ドル、錯幣、漏值、角色互換。單程序合成測試約 143 → 122 ms，無 TTS 或人工聽驗。

## P9　自主回執

改前回放 4 案有 7 個子失敗和 1 個錯誤。修後新增 5 案及原生活路徑均通過。接收方才能看見 `providedTo` 的工作，僅表示提供上下文。雙方可追查 `responses` 的 later、accept，未因此推定採用。參與須有本人本輪成功動作，重播、失敗及未知不算。Qt 隔離畫面核對提供、回應與參與分列。改檔無稿、純計算、查研、已驗產物、保存 revision、重播與失敗分開，同輪多類各算一次，仍可休息、等待、拒絕及純構思。

10 點選 18 點事件仍保留 14 點基準，改期至 12 點後由事件先喚醒，取消後回 14 點，nextJob 不變。意向保存當時版本與時間，實際排程讀原 owner，無新增排程。代價是多讀 write.intent 與回覆陣列，舊事件缺版本時無法反推原訂時間。

## P10　記憶排序

`bench_memory_plan_ranking --before` 從 770ce94 讀出 P0 無 WIP 的三個原模組至 temp，在獨立程序以原 `list_character_memories` 完整走原候選截斷與 pack。RRF 在舊版 pack 前融合。新版另程序跑同一 fixture。未以新候選的 raw 重排冒充原版。每題 1 次預熱、5 次暖讀，p95 為毫秒。每格依序列出首位命中題數、前五名命中題數、首位錯誤題數和 p95。斜線分隔兩個命中數，分母均為該列題數。例如 SQL 原版 9 題中首位答對 3 題，前五名含正解 5 題。

|路徑|P0 真實原入口|RRF|採用版|
|---|---|---|---|
|SQL 9 題|3/5，6，30.603|4/9，5，35.517|9/9，0，28.392|
|索引失效 9 題|2/5，7，2.291|3/9，6，2.329|9/9，0，2.943|
|高分同義詞 1 題|0/1，1，30.237|0/1，1，31.574|1/1，0，30.109|

各路不合格來源 0。保留資格、時間與專案範圍，取詞覆蓋率與 cosine 較大值，再依覆蓋、scope_priority、memory_types、原分數及 ID 排序。高分同義詞勝過弱字面重疊。另驗明確歷史、過時事實、同詞偏好、無向量、同分截斷、零預算、首筆過長及降級。預算沿用內容 token 估計。降級成本略增，樣本小，不能外推到真實語料。向量對照為合成向量。中間擴充回歸曾讀取現有本機 pinned ONNX，未變更模型或啟動共用推論服務，最終回歸將 encoder／reranker 指向隔離空目錄。

## 檔案與重現

本輪 27 個程式／前端檔、17 個測試／量測檔，加本文件。完整相對路徑和 SHA-256 見驗證目錄 `after.json`。下列名稱按目錄列出。

|目錄|本輪檔案|
|---|---|
|kuro_core|schedule_store.py、schedule_notifications.py、schedule_api.py、calendar_service.py、calendar_store.py|
|kuro_launcher|qt_controller.py、qt_control.py、runtime_health.py、utils.py、qt_web_adapter.py、qt_web_protocol.py、qt_workspace.py|
|Open-LLM-VTuber/src/open_llm_vtuber|character_memory_manager.py、character_memory_sql_index.py、character_memory_retriever.py、conversations/speech_presentation.py、mcpp/tool_executor.py|
|上述 agent_workspace|gateway.py、web_calendar.py、life_actions.py、life_social.py、life_time.py、web_health.py|
|devtools/original-git-web-host-20261010/frontend|work-panel-calendar.patch、src/owner-bridge.ts、src/workspace.ts、src/life-panel.ts|
|Open-LLM-VTuber/tests|test_tool_policy_round.py、test_memory_plan_ranking.py、bench_memory_plan_ranking.py|
|tests|test_schedule_notifications.py、test_web_notification_commands.py、test_calendar_deltas.py、schedule_cost_probe.py、listener_cost.py、test_listener_snapshot.py、test_qt_workspace_pages.py、test_speech_numeric_roles.py、test_life_receipt_facets.py、life_surface.py、calendar_month.test.cjs、qt_web_frontend.test.cjs、qt_workspace_pages.test.cjs、life_receipt_facets.test.cjs|

驗證目錄 `commands.txt` 保存本機重現命令。由根目錄用 ProjectTestTemp 分次執行，Python 使用 `envs/kuro-llm310/python.exe -B -X utf8`。早期 Core 前測發現原測試指定根目錄，該次 TemporaryDirectory 已自行清理，入口已修正。早期子程序相對 PYTHONPATH 導致匯入失敗，改用絕對路徑重跑。下列短碼對應 `temp/run-<前綴>*/`，暫存受清理政策管理。

|驗證|結果與證據|
|---|---|
|Python 受影響整合|062b828a，708 項中 696 過、12 跳過，295.923 s。be442d54 補實際 Qt socket、Core stdio、重載與未知結果 4/4，53.068 s。合計 700 過、12 跳過、0 敗。最終清單 SQL 更動後 2fdb4930 重跑 129/129，88.533 s，不重計。均 exit 0|
|前端與 Qt|5840b0b2，npm run check、Vite owner 建置與驗簽、Node 9 檔 83/83、life_surface.py --core 離屏 18/18，exit 0。隔離 fingerprint `dc151e8af75249b0f71c9497aa20527b39095e281bc111fe8bd141f307c66a07`，productionAdoption=false|
|成本及反例|Core 824ac498 → 40e0e8cf。通知交錯量測 cf287bea。P1 拆分 3c9665a1 → b222ce39。P7 e8da7d86 → 062b828a。P8 數值 23e9319b → 26012234。P9 41db92e1 → b93b02c2。P10 b1b7fdfa|

### 跳過、失敗與驗收邊界

- 12 項選配測試包含 6 項 Ollama／私人時段回放、3 項 Docker、1 項公開網路與 stdio、1 項真實既有修訂、1 項外部 parser stdio。分別以隔離雙角工作與信件、實驗回執及重播、合成來源、暫存修訂、parser handoff 契約及本機 Core stdio 補驗。實際模型品質、Docker 執行、網路及外部服務仍未驗。
- 正式 pin 的來源一致性初跑 1 項不符，因正式月曆 patch 仍為舊版。預設檢查保留，未切 pin。建置由原 builder 將 ASSETS 僅指向當次 temp，驗 lineage、manifest、簽章及 CSP。前端測試以 `KURO_TEST_STAGED_OWNER=1` 明確驗隔離包。正式採用仍未驗。
- 離屏 D3D 初跑出現 context lost，改用 `QT_QUICK_BACKEND=software`。仍有 GLES 初始化訊息，另驗月曆、工具畫面各自有非空且不同的像素內容。無實體桌面、音訊、自然排程或正式長時間運行驗收。UI 列表、通知回執及使用者採用各自獨立。

## 回復

`git diff --check` 與 `git apply --check` 均通過。驗證目錄 `rollback.patch` 是由本輪 44 個檔案回到 P0 的正向修補檔，SHA-256 `18d2f62260d48bd06b62f8ec000d4b869224aae6d0af02c55beb4313a1abe54a`。9ac5fb07 在 Git 主庫外的 temp 隔離視圖套用，32 個原檔逐檔比對相同（正規化行尾），12 個新增檔僅在副本消失。實際需要回復時，先對照 after.json 和當時工作，再從桌寵根目錄對該檔執行 `git apply --check`，符合才 `git apply`。若有後續編輯逐段合併，保留其他 WIP 及此證據。本輪未切換正式 DB、pin 或排程。這份差異檔只涵蓋桌寵。若要一併撤回 Mail 原始碼，另依 P2-acceptance.md 處理，並檢查直接讀取原始碼的程序是否已自然載入。
