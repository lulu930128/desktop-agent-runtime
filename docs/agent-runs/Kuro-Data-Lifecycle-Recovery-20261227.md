# 資料生命週期隔離回復收據

2026-12-27，台灣時間。對應 [P1～P8 驗收](Kuro-Data-Lifecycle-Acceptance-20261227.md)。以下路徑以本機專案或私有驗證目錄為基準。所有原始證據均留本機。

## 回復集合

私有目錄 `C:/work/engineering/desktop-agent-runtime/verification/lifecycle-1227`。同機回復，未認證異機災難復原。原始 Git 基準、兩庫 index、差異檔與重疊來源在各自專案名下。以 `37ae87a` 為最低安全相容程式基線，保留現場 WIP。使用 `source-rollback.patch` 前須比對建立基準 4f35211 和後續提交，尤其是有 WIP 的研究室程式，不能整包覆寫。不可重新掛上遞迴刪 cache 的舊退出函式。

| 範圍 | 實測及回退 |
|---|---|
| P1 | cache、models/retrieval、獨立還原目錄三份四檔相符。encoder ONNX 118453870、tokenizer 9081518 bytes，SHA-256 前 16 碼依序 98a01d88b7de996c、2c3387be76557bd4。reranker 118620016、17082660 bytes，6c2513767fb63d00、62c24cdc13d4c995。完整清單在兩個版本名 JSON。復原至不存在的版本目錄後逐檔重驗，保持明確覆寫及空字串停用。 |
| P2、P6 | history-pre/memory.zip 為 v3，438 成員，SHA-256 73db17bf7cff6dd5115b3e8479b10a09b61fc953fb4c5b92e44c392180db900b。另解至 restored，主檔 70、137。事件仍是 LF JSONL，切舊 reader 前先讓新 owner 在鎖內處理 .events.pending，拒絕尾半筆、重複 ID 和失配標記，再匯出。刪除以主檔消失為提交點，已提交只補關聯，不回填已刪內容。 |
| P3 | debug-plan.json、log-move.json、log-backfill.jsonl 保存來源、目的與校驗資訊。87 份 debug 及 163 份輪替日誌由 E 讀回，在專案 temp 重建原相對路徑，250 份 SHA-256 全相符。回切 logs_dir 時保留新舊兩端，同路徑不同內容分開保存。 |
| P4 | 停寫後 stopped/restore 與 cleaned/restore 是清理前後三庫。另用 live/restore 的 Gateway 複本只補回原 1646 個 ID，所有 requests 逐欄吻合，保留新版 preferences，integrity_check 為 ok。舊工作與事件保留在線，工作、步驟、事件、命令與證據逐列一致，79 個工作均可由原 ID 找出事件。隔離查核不建 Journal，不觸發 recover 或任何工具重送。 |
| P5 | 保留原作品與引用。manifestHash 對應 Runs 下完整清單，Journal 在 rename 前寫 checkpoint。兩角各兩版 12 檔，單版重複 11 bytes；改名前中斷仍讀上一版，改名後缺回執由原 ID 對帳。額外檔案阻止採認。缺失、無清單、摘要不合時保留現場。 |
| P7 | Qt pin a5f01d64 與前版 4cb5c61d 各 5 個資產，原路徑與獨立還原皆經 VerifiedOwnerBundle 驗證通過。Core pre-v2～pre-v5 四份複本分別實讀 schema 1～4、完整性 ok、外鍵 0，逐份由 KuroCoreStore.initialize 升至 5。不要降版覆蓋行程。 |
| P8 | 三庫各自做線上備份，讀交易共同覆蓋快照，前後 data_version 相符才簽出 verified.json。停寫組讀交易建立間距 0.810 ms，含驗證共 0.208 秒。來源、還原逐表 rowid、內容及 schema 摘要一致。備份前工作庫 WAL 4140632 bytes。未刪 WAL、SHM 或執行 VACUUM。 |

## 重驗與限制

以 repo 根執行唯讀重驗，成功時回報 9 個資料庫還原檔、250 份封存與 1646 個已移除的原操作。私有 operations.jsonl 共 1905 行，SHA-256 `14a2f23ff914bc993b6e30472a4cfef5c97a5100ad9029fb3afdc9635656420c`。

```powershell
$d = 'C:/work/engineering/desktop-agent-runtime/verification/lifecycle-1227'
& envs/kuro-llm310/python.exe -B devtools/lifecycle_audit.py --recheck $d
& ./kuro.cmd status --json
```

正式回退前先核對現在的 owner、所有未決操作與最新備份。原 ID 的新收據及已生效外部操作優先對帳。三庫與記憶封存並非跨檔案系統分散式交易。v3 不涵蓋 Gateway、Core、外部 Memory Core、OAuth、AgentSpaces、模型、私人聲音或整個專案；前三庫分開備份，外部 owner、憑證及私人聲音不在這次還原範圍。AgentSpaces 正式作品未變動，未做整個正式空間回填。
