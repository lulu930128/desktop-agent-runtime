# 桌寵基礎修復第一版

2026-12-12 ｜ [修復前完整盤點](Review.md) ｜ [驗收計畫](Plan.md) ｜ [驗證腳本](verify.py)

**目前進度**　原始碼修復與隔離驗收完成，尚未套用到正式執行中的服務。維持單一 Core SQLite、schema 5、既有工具確認流程和 Memory Core 的資料權責。沒有清除舊紀錄、回填個人經歷、還原正式資料或調整授權。

## 第一版處置

表中路徑以 repo 根目錄為準。LLM 代表 `Open-LLM-VTuber/src/open_llm_vtuber/`。

| 項目 | 修正與驗收結果 | 主要程式 |
|---|---|---|
| 01　取消紀錄重複寫入 | 已結束且不追蹤完成的事件不再重新入列。既有配送仍能結案。重啟後多跑 100 輪，取消稽核維持 1 筆。未清除過往資料。 | `kuro_core/schedule_notifications.py` |
| 02　v5 結構驗證不足 | 建庫和啟動共用必要 SQL，核對唯一索引、9 個觸發器、可見來源 view 及世代值。缺件和同名錯誤定義被拒絕。用修改前 HEAD 的 Calendar migration 產生隔離 v5，再以新版重開成功。 | `kuro_core/calendar_store.py` |
| 03　經歷備份缺件 | 備份格式 v2 納入 experience 待辦、收據、改名對照。以同一份清單限制收集與還原。離線還原保留提交結果不明狀態，改名後能找回原始來源並依先前空收據排入更正。v1 仍可讀，回傳 `experience_state_not_covered`。 | LLM `memory_maintenance.py` |
| 04　記憶身分與版本 | 角色、共享使用者與專案記憶都在讀入和寫入時檢查版本、命名空間及 entries 結構。保留舊資料缺少識別欄位時的預設，拒絕明確矛盾或未支援的版本。 | LLM `character_memory_repository.py` |
| 05　形成待辦與對話分開寫入 | 寫入對話前保留待辦意圖。確定原檔未被替換的失敗才撤回本次新建標記。既有重試與結果不明的作業保留，身分衝突拒絕覆蓋。驗過中斷與同 turn 重試。 | LLM `chat_history_manager.py`、`personal_experience.py` |
| 06　事件與對話不同步 | 事件寫入使用對話檔案鎖，拒絕不存在的對話。改名同步移動事件，目標已存在時拒絕，對話換名失敗時回復事件檔。已驗證晚到事件、目標碰撞和 Qt 歷史傳輸。 | LLM `chat_event_manager.py`、`chat_history_manager.py` |
| 07　專案模板失效或重複 | 兩個現有專案標記 schema_version 與 revision。舊版缺欄時預設 1。驗證專案目錄、必要 prompt 及宣告的風格檔。與 Qt 共用識別正規化，撞名時整組不列入並記錄來源。 | `kuro_launcher/project_manager.py`、`qt_controller.py`、`projects/*/project.yaml` |
| 08　單一來源拖垮 Today | 新增唯讀來源註冊入口。阻止重名、非預期路徑及綁定路由後追加。逾時與可預期讀取失敗只使該來源降級，保留其餘來源與限制。動態來源在 registry 的 enabled 為 null，實際狀態依 Today 讀取，無資料時不填零。 | `kuro_core/integrations.py`、`core_app.py`、`today_capability.py` |
| 09　Mail 寫入中斷 | 憑證與授權暫存採同目錄暫存檔、同步及原子替換。維持原 DPAPI 選擇，保護後才寫入。刷新結果落檔前上鎖並比對原版本，舊結果不可覆蓋新授權。只用合成輸入，沒有呼叫 Gmail。 | `Open-LLM-VTuber/local_mcp/mail_tools_server.py` |
| 10　Windows 設定鎖殘留 | 新鎖使用 Windows 關閉控制代碼時自動刪除的旗標，持有至操作完成。保留確認、預期摘要與排他建立，不回收未知舊鎖。驗過旗標、寫入失敗與既有鎖衝突，未強制終止正式程序。 | `kuro_launcher/tool_policy_settings.py` |

## 如何擴充

- **專案包**　以 [casual-chat](../../../projects/casual-chat/project.yaml) 為例。保留穩定 project_id。大小寫、空白、底線或連字號不同仍可能撞名。project_root 可指向實際專案。提供 project_prompt、tool_prompt，只有需要時才宣告 response_style_prompt。增加 revision 不會改變記憶命名空間。
- **唯讀來源**　由 Core 組裝時呼叫 `registry.register_readonly(name, adapter)`，先於 `register_routes`。adapter 提供 `read(query)` 與 `work(as_of)`，後者回傳身分一致的 WorkEvidenceRead。只從已存在的快照組合結果，保留來源時間、限制與品質。此入口不給予新外部權限或背景更新能力。既有 Mail／Study 的雙檔和舊快照讀取仍使用原 adapter。
- **備份**　新版備份含私人工作資料與待送內容，請放在受保護且不進版控的位置。還原只接受全新目錄。v1 的驗證成功僅對其清單有效，遺漏的經歷資料須另外保留原始來源。還原副本不要直接啟動派送，先核對原作業、現有授權及中央收據。

## 仍需處理的問題

| 優先順序 | 剩餘範圍 | 下次完成標準 |
|---|---|---|
| 1　執行環境採用 | 尚未確認正式資料是否有歷史重複稽核、缺件或遺留鎖。手工改寫的 v5 結構即使語意類似也可能拒絕。 | 先唯讀核對，再另行安排受管服務採用。記錄正式版本與各項可用性，禁止盲改 DB 或清鎖。 |
| 2　對話持久化 | 仍為整檔 JSON。程序突然退出時，多檔改名、刪除和待辦並無整體交易保證。 | 隔離量測長對話、模擬斷電、檢查未完成操作。評估固定對話 ID、可恢復操作紀錄或獨立 SQLite，先通過數量、摘要、匯出和回退比對。 |
| 3　角色包與 Live2D | 語音試聽與暱稱對應仍綁定現有兩個角色。服裝、表情與模型參數未依角色和模型版本隔離。 | 第三角色只改設定及資產，A→B→A 仍保留正確外觀。缺失或損壞動作不得阻斷文字與基本語音。 |
| 4　來源、工作與工具 | 舊 handoff 與 Hub 背景流程仍有差別。跨日工作生命週期、OMI 主動資料、確認後對帳仍待分項落地。 | 以一個新來源及一個跨日延後操作驗證停用、故障、重啟和換角延續。已派送未知結果必須查原 owner。 |
| 5　效能與元件拆分 | 記憶同批候選仍有多次讀寫，語音事件定義分散，Qt controller 與附件／播報流程仍較集中。 | 按命名空間量測與合併寫入，補跨層事件相容測試，再逐項拆出職責。保留既有工具權限及 UI 契約。 |

## 驗證

從 repo 根目錄執行下列命令。腳本使用暫存工作目錄、合成資料、測試用 loopback 與離屏 Qt。它會在自己的程序內清除 KURO_ 開頭的環境設定。

```powershell
.\envs\kuro-llm310\python.exe -B -X utf8 docs/agent-runs/kuro-foundation-20261212/verify.py
```

- 2026-12-12 合併執行 184 項，全部通過、跳過 0 項，耗時 65.692 秒。範圍含 Core、Calendar、權限、Mail、Today、記憶、歷史、角色與離屏 Qt。實際 WS 使用測試迴圈位址與臨時埠。尚未進行全 repo 回歸或正式桌面驗收。
- 23 個相關 Python 檔案通過語法編譯及 Ruff 的 E9、F821、F822、F823 檢查。Markdown UTF-8 讀回、相對連結及 `git diff --check` 通過。
- 修正舊測試替身缺少 Calendar 及排程喚醒狀態、專案 fixture 缺少必要 prompt、工具事件 fixture 未先建立對話的問題。
- 本輪保留既有未提交內容，沒有 commit、push 或重啟。新測試與實作依賴工作目錄中的個人經歷模組，不能只取 HEAD 套用。
