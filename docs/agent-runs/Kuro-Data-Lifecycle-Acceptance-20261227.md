# Kuro／Yuki 資料生命週期 P1～P8 驗收

2026-12-27，台灣時間。對應本機未追蹤計畫 Kuro-Data-Lifecycle-P1-P8-20261227.md。另見 [回復收據和重驗命令](Kuro-Data-Lifecycle-Recovery-20261227.md)。

## 來源與實載

- 桌寵 main 起點 `94a9403039399c0a3788bcf681c07f236b914bee`，以 `git status --porcelain -uall -z` 實測 87 路徑，含計畫與未追蹤記憶索引。原 index 無 staged，原 index SHA-256 前綴 69016d6eba70bf75，原工作差異 d8d5261ac0fcfda6。網站 private/integration `fc84a8af80da38b0ecc40e92cf907665797fbb2a`，60 路徑，差異 ed97a25c04924e46。未變更網站、未發布或推送。
- 變更前已在工程驗證目錄保存兩庫 HEAD、index、staged 與工作差異和桌寵重疊原檔。lab_runner.py、personal_turn.py 分別以同一組轉換對原 HEAD 與原 WIP 重算，逐字吻合 Git 提交與工作區。test_lab_runner.py 與其餘原 tracked WIP 逐檔位元組比對通過。原計畫和未追蹤 lab_projects.py 未提交。完整研究室整合驗收包含現場 WIP，單獨 checkout 不含原本的預覽及 implement_python 擴充。
- 起始實載 `3ddc4010d0ceeb01`，10/11 match。tools 的磁碟與 boot 不同，但兩角實際 tool policy digest 已與工作區一致。兩模型均 pending。現場工作 79，queued 2、blocked 0，兩角未忙、無切換、無未決請求，唯一提醒派送已 dismissed，Google 操作 0。Launcher playback 固定顯示 unknown，未以該欄證明音訊狀態。
- 先用 `kuro.cmd stop` 取得停止收據，再做停寫快照、精準清理與 `kuro.cmd start`。第一版 `a60795a618e2b71c`。補漏後沿 `restart --expected-boot` 採用 `c101f2fe0bbab446`，最後修正鎖檔計數後為 `7a1bc409b7d28c90`，程式提交 `a450985`。三次均透過正式 Launcher。最終 status ready、verified、aligned，11/11 match，7/7 checks，雙角 2/2 ready、handshake，chat 四項成立，Pet hidden。未重啟共享中央語音。
- 最終隔離整合 182 項 85.528 秒、0 failed、0 skipped、exit 0。最後長路徑與鎖檔修正再跑 20 項 1.656 秒、exit 0。歷次有重疊，不相加。以下為同一輪整合入口，所有私有路徑僅在本機使用。

```powershell
$env:PYTHONPATH = "$pwd;$pwd/Open-LLM-VTuber/src;$pwd/tests"
$env:QT_QPA_PLATFORM = 'offscreen'
$env:KURO_LAB_RUN_TEST = '1'
& C:/work/engineering/_shared/project-test-temp/ProjectTestTemp.ps1 -ProjectRoot "$pwd" -Test {
  & envs/kuro-llm310/python.exe -B -m unittest test_retrieval_release test_runtime_revision test_runtime_diagnostics test_tts_log_paths test_log_lifecycle test_observations test_agent_workspace test_schedule_core test_schedule_notifications test_work_archive test_lab_manifest test_lab_runner test_r4_history_transport test_r1_history_parity test_web_work test_lululab_runtime test_asset_inventory Open-LLM-VTuber.tests.test_history_append Open-LLM-VTuber.tests.test_turn_recall *> "$env:PROJECT_TEST_TEMP/tests.txt"
}
```

## 階段對帳

| 範圍與提交 | 測試及現場證據 |
|---|---|
| P1 753fb86、37ae87a | test_retrieval_release、test_runtime_revision、test_turn_recall。run_server.run 經真實退出註冊，替代網路、設定同步及 server 初始化邊界。正常、初始化失敗、強制中斷、再啟動，驗模型雜湊及哨兵。強制中斷無 atexit，保留未回收語音樣本。覆寫、關閉及損壞模型狀態分開驗。兩套 263238064 bytes，正式程序改讀 models/retrieval。正式程序以 KURO_VERIFY_RETRIEVAL=1 對兩個配置使用隔離記憶體索引，兩個 session 均 loaded。kuro_01 cosine 0.99675，排序分差 13.98558；yumi_01 0.99719、13.63014。沒有提交真實對話。舊 docs/agent-runs replay 的 cache 字串僅屬歷史證據。 |
| P2 7db1c19、24b0fbd、252e40b | test_web_work、test_r1_history_parity、test_r4_history_transport、test_lululab_runtime。Qt 與網站共用 Gateway，先切離使用中對話。兩角原 ID 重入、非空 project、不同 UID、SQLite 失敗、主檔消失後中斷、資料夾衝突後由原 worker 補完與 stop 結果清除。舊未圍護 WS 與直接控制器拒絕。只在隔離資料刪除。正式主檔 70/137，索引漏列與過期皆 0，事件檔 53/28，孤兒 0，52 綁定無缺，pending erasures 0。 |
| P3 d73dfb2、6b94f57、618fe8e | test_log_lifecycle、test_runtime_diagnostics、test_tts_log_paths、另跑 test_central_voice_client。全域原則「使用中、交易關鍵日誌留 C」，依計畫 P3 建議及本次可回復遷移授權，選用 E 槽為桌寵日誌預設落點。環境覆寫優先於 logs_dir，正式 E:/data/desktop-agent-runtime/logs/launcher_logs，離線暫存在專案 launcher_logs/offline。隔離測跨日、大小、碰撞、忙碌、失聯、恢復、回補、獨立 upgrade。實載子程序確認 KURO_PET_CAPTURED_LOG=1，Pet stdout 與 stderr 由 Launcher 捕獲。原 Mail 私有握手保留，不將協定 stdout 當日誌。 |
| P4 519b354 | test_observations、test_agent_workspace、test_schedule_core、test_schedule_notifications、test_work_archive。工作 79、步驟 313、事件 796、命令 906（life 870）、證據 62。steps、events、growth、evidence、parent、successor、series、eventStep 八種孤兒均 0。76 完成、1 取消、2 排程。保留線上原 ID、作者、工作歷史、前後期、查詢及去重，另封存完整 SQLite 快照，無足夠依據移除工作明細。三次實載工作內容未變，下一次到期 14:00。 |
| P5 1463073、6f450e1 | test_lab_runner、test_lab_manifest，啟用既有本機 Docker 映像。兩角、多版本、輸入摘要、前版、預覽以外檔案及故障後原 ID 對帳。未以模型預覽作保留清單。正式空間 62 檔 175930 bytes 未變，3 筆舊實驗無可認證的新版 checkpoint，均待查保留。 |
| P6 ceb9a5d | test_history_append、test_work_archive、Qt 與網站回歸，4 執行緒 100 筆無重複，測半筆、回放、備份、重命名、刪除、Unicode、重複 ID 拒絕。正式 81 份事件檔共 790 筆，最長 93 筆。下表列合成同負載結果。 |
| P7 3e55e15、a450985 | test_asset_inventory、實際 signed bundle、舊 Core 四組復原、media_parser.index_store.Index 同路徑變更內容產生 2 個獨立 cache，兩次皆先 miss 後 hit。Qt 606 檔，pin 7、rollback 7、build 1、待查 591 檔。素材、舊角、音訊、鎖、未知引用與共享暫存均保留。 |
| P8 4f35211、c4dca9b、a450985 | devtools/lifecycle_audit.py、data_snapshot.snapshot、test_asset_inventory、test_owner_recovery。正式現有 reconcile worker 產生 local_state/lifecycle/inventory.json，沿 status 回報 capacity、logLifecycle、上次與下次、待處理、待查、覆寫及回復實測範圍。啟動實讀 history pending 0，spaces review 3。每小時重新盤點，log 忙碌時縮短重查。私有清單與 aggregate 分開，未新增服務。 |

## 容量、清理與已知限制

- Gateway 原 1860 筆。1675 筆 deviceAck 中 27 offline 有錯誤，1648 idle，其中每角最新 1 筆保留。空 request、無 desired、已完成、在線、角色外觀、原 ID、摘要及引用重驗後移除 1646，重跑 0，現存 214。4 筆 stop 以 result.history 關聯，未動正式對話。隔離故障注入 abort 後仍 1860。671 頁、2748416 bytes 未縮檔，freelist 0 → 372 → 369，最後變化含新 erasures schema。工作、Core 分別 348、350 頁，free 0。前後差異除核定清單與新表外，有裝置 preferences 與 schedule_google_state 正常增量，未回填舊庫。
- 原 103 份 debug，88 到期。保留被驗收文件引用的 2026-10-31，87 份 75389466 bytes 已校驗封存並從 C 移除。跨專案 Closeout 僅乾跑，限本專案沿共用 archive.plan/transfer 獨立持鎖處理合格的 163 份、58363386 bytes。重跑合格 0，最終 Closeout exit 0，仍保留 22 份引用及 1 份 Qt 回讀。兩批共 133752852 bytes 移出 C，E 保有可回復副本。
- 第一次切換時舊寫入者 C 增加 15200 bytes，LLM out/err/combined 4052/700/5139，Bridge out/combined 2080/2368，Qt 861。另有原 debug 658 和首次啟動 upgrade 117。第二次與最後一次換版比對 C 端兩個根的 696 份 .log，大小及 mtime 全相同，既有 upgrade 597 份未批刪。E 的 upgrade.log 176 → 352 bytes，Qt、LLM、Bridge、Pet、debug 均有新資料。Core 新檔 0 bytes，未刻意觸發錯誤或語音 dump。正式 E 離線未實施，僅隔離測試。
- 全範圍 19 根，工程驗證目錄本身含新備份，temp 包含當輪測試，均不可當業務增長。第二次擴充長路徑盤點補讀 83 檔 703342 bytes，僅餘 temp 10 個重解析點未跟隨。兩次可比盤點間 Qt、History、模型、素材、datasets、Live2D、AgentSpaces 均 0 bytes 增量。持續觀測以 runtime 子集為準，尚無足夠歷史判定長期異常成長。
- 共用清理排程 03:00:01 LastTaskResult=1，46 根同入口不帶 Apply 重現，唯一錯誤為 C:/project/F17 Monitor/temp 不存在。桌寵無該時點前已建立超過 14 天的現存項目，乾跑無桌寵可移除項。排程 Operational 日誌未啟用，原腳本未留每根收據，不能倒推出 03:00 實際移除數或證明當時唯一失敗原因。未變更其他專案或全機排程。
- 尚無自然 14:00 工作、下次每小時維護或次日排程實績。沒有重送外部操作、嘗試真實對話刪除、外部發訊或網站發布。既有服務啟動後依自身設定正常運作。

## 事件量測

在 ProjectTestTemp 內以相同 Python 執行 `tests/event_cost.py`。舊 writer 由 1463073 取出。兩組各 1000 筆固定 ID、時間及約 1 KiB payload，逐筆解碼後有序 SHA-256 同為 `ad4a8bdd65aaeb5e5d93f8c1800040742abb41270fbf19de449a0f58d7bf01a2`。

| 指標 | 原版 | 追加 |
|---|---:|---:|
| Windows 行程 WriteTransferCount 差額 bytes | 589483996 | 2607835 |
| tracemalloc 峰值 bytes | 4911065 | 1121401 |
| 寫入 p50 / p95 / p99 ms | 12.4837 / 19.1468 / 25.1809 | 24.6453 / 31.0184 / 35.3938 |
| 查最後 80 筆 ms | 7.8138 | 9.4194 |
| 取鎖等待 p95 ms | 0.4282 | 0.4958 |

寫入量下降約 99.56%，保留意圖檔與事件檔各自同步，這輪延遲及末頁查詢較慢。行程 I/O 非磁碟實體寫入，合成負載不能代表正式互動延遲。
