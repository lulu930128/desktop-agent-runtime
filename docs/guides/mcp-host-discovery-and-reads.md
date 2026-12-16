# 桌寵 Host 的工具探索與來源交接

## 探索與選擇

`kuro_discover({})` 顯示當回合可用的服務、能力分類與數量。以 `service` 或中、英、日文 `query` 找工具，每頁最多 12 筆，沿 `next_offset` 使用相同篩選。模型可用 `detail: "full"` 看 owner 描述、操作語意、實際參數、列舉值及可用的使用指引。指定服務或載入工具時可取得 owner 指示。以 `available_only: false` 診斷不可用原因。需要確認的工具可以探索與載入，執行仍走原生確認。

`load` 接受 canonical name，限定 `service` 時也可用該服務的 wire name。下一次模型呼叫使用 `call_as` 與實際 schema。`mode: "append"` 保留其他已選工具。`replace` 為預設，有 `service` 時替換該服務的選擇，無服務篩選時替換整個選擇。推薦標記只協助選擇，執行仍檢查目前 scope、policy 及 owner schema。

| 目的 | 入口與語意 |
| --- | --- |
| 台灣工作區 | OMI owner 目前明示新任務使用 `omi-search::omi_open_tw_workspace_v4`。原 `omi_open_tw_workspace`、`_v2`、`_v3` 均可依完整 canonical name 載入，列為相容替代。Host 依實際廣告與 owner 指示判斷推薦。 |
| 專案調查 | 在 `project-workspace` 查 `inspect_project` 看概況、`analyze_code` 看符號或依賴、`search_text` 查文字、`investigate` 做綜合調查。實際支援 action、欄位與操作以當次 schema 為準。 |
| 學習 | `japanese-study::study_search_items` 和 `english-study::english_search_items` 各查所屬 Hub 的既有項目。`listening-audio::listening_get_attempt_result` 讀既有作答收據。建立、提交、合成等操作須按各自 owner 的權限、參數和回執判讀。 |
| 角色檔案 | 沿用當前角色的 personal file 工具與 AgentSpaces 授權。Workspace 引用僅來自當回合已授權的 Workspace 讀取。 |

跨服務交接保留實際欄位名稱、單位和身分。檔案 SHA-256、owner fingerprint、snapshotId 與操作回執各有不同用途。

## 公開網址與本機檔案

- `kuro-web::search_web` 搜尋後由 `fetch_content(url=...)` 或 `fetch_content(urls=[...])` 閱讀。Host 對每個 URL 套用原策略，整批通過才送給 Web。Web 傳回各筆結果或錯誤。支援 `response_mode` 的搜尋與閱讀預設 `compact`，可顯式要求 `evidence` 或 `debug`。沿 owner 回傳的來源、游標或快照取證。直接 MCP client 保有服務自身預設值。
- 在同一回合以原 owner 的 `job_id` 或 `batch_id` 等待明確 pending 的唯讀工作。取消、錯誤與無效 ID 都會停止。一般唯讀來源失敗保留在工具活動和模型結果，授權、寫入或結果未知的收據仍顯示。
- Workspace 先由 `workspace_info` 確認 root，再呼叫 `read_file(root, path, format="binary", delivery="inline", length=0, includeSha256=true)`。`path` 是受授權的相對路徑。將結果的 `file_ref` 原樣交給 `document-parser::parse_document` 或 `media-parser::parse_media` 的 `path`。Host 逐頁重驗 Workspace 授權、檔案與快照身分及 SHA-256，將核對後的檔案交給僅可讀取該暫存目錄的 parser 子程序。引用限當前角色與 turn，檔案改變須重新取得引用。每次重新解析引用都需要讀取並核對來源，暫存空間需能容納該檔。

## 重跑與回退

從桌寵 repo 根目錄用 PowerShell 執行。下列測試使用合成對話或獨立 stdio 子程序，不需要啟動 Launcher。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = ('.','Open-LLM-VTuber/src','Open-LLM-VTuber/tests','tests','Open-LLM-VTuber' | ForEach-Object { (Resolve-Path $_).Path }) -join ';'
.\envs\kuro-llm310\python.exe -B -X utf8 -m unittest test_compact_host test_mcp_m0_results test_discovery_progress test_dynamic_tool_turn test_native_tool_review
$env:KURO_VERIFY_HANDOFF = '1'
$env:KURO_VERIFY_PUBLIC_WEB = '1'
.\envs\kuro-llm310\python.exe -B -X utf8 -m unittest test_workspace_parser_handoff test_compact_web_stdio
```

第二組需要本機 Workspace 與已安裝的 split 服務。Web 測試讀取公開 example.com，另以保留的 .invalid 網域驗證批次部分失敗。回退時可在乾淨分支對交付的 Host commit 執行 `git revert <commit>`，重跑第一組。正式採用及回退均循 Launcher 原有重載流程。共用 checkout 有重疊 WIP 時，先比較該 commit 的逐檔差異再合併回退。
