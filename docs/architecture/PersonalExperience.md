# 桌寵個人經歷與角色交接

在已選定的入口，一般近況會隨使用者訊息保存並進入既有 History 形成流程。Kuro 的識別是 kuro_01，Yuki 的識別是 yumi_01。兩者可讀取共同個人紀錄，各自保有角色背景與角色互動。Yuki 的 MCP 開關無須變更。

## 設定

Memory Core 操作者先為專屬 Host credential 配置 experience:append、records:read 及明確的角色／專案 grant。Host 從私有環境變數 `KURO_PERSONAL_EXPERIENCE_TOKEN` 取得 token。`KURO_PERSONAL_EXPERIENCE_CONFIG` 指向本機私有 JSON。未提供設定時，自動接收與中央召回皆關閉。已建立的 History 仍由原 owner 保存。

```json
{
  "api_url": "http://127.0.0.1:18765/api/v1",
  "capture": [
    {"character_id":"kuro_01","project_id":"example","grant_id":"62b7a09e-71b4-4bce-a2d2-b677603d506a"}
  ],
  "read": [
    {"character_id":"kuro_01","project_id":"example"},
    {"character_id":"yumi_01","project_id":"example"}
  ]
}
```

範例僅接收 Kuro 在 example 專案新收到的本人自述；兩角色可以取回中央有效版本。實際使用須選定對應範圍及起始時間，並使用自己的 grant UUID。移除 capture 即停止該範圍的新來源。移除 read 即停用該角色／專案的中央脈絡。Launcher 啟動時應繼承所選設定與專屬 Host credential。角色不持有 credential，client 僅連至字面 loopback 位址，停用代理及重新導向。

## 來源、恢復與更正

Windows 正式 Launcher 可在忽略版控的 `.env.local` 設定 `KURO_PERSONAL_EXPERIENCE_CONFIG` 與 `KURO_PERSONAL_EXPERIENCE_TOKEN_FILE` 的絕對路徑。後者是同一 Windows 使用者以現有 kuro_dpapi 保護的專屬 Host token。Launcher 讀取後移除環境中的 credential 設定，僅在啟動 LLM Host 時交接。Host 在初始化模型與工具前取走環境中的 token。正式 capture 規則應從 Core 複製完整 grant，包含 since、client_name 及 allowed_relations；接收當下依 since 判定。

以本機 `GET /launcher/status?experience_probe=true` 檢查真正 Host 的授權。它只讀取自己的 grant、每個已選組合的時間線第一筆及不存在的操作收據；結果提供 client 名稱、權限、兩端 grant 是否一致及各範圍的可見筆數，不回傳個人內容。

store_message 在接收當下綁定 grant 與穩定 turn 身分。對話歷史保留原文；.formation-pending/experience 保存原操作。Core 收據確認後才將結果寫入同角色 .formation-receipts。結果不明時，Host 先查原操作。來源、目標版本或權限不符時，保留可調查的工作。關閉互動視窗或切換角色不等於提交成功。

於 Open-LLM-VTuber 工作目錄，使用原服務的 Python 與相同私有設定：

```text
python -m open_llm_vtuber.personal_experience status
python -m open_llm_vtuber.personal_experience inventory ACTOR PROJECT
python -m open_llm_vtuber.personal_experience resume
python -m open_llm_vtuber.personal_experience reform-empty ACTOR HISTORY TURN EXPECTED_REVISION
python -m open_llm_vtuber.personal_experience reform-empty ACTOR HISTORY TURN EXPECTED_REVISION --same-event RECORD VERSION
```

resume 處理所有已選來源的待辦。reform-empty 對既有空結果進行有意的重新抽取，保留 source_event_id 並開啟下一個 formation_revision。已寫入的事件用更正流程。一般保存不需指定 ID；若在對話中要精確更正，可用「更正 record:<原 ID>@<原版本>：我昨天跟朋友吃的是南瓜麵。」其他明確操作為「補充同一事件」、「新進展」、「提出爭議」。中央必須事先允許對應 relation。未提供明確目標時，仍可用 Memory Core 原有候選／人工審核處理。

BasicMemoryAgent 在回答前讀取所選專案的中央資料、同 Host 待同步來源及既有角色脈絡。狀態偏好可共享讀取，applies_to_roles 控制角色適用性。明確的事件發生日使用 event_local_date。可詢問本月與半年回顧，或使用「關於『主題』」限定主題。時間線有 next_offset 時，本次脈絡只涵蓋目前取得的部分。ChatGPT 工具入口沒有每輪事件擷取能力。

## 既有內容與回滾

對話檔重新命名時，History owner 只為已選來源保留新舊檔名對照。原始 history/turn 仍作為證據身分，對照不含對話文字。查問「更正歷程」會引用有效事件的 corrects link 及指定歷史版本，平時讀取則只提供目前有效值。

若補充自述讓操作者能辨認先前省略主詞的來源，可用 --same-event 指定後來已確認的事件及版本。原 grant 須允許 same_event，兩份來源與兩次形成收據可供回查。目標事件保留其主體與進度，引用、假設與敏感來源維持排除。

inventory 唯讀統計上述角色、shared/user 與該專案的現存條目、排除項及來源是否完整，僅輸出筆數與分類。它不會授權匯入。成長回顧會讀完指定範圍的頁面，將每種紀錄／進度及跨日期樣本交給模型，同時標示總筆數與省略的明細數。

| 既有資料 | 所有權與處理 |
| --- | --- |
| 原始 History、工具收據、角色回憶 | 桌寵保留，角色及專案範圍依原契約。 |
| shared/user、shared/project 舊條目 | 尚未選定遷移範圍；原 ID、revision、授權、來源角色／history／turn 及 suppressed_spans 是後續對照依據。 |
| 尚待確認的本地候選、Core Candidate | 沿用原管理流程，不隱性核准。 |
| 具 central_grant 的來源 | 正式寫入由中央持有，本地自動 pipeline 與舊歷史回補跳過。原始訊息仍可在 History 檢視。 |
| 摘要、歷史檢索與當輪脈絡 | 依正式版本及作用範圍讀取。人物未知、來源中斷、遠端進度未知均保留。 |

回滾可停用 capture/read 並保留收據、marker 與已選來源的 owner 標記。需使用能辨認此標記的相容 Host。舊版 binary 未具備這項保護，不能在已遷移範圍重新啟用舊 shared writer。執行前未授權的私人歷史不進入此次遷移。

## 個人歷史查詢 V2

先升級 Memory Core（含 0008）再採用桌寵。私有設定的頂層 `history_v2: true` 選用 POST /api/v1/history/query。Host 以 history:read 和 experience:append 就能讀取 V2、探測與接收。另須由 Core 為各角色、專案和領域設定 history grant，明確允許 reference 與 external。未啟用時沿用 v1。V2 被拒絕或無法連線時回報缺口，不會切換舊查詢。一般寫詩或翻譯不再自動注入中央經歷。

接收以來源當地日拆分明示日期、月份及週末。使用者說明未來要完成的事標為 planned，保留原句。角色稱呼及明確日常飲品可保留狀態鍵。回顧可以問「我上個月做了什麼？」、「我上次去京都是哪天？」或「歷年今天」。V2 每次最多向模型提供 12 筆明細與涵蓋資訊。完整版本、更正歷程和更多分頁可由 owner Viewer 或獲授權工具讀取。自然語句解析仍有侷限，未判明的時間保持未知。既有 History 和舊記憶不自動回填。

## 多角色、時序與記憶排除

桌面以 `conf_uid` 綁定來源角色，以專案、conversation、history、turn 和 message 身分追溯原始資料。使用者在同一角色的對話內可以查閱歷史，切換角色或專案會更換有效範圍。角色的公開工作成果和人格版本另由 [工作 owner](CorePersistence.md#角色工作紀錄) 保存。下列資料不可混用。

| 資料 | 形成與回顧 |
| --- | --- |
| 使用者在 A 面前說過的事 | 依原 grant 和來源時間形成。B 只有在共享範圍可讀取，需保留原始說話者、接收角色與日期。 |
| 只適用某角色的稱呼、偏好 | 登錄別名在接收當下解析，形成待辦保留命中的 UID。後續新增或更名的角色不會重新解釋舊申請。 |
| 角色自己的工作、發言與成長 | 其他角色可按工作範圍讀取具名成果。不能把他人做過的研究、引用的論文或說過的話當成自己的經歷。 |
| 不希望形成長期記憶的本輪 | 例如「請回覆這個問題，也不要記憶這次測試」。當下標記 `memory_excluded`，同一 turn 的後續回覆也排除，無須等到播放或形成才生效。原對話仍可開啟。拒絕保存本輪不授權刪除其他紀錄。 |

歷史索引以說話者和來源位置組成可回溯的問答。明確承接前文時只合併緊鄰、同專案並符合條件的完整回合。受保護來源不得由索引、自動標題或展開上下文重新帶入。提到較早的中央資料時，依來源參照查目前可讀且有效的版本。更正、撤回或授權改變後，舊引用不可充當仍有效的事實。

驗證應分開記錄原始訊息、是否取得 grant、中央收件和形成結果、跨角色實際模型輸入、模型回答以及更正後讀回。`no_new_record` 表示已處理且未新增事實，與未發出形成要求不同。正式進度、合成經歷和隔離 Memory Core、公開評測的範圍見 [多角色驗收紀錄](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。

## 分開研究與使用者活動

[工作意圖](../../Open-LLM-VTuber/src/open_llm_vtuber/agent_workspace/intent.py) 在讀取工作或個人時間線前識別詢問主體。單問上次研究、彙整或引用時，不將「上次」當成請求整頁個人經歷。若明說要與自己的活動對照，兩條路徑各自遵守身分、專案、授權和日期。工作只能引用參與者可讀的已發表內容，臨時上下文不寫入對話或中央使用者事實。

[日期條件](../../Open-LLM-VTuber/src/open_llm_vtuber/experience_time.py) 在縮短檢索文字前辨識。明確的「截至某日」包含當天。對話依紀錄時間、角色記憶依有效區間、工作依完稿及發表回執、使用者經歷依有效事件時間檢查。跨夜時前一晚的提問不能帶入隔天才產生的答覆。無效日期不能放寬成全量查詢。無關的日期敘述仍能討論後續情形。有效經歷沿中央當前的更正和撤回，未提供任意時間點的舊版事實還原。
