# Kuro 資料流

2026-12-14｜以下列出多角色桌面各路徑的資料責任。實際載入、驗收與限制另見 [Progress](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。

## 對話與 presentation

Qt 的主連線承載每個角色各自的用戶端。Conversation Runtime 按 actor、client、context、history 驗身分，turn 和 speech request 分開編號。工具、對話和記憶由對應角色的 context 處理。Qt 切換焦點會切換檢視與草稿，背景角色更新時只通知重讀名單。每個 Pet 連線綁定單一角色，僅接收允許的呈現資料。

Pet 收到音訊後回報分段 playing／ended／failed 以及最後回執。Runtime 按實際交付的連線、request 和段號核對，Qt 讀取進度。另一台播放器或重新連線後的 ACK 無法替未播放的片段結案。離線或中斷時仍保存完成的文字。相機／螢幕／麥克風由 Qt 明確要求擷取，收到暫存資料後重查對話身分。音量屬整個桌面，試聽、嘴型、服裝、表情和位置屬各自的 Pet。

## 工具目錄與執行

「工具與權限」依目前的 client 向 Host 查詢。回覆帶有本次的角色與連線身分。切換角色、斷線或重新載入時，舊回覆不得更新新畫面。未啟用 MCP 時仍可查看共用政策。個人經歷另依 [Memory Core 授權](PersonalExperience.md) 決定。

工具目錄保留服務與工具的原識別。探索時若完整指定服務及工具、結果唯一、角色與本回合都允許，而且來源明確標註唯讀，可讓模型在下一次推理直接看到該工具的 schema。探索不會執行動作。送出前仍核對服務、schema、實際參數、政策及授權。互相矛盾的唯讀及破壞性標註不能作為唯讀依據。對可能已執行的寫入，依原操作向來源查詢結果。若無法確認，保留未知狀態。

## Today 與 integrations

```text
Gmail provider → existing classification/preferences/rules
  → mail.refresh / Launcher mail_poller.py
  → mail_status_handoff + mail_work_handoff
  → Core bounded readers → SourceEvidence / TaskCandidate / Work / Attention
Study Hub → configured API reads → HubIntegration snapshot ────────────┤
OMI_search → approved read-only observation → OmiIntegration ──────────┘
  → /v1/today?view=desktop → Qt Today
```

Mail handoff producer 不再建立舊 overview/tasks/modules UI snapshot；只保留 Mail evidence/time/privacy。沒有 Electron briefing store、Today classifier、Study watcher、Mail service 或 HTTP dashboard publish consumer。空資料不捏造 actionable items；原 provider policy 與 Core Today policy 不改。

`mail.daily_brief` 由對話明確查詢 provider。Today 不會用它補讀失敗的信件。若 Gmail 回覆 OAuth invalid_grant，Mail poller 將失敗原因與該次授權狀態對照，未更換授權前停止重複輪詢。

Study 進度、Mail 信件、OMI 市場資料仍屬外部 owner。Core 的背景擷取依設定及授權運作。Today GET 只讀既有結果，顯示來源時間、接收時間、過期、缺資料或拒絕狀態。桌面讀取保留來源計數與排序，各頁由 Qt 呈現。缺少來源時間時，接收時間只能用來說明本機讀取，無法保證上游資料新鮮。

## Schedule 與記憶

Qt Schedule → authenticated Core API → ScheduleStore／notifications／audit → Qt view/delivery。確認綁定 payload、expectedRevision、idempotency key；UI 不推導 eligibility 或建立第二份 queue。

Google Calendar → Core Calendar adapter／schema v5 → Schedule／Today：已同步事件由 Google 持有 truth，本地專用行程及完成／略過由 Core 持有。寫入由既有 operation writer、遠端 ETag、收據與原 owner 回讀，未確認遠端結果不可盲重送。見 [Calendar 決策](../product/GoogleCalendarIntegration.md) 及 [CorePersistence](CorePersistence.md)。

History、character memory 與工具政策沿用 Runtime 的 canonical store/manager。Qt 提供既有讀寫管理；Pet status 不包含 history IDs 或 conversation text。舊 Briefing memory candidate store 無 production consumer；既有 private userData 未讀取或刪除。

同一個本機使用者的角色庫、跨角色 user 庫與 project 庫均由 CharacterMemoryRepository 寫入。History 保存原文、角色、專案及 turn 身分。FTS、向量與情節摘要由 ConversationHistoryIndex／SQLiteMemoryIndex 衍生，可從原文重建。外部 Memory Core、Core Today 與專案工具繼續各自持有正式紀錄。新版自動形成授權與部署狀態見 [形成契約](../agent-runs/kuro-long-term-companion-20261125/Contract-v2.md) 與 [實作證據](../agent-runs/kuro-long-term-companion-20261125/Evidence.md)。已選定中央經歷的 capture 由原 turn 綁定 grant，待辦／收據維持原操作身分；中央 Memory Core 是該範圍的正式 writer，本地不重複形成，細節見 [PersonalExperience](PersonalExperience.md)。共享事實須保留來源角色與時間，不能把另一角色接收的事實稱為自己的親身經歷。專屬經歷與中央來源依角色、專案及有效授權判斷，工作研究的內容另有作者和引文。

## 持久工作、協作與成長

Qt 的「研究室」與「一起聊」共用受簽署的工作命令。Runtime 依操作 ID 和 payload 雜湊辨識重送，將工作、成員、順序、步驟和事件寫入 [角色工作紀錄](CorePersistence.md#角色工作紀錄)。連線中斷後按原操作查回執，結果未知時保留待對帳狀態。角色故障、暫停或被移除時，原工作仍保留指定作者。重新連線沒有代替該角色發言的權限。

- 討論使用成員同組發言，群聊追問保留來自原群組的上下文。研究由各自的模型選題、擬查詢和讀取公開文獻。作者以來源編號提出結論，主責角色再讀取成員的結果與限制。摘要、題名與全文的證據份量分開。來源未提供全文時不得稱為讀過全文。
- 追蹤工作保存到期時間、系列和上一期 ID、已讀文獻識別和上次成果。由現有 Conversation Runtime 處理工作到期，Core Schedule 仍管理使用者的行程和通知。正式成果供 Qt 工作詳情、後續對話、研究交接與選擇性朗讀讀取。
- 自我設定版本保留角色、人格基線、工作與變更原因。只有該工作選擇允許演進時才由模型更新自己的興趣、觀點或表達偏好。恢復舊設定產生新版本。這條路徑不寫使用者事實、權限、程式或共享人格檔。

## 保存邊界

Core DB schema 與 rollback 見 [CorePersistence](CorePersistence.md)。合成測試使用隔離 DB、handoff、記憶和 Electron userData。實際服務和桌面測試在相應授權內進行，驗收只保留必要的身分、彙總和結果。私人 History、記憶、工作庫、憑證、日誌、模型和聲音檔案不進 Git。
