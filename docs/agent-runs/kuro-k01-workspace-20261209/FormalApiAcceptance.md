# K01 Workspace 正式 API 驗收

2026-12-09，Asia/Taipei。五種寫入、同 ID 查詢、追加重放、拒絕與清理均通過。本 K01 驗收工作未修改產品、Owner 或權限，也未啟停服務。Checkout 為有既有變更的 main 5ab4730，VERSION 1.1.0。

## 正式採用與授權

- 前後 `.\kuro.cmd status --json` 均為 ready，restartRequired=false，Qt 36672、LLM 51788、Core 115384、Pet 127944，boot 4b9de88f64954612bb513e90303fbbb9，revision 0a517bf2a357d37d。中央 TTS 34284 仍運行。
- LLM 23456 的 GET /launcher/status 選中 qt-primary、kuro_01，profile 與預設專案相符。POST /launcher/tool-inventory 以空物件查唯一正式前端，project-workspace connected=true，59/59 allowed（清單允許數，未逐項實呼），scope.status=succeeded、mode=operate、write_enabled=true、reason=enabled、rule_count=5，契約 2026-11-20.1。
- 本機 mcp_servers.json 指向原 project_reading/.local/tray-settings.json，無舊 env 覆寫。其 writePolicyPath 指向 write-policy.json，檔案 SHA-256、正式 inventory、Qt workspace_info 與Reviewer 直接從 GPT 正式連線取得的回執一致。

```text
f9ae9b90f7dc02dff93f4bf0871de4c7741b97735de39d7182dbd0807f737f6a
```

Qt 第 11 輪 16:21:26 實呼 workspace_info（call_4e907b31），回報 stdio、2.0.0、build e236fc697dc9de00a9ba。GPT 經恢復後的 HTTP Owner 連線。兩者可讀 projects、mcp_tools、work、data、desktop、codex。前五根各允許下表五種操作，path 為 `**`、extensions 為 `*`，codex 無寫規則。這次實寫只在 projects，未逐根測所有排除項。

## Workspace 恢復與 GPT 讀回

獨立工作 `3c243533-88d2-41bd-9805-07296e442780` 透過 CC 執行 `RestartMcp`，由 `ensure_running` 恢復服務，exit 0、狀態 `Ready`。HTTP 核心新 PID 129356，`runtimeStartedAt=2026-12-09T08:13:34.204Z`。原 tunnel PID 133176 維持運行。Reviewer（root）已從 GPT 正式連線成功讀回 `workspace_info` 與 `git_status_summary`。原核心退出原因尚未定位。

## 正式會話與逐筆收據

後端沒有直接工具 invoke 路由，qt-primary 排他。透過 `.\kuro.cmd show --json` 和正式 WebEngine 新對話送出，經 /client-ws、原 ToolManager／ToolExecutor 到 Owner。沒有新增入口。只投影本輪 History 的 tool_call、回答與 Qt 文字節點。首輪中文鍵入失真，最後以 ASCII 重查。兩次 kuro_discover 曾回 unavailable，後續已載入並收到實際結果。

測試會話 `2026-12-09_16-14-58_64fa2e68ae2d406c8d52f5c8d839f63c` 共 11 輪、26 筆 Workspace 工具事件。目錄為 `projects/k01-1g5appp0yl`。下表時間是本機時間，call 欄為正式 tool_id 前綴。各操作均有 result_received=true，成功為 completed / actual_success。每個唯一 ID 均在正式會話呼叫 get_write_operation，另以同設定 Kuro SDK 唯讀查原收據核對。

| 輪／時間 | 工具與 call 前綴 | operation_id | 結果 |
|---|---|---|---|
| 2 16:16:23 | make_directory 62ada42f | 6cc240a2-5114-4ba2-b856-56a33f9ac615 | 建立目錄 |
| 3 16:17:08 | create_text_file 08f0b20c | 8cdea04f-2e34-45f0-bca8-c1718b6560c6 | 無效 JSON，PARSE_ERROR，applied=false，檔不存在 |
| 4 16:17:47 | create_text_file b41d47ef | ebdd09c8-a118-4944-b37e-856240dc8b9d | probe.txt 為 alpha，A |
| 5 16:18:25 | append_text_file 98812df4 | 565c2ece-fb90-473f-aca4-0938c6a86da0 | 追加 -once 共 5 bytes，A → B |
| 6 16:18:47 | append_text_file 3a7ae4bb | 565c2ece-fb90-473f-aca4-0938c6a86da0 | 同參數重放，仍為 B |
| 7 16:19:18 | patch_text_file d6cfde1b | fd42f073-4dc9-4732-ac49-f5bcaf3ff0cc | expected_sha256=B，精準替換 alpha 為 beta 一次，C |
| 8 16:19:54 | create_text_file 9626b52d | 96a77ea0-ce9d-4513-9bc3-f70dff9bd4cc | probe.json 為 `{"mark":"beta","n":1}`，D |
| 9 16:20:24 | update_json_value 9792bb49 | 786c5a9f-40fb-4323-8551-a28778cb09f8 | expected_sha256=D，/n 改為數字 2，mark 保留，E |
| 10 16:20:58 | create_text_file 617eb1c0 | 910c766d-7b07-4b5b-9a61-1fcdcec79f22 | codex/k01-1g5appp0yl-deny.txt，PATH_DENIED，applied=false |

第 3 輪是測試內容缺少結尾大括號，確認未套用後才另用新 ID。第 10 輪事件為 error / owner_denied，Qt 文字確認已送達且未套用，目標前後均不存在。沒有未決寫入。

每次成功檔案操作及重放均有正式 read_file 事件。以下 SHA-256 由本機逐步讀回並與 Owner 收據核對。追加兩次是不同實呼，正式回答分別回報 replayed=false、true，兩次皆為 10 bytes 的 alpha-once。History 的 content_preview 有長度限制，重放判定合併兩筆事件、回答、原收據與未變的檔案。單查收據也會得到 replayed=true。

```text
A 8ed3f6ad685b959ead7022518e1af76cd816f8e8ec7ccdda1ed4018e8f2223f8
B 0badd0e153320fe283f7046e8b223d3791c1fd33df48d38b757c733cfabd932a
C 5f14f65f953cc1465685dbb0e687ed2041df77724facb0fdaa7332bd2e363d88
D 8e9191aa8172c75864c78fe3428e97c22e4fd332359f873591b14ea75d09c7d1
E f7fd4a7add688f73f1feca98a0617dc78fefe53a98c892b97aa359ad3bc5abfc
```

## Reviewer 跨通道核對與封版範圍

Reviewer 從 GPT 正式連線以 `get_write_operation` 查回下列原 ID。雜湊前綴對應上表 A–E。

| ID 前綴 | 獨立核對結果 |
|---|---|
| `6cc240a2` | 成功建立一個目錄。 |
| `565c2ece` | 追加 5 bytes，雜湊由 `8ed3f6ad` 變為 `0badd0e1`。 |
| `fd42f073` | 修改後雜湊為 `5f14f65f`。Reviewer 另用 GPT `read_file` 直接讀到 `beta-once`，9 bytes，與收據一致。 |
| `786c5a9f` | `/n` 從 1 更新為 2，雜湊為 `f7fd4a7a`。Reviewer 嘗試直接讀取時 JSON 已清理，最終內容依正式 `read_file` 事件、本機精確內容與雜湊比對、Owner 收據核定。 |
| `910c766d` | Owner 拒絕寫入，`PATH_DENIED`、`applied=false`。 |

Reviewer 已獨立核對清理（`e4f72`、`b735`）及 Runtime 狀態（`97c6`）。G0–G4 均通過，僅「Workspace 權限對齊」局部封版。Memory Core、OMI 全市場 freshness、獨立 Chat Completions live 驗收仍待處理。K01 與整體產品尚未封版。

## 獨立唯讀核對與清理

在 repo 根目錄執行下列 PowerShell。另可從 GPT 或 Kuro 呼叫 `get_write_operation({"operation_id":"上表 UUID"})`，投影 ok、changed、applied、code、old_sha256、sha256。成功收據使用 ok 和 changed，部分沒有 applied 欄。正式事件可依上方測試會話及 call 前綴核對。勿重送已清理的操作。

```powershell
.\kuro.cmd status --json | ConvertFrom-Json | Select-Object pid,boot,revision,phase,restartRequired,pids
$i = Invoke-RestMethod http://127.0.0.1:23456/launcher/tool-inventory -Method Post -ContentType application/json -Body '{}'
$i.services.'project-workspace'.scope | Select-Object status,mode,write_enabled,reason,rule_count,policy_digest
($i.tools | Where-Object { $_.allowed -and $_.name -like 'project-workspace::*' }).Count
Test-Path -LiteralPath 'C:\project\k01-1g5appp0yl'
```

清理前確認唯一目錄只有兩個預期普通檔案，最終雜湊為 C、E。逐檔刪除後以非遞迴方式移除空目錄，Test-Path=False，臨時工作目錄也已移除。保留 Owner 收據和新測試會話供核對。Qt 已回到原本可見的今天與行事曆面板，未切回私人會話。未驗其他模組。
