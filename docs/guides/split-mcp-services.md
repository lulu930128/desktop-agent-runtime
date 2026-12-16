# 桌寵的五個獨立 MCP 服務

ENG-20261216-MCP-L4。Launcher 與 Conversation Runtime 共用本機選擇，五個服務的程式與 Python 環境在各自的專案。每個 stdio 入口使用 `C:/GPT_MCPtool/<project>/.venv/Scripts/python.exe -B C:/GPT_MCPtool/<project>/server.py`。Runtime 驗證初始化時的 server ID，再按角色、工具政策與 turn scope 分發。

## 兩角色 stdio 實測清單

| 專案 | Server ID | tools/list 的實際 wire name |
| --- | --- | --- |
| web_research | kuro-web | get_current_time、search_web、smart_search_web、advanced_search_web、fetch_content |
| document_parser | document-parser | parse_document |
| media_parser | media-parser | parse_media |
| mail_service | kuro-mail | mail.auth_status、mail.auth_start、mail.auth_finish、mail.list_unread、mail.search_recent、mail.get_message_summary、mail.get_message_detail、mail.daily_brief、mail.refresh |
| calendar_service | kuro-schedule | schedule_status、schedule_list、google_event、calendar_receipt、calendar_withdraw、google_write、local_schedule_write |

`kuro_01` 與 `yumi_01` 的角色設定啟用 Web 時，可探索兩個 parser。直接讀檔限該服務的 inbox。公開網址沿 `kuro-web::fetch_content`，由 Web 安全下載，再用單次下載目錄授權兄弟服務的 bridge。Runtime 內的 `kuro-filesystem::search_past_conversations` 保留角色、專案與當前 history scope。

Web 與 Media 的讀取可能先回 `in_progress`。ToolExecutor 在同一回合帶原參數、原 job ID 與正值 `wait_seconds` 等候到終態。取消、來源錯誤、失效 ID 或 ID 改變會終止該次操作。新 session 無法續用舊 ID。分頁的 `next_offset` 表示仍有後續內容，和 pending 工作有不同用途。Media 每次等待最長 15 秒，可分段處理長片。Document 的 discovery 維持短逾時，同步文件讀取有 30 分鐘預算，可用 page、offset 與 limit 限定多頁 OCR。超過預算仍可能逾時。

Calendar 僅向固定 command 與 script 配發原 Launcher 的 Core URL、token 與 instance。寫入經既有確認、操作識別與回執。Mail 工具與唯一的 Launcher 背景 poller 共用明確的 `KURO_GMAIL_PRIVATE_DIR` 和原有 lock。poller 以取得鎖後的 PID 回執和 `mail_revision.py` 的七檔摘要核對。單封信 CLI 的維護入口為 `mail_service/mail_message_reader.py`。

## 本機採用與回退

在桌寵 repo 根目錄執行。先完成下節驗收，再選擇 `split`。這些命令只設定下一次啟動的選擇。

```powershell
.\envs\kuro-llm310\python.exe -B -m kuro_launcher.split_services status
.\envs\kuro-llm310\python.exe -B -m kuro_launcher.split_services split
```

本機選擇存於被 Git 忽略的 `local_state/mcp_services_mode`。原 `Open-LLM-VTuber/mcp_servers.json` 保存其他服務及本機設定。split 取代既有 Web、Mail、Core stdio 的啟動路徑，兩個 parser 使用固定 ID、工具白名單與唯讀註記。外部服務後續遺失或握手失敗會回報不可用。舊 `local_mcp` 的 Web、Mail 與 Schedule 程式只供明確回退，歷史查詢仍用原 Runtime。Launcher 正常下次啟動後可核對 boot/disk adoption。回退時執行下列命令，在適當時間正常重開 Launcher。

```powershell
.\envs\kuro-llm310\python.exe -B -m kuro_launcher.split_services legacy
```

## 重跑整合驗收

使用安裝好的五個入口。以下測試用臨時 Core、合成信件目錄、文件及字幕，並從兩角色宣告產生 Launcher 設定。公開閱讀會向固定版本的 Mozilla PDF 與 MDN WebVTT 發出 GET。測試檢查回到模型的引文、頁碼與字幕起訖秒數，也確認單次模型呼叫在同一個 turn 消化 pending。無網路時公開測試會回報來源錯誤。

```powershell
$env:PYTHONPATH = "$pwd;$pwd/Open-LLM-VTuber;$pwd/Open-LLM-VTuber/src;$pwd/Open-LLM-VTuber/local_mcp;$pwd/tests;$pwd/Open-LLM-VTuber/tests"
$env:KURO_TEST_SPLIT_STDIO = '1'
$env:KURO_TEST_PUBLIC_READING = '1'
.\envs\kuro-llm310\python.exe -B -X utf8 -m unittest -v test_split_services
.\envs\kuro-llm310\python.exe -B -X utf8 -m unittest test_mail_poller_runtime test_runtime_revision test_calendar_tools test_k01_registry test_mcp_m0_policy test_turn_recall
```

2026-12-16 兩角色各自透過 ToolSelection 與 ToolExecutor 取得 Mozilla PDF 第 1 頁的「Type Specialization」，以及 MDN 字幕第 2.01 至 3.50 秒的「This is the first subtitle.」。兩項公開閱讀及本機合成字幕均從 `wait_seconds=0` 開始，每次由一個模型工具請求取得終態。直接 client 結束 session 後，Web 回報 `job_unknown_or_expired`，Media 回報 `JOB_UNKNOWN_OR_CHANGED`。隔離 Mail poller 的 PID 回執與磁碟摘要同為 `21ff66d342e4de30`，停機後可重新取得原鎖。

正式角色設定已在記憶體內冷組合並讀回，五組 command 與 args 均指向獨立服務。現有 Launcher 與對話未重啟，真實模型及活躍會話的採用待正常重開後驗收。
