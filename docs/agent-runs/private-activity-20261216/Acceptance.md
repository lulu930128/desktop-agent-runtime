# 桌寵自主活動 v1 驗收

2026-12-16 在正式 checkout 的既有 WIP 上實作。兩個正式角色目錄各只放置 `.actor-id`，活動、作品、模型對話與還原演練都在隔離目錄內。[啟停、換碟與回滾](../../guides/PrivateActivity.md)

| 階段 | 實際結果 |
| --- | --- |
| 調度與持久化 | Workspace 的 explore 工作依序經過 choose、可略過的 read、write、save。測到兩個無對話角色各自工作、模擬隔日後重開 Host、換根續作、換題、擱置、放棄與休息。24 題測例輪替回選舊題。Journal schema 保持 v1。 |
| 來源與磁碟失敗 | 隔離來源測 HTTP 200 查無資料與 503。兩期各留 source_unavailable 和原讀取回執，下一期可自主休息。模擬慢碟時仍可取消後續排程。檔案落地後、save 回執前製作 SQLite 線上備份，再以備份重啟，核對修訂相同、作品只有一份、模型共兩次呼叫。 |
| 真實公開來源 | 現有 Papers.search 對 Crossref 送出 ocean circulation，HTTP 200、10 筆，首筆 DOI 為 10.1093/oso/9780195108088.003.0006。 |
| 真實本機模型 | 隔離單次排程以 Ollama qwen2.5:7b 和虛構人格完成 new → write → save。選擇的輸入／輸出為 301／46 tokens，寫作為 306／66，落地 1 份 Markdown。此回合是純創作。 |
| Qt 正式消費端 | 本機 RELEASE_PIN 為 3f3501c28057239f5da51b8b6eb776188547db520fae09305dfdd06d2a9ece95。releaseVerified 為 true，5 份資產通過簽章、來源與 manifest 驗證。隔離 Qt WebEngine 實際載入該 pin，核對列表與詳情的來源失敗、休息、作品相對位置及來源網址。表單操作送到隔離 adapter 的命令為 yumi_01、explore、每日、空題、靜音且不更新人格。 |
| 聊天回顧 | 經 Workspace.bind 與 BasicMemoryAgent.chat 實際擷取送往測試模型的訊息。六組問句與範圍驗到 Yuki 的兩種自然問法、自問使用者興趣、向 Kuro 問 Yuki、停用記憶、Kuro 自己的作品。查無來源的題目帶有失敗狀態，沒有作品修訂。 |

隔離 runner 的八個模組共 78 項通過，另增聊天回顧案例後單獨執行 1 項通過。合計 79 個不同測試，0 跳過，兩次 exit 0。前端 TypeScript check 與 owner release 驗證亦為 exit 0。跨日案例使用可控時鐘，模型替身負責固定選擇，真實模型另如上列。未啟動正式排程、重啟正式服務或向正式角色模型送出私人內容。

原 Qt pin 為 62728a56950ea7cd430cd42049976181272ad342eca053738a6a8fdc14a2f119。本機保有原 bundle 的 owner-build.json，內含還原該 pin 所需的 manifestSha256、publicKey、signature。[回歸案例](../../../tests/test_private_activity.py)
