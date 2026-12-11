# Kuro／Yuki 實作紀錄

2026-12-10 使用者已授權依原 Plan.md 實作、定點測試、可審查後由既有 Launcher 採用及必要本機驗證。原規格的規劃狀態保留為歷史。Bridge project 為 projects，工作範圍限本 repo。禁止子工作、commit、push、改授權、重建記憶、停中央 Voice、對外發送或交易。若遇額度限制即停，保留同一 job，交由根代理於台北 16:00 後續接，不切模型或使用額外額度。

## M0 開始
- main d0bbd98ba75c2b6b5380a874ec5d5ca3fb7cac75，初始僅未追蹤 Plan.md，SHA256 0c43a463d175633c7f1e40f7838aed9fca42d32892b7f3c0f10381dbe89bc9d1。已核對 repo AGENTS。
- 新增本紀錄。測試、正式採用及 AC01–14 尚待查證。AC15 僅保留基線。下一步依原規格核對接縫。中斷後以 git status -uall 與 diff 補核最後紀錄後的修改。
M0 E2 基線。新增 Open-LLM-VTuber/tests/test_persona_runtime.py。以下測試均以 repo 根目錄、PYTHONPATH=Open-LLM-VTuber/src;Open-LLM-VTuber;.、envs/kuro-llm310/python.exe 執行。-m unittest discover -s Open-LLM-VTuber/tests -p test_persona_runtime.py 兩項預期失敗，BOM 空白丟失 INLINE、兩次 refresh signature 皆 None。前像以原 HEAD 與未追蹤新增清單還原。進入 M1。
M1 新增 persona/__init__.py、test_persona_package.py，修改 config_manager/character.py。test_persona_package.py 3/3 通過、無跳過。typed round trip 待 M2。依補充驗證 selection／phase／run_id、未知提交讀回、雙 context 初始化故障。只保護 generated config，startup settings 不回寫。
M2 進行中。已改 service_context、websocket_handler、routes、Launcher records/runtime_conf/qt_controller/qt_web_adapter/qt_chat_client。F01/F02 轉綠，Open-LLM-VTuber/tests test_persona_*.py 5/5 通過無跳過（切換整合前）。待驗雙 context 故障、未知提交後續讀回、selection、session、正式採用。
M2–M4 整合中，未封版。resolver 已按 resolved path 單次捕獲，test_persona_package.py 4/4 通過（含同檔競態）。新增 persona/turn、兩包，修改 BasicMemoryAgent、BatchInput、single_conversation、model_dict、prompts README、Launcher bootstrap、.gitignore 精確開放兩份範例。忽略的角色 YAML 已修改；character-bindings.patch 依修改前讀回片段重建，僅語意前像，原換行位元未獨立保存。測試 dynamic_tool_turn 4、no_tool_query_truth 8、desktop_cli 22、central_voice 10、concise_tool_speech 11 全通過。multilingual_speech 30/31、qt_web_candidate 40/42，待對照原版。正式 status 曾讀 kuro_01 idle，尚未採用。下一步補整合與故障測試。
M2 E2 test_persona_profile 4/4、test_persona_runtime 6/6，含 active 故障、重新套用、同 UID 保留、無工具隔離、未知提交對帳。M3 真 composer dynamic_tool_turn 4/4、prompt mode 與 no-tools 已測。其他 exit 0 無跳過：qt_web_existing_window 30、r2_settings_parity 3、g3_conversation 24、r4_history_transport 2、speech_semantic_alignment 38、speech_vnext 13、companion_memory 14。補測 speech、回退、正式驗收待辦。採用前 boot c7d2e3c5e93c4899bccfafa2ee7bf86c，LLM 3116、Pet 137844、中央 34284。
第二輪 M2–M4 E2。Config 新增 launcher_profile_id 隨 generated 持久，status 回 backend_pid、有效 generation、待處理請求，拒絕／遲到／跨 owner 讀回已補。test_persona_profile 9/9、test_persona_runtime 7/7、desktop_cli 22/22 exit 0。新增三模式正式 chat→loop 收件（prompt 分支以 native 第一圈後切入）、speech recovery/Bridge/formation sentinel 與日文要求+zh-Hant 測試。multilingual_speech 32/33，runtime_capabilities 7/8。以 .tmp/persona_baseline.py 將變更模組切回 git show HEAD 記憶體版本重跑四個失敗，exit 1，同樣三 fail 一 error（舊文案、Memory project kwarg、Mock processing 狀態、缺 core_runtime）。待修 fixture、回退與正式驗收。Qt 已連線但電腦操作清單目前只見 Pet。

## M4 整合與 M5 比較進行中

- 舊測試 fixture 已對齊 Memory project、processing 狀態、Core child environment、unsupported tools 文案及既有無工具 speech recovery；仍要求只一次具工具請求。qt_web_candidate 42、runtime_capabilities 8、qt_web_existing_window 30、turn_constraints 10、r4_history_transport 2 皆 exit 0。跨 UID History／Memory 真檔 fixture 使用暫存目錄，重開及切回 legacy 可讀，索引 append 隔離。未驗正式回退。
- 同 owner 空 pending 可能早於 POST。已在既有 switch-profile 增加 settle，與發布共鎖，僅封存原 request，遲到同 ID 不再採用。owner 換代以原請求綁定與有效 generation 核對。日文顯示依 response_contract 預設繁中，依明確正向要求最後一項選擇，獨立於語音。新測試執行中。
- E3 使用本目錄 compare_persona.py <baseline|candidate> <kuro|yumi>，四次 exit 0。沿 Launcher 正常設定與既有模型，未列印憑證。Codex 工作模型不變。產品模型 gpt-6-luna，effort none，無工具、空記憶、無正式 History，原版由固定 HEAD 載入，原外部檔覆蓋 inline。固定虛構重試與共同經歷提問，每組一次。秒數從對話開始到首文字 delta／主模型串流結束。tokens 由 provider usage 讀回，主請求與修復分列。

|角色與版本|輸入 tokens 主／修復|首字秒|文字完成秒|修復|首音|
|---|---:|---:|---:|---:|---|
|Kuro 原版|4523／433|2.750|4.266|1|無|
|Kuro 新版|4985／429|0.922|2.375|1|無|
|Yuki 原版|3680／366|0.937|1.703|1|無|
|Yuki 新版|4233／348|2.860|4.094|1|無|

四次皆保留兩次失敗、來源未確認、沒有共同經歷證據。新版 Yuki 明指虛構背景。兩者工作答覆接近，無法推論長期人格差異。四次語音均為 unbacked_value，未送合成，無首音。原版也重現，不能據此推論所有 TTS 症狀的根因。未修改語音演算法。E4 仍待驗，AC15 baseline。

### 採用前檢查
- 最終批次重跑中，persona_runtime 11、persona_profile 10、persona_package 4 全通過，含同 owner 遲到請求與 setter 注入。24 個 Python 檔 py_compile exit 0。git diff --check、角色 patch 逆向檢查通過。
- E3 compare_persona.py 加 --short，每組一次，皆 exit 0、一次模型、零修復、speech ready。Kuro 原／新 tokens 4487／4854，首字 1.047／0.859 s，完成 1.328／1.578 s，首音訊封包 8.422／6.687 s。Yuki 原／新 3644／4197，首字 1.703／0.890 s，完成 1.750／1.390 s，首封包 21.218／6.047 s。皆為自然放鬆建議。隔離接收器沒有 Pet 播放回條，不能據此判定實際首音或聽感。樣本少且未控制暖機。
- 正式採用前 Launcher ready，Qt 與 Pet 連線，active kuro_01，未選 history，舊 status 無 digest。History 檔名集合 hash 前 16 位 kuro_01 34 筆 746b2214169c8416、yumi_01 108 筆 2915a393b7e4bc78。角色記憶 Kuro 6 筆，Yumi 無角色檔，yuki_01 無資料。
- computer-use 技能的 sky.list_windows 和 mcp__cua_repl.listWindows 目前僅列出 Pet，kuro.cmd show 後仍如此。mcp__cua_repl 要求其他 UI 技術由使用者明確指定。尚未授權替代 Windows UI Automation。採用後再查正式 Qt，若仍不可操作需使用者指定 UIA 或親自在 Qt 完成 Plan 12.3 切角、文字、唯讀工具、停止及重啟讀回。
M5 開始正式採用，沿 kuro.cmd restart --json 單次提交，若中斷先查 status／boot，不盲重送。可逆檔 .tmp/kuro-persona-20261210.patch SHA256 c4f221e888ae6ed71dce101f80cb7c02e91b4c0d686dbbd2900eafe7ee043a1c，含兩份本機 YAML 欄位，git apply --reverse --check 通過。

## M5 正式採用讀回，整體仍未封版

- `kuro.cmd restart --json` 原操作 8051fb53b4564f62a206cde5d807460e 結束碼 0。中途 degraded / unverified_profile，最後 ready、verified、五項檢查通過。另以 `kuro.cmd status --json` 讀回。新 boot 0cac7c46b59443a48a22a5a29305a04f，Qt 138388、LLM 157796、Pet 149976，中央 Voice 18890 的 PID 34284 未變。
- 正式 /launcher/status 有 qt-primary 和 pet-presentation。Kuro／クロ，kuro_01，project desktop-agent-runtime，模型 gpt-6-luna，Live2D 與 voice 均 kuro，use_mcpp true。default 與 active 同 generation，磁碟和兩端 content_digest 均 9029d0e9a27d97a49667f9fe1803edbfc690fb0529f7c404f6c101a750780c36。system_digest 1b6eaae64bb9a47d1543dd2bb89dbf8757ce96f19e2a3c5926ceb5812115399a，agent_system_digest ac8139265928739225a8379abd9cec70c8a1e39e60b48a0efa06529a332c2648。閒置 qt-primary 經既有 /launcher/refresh-memory 重載提示一次，ok、scope=session，generation、digest 與 History 保持，defaultMatch true。
- 重啟前後未選 history，兩組檔名集合與上列記憶概況不變，不能證明已選對話恢復。Yuki 目前只有磁碟及隔離證據，digest d633ff2123e0f916cf7886cda0b96b5b39991d9cd83acec3a331123b309c74e3。
- 重啟後 computer-use:computer-use 的 sky.list_windows 和 mcp__cua_repl 仍僅見 Pet。Pet 是 canvas，既有選單無開啟 Qt 的項目。透過透明背景曾看見 Kuro／クロ 與 OFFLINE，與 CLI／連線狀態有差異，含義待核。未穿透點擊、未以 API 代做 Qt 切換。mcp__cua_repl 的操作限制要求使用者明確指定其他 UI 技術。Windows UI Automation 尚未獲指定，原問題仍待答。下一步先完成隔離回退與證據彙整。


## 2026-12-10 額度暫停與根代理交接

### Current State

- 本輪實作已停止，原因是服務額度已耗盡；不得把這個終態當成 Source 測試失敗。Bridge 在台北 14:21:27 將 turn 標為 failed、willRetry=false；14:22:12 的 usage 讀回 usedPercent=100、ordinaryUsageAllowed=false、rateLimitReachedType=rate_limit_reached。result artifact 只保存一般 Codex turn failed，沒有更細的底層錯誤文字。
- 同一 Job：193a25da-21c0-4d40-a479-dcf3e4343e09；Thread：01a25e81-d852-7351-8fc2-c518f3691f2e；已結束 Turn：01a25e81-dad3-7960-a141-d715199d8810。
- Bridge Project ID=projects，工作目錄 C:\\project\\desktop-agent-runtime。已核對實際工作設定仍為 gpt-6.2-astra / high / standard，workspace_write，auto_review。續接省略模型、effort、speed、reviewer 選擇欄位以繼承；不重建 Job、不使用 reset credit 或額外額度。
- 暫停讀回 main HEAD 仍為 d0bbd98ba75c2b6b5380a874ec5d5ca3fb7cac75，42 項 tracked/untracked 工作檔案異動（不含被忽略的角色 YAML）。未 commit／push。套件、程式與測試變更仍在工作區。角色 YAML 的可逆差異另見 character-bindings.patch。
- 已建立今天 Asia/Taipei 16:00 的一次續接任務，先讀本文件、原 Plan.md、原 Job 與當時額度。如果原 Job 已由其他操作續跑，不可重複派工。

### Completed / Evidence

- M0–M4 的主要實作已落檔：typed persona package、共同 resolver/compiler、內容 digest、空白/BOM legacy fallback、Kuro/Yuki 基線內容、文字/語音同輪 snapshot、no-tools session Agent 狀態分離、同 UID reload 保留 Agent/History、Launcher 失敗恢復及同 Owner 遲到請求結算。
- 根代理與三位唯讀 reviewer 已獨立讀 Diff／測試內容。先前指出的同檔重讀 digest、冷啟逾時誤回滾、無 receipt 永久未知、未初始化 previous/health、同 Owner 遲到 POST、文字 locale 未接與反向否定等具體 finding，已依後續 Source 收斂。此為獨立 Source 審查，不是 reviewer 自己重跑測試或完整正式桌面驗收。
- 根代理讀到最後批次的 18 組測試輸出，275 個案例均 OK，包含 persona_runtime 11、persona_profile 10、persona_package 4、multilingual_speech 33、dynamic_tool_turn 4、no_tool_query_truth 8、turn_constraints 10、companion_memory 14、central_voice 10、concise_tool_speech 11、speech_semantic_alignment 38、speech_vnext 13、r2_settings_parity 3、qt_web_candidate 42、qt_web_existing_window 30、g3_conversation 24、r4_history_transport 2、runtime_capabilities 8。
- desktop_cli 另有 22/22 OK 的命令輸出；正式重啟期間也曾讀到 2 個失敗，之後再跑 22/22 OK，該測試檔沒有永久 Diff。保留這個時序差異，不把所有執行都描述成第一次全綠。其他舊 fixture 修正已獨立檢查，保留工具呼叫數、provider、scope 等行為斷言。
- 真實產品模型比較沿 gpt-6-luna / effort none，Codex 工作模型沒有切換。短句 baseline/candidate 皆一個模型請求、零 recovery、有音訊封包；沒有 Pet 播放回條，不能宣稱已聽到聲音或證明延遲改善。複雜樣本舊版與新版均遇 unbacked_value，TTS 原問題仍未解。
- 正式 Kuro 的新版已採用：上述 CLI ready/verified 與 /launcher/status 原始輸出已由根代理檢查，default/active/disk persona digest 一致；既有 refresh-memory 一次讀回成功。中央 Voice PID 34284 保持。這是正式服務採用與 API 讀回證據，不能替代 Qt 實際切角與對話操作。
- Kuro 34／Yumi 108 份 History 檔名集合及 Kuro 6 筆角色記憶概況在重啟前後一致；當時未選 history，不能宣稱已選對話的恢復完整通過。Yuki 仍用 yumi.yaml / yumi_01 / Live2D yumi / 既有 yumi→yuki voice 映射。

### Pending / Blocked / Unverified

1. **隔離回退演練未完成（AC14）**：最後停止於 .tmp/persona_verify_patch.py。命令先顯示 reverse applied，嚴格 bytes 比對在 .gitignore 失敗（LF/CRLF）；下一次在要求舊 persona_prompt_path 內容非空的 assertion 失敗，原 yumi.txt 本來就是空白/BOM legacy 問題。16:00 後先檢查演練與前像基準，驗證等價回退及重新套回；不要為使回退測試通過改造原版行為，不要把 reverse --check 當成完整回退通過。根代理透過 Project Workspace 讀 .tmp 腳本遭 denied directory，沒有換通道繞過；本項依已保存命令輸出判定未完成。
2. **正式 Qt 操作與 Yuki Runtime 仍待驗（M5）**：computer-use:computer-use 的 sky.list_windows / mcp__cua_repl 在重啟前後只列 Pet。已有 kuro.cmd show，Pet 選單也沒有 Qt 入口。mcp__cua_repl 要求替代 UI 技術由使用者明確指定；根代理已提出 Windows UI Automation 的非阻塞選項，截至本交接未收到選擇。續接先看本對話最新答覆；不得將預選選項當同意。其餘既有工具／正式 API 可完成的工作不受這個等待阻擋。
3. **UI 狀態差異待釐清**：Codex 曾透過透明 Pet 背景觀察到 Kuro／クロ 和 OFFLINE，而 CLI/API 及 qt-primary 連線是 ready。含義尚未確認，列 Observation；須用正式 Qt 直接觀察，不可宣稱畫面正常，也不能僅憑這個間接畫面宣稱 Backend 故障。
4. 依 Plan 12.3 補 Kuro→Yuki→Kuro、已選 History 的切換/重啟讀回、實際對話、唯讀工具、停止/下一輪及播放狀態。保留仍有效測試證據，只補尚缺與受影響部分，不重新大掃全專案。
5. 完成最終 acceptance matrix 與交付。AC15 仍是 baseline 內容遷移，沒有完成原作人格還原。TTS 長短句、OMI 主動分析、Mao Pro/Shizuku 及前端/Live2D 擴充不因本輪人格架構而被宣稱完成。

### Next Action

今天 16:00 後讀原 Job、usage、Git status、以上停止點；額度恢復且沒有其他 active turn 時續接原 Job。先完成隔離回退與證據彙整，再處理仍可完成的正式驗收。若 UI 技術選擇仍缺，保留該項 Blocked 並說明來源，不重問已答覆或重做已通過工作。

**封版判定：目前不建議整體封版；主要程式與測試完成，正式 Kuro 已採用，M5／AC14 與 Qt 操作證據仍不完整。**

## 16:00 後同一 Job 續接

已讀 77 行交接與原工作樹，Progress 前像 SHA256 329984324b7bdc2211ce9f94566017747bb782bb403d978bd0ff4b8ac072f1d4。依使用者提供的額度恢復讀回續作，保留先前 275 項、另跑 CLI 22 項和正式 Kuro 採用證據。沒有重啟。隔離演練已修正兩項驗證前提，分開比較換行，按 F01 承認舊 yumi.txt 是空白。初步逆向還原 21 個 tracked 檔（LF 正規化）、刪除隔離副本中的新增檔、還原兩份 YAML 欄位，正向套回 41 項一致。Ruff F,E9 每檔與 HEAD 比對，既有 24 項、現版 24 項、無新增。接著驗證舊版實際載入、資料跨版重開及 Qt 可見性。

### 續接新增讀回

- 原電腦操作工具 `mcp__cua_repl` 的 `cua.getState()` 和 `cua.listWindows()` 再查，相關視窗仍只有 Kuro Pet Renderer。既有 show 路徑及 Pet 選單均未提供可選的正式 Qt 視窗。未使用替代 GUI 技術。Qt E4 仍 Blocked。
- 既有 GET /launcher/status 200，backend 157796，兩連線仍在，can_hot_switch true、無 in-flight、無已選 History。Kuro default/active 版本仍同上。對該 target 呼叫唯讀 POST /launcher/tool-inventory，200、ok、229 個工具。這只證明清單可讀，沒有執行工具工作。
- 透過 `kuro_launcher.config.load_config` 取得既有映射及 `voice_client.readiness` 查中央 /health。kuro→kuro cold、yumi→yuki available，兩者 lastInference passed，當時中央已載入 yuki，PID 34284。未主動切模型。這些狀態不代表本輪 Qt 已發聲。
- 在 Open-LLM-VTuber 目錄只讀各原 UID 的 *.json，以 `chat_history_manager.get_history(..., strict=True)` 全數解析，kuro_01 34/34 可讀（33 非空）、yumi_01 108/108 可讀（107 非空）。`CharacterMemoryRepository.load` 讀 Kuro 6 筆，Yumi 原本無檔，未新建 yuki_01。僅記總數，不輸出對話或記憶正文。
- 新增本目錄 verify_rollback.py。首次跨版重開成功，但最後 digest 比對失敗，原因是這台 Windows 的 core.autocrlf=true 改變新檔換行。預設逆向與 HEAD raw 0/21、正規化 21/21，正向與 fixture raw 0/41、正規化 41/41。兩個套回 digest 分別變成 297752df… 與 23d5e631…。單獨改用 core.autocrlf=false 不能套用已是 CRLF 的前像。正在驗證只限單次命令的 input 設定，不改全域 Git。

### AC14 隔離回退及新增 AC09 回歸

- 第一版 41 檔 patch 的完整演練 exit 0。使用命令限定的 `git -c core.autocrlf=input apply`，逆向後 21/21 tracked 與 HEAD 原始位元一致，正向後 41/41 與隔離後像一致，兩包 digest 回到正式 Kuro 與磁碟 Yuki 的值。新的 Python 行程實際載入回退版 runtime_conf、Config、ServiceContext.construct_system_prompt、舊 model_dict speech style 與 History／Memory reader。舊 Kuro 有 persona，舊 Yumi 依 F01 沒有 persona section，兩者 inline 欄位已還原。三個版本均讀到原 UID 下合成資料，未建 yuki_01。這次未降級正式機。
- 額外 AC09 測試 `test_mcp_m0_consumers.py` 3/3 exit 0。首次 `test_mcp_m0_omi_path.py` exit 1，舊 fixture 用 SimpleNamespace，新的 dispatch 對 BatchInput 執行 dataclasses.replace 時 TypeError。改用 public chat 規定的 BatchInput，補齊測試手建 Agent 的 system 和 history 欄位。保留原工具清單、無自動呼叫與無舊 OMI 路徑斷言，另驗原輸入未被寫入 persona_turn。重跑 1/1 exit 0。這項是路由測試，未把其 fake loop 當成 AC05。沒有為測試改正式路由、權限或模型。
- 續接只新增驗證腳本、修此測試及更新紀錄。正式載入的程式及設定未變，不需盲重啟。已保留第一版 patch，將以含這項 fixture 的 42 檔版本重新驗證。

## M5 最後檢查點（2026-12-10 台北 16:00 後）

**PARTIAL，正式 Qt E4 Blocked，未封版。** 本節更新前面各階段狀態。原 Plan、原始失敗、額度暫停與交接均保留。main 基線 d0bbd98ba75c2b6b5380a874ec5d5ca3fb7cac75，Plan SHA256 仍為 0c43a463d175633c7f1e40f7838aed9fca42d32892b7f3c0f10381dbe89bc9d1。未 stage、commit、push。

### 可審查差異與重跑

- `git status --porcelain -uall` 共 44 項，包含原 Plan 與本次驗證文件。完整程式／設定／測試 diff 在本機 `.tmp/kuro-persona-20261210-final.patch`，162670 bytes，SHA256 **145a613a348da88a1bd418cf0b202d7996972ac16f7cf41e8581c240e957c24f**。以此取代上面 41 檔版。共 42 檔，+2144 / −295。含 22 個 tracked、18 個新增程式／包／測試／比較檔及兩份 ignored YAML 的相關欄位。不含 Plan、Progress、驗證腳本和已併入的 character-bindings.patch 本身。一般 git diff 不會展示新檔或 ignored YAML。
- `git apply --stat .tmp/kuro-persona-20261210-final.patch` 列完整路徑。主要接縫在 persona/、config_manager、service_context、websocket_handler、routes、BasicMemoryAgent、BatchInput、single_conversation、兩角色包與 model_dict、Launcher records/runtime_conf/qt_controller/qt_web_adapter/qt_chat_client 和 launcher_qt。未更動 Mao／Shizuku、工具授權、交易、記憶庫或中央 Voice 生命週期。
- 於 repo 根目錄執行下列隔離驗證。腳本只在本次基線和相符的差異上重建並核對 patch。若本機暫存 patch 遺失，腳本可在原工作樹仍完整時重新產生。後續有其他人變更時先重審，勿用舊 patch 覆寫。

~~~powershell
$p = 'docs/agent-runs/kuro-persona-architecture-20261210'
$py = '.\envs\kuro-llm310\python.exe'
$env:PYTHONPATH = 'Open-LLM-VTuber/src;Open-LLM-VTuber;.'
& $py "$p/verify_rollback.py"
& $py -m ruff check "$p/verify_rollback.py" Open-LLM-VTuber/tests/test_mcp_m0_omi_path.py
& $py -m py_compile "$p/verify_rollback.py" Open-LLM-VTuber/tests/test_mcp_m0_omi_path.py
git diff --check
git -c core.autocrlf=input apply --reverse --check .tmp/kuro-persona-20261210-final.patch
~~~

以上通過，最終隔離演練 exit 0。Git 的 LF/CRLF 提示仍存在。演練結果如下。

| 路徑 | 逆向與 HEAD 比對 | 正向與本次隔離後像比對 | 實際載入 |
|---|---|---|---|
| 本機 Git 預設 true | raw 0/22，換行正規化 22/22 | raw 0/42，換行正規化 42/42 | 資料可讀，套回後 digest 改變 |
| 單次命令 input | raw 22/22 | raw 42/42 | 另開行程驗舊版，再套回新版，兩包完整 digest 與上列採用／磁碟值一致 |

隔離腳本以公開模板、角色欄位及合成 agent/tts 設定跑真 builder、typed Config、提示合成、舊語氣載入。建立資料時隔離索引通知。各次重開均確認原 UID、內部名、Live2D、傳入的 voice、History 名稱與內容、Memory 內容，未另建 yuki_01。正式 voice 映射另有設定與健康讀回。兩份 ignored YAML 的舊角色欄位依原讀回重建，非完整位元前像。42/42 僅含合成後綴，不能推論使用者原 YAML 全檔逐位元相同。

若需實際回退，先保存本機 patch、核對 SHA、確認閒置，檢視兩份 YAML 欄位與其他人後續修改。以上 reverse --check 成功且範圍仍相符時，執行同命令移除 --check。正向恢復則移除 --reverse，仍先 --check。兩方向都保留 `-c core.autocrlf=input`，不改全域設定。沿既有 Launcher 正常載入／重啟，使角色設定重新產生 generated，查原操作終態、有效身分、兩組 History／Memory、voice 與新版 digest。舊程式無新診斷欄位且會帶回 F01／F02。不要清庫、改 UID、整份回寫 settings、停止共享 Voice 或盲重送。本輪沒有降級正式機。Launcher 尚無跨自身意外退出保存進行中交易前像的證據。

### 定點測試收據

命令為 `& $py -m unittest discover -s <目錄> -p test_<名稱>.py`，每檔獨立執行。以下依各檔最後一次結果加總 **21 組 301 項通過、0 跳過，exit 0**。沿用 18 組 275 項，加上 desktop_cli 22 和續接新增 4 項。未重跑全套。

| 目錄 | 名稱及案例數 |
|---|---|
| Open-LLM-VTuber/tests | persona_runtime 11、persona_package 4、dynamic_tool_turn 4、no_tool_query_truth 8、turn_constraints 10、companion_memory 14、mcp_m0_omi_path 1、mcp_m0_consumers 3 |
| tests | persona_profile 10、multilingual_speech 33、central_voice 10、concise_tool_speech 11、speech_semantic_alignment 38、speech_vnext 13、r2_settings_parity 3、qt_web_candidate 42、qt_web_existing_window 30、g3_conversation 24、r4_history_transport 2、runtime_capabilities 8、desktop_cli 22 |

首次失敗另見前文。desktop_cli 曾在重啟期間有 test_ack_and_timeout_are_not_ready、test_offline_stop_persists_without_spawn 失敗，單跑 22/22。只能確認時序重疊，未證明唯一原因。既有 Ruff 24 項未順手清理。M0 的 F01、F02 回歸測試已由紅轉綠。AC13 的八次 E3 數據保留於上文，無需再消耗模型額度。

### 最終 AC 判定

| AC | 已取得證據 | 仍待確認 |
|---|---|---|
| 01 | E2 通過。package-only、inline、legacy、BOM 空白、壞包與重複引用同檔單次讀取 | 無額外正式要求 |
| 02 | E2 typed round trip。正式 Kuro 設定及名稱已讀 | Qt 選 Yuki 的實際顯示與套用 |
| 03 | E2 同路徑改內容、refresh、簽章與模型收件。正式 Kuro 同內容 refresh 一致 | Qt 同角套用與切換後版本 |
| 04 | E2 active 載入／setter 故障、兩 context、History/context_id、事件、generated 前像、selection／phase／run_id、冷啟退出與晚到、並行寫入均有測試。缺 receipt 時以原 ID 結算，同 owner 兩種遲到順序與換代均覆蓋 | E4 正常切角。未知提交保留對帳，不重送 profile |
| 05 | E2 通過。正式 chat→dispatch→三模式收件，驗異於當下 Agent 的 static、style、examples。prompt 分支由測試在 native 首圈後切入。另驗 no-tools 真 chat 和更新 | 未宣稱連線到每種外部 provider |
| 06 | E2 no-tools A/B/default 與重連、refresh 隔離。正式兩 client 已連線 | 正式 Yuki 無工具回合 |
| 07 | E2 跨 UID 真檔重開與回退。正式 142 份 History 可讀，記憶概況如上 | Qt 切角、新訊息顯示 Yuki、已選 History 切回及重啟 |
| 08 | E2 formation／持久化 sentinel，真 display 沿原流程。E3 未將虛構經歷當事實 | Qt 樣本與長期誤述風險 |
| 09 | E2 工具路由、拒絕／未知、OMI receipt 與 History consumer。正式 inventory 可讀 | E4 Kuro 實際唯讀工作與工具證據 |
| 10 | E2 同輪 normal／Bridge／recovery、zh-Hant wire、無跨角借用、映射與雙向否定語言要求。E3 短句有封包 | E4 兩角短長句、Pet 回條與聽感 |
| 11 | E2 中斷、超時、display／History 與呼叫次數。E3 複雜樣本兩版本均 unbacked_value | Qt 停止、下一輪、實際等待及缺字。既有語音問題未解 |
| 12 | E1/E2，正式 Kuro default、active、磁碟與 refresh 已讀 | Yuki 有效版本與切回 receipt，OFFLINE 畫面含義 |
| 13 | E3 對照報告已交付，含成本、文字時序、repair、首封包與品質限制 | E4 首音、播放及品質。單次樣本不能推論普遍改善 |
| 14 | **隔離回退通過**。實際逆向、舊版讀取、正向、兩 digest 及跨版合成資料均驗證 | 正式機未降級。若觸發正式回退，依上列步驟現場讀回 |
| 15 | **baseline**，只遷移既有內容 | 無完整原作研究，不宣稱還原 |

### 解除 Qt 阻擋後的下一步

由使用者將正式 Qt 主視窗帶到前景，讓原工具能列出並選取，或明確指定可使用的替代 Windows UI Automation。若仍無此途徑，以下操作須由使用者在正式 Qt 完成並提供可核對的結果。待選問題沒有預設同意。依 Plan 12.3 續接，不重建 Job。

1. 確認 Qt 狀態及 OFFLINE 含義。Kuro 選一筆既有 History，做一般對話及一次實際唯讀工作。記錄去識別的對話識別、工具結果與顯示。
2. 套用 Yuki，核對 Yuki／雪雪、yumi_01、原 History／Memory、Live2D yumi、voice yuki、無工具、default／active digest。確認新訊息名稱和無跨角色殘留。
3. 兩角各驗短答、較長回答，停止後再送下一輪。分列文字、History、repair、WS、Pet 播放回條與真人聽感。若未取得證據保留 Unverified。
4. 切回 Kuro，重載同角並核對選定 History、UID、記憶、voice、digest。之後才做這輪切角驗收所需的一次正常重啟，追原操作並再讀回。不可用先前未選 History 的重啟取代。

本次僅涵蓋現有 checkout。安裝包收錄、正式 Yuki、兩角 Qt 互動與實際播放仍 Unverified。沒有變更原排程或另外派工。

## 16:49 後使用者縮限至人格核心

本節取代上節的桌面下一步。正式桌面由使用者自行查看，不要求 UI 協助。已停止桌面操作與前端驗收，未使用替代 UI 技術，這輪沒有新增 UI 修改可回復。保留既有名稱映射。OFFLINE 為獨立觀察。縮限前唯讀讀回仍為 backend 157796、kuro_01、digest 9029d0e9…、兩 client、未選 History。未切換正式角色、未注入正式訊息、未重啟。繼承 301 項及前版 AC14。續作聚焦雙 context 原子 refresh 故障及真實唯讀工具、跨 UID 對話和已選歷史的隔離整合。

### Refresh 故障確認及修正

`-m unittest discover -s Open-LLM-VTuber/tests -p test_persona_runtime.py -k refresh_is_atomic` 初次 exit 1，partial refresh publication。複製 Yuki 包並更改 core，在 default setter 已改寫後注入故障。已改 service_context.refresh_system_prompt 和 websocket_handler.launcher_refresh_memory，單次解析後各自計算簽章，沿現有 publish 一起採用並回復失敗 setter。相同命令改用 -k refresh，3/3 exit 0，含重試恢復、未重建 Agent／provider、History／context 與無關 session 不變。僅隔離故障，無正式事故證據。尚未載入這次修正至正式行程。

### 跨角色整合及舊對話續接

新增 test_persona_journey.py。首次測試切回較舊已選 Kuro 對話失敗，取到最後寫入的另一筆。原先擬讀合成檔案，但既有 kuro-filesystem 僅開放歷史搜尋，discovery 未提供 read_text_file。沒有改權限或換入口讀檔，改測另一個已允許操作 kuro-web::get_current_time。只在暫存目錄產生合成 History。chat_history_manager 新增專供自動續接的選擇，僅 websocket_handler._resume_latest_history_or_create 使用。先取原檔時間再供原列表補預設值，以實際 last_opened_at 優先，缺值用持久更新／訊息／建立／檔名時間。未改列表順序、明確選取、新建、刪除或未選取契約。
`-m unittest discover -s Open-LLM-VTuber/tests -p test_persona_journey.py` 4/4 exit 0。實際設定、兩 ServiceContext、切換、同角套用、refresh、process_single_conversation、History 存取、Agent chat、MCP discovery／policy／executor／stdio 真實時間工具。Kuro 前後兩次各從工具回條取完整 ISO 進模型收件、display 與 History，Yuki 不提供工具。此組模型為可斷言的 scripted receiver，隔離音訊、索引通知與 formation。另涵蓋明確選中空對話、無 metadata／無效時間／時區、舊對話無新訊息、legacy bootstrap。新 primary session 的 fenced list 仍未選取，後續明確選擇才讀回。正式端沒有執行這些切換或訊息。

### 真實產品模型對話與逐輪收據

`& $py "$p/probe_journey.py" --real-model` 使用既有產品 provider gpt-6-luna、effort none、store=false 與暫存合成對話。沿真實 Responses 請求、角色設定、dispatcher、同一組切換與真實本機 MCP 時鐘。測試只允許查台北時間，未變更實際工具授權。音訊與自動記憶形成隔離，無正式 History 寫入。這是 E3，沒有測播放或人工聽感。
- 初次 exit 0，但舊探針把 Kuro 的時計累計到 Yuki 列，該列不能作隔離證據。已改逐輪統計，送出前逐一斷言本角色 static 與合成 PRIVATE 標記存在、另一角色標記不存在。另檢查 Yuki 每次 provider body、回答及寫入的 display 均沒有先前 Kuro 取得的時間或 PRIVATE_kuro。失敗會令探針失敗。
- 16:59 新探針 exit 0。Kuro 5 次 provider 請求、clock_calls=1，真實工具值 2026-12-10T16:59:10.375933+08:00，後續模型收件、display 和 History 保留完整值。Yuki 1 次請求，無 tools、clock_calls=0、clock=null，保留未確認狀態。兩者 isolated=true、fact_preserved=true、history_match=true。切回 Kuro 讀到原收據。兩端 digest 分別 9029d0e9…、d633ff21…。未將模型呼叫次數解讀為單一時間工具執行次數。
- 根代理依原實作範圍評估載入新版後端，因無法讀取未送出草稿／附件而先保留原行程。載入時機等待根代理轉達選擇，未獲得可捨棄暫存狀態的指示。

## 17:03 交接摘要，取代先前「最終」狀態

**人格核心的本輪程式修正、隔離整合、真模型驗證及回退演練已完成。最新 Python 尚未載入正式行程。** 依最新指示保留現有視窗和行程，根代理已詢問載入時機，由原 Job 後續接收選擇。使用者自行查看桌面，沒有待辦的代理 UI 操作。原 Plan 12.3 的完整桌面證據仍未取得，不能按原完整範圍封版。OFFLINE 只留作獨立觀察。原作研究仍為 baseline。

### 本輪差異與命令

- 修改 service_context.py、websocket_handler.py、chat_history_manager.py。補 test_persona_runtime.py，新增 test_persona_journey.py、probe_journey.py，更新 verify_rollback.py。沒有修改前端、角色內容、既有工具權限、共享 Voice 或正式資料。未 stage、commit、push。
- 使用前文相同 Python、PYTHONPATH 和逐檔 unittest discover 命令。實際重跑 Open-LLM-VTuber/tests 的 persona_runtime 12、persona_journey 4，tests 的 persona_profile 10、r1_history_parity 20、r1_ws_dispatch_regression 6、r4_history_transport 2。**本輪六組 54 項通過，均 exit 0、無跳過**。後三組是隔離的歷史與傳輸測試。依各檔最後一次結果，前次 301 加上新案例 1+4+20+6，共 24 組 332 項。這是跨階段證據，沒有在最終版本一次執行全部 332 項。
- 本輪七份 Python 檔 py_compile 通過，git diff --check 通過。Ruff F,E9 在其中六檔通過，chat_history_manager.py 有 7 項 F841，HEAD 同為 7 項，均為既有未使用例外變數。原 Plan SHA 未變。
- `& $py "$p/verify_rollback.py"` 對新版本 exit 0。現用本機差異為 **.tmp/kuro-persona-20261210-m5.patch**，194837 bytes，SHA256 **eb518e3ee222bd7f5e06661dcb0785fa8c4ae8cb5f50f7537724bcb61c855f15**。用 `git apply --stat` 可列 45 檔，+2836 / −306。工作樹 47 項可見，另有 ignored 角色 YAML。重放腳本可由相符工作樹重建這份 patch。原先 41 與 42 檔版本只保留作歷史。
- 目前工作樹 `git -c core.autocrlf=input apply --reverse --check .tmp/kuro-persona-20261210-m5.patch` exit 0。隔離實際逆向後 tracked raw 23/23 等於 HEAD，正向 raw 45/45 等於隔離後像。預設 Git 換行路徑僅正規化後相等，digest 改變。input 路徑重開兩角色、原 UID、合成 History／Memory 和 digest 均通過。兩份 YAML 仍僅有語意前像，演練使用合成後綴。實際回退沿前文流程改用本次 m5 patch，未在正式機降級。

### 目前正式行程及載入限制

- 17:02:34 台北以既有 `kuro.cmd status --json`、Backend GET /launcher/status、Pet GET /status、啟動設定及 PID 讀回。Qt PID 138388、boot 0cac7c46b59443a48a22a5a29305a04f，Backend 157796 自 14:15:44 運行，早於本輪 16:54–16:56 的 Python 更動。Launcher ready、五項 checks 與 chat handshake 皆正常，**restartRequired=true**。目前只有先前版已被採用。沒有新的重啟操作或新收據。
- Backend reason=idle、can_hot_switch=true、無 in-flight、未選 History，qt-primary 和 pet-presentation 已連線。Pet 149976 回 idle，麥克風、相機及畫面擷取皆關。Launcher 的 playback 固定回 unknown，無直接播放回條。中央 Voice PID 34284 未變。啟動設定與當前 Kuro、desktop-agent-runtime、hoodie 相符。kuro_01、voice kuro、use_mcpp true，default 與 active generation／persona 相同，磁碟 digest 9029d0e9… 相符。人格內容沒有在本輪更改，digest 相同不足以證明新版 Python 已載入。
- 僅記雜湊前 16 位和統計。按檔名排序，依序串接各 JSON 的 SHA256 原始摘要再取 SHA256。kuro_01 共 34 份，集合內容摘要 3a4ff37e7a1abffd，角色記憶 6 筆、檔案摘要 79d6b91544b10d43。yumi_01 共 108 份，集合內容摘要 da05edbe1c5cb5ee，原無角色記憶檔。兩組檔名集合摘要仍為 746b2214169c8416／2915a393b7e4bc78。無 yuki_01 資料。這些內容摘要是後續採用前對照。
- Launcher 回 visible=true。既有 qt_control.observe/report 回服務與握手狀態，沒有未送出內容欄位。載入路徑 cli.wait_exit → DesktopControl.stop 會關閉原 owner。只為確認恢復能力而核對既有發行檔 main-lk_2dONi.js 的保存方式，草稿和附件保存在記憶體，初始化為空。沒有讀取使用者草稿或附件，也無證據證明當下有或沒有草稿。不能用 idle 推定可安全捨棄。未改 UI、未操作正式角色或注入訊息。
- **維持原狀等待根代理後續轉達，不阻塞本輪。** 若選擇稍後載入，保留現有服務。若選擇可立即重啟，先重讀 owner、boot、閒置、選取狀態及 profile；若已換代，先核實是否已採用。仍須重啟且符合選擇時，沿既有 Launcher 以當時讀回 boot 執行一次 `kuro.cmd restart --expected-boot <boot> --json`。追原 operation 的終態，核對新 PID／boot、restartRequired、default／active／disk、角色與資料摘要及共享 Voice，勿盲重送。無須操作前端。

### AC01–15 增補判定

| AC | 最新證據 |
|---|---|
| 01 | 沿用 E2 載入相容通過。 |
| 02 | E2/E3 兩角色設定、內部身分、實際寫入名稱和 voice 綁定已驗。 |
| 03 | E2 refresh 更新與失敗恢復通過。原正式 Kuro 讀回有效，新修正待載入。 |
| 04 | E2 追加 default setter 改寫後失敗、兩端回復及成功重試。 |
| 05 | 沿用三模式 E2。新增 E3 真 provider 請求包含各自 static 和當輪資料。 |
| 06 | E2/E3 各自 Agent 和私有內容隔離，Yuki 無工具。 |
| 07 | E2 跨 UID 切回、較舊及空白選取、舊檔、同角、全新服務 context 明確重選均通過。E3 切回 Kuro 讀到原工具值。新 primary 預設不自動選取。 |
| 08 | 沿用 formation 與持久化測試。新整合刻意隔離自動形成，無正式記憶寫入。 |
| 09 | E3 真模型及既有本機唯讀工具完成，時間完整傳回。Yuki 沒有取得該時間。 |
| 10 | E2/E3 驗設定、TTS engine voice_id 及文字資料。共用 Voice 未呼叫，未新增實際播放證據。 |
| 11 | 沿用中斷及恢復測試。較複雜語音樣本的既有 unbacked_value 仍未解。 |
| 12 | 先前正式 Kuro 版本可讀，隔離切角同時檢查 default／active。新版載入待定。 |
| 13 | 沿用八次成本與品質樣本。新增逐輪真模型請求及工具事實隔離證據。 |
| 14 | 最新 45 檔版本隔離回退、實際舊版讀取及正向恢復通過。 |
| 15 | 只遷移 baseline，無原作還原結論。 |

表內 E2／E3 不推定正式桌面 E4。使用者保留自行驗收的畫面、正式切角與播放聽感，已從本輪代理工作移出。


## M5 正式採用，2026-12-10 台北 17:11:13

使用者已明確選擇現在重啟，沒有要保留的草稿或附件。17:10:33 及提交前以既有 Launcher 與服務狀態獨立查核，原 boot 0cac7c46b59443a48a22a5a29305a04f、revision eae661431d7a719d、Qt 138388、Backend 157796、Pet 149976、restartRequired=true。上次 start 記錄 8051fb53b4564f62a206cde5d807460e 的 scheduled 是排入啟動時的回覆，同 ID 已有先前終態收據且目前 ready/verified。未見其他 Launcher 變更行程、未決切換或進行中對話。Kuro、未選 History、Pet idle、中央 Voice 34284 與資料摘要皆符合基準。準備經正常 Launcher 以原 boot 限定提交一次。若在此處中斷，先查原操作，勿重送。未碰先前 DIRECT 通道及其收據。


### 採用終態與獨立讀回（2026-12-10 17:12 台北）

**最新 M5 Python 後端已正式載入，Kuro 服務驗收通過。** 本節取代先前等待載入的狀態。正式環境只執行一次 `kuro.cmd restart --expected-boot 0cac7c46b59443a48a22a5a29305a04f --json`，沿同一個 Launcher operation `a2a01b0472de47d2a2e556dc95f32986` 等到 `result=restarted`、exit 0、phase/state ready、reason verified。17:11:56 曾讀到 starting、尚未握手。last.start 的 scheduled 是排入啟動時的記錄，最後由原 CLI 完成驗證。17:12:26 起再次以獨立 status、Backend 與 Pet 狀態、監聽 PID、磁碟 resolver 及資料摘要交叉核對。獨立 status operation `953a200d7e8b4530b07c92fda5669060` 回 observed、exit 0。

| 項目 | 原值 | 採用後 |
|---|---|---|
| boot | 0cac7c46b59443a48a22a5a29305a04f | f1f22a76a415475fb41b69b8cd9eef7f |
| Launcher revision | eae661431d7a719d | 13e0e8678ce32d5a |
| restartRequired | true | false |
| Qt / Backend / Pet PID | 138388 / 157796 / 149976 | 45228 / 131268 / 57808 |
| 共享中央 Voice 18890 PID | 34284 | 34284 |
| checks | 5/5 | 5/5 |
| chat | 4/4 | 4/4 |

- 舊 Qt、Backend、Pet PID 留存 0。新 Backend 17:11:39 啟動，晚於本輪程式修改。23456、23567 監聽 PID 與新 owner 相符。中央 Voice 啟動時間仍為 2026-10-28 01:18:10。沒有操作共享 Voice。
- llm、bridge、core、pet、profile 全 true。connected、handshake、characterMatch、projectMatch 全 true。unownedOrUnknown 為空。qt-primary 與 pet-presentation 均連線，Backend 與 Pet 均 idle，無在途切換，未選 History。維持 kuro_01、Kuro／クロ、desktop-agent-runtime、Live2D kuro、hoodie、voice kuro、gpt-6-luna、use_mcpp=true。
- active 與 default 同 generation，兩端 persona 完全相同。disk、active、default 均為 Kuro package revision 1，content_digest `9029d0e9a27d97a49667f9fe1803edbfc690fb0529f7c404f6c101a750780c36`。兩端 system_digest `1b6eaae64bb9a47d1543dd2bb89dbf8757ce96f19e2a3c5926ceb5812115399a`，agent_system_digest `ac8139265928739225a8379abd9cec70c8a1e39e60b48a0efa06529a332c2648`。本輪人格內容未改，Python 採用依據為換代、revision 更新與 restartRequired=false。

沿 17:02:34 相同的 `.tmp/m5_owner_readback.py` 算法，17:10:33 採用前與 17:12:26 採用後均符合基準。以下僅列 SHA256 前 16 位及數量。

| UID | History 數 | 檔名集合 | 內容集合 | 角色記憶數 | 記憶檔 |
|---|---:|---|---|---:|---|
| kuro_01 | 34 | 746b2214169c8416 | 3a4ff37e7a1abffd | 6 | 79d6b91544b10d43 |
| yumi_01 | 108 | 2915a393b7e4bc78 | da05edbe1c5cb5ee | 0 | 原無檔 |
| yuki_01 | 0 | 4f53cda18c2baa0c | e3b0c44298fc1c14 | 0 | 無檔 |

本次正式採用核對完成，AC03／AC12 的新版待載入項已解除。未操作 UI、切角、注入訊息、重放測試或修改程式與設定，未 commit／push。沒有重試、恢復或改動先前 DIRECT 通道與收據。正式畫面、跨角色互動及播放聽感留由使用者自行驗收，playback 仍為 unknown。既有 E2／E3 證據及語音限制沿用，AC15 仍為 baseline，不宣稱原 Plan 全部 E4 封版。
