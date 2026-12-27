# Kuro／Yuki RF2 實作與驗收紀錄

任務 KURO-RF2-20261227 r1。依據同目錄 Kuro-Runtime-Foundation-v2-P1-P10-20261227.md 與 Kuro-Data-Lifecycle-Debt-20261227.md。目標是兩角同時使用時不互相阻塞，中斷可按原身分接續，歷史與操作不重複，容量和回復均可查證。

## 範圍

原 main 2bc45e571e2790745a66436193623dd5c8fb0a4e，計畫已列入開工前 87 個工作樹變更。保留原有變更，未提交、推送或發布網站。共享暫存只做程式修正、隔離測試與實機乾跑，F17 僅傳合成統計樣本。以下數據為 Windows 隔離量測，跨組覆蓋有重疊，不加總成測試總數。

## 正式狀態與結論

2026-12-27 台灣時間 12:56 至 12:59，換版並查回成功。判定為**目前不建議封版**，維持新版運行。已證明受測路徑有改善，仍需跨日與自然工作證據。未以人造操作替代正式期次。

- Git 與安裝方式沿用原工作樹。啟動前 Launcher revision 7a1bc409b7d28c90，boot 94cc696c28c749098903690420d4634c。先由原 Launcher 受控 stop，再取停寫集合後 start。stop 的操作身分、先前 boot、PID 與 lastExit 一致。未改正式表結構，未以舊資料倒灌。
- 新 boot 29c89063a71d48f89d1520e0b7128a96，revision d33da985cf38b96b，程序 70272。7/7 checks，restartRequired=false。11/11 owner 的 boot、disk 與完整重算相符，Qt 版本 a5f01d64… 與新 boot 綁定。兩個角色 WS、角色和程序一致。另查 23456、23569 的 PID 為 70520、76924，符合新 Launcher，停止期間服務確曾離線，啟動後兩次健康查詢通過。42 份產品與稽核程式的獨立讀取雜湊均符合交付與換版清單。各角色 Pet 無播放占用，Launcher 全域播放欄位仍為 unknown，未驗實際發聲。
- 4 個監聽埠與實載 PID 吻合，無舊程序殘留。E 槽實查 Launcher、LLM、Bridge 和 Pet 有輸出，logLifecycle 無待補、未確認、截斷殘件或讀寫失敗。Core 此次未觀察到新檔，尚無正式輸出可驗，不能把預期位置算成寫入成功。
- 工作 79 筆，76 完成、1 取消、2 排隊，正式庫直接查得原排隊 ID 均仍存在。Gateway 214 筆、52 綁定，無缺失、pending、unknown 或 erasure。工作庫內容一致，Gateway 只有兩筆裝置偏好改動，Core 僅 Google 同步起始時間更新，沒有新增 Google 操作或通知租約。Google Calendar 原先及切換後均為 authorization_expired，外部同步未恢復，未動憑證。
- 直接讀回 inventory.json，scanId 3528e189ec2449b18d3e4eb02064bb24，12:55:53 至 12:56:02，boot 和 status 一致。14 類、gaps=0，工作／請求／實驗／投遞為 79／214／3／1。首期為新範圍基準，previous 為空，已比較期數 0。舊版 11:31:26、12:31:29 兩次時間戳僅作切換前紀錄。待查項仍為 Qt 591 檔、舊實驗 3 筆。
- 私有回退位置 E:/data/desktop-agent-runtime/RF2-private-20261227-1238/。核過 205 個相依資產、三庫與 437 個資料檔。程式副本空目錄重建 1,654 檔，499 個 Python 檔通過編譯，舊程式啟停測試 29/29。正式停寫集合隔離讀回 Kuro 70 份歷史、985 列、623 事件、6 記憶，Yuki 137 份、593 列、167 事件、1 記憶，日程 1 筆。無共享記憶樣本。3 筆舊實驗逐 ID 原失敗狀態相符，唯一缺口為 publication-unverified，集合仍為 partial。可回到原失敗狀態，無法還原未證實存在的成果。
- 回退先確認活動與相容版本，沿 Launcher 停寫並核對 boot 和清理回執，保存當下增量，依 P8 手冊按原請求與操作 ID 對帳。優先還原原程式、既有 WIP、pin 及必要相依資產。資料需另核 WAL、schema、備份後增量和外部實際結果，禁止直接覆寫新帳本或重送。再驗 11 組指紋、兩角、工作、Gateway、日程及回復檔。正式聊天、語音、外部通知、真機 E 槽故障及長期負載均未主動觸發。

## 架構與驗收

| 項目 | 正式資料流與合併結果 | 證據與代價 |
|---|---|---|
| P1 | 持有同一歷史鎖，依序復原主檔與事件後才取版本。改名、刪除與重入沿用配對意圖、Gateway 回執。 | 半筆後 touch 和首次翻頁兩個缺陷已重現再修。主檔消失仍有意圖時保留錯誤，正常空歷史可讀。預覽不修復。 |
| P2 | 單聊、群聊、打斷、工具和記憶事件共用非同步提交與原 writer。背景寫入取消後仍對帳。只寫追加不自動建檔，保留兩次 fsync。 | 每組 1,000 筆三輪交錯，寫入 p95 中位數 1463073 為 26.54 ms、2bc45e5 為 35.47 ms、候選 23.72 ms。候選第三輪 38.57 ms 仍慢，不能推到每一輪。行程寫入約 589.48 → 2.61 MB。末 80 筆 p95 中位約 7.27 → 4.62 ms，DL 為 4.12 ms。雙角模擬心跳 p95 約 55 → 10–11 ms，末筆提交至 idle 約 3 → 10 ms，工具通知未穩定變快。 |
| P3 | Core 和 Pet 共用 procs 與 Sink，移除各自直綁 ab，依實際目的地輪替與回補。Mail 和中央語音保持原責任。 | 子程序不重啟模擬換日、離線與回補，序號 1–5 各一次，兩輪回補 1／0。2,048 行 1,758 → 173.5 ms。未斷開正式磁碟。 |
| P4 | 權威資料仍是主檔及事件。沿用 ConversationHistoryIndex 增加衍生排序、分頁鍵和版本檢查。舊 WS 刪除維持拒絕。 | 1k、10k、100k 交叉比對。10 萬筆暖頁中位 444.65 → 8.29 ms，解碼 100,001 → 120 列。冷建 460 → 1,971 ms，索引 12.54 MB，任意子字串查詢仍掃索引。 |
| P5 | 查詢向量只在相同回合、編碼設定與查詢內容重用，SQLite 批次取候選，保留授權與排序。 | 88 份提示摘要一致，encode 4 → 1，SQL 56 → 23，暖召回中位 95.09 → 74.84 ms，最大值反而增加。合成模型不代表正式首字。 |
| P6 | 健康檢查與版本掃描分離。共用同輪內容，NTFS 身分及變更時間決定能否重用。 | 暖掃描 359.47 → 141.73 ms，行程讀取 16.70 MB → 85.8 KB。首次掃描 680 → 911 ms，加入驗簽後每小時 Qt 盤點 199 → 705 ms。 |
| P7 | Qt 透過成功載入的簽署 bundle 關聯 boot，磁碟 pin 另列。舊實驗由原 operation 核對，暫存仍歸共享工具。 | 3 筆舊實驗原回執失敗，無 checkpoint，保留。591 個 Qt 檔保留待查，10 個 junction 不越界。共享乾跑 46 筆登記，41 完成、4 使用中、1 已搬遷，零刪除。 |
| P8 | 原 reconcile 同輪盤點、工作量與趨勢。v2 記憶加三庫單一副本，跨庫變動可續作，回退須核對備份後增量。 | 25 輪隔離盤點，24 次差額重算。跨庫沒有原子交易保證。三筆歷史缺證維持 publication-unverified。 |
| P9 | life.refresh 保留原期次，Workspace 原喚醒與 Journal 認領。移除暫停後改期的補償分支。 | 加速模擬 90 期各 180 份成果，釋放到認領 p95 8.86 → 7.78 ms。派工檢查 1,273 → 1,634，行程寫入 63.10 → 65.56 MB。 |
| P10 | 維持本機。未另設遠端排程或寫入者。 | 3 組 6 筆 stats.v1 收據一致，本機 78 ms、F17 120 ms，僅為控制器建立至提交。未公布 lab／向量 handler。離線加批四組前三名都變動，未採用。 |

## 獨立複查

發現並修正重新載入仍傳 strict 造成的 TypeError，保留非最新對話及損毀時原 context。檢查解析到的 525 個呼叫契約和 31 個非同步呼叫，動態路徑另測。首次啟動測試遇已建立的 QApplication 會在獨立程序執行原驗簽。舊實體改檔名函式沒有找到正式呼叫，對已綁定 ID 直接改檔名會斷鏈，保留偵測，不改寫原憑據。標題改名保留 ID。雙程序冷啟撞到 WAL 的問題由 SQLite 本庫處理，兩組交錯舊版 87/120 成功，修後 120/120 成功。

## 證據位置及重驗

驗收根目錄為 C:/work/engineering/desktop-agent-runtime/verification/。子目錄如下。

| 路徑 | 用途 |
|---|---|
| RF2-20261227-P1-P2-P4/Acceptance.md | 補尾、事件、回填、翻頁與 WAL。回歸 241/241。採 final-pages-100000.json 及 event-final.jsonl，保留早期失敗。 |
| RF2-20261227-P3-P6-P7-Qt/README.md | 子程序、版本、Qt。132 項隔離通過，另驗實際 WebEngine。 |
| KURO-RF2-20261227-r1-P05-P09-P10-local/README.md | 記憶 50/50、排程擴充 115 通過 8 選配跳過。含壓測、Docker、離線向量及 check_natural.py。 |
| RF2-20261227-P7-P8/HANDOFF.md | 容量與還原、故障續作、原 ID 增量對帳及限制。 |
| RF2-20261227-preflight/、RF2-20261227-F/ | 變更前封存及還原、整合測試、兩輪 WAL 後合併測試各 130/130，真實啟動入口、雙角、Qt/WS/Gateway、事件中斷、續聊、召回、選取、改名、封存還原、隔離刪除及同 ID 重入。 |
| RF2-20261227-release/ | 正式切換及讀回。 |

共用維護在 C:/work/engineering/_shared/project-test-temp/，原件備份 verification/20261227-p7-original/。乾跑收據 receipts/cleanup-20261227T042638948Z-9ebc222b9fc24ede9af279f2d044827a.json，實查 29,279 檔、4,873,038,124 bytes，退出 0。上次排程退出 1 的原始原因無從證實。Hub 原始對照見本文件同目錄 Kuro-RF2-P10-Hub-20261227.md。

2026-12-28 03:20 左右（台灣時間）安排一次唯讀複核，回看 12/27 14:00 原兩角 explore、12/28 03:00 自然 APPLY 同批全根與桌寵結果、跨日盤點。工作 ID 為 c65ddddf57674446a17d4dc844f65c32 與 9c6cc2d0fd524a73bada4d45abeb5368。未提前觸發，未把排程建立列作執行成功。

## 13:08 正式檢索與第二次盤點補驗

以下為同一版的最新實載狀態，取代上文首次換版時的執行中 boot、PID 及單期狀態。RF2 原始碼不變。首次啟動時 encoder 及 reranker 仍待首次使用，故在核對兩角閒置及回退副本後，以原 Launcher 的 expected-boot 與 KURO_VERIFY_RETRIEVAL 執行一次受控重啟。命令 13:05:43 開始，13:06:37 回傳成功。兩次讀回皆為同一新 boot。

- 實載 d33da985cf38b96b，boot c0783719de4c439aa9b6f2ff8009bf68，Launcher 78540，Conversation 61972，Core 61048，Pet 75440。7 項啟動檢查通過，11 個 owner 皆與原完整重算一致，Qt boot 一致，restartRequired=false，兩角 ready、rendererReady、idle。
- encoder 4643b697e0807282 和 reranker 6c2513767fb63d00 已載入。正式 runtime 的原生 check_retrieval 使用記憶體 SQLite 和兩組合成文本。Kuro 與 Yuki 的 retrieved、ranked 都為 true，cosine 分別 0.99675、0.99719，margin 分別 13.98558、13.63014。測到角色檢索及重排，不代替真人對話、私人記憶可見性或語音播放。
- 第二次盤點 ec369d72a6f044eb9e4b6b9e0f0f83c8 的 previous 正確指向第一次，獨立重算 13 個實體範圍全部吻合。日誌淨增 321,392 bytes，Core 淨增 32,768 bytes，其他 11 個範圍未淨增。第 14 項 receipts 是資料庫工作量，檔案已由 work 目錄涵蓋，無重複加總。兩期皆因啟動觸發，仍需自然跨日。原兩筆待執行工作、214 個請求及 52 個綁定保持一致。
- 原始與換版後皆有 Google 授權過期、Agenda incomplete、Today complete=false。原 Today 來源中 mail available，日文及英文 partial，OMI missing。沒有修改外部服務或重新授權。
- 檢索補驗目錄 C:/work/engineering/desktop-agent-runtime/verification/RF2-20261227-release/retrieval/。首次驗收的 ACCEPTANCE.md 保留其當下判定。舊實驗三筆已依資產副本複核，對應原失敗狀態，回復集合仍為 partial。
- first.json 的 environmentRestored=false 保留。PowerShell 7.7 在原派工 shell 的 finally 把未設值轉成空字串，原 shell 已退出。後續新派工 Process、User、Machine 皆查無該變數。未變更永久設定，未檢查全部常駐子程序的環境區塊。舊實驗第一次複核使用未指定的資產根，沿正式與回退根重查各 3/3 一致。詳 checks.json。
