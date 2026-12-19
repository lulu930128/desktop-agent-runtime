# Kuro／Yuki 自主生活 v2 隔離驗收

2026-12-17 · Asia/Taipei · [工作包](Autonomous-Life-v2-20261217.md) · [設定、轉入及回復](../../guides/PrivateActivity.md) · [第一代紀錄](Acceptance.md)

本機工程、建置與隔離驗收完成。正式採用仍待另行授權。桌面 checkout 基準為 6c4708426203dd88c5abd162bd80d15bbfb4ce09，私人 Web 位於 C:/project/lululab-site-public-export-current，基準為 ecfabf6e6fbf41bdd585676e5e8d0d28481ee8d3。兩邊都保留既有並行修改，驗收涵蓋當時工作樹，未 commit 或推送。

## 正式狀態與邊界

本機工作庫以 SQLite mode=ro 複查。Yuki（yumi_01）仍只有一筆 queued 的每日 explore，下一次為 2026-12-18 00:50。Kuro（kuro_01）沒有未結束的 explore。commands 中 life:* 為 0 筆。Launcher 指向 E:/data/desktop-agent-runtime/AgentSpaces。未轉接正式工作，未寫正式作品、日曆、個人記憶或 .actor-id，未啟動付費模型或重啟、部署服務。

本機 Open-LLM-VTuber/mcp_servers.json 的 kuro-filesystem.allowed_tools 已加入四個自己計畫的工具名，這是 Git 忽略的本機設定。未匯出內容，未確認既有程序是否動態重讀。正式啟用前應核對 Host、Qt、Gateway 與私人站的載入版本、模型可用性及實際授權。新生活需逐角明選模型和啟用。

## 入口與修改

| 區域 | 實作與責任 |
| --- | --- |
| Conversation Host | Open-LLM-VTuber/src/open_llm_vtuber/agent_workspace 的 life.py、life_time.py、life_budget.py、life_calendar.py 延伸 runtime.py、store.py、author.py、personal_turn.py、web_work.py。沿用 Workspace 與 explore 的 choose/read/write/save，Journal v1 原 schema 與驗證保留。commands 中具摘要的 life: 紀錄儲存設定版本、鎖定、計畫、回合與用量，對外操作回執仍限 UUID。 |
| 推理與控制 | agent/stateless_llm/openai_compatible_llm.py 送出前檢查，每回合可追溯到請求 ID 與可取得的計量 ID。支援當前配置與帳戶允許的 OpenAI、可核驗的本機 Ollama。版本鎖定，失聯保留進度，未知用量保存待核對。kuro_launcher/agent_work_contract.py 定義主人操作。 |
| 工具 | local_mcp/filesystem_tools_server.py、mcpp 下的 mcp_client.py、turn_scope.py、tool_executor.py、tool_policy_manager.py，及 tool_catalog.json、tool_policy.json、kuro_launcher/tool_policy_settings.py 共同管理 list_my_plans、create_my_plan、reschedule_my_plan、cancel_my_plan。以 Host 綁定身分，拒絕指定他角和直接查工作庫。使用者 Core 行程不承載角色排程。角色計畫和喚醒共用 Journal，Calendar/Life-*.ics 是手動匯出的可重建快照。 |
| Qt | devtools/original-git-web-host-20261010/frontend/src/research-desk.ts 加入研究室 → 自主生活。life-panel.ts、life-panel.css 呈現角色狀態、24 小時活動窗、用量、時間軸、計畫及原有工作。build_owner_bundle.py 註冊來源，kuro_launcher/qt_web_release.py 指向已簽署套件。 |
| 私人 Web | app/workspace/agent 下 Agent.tsx 的更多工具 → 研究室、LifePanel.tsx、life-panel.ts、life-panel.css、agent.css、WorkEditor.tsx、WorkPanel.tsx。原有工作可編輯單次、每日、每週活動。gateway/agent-actions.mjs 以既有簽署的 ai.workRead 和 ai.workWrite 通道傳送。更新 docs/guides/workspace.md。兩份面板 TS/CSS 與隔離建置副本 SHA-256 相符，未新建跨專案執行期依賴。 |

## 驗收結果

[測試輸出摘要及 UI 雜湊](LifeChecks.txt) · [Qt release 驗章](LifeRelease.json) · [Qt 實際操作結果](LifeQt.json)

| 範圍 | 結果與限制 |
| --- | --- |
| Python | 12 組共 127 項通過，含新增 16 項自主生活案例。受控時鐘模擬三天休息、重開第四天創作、離線合併、預約 16:30、跨日休息、窗外順延、同時事件、過去時間與整天休息。 |
| 交接、備份與存檔 | 隔離 Yuki 每日 00:50，缺明確轉入時拒絕，轉入同系列，回復原時間。執行中交接及重開後只有一條。測試 503、缺碟復原、寫檔後回執前線上快照，恢復同一修訂和下一次，作品只有一份，兩筆模型回執與 10 個合成 tokens 未重複。另跑既有備份及還原。 |
| 路由與額度 | 模擬 SDK 串流核對請求 model、推理強度、訊息、計量 ID 與 local_only。驗證工作中改模、失聯續接、工具多輪跨日、時間切分、額度重設、聊天讓位、重複提交及不明結果阻擋。實際用量以 input + output 計，時間按當地日界切分，tokens 歸請求起始日。額度只限制後續請求。 |
| 行事曆與隔離 | 角色綁定、跨角拒絕、改期、取消、相同匯出去重、同時回訪單一喚醒。tests/test_personal_files.py、test_web_work.py 與 Open-LLM-VTuber/tests/test_project_workspace_cutover.py 檢查權限與回執。後者區分 owner_services 委派服務的顯示標籤和實際工具授權。 |
| Qt | TypeScript 通過。正式套件 5 個資產，指紋 a81ec857f97ea17e9c0419b8b71bd8fbf28080abe5a50db9fdc17a38036ae02c。獨立 Qt WebEngine 用簽署命令對接暫存 Journal，實際點擊、儲存、關閉、重開資料庫及面板、暫停、恢復、驗證單一喚醒與另一角獨立，共 6 項。另有 4 項命令回執測試通過。離屏 GPU 擷取黑畫面，僅採 DOM、簽章和資料回讀驗收，未完成人眼桌面視覺檢查。 |
| 私人 Web | 隔離 Next.js 16.2.3 production build 25/25、TypeScript、gateway/agent.test.mjs 與 agent-api.test.mjs 22 項、tests/agent-parity/wire.test.mjs 與 runtime.py 19 項、ui.test.mjs 桌面及手機 4 項通過。簽署鏈使用 Next → Gateway → 隔離 Python Host handler，Qt 與模型為測試替身。瀏覽器畫面採合成資料。 |

[桌面總覽](desktop-life.png) · [桌面設定](desktop-life-settings.png) · [手機總覽](mobile-life.png) · [手機設定](mobile-life-settings.png)

## 重現指令

在桌面 repo 使用專案 Python，將 MODEL_USAGE_HOME 指向新的暫存目錄。回歸 runner 隔離 cwd、記憶及工作資料。Qt 驗證輸出指定新的暫存檔。

```powershell
$py = (Resolve-Path envs/kuro-llm310/python.exe).Path
$env:PYTHONUTF8 = '1'
$env:MODEL_USAGE_HOME = Join-Path $env:TEMP ([guid]::NewGuid().ToString('N'))
& $py -B docs/agent-runs/kuro-agent-foundation-autonomy-20261213/regression.py test_autonomous_life test_personal_files test_project_workspace_cutover test_private_activity test_agent_workspace test_web_work test_work_archive test_turn_recall test_work_isolation test_qt_owner_publish test_reasoning_control test_work_transport
node --test tests/work_commands.test.cjs
$owner = 'devtools/original-git-web-host-20261010'
npm.cmd --prefix "$owner/frontend" run check
$out = Join-Path $env:TEMP "$([guid]::NewGuid()).json"
& $py -B "$owner/build_owner_bundle.py" --release --verify --output $out
$env:QT_QPA_PLATFORM = 'offscreen'
& $py -B tests/life_surface.py $out
```

私人站在隔離副本跑以下前四行。最後一行由私人 Web checkout 執行，使用既有的隔離 Runtime 測試入口。

```powershell
node node_modules/typescript/bin/tsc --noEmit --incremental false
node node_modules/next/dist/bin/next build
node --test --test-name-pattern="life settings|conversation and background work" tests/agent-parity/ui.test.mjs
node --test gateway/agent.test.mjs gateway/agent-api.test.mjs
node tests/agent-parity/run.mjs wire
```

## 回退及尚未驗證

- 啟用、轉接與回復步驟見上方指南。回復前先處理待確認請求及存檔。停用或回復完成後核對沒有 v2 待執行工作，再切回相容版本。舊程式能開啟 v1 schema，但不會執行新預算與續排邏輯。先前 Qt 套件 3f3501c28057239f5da51b8b6eb776188547db520fae09305dfdd06d2a9ece95 留存。勿以舊快照覆寫新作品或並行修改。
- 活動清單最多顯示最近 120 筆，當日請求顯示最近 20 筆。可按更新回讀。外部事件依明確登記的計畫或既有來源，未做直播監看。規劃時間不會製造等待，空閒期間不計執行秒數。
- 正式模型供應商和真實計費、正式站授權連線與手機、實機桌寵視覺、真實拔碟與跨日長跑、第一週成本及聊天延遲、角色自然選題及興趣延續均未驗收。合成決策只驗證執行機制。
