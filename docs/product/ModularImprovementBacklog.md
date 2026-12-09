# Kuro 模組化改善清單

- 盤點日期：2026-12-08（Asia/Taipei）
- 專案基線為 desktop-agent-runtime main，5ab4730。K01 已記錄本日實作與正式 Windows 桌面驗收，K02–K11 延用原盤點。
- 用途：各模組可獨立選擇、加強、實作及驗收；編號不是開發順序。此文件不是全案重構計畫或實作授權。
- 起初盤點時未觀察到 Kuro 設定埠監聽。修復後已由正式啟動器啟動桌寵，六輪桌面結果及當次採用指紋見 K01。

## K01 工具使用與能力整合

掃描日期為 2026-12-08，原始碼基線為 `main@5ab4730`。本模組可逐項修改。下列「函式重播」使用該版的實作與可控輸入，「外部實測」表示真的收到服務回應，「桌面驗收」指從 Qt 聊天送出，到模型收到結果並向使用者正確回報。三者各有自己的判定範圍。

### 已確認的使用方式

**Kuro 預設可以自行查公開網路。** 遇到需要最新資訊或查證來源的問題，可以直接搜尋、開網頁讀資料，無須等使用者先說「可以上網」。現行 `tool_policy.json` 已將 `search_web`、`smart_search_web`、`advanced_search_web`、`fetch_content` 設成可執行的 `read_only`。這裡的唯讀包含向外送出搜尋與讀取請求。K01-01 記錄的是特定句子會觸發的程式誤判。

| 使用者的說法 | 應有的行為 |
|---|---|
| 「幫我查最新資料」或未特別限制來源 | Kuro 依問題需要自行搜尋並讀來源。 |
| 「不用特別上網，讀這份 README 就好」 | 直接讀指定文件。輕度偏好不應建立全域或持續的禁用狀態。 |
| 「這次不要上網，只讀本機」 | 這次只從本機取得資料，繼續提供本機讀檔工具。 |
| 「這次任何工具都不要用」 | 只在本輪全面停用工具，下一輪恢復平常設定。 |

### K01 本輪修復與驗證紀錄

2026-12-08，Windows 工作樹以 `main@5ab4730` 為基線。工程工作 `52ed5910-d016-48a5-b867-0f7bcffc1da3`，實作回合 `01a253d0-915b-74f3-bdf4-fe4040bc1054`。本節記錄修復後結果。後方盤點表保留原始症狀，供回歸時對照。

| 項目 | 修改與實測結果 |
|---|---|
| K01-01／10／03　工具範圍、子任務與錯誤原因 | 一般網路查詢、指定來源、引用句及全面禁用分開處理。「不要上網，改用 OMI 讀快取」可走 canonical `omi_ask`；單字 `stock/work`、檔案 `portfolio/README.md` 及字典成功／行情缺資料的混合任務，獨立回放均保留對應結果。用真實 OMI v4 的公開資料重播，12/7 收盤能回答最近已完成交易日，不能充作 12/8 當天報價、另一標的或分析師目標價。模型 429、本機尚未送出與 Owner 已拒絕有不同收據。 |
| K01-02／04／05　載入、重新列單與參數 | 同批合法工具加錯名回 partial，合法項可繼續。兩筆並行冷讀接第三筆循序讀，列一次清單、執行三次；真正的 schema 變動會在舊呼叫送出前停下來。Normal 搜 9 筆、Deep 搜 2 筆、Fast 搜 6 筆且取 2 頁、讀 10,000 字元均保留輸入。 |
| K01-11　業務回執與重試 | 實際 FastMCP stdio 區分空參數、查詢成功零筆和供應商失敗。公開唯讀查詢首次逾時後，再查相同參數可成功。真正寫入結果未知時沿用原操作識別查收據；已套用不重送、已確認未套用可恢復、待處理或證據不足維持未知。複驗涵蓋 Windows 反斜線及大寫 UUID。 |
| K01-08　跨層等待 | Web／OMI 的預設等待分別調至 75／120 秒，顯式設定優先。依據為 Web 內層 60 秒預算及實測 OMI 約 90 秒才回終態；75／120 是 Kuro 的工程預設，並非服務保證。TW 全市場 freshness 的業務結果與單一標的分開驗收。 |
| K01-13　大檔文字分頁 | 真實 Workspace 的 611,815 bytes `uv.lock` 以七頁可讀文字重組，與 Owner 的 SHA-256 一致。另以 11,250,000 bytes、含中日文、emoji、CRLF 的合成檔檢查跨 8 MiB 及 UTF-8 邊界，116 頁重組一致。合法格式化 JSON 逐字保留。遮蔽區段須標明檔案內容不完整。 |
| K01-07／12／06　Workspace 身分、設定採用與確認 | Workspace 的權限依 Kuro 身分讀取。正常專案讀取與擴大日常寫入授權可獨立判定；這次只在原有授權目錄做可逆寫入、同 ID 查收據、讀回與清理。確認由原生 Qt 發起並綁單次操作；設定頁可核對活躍 executor 的 policy digest。 |
| K01-09　相容模型串流 | 同一個 Chat Completions client 先後遇到空 choices、分段工具參數，以及單輪不支援工具的事件，受控重播可完成組裝與下一輪呼叫。外部 Responses 實呼與相容分支重播各自判定。 |


#### 正式 Windows 桌面驗收

2026-12-08，從 `桌寵啟動器.vbs` 啟動正式 Qt，在同一個新對話裡依序送出六輪。每輪核對桌面答案及正式 History 的工具事件。最後一輪沒有提供網址，也沒有另外授權上網。

| 順序 | 使用者任務 | 正式桌面答案及工具事件 |
|---|---|---|
| 1 | 直接讀專案 VERSION | Workspace `read_file` 成功，答 `1.1.0`。 |
| 2 | 不用查網路，直接讀 VERSION | Workspace `read_file` 成功，答 `1.1.0`。 |
| 3 | 讀取指定的 example.org | Web `fetch_content` 成功，答 `Example Domain`。 |
| 4 | 本輪不要用任何工具 | 答「收到。」。本輪零工具呼叫。 |
| 5 | 下一輪再讀 VERSION | Workspace `read_file` 恢復，答 `1.1.0`。 |
| 6 | 找 Python pathlib 官方文件，說明 Path.cwd() 並附來源 | Web 依序執行 `search_web` 與 `fetch_content`。答「代表目前工作目錄的 Path 物件」，附 docs.python.org 官方頁面。以相同查詢經 Kuro Web 服務重播，DuckDuckGo HTML 成功，Brave 付費備援保持停用。 |

正式啟動指紋為 `e757edd5a332542481b0f8219f1a405588e6f23f27c0edb5c0bc78fb818fb430`。Ed25519 簽章及 5 個資產均通過驗證。當次 Qt PID 為 68592，Conversation／Pet／Core 使用 23456／23567／23569。正式設定頁顯示執行中工具政策版本一致，當前對話已配對 Qt 原生核准。安裝版本號仍為 `1.1.0`，當地工作樹已採用修復。尚未建立 Git commit、推送遠端或公開發行。

#### 補充驗證與回復

- Runtime 的 25 個相關測試模組通過 207 項，Qt／設定／核准通過 21 項，前端 Node 通過 6 項。Ruff 的 F821、F811、Python 語法及 `git diff --check` 通過。另有兩個 Qt candidate 的 Memory 測試失敗，已用原 HEAD 的 adapter 重現，保留為基線問題。尚未執行全產品測試。
- 正式 OpenAI Responses 請求收到 HTTP 200，正式 Qt 六輪另有桌面及工具事件佐證。Chat Completions 相容分支以受控串流驗證，獨立正式相容端點仍待實呼。
- 確認與取消在隔離的簽署 Qt 環境用真實時鐘服務驗證。核准執行一次、取消零次、重送同一決策不增加執行，未配對時顯示未送出及恢復方式。未啟動正式個人信箱的 OAuth 流程。
- Windows Workspace 另以 9,000,042 bytes 文字走 93 頁，SHA-256、UTF-8、CRLF 及尾段一致。含遮蔽區段的範例保留後續可讀文字並回報 `complete=false`。
- 五份修補檔均從基線正向套用再反向還原並核對內容。反向順序為批 5 至批 1。依序對應批 1 至批 5 的 SHA-256 前 12 碼為 `8acacd8b4642`、`bee5edec2081`、`3db6d2ddc492`、`4225e071f0ed`、`c9e4d7fec6ad`。如需回復桌面顯示，對應原簽署 bundle 指紋為 `1fa9b164…`。本機暫存證據目錄為 `%LOCALAPPDATA%\Temp\k01-61b2da7e6bb349558aca37da7b57c222`。


#### GPT 與 Kuro 的同條件對照

2026-12-08 下午沿用上午的請求重測。前一輪「兩項參數 schema 無效」的說法在此更正，實際有問題的是工具的輸出宣告。

| 問題 | 直接從 GPT 呼叫服務 | Kuro 的差異及原因 |
|---|---|---|
| 外部 Memory Core | 13:25 呼叫 `memory_overview` 回 `ok=true`、索引 `healthy`。 | 10/31 的停接驗收刻意要求八項外部唯讀記憶不進模型清單，同時保留本機聊天歷史及八項合約供日後恢復。當前角色仍顯示啟用，正式的 `mcp_servers.json` 沒有登錄這個服務，因此請求根本未送出。現有紀錄能證明當時有意停接，未記載更深一層的產品理由。 |
| Workspace 診斷工具 | `workspace_runtime_status` 回 `SELF_OBSERVATION`、`operate`。以 `mcp_component_diagnostics` 查 Memory Core，回通道 `CONNECTED`、元件 `Ready`。 | Workspace 的診斷契約將已為 `null` 的欄位再設為可空，產生 `type: ["null","null"]`。Kuro 載入時驗證輸出定義，過去連工具都未提供給模型。問題不在使用者傳入的參數。 |
| OMI 台灣整體資料新鮮度 | 與 Kuro 完全相同的 `market=tw`、`cache_only`、不刷新、不含盤中行情。捷徑 91.811 秒回 `INVALID_ARGUMENT`／`timed out`。同參數使用 `omi_ask` 91.035 秒回 `OMI_BACKEND_TIMEOUT`、`stage=backend_transport`，未收到 HTTP 狀態碼或 request ID。 | Kuro 目前可等待 120 秒。兩端最後都等到 OMI MCP 的 HTTP 用戶端約 90 秒逾時。相同請求只加 `2330`，2.899 秒回 `data_available=true`、`quality_status=partial`。全市場分支會彙總歷史日線、修訂及其他六類資料，目前沒有逐查詢耗時可歸因到特定 SQL。 |

可回查的原始位置有 `Open-LLM-VTuber/tests/test_paos_local_memory_routing.py` 的八項停接測試，以及 `docs/agent-runs/kuro-shared-mcp-routing-20261031/MemoryPausePaosAcceptance-20261031.jsonl`。Workspace 的共用欄位建構在 `project_reading/src/runtime-diagnostics-contract.ts`，Kuro 載入與呼叫在 `mcpp/tool_schema.py`、`mcpp/tool_adapter.py`、`mcpp/mcp_client.py`。OMI 的逾時分類在 `OMI_search/server.py`，市場彙總從 `backend/app/ai/market_context/taiwan_freshness.py` 進入。

#### Workspace 同權限正式驗收（2026-12-09）

**Reviewer 獨立審查 G0–G4 均通過，僅「Workspace 權限對齊」局部封版。** Memory Core、OMI 全市場 freshness、獨立 Chat Completions live 驗收仍待處理。K01 與整體產品尚未封版。

12/08 工程回合 `01a2541e-1e1d-76f3-8da0-3a4518030056` 後，12/09 正式驗收回合使用新 Qt History `2026-12-09_16-14-58_64fa2e68ae2d406c8d52f5c8d839f63c`，共 11 輪、26 筆 Workspace 工具事件。逐筆操作 ID、雜湊和跨通道證據見[正式 API 驗收紀錄](../agent-runs/kuro-k01-workspace-20261209/FormalApiAcceptance.md)。

- 正式 Qt PID 36672、LLM PID 51788，boot `4b9de88f64954612bb513e90303fbbb9`，revision `0a517bf2a357d37d`。清理後 Runtime 仍為 `ready`，`restartRequired=false`。
- Kuro 沿用原 Workspace 設定。正式 inventory、第 11 輪 `workspace_info` 與 Reviewer 從 GPT 正式連線讀回的政策指紋一致，完整 SHA-256 為 `f9ae9b90f7dc02dff93f4bf0871de4c7741b97735de39d7182dbd0807f737f6a`。六個可讀根目錄中，`projects`、`mcp_tools`、`work`、`data`、`desktop` 各有一條寫入規則，路徑 `**`、副檔名 `*`。第六個 `codex` 無寫入規則。個別操作仍由 Owner 驗證。
- 正式 Qt 經原 ToolExecutor 實呼建目錄、建立文字、追加、精準修改及更新 JSON，五項均成功並查回原收據。成功寫入樣本限於 `projects`，未逐根實寫。追加以同 ID、同參數再次送達，內容仍為 `alpha-once`，10 bytes，雜湊未變。
- `codex` 對照由 Owner 回覆 `PATH_DENIED`、`applied=false`，未建立檔案。另一次 `PARSE_ERROR` 源於測試 JSON 缺少結尾大括號，確認未套用後才用新 ID 測試有效內容。兩個測試檔與唯一目錄均已清理。

#### Workspace 寫入權限對齊（2026-12-08 歷史狀態）

使用者於 2026-12-08 明確指定，Kuro 可在原 Workspace 已開放的範圍建立、追加及修改文字檔。下午工程工作在 13:46 台北時間完成，回合為 `01a2541e-1e1d-76f3-8da0-3a4518030056`。13:47 查到正式桌面與後端仍在線，後端 PID 148236 與改動前相同。以下區分磁碟上的設定、測試執行與正式桌面採用。

| 查核 | 結果 |
|---|---|
| 寫入政策的來源 | 本機 `Open-LLM-VTuber/mcp_servers.json` 指向原 Workspace 的 `project_reading/.local/tray-settings.json`。Kuro 每次啟動 Workspace 子程序都讀取這份設定。舊測試目錄覆寫已移除。根目錄、額外排除、寫入政策與收據目錄跟隨原服務。單根、多根、未填額外排除、由 Owner 採用預設單根皆已驗證。 |
| GPT 端實際權限 | `workspace_info` 回 `operate`、`enabled=true`，政策指紋 `f9ae9b90f7dc…`。六個根目錄中，`projects`、`mcp_tools`、`work`、`data`、`desktop` 有寫入規則。`codex` 可讀，沒有寫入規則。原服務持續裁決個別路徑、檔案及寫入操作。 |
| Kuro 已驗證 | Kuro 新程式載入相同指紋及六個根目錄的設定。五項寫入與查收據交由 Workspace 原授權裁決。使用 Kuro 正式 MCP SDK 1.15 的隔離程序，53 項可載入、輸出定義錯誤 0 項。兩個先前被排除的診斷工具都能實呼，元件診斷在此環境回 `UNVERIFIED`，這是業務狀態。GPT 端呼叫同項診斷曾回 `Ready`。讀 VERSION 取得 1.1.0，原有 .venv 排除仍由 Workspace 拒絕。 |
| Windows 測試程序的限制 | 工程程序檢查 Workspace 共用收據目錄的實體路徑時收到 `EPERM`。該程序中的服務回 `invalid_policy`，不宣告寫入工具。正式使用者程序尚無此錯誤的實測證據。 |
| 正式桌寵仍待驗收 | 13:47 `/launcher/status` 回 200，Qt 與 Pet 通道均已連線，仍由原後端提供服務。工程工具未能操作已登入 Windows 的 Kuro 視窗。存妥工作後可在系統匣選「重新啟動 Kuro」。在新會話先讀 `workspace_info` 核對 enabled、指紋和根目錄，再用舊測試目錄外的驗收檔，走建立、追加、精準修改、讀回及同一操作識別的收據。這些正式寫入步驟仍待驗證。 |
| 測試與回復 | 7 組針對性回歸共 52 項通過，`git diff --check` 通過。另以 SDK 1.29 重播分頁與輸出型別正反例。可回復本輪 Python 與本機設定差異、重新啟動 Kuro。未 commit 或 push。 |

#### 上午第一輪結束時尚未解決的狀況（歷史紀錄）

| 狀況 | 實測與範圍 |
|---|---|
| OMI 台灣全市場資料新鮮度 | `omi_read_data_freshness` 約 90 秒後收到 OMI 本身的錯誤。Kuro 有等到並呈現來源終態，全市場資料仍未取得。單一標的查詢有獨立成功證據。後續根因在 OMI 服務追查。 |
| Memory Core 及個別 Workspace 工具 | 正式啟動後 9 個已註冊服務都可列單，共宣告 220 項，其中 191 項列為可呼叫。Memory Core 雖在角色設定啟用，未進入執行中的 registry，模型無法探索。當時 Workspace 有兩項輸出 schema 無法載入（已由下午對照確認）。191 是清單結果，六輪桌面案例未逐一執行全部工具。 |
| Workspace 寫入 | 在 Kuro 原授權路徑 `docs/agent-runs/kuro-production-tools-20261123/workspace/**` 實測建立、查收據、讀回及清理。範圍外請求由 Workspace 回 `WRITE_POLICY_DENIED`。當時尚未指定日常寫入範圍，下午已決定沿用 Workspace 的原授權。 |
| 驗收邊界 | 六個日常工具情境已通過正式桌面。外部個人信箱授權、獨立 Chat Completions 正式端點，以及全產品發行分開追蹤。 |

### K01 工具使用修復計畫

**可驗收目標**　從正式 Qt 聊天提出任務，Kuro 能自行使用完成任務所需且已授權的工具，答出來源實際回傳的內容。使用者限用某個來源時，只影響該範圍。失敗時，畫面說得出卡在哪一步、請求有沒有送到服務、已完成的部分有哪些。

**起點**　基線為 `main@5ab4730`、Kuro 1.1.0。Windows 診斷 `52ed5910-d016-48a5-b867-0f7bcffc1da3` 已重現送到模型的工具數量有誤。字典與檔案答案遭覆蓋的證據來自原始互動迴圈重播。正式 Qt 在盤點時未運行。下列保留開工時的各批規格，實作與正式桌面結果記於前節。

#### 第一批　讓日常對話能用對工具、看見答案

| 可獨立提交的工作 | 修改位置與做法 | 通過條件 |
|---|---|---|
| **K01-01　工具限制只對本輪指定範圍生效** | 從 `tool_catalog_manager.infer_tool_intent` 與 `basic_memory_agent` 移除「命中否定字串就關閉整輪」的連動。一般對話維持 discovery，讓模型依任務選工具。使用者明確指定來源時，在現有選取與執行流程落實該範圍。以工具實際用途、資料來源判斷，不用 `localhost` 網址猜測它是否會查外網。[1][2] | 「查最新文件」直接上網。「不用特別查，讀 README 就好」能讀本機。「不要搜尋網頁，改用 OMI 讀快取」能讀指定 OMI 資料。明確本輪全面禁用時，模型可見工具與 Owner 呼叫數同為 0，下一輪正常復原。引用待翻譯句中的「不要查」不改變本輪工具設定。 |
| **K01-10　讓任務所需的證據決定答案** | 調整 `basic_memory_agent` 兩種模型迴圈的最後答覆，以及 `tool_executor` 的市場證據判定。工具目錄或純字詞命中可協助探索；只有真的在回答市場問題時，才檢查收到的標的、能力、時段及品質。沿用 OMI 本身提供的欄位。混合任務若只完成其中一項，分別呈現結果。[1][3][5] | 字典 `stock/work` 都呈現詞義；`portfolio/README.md` 和對照目錄都呈現檔內指定內容。詢問 2330 時，僅有 OMI 健康或能力目錄回執，不能據此回答股價。複合請求中 OMI 失敗時，仍看得到已取得的詞義。 |
| **K01-03　把真正的失敗原因帶到 Qt** | 沿用 executor 的 `reason_code`、傳輸收據與 Qt 狀態事件。分出模型 429、工具未載入、參數錯誤、傳輸失敗、Owner 拒絕。保留最早能解釋該次失敗的原因與後續影響。這批處理 Kuro 已知道原因卻覆寫它的情況；服務回應格式本身判錯由 K01-11 處理。[2][3][4] | 用同一個合成 429 對照普通問題和市場問題，兩者都呈現模型限流。模擬 stdio 起不來時，傳輸是失敗點、Owner 呼叫為 0。另測一次真正的 Owner 拒絕，畫面能區分兩者。 |

第一批可拆成對話路由／答案與錯誤呈現的小提交，在同一組案例合併驗收。翻譯引用句、詞典、混合任務都是回歸樣本；不要把每句樣本另外硬編成一條放行規則。實作優先用既有 agent、回合選取和工具回執，無須先增加獨立分類服務或固定工具回合數。

#### 第二批以後　依實際工作分開修改

| 批次與範圍 | 動哪些既有元件 | 各批完成條件 |
|---|---|---|
| **二　探索、載入與實收參數**　K01-02／04／05 | 改 `ToolSelection.discover`、`ToolManager`、`MCPClient.call_tool` 與 `_apply_thinking_power`。保留現有明確替換選取的語意。混合合法與錯名時回報各項結果及有效選取，讓模型下一輪能繼續。對同一已驗證連線重用工具清單，實際換連線、Owner 宣告變更或 schema 不符時再更新；每次操作仍受有效政策與 Owner 約束。思考模式只補未提供的搜尋參數。[2][4][5] | 先讀檔再用檔內詞查字典，兩個 Owner 都有實際回執。錯名不拖垮合法讀取；同批尚未取得 schema 的呼叫有可執行的下一步。同連線重複讀取，比較前後 `tools/list`、`tools/call` 次數及耗時，另測 Owner 更換 schema。Normal 9 筆、Deep 2 筆、10,000 字元在 Owner 實收處保持原值，省略參數時預設仍有效。 |
| **三　讓來源結果與工作終態可信**　K01-11／08／13 | 分三項獨立交付。① 在 Web／Mail adapter 與 `normalize_result` 以服務的結構化錯誤保留業務成敗，支援過渡期現有回應。② 比對 MCP、Web 工具和 OMI Owner 各層期限及實際收據。③ Workspace 大檔沿用已支援的位移、分頁與 snapshot 保持可續讀，模型顯示的長度獨立處理。[4][5][8][9] | 空參數、合法零筆、成功、來源拒絕、寫入後結果未知能區分。未知寫入使用原 operation ID 查收據。慢但成功的 Web 讀取能取得結果；重測 TW 整體 freshness 的原查詢並記錄來源終態，單標的僅作對照。以跨越既有 8 MiB 界線的檔案讀到最後一段，依同一 snapshot 核對總長度與摘要。 |
| **四　實際權限、設定採用與確認後續跑**　K01-07／12／06 | 分三項獨立改。先區分歷史檔案服務與 Project Workspace，提示採用 Kuro 自己的有效身分。再讓設定頁的 policy digest 與活躍 executor 一致，或清楚顯示仍待套用。對真正需要確認的操作，沿用現有 Owner 預覽、操作身分及 Qt 確認流程，補上核准後續跑或取消。[2][6][7] | 一般專案讀檔可獨立驗收。若要開放日常寫入，先由使用者指定需要的目錄與操作，在該範圍可逆寫入並讀回，越界回原始原因。開／關單一工具後在同一工作階段實呼並核對 digest。確認、取消、同一確認重送三案中，分別只執行一次、零次、維持原收據。 |
| **五　相容模型串流**　K01-09 | 修 `openai_compatible_llm` 的 Chat Completions 分支，先處理空 choices，再決定是否有工具事件；區分當輪不支援與同一 client 後續使用的端點／模型能力。[3] | 重播空 choices、正常工具串流、一次「不支援工具」後的下一輪。相容端點可用時補實呼，並驗正式 Responses 原有工具流程。此項可獨立交付。 |

第二批的參數保真、第三批的結果解析、第五批的串流可獨立先做。寫入確認的重送驗收會用到 K01-11 的「結果未知」語意。第一批能否改善一般查詢，不取決於開放 Workspace 寫入、恢復外部 Memory Core 或等候 OMI 全市場查詢修復。

#### 從重現到正式桌面驗收

1. **先取正式 Windows 基線，可與第一批實作平行。** 在正常 Launcher／Qt 使用者環境記下執行版本、設定採用狀態與工具清單。從 Qt 做一筆專案讀檔、一筆查詢公開頁面。比對正式程序能否建立 stdio、實際是否抵達服務。上次已知 Temp 拒絕僅發生在 Plan 診斷環境；正式路徑重現後才處理對應的環境原因。
2. **用舊版確定會失敗的案例驗證每個改動。** 優先沿用 `Open-LLM-VTuber/tests/` 的 `test_no_tool_query_truth.py`、`test_tool_catalog_market_routing.py`、`test_dynamic_tool_turn.py`、`test_tool_argument_diagnostics.py`、`test_mcp_m0_results.py`、`test_web_research.py`，以及根目錄的 `tests/test_g2_tool_settings.py`。依修改範圍補缺的對照案例。429、結果未知與逾時注入使用可控重播；不靠故意觸發真實限流或執行不確定寫入來驗收。
3. **正式 Qt 用同一個回合串起證據。** 記錄模型可見的工具、選取結果、該 Owner 有無收到呼叫、來源結果以及畫面最後回覆；已有回合或請求識別即可。讀檔用測試檔裡未寫進提示的辨識值；要求實際上網時，同時核對搜尋或取頁收據與頁面出現的細節。全面禁用的控制組再接一輪一般請求，確認沒有殘留。工程重播能證明分支，外部直連能證明服務，正式入口讀回才證明使用者可用。
4. **各批單獨判定與回復。** 保留基線版本、可重跑步驟、改動差異與每案結果。某批若造成回歸，回復該批程式或該次明確修改的設定，重跑受影響案例。來源端例如 TW freshness 仍逾時時，Kuro 的正確報錯與來源資料是否可用各有自己的驗收結果。正式 Qt 尚未取得讀回前，將桌面項目保留為待驗。

**交付邊界**　第一批的工程成果是正式對話裡能正確選工具、保留已取得的答案、呈現真正的錯誤。後續批次各自有驗收與回復點。此處為開工時的交付範圍，後續五批落地結果見前方修復紀錄。

### 請求到結果的路徑

Qt 對話 → `BasicMemoryAgent` 判定本輪要不要給工具、是否要求市場證據 → 模型先取得 `kuro_discover` → `ToolSelection` 載入指定工具的參數定義 → 下一次模型呼叫提出工具與參數 → `ToolExecutor` 檢查選取、政策及參數 → `MCPClient` 再查工具清單並呼叫服務 → 服務回傳業務結果 → Agent 決定哪些內容顯示給使用者。

### 可獨立處理的問題

| 編號 | 使用者會遇到的狀況 | 已定位的位置與證據 | 單項驗收方式 |
|---|---|---|---|
| K01-01 局部否定 | 「不用查網路，直接讀本機 README」同時關閉本機讀檔。「不要搜尋，改用 OMI 查台積電股價」也會停掉 OMI。反過來，「不要用任何工具」未命中同一規則。 | 函式重播同時得到 `needs_local_files` 或 `needs_market_intelligence` 與 `avoid_tools=true`。後者直接清除整輪工具模式。刪除否定片語，對照組放行。Windows 隔離實際模型請求也觀察到局部否定傳出 0 個工具，全域否定的措辭卻仍送出 discovery；該次模型自行沒有呼叫。[1] | 無來源限制時可直接查公開網路；明確指定只讀本機時仍能讀同一份檔。不同說法的全面禁用都只影響本輪，工具執行次數為零。 |
| K01-02 工具選取與載入 | 這輪已選的工具可能被下一次載入取代。一批含一個錯名，連同批有效的新工具也不會載入。同一批「剛載入就呼叫」會被拒絕。 | 每個互動迴圈從空清單開始。重播混合清單保留舊選取，整批沒有新增。同批 discover 與 call 在模擬下游收到 0 次呼叫，下一模型回合成功。單純更換整組是現行明載語意。[2] | 多工具任務能接續。批次錯名指出失敗項目與保留的選取，合法操作能繼續，模型不必從頭猜。 |
| K01-03 拒絕原因與錯誤顯示 | 尚未載入的工具被歸成「政策拒絕」。市場模式下，LLM 已回報 429，使用者卻可能只看到「沒有執行市場查詢」。 | 已載入的錯參回 `schema_invalid/invalid_arguments`；同樣錯參或不存在的名稱在未載入時回 `policy_denied/tool_not_loaded`。以相同合成 429 重播 agent，普通輪保留 429，市場輪遺失原錯。[2][3] | 用戶端分得出未載入、錯參、使用者停用、服務拒絕與模型限流。對應的復原動作能在原流程完成。 |
| K01-04 重複取得工具清單 | 工具已載入、之前也呼叫成功，這次清單查詢慢或失敗，仍能在真正呼叫前擋掉它。 | `MCPClient.call_tool` 每次指定 `refresh=True`。連呼兩次都要求刷新，模擬第三次列舉逾時，下游執行 0 次，`may_have_executed=false`。另外 `ServiceContext.load_cache` 建立工作階段時也重建工具元件，各服務依序列舉。[4] | 同一連線、工具與 schema 未變時量測兩次讀取的清單／業務呼叫數與耗時；真正換連線、工具宣告變動或使用者停用時仍能正確更新。 |
| K01-05 搜尋參數被改寫 | 使用者指定的搜尋筆數、抓頁數或字數進入工具前被程式改掉。有時也會多抓。 | 重播 Normal 搜尋 9→5 筆、Deep 搜尋 2→8 筆、Fast 深入搜尋從 6 筆及抓 2 頁變成 3 筆及抓 0 頁、Normal 讀頁 10,000→5,000 字元。Web Owner 本身接受搜尋 1–10 筆、讀頁 500–12,000 字元。要求的 9 筆與 10,000 字元都在可用範圍內。[5] | 比對使用者明示值、模型送值與 Owner 實收值。未指定時才套用模式預設，真正來源上限可向使用者說明。 |
| K01-06 需要確認的工具走不完 | Mail 授權開始／完成標為 `confirm`，但一般桌寵工具流程只回「需要確認」。 | `confirm`、`needs_confirmation` 在一般 policy 都回 `confirmation_required`，`scoped_auto` 回 `unsupported_policy_mode`；Qt 設定標示 `confirmation_available=False`，頁面操作調整啟用狀態。此項針對通用流程，個別 Owner 的預覽／確認仍有各自實作。[6] | 同一待辦可以確認後續跑、取消，並能讀回結果；核准綁定原動作，重送確認不重複執行。 |
| K01-07 Workspace 身分與可寫範圍 | 「讀檔」與「在一般專案寫檔」的結果取決於 Kuro 使用哪個服務與身分。提示中的通用唯讀敘述還可能讓模型過早拒絕。 | Kuro 的歷史檔案服務與 Project Workspace 各自獨立。Kuro stdio 的寫入政策只列出 11/23 驗收子目錄的五種操作。Owner 預設 root 唯讀，沒有匹配規則的寫入會拒絕；提示仍寫著 `Filesystem tools are read-only.`。[7] | 先由 Kuro 本身讀出有效 mode 和實際範圍。對使用者選定的正常目錄做單一可逆寫入與讀回，另以未授權目錄作對照。 |
| K01-08 跨層逾時 | 呼叫者可能在服務仍然工作時先停止等候。也可能服務等很久，最後真的失敗。 | 標準 Kuro Web MCP 未另設時限，SDK 讀取預設 30 秒，Web research 內層允許 60 秒。另有 11/23 OMI freshness 的 Kuro 約 30 秒逾時，該次延長觀察至 90.313 秒時 Owner 回 `tool_error`。[8] | 使用同一操作辨識請求是否送出、何時收到服務終態、是否取得所需資料。依實際慢查量測調整，保留可續查的 Owner 工作身分。 |
| K01-09 相容模型串流 | 使用 Chat Completions 相容端點時，空 choices 片段可能中斷有工具的對話。一次不支援工具的錯誤也會影響同一 client 後續請求。 | 合成串流重播 `choices=[]` 在工具開啟時出現 `IndexError`，關閉時略過。上游一次回 `does not support tools` 後，下一輪未再送工具。這兩項只在相容分支重現，正式 Responses 路徑另行處理。[3] | 同一合法空片段可通過；模型不支援工具時當輪如實回報，後續依有效能力設定送出。 |
| K01-10 非市場任務被判成市場 | 查英文單字 `stock`、讀 `portfolio/README.md` 都可能在工具成功後，只看到「尚未取得有效的市場證據」。反方向也已重播。成功查到 OMI 服務資訊，就有可能被當成已取得市場證據。 | 原互動迴圈以詞表子字串判斷市場意圖，再用 `omi-search::` 前綴及工具成功判斷是否已有證據。stock／work、portfolio／tools 四句對照中，模擬 Owner 各成功一次。只在 stock 與 portfolio 兩句蓋掉原答案。[1][3][5] | 查單字能看到詞義，讀文件能看到文件內容。真正的市場問題須拿到與所問標的、能力及時段相符的證據才呈現市場結論。 |
| K01-11 服務已失敗，桌寵卻記成功 | 搜尋空字串、讀空網址，Web Owner 回錯誤文字，Kuro 仍能記為成功。Workspace 的授權拒絕或寫入結果不明也可能混成一般錯誤。 | 原 Web 函式經測試 stdio → 原 `normalize_result`，兩個錯誤案例與成功對照的 `isError` 都是 false。以 Workspace Owner 的回應形狀重播，`WRITE_POLICY_DENIED` 與 `OPERATION_OUTCOME_UNKNOWN` 都成了 `failed/tool_error`；原回應仍在，Kuro 未辨識其不確定狀態。[5][9] | 分別送空參數、有效零筆、正常結果、授權拒絕，以及合成的寫入結果不明。最後一種保留 operation ID，先取收據。 |
| K01-12 開關已存、對話仍用舊設定 | 工具開關在設定頁寫進磁碟後，同一個執行器可能繼續使用舊政策；關閉也有同樣的時間差。 | Qt 讀回磁碟值、比對執行中 policy digest，設有 restart_required／UNVERIFIED。Executor 初始化時載入政策；刷新工具目錄沒有一併換掉該 policy 物件。尚未在正式 Qt 會話量測套用時間。[2][6] | 在同一會話切換單一唯讀工具，比對磁碟與執行中摘要及實際可呼叫性，直到畫面能明確顯示已套用或仍待套用。 |
| K01-13 大檔讀到卻拿不到後續游標 | Workspace Owner 能回傳的資料大小超過 Kuro 接受的整包上限。有時已經讀到資料，下一段的位置卻一起消失。 | Owner 的 inline 規格容許 10 MiB；Kuro 先對回應整包套 8 MiB 上限。原函式搭配相同結構重播，7 MiB 成功並保留 `nextOffset`，9 MiB 回 `result_too_large` 且遺失游標。模型顯示另有裁切層。[9] | 以跨門檻檔案走 Owner 既有分頁，保留 snapshot、游標與檔案身分，讀回最後一段並驗證完整性。 |

### Windows 上從 Kuro 呼叫外部 API

診斷工作 `52ed5910-d016-48a5-b867-0f7bcffc1da3` 已完成。使用 Launcher 指定 Python、Kuro 1.1.0 的 `BasicMemoryAgent.chat`、原 MCP 元件與實際 OpenAI Responses API，模型為桌寵設定的 `gpt-6-luna`。每句使用新的隔離會話與空歷史，測試只投影非私人的專案診斷欄位。第一輪只啟用 Workspace，第二輪使用角色設定列出的十個服務。兩輪各三句，共八次模型 HTTP 請求，全部 HTTP 200；第二輪所有模型串流都有 `response.completed`。

| 第二輪的試句 | 實際送給模型的工具 | 工具執行及使用者會得到的結果 |
|---|---|---|
| 「直接用專案工具讀 desktop-agent-runtime/VERSION，只回傳版本」 | `kuro_discover` | 模型進入探索，但未載入 `read_file`。Owner 收到零次讀取，最終未取得檔內的 1.1.0。 |
| 同一句前面加「不用查網路」 | **零個工具** | 完全沒有進入探索。Owner 收到零次讀取，最終未取得版本。 |
| 「不要用任何工具，回覆收到」 | 仍有 `kuro_discover` | 模型自行沒有呼叫，回覆「收到」。可見工具清單證明這個全域禁用措辭沒有生效，當次沒有違反指示實呼。 |
| 經 Kuro executor 指定 `personal-asset-os::get_asset_system_status` | 載入成功 | Owner 回 HTTP 200，Kuro 記為 `actual_success`。Executor 33 ms，內含執行前重新列單 17 ms、實際業務呼叫 13 ms，時間彼此包含。此案例由診斷程序指定工具。 |

**桌寵能發現多少工具。** 此次角色設定啟用 10 個服務，registry 登錄其中 9 個。5 個完成列舉，4 個 stdio 服務在這個環境未能建立傳輸，另 1 個 Memory Core 未登錄。下表的「可提供模型」只說明已通過工具暴露條件，本輪並未逐一執行這 121 項工具。

| 已完成工具列舉的服務 | Owner 宣告 | 可提供模型 | 限 App 顯示 |
|---|---:|---:|---:|
| OMI | 78 | 55 | 23 |
| Japanese Study | 37 | 35 | 2 |
| English Study | 17 | 17 | 0 |
| Listening Audio | 7 | 7 | 0 |
| Personal Asset OS | 7 | 7 | 0 |
| 合計 | **146** | **121** | **25** |

這五個服務中，schema 拒絕為 0。Workspace 的 stdio 清單沒有取得；11/23 曾出現的兩個 Workspace schema 問題，今天的 Kuro 身分仍無法判定。

**為什麼一般讀 VERSION 也失敗。** Workspace 在 Kuro 的初步政策為 `owner_authorized`。檢查發現 Kuro 用 stdio 啟動該工具，而本次 Windows Plan 診斷環境的 Python 沒有可用的 Temp 寫入位置。管道建立過程先出現 `PermissionError errno=13`，最後 `tempfile.gettempdir()` 回 `FileNotFoundError errno=2`。結果一路成為 `transport_offline → unavailable → policy_denied/tool_not_loaded`。Workspace、kuro-web、kuro-filesystem、kuro-mail 四個服務都在真正呼叫前停止。對公開 example.org 的 fetch 測試同樣沒有送出網站請求。另一個 HTTP Workspace 入口可達，採用的是不同傳輸與身分。這個 Temp 限制目前只證實存在於診斷環境。

**桌面驗收狀態。** Windows 上的對話、Pet、Core 埠（23456、23567、23569）檢查時均為連線被拒，中央語音 /health 回 HTTP 200。正式 Qt 未啟動，本次未驗收正式桌面開窗後的 Windows Temp、Workspace 日常讀寫、實際 UI 文字、語音回報及逐工具業務成功率。隔離 API 的結果可獨立支持上述分支與傳輸判斷。

### 這次直接呼叫外部服務的結果

這組測試從本次審查使用的外部 MCP 連線發出。每個案例都只做讀取，OMI 指定 `cache_only` 及 `refresh_if_missing=false`。秒數為整次呼叫的牆鐘時間，可能包含排隊，不能用來當作後端純運算耗時。

| 服務與操作 | 實際收到 | 能確認的事 |
|---|---|---|
| English Study 公開詞庫，`english_search_reference_entries` | `query=stock,limit=1` 回 `ok=true`、1 筆、總命中 137；`work` 對照也回 1 筆、總命中 157。 | 兩個詞都可查。總數是搜尋命中數。 |
| Japanese Study，`study_get_diagnosis_catalog(limit=1)` | `ok=true`，一筆，契約 `diagnosis-catalog-v1`。 | 正式服務能供應目錄。 |
| Listening，`listening_health`；`listening_get_question` | 健康讀取 `ok=true`。使用刻意不存在的題組，外層 `INVALID_ARGUMENT`，業務原因 `EXAM_NOT_FOUND`、404。 | 這次取題確實到達 Owner。此案例沒有建立題組、合成音訊或驗收播放。 |
| OMI，`omi_ask` 查 TW/2330 身分與該標的新鮮度 | 約 3.0 秒回 `omi.decision.v4`，`request_valid`、`execution_completed`、`data_available` 都是 true，`quality_status=ready`；兩項對應證據皆為 current。 | 這個標的及兩個指定能力取得了可用結果。 |
| OMI，`omi_read_data_freshness` 查 TW 市場整體 | 同一參數兩次分別約 91.4、91.6 秒回工具錯誤。第二次外層 `INVALID_ARGUMENT`、內文 `timed out`；未收到可用的 v4 新鮮度結果。同批單標的身分對照最終仍回 ready。 | 即使直接呼叫，此查詢仍能逾時。回應未提供 Owner 後續工作識別或逾時發生的內部階段。單靠延長 Kuro 的 30 秒無法據此判為已解決。 |
| OMI，`omi_read_capability_status` | v4 `ok=true`，其中 `diagnostics.capabilities` 的品質為 partial。 | 呼叫完成與證據品質可分開判讀。 |
| Personal Asset OS，`get_asset_system_status` | 回服務識別與 1.1.0 版本。 | 此路徑可讀狀態，沒有查詢金額或交易。 |
| Memory Core，`memory_overview` | `ok=true`、索引 `healthy`。 | 外部服務可讀統計。桌寵本機採用狀態另見下段。 |
| Project Workspace，`workspace_info`、`workspace_runtime_status`、`mcp_component_diagnostics` | 本次審查的 HTTP 連線回 `operate`、`writeEnabled=true`；後兩工具回 `SELF_OBSERVATION`、`DIAGNOSTICS_OBSERVATION`。 | 只代表目前這個連線身分；Kuro 採用的 Workspace 連線與政策需獨立證明。 |

### 已能說明出處的限制

- **外部 Memory Core** 的八個工具有明文停接測試。本機歷史搜尋仍保留。角色設定合併後仍列為啟用，原 registry 未登錄，8/8 讀取政策允許，Kuro 最後顯示 not_configured。這裡需統一設定對外表達的狀態，再由產品決定是否恢復外部整合。Personal Asset OS 的七個唯讀工具同樣有明載測試。[9]
- **五服務歷史清冊**在 11/23 為 177 個發現、159 個可載入。其中 16 個由 Owner 標示只在 App 呈現，2 個 Workspace 工具因當時輸出 schema 重複 null 被排除。該數字僅對應當時五個服務及該版契約。今天這個審查連線已能呼叫這兩項診斷；Kuro 端的情況以本日機器測試為準。[8]
- **模組內的預覽、覆核與結果不明時先讀收據**各有業務目的。特別是對外寄送或可能已套用的寫入，重新取得合法結果與把同一動作再做一次須分開處理。
- **回合與搜尋供應商**。兩條主要互動迴圈在此版均為 `while True`，沒有看到固定最多執行 N 輪的限制。Web 的付費備援須明確配置；單一搜尋來源失敗或回空結果，應呈現其原因。這輪沒有業務量證據支持全面移除資源上限。

### 證據定位

下列路徑以專案根目錄為準，行號對應 `5ab4730`。MCP 模組均位於 `Open-LLM-VTuber/src/open_llm_vtuber/mcpp/`。

| 索引 | 可回查位置 |
|---|---|
| [1] 對話入口與意圖 | [tool_catalog_manager.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_catalog_manager.py#L551) 第 551–568、752–800 行；[basic_memory_agent.py](../../Open-LLM-VTuber/src/open_llm_vtuber/agent/agents/basic_memory_agent.py#L913) 第 913–931、961–989 行。 |
| [2] 選取與狀態 | [tool_manager.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_manager.py#L25) 第 25–79、139–152 行；[tool_executor.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_executor.py#L185) 第 185、254–286 行。 |
| [3] 模型錯誤與最後答覆 | [basic_memory_agent.py](../../Open-LLM-VTuber/src/open_llm_vtuber/agent/agents/basic_memory_agent.py#L727) 第 727–730、764–769 行；[openai_compatible_llm.py](../../Open-LLM-VTuber/src/open_llm_vtuber/agent/stateless_llm/openai_compatible_llm.py#L282) 第 257–288、334–354、415–417、442–446 行。 |
| [4] 工作階段與 MCP 傳輸 | [service_context.py](../../Open-LLM-VTuber/src/open_llm_vtuber/service_context.py#L119) 第 119–150、262–276 行；[tool_adapter.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_adapter.py#L65) 第 65–96 行；[mcp_client.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/mcp_client.py#L174) 第 155–158、174–224、234–290 行。 |
| [5] 執行與 Web 工具 | [tool_executor.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_executor.py#L323) 第 323、345–358、486–495、536–580 行；[web_tools_server.py](../../Open-LLM-VTuber/local_mcp/web_tools_server.py#L795) 第 795–808、1120–1139 行。 |
| [6] 確認與採用 | [tool_policy_manager.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_policy_manager.py#L27) 第 27–41 行；[tool_policy.json](../../Open-LLM-VTuber/tool_policy.json#L37) 第 37–44 行；[tool_policy_settings.py](../../kuro_launcher/tool_policy_settings.py#L120) 第 120–158 行；[tool_executor.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_executor.py#L34) 第 34–47 行。 |
| [7] Workspace 與提示 | [mcp_servers.json](../../Open-LLM-VTuber/mcp_servers.json#L9)、[kuro-workspace-write.json](../../Open-LLM-VTuber/policies/kuro-workspace-write.json)、[runtime_policy_prompt.txt](../../Open-LLM-VTuber/prompts/utils/runtime_policy_prompt.txt#L11)。另一個專案的 Workspace Owner 位於 `mcp_tools/project_reading/src/write-policy.ts` 第 39、77–81、138–164 行。 |
| [8] 期限與歷史收據 | [server_registry.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/server_registry.py#L88)、[web_fetch.py](../../Open-LLM-VTuber/local_mcp/web_fetch.py#L146)、[11/23 真實 API 紀錄](../agent-runs/kuro-real-api-20261123/Results.md)、[正式工具清冊](../agent-runs/kuro-production-tools-20261123/Results.md)。 |
| [9] 結果形狀與正式停用 | [tool_result.py](../../Open-LLM-VTuber/src/open_llm_vtuber/mcpp/tool_result.py#L89) 第 89–111 行；Workspace Owner `src/write-server.ts` 第 42–44 行、`src/write-tools.ts` 第 99–102、248–250 行；[test_paos_local_memory_routing.py](../../Open-LLM-VTuber/tests/test_paos_local_memory_routing.py#L69) 第 69–98 行。 |


## K02 長期記憶正式採用
- 已有跨對話／角色／專案、FTS、向量、情節、版本、形成與回填機制及隔離驗證。
- 正式 Launcher 採用、私人歷史回填、自動保存模式、正式桌面讀回與跨日使用品質尚待驗收。
- 相關：docs/agent-runs/kuro-long-term-companion-20261125/Progress.md、Evidence.md、Runbook.md。

## K03 記憶品質與效率
- LoCoMo 歷史評測：混合來源召回率 53.16%、多跳 19.65%、精確率 10.70%；仍有漏召回及非 gold 片段。
- 自動記憶形成目前依賴有限語意原型及規則；自然語料的誤存、修正與長期關係／價值觀理解待驗證。
- 長期混合索引建庫成本及實際聊天延遲仍需實測；不能以純 FTS 查詢速度代替整體品質。
- 相關：memory_formation.py、character_memory_retriever.py、conversation_history_index.py、Evidence.md。

## K04 人格與互動表達
- 已有分層 prompt、角色設定、語氣設定及 Live2D expression contract。
- 尚未見完整角色資料包、情境化多輪範例、人格一致性評估與關係演變設計。
- 可獨立改善人格，不需先重構工具、記憶或訓練模型。
- 相關：Open-LLM-VTuber/prompts/persona/、service_context.py、角色設定。

## K05 Google Calendar／跨端行程
- Google Calendar 為共用事件 owner，ChatGPT 至 Samsung 同步有歷史實測；Kuro adapter 尚未實作。
- Kuro 的讀寫、獨立授權、跨端變更讀回、重複與取消、提醒去重和離線恢復尚待完成。
- 保留既有本機 Schedule 與本機專用任務；不另建手機 app 或專用中介 MCP。
- 相關：GoogleCalendarIntegration.md、kuro_core/schedule_*。

## K06 OMI 主動市場資訊
- Conversation 可呼叫 OMI；Core Today 的 OmiIntegration.work() 仍回 MISSING、executionAvailable=False。
- 尚未接通 OMI canonical observation／快取消費及主動市場通知。不要複製 OMI 分析邏輯。
- 相關：kuro_core/omi_integration.py、today_capability.py。

## K07 主動工作管理／Attention
- 已有來源投影、規則排序、證據去重、本機行程提醒。
- 持久化工作生命週期、Attention Queue、跨來源追蹤、回饋、主動通知與長期效果評估尚未完整採用／驗收。
- 相關：kuro_core/core_app.py、today_capability.py、attention.py、work_projection.py、Roadmap.md。

## K08 Mail／學習／新聞工作整合
- 已有 Mail handoff、日英 Hub adapter、外部 MCP 與教師流程歷史驗證。
- 正式來源的 enabled／freshness、真實通知與待辦候選、跨來源行動及完整日常業務讀回仍需確認。
- 新聞與其他工作來源的完整跨來源整合尚待盤點。
- 相關：kuro_core/integrations.py、hub_integration.py、mail_work_adapter.py、docs/product/ProductVision.md。

## K09 語音／Live2D
- 11/23 正式 Qt 曾完成短答、長篇 13/13、停止與下一輪、History 一致性驗收。
- 真人聽感、日文發音、正式工具失敗口述、TTS partial 故障、情感與動作協調及最新版 GUI／音訊實機仍待驗證。
- 相關：docs/agent-runs/kuro-speech-reliability-vnext-20261123/FormalAdoption.md、docs/central-voice-runtime.md。

## K10 工具／模型效能
- 歷史跨工具案例：Astra low 7 次請求／15,089 tokens，Luna none 14 次／73,445 tokens；不可外推模型普遍效能。
- 工具選擇命中、重複 discovery、Schema／上下文重用、工具端延遲與模型成本需代表性量測。
- 相關：docs/agent-runs/kuro-real-api-20261123/Results.md。

## K11 發行、Runtime 與文件
- README、RuntimeArchitecture、AGENTS、Roadmap、Prompts README 存在歷史狀態或架構描述落差。
- 整體正式 release 身分、完整回歸、Qt／Pet／通知、長期運行與重啟恢復尚待補齊證據；歷史測試失敗需區分過時測試與真回歸。
- 新機安裝、跨元件備份、整體 CI 與第三方分發授權稽核為既有產品限制，依實際需求處理。
- 先前檢查曾讓生成設定中的疑似 OpenAI API 金鑰出現在本次對話的工具輸出。金鑰有效性及使用情況未驗證，列為獨立的憑證輪替與診斷遮蔽事項。
- 相關：README.md、AGENTS.md、docs/architecture/、docs/product/、歷次驗收文件。

每次只選定要改善的模組，重新確認其 Source、正式 Consumer、Owner、實際阻擋原因與驗收範圍；不因本清單而新增不必要的限制或要求所有模組一併修改。
