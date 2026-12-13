# 雙角色與自主工作進度

2026-12-13，時間採 Asia/Taipei。以 [Plan](Plan.md) 的六個產品情境為主驗收。保留既有成果、正式資料和專案 owner。使用者已授權本次受管重啟測試，原有雲端額度、公開論文與角色實驗可用。未取得交易、發信、改授權或回填歷史的授權。

## 起點

- 15:02 以 main 83923e89 的工作樹開始，git status --short 114 筆。本機忽略目錄 `.tmp/kuro-autonomy/before` 和 before.json 保存相關原始碼前像，生成設定、私人資料與舊工作目錄不作測資。先前的 [基礎修復](../kuro-foundation-20261212/Progress.md)、[Speech V3](../kuro-speech-pipeline-v3-20261213/Progress.md) 和 [K09](../kuro-k09-20261212/Progress.md) 保留各自的驗收範圍。
- CLI ready / verified、restartRequired=false、revision 9b33da4a7cfe3029。Qt 52392、Conversation 54440、Pet 25680、Core 53540、Voice 47592。Qt 一個 primary、Pet 一個 presentation，Kuro persona revision 2，gpt-6-luna，voice kuro，桌面 Shell 5120×1440，播放器 10%、idle。共享服務另由各自的 owner 管理。
- Core SQLite 透過 mode=ro 和 query_only 讀回 schema 5，quick_check ok、外鍵錯誤 0、9 triggers、通知稽核 7、Google operations 0。待核對 v5 完整定義和備份恢復。中央經歷 probe 四組 grant 相符、四個首頁皆 0，原操作查詢測試為預期 404。本機只觀察到一份 formation receipt。尚未推論原因或回填。
- 已讀產品願景、Operating Model、品質門檻、架構與資料流、驗收及研究邊界。Yuki UID 是 yumi_01，voice yuki，use_mcpp=false；不能以 Kuro 的工具授權代替。

## 執行順序與決策

1. E03、E06、E08 共用一個 Qt、Conversation Host 及 Electron 主程序。以原 conf_uid 識別各自的 context、會話、角色設定、執行與呈現。使用單 Qt WS 的邏輯通道延續既有排他性，每個角色獨立 BrowserWindow 與 renderer 以隔離 Cubism、播放和幾何狀態，保留一個 Pet control owner。共用 Voice 有單一推論鎖，安排語音輪流，允許模型、文字與工作並行。
2. E04、E05、E07 以原 Runtime 的角色模型和經核准的唯讀來源處理分工、交接、研究及成長。工作狀態能在關閉 UI 後恢復。研究和對話的資料邊界獨立，沒有自動寫入使用者事實的途徑。
3. E01、E02 穿插進行，包含正式只讀核對、經歷／跨角色與更正實驗、歷史長度量測、崩潰恢復、權限與來源。以量測決定改動。
4. 驗收依次區分隔離測試、真實 Provider／Owner、實載版本、使用者介面和跨日行為。每次部署由 Launcher 核對 boot 和操作終態。開工後先取得本機分段 commit 授權。12/14 00:17 使用者補充，當週額度剩 7% 時補齊工作文件、做最後 commit 並 push。僅納入本次相關內容。

## 續作

12/14 02:17 進入使用者指定的 7% 收尾。先讀[驗收、交付與下一步](Acceptance.md)與[操作指南](../../guides/DesktopAgents.md)。正式桌面已恢復一般模式，boot 58eaeafc70b44a47873b6e9a823b5bdb，revision 1b4ef078572b8729，rd29，11/11 match。Kuro 與 Yuki 都在運行。最後程式提交 84d73f6，結尾提交只有本目錄三份 Markdown，目標為 origin/main。實際提交與推送結果以 Git 及本輪交付回報為準。下文按當時狀態排列，舊的「待採用」以後續記錄為準。

續作時先查當前 boot、實載版本、有效授權和原工作收據。不要重跑已完成的四份正式測試工作或已取消的隔離第三期。保留原測試 History。自然使用新記憶、人工聽感、長期研究通知與多跳召回仍有缺口。Gmail 重新授權和舊日誌疑似金鑰輪替由帳戶持有人處理。

## 15:20　第一批 E03／E06／E08 已取得隔離實機證據

Qt 邏輯通道、各自 BasicMemoryAgent、原 History owner、每個 BrowserWindow 的 webContents.ipc、按 agent_id 分派的 Pet WS、共享音量與語音順序鎖已接通。每回合使用原 Speech V3 段落與 ACK。修復舊 handle_disconnect 先 pop 再找 context 導致無法 close 的問題。新組態入口為 [desktop_agents.yaml](../../../desktop_agents.yaml)，沿用使用者私有角色包和 Launcher 既有聲線。尚未換版正式 Launcher。

測試命令為專案 Python -B -X utf8 執行 [live_sessions.py](live_sessions.py) --live，語音另加 --voice。臨時 loopback、History、memory、獨立 Electron userData，停用 MCP 與中央經歷，無麥克風。測量包住實際 AsyncLLM.chat_completion 的迭代時間，非服務端 GPU 時間。使用 QtRuntimeChatClient 和 QtOwnerAdapter，尚未經完整正式 WebEngine 畫面。原始收據只在本機 .tmp/kuro-autonomy/session-*。

| 本機目錄尾碼 | 路徑 | 模型重疊秒 | 輸入／快取／輸出 tokens | 結果 |
| --- | --- | ---: | --- | --- |
| 1797145944205236800 | gpt-6-luna 文字 | 2.516 | 19305／0／157 | 兩角色獨立實例、各自姓名和不同指定詞均匹配，2 個 request，2 份獨立 History 逐字相符 |
| 1797146209411647500 | 同模型、中央 TTS、雙 renderer | 2.296 | 19305／0／151 | 2/2 completed，4/4 段 playing、ended，兩視窗可見，隱藏 Yuki 不影響 Kuro。取樣僅見動作，Inspector 未列出 fallback 嘴型 |
| 1797146352381010800 | 修正 Inspector 後重跑 | 0.984 | 19305／19299／184 | 2/2 completed，6/6 段 playing、ended。758 次取樣，Kuro 87、Yuki 79 次開度 >0.1，峰值均 1，379 組相鄰取樣雙開 0。模型等待與 Voice 切換分開，兩人首音在測試計時 13.359、34.844 秒 |

第二批語音測試從第一人 ACK 到第二人首音約 6.4 秒。只有少數樣本，未取得費用或聲學評分。Node 56 項通過，renderer 型別、Vite build 通過，保留 Cubism 非模組 script 警告。Python 第一批 112 項通過，首次有兩項 CLI 子程序工作目錄匯入問題，調整隔離 PYTHONPATH 後重測。改用錯角整包拒收並確認正確聲音仍可播放。原 Pet renderer 前像另存 renderer-before。下一步為 Qt 焦點 UI 與實際協作。

## 15:34　Qt 主介面與效能基準

- [live_window.py](live_window.py) 配 [live_sessions.py](live_sessions.py) --live --window 透過正式簽章驗證、QWebEngineView、QWebChannel、原 Qt WS、兩個真實 Provider 實例和暫存 history 驗收。第一輪 session-1797146988468990500 視窗的檔案與文字草稿輪替成功，sendText 被背景讀取歷史重選當前對話阻擋，模型呼叫 0。已改清單附選中 timeline，讀取可與當前會話並行，舊協定保留相容。原本主計時器已遞迴清逾時，毋須再排兩次。
- session-1797147089690267500，Qt bundle cb6b4b84，文字 gpt-6-luna，兩人分別 29、19 字，姓名、指定詞、串流、歸屬、歷史完全匹配，重疊 2.453 秒，19290／19284／143 tokens。測試隔離的 Today 和記憶工具另有 owner_exception、owner_failed_or_offline（待改正 fixture）。760×540 截圖轉場有遮擋，待重驗。原始碼 pin 已換，正式程式尚未換版。
- 40 項現行 Qt Python case 過。初次 56 項含 7 個 controller mock 未提供 registry（已修 fixture），另 6 個 W6–W8 歷史雜湊、已退役 widgets 路徑前提不符，不改舊門檻冒稱通過。新增兩個 Node 案例驗證草稿／附件／雙方同時回覆及多個 FileReader 跨角色，均過。原型別清單測試漏列原有 HistoryBridge.historyProjects，已補檢。
- [history_bench.py](history_bench.py) 隔離，實際全量 JSON 原子寫入，使用者／AI 成對 turn，未接索引或中央。100 則總耗 1.043 秒、末百 p95 11.869 ms，完成檔 30768 B，歷次檔案大小和 1589292 B。1000 則總耗 14.575 秒、末百 p95 27.654 ms，301219／151118893 B。為減少原寫法的磁碟負擔，10000 則基準先產 9900 再實寫 100 則，耗 10.853 秒、末百 p95 129.281 ms，末百累計 299084501 B，完成 3005720 B。讀 timeline p95 分別 0.538／5.953／42.849 ms。累計檔案大小非實體磁碟 I/O。需處理熱路徑及讀取契約。
- 公開關鍵字 retrieval augmented generation，三來源各 10 筆，Crossref 1.34 s，有摘要 2，回應標頭 public limit 1/s、同時 1。arXiv 1.39 s，Atom 10 筆。OpenAlex 2.33 s，9 筆有摘要。保留來源、編號、查詢、時間、作者與摘要可用性，不推論已讀全文。下一階段 E05／07、E04 實際研究及協作。

## 15:58　E05／E06／E07 研究室、交接及語音

- 在既有 Conversation Runtime lifespan 內增加角色工作執行器。由 Qt 原生簽署，WS 驗 owner、client、request、內容與操作 ID。工作簿為此 owner 的私有 SQLite，保存原始請求回執、角色、階段、來源、成果、恢復與版本。Core 繼續管使用者行事曆／Today。角色專屬成長僅在有授權的研究中產生，可退回舊版。沿用角色設定，但獨立研究不帶私人 History 與 MCP。外部只送公開題目的檢索字，正文、摘要和同伴成果都當資料。
- 公開查詢先導實測，OpenAlex、arXiv、Crossref 有摘要篩選後各回 10 筆有摘要，0.73／2.722／1.115 秒。以 [arXiv 使用規範](https://info.arxiv.org/help/api/tou.html)、[Crossref API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/)、[OpenAlex](https://help.openalex.org/api/authentication/) 及實際回應決定速率與故障處理。
- 以 --live --work --extended 在暫存環境研究檢索增強生成。session-1797147889178525600 完成共同研究 11.425 s。Kuro arXiv 0 後改 OpenAlex 10，Yuki OpenAlex 10，都有作者及摘要，分別引用 3、2 項，Kuro 彙整引用兩方 3 項。兩人寫作重疊 3.094 s，Yuki 聊天 0.75–3.594 s 與 Kuro 規劃 0.266–1.906 s 及搜尋並行。交接耗 2.623 s，Yuki 自選研究 7.083 s。兩人原始成長 v1、退回基線 v2、回復 v1 內容成 v3，Yuki 再自選至 v4。Kuro 暫停時 Yuki 仍可工作，重載 Yuki 只改自己的 context_id。三次同操作重送均取回舊回執。9 次模型合計 41085／7486／2768 tokens。修正模型猜測 yumi_01 顯示名，改附真實署名。
- session-1797148000919397900 原 --work --voice 檢索各有 10 份摘要，彙整 invalid_work_json，工作保留六步。依 [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) 採 Responses 嚴格結構，其他 provider 仍驗讀。另起 Host session-1797148072152709000 以 --resume-work 原目錄接手，同工作前六步逐欄相同，未重查。彙整正確署名。以 V3 核全文觸發兩次補正，Kuro 14 段 200.908 s、Yuki 1 段 41.474 s，全數 completed，3 calls 共 12081／1610／1238 tokens。
- 改用畫面明列的口頭摘要核對 Speech V3，保留書面全文。session-1797148389287048600 共同研究 arXiv 2／OpenAlex 10 筆，作者及摘要全在，彙整引用兩方 6 筆，Kuro 1 段 32.986 s、Yuki 2 段 52.199 s，全數 completed、無缺段、無補正。合計 99.83 s，29317／7515／3028 tokens。不同文本與長度不能解讀為固定加速。
- --live --window --desk session-1797148469741519600，簽章 ab48a443，經 Qt 指派兩人研究跨日記憶，關閉研究室後未讀提示、重開、兩份個別正文與一份彙整、展開摘要實際 HTTPS 來源、交接單人、查看角色版本、760×540 表單均通過。隔離 owner 尚有一筆 owner_failed_or_offline，正在定位。上述均為既有 gpt-6-luna 與真實公共 API 配暫存資料，仍待正式採用。

## 16:15　角色邊界、實際本機模型和採用前驗收

- 研究室離線提示定位為隔離 fixture 缺少 schedule handler，已補。Qt 舊 Port 動態編譯測試漏套件資訊，已補。快速切換仍可能看到 stale_completion／stale_context 回執，表示拒用前一角色的背景結果。狀態查詢改按 adapter 和 revision 合併，轉交攝影／錄音、服裝、表情一律附原角色。修正 peer 麥克風誤用沒有連線的子 socket。WS 拒絕 multiplex 對話或中斷缺失、過期或他人身份，角色重載保留目前的對話。每階段資料與角色筆記皆不能更改系統指令。
- 新發現「請不要記憶」指示漏判，且單存 suppressed_spans 的回合本來也會顯示「角色記憶已更新」。本地形成、中央授權標記與重放現沿用完整輸入的略過檢查。session-1797148940414406800 再跑 Qt，兩人各 0 entries、1 suppressed_span，兩筆「本輪未加入長期記憶」事件，聊天仍保留，實際推理等待重疊 2.266 秒。
- 工作增加排程水位、重啟不重播聲音、讀回中斷與原 receipt、取消與延遲完成互斥、成長與發布原子提交。只取消事後重播保留原成果與排程。成長版次過期保留事件，不覆寫另一工作已更新的內容。
- --live --third --collaborate，session-1797149147839613700，沿用本機 Ollama 已安裝 qwen2.5:7b，在暫存 YAML 加入無視窗無語音、use_mcpp=false 的 Mira，未更動正式角色。/api/tags 及 /api/ps 驗實際本機模型，qwen 初次呼叫第 50.344 s 出字，總長 52.25 s。與兩個 gpt-6-luna 呼叫三者重疊 0.984 s，3/3 再讀 History、聲明名稱、識別詞、請求歸屬相符。之後三人各自發表書面摘要評估方法，Kuro 彙整，全程 7.459 s。Mira 暖機工作 0.704 s，首字 0.125 s，雲端合計 28047／11762／1569 tokens。本機上下文報 4096，不外推更長輸入的正確性。
- --live --window --third session-1797149226152033500，視窗實際第三人署名仍 KURO，模型選單空白。修正後 session-1797149516090637900 新增三人逐一核對 DOM 署名與有效模型斷言，含 760×540，均過。簽章 fdb752a1，之後移除 patch 內空白 context 行的單空格，git apply 還原 TypeScript 逐字一致，簽章 18cfc392，asset manifest 同 46f6856c。
- K09 performance.json 按模型及 cdi3 參數核對。Kuro 可用 11 項表情與 2 項服裝，Yuki 8 項表情且無帽 T。--live --voice session-1797149575905174200，Pet pet-CPx0H71C.js，暫存兩個 Electron 視窗，藏 Yuki 留 Kuro 與恢復通過，錯套帽 T 和哭泣皆拒絕。實際 Param10 0.906、Param7 0.548、Paramsmileshy 0.418，兩邊還原後雙人對話重疊 1.125 s，2/2 completed、6/6 playing 與 ended，636 次取樣，兩人開口 >0.1 各 87／74 次，318 對相鄰樣本雙開 0。Yuki 有 joy，Kuro neutral。未作人耳品質評分。
- 隔離 [regression.py](regression.py) 的 current2 132 項通過，包含 [身份、音訊、loopback](../../../tests/test_desktop_agents.py)、[工作中斷與回復](../../../tests/test_agent_workspace.py)。Node Pet 56 項、Qt 34 項、TypeScript 與 production build 過。另一次手動選到不存在的 test_qt_web_adapter 已改現有測試名稱。W7BundleTests 兩個歷史門檻含版本漂移、隔離工作目錄無法查 git，未沿用為新版本驗收。git diff --check 無輸出。

## 16:25　首次雙角色正式採用與縮放異常

- 使用者已授權直接受管重啟測試。16:15:45–16:16:35 完成 Launcher restart，operation 465cea25d39f48dc801730df10902cc1，boot 858454e6 → 99838173，revision ff80965bafa57887，耗時 50.17 s。中途一次 unverified_profile，重讀同一回執已 ready、verified，5 項 checks 通過。Qt 62964、Conversation 3608、Electron 40544，Launcher 管理的 Core 換為 56596，Voice 47592、Memory 49848 保留運行。Qt pin 18cfc392，Pet pet-CPx0H71C.js。
- 正式 owner 狀態有 Kuro、Yuki 各一 qt-primary 和一 pet-presentation。模型 gpt-6-luna，聲音 kuro／yuki，原設定工具 use_mcpp 分別開／關。兩個實際透明視窗同時可見，兩個模型與嘴型參數可讀，分別取得角色畫布驗圖。桌面工具列舉未呈現 Qt ToolWindow 或 Pet，故一般桌面 UI 點擊仍待觀察。
- 正式 Yuki 頂部遭裁切。Kuro 沿用舊半身特寫倍率 1.6294504，Yuki owner 倍率 1，兩位的 renderer 卻同為 1.6294504。追到 file:// 視窗共用 localStorage，且值為 1 時沿用舊快取。移除跨角色快取，位置與倍率單由各自模型檔負責，開發同屏並排與復原操作。正式狀態不手改，待再驗與採用。

## 16:35　正式同屏、試聽及工作狀態

- 以模型穩定姿勢在螢幕的投影計算並排，動態姿勢仍只決定畫布。多螢幕支援負座標，已保存的角色不會自動移動。Qt 設定和 Pet 選單提供並排與還原，沿用既有每個模型的檔案。首輪 session-1797150462198167600 重複並排後無法復原，追到投影取整後高度差 0.93 DIP。沿既有位置修復的 2 DIP 容忍處理。再測 session-1797150511050414500，Kuro 0.85、Yuki 退回 1 再靠近為 0.79129，兩人腳底在 y=930，間距 24 DIP。外觀、隱藏及重新顯示通過。
- Qt 只對純本地外觀與排版省去重複確認，麥克風、螢幕及相機保留既有權限。無視窗角色不顯示這些控制。試聽由角色 UID 核對 YAML stem、有效 voice 和當前 presentation，不從主角色猜測。Launcher status 增加 desktop 的 Qt 握手、工作、未讀、顯示、有效模型與已簽署界面版本，保留單一 owner 與原 16 KiB 管道，超長回覆改只帶總數。171 項 Python、62 項 Node Pet、34 項 Qt 前端、兩套 TS 檢查及 build 通過。前端曾在更新 pin 前失敗一項，簽署驗證後已再跑。
- 16:32:24–16:33:11 受管重啟 47.09 s，operation 0bf60ca1ca4e446abf8b807e2988ba9e，boot e9adbb4b、revision 9a5a75699fea1811，Qt 60272、Conversation 60524、Pet 21844、Core 16988。Qt bundle b88bb423、pet-DTCS8Lb1.js，CLI verified、restartRequired=false，兩角色 active 分別 true／false、2/2 ready、2/2 petState ready。
- 正式 Kuro 沿用帽 T、倍率 1.62945 和原先半身畫面。Yuki 倍率實值首先驗為 1，未移動過的初始位置透過她自己的控制回執並排至第二螢幕，能一鍵還原。Yuki 全身 x=3592–3835、y=876–1416，Kuro 上半身可見部分約 x=4060–4662、y=915–1440，角色原生畫布、視窗可見狀態和螢幕範圍分開核對。藏 Yuki 時 Kuro 仍可見，還原成功。另由同版本 Qt controller 方法送既有兩個 sample 到正式 Pet，2/2 starting→playing→ended，各觀察 48／42 次 playing，另一角色播放 0 次。試聽沒改音量，不算現場合成。
- Qt Tool 模式在桌面兩種列舉都沒有出現。保留預設和 Pet 樣式，新增單次啟動 KURO_QT_TASKBAR=1 讓 Qt 進工作列供驗收，沒有新增遠端執行入口或改權限。離屏測兩種視窗旗標和相同生命週期。

## 16:43　正式 Qt 視窗、角色對話、共同研究和 Speech V3

- 受管 16:35:52–16:36:39，operation 9ac4ca7d1fc642ea9185b9301a201db2，boot 48c7b72e、revision e578d50cdef20f7e，Qt 64056、Conversation 64104、Pet 54360、Core 22204。這次只為驗收在程序環境啟用工作列，原 Qt owner、原簽署 bundle b88bb423、正式專案和雙角色。實際找到 Kuro Work Companion 原生主面板，後續驗收使用桌面輸入與可見畫面。Yuki 位置 3711.685／1416、倍率 0.508055 與還原記錄跨重啟保存，Kuro 不變。兩種 Qt 視窗旗標等 23 個隔離測試通過。
- 在正式視窗為兩人各開一段新對話，各自保留不同草稿。從研究室指派 Yuki 主責兩人一次性公開研究，關閉研究室，於工作進行中先送出 Yuki 訊息、再切到 Kuro 送出之前的草稿。兩回合只要求本人署名、雪花／極光和略過記憶，未用私人自述，未開人格變更或持續排程。實際面板顯示兩人思考、各自正確的關鍵詞及署名。正式 History 各有一組人類 received／AI complete，同組 turn 一致，分別 be53c21、965332a，兩份事件均 memory_skipped。Yuki 面板可見略過事件；Kuro 在背景完成，切回瞬間尚未見，確認是否延後刷新。
- 正式日誌 Yuki f79c91a8fa、Kuro ccaf1ec93d，2/2 qt_speech_result completed、無缺段，2/2 Display SHA256 與各自 AI History 相同。V3 ja-JP dual_lane，Yuki 2 段 Kuro 1 段，3/3 playing→ended。兩回合合計輸入 20,374、輸出 119、cache 0。LLM 各 3.14／1.656 s，Kuro LLM 完後等到口語就緒 11.313 s。由 [observe_owner.py](observe_owner.py) 觀察正式 23456 與 23567（owner-64104-1797151036110540800），兩回合忙碌重疊約 13 秒，發聲輪流，Yuki、Kuro 嘴型 >0.1 各 42／30 次，同一組取樣兩人同開 0，沒有 confUid 錯配。兩個聊天模型本輪開始時間相隔約 5 秒，這批顯示執行重疊，不當作聊天模型同時推理的證據。
- 研究 c327571e4a「多角色長期記憶如何驗證來源歸屬、跨日推理與更正」，實際 61.788 s，共 5 個模型呼叫，22,034／5,131 tokens、cache 0。Kuro 第 3.437–7.716 s 查詢，7.738–14.872 s 寫作。Yuki 第 3.211–44.035 s 查詢，44.038–53.214 s 寫作，53.217–61.786 s 彙整。Yuki 的聊天開始時 Kuro 仍在查詢，Yuki 完成回合時仍有研究在跑。原 owner 工作簿 7/7 步完成，18 events，閒置後 unread=0。兩人 OpenAlex HTTP 429，Yuki arXiv 原長串 AND 0 結果，最後均由 Crossref 取回 10 筆帶摘要記錄。正式面板點擊 [S1.3] 展開可見原始題名、三位作者、日期、摘要、DOI，另展開 Kuro 的 10 筆。
- 後續修正方向：部分文獻偏離問題；綜合結論實際提到雙方，但五個直接引用都是 S1。作者不應被迫將無關來源寫成證據。修正查詢與交叉審視、來源限流及長文閱讀（目前可見裸 **）。延遲工作尚未真正執行就記 accepted。尚待重啟讀回後交接。驗收不包含硬體揚聲器或真人聽感。

## 16:47–16:58　雙角色在真正有 grant 時的上下文和語音

- 正式桌面控制組每人四輪，共 8/8 Display hash 對上各自的 AI History。第一輪略過記憶的事件稍後讀回兩人均有。第二輪詢問剛才的字詞，兩人均無法引用。查得原本的略過會在本機 suppressed_spans 記下本輪，後續短期與長期都排除，保留這項語意並改進提示。第二輪兩位聊天模型實際推理區間重疊約 156 ms。Kuro 經修復有聲，Yuki repair 後仍靜音。追查指定兩個 request，中文「兩個字」與日文「2文字」形成 unbacked_number。第三輪改普通創作，分別以不同詞開頭出題，第四輪兩人接受無提示的相同追問，0/2 接續成功，一人誤用其他舊內容。這四回合語音 4/4 completed，合計 7/8，兩組抽樣 234+409 次無角色錯配，沒有兩人同時開口。
- 來源正確，第三、四輪 4/4 收據都是 no_new_record。central_grant 表示交由中央判定，每輪送達後即使是空收據，舊版 BasicMemoryAgent 仍完全跳過，會話重選時也丟棄。修正後由原對話在每次建構上下文時核對角色、專案、來源及操作與 revision。空收據的一般內容繼續供短期接續；原收據遭重判、形成事實、排除、格式不明時封閉，不回填長期記憶或跨會話全文索引。明確問「上一則」時不檢索其他聊天。事件採與 History 一致的時區和微秒。
- Speech V3 補上字數的中日對應，附帶字數單位，不可借作裸數、價格、時間或百分比。隔離 [regression.py](regression.py) 的 ctx1 209 tests、words 49 tests 通過，涵蓋重選、重判、錯誤收據、跨專案、練習及自然日語／不當單位重播。
- [live_sessions.py](live_sessions.py) --live --memory 在隔離的 Qt 連線、現有 Runtime、兩個真實 gpt-6-luna 實例，以及現行 Memory Core 的 FastAPI、SQLAlchemy test fixture 與暫存 DB 跑通。角色 Host 測試 credential 僅 history:read 和 experience:append，排除來源由該測試 owner 進行。session-1797152279227766500 的 11 回合、11 筆原操作重查一致，角色發出排除請求正確 403，owner 排除後讀回空。兩人標題即時與切換回原會話 4/4，Kuro 自述事件落在昨天，Yuki 正確說出 v1 名稱與最早接收者、更正後同一記錄 v2 和兩個來源、排除後查無。這一批關閉 TTS。回答正確仍需查實際 provider 輸入是否夾帶先前的中央答案。未以這組測試生成正式個人紀錄。

## 17:02　更正及撤回後的模型輸入

- 第二次實驗 session-1797152320069930400 回答仍然正確，但在真正的聊天 Provider 入參檢查受控詞是否出現，v2 回答同時收到對話中的 v1，撤回後還收到對話中的 v1 和 v2，雖然當下有效的中央脈絡已空。查到 Yuki 的問題是空收據，但回答引用了中央查詢，不能把它當純工作內容。
- BasicMemoryAgent 將這類完整回合從後續直接對話排除，History AI 留下 experience_refs 參照供歸屬，普通全文索引、episode 及本地形成亦略過該回答。直接追問時由角色／專案現行授權重取參照的有效版本，僅將相符紀錄放入上下文。跟隨原紀錄或更正均不信任舊文。中央取用失敗呈現缺口，原文仍可由 History 在原對話檢視。
- ctx2 261 項隔離測試通過。session-1797152502481541800 完整 13 回合，13 筆原操作收據相符，2 人在新對話及重選後接續、作者追問、跨角色初次回顧、精確更正、Yuki 重新開啟會話追問、再次回顧及 owner 撤回全部通過。13/13 供應商送出時未夾帶舊答案，受控的兩個測試詞僅在中央有效查詢各出現 2 次，撤回後兩者皆無。8.75 秒、126,082 input、493 output，測試包含實際 persona 與桌面設定但無麥克風和 TTS。沒有直接讀寫正式 Memory Core DB，也沒有回填舊紀錄。

## 17:10　文獻檢索、交接與 Qt 續接

- 正式較早的查詢把 9 至 10 個關鍵詞全部 AND，且第二位工作等了 38.175 秒後才再次收到 429。採 [arXiv 的片語、括號和布林語法](https://info.arxiv.org/help/api/user-manual.html) 比較主題片語配 OR、精簡 AND 和標題組合，四次直接查詢各 10 筆，0.49–0.83 s，間隔逾 3 秒且單連線。以規劃者產出通用英文片語、英文切入點和合適領域，在 Host 驗證和組裝固定端點的參數。arXiv 空結果時放寬為主題詞。保留使用者點選的單一來源。依 [OpenAlex 認證與流量規格](https://help.openalex.org/api/authentication/) 分開 Retry-After 和 daily_budget 時的重設，記錄 HTTP 與未發出的冷卻情形。自動模式可使用其餘可用來源，不能繞過對該來源的拒絕。
- 以相同題目重跑 session-1797152719849285000，18.002 秒，兩人都從 arXiv 取得 10 份摘要，去重 13 份。彙整的 7 個引用 4 份來自 Kuro、3 份來自 Yuki，保留 [MemoryDocDataSet](https://arxiv.org/abs/2606.04442v1)、[LSREP](https://arxiv.org/abs/2609.16730v1) 和 [TWIST](https://arxiv.org/abs/2609.28575v1) 等摘要的限制。屬兩次實測比較，來源、服務負載和模型回合不同。Kuro 接續方法討論 4.274 秒，同時 Yuki 自選題查詢和寫作 8.452 秒。暫停時已派未接，首次成功 claim 才寫 accepted，恢復和重試不重複。handoff 的上一份書目另以 [P.S1.1] 等標記，避免混入本輪新來源。署名成果和來源足以交接，不共享對話、內部筆記和設定。
- 上次 Qt 切回進行中的回合曾捕捉到短暫重複。新增從 Conversation 發出的 turn_id 經原 Qt adapter 到簽署介面與 Qt speech 終態，優先以回合合併。舊資料仍可用原演算法。測相同提問、同時有事件、歷史先到、串流增補。新簽署版本 78b120cf，5 項資產核對，前端 TypeScript 與 35 項 Node 測試通過。ctx3 265 項 Python 通過。
- session-1797152938946122700 由隔離 Qt 主視窗跑完雙人研究 15.043 秒、Yuki 接續 6.410 秒。關閉後結果通知、先看彙整、從引文到原始書目再返回焦點、成長版本和小視窗通過，實看了 1160×774 與 760×540 截圖。筆記只用文字和固定段落／粗體／清單節點，不解析外部 HTML。

## 17:17　新版受管採用、實際同時追問與上輪研究交接

- 17:10:27–17:11:14，受管 operation d8cb57ed4a37462685f0447e480db371，46.43 秒。boot 2c011a3c，revision a17b56de550c625d，Qt 39548、Conversation 13428、Pet 50448、Core 46000。CLI verified、restartRequired=false，bundle 78b120cf，兩人 ready、可見、有各自的 presentation。驗收工作列開關仍為單次環境啟用。原生面板最初在今天頁，兩人重啟後都未自動續開，從對話紀錄重新選回同一組驗收會話。
- 面板草稿獨立。17:12:58 同題不含答案，兩人切換中都顯示思考中，Kuro 晨星／Yuki 秋雨皆正確（舊版 0/2，本版原會話重開 2/2），畫面各一次。Host 模型時間軸 81478.625–81480.328、81479.687–81480.421，實際推理交集約 0.641 秒。Yuki 6ca4d9ea9e 缺首輪口語後修復、Kuro 42f9f8ddc9 首輪有。17:15 再讓 Yuki 念回舊版失聲的中文原句及 Kuro 另一組字數，97d45230d3、d066e2d58a 均由 V3 補回。4/4 Qt completed，4/4 actor、turn_id、History、Display 雜湊一致。共 1,220 個 owner-13428-1797153077535613700 取樣，嘴型 >0.1 各 38、30 次，同時開 0，身份不符 0。按鈕可見且能以滑鼠使用，但個別切頁後 Windows AX 未列出角色列，待改善。
- 17:13:55 面板開啟前一 boot 由 Yuki 主責的 c327571e4a，指派 Kuro 接手一次性討論。新任務 9325a47a92，禁止額外資料來源的討論模式，未開成長／朗讀／週期。Kuro 0.001–3.773 秒、Yuki 0.002–3.433 秒分別寫作，Kuro 3.774–6.807 秒彙整。6.809 秒完成，25,845 input、1,931 output、3,643 cached。實際看見兩人個別完成、Kuro 共同結論、三份上輪書目引文。從 [P.S1.10] 開啟上輪 Yuki 的書目及 DOI，再用「回到引用處」返回新一輪。原任務 7 步沒有重新執行。

## 17:27　F10 雙向真人格中斷驗收與引擎交接

- 受控目錄與測試會話，實際 Qt transport、WS、模型、雙 Electron、中央 Voice、播放回執。session-1797153419515097200 第一輪 Yuki 第 1 段 playing 20.343 秒，20.375 秒已中斷。Kuro 卻只播放第 2、3 段，Pet 對收到的片段報完成，Qt 正確地未報全段完成。初輪未記中央拒絕原因。補記內容以外的 timing，session-1797153683853574600 Kuro 15.125 秒中斷，Yuki 發現 busy 15.14／17.14，前一筆實際到 18.656 才結束。該輪在第 3 次健康檢查才趕上。
- HTTP 工作在背景執行緒。原本 cancel 會解除共享語音鎖，中央仍在執行，跨角色吃掉忙碌重查機會。改由該輪 TTS manager 在所有已接受的合成結束後交還鎖，已停的音檔只清理，不送往桌寵。等待的只有語音，文字、下一輪與 UI 不需跟著等。對話與工作朗讀共用，沿用對確認忙碌才允許重試與逾時不重送的語意。122 項針對性測試通過，含實際背景執行緒阻塞和檔案清理競爭。
- session-1797153780599854500 Kuro 14.328 秒 playing，14.407 停，19.157 秒舊請求結束，這 4.75 秒已超過原先忙碌重查涵蓋的時間。Yuki 19.157 才送出、三段全部完成、48.719 秒 completed。Kuro 新 request 到 57.047 也完成。反向 session-1797153869722269300 Yuki 20.688 起播、20.735 停，Kuro 全段完成，Yuki 下一輪完成。兩輪 0 busy、0 缺段、0 逾期播放。此時正式 boot 2c011a3c 尚未採用。

- 17:28 補上 request 綁定、舊停止訊號隔離。正式 Qt 路徑的停止保存為 conversation_interrupted 事件並連回 turn_id／speech_request_id，忽略用戶端聲稱的助手文字，老 system 標記與中斷的 AI 不再當答話載入。沿用既有串流中斷不提交半句答話的語意。session-1797154042730916900 真實模型送到 7 字就停止，立刻換題，兩筆 human、僅新一筆 ai complete，事件對回舊輪，Yuki 0 串接。voice5 326 項測試通過。

## 17:38　E01／F02 正式 History writer 演進（新 Source，正式待載）

- 保留同一 JSON 陣列及既有查詢／備份 owner。第一次對舊檔追加、標頭擴容與一般結構異動沿原子替換。後續追加在同一把 transcript 鎖內，先持久化 .append-pending 的校驗資料，僅改動新訊息、結尾與可增長的 metadata 空白區。中斷重啟以文件身分、原訊息序列 SHA-256、頭尾及 intent 摘要驗證，依同一筆提交完成。異常原檔不覆蓋，形成控制與 .index-pending 沿用舊 owner。沒有批次轉換正式資料。備份、索引、Qt、記憶形成與管理讀取同步接上。每個角色僅保留當前會話的 ID、必要摘要與既有顯示/索引範圍，不限制歷史長度。
- history_bench.py --all，hist2，各從零連寫 100、1000、10000 則，總時 1.187、11.949、114.113 秒。各末百 p95 13.081、12.956、15.076 ms，舊版 11.87、27.65、129.28 ms。熱時間軸 p95 各 0.675、1.011、1.268 ms，強制冷讀 0.590、4.258、23.758 ms，排序、內容、次數相同。1 萬末百程式寫入正文 230050、復原意圖 216151 bytes（不含檔案系統、索引與 metadata IO 費用），舊版每輪完整替換共約 299 MB。100 則不保證加速。hist100k 另播種 99900 則再追加 100 則，末百 p95 17.26 ms，時間軸熱 0.773、冷 278.722 ms；這個樣本沒有從零寫 10 萬次。
- history_stress.py 中子程序於已發佈意圖、半個多位元組字元、部分標頭、已 fsync 未清意圖四個位置 os._exit；逐次復原、原 ID 重試與 JSON 讀回無漏重。4 個 writer，其中 3 個寫同一對話、1 個獨立角色，總共 160 筆。stress1 最大等待 2043 ms，3.177 秒 10 次一致讀。比對 [Python msvcrt 鎖定](https://docs.python.org/3/library/msvcrt.html#msvcrt.LK_LOCK) 的秒級重試，沿現有 pywin32 於 wait=True 等候同一個位元組的 [LockFileEx](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfileex) 釋放通知，非阻塞路徑不變。stress2 最大 63.61 ms，1.902 秒 95 次一致讀。同一檔案排隊時寫入 p95 54.8–59.11 ms，獨立角色 23.20 ms。hreg2 新舊共 80 項通過。

## 17:51　長歷史的真正 Qt 路徑及 12/12 修復讀回

- live_sessions --long-history，Qt WS 原本選取一萬／十萬則分別 1.041／9.445 秒，回覆 2656868／26281841 bytes，迴圈最大停頓 0.171／1.534 秒。讀取多次且實際只顯示 120 筆。相同 timestamp 的問題與答案還會被按角色重排。新版讓 Qt 明訂 timeline 投影，於背景從同一來源組裝完整角色上下文，採用前重查 actor、context、history 和 idle，傳輸只帶當頁。保留舊 client，時間相同時以原訊息順序為準。session-1797154927984093600／1797154936797447000 為 0.068／0.407 秒、32019 bytes、最大間隔 0.019／0.098 秒。這些為場景實測單次值，非保證。
- 加入「查閱對話」，可查選中角色的完整對話與事件、最早/較早/較新/最新、搜尋、前後文及返回，按檔案版本拒絕混合不同頁。100000 則 session-1797155184943441100 翻到頁索引 833，定位第 4 則，再寫後舊查詢被要求更新。Qt 曾在切換時空白 420 ms，縮短角色切換等待，角色列改為隨頁建立新 controls。簽署 15e5dc92，session-1797155283405519500 真實視窗跑完 10001 則、切換到空白 Yuki、回到 Kuro 仍顯示末筆與原草稿，760×540 已看圖。實際 Windows AX 待再驗。histreg3 376 項通過。
- foundation_rehearsal.py --rehearse 僅在目前已授權本機，原始 SQLite 以 mode=ro、query_only、同一快照比對 integrity_check、foreign_key_check、逐條 dump 摘要，透過 backup 另外還原至全新暫存 DB 後重開 owner。Core schema 5，11 個必要定義完全吻合，generation 728，visible 361，Google operations 0，通知 audit 7 無 cancelled；隔離副本首次與同時刻再掃 100 次皆未增加。工作庫從 WAL 一致備份還原 2 jobs、10 steps、28 events、4 commands、19 evidence，無自動啟動。主機原件保留，暫存目錄已由 rehearsal 結束時移除。
- Memory v2 原 owner rebuild_copy 在新目錄重建，247 個 canonical 檔案逐 byte 對回，216 份 History、20 事件檔、孤立事件 0、2 個角色記憶均通過 version／namespace、9 筆 no_new_record，選中來源缺收據 0、待辦 0。驗證腳本首版誤以有連字號的收據檔名推算 operation，改為取原 History 的 turn_id 後 9/9 source_event 與 operation 一致。初版 tick 參數亦改為正式 ISO 字串。無重新派送、補登、修改原件。兩份專案 schema/revision 各 1，正式 policy 37 項可讀，.settings.lock 未殘留。未測正式 Mail 權杖刷新、實體斷電或替換正式 DB。

### 17:56　E01、E02　跨檔中斷驗證與記憶回歸

- 增加同一角色下更名、刪除的成對 journal，主檔為提交點，先以實體身分和摘要保護原檔與事件，重開時依提交前後還原或完成配對。晚到的桌面回覆不會重建已刪紀錄。事件檔寫入以暫存、同步及 replace 公布，能保留多行與 Unicode 分隔字元。正式唯讀複製預檢也涵蓋未結束的成對操作。
- history_stress.py 第四輪共 8 個進程中斷點（含更名、刪除提交前後）、4 writer 共 160 筆，80 次一致讀。1.708 秒，單筆最大 54.73 ms。hlife2 共 378 項回歸通過（37.124 秒）。
- 最新合成 Memory Core owner＋雲端模型回歸 session-1797155781185310500，13 回合，126066／461 input／output tokens。Kuro 12/12 經歷 v1→Yuki 讀回→更正為 v2 含兩份來源→桌面無刪除權被拒→原 owner 撤回後排除。未更動正式中央記憶，仍不能代替自然輸入的正式形成。

## 18:24　E04 觀測與真實工具、E08 啟動成本

- hist3 最終有 message_id，100／1000／10000 則最後百筆 p95 為 8.308／11.504／7.563 ms，一萬則整輪 81.238 秒，最後百次 transcript 寫 234850 B、意圖 233951 B，未把歷次檔案大小總和當實體 IO。
- 正式 Core OMI 預設關閉、未存偏好，本輪維持原值。沿 Core 整合 tick 與 v5 observations 的既有唯一鍵和交易，預扣單次嘗試，再寫回執。台北時區按 Core 設定，跨日保留間隔，不重試同一缺回執操作。另開本次讀取執行緒避免阻塞 Hub，關閉由 Core 取消。GET 不派送。Launcher Core service 注入 K01 既有 MCP client，核對 loopback 和 peer、ToolPolicy、schema 和即時 guard。OMI_search 端的 read_market_overview 亦支援明示刷新，所以不可把通用 annotation 當純讀保證。原 server.py 固定 data_only、allow_llm=false、allow_write=false，allow_external_fetch 僅 literal refresh_if_missing=true 才開。Kuro 固定 false、cache_only、refresh_policy off，回讀 omi.decision.v4 的身分、目標、reconciliation、coverage、時間與可用性。長期只保留操作、證據摘要及來源限制，漲跌家數僅存當次投影，REFERENCE 不製造待辦。
- 真實 Kuro MCP discovery 得 OMI 80 tools。單查市場廣度 14.641 秒、快取回應 partial。live_omi.py --live 啟動隔離的正式服務入口、由 QtLauncherController 改臨時設定、實查、GET、主機重開、停用。16.89 秒、63 次 Today 最慢 31 ms，2026-12-11 13:30 台北，partial、stale、不可決策。重開同一 operationId／executionId／responseSha256，已用 1 次，重讀 32 ms，不重送。--cancel 實際查詢中途停 0.578 秒，重開 cancelled、用量仍為 1。非正式設定。Core 既有 155 項、觀測新增 8 項、來源 JS 7 項、Qt 35 項通過，簽署 335e74e7，尚待正式受管載入。
- live_sessions.py --live --tools，Kuro 保留既有政策並限本次測試來源，Yuki 按角色設定 use_mcpp=false。market1 的 omi_ask 限資料新鮮度 15.203–16.563 秒，Yuki 獨立模型 15.250–16.141，說完 16.172，兩份 request 和 History。owner 整體 ready 不等於個股有時間戳，角色保留未提供時間的限制。study1 英文 resilient 索引 2 筆、原條目明細、日文診斷目錄助詞查無項目。最初兩輪都因目錄名稱猜錯而在成功結尾另附過期的「未送出工具操作」。探索錯誤保留 timeline，與真實執行失敗分開。後續 market4 遇 OMI 回應 503 重啟前置檢查，正確報未取得，Yuki 不受影響。這輪列為 provider failure。
- 調整服務名稱提示、未命中的詞彙搜尋、分服務載入與複數工具同批載入。market2b→market3 探索 3→1，總輸入 121072→71982，study2→study3 曾 111832→136726、study4 143851，改後 study5 一次載入三工具，5 次模型呼叫合計 63342 input、36041 cached、495 output，兩角色皆完成。回合隨模型而異。Windows 同時啟動實驗產生相同 time_ns，已在隔離測試目錄加入 PID。5 個真實 MCP 來源 213 工具，350 份 schema 共 245 個 digest。原探索 1.312／1.250 秒，整理 3.688／3.734 秒。並行獨立連線，內容指紋重用 metaschema 驗證，無活躍快照時 weak reference 釋放，逐次驗證參數與 schema 變更。後測探索 0.906／0.906，整理 3.250／0.516 秒。未用背景快取代替來源探索。K01/M0 過時 fixture 使用舊參數與缺角色名稱已對齊，tm2 含 --native-review 隔離核准、stdio clock 125 項通過，服務分開 load 變更之後須再測。
- 下一步為 Workspace／Schedule 的未知操作跨連線及跨主機對帳。保留 owner 是唯一真實執行方。

## 18:25–18:37　E03 工具回執跨重開與 E02 回放起點

- 既有 Workspace Journal.commands 加入 mcp:open: 與 mcp:closed: 命名空間。僅支援 owner 操作 ID 的非唯讀 MCP 呼叫，最終權限和契約 guard 通過後、送出前持久記錄角色／turn、原 ID、權限版本與 history、target、參數摘要。更換 ID 無法跳過未知操作，同 ID 換參數拒絕。跨角色只知有待處理操作，不得取得原 ID。沒有 owner 回執的工具不提供恢復保證。Calendar 本地與 Google 仍依既有 key、digest 和 owner 的冪等契約。只在本角色有對應 reader 且使用者要求查核時，向模型提供必要的原操作識別。沒有繼承寫權。
- live_receipt.py --live 使用已安裝真實 Node project_reading，臨時根 demo/notes 只授測試 create_text_file。兩次獨立演練均在真實寫入成功、Host 收回執前 os._exit(85)。重開後 Yuki 重送被擋、Kuro 換 ID 仍未知、查錯 ID 不清除、查原操作證明 replayed 及 changed。第二次重開未重送，同 ID 改內容仍拒絕。每次 1 寫 2 次原 owner 查核，Journal 無路徑和內容。test_calendar_tools 等 29 項隔離通過，整合回歸另計。
- live_sessions.py --live --tools --recover-tool 第一次隔離目錄被 owner 拒絕 PATH_DENIED、applied=false，保留原決定。獨立建立系統暫存測試根並使用不同測試操作，session-179715792253513980000058208 經 Qt WS 與 gpt-6-luna，無 ID 的自然語句查詢只讀 get_write_operation 一次，5.594–6.469 秒，原 UUID、replayed=true、changed=true，累計 1 次寫入、pending 0、closed 1。Yuki 獨立 5.672–6.531，終點 6.563／Kuro 7.938 秒，總輸入 45941。確認有文字回覆，該數據不評答案措辭。
- memory_bench.py 沿用 11/25 評測程式、固定版本公共 LoCoMo、原 SHA256、每題 4 片段與估計 520 token，資料及逐題結果留忽略路徑。先取得本輪原始碼的 lexical、hybrid 基準，前 3 個獨立 conversation 作開發，其餘 7 個作留出。公開英文對話與真實繁日文 consumer 分開驗證。

## 18:38–18:50　E02／E03 多語、批次與 History 的角色界線

- tm4 146 項含隔離原生確認均過。正式 Qt 39548／Conversation 13428 只核對設定是否存在，兩程序均未指定 KURO_MEMORY_ENCODER_DIR，具個人經歷設定。以載入中的舊版視為 lexical。LoCoMo [公開資料](https://github.com/snap-research/locomo/tree/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376) 與 PublicFinal 相同，1,986 題排除 9 題無可驗證來源，1,977 題 lexical 51.926／10.727、多跳 281 題 18.768／10.080、p95 16.48ms，hybrid 53.161／10.703、多跳 19.649／10.151、p95 30.64ms（先召回後精確，百分比）。混合重現 11/25 分數。兩臂時間有重疊，僅當負載實測。memory_assets.py 核現有多語 embedding 和新增可選本機 [mMARCO CrossEncoder](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/tree/1427fd652930e4ba29e8149678df786c240d8825)，只取固定 tokenizer 與 ONNX，核對 SHA256；不載遠端程式、無雲端請求，均在忽略路徑。candidate_replay.py 只用前三個對話 494 可評題。32 候選純重排，51.842→54.801、多跳 73 題 16.575→30.434、精確 9.891→12.190、p95 404ms。尚未選定正式方案。
- formation_cost.py 隔離 0／1000 筆，每輪 1、4、12 筆候選，各 7 輪。同回合以命名空間共用 snapshot，依序套用後一次 compare-and-swap 和索引刷新。1000+12 每輪 p50 1042.28→178.61ms；讀取含投影 168→14，正式 store save 84→7，序列化大小總和 101764656→8530809 B，皆有 1084 個唯一 ID。1000+4 p50 368.70→115.94ms，1000+1 88.41→86.94ms。角色與共享兩次寫入間併發修改會使後者拒絕，原角色檔逐位元不變，續作保留並存更新。
- 修正來源界線。中央引用回覆可能沒有 capture grant，原 continuation 只查 source_span 首尾，改在擷取前篩掉任一 owner-only 訊息與異專案配對。首句屬中央或特定專案時不投影自動標題。episode-v3 讓原 sidecar 下次按來源重建。正式 mcp_servers 的 kuro-filesystem 只開放 search_past_conversations。先前有 conf_uid 參數但缺角色核對。現在 executor、通訊 client、stdio reader 一致綁定，project 和 current history 從本輪傳入，無角色仍允許 discovery 但不准讀 History。test_turn_recall 同時真實啟兩個 stdio，分居兩角色兩專案，同關鍵字只回當事角色與專案相符的舊對話。確認別人的 ID 被拒絕、工具回合後解除。尚無證據曾實際跨角洩漏。整合 mb2 舊純 discovery fixture 無角色引發 5 錯，修正空角色預設後 mb4 113 項通過。正式重啟待後。

## 18:51–19:06　E02 真實模型、MCP 與跨頁時間線

- recall_quality.py 沿用 11/25 長期 8 題，增加繁中、日文、跨頁引用與缺證題。第一輪錯在 import 之後設定旗標，只跑 16 題，保留但不計入；已改為 20 題斷言。相同 Ollama qwen2.5:7b、seed 49、temperature 0、合成問答。primary2 無向量證據齊全 8/12，答題逐字 15/20，input/output 3355/61；multi2 多語 12/12、19/20，4042/67；rank1 激進重排 18/20，誤把助手猜測的票價當成實付。保留缺點，修改初選、對照編號保留前件與後件、區分問題／計畫與已完成事件。rank3 12/12、19/20，未取得答案的 8 題全正確。唯一字串不符為 58 euros 對 58。21 片段、3928/67，暖查詢 p95（20 題第 19 筆）25.65 ms。
- 融合詞彙、向量的相對排名，對已過 scope、日期與遺忘條件的摘錄才做跨編碼器排序。候選模型可得性和上下文預算分開。固定開發集首 3 段 494 題。初次 32 份候選全重排 p95 404ms；新融合後未調速 582.54ms，納入較長的雙方對話。24 份合成批次對照 2、4、6 執行緒、4/8/12 批次與 spin，選 4 執行緒、4 批次、非 spin，以兼顧時間和程序 CPU。16 份候選時開發集估計召回 60.2%、多跳 32.8%，32 份約 61.4%、34.1%，故採 4 倍回傳深度，不改資料容量。實際 dev3 58.995/18.002，多跳 30.731/12.753，p50/p95 119.92/189.49 ms，已鎖定跑完整留出。比較 lexical 及先前混合成本，不把公開成績當個人記憶驗收。
- priv1 session-179715924196160690000062812 真實 gpt-6-luna 角色均取得各自答案，但 Kuro 工具逾時，不能算工具通過。隔離同一來源、原 MCPClient、Win32 stdio 診斷輸出在 6 秒處仍卡在 ONNX 引入 NumPy 的原生模組，直接呼叫無此狀況。對有權讀取且設定模型的 Windows 子程序於啟動通訊前 import NumPy，discovery 不載模型。原 30.006 秒 timeout→發現 0.858 秒、實查 1.493 秒，未放寬 timeout。priv2 session-179715941287844980000029420 經 Qt WS、模型、stdio 及真實 History，self 6.562–9.016，Yuki 6.687–7.219；分別回答青瓷與雪兔，5 次供應商請求每次只含本角色標記，input 59089。正式資料恢復副本 247 檔相同、216 索引、21 組 episode／21 向量、9 空收據、孤立或失敗 0。未修改正式 grant。
- 正式設定 4 組 capture/read，history_v2 啟用。long_memory.py 真實臨時 Memory Core、Host intake 與收據，104 筆中最舊一筆。顯式題成功、原自然問句「我上次參加杉野木工營是哪天」只送最近 12 筆無關資料 10833 字元。將可辨認的主題交原 owner 的 topic 並保留日曆篩選，讀書、語言、飲品、開放式疑問分開。跨期間成長回顧只沿 purpose=reference、external=true 分頁，檢查游標、總數、重複，取首尾及不同進度的 12 份代表明細，沿用 owner 覆蓋。xplong2 查詢 21.79ms、1 筆 1433 字元，年度 25.69ms、104 送 12 省 92，跟進、更正 v2、撤回後皆如預期。
- mem7 把已登記的日文名クロ誤判失敗。已按登錄別名判定。mem8 5 輪真實模型收到正確 ID，進一步從實載角色投影接收者顯示名。mem9 session-179715994918735360000059288 Qt WS、gpt-6-luna、103 筆較新的隔離紀錄，五輪 6.921 秒，47575/440。Kuro 自述→Yuki 回 2026-03-04 Kuro／クロ→Kuro 更正→Yuki 重選原對話讀 2026-03-06 Kuro／クロ→owner 撤回後查無紀錄。Provider 邊界未含 103 筆干擾內容或失效對話，xpt2 33 項通過。

## 19:07–19:12　E02 留出驗收及 E08 兼容

- [RetrievalResults](RetrievalResults.json) 記錄分組、覆蓋、時間與摘要指紋。完整 1977 題 61.596% recall、18.887% precision、281 多跳題 29.755%／14.363%。所有證據找齊 1124 題，仍 639 題零命中，多跳僅 24 題找齊。相較舊 hybrid，留出 1483 題 53.601→62.463／10.974→19.182，多跳 20.728→29.413，七段各自的總 recall 及 precision 均增加。全體 p50 155.15／p95 226.19ms，代價是比舊混合 p95 多約 196ms。舊評測算 source_span 覆蓋，不能保證截取片段含完整答案。沒有對外發送 LoCoMo。
- Launcher、Qt 記憶管理及受管 History MCP 共用本機設定。安裝兩份完整檔案才自動選取各自 profile，載入前核對固定模型資料；明設空的 KURO_MEMORY_ENCODER_DIR 關閉自動語意，空的 KURO_MEMORY_RERANKER_DIR 保留向量無重排。載入互斥，狀態查詢不啟動推論；正式 /launcher/status 會另報 history_retrieval 的實載 revision，還待受管換版。還原 m2 同樣 247／216／21，正式資料未回填。
- mem10 真實 gpt-6-luna 13 輪＋隔離中央資料 125838/559、10.703 秒，雙角色標題、作者、v1→v2、重開、403 與 withdrawal 全部通過；確認 encoder 與 reranker loaded。mt1 的 397 項有 6 失敗，恢復 raw snippets 的事實提醒後剩 5 項。舊語音 fixture 空 Mock 沒有 discovery 所需的工具目錄；改用真 ToolManager、ToolExecutor 與空 transport，原 82 項語音條件全過。rank4 20 題 19 個完全相同字串、金額加單位 1 題，12 個有答案都找齊，8 個不可答皆 UNKNOWN，4072/67。整合 mt3 正在跑。
- 續作順序為 F11 多程序版本與設定實載、F06/F12 角色自主演進和跨日／中斷後的自然工作、F07 provider 追蹤、Qt 可用性和正式全路徑換版回歸。

### 19:24｜F11 工程診斷和第一個邊界提交

- mt3 在隔離資料和暫存目錄執行 525 項，119.873 秒全過。使用者另行允許中途 commit。開工時 main 83923e89，沒有 staged 變更。交疊檔自 HEAD 取本次區段，以開工前快照比對新增刪除，沒有提交舊 WIP。97711e3 修正一般日誌，未 push。
- 本機離線掃描兩個既有記錄區的 3356 份文字診斷候選。僅列合計，2026-05-15 的三份未追蹤日誌內，角色設定的 debug 輸出有相同的疑似完整供應商金鑰。未顯示、試用、清除或輪替，已提醒持有人依[供應商指引](https://help.openai.com/en/articles/5112595-best-practices-for-api-key-safety)處理。日期依檔案最後修改時間，字串比對不能證明效期、被濫用或曾對外傳送，亦無法排除所有其他格式。
- 現有 context 摘要仍保留，移除額外探測程序、原始回應寫入和未受保護的錯誤傳播，Launcher 雙輸出與 Loguru 最後寫入再守一次。一般診斷保留例外類型、位置、HTTP status、timing 和拒絕碼，Speech V3 專用的遮罩後失敗紀錄規則不變。暫存版本的獨立三項測試首次遇到 Loguru 預設 stderr 無法 deepcopy，改 patch 並清除個別 sink 後通過。整合語音、診斷、Bridge 和 runtime 170 項全過。尚待正式受管換版。

## 19:34　F11 首次多程序比對與正式採用，F05 重要實測失敗

- Launcher CLI status 加 adoption，分別取 Launcher／Qt、Core、Conversation、Bridge 與 Electron 的啟動輸入。只接受受管 PID 與既有 instance 檢查，外部 bridge 不猜版本。啟動戳表示當時的檔案，另列各角色 engine／provider／model／persona 摘要／聲線／MCP／已讀政策、上次讀的語言設定、下次讀取的熱設定與模型實載狀態。前端依簽名 pin 及實際 bundle，未編譯 TS 另按建置驗證，未聲稱依賴套件、OS 及外部服務版本皆已證明。大型檔案首次讀內容，程序內以檔案身分、大小、時間重用摘要。revbench 首次 1014.9ms，後續 11 次中位 74.5ms，避開 lifecycle lock。ver1 160 項、ver2 6 項、Node 62 項、五檔 Ruff 均通過。
- ver3 隔離 live_sessions.py --live --third --voice --collaborate --rank --adoption，session-179716143940851450000037540。兩個 gpt-6-luna、個別 persona 與 kuro／yuki voice，Mira 本地 Ollama qwen2.5:7b、localOnly、silent。真人格與標記、History、角色路由 3/3，前二重疊 3.344s，雙寵語音 completed、Mira 無語音。三人發表，Kuro 彙整。最後模型 54.437s，供應商回報 28051/1340、cached 19213。liveomi3 經 Core 入口 10.594s，39 次 Today 最慢 16ms，重開後同回執仍 1 次，過期和 partial 保留，數值家數按原界線未長存。
- 首次正式採用新狀態介面。原對話、工作、視窗、感測器、待確認皆閒置。kuro.cmd restart --expected-boot 透過 Launcher，19:32:23–19:33:04，40.76 秒，a04e5b2ce58d46ada2340627fe122adb，revision 41f3da50614968ed，Qt 32412／bundle 335e74e7，對話 41540，Bridge 19656，Core 12424，Pet 55316。正常預設 taskbar false，兩人可見，10 組 match。Kuro MCP 開、Yuki 沿用關閉，兩份不同 persona 及 system 摘要，兩者 gpt-6-luna、normal，初始語意與重排模型 pending，尚未驗證此 boot 的實際新對話。
- market5 隔離真實 Kuro 2330 快取 freshness 單查遇到重大探索迴圈。第一次已載入 omi-search::omi_ask，後續 74 次不同查法仍只載入相同能力，52 種請求、75 個 discovered、0 次 domain call。68.953s 兩角色共 77 次模型、6747151 input／6561648 cached／2755 output，沒有以快取折算帳單。使用者已通知。停止同類實驗，優先解決能力映射、無進展及上下文增長，保留原有安全執行邊界再重驗。

## 19:42　F05 由能力變化判斷探索進度

- discovery_progress 由該次 ToolSelection 持有。載入時提供 canonical ID 對實際 provider 函式名稱、當前 schema 及結果。已在回合出現的描述與輸出格式不逐次重複傳入。相同能力且沒有新資訊時轉到已載入的函式或精確候選，目錄已沒有新結果時結束。沒有固定回合數上限。若模型忽略可見工具列表再要求重查，executor 會拒絕並回報。真實執行另保有原先的 scope、schema、review、receipt 及未知結果保護。
- disc1 149 項含 native review 全過，disc2 四個案例含 3 種介面、90 份不同目錄與有意重複要求的合成模型。原 market5 同題重驗 market6，session-179716194236770630000065072。一次探索、一個真實 omi_ask，cacheOnly + no refresh + data，12.672–13.125 秒，Yuki 獨立模型 12.734–13.640 秒。4 次模型回報 72502/363、cached 29286，最後回答明示快取整體 current 而實際資料時間未提供。study6 兩次探索，3 項 schema 一起載入，英文 resilient 索引 2 筆、讀第一筆詳情，日文助詞目錄查無命中，三項回執皆成功、兩角色完成。77649/532、cached 49394。不把單次節省視為長期保證。
- ad2fb20 僅本次工具相關 8 個檔案或區段。從 staged index 抽 435 份必要檔案，初版隔離 harness 依賴未提交 speech_failure_log，改為有該模組才隔離該日誌。獨立 discovery2 53 項通過。正式 boot a04e5b2c 尚未採用新的探索修復，預期此時 adoption pending。

## 19:45　跨日實驗第一輪已封存，續作請保留原 session

- 隔離 live_sessions.py --live --work --overnight --adoption --rank 代表曾錯過的 12/13 00:04 台北週期，未更動系統時間、未直接寫資料列，經 Qt 簽章及既有工作 owner 建立。第一輪 e9b1d5f5f17d4eb083e0d2a2527c3a44 已完成，兩人各自 Crossref 10 摘要，引用 5、6、彙整 10，自我筆記各 v1。26692/3695，最後模型 21.281s。隔離 host 關閉，二輪 9313b22adc9b47cfaf5606feb792b37b 尚未 claim。
- **下一個實際時間點為 2026-12-14 00:04 Asia/Taipei（12/13 16:04 UTC）**。到期後用同一資料夾執行 `live_sessions.py --live --work --overnight --adoption --rank --resume-work session-179716230138570100000053708`。驗證已存回執、每步一次、演進版本、無資料則靜默、後續排程可取消。第一輪檔案在 .tmp/kuro-autonomy/session-179716230138570100000053708/cycle.json，請勿用正式資料或直接編輯時間。使用者的正式桌面沒有加入週期。

## 20:02　F02／F06／F10／F12　從研究續作定位快速連問遺失

- 研究室以 signed Qt owner 在隔離 Host 啟動工作 b40d6dee9f10408388c74980dc6ea10e。prof1 的 session-179716279552209710000058416 仍是原 DB。Kuro 取得 Crossref 10 筆，Yuki 的 HTTP 429 沒有 Retry-After，兩次回應只差 258 ms。第一版測試過早把 blocked 當作所有步驟結束，關閉 Host 時另一人的寫作仍在途。重開後該請求明確標示 unknown，模型沒有自動補發。此輪只取得兩份 plan 用量 4492／369，無法推算未收回的寫作用量。
- [Crossref 公開查詢流量說明](https://community.crossref.org/t/refining-rest-api-limits-for-improved-stability-and-reliability/16137)列出 list public pool 每秒一個。原本用開始時間計算，遇連線延遲會壓縮服務端收到請求的間距。改由回應結束計算並讀 X-Rate-Limit-*，若 Crossref 429 無 reset，先略過一個額度週期等兩個間距。明確暫停的公開讀取可以依實際 reset 延後一次。再度失敗的單次工作留待處理，已授權的週期可在下一個約定時段續查。處理以步驟為單位，保留各次 HTTP、等待與原始查詢，重新開啟載回仍有效的來源冷卻。拒絕、模型、寫入操作不進此規則。連續幾次沒新文獻時 nextJob 繼續連結排程，parent 保留上個已發表作品和書目。rd9-b 共 17 項通過，包含合成跨日、再度拒絕、時間與回顧範圍。
- prof2 的 session-179716295604886760000061740 使用同一 DB，特別要求補作不確定的隔離寫作。原本已成功的 3 個步驟逐欄相等，補查保留先前的 429。兩人完成共同研究和第二份不同主題的工作後，分別詢問第一題。從真正送給模型的 messages 與 system 驗證只附自身已發表的文章及當前有效興趣、觀點、表達偏好。標題對應 Kuro 3 筆及 Yuki 2 筆引用，2/2 自然回答包含完全相符的引用題名。總 48377／3660，cache 18197，最後模型結束 20.781s。
- prof3 再開後的真連問 5/6 進入模型，Kuro 第三輪沒有寫入。fastpre 隔離 Host session-179716319210468380000018232，僅讓 Kuro 的真實記憶處理增加 400 ms 延遲，兩個 GPT 模型實際作答。4.203s Qt 收到結束，4.234s 下一輪被判 busy，4.594s 才保存完成。原本語音完成就發布訊息刷新與可發言，服務則仍鎖住前一輪。單聊將終態移到歷史及記憶處理之後，播放鎖照常先放，若最後一個 Pet frame 尚在傳遞只等待該 task 收尾。仍在作答時保留同角色互斥。
- fastpost session-179716325118652390000055544 同法 2×4 輪全部完成，8 組 turn ID 和 16 則訊息，無 busy，所有終態均在各自記憶處理完成後。79207／212，cache 11754。prof4 session-179716326915967620000058784 再次打開 prof1 工作庫，Kuro v3→v4 使用基線→v5 還原 v1，Yuki v1 不動。逐一核對真實請求中偏好雜湊、作者與來源，仍取第一題且 6/6 回答有相符的引用題名，沒有加入 History 的私有筆記欄位，無 WS error。67983／1096，cache 20459，最後模型結束 9.015s。這能證實版本套用，不代表長期個性質感或論文結論已獨立複核。turnsuite 170 項通過。以上新版待下一次正式載入。

## 20:11　Qt 實際驗收與分段提交
- 目錄功能獨立提交後，在較廣的 staged Git 副本中發現 4 個只提供 schema 的工具測試開始失敗。1e90b2f 讓無 canonical catalog 者不提供目錄提示，無變更工具授權。disc4 135 過。e434721 單聊結束次序與 3 個額外測試。drain4 138 過。另使用相同來源清單單獨讀取各 tree 及同一個暫存測試環境，base3 原始 83923e89 跑 123 項有 14 個 assistant_text 位置參數 fixture 錯誤，disc3、drain3 各多 4 個失敗，drainfull 重驗 126 項剩與 base3 完全一樣的 14 個。正式 env 及 launcher_logs 目錄依賴另在實際工作樹驗，未提交先前修好的測試 WIP。turn4 先跑其他測試使 Windows 測試程序裡的 GIT_CONFIG_VALUE_0 空字串遺失，git show 驗原始 lineage 時拒絕，改在該程序變更環境前先驗 Qt，turn5 的同一批 178 項全過，含上述兩組問題及正確簽章。未移除 Git 設定。
- 研究室有簽章唯讀 highlight，只取最新一份未讀的具名摘要，文字節點、不取私人筆記。Qt 對話內顯示一行，不改使用中的對話、草稿、History、主動語音設定或播放。點閱成果後記已讀，稍後再看只收起本視窗提示。可用題目與成員篩選分頁，版本對照依照實際套用基線。監控僅多回傳排隊數、延後查詢數、需處理數和最近期限。
- rd9w 隔離真 Qt 和模型，bundle c3d2bf0a，session-179716371076619260000062024。兩人 arXiv HTTP 200，各 10 筆，查詢 12.1／25.8 秒。進入對話，保有雙人草稿及附件隔離，在背景開始工作，看到新成果摘要與未讀，開啟、讀引文、返回、交接、篩選、比較、還原，到 760×540 研究室畫面，35 個視窗檢查點。最後模型結束 52.812s，27674／4564、cache 11169，Qt 無錯誤。TypeScript、Node 35 項過。
- 使用情境缺口是日常群組目前每次都經研究室的交接表單，個人聊天與共同工作間缺少簡短連續追問。決定在現有 signed workspace 使用多輪具名群組，沿同一個工作、語音、回執和續作機制，不引入第二個聊天服務或共享私人對話。

## 20:28　F04／F06／F10　連續群聊、三人與分開合成及播放

- 「一起聊」由 Qt 對話頁或研究室的「新群聊」進入，沿同一 signed AgentWork 與 SQLite。每題一個工作 ID，series 保留起點和成員，重送原 operation 查回同一結果。允許換先發言者，不允許用原身分加入新成員。上一輪 nextJob 與新題建立在同一交易，取消未完成的追問可以再問。每人每輪一次，逐一看到當輪已完成、具名的前面回覆。群組上下文只取本串公開訊息，沿角色既有短期對話 token 預算，過長時保留最近一輪並顯示省略。完整字幕有分頁，另有具名交接。一般的研究回顧不會混入群聊。未授權群組對話存入個人記憶、執行工具或演化人格。
- grp1 30 項，包括 33 輪及舊頁、換先發言者、重開和重送、取消、不同成員不得沿用歷史、語音輪序、來源與草稿隔離。group1 的隔離 Electron 啟動時記錄的 anchor 符合 fixture，讀取就緒時 transform revision 126／78，兩個位置已改變，左／右位置測試未通過。沒有改正式位置，後續群聊實驗使用較小的隔離桌寵，查實滑鼠穿透及兩人不重疊，不變更原始定位回歸。group2 測試程式誤查命令封包內的狀態，改從實際 /status 讀取。以上兩次在呼叫模型前結束。
- group3 session-179716423893544440000063828，先用個人測試暗號，群組的兩次模型輸入和持久結果都沒有此暗號。Kuro 2.22 秒，Yuki 直接看到 Kuro 的回答，與朗讀重疊在 2.22–3.25 秒寫完。各自一段 kuro／yuki 實際 Pet completed。17833／317、cache 11727。group4 session-179716433602019300000011452 再開同一工作庫，第一輪 attempt 不變，兩人都以第一輪公開資料答出未在追問提供的代號，原始模型輸入的前輪數均為 1。4723／224、cache 3574，4.25 秒。group5 session-179716439238582210000057212 的 Kuro、Yuki、Mira 分別收到 0／1／2 位前面成員的回答。前兩人 gpt-6-luna，第三人本機 Ollama qwen2.5:7b，未聲稱本地模型有雲端用量回報。
- gw1 雙輪群聊切換先發言者、草稿分開，760×540 畫面需向下捲動。gw2 單次調整 scrollTop 仍未生效。改為訊息區獨立捲動及保留閱讀位置，gw3 檢視實際畫面，gw4 的 session-179716483194032480000034352 在簽署 bundle 8ed362b1 實際三輪，兩份個人草稿和群組草稿隔離，量到輸入區完整可見且第三輪到達時沒有搶走舊訊息閱讀位置。14250／1038、cache 10835，15.531 秒。
- group3 首次兩段聲音的間隔 10.890 秒，Yuki 要到 Kuro 的 Pet ACK 後才開始準備。分開現有合成占用與播放占用，最後音訊送抵時才交出合成鎖，下一位可以在現有聲音播放時準備，首段音訊仍需取得播放鎖。同角色的個人對話優先。引擎未停止的已受理請求仍等結果丟棄再釋放。overlap1 共 140 項過。group6 session-179716464270485590000060748 的 Kuro 播放 31.812–41.968 秒，Yuki 合成 31.797–43.515、播放 43.687–53.203，兩者實際重疊 10.156 秒，播放間隔 1.719 秒，兩份 ACK 均 completed。兩次是獨立模型生成不同台詞的實測，不當作固定效能差。poststop session-179716471974185630000061844 的 Yuki 真實 playing 後 31 ms 回報 interrupted，Kuro 完整播放無缺段，下一輪新 request，busy 0。

## 20:37　正式群聊、工作長期回顧及 Speech V3 真實失敗

- phase-gw4 606 項 154.465 秒通過，Qt typecheck 與 35 項、Pet 62 項通過。空閒時由 Launcher 核對原 boot a04e5b2c，operation ca154680，36.6 秒啟動 5d06f3fa。Qt 48348、Conversation 7532、Pet 52380、Core 24128。Qt 8ed362b1、revision 2c5fcf33042abe75，10/10 owner match。第一次個人回顧後 encoder、reranker 均已載入，兩個角色的 lastChatSpeech 符合設定。
- 正式 Qt「一起聊」第一輪 43e97222，虛構燈塔，兩個具名回答 1.812／0.887 秒，Yuki 有收到 Kuro 的回答。兩個聲線各 1 段，兩份 completed、missing 0。同時刻觀測 owner-7532-1797165195909672200 共有 635 個樣本，全數兩桌寵可見，真正 speaking 交集 0，兩個角色嘴型各達 1。第二輪 e80fbf20 改由 Yuki 先答，不朗讀，未再提供代號。兩個 priorTurns=1，Kuro 收到 Yuki 回答，2.118／1.119 秒，兩人都答出正確代號。兩輪合計 input 9166、cached 7148、output 422。個人頁皆無故事。介面在等待合成時曾同時顯示「朗讀中」，下一輪輸入要等前一輪語音全部完成，待改善。
- 兩個正式普通對話詢問先前編寫的長期記憶研究，要求不重新搜尋、不記憶。已對回 c327571e 自己的 write.citations 及 read.items，Kuro 逐字回覆 S2.3 原題，Yuki 逐字回覆 S1.10 原題，各指出不同限制。Yuki 有實際發聲、Kuro 留有完整文字及不可用提示。對應私人診斷 c0a05fbdf599，primary 缺 footer，復原未通過 missing_status。原文缺少資訊和否定兩項，日文用「含まれていない」及「できず」表達，只辨識到後者。沒有重送舊回合或改寫舊收據。
- 正式 Today 開啟可見 Calendar 已同步，原定義工作來源限制卻有多個同樣的「另有來源限制」及「未知」提示，無法辨認哪些 owner 或時效有問題。列 F07 正式 consumer 缺口。

## 20:50　Speech V3 實例修復及工作回執

- 在本機重播 20:35 的已授權驗收 Display 與拒絕項，舊版再次回傳 missing_status。針對列舉缺漏內容的日文，區別敘述文件規格不齊、無法取得資料及執行狀態未知。復原與主輸出、必要錨點共用比對，未改正式原始紀錄或放寬工具回執。重播相同資料後已可用同一日文逐字通過。四個合成正例由失敗轉為通過，反例包含雙重否定、錯誤宣稱完整、遺漏限制、狀態不明。
- --voice --small-pet --research-voice 真實對話與中央 TTS。rsv1 兩份 History 正確，Kuro 收到「原文」要求竟在主輸出與修復均送中文，Yuki 主語音的「欠けている」及修復的「足りない」均未識別，0/2。新增日文翻譯指令，擴充缺漏及否定變形。rsv2 session-179716572487071050000062504 兩份 Display、角色、History、完整 ACK 相符，Yuki 17.422–30.078 秒，Kuro 30.422–41.765 秒。19334／19276 cached／193 tokens。rsv3 session-179716579992484630000052136 同題加 --exercise-render，除主模型真實完成之外，模擬漏 footer，兩份額外真實翻譯各 1 次即通過，兩個 completed，21511／19328 cached／242 tokens。回放與合成新對話不會改寫已有失敗，正式採用仍待測。
- 只有匹配 request、角色訂閱及必要段號的 Pet playing 才在研究室及群聊標為播放，ended／failed／早停／斷線等清除，沒有把瞬時狀態當永久結果。rsv4tests 225 項 34.017 秒。Qt broker 分開是否改變狀態與是否排斥其他操作，獨立工作寫入的超時可回報 unknownResult 並釋放已取消的等待。讀回回執仍是讀，receiptA 118 項 17.426 秒。Web 面板針對同一內容沿用原 ID 等結果，查不到時保留原操作重送入口，重送前再查一次。Node 四種時序通過。

## 20:52　F05／F10　簽署 Qt 群聊的超時與後續編輯

- gwe1 session-179716620914644970000055176 由隔離 Qt broker 測試等待逾時，僅將該 pending.started 提前，沒有改主機時間、阻止真正執行或偽造結果。收到 timeout_result_unknown 後針對同一操作查詢一次，遲到的原結果沒有重新建立工作。兩個聲音完成，觀察器回傳的原始 JS 陣列變成空字串，斷言失敗，改為指定範圍的 MutationObserver 及 JSON。
- gwe2 session-179716629945522360000044928，--window --group-window --expire-work --voice --small-pet --adoption。第一輪 848fa3ea 一次查回，總計三輪三個建立操作、六次 gpt-6-luna 推論，14153 input、10835 cached、999 output。實際 DOM 的準備中與播放中均依序觀察到 kuro_01、yumi_01，沒有聲音同時顯示播放。等待時預打的下一輪文字、輸入節點、焦點、選取 1–3、下一位人選、兩個私人草稿及第三輪閱讀位置均保留。隔離簽署 e3a31292，尚未採用。

## 20:55　F07　已設定來源讀回與前測

- 目前正式 Qt 有正常讀到 Calendar，Today 出現重複的泛稱提醒與「未知」。20:53:34 以 Launcher 設定和既有 HubIntegration、TodayCapability 讀兩 Hub 與 Mail handoff，沒有開新服務，這次不含 OMI。Hub 八次實際 GET 共 0.187 秒。日文 due 20 筆有 as_of，plan 20 筆有較早 item.updated_at，來源 bounded_page_may_be_partial。英文兩頁皆無項目且缺 observed time，應保留 connected、partial、unknown。20:55 以同樣路徑驗證，Core 先按每個來源 12000 B 原始證據裁切，overview 報 40 筆、1 限制，實際回 12 筆、2 限制、10170 B。相同資料完整投影共 28003 B，20 urgent 及 20 focus，另有 source_stale。早裁造成可用項目及過期警示丟失。
- Mail 工作檔缺失，狀態 auth_required。20:54:15 本機 Mail owner 讀回已設定、保護儲存、範圍相符，20:54:32 既有 check_profile=True 在權杖請求得到 HTTP 400（0.218 秒），沒有取得信箱資料。不能從有授權檔推論實際可用，或從 HTTP 400 推論特定 OAuth 原因。未變更授權，未另行重送。預計保留分類過的錯誤代碼並查例行輪詢結果。

## 21:08　F07　Today 投影、分頁和來源

- Core 先依 G1 全部證據完成去重、時效、分級。GET /v1/today 的緊湊回應仍符合 65536 bytes，超過時才輪流為各來源留下項目，保留全體品質碼、來源投影總數、回傳數、過期數及明示 output_budget_exceeded。各來源原始證據不重複傳送，觀測 GET 不變。Qt 明確讀同一處理路徑的 ?view=desktop，由既有 Qt 傳輸預算與 Today v1 契約管理。這個查詢不刷新 Provider，沒有額外快取或新 service。資料源異常時其他來源仍能顯示。新增桌面狀態僅傳遞最近一次 Qt 真實讀取的許可來源、固定狀態、時間和量，不發起讀取。
- 清單由固定前 18 改為可翻頁，保留選取來源與頁面。讀不到的數量顯示破折號，避免授權缺失誤認為零。狀態列與詳情從同一份資料顯示來源時間、連線、過期項目和限制。Mail 的 getMailMessage 與 refreshMail 在原 Qt owner 均未提供正式受控契約。移除用工作 ID 索取 Gmail 全文以及誤導性等待，維持摘要與現有郵件工具權限。
- tgc1 54 項 55.002 秒，最長標題的兩個 Hub 80 筆，桌面 HTTP 全部收到，緊湊 GET 65308 B。21:02 由相同設定真實讀取日文、英文及 Mail，40 項 28177 B，20 urgent 20 focus 和 20 筆 stale，兩種投影相同。Qt typecheck、50 Node 測試通過。
- tw1 session-179716729135255120000017112，--window --today-window --adoption，簽署 eef4afbf。現有 Hub 兩個來源八個 GET 及 Mail handoff，暫存的 Core HTTP 讀取與真實 Qt 簽署畫面，OMI 使用隔離預設停用設定，行事曆未連正式 DB。私人內容及 ID 於送入 renderer 前替換為示範標題與編號。Hub 共 0.171 秒，啟動與刷新各 28632 B，0.032 與 0.047 秒。760×540 讀完 40 個不重複編號，37–40 保留翻頁、開啟過期項目詳情，切換英文／郵件／市場區分空清單、缺時間、待授權與停用。Qt 錯誤 0。未宣稱正式採用。

## 21:20　F07／F11　Mail 錯誤分類、子程序與採用前驗證

- 現有 mail_tools_server 匯入既有 mail_status_handoff 的分類表。Gmail 401 可依原機制更新一次，同一請求不能沿用另一份剛變更的憑證。拒絕、HTTP 429、HTTP 5xx、傳輸失敗和錯誤格式各有固定分類。只有明確 refresh_token 回傳 invalid_grant 才標示 oauth_invalid_grant。狀態檔與 Core 雙向限制可轉達的分類，保留上次成功和原 errorType，MCP 不再帶入原始 provider 文字和例外。authenticated 仍表示存在本機憑證，provider_verified 才代表成功讀取 profile。依 [Google OAuth](https://developers.google.com/identity/protocols/oauth2/web-server#authorization-errors) 與 [Gmail API 錯誤說明](https://developers.google.com/workspace/gmail/api/guides/handle-errors) 設計，沒有改授權或自行重送被拒的要求。
- Mail 常駐程序由 Launcher 沿用原 subprocess，成功取得原鎖才經該程序自己的單向 stdout 送出唯一啟動摘要。之後不發送 provider 結果。只認原程序控制代碼及 PID，結束或換代不採用舊回報。獨立於 Conversation 的 tools 載入摘要。mail1 表達式使用 Observation 不存在的 to_dict，改 semantic_payload 後 mail2 57 項通過，mail3 加入啟動、錯誤來源、過期程序與讀回共 60 項通過。真正的隔離 MailPollerRuntime 子程序取得鎖及版號，在關閉自動刷新的隔離目錄沒有寫入任何狀態交接。posttoday 118 項 60.481 秒通過。
- 中途本機提交 d9be8ae，僅五檔可分離的 Mail 失敗分類及測試，沒有納入原本 private file / token 持久化 WIP，沒有推送。在 index-mail-v1 匯出待提交 tree bf0562db 的 40 項通過 19.673 秒；目前工作樹 splitmail 40 項 10.981 秒通過。Qt 簽章 b4c5cd0a，typecheck 及 50 項，tw2 session-179716782935414290000036752 讀 40 筆 28680 B 兩次 0.047、0.032 秒，重整與分頁通過。qtsources 617 項中 2 項失敗，單獨提取 Port、Wire 類別的測試環境缺診斷函式。補入同一函式並強化診斷故障仍釋放等候者與送達資料的測試，重跑中。
- 正式工作庫 mode=ro 快照，user_version=1，schema 9 個定義與乾淨 SCHEMA 一一完全吻合、quick_check ok、FK 0，4 個已完成工作、16 個已完成步驟、48 events、8 commands、0 未結案 MCP、0 成長改寫。主 DB 檔當時僅 4096 B，資料位於 WAL，須使用 SQLite backup。現有 rehearsal 可以還原工作庫，但 Qt 角色匯出只含 History／經歷與記憶，待擴充。

## 21:26　正式採用、實際拒絕和停止重送

- qtsources2 618 項（含 native review、診斷例外及 Speech V3）165.144 秒通過。空閒時由既有 Launcher operation 0e8c2872 在 21:22:47–21:23:26 完成受管重啟。boot 4daca73a，Qt 3172、Conversation 62016、Core 8856、Pet 61008、Mail 56412，revision 1c8576d586cc0c5a、11 組對齊、兩個角色 ready／visible、taskbar=false。實際 Qt 21:23:35 完整交付日文 40 項（含 20 stale），英文 0 項時效未提供，市場快取 consumer 可用、使用者設定維持停用，Calendar synced、stale=false。
- 正式 Mail owner 21:23:00.375981 的例行 refresh_token 請求收到 Google 明確 invalid_grant，由 status handoff 到 Core、Qt 及 Launcher 都是 auth_required／oauth_invalid_grant，沒有成功時間或工作摘要。需要帳號持有人重新授權，未改授權、未執行 auth_start，沒有繞過或推論實際撤銷原因。已告知使用者。只有例行 poller 遇到既有正式拒絕且權杖檔沒有換新才等待，以檔案修改時間判斷，普通暫時性錯誤仍依偏好設定輪詢。mailwait 65 項 5.286 秒；以前述正式紀錄執行三次檢查，provider 邊界設斷言未觸發。
- Launcher 21:25:18–21:25:54，operation 15e78a3b，boot b8336667、revision d677f014fef091c5。Qt 59116、Conversation 39552、Core 47240、Pet 58652、Mail 60484。11/11 一致，Qt b4c5cd0a、Mail 7c084dbce24cbf2c，restartRequired=false，兩人 gpt-6-luna 分別為 kuro／kuro、yuki／yumi，MCP 各依設定。21:26:03 Qt 再讀到相同授權拒絕回執，日文 40、英文 0 來源讀取時間已更新，Calendar synced。此次冷啟動尚無新的真實推論，encoder／reranker 及 lastChatSpeech 待使用載入。

## 21:32–21:38　E01／E05 工作封存、損壞及中斷

- AppConfig.agent_work_file 同時供 Conversation 和 Qt 既有匯出動作定位日誌。匯出 v3 用 mode=ro 和 SQLite 線上備份取得含已提交 WAL 頁的單檔，與對話、記憶、形成及收據清單同封。還原至不存在的目錄，工作庫另名為 agent-work/workspace.snapshot.sqlite3，不給任何 worker 掛載。v1、v2 仍可還原，沒有工作庫的舊資料夾仍可匯出 v2。契約不含 Core、外部 owner、金鑰或衍生索引。
- schema 1 不變。開啟前核對 9 個 DDL、快速完整性和 FK，封存及還原再做完整檢查及 SHA-256 串流核對。錯庫、外加 trigger、假版本、缺欄、重複或錯誤成員不能發布。未提交的內容不出庫。queued、running、成長及未決 MCP receipt 在還原時原樣保留。測試另開合成副本，模型結果不明的步驟按原規則停下，MCP 仍未決，沒有因此授予重送。
- 21:32 實際執行 foundation_rehearsal.py --rehearse --archive。沿正式設定、Qt controller 與本機資料，暫存封存並還原的 252 個成員全部驗證。251 份歷史與記憶逐檔一致，工作庫完整邏輯摘要一致（工作 4、步驟 16、事件 48、命令 8、文獻證據 19、成長及暫停 0），還原處無 WAL 或 SHM，未啟動，暫存已釋放。Qt broker 對話與工作庫合成測試另有記錄。沒有覆寫或正式掛載還原資料。
- 21:33 隔離兩件工作，第一件 step.result 為不完整 JSON，未修前兩件皆 queued，scheduler 退出，第二件沒有被呼叫。引入共用步驟規劃及讀回核對，檢查原 actor、次序、各階段結果和回播來源。單一工作有問題時保留原始資料並 blocked，可查看原因與取消，其他工作照常進行。SQLite 整體錯誤停止新 claim 並報 failed。回執遺失依原 attempt 處理，已取消的舊朗讀不再卡住明確的新朗讀。重跑變成 blocked/completed，第二件只做一次。test_work_isolation、test_agent_workspace、test_work_archive 共 30 項通過。簽署 Qt ed11292a，TypeScript 與 Node 50 項通過。尚待受管採用。
- 21:38 查正式 Gmail handoff，拒絕時間仍為 13:23:00.375981Z，已跨 15 分鐘。授權仍需帳號持有人處理。

- 21:38–39 live_sessions.py --live --work --bad-job --compare --extended --adoption --rank。新隔離庫先置入單一破損結果後啟動真實 Host，簽章 WS 顯示一次 blocked，原始內容仍在、attempt 0，取消後恢復 0 件待處理。兩人各由 arXiv 取得 10 筆帶摘要資料（各自 6、4 個引文，共同結論 10），規劃重疊 3.882 秒、撰寫重疊 3.735 秒。Yuki 另完成前景對話、自選題目再取 10 筆並引 3 筆，Kuro 暫停、恢復後執行交接。Yuki 單獨 reload，Kuro context 保留。9 次 gpt-6-luna，Host 相對最後模型完成 27.468 秒，輸入 44,683、輸出 4,748、快取 0 tokens，無金額回執。兩角色 WS 錯誤 0。
- --rehearse --semantic 重新讀回 v5 的 11 個物件與 361 筆可見行事曆項目、generation 728，還原後通知重掃 100 次未重送。另開工作庫副本 4/4 完成且詳情均能核對。記憶 251 份一致、218 索引來源、23 episodes 和 23 向量、9 no_new_record、缺 receipt 0、待辦及孤兒事件 0。這是對既有形成結果的確認，沒有新建中央事實。此次 Python 相關套件 635 項，165.563 秒通過（deskbig1）。

## 21:43–21:44　E08 合成後取消與受管採用

- 語音時序增加受驗證的 request_id，細分已合成、等播放、送出及 Pet segment 收據。傳輸與合成錯誤不記原文。--voice --small-pet --cancel-prepared --adoption --rank 兩輪都用真實 gpt-6-luna、中央服務、隔離 Electron 雙視窗、Qt chat 和 History。Kuro 先播 4 段，Yuki 合成完成進等待，36.609 秒停止後 0 段送出，Kuro 46.453 秒結束。反向加 --lead-yuki，Yuki 播 3 段，Kuro 37.016 秒入等待、37.031 秒停止，Yuki 44.828 秒結束。被停止者新的 request 也都成功，兩邊都無 busy、缺段或 WebSocket 錯誤。兩次輸入/快取/輸出 26,950/7,486/296、31,189/19,213/307 tokens。這兩個案例新增合成後等待階段的實證，並未做主觀聽感評分。pretests 188 項通過。
- 21:43:19 idle 核對後 Launcher restart operation 2566eb6f，37.44 秒至 verified，boot 2e7a8439，revision 5f36fbae6049f0fe。Qt 59936、Conversation 61352、Core 58736、Pet 55444、Mail 12332；ed11292a 已實載。雙角色各 ready、可見、閒置，工作 blocked/queued/未讀 0。11/11 owner match、restartRequired=false。未重啟共用 Voice 或 Memory Core。Mail 拒絕時間未變。8e8f529 僅提交 Mail 暫停重送與測試，乾淨匯出第一次缺 settings 和測試子程序 Python，補同一 Git tree 設定與隔離 venv 後 33 項通過。

## 21:50–21:53　E03／E08 純本地角色的推理證明

- [Ollama Cloud](https://docs.ollama.com/cloud) 支援透過本機 API 執行雲端模型，loopback 只能證明第一跳。Kuro/Yuki 的既有 provider 保持不變。對明選 local_only 的 Ollama 或 11434 上的相容角色，每次模型請求先沿同一個禁止環境代理、禁止重新導向的直連 client 讀 [模型清單](https://docs.ollama.com/api/tags)，比對實際模型、大小及 digest，排除 [remote_model、remote_host](https://github.com/ollama/ollama/blob/main/api/types.go) 或無法確認的狀態。目錄查詢不帶對話、授權標頭或私有工具。失敗時給 local_unverified，不另選雲端模型。相容服務只可聲稱 loopback，仍需要其 owner 證明背後的模型來源。這個標記限定推理，不授予 MCP 或記憶權限。共同工作明確共享的具名成果仍供其他參與者閱讀。
- 0.40.22 實機 /api/tags 共有三個模型，qwen2.5:7b 為 4,683,087,332 B，沒有遠端欄位。live_sessions.py --live --third --collaborate --rank --adoption，session-179716978582553870000063368。Mira 個別對話、合作步驟兩次 localEvidence 的 845dbda0ea48ed74 與 /api/ps 實載 digest 一致，7 次模型呼叫中其餘 5 次為兩個 gpt-6-luna 角色。三方對話重疊 1.953 秒，個別撰稿重疊 0.891 秒，後續彙整完成。最後一個模型完成於 18.328 秒，雲端輸入/快取/輸出 27,944/19,213/1,513 tokens，未計價，本地無等價 usage。無 WS 錯誤。正式角色仍為兩名。
- 隔離 loopback socket 回應先是已安裝模型，接著 8 種清單失效或同名換端狀態，最後恢復。只有首尾的合成提示詞送達，GET 無 Authorization 和私有文字。另測 307、雲端環境變數與預設設定繼承。分離新測試時縮排造成一次未收集，發現後單獨點名重跑及整批重驗。乾淨 index 初跑有 10 項舊 persona 測試缺少未入 Git 的本機角色 YAML，改用原有 persona package 和暫存角色後 24 項全過，工作樹相關 67 項全過。aa2023b 提交角色登錄與本機推理，既有的串流用量 WIP 仍未提交。工作結果和狀態回報待新版本採用。

## 21:55–22:14　E02／E03 跨輪回覆、工作提交與檢索實驗

- 本機 e320c24 僅納入研究、群聊、工作庫與回執契約，隔離 Git tree 41 項、工作樹 67 項通過。另有 12/12 及 V3 的未提交內容，安裝與完整驗收對象仍是保留前置工作的工作樹。Qt rd17 已重建及驗章，前端型別與 50 項通過，尚未正式換版。
- 以事件阻塞實際 BasicMemoryAgent 的背景 lookup。換專案、History 和 turn 後才放行，舊結果曾寫入新一輪的 experience refs（兩處皆 true）。取消 to_thread 並不會停止工作執行緒。現於擁有者執行緒擷取 actor/history/project/turn 和上一輪的 opaque ID，背景只處理該份讀取，完成後比對四個 ID 及對話實例才能交回。短期練習游標和 suppressed_sources 的失敗路徑也檢查擁有者。舊復現兩處均 false，新增取消、同 UID 重新載入、空引用、延遲練習游標測試，stale1 共 82 項過。
- 隔離 Memory Core owner、Qt WebSocket、真實 gpt-6-luna。mem11 的 --archive 分支 5 輪，11.875s、47579/393，103 筆較新干擾後 v1、v2 和撤回均過。mem12 五項版本與作者判定均 true，13 輪，11.953s、125845/418，雙角色標題、原紀錄、更正追問、403、撤回與排除均過。測試沒有寫正式記憶。正式歷史是否自然出現可形成的新事實仍需依後續流量確認。
- LoCoMo 僅前三段開發集實驗。candidate_coverage.py 用候選重播估算每個訊息也嵌入的上限，4、16、32 筆可覆蓋 60.55%、78.93%、85.8%（原估算 58.35%、76.09%、81.74%），要多存兩份向量，暫不採用。evidence_units.py 對 493 個有候選查詢的 27232 句原始發話打分，約 254 秒。以每對最高分模擬預測 494 題 63.25%／22.73%，但真實索引 speakers-dev 只 56.818%／19.882%，多跳 29.703%／13.284%，p50 292.5ms，落後已採用的 quality1，**不得直接採用此試驗分支**。其中 46 題模擬有命中的來源未被帶回，40 題為配對摘要。evidence_observation.py 正在比對實際候選、發話與裁切。

## 22:15–22:27　E08 受管播放的斷線與 E02 原文實驗

- 隔離復現 5/5 失敗。Pet 斷線後新連線會收到舊音訊的後半段，其狀態可能顯示播音。兩種情況會把成功改成 unavailable，包括已 ACK 後斷線、播放期間有新連線。原傳送失敗後也可能繼續傳後半段。將 PrimaryConversationOutput 從 websocket_handler 分到 conversations/primary_output.py，保留原 import。按 /client-ws 分配的 UUID，在第一段語音凍結接收者，每個 segment 送交時登記。新連線等新請求，遲到、非接收者、未派送段落的事件不起效。最初按 Python socket 物件比對，在測試中同 UID 代理物件變更會誤判，故以原正式 UUID 契約為準。119 項通過。補逾時後收到遲到回執再關閉的重現，確實會改寫；現在逾時即定案並清除說話指示，另防 malformed phase/status。121 項通過。
- live_sessions.py --live --voice --small-pet --drop-renderer --rank --adoption，反向另加 --lead-yuki。drop1、drop2 都是 gpt-6-luna、兩個真實 Electron 視窗、中央 Voice。只切斷隔離伺服器上的實際播放中 WS。在新連線注入一次舊請求的中斷與另角色中斷作負例。兩次均換新 UUID、原角色 unavailable 1/2/3、對方原連線完成且收到 ACK，原角色下一輪完成，文字歷史 4／2 則各有相符 turn；WS errors 和 host errors 皆零。未由測試器代送成功回執。
- drop1 中，Kuro t=17.296 首段開始後斷線，第二段已受理，第三段 22.171→28.000 秒仍佔用，Yuki 首段 t=28.031→38.703，實際開播 38.9。TTSTaskManager 現在於排到佇列首位才檢查仍可投遞的接收者，保持既有 HTTP 收尾與播放鎖。全部失去才跳過下一段，保留段號及文字。pa4 共 123 項全過。drop3 四段中第一段送達，第二段受理後正常結束，3／4 沒有再請求中央 Voice；未確認段落 1-4，每一段都可追蹤，Yuki 與 Kuro 下輪均正常。
- E02 的 evidence_observation 顯示有候選的 493 題前 16 筆 ID 和順序都與原模擬相符，46 題漏答中 36 題文字經過壓縮，5 題採整段，5 題原文完全相同；4,465 個相同句子在不同分批的 logit 差中位數 0.233，最大 1.758。excerpt_trial.py 比較同一 4 段 520 token、每段 360 字元的顯示預算。原索引＋原文拆句 60.344/22.081，多跳 32.329/16.546，p50 326.62ms；索引也換原文則 61.734/20.241，多跳 28.037/16.055。保留原索引摘要、依兩個發話者平分可用節錄、整對評分 63.111/25.693，多跳 32.557/19.341；p50 156.45ms。這是開發集試驗，尚未決定採用。

## 22:28–22:43　E02／E03 窗口、有效日期與設定檔採用

- drop4 Yuki 首句斷線方向亦成功，亦為四段、中央受理 2、未送 2、Electron 實收 1；Kuro 與 Yuki 下輪完成，未見 WS 錯誤。失敗回執及所有新聲音行為未進正式 boot。
- 四種開發集實驗最後一種（索引與交付都保留來回發言、整段評分）494 題 66.289/24.140，307 齊、142 零，多跳 30.776/16.959，6 齊、30 零。選擇這個方向，同時修正日期。episode-v4 保存完整話語，保留標籤，原文換行歸一以便區分系統產生的角色行。長段以問題字詞定位，每位發言者取視窗，短句沒用完的額度可以分配給另一位，延續問句保留兩組發言及來源。截取後才打分，顯示同樣的節錄。數字小數點、網域及中間句完整。as of 只允許所有來源日期可驗且不晚於當日的 episode，跨午夜及未知來源時間改回可驗的原句。ev1 共 129 項過。
- replay_shortlist.py 32 重播開發集，前 16／24／32 多跳可覆蓋率 44.04／51.0／53.52%。32 全打分 p95 570ms。以 20 筆、降低一階先驗到 0.5 ln(rank)、相對差 6，在原有四段 520 預算下實跑 quotes1-dev 68.111/20.429，315 齊、133 零，多跳 35.571/16.205，8 齊、26 零，p50 280.58／p95 354.19ms（同時有索引建置）。quality1 原本 58.99/18.00，274 齊、181 零，多跳 30.73/12.75，8 齊、32 零。全量 quotes1 以及 episode_cost.py 的另兩臂索引成本仍在執行。採用前還要檢查本機實際答題。
- 新的 [Mira 角色範例](../../guides/examples/mira.yaml) 與 live_roster.py 透過真正 reload_profiles 和從 Qt controller 拆出的 compose_desktop 載入。隔離正式寫檔測試只用本機合成設定。主角色 UID 模稜兩可時保留原設定，中止寫入；其他角色缺漏、重複、模型、人格失敗有獨立 reason。只傳穩定原因類別，不把 YAML 解析錯誤原文送入 log 或畫面。單一故障不影響健康角色；失敗角色也不加入 alias 或允許聚焦。
- files1 --third --collaborate --rank --adoption --bad-profile 真實對話及共同討論，三人有效、兩個壞設定分別顯示 missing_profile / invalid_local_provider，2.265s 重疊，Mira 實載 digest 845dbda0ea48ed74，無 owner／WS 錯誤。rd18 Qt 新標籤 02e48b99，簽署驗證、npm 型別、50 前端項及 role1 後端 82 項通過。files2 加 --window，實際啟用 Qt 表面，三人隔離草稿、回覆與模型均過、另兩個標籤及 disabled 狀態正確，前兩筆呼叫重疊 2.297s。有一次 stale_completion，未能由舊記錄還原方法，新增負例追蹤僅記錄方法、狀態及改變的 scope 欄位。

## 22:44–22:56　E02／E03 記憶品質與 Qt 讀取歸屬

- episode_cost.py 用完整臨時 History 和 5% 長尾，100、1,000、10,000 則各 20 個混合追加前／後精確單號，新舊均 20/20 且越界專案 0。old1 → new1 在一萬則，建置 303.816 → 169.184 秒、DB 65,957,888 → 66,822,144 B，20 次追加 p50/p95 70.22/432.78 → 36.81/74.27 ms，熱讀 301.19/315.92 → 311.56/349.25 ms。另有 LoCoMo CPU 負載，啟動兩臂時 depth 分別為 16/20，不據此推算固定升幅。已啟動相同搜尋設定逆序重跑。
- [RetrievalWindows](RetrievalWindows.json) 與 [前次全量](RetrievalResults.json) 保留原始摘要。相同 corpus、模型及 4 段／520 預算。quality1 → quotes1 全部 1,977 題來源範圍召回／精度 61.596/18.887 → 65.132/19.842%，完整 1,124 → 1,187，完全未命中 639 → 564。最後 7 個對話 1,483 題召回 62.463 → 64.140%，精度 19.182 → 19.646%，多跳 29.413 → 31.381%。這 7 組未用於本次調參，歷史已評過。p95 226.19 → 375.97 ms（背景負載不同）。評估的是可回查的來源 ID，長引文仍可能截斷。
- 逐題 1,039 保持完整、148 新完整、85 失完整，類別 3 的召回下降 2.31 個百分點。多跳 281 題召回 29.755 → 32.470%，精度 14.363 → 16.236%，完全未命中 113 → 98，完整 24 → 22。trace_delta.py quality1 quotes1 在 PYTHONHASHSEED=0 重播 85 題，無差異。多跳 15 保持、7 新完整、9 失完整中 1 在候選外、1 在短名單外、4 被相對分差排除、3 排在前四之外。尚無充分證據依此特調題目。採用 v4 前保留負項與未解的多來源關聯問題。
- recall_quality.py qtnew1 --encoder --rerank --local 以本機 qwen2.5:7b、相同 20 題，12 項正例有全部所需來源、8 項負例中有 4 仍有干擾片段，虛構主張 0。完全相符 18/20（前次 19），一題貨幣單位多字，一題時間回 UNKNOWN。後一題兩版送出的完整請求一致，digest 4e427c5892，模型 845dbda0ea48ed74、seed 49、temperature 0、num_ctx 4096、輸入 209。連續 5 次、不同問題交錯、同一問題交錯各 5 次，分別 1、4、5 次完全相符，其餘 5 次 UNKNOWN。這個控制實驗只證明輸出會波動。
- files3 三人 12 次切換及草稿復原，62 DOM 檢查。有一筆 getHistories stale_completion，actor/client/context/history/revision 同時改變，結果明確拒絕、可按新身份重讀。擴查發現記憶清單同角色晚到覆蓋、跨角色覆蓋的缺口。前端以焦點代次和讀取代次擋舊結果，動作結果保留原角色說明。兩個失敗測試轉綠。rd19 簽署 4d75b2d6、npm 型別與 52 項通過。
- Qt owner 合成重現選取與讀檔間切角、晚讀蓋掉新版確認、離開後復活確認。讀取前以角色 UID 重新核對，綁定該角色和專案，關閉、切換、失聯、較新讀取、動作完成均使舊讀取失效。補測寫入後遲到的讀取，qm1 共 124 項通過。正式沒有觀察到資料洩漏。files4 session-179717357286748600000065892 使用真實 --window --third --adoption --rank --turnover --bad-profile --collaborate，64 DOM 檢查、三位有效兩個錯誤提示、1.25 秒重疊、零 owner 拒絕及 WS 錯誤，雲端輸入 28,137（cached 26,601）、輸出 1,568。尚未正式換版。

## 22:57–23:11　E02／E03／E08 角色工具清單及待辦中的身分

- 實際基底未啟用 MCP 但含兩個伺服器。舊程式可繼承任一欄位，且只要啟用任一服務就追加 Schedule。minherit0 臨時檔案復現第三角色只選一個仍多出行事曆。角色明列的開關和服務共同決定接入，僅原有 Kuro 的自動接線移至 core.schedule_mcp_agents，名單不授予服務權限。生成的 local_only 模型池只保存該 provider。新設定於記憶體重新組合，與現行生成檔逐項對照一致，Kuro 11 啟用含 Schedule，Yuki 2 列未啟用。
- minherit1 38 過。reho1 session-179717416234307610000047272，12.000 秒、59,344/172 tokens，真實 K01 模型呼叫 search_past_conversations，驗明角色與來源。兩人關於同一地點的回答各自只提自己的識別章，Yuki 未使用工具。乾淨副本缺個人 mcp_servers.json、舊版 Calendar fixture 缺名稱。改用臨時 Core-only stdio 設定和完整測試身份。index-profile2 待提交 tree b03619e7 的 22 項通過（38.049 秒）。本機提交 f3c0d09，保留其他工作樹內容，未推送。
- 同樣的 20 筆搜尋設定重測 newmatched2／oldmatched2，一萬則新／舊建置 83.155／228.125 秒，熱讀 p95 208.39／506.44 ms。分開執行容易受負載影響。再以 [paired_query](paired_query.py) long1，同程序同排序模型、同樣一萬則 5% 長尾、5,010 向量，隨機種子 42，每題以相反順序交錯，100 個單號兩臂均 100/100。原摘要 → v4 的 p50 329.97 → 327.71、p95 368.96 → 354.77 ms；新版 58 次較快，逐題差中位數 -4.7 ms。相同模型下文字視窗本身對熱讀速度影響有限。建置 151.827 → 113.259 秒，DB 65,970,176 → 66,777,088 bytes。這組是精確編號，語意辨識另見公開回放。
- alias0 合成重現既有工作延後形成時套用新別名、原先不認識的名字後來被承認、空別名沿用上一個 Host 的對照。角色偏好待辦僅保留收到時命中的 alias→UID，零命中也保留，未複製暱稱原文。明示重提取依該次確認，新舊來源收據均不重寫。alias1 64 項通過。nick1 session-179717454418462410000063300，隔離真實 Memory Core、Qt WS 和 gpt-6-luna，8.969 秒、32,096/135 tokens。クロ與雪雪兩個別名，一句話 1 個 committed、2 個輸出，兩人新建對話均只收到自己的 1 筆適用偏好，各答對且無混用。兩次追問均 no_new_record，三筆原 operation 查詢吻合。未寫入正式中央經歷。
- 新增 [桌面操作及設定指南](../../guides/DesktopAgents.md)。deskbig2 回歸進行中。

## 23:11–23:28　正式雙人回顧與不記憶選擇

- deskbig2 676 項 165.803 秒通過，Qt rd19 4d75b2d6539378bdbe3714a537d4ad43c0a970d75ade23daf48e2f36046e5814，型別和 52 項通過。已整理 [日常使用](../../guides/DesktopAgents.md) 和 owner／服務文件。23:14:10–47 受管重啟 df7460be，boot 85cb1160、revision 8514cc3e430cc19f、11/11 檔案吻合、Qt 64848、Conversation 65904、Bridge 61332、Core 58608、Pet 30452、Mail 63440。沿用兩個共用服務。為 UI 讀回暫用 taskbar 顯示。兩名角色各一個 session、各一個不同 Pet 實例。兩人皆 gpt-6-luna，各自聲音 kuro、yuki，Live2D kuro、yumi，MCP 僅 Kuro 啟用。
- 23:16:54–23:18:32 由正式 Qt 兩個新對話回顧先前共同工作 c327571e。要求各自查自己用過的論文原題名和摘要不能支持的結論。995b0fb1／c5bf821a 顯示 181／199 字，皆與原作者各自引用的 Crossref 10.71465/gmssrj174 題名逐字相符（S2.3／S1.3）。共同讀過同一篇，無法以同題名本身證明隔離，另有不同代碼測試。兩邊皆有回覆與 history。fo1 私有觀察 owner-65904-1797174900356999700 計 1,067 筆、228.14 秒全程可見，播放角色誤配 0，嘴型各達 1。兩者忙碌重疊 265 筆約 38 秒，實際說話重疊 0，兩人依序說話 413／199 筆約 58／27 秒。這是抽樣，未推論逐字聲音品質。當時 Qt 在播放仍顯示思考中，另行修正。
- 此次兩份正式測試 History 留存。Yuki 的「也不要記憶這次測試」原未被辨識，有一筆已授權中央形成的 no_new_record 收據，沒有生成新事實。Kuro 當時無中央 grant。不回填也不清除正式紀錄。opts0 於五種句型和兩個時序重現缺口，opts0a 證實即使是已能攔的「請不要記憶」，回覆前仍有搜尋空窗。新進人類訊息入 History 時即判斷 skip_write，以 turn_id 綁住後續助手回應，含亂序，排除搜尋、向量、長文和自動標題，仍可由 History 閱讀。新增並、也、請你、麻煩你等句式，不將拒絕自動記憶解讀成刪除授權。
- opts1 有 93 項通過，指定一個不存在的測試模組造成載入錯誤，改正清單後 97 項全過。liveopt1 session-179717535488750560000032820 6.797 秒、19,294/62 tokens。兩個有有效授權的隔離記憶環境用真實 WS 和模型，各自正確回答專屬代碼，History 存在且均排除，零中央形成待辦或收據、零可搜尋、零生效記憶。ps1 123 項通過，含錯誤 scope、過期 request 和重複播放訊號。

## 23:28–23:37　F04／F10 實際播放狀態

- pslive1 session-179717571928227430000065764，兩名作者、真實 Pet 和中央合成。Kuro 兩段、Yuki 一段，分別收齊控制事件和完成回執，顯示／history 一致。ps2a、ps2b 暴露慢 Qt 會在 relay_segment 阻塞 Pet 接收路徑。改為每輪一個通知工作，僅在 verified 進度改變時推送，若 Qt 正忙只補最新狀態。以已交付的 renderer、request、segment 驗進度，Qt 再驗 scope 四欄、turn 和 speech request。結束或斷線回收。ps3 124 項 24.576 秒通過，卡住 Qt 不影響另一路回執。
- psdrop1 session-179717594965933030000057348，psdrop2 session-179717602998340220000028228，分別斷開 Kuro、Yuki 播第一段時的真實連線。原請求 unavailable，標示 3／4 段未完成，2／2 次已送合成、1／2 次因確定無路徑而省下，皆僅送達首段。舊連線遲到封包被忽略，另一人及重連後新一輪均完成。三個請求各自維持正確說話狀態。取消、中斷及合成結果與播放狀態各自保留。
- pa1 重現背景角色未即時通知，pa2 通過。Qt 只在背景狀態或未讀改變時送無內容的 onAgentStatus，依既有 getAgents 重讀燈號。rd20 d421f0174512a1ce9d6e8c3cb454049c1dbf45a18e54f749efc1d62ba0a4b327 簽章、型別和 52 項通過。pswindow1 讀網頁回傳物件為空字串。觀測器改用 JSON.stringify 後，pswindow2 session-179717617726452740000005644，真實 Qt 關閉定期更新、兩個 Pet、模型及中央 TTS，19,290/166 tokens，實測請求重疊 0.984 秒。從兩位角色實際按鈕觀察到思考、處理語音、3／2 段說話、最後 Kuro 有新回覆 Yuki 在線。各自角色名稱、專用代碼、History 與 ACK 均符合。待正式 Launcher 採用。

## 23:37–23:53　F04／F08 啟動失效隔離與角色試聽

- 隔離角色檔案重現預設角色 ASR 欄位不合法時仍由 Launcher 寫出無法載入的 YAML，預設檔案消失時則按檔名選到壞設定。boot0 四項未過。改為按已登錄角色組合，逐個驗資產、完整 Config、local_only 既有 BasicMemoryAgent 條件及 persona。只有第一次無指定對象的冷啟動可由健康角色持有主連線。沒有把他人的身分、要求歷史或待確認操作交給它。指名啟動、強制開新歷史、晚到 listener 或全員失效均拒絕替代。失效的角色仍在名單，附安全錯誤種類，無別名或 Pet 綁定。未偵測到本機角色可從 prepare_config 繞過引擎檢查，增加前置驗證是避免啟動後才失敗。
- boot1 18 過。boot2 150 項有兩項首次啟動失敗。確認 register_candidate_scheme 需在建立 QCoreApplication 之前，獨立程序 boot2e 7 過。boot3 10 過含持有者切換、晚到服務與既有設定保留。boot4 165 過 16.401 秒。當前正式設定於記憶體兩名皆通過正式型別驗證。
- bootlv1 session-179717666296599290000066100，在隔離 YAML 將預設 Kuro 設為不合法。實際走檔案組合、Runtime、簽章 Qt 視窗、Electron、Central Voice、gpt-6-luna 和本機 Ollama。Kuro 按鈕 disabled 且顯示角色設定錯誤。Yuki 取得主連線、只有自己的 Pet 且完成播放。Mira 純本機無視窗，自己的答案與歷史一致。兩人實際請求重疊 3.078 秒，7,540/77 tokens。因涉及生產憑證，此實驗只在記憶體交付組合設定，另用合成檔案測寫入和還原。
- 既有 Qt 試聽按鈕仍比對兩個 ID，無視桌寵實際載入內容，無頭角色會看見另一個播放器狀態。vpb0／vpb0p 未提供能力欄位。改為由角色綁定和本機音檔回報 previewAvailable。Qt 要求焦點一致，既有預覽執行還要通過 Runtime 身分、語音、閒置、連線與 Pet 端驗證。無頭角色只操作全域音量。vpb1 9 過，rd21 7dc885efe2253c66fc94cdc01a06c3cabd742201013b3087a9f22c54ab16a522 簽章後，vpsurf1 29 項真實 WebEngine 合成播放操作通過。
- vplive1、vplive2 後者 session-179717711717100760000061612，四個已登錄 ID，Kuro 故障、Yuki 正常、Mira 純文字、Nori 臨時綁定本機既有 Kuro 資產和試聽檔。前一輪試聽成功，另有 getAssistantSettings 隔離缺 Core 錯誤，第二輪使用隔離 Core API 的 AssistantSettings 正式 owner。兩人從「語音與感知」開始試聽，0.4 秒後仍為 playing，手動停止讀回 stopped，未同時啟動他人，嘴型峰值 Nori 0.913、Yuki 1。Mira 選取時停用試聽，調整共用音量 41，兩個測試播放器與暫存狀態皆讀回一致。無設定檔寫入、無模型請求、零 UI 錯誤，未改正式角色或音量。

## 23:54　正式回執及提交

- 以正式 History 各自回應的 SHA-256、turn_id、actor、history_uid 對照 launcher.combined.log 的 qt_speech_result。23:16 的兩輪 995b0fb1 / a67ce2fc、c5bf821a / 17dc96f9 各自 completed，皆無缺段，四個欄位完全一致。不保留原文或完整 ID。
- index-boots1 匯出前版 lifecycle 的合成測試少 launcher_qt.py，補齊後 index-boots2 僅使用 tree 86f06b9c 的程式、測試和既有 regression.py，啟動／型別／身分／故障 50 項 3.761 秒通過。只提交本次啟動修改 2bf12d1，未 push。前端目前 52、Pet 63 項過。

## 23:56–12/14 00:03　工作封存、受管採用與實際回覆

- wcli0 重現命令列無法指定工作庫。新增 backup --workspace DB，預設仍為 v2。指定工作庫才建立 v3。wcli1 五項通過，含真 subprocess 的備份與隔離還原，見 [CorePersistence](../../architecture/CorePersistence.md)。deskbig3 689 過，168.350 秒。
- 23:57:52–23:58:27 受管重啟操作 76379875，35.48 秒。boot 18fdb20d，revision 8bf1d4693b29930f，Qt 60852、Conversation 22204、Bridge 35384、Core 60304、Pet 61812、Mail 54808。兩位在場，身分和聲線正確，rd21，11/11 inputs aligned。為檢驗實際畫面暫開 taskbar。共享 Voice／Memory Core 不變。正式 Gmail 仍為原本 invalid_grant，沒有再送。
- 00:01:32 Yuki 和 00:01:40 Kuro 從正式 Qt 兩個空白對話提問，驗日期混淆和發話者歸屬各一題。先在兩個輸入框交換焦點檢查草稿，提交後兩人同時思考，依序呈現說話中、在線。fo2 owner-22204-1797177551310042300 共 688 筆 189.02 秒。94 筆同時忙碌，說話重疊為零，Yuki 約 6.7 秒，Kuro 約 9.4 秒。嘴型各達 1，錯投為零。兩人各 26 字，458a0561 / 4bae7621 和 d57bc0dd / 1563b673 的正式 completed，缺段為零。角色、turn、History 和顯示 SHA-256 皆吻合。
- 同一句尾「也不要記憶這次測試」於兩組正式人類與助手 History 各自標註 memory_excluded，皆無 grant、待辦和收據。歷史仍保留。回答只間接測到發話者（Yuki 假設提案人後問要測哪項能力，Kuro 以「那段話」提問缺乏前文），不能當成完整語意驗收。兩個 Pet 在當前桌面擋到 Qt 輸入框和傳送圖示，UI Automation 點擊確實落到 Electron，以 Enter 完成。列入互動修正。

## 12/14 00:04　F06／F12 原工作跨日完成

- 隔離工作 session-179716230138570100000053708，原系列 e9b1d5f5 排至 2026-12-14T00:04:00+08:00，實際 00:04:03 執行 live_sessions.py --live --work --overnight --adoption --rank --resume-work session-179716230138570100000053708。第二個 Host 留下 overnight2，session-179717784389611060000047056。按原工作身分 9313b22a 續作。舊工作每一步的 attempt、finished 和 state 指紋相同。第二輪七個步驟逐一只啟動一次。兩人於到期後 9.67 秒共同開始、各自以 v1 擬題，讀到 arXiv 200 各 10 筆、去重增加 12 個 reference，16.86 秒同時開始撰寫。彙整完成於到期後 27.976 秒。模型用量合計 42,232/2,958 tokens。published、unread 兩筆含前一期。兩人各有 v1、v2，討論後續工作未改正式人格。新建第三期未 claim，依實驗設計由同一簽署介面取消。不要重跑這個 series。
- 逐條回查 Kuro S1.3、S1.7 和 Yuki S2.1、S2.3、S2.5，彙整保留兩人的五個引文標記，只涉及三篇不同的 arXiv 摘要 2609.16730v1、2604.27695v2、2609.29805v1。應區分作者引用和獨立文獻。結果以待驗證提案說明應分開檢驗「未找回資料」和「找回後歸錯來源」。

## 12/14 00:11–00:22　F04／F06／F12 引用和主視窗遮擋

- 取原跨日期別的 SQLite 唯讀備份，禁止含排隊／執行中的工作。相同已記錄識別碼、題名、日期、資料等級與摘要才合併彙整輸入，保留兩位作者標記，原稿、原文與收據不變。同題不同 ID、同 ID 不同內容仍各自傳入。原始 5 筆序列化 7,415 字元，合併為 3 筆 4,386 字元（僅 papers 欄位，非計費額）。舊稿直接讀取即有次數、作者標記數、不同來源數。另支援明確回顧自己寫的彙整，非主筆查本人彙整不會得到另一人的稿。
- 40 項來源回歸、前端 52 項、簽署 rd22 通過。第一次讀 Qt 陣列值未正確轉型，改用 JSON。隔離 `live_sessions.py --live --window --resume-work session-179716230138570100000053708 --bibliography --adoption --rank` 另建副本，00:14 session-179717844256764250000006452，Qt 讀回 9/5/3、2/2/2、3/3/3，點引用回 arXiv 再回原段落。雙人真 gpt-6-luna 同時追問，Kuro 正確報 3 篇、兩人共同 LSREP/EviMem，Yuki 獨立列 LSREP/EviMem/STAM-ASR。各自 History 一問一答，重疊 1.093 s，輸入 22,314、輸出 126 tokens，該輪無語音。2e4a94f 獨立 index 18 tests。
- 以既有 Pet fleet 的 visible、placement/bounds（DIP）找首次 Qt 同螢幕可放置的最近位置，兩個 5120×1440 透明 shell 不能當成遮擋範圍。實際主視窗 1380×860，原左上 (2688,267)，Kuro/Yuki 可見區自 y=966、989 起，初次可移至 (2688,106)。不動桌寵設定，使用者手動位置保留。空間不足或最大化，僅前景重疊時暫調既有 HWND 順序。依 [SetWindowPos](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowpos) 與 [GetForegroundWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getforegroundwindow)，失焦還原到新的一般前景視窗之後，避免僅解除置頂造成的遮擋。沒有永久置頂旗標。
- 隔離 12 項無頭幾何／視窗回歸，`window_layer.py --focus` 三個暫時 Win32 HWND 實測由 WindowFromPoint 驗證 10 狀態兩輪通過，包括前景、移開、手動重疊、失焦、還原、最大化、隱藏與重開。早期測試受 Windows 背景啟動限制，依 UI 點選測試窗；第一個有效測試確有失焦仍遮擋問題，修正後重驗。W7 固定歷史來源 gate 從隔離暫存 cwd 缺 git tree，另以現行 builder、簽署及主窗整合驗收判定，未重寫歷史 gate。
- 使用者 00:17 新增授權與界線，Codex 帳號額度剩 7% 時進入收尾，補齊工作文件、最後 commit 與 push。00:18 Codex Bridge 週額度剩 19%；git main，origin/main 實查仍 83923e89。保留必要前置修復與測試，排除個資、秘密、本機設定及執行產物。

## 12/14 00:23–00:25　受管採用與真實使用

- 00:22:30–00:23:01 閒置檢查後 Launcher restart 24f73462，31.64 s，boot 0d2bbebd，revision 0a2d74626cd8f852，Qt 58936、Conversation 62584、Pet 65616。此次驗收暫保留 taskbar 入口，adoption aligned、restartRequired=false。輸入框實際點選取得焦點，兩個先前受擋點位均命中 Qt；未另送訊息。兩角色在線，均保持可見。
- 這次主窗在第二螢幕，Pet 位置已在第一螢幕，與 00:14 的取樣不同，未證差異發生於何時。未自行重置或搬動，不能用這次讀回證明正式桌面發生過自動避讓。下次重啟緊鄰前後比對。三窗隔離測試確有重疊與避讓的命中驗證。
- 正式 Qt 研究室重開 12/13 16:39 工作 c327571e4a。畫面與 accessibility tree 均確認 Yuki 彙整 19/5/5、Yuki 個人稿 14/5/5、Kuro 7/4/4，按 [S1.3] 進入 DOI 原文網址欄，再按「回到引用處」返回原段。此例只計入段內明寫的方括號引文，不把提及其他人報告或未引用的搜尋結果算進去。

## 12/14 00:26–00:42　F01／F11 獨立提交與重建

- 35d293b 保留原先未提交、這次角色整合直接依賴的 K01／基礎修復、History projects、K09、Speech V3、經歷及相應驗收。以前像與 HEAD 三方核對，Mail 寫入與拒絕處理、經歷保護交接及 turn-ready／情緒 cue 的相同插入點各保留有效邏輯。修正預覽稿誤帶後續 memory_profiles 依賴。以 index-baseA2 隔離匯出及專案 envs/kuro-llm310，189 tests 15.853 s。保留原工作樹，未重啟來自中途版本的服務。
- 單取 History＋Memory 元件不含 Agent/context 會有 4 fail／6 errors。實際完整提交 84ee3f5 整合 Conversation、角色執行／記憶、History、工具操作、工作、Speech、Core、Today、來源診斷及 bootstrap 依賴。Git 不含本機 mcp_servers.json 和 characters 兩份 yaml。隔離 index-hostB 補 tracked config_templates、本機純 MCP wiring、只含結構欄位與工具清單的角色 fixture。角色必須使用正式 gpt_sovits_tts 名稱才會進預期的語音測試攔截點，缺少時誤用預設 edge_tts，1 error。補齊後同批 392 tests 138.595 s 通過。沒有複製密鑰、音訊、人格私有原文、歷史或資料庫。這證明在已備環境可重現，不代表裸 clone 自帶模型與服務。

## 12/14 00:37–00:44　F06／F12 具名共同回顧

- 既有研究室個人稿與彙整可能引用不同論文。按已發布工作內各人實際引用的本期標記分組，來源 ID 去重，保留角色、原標記與跳轉。共同回顧限已參與者明確查詢，提供同工作已發布的具名摘要和引用關係，不暴露私人成長、搜尋角度、語音、未發布草稿或其他工作，不把彙整或僅檢索算成個人引用。個人問題仍讀本人作品。正式 c327571e 以新 Source 唯讀回放，兩人均定位正確，8 個不同來源，1 個共同、7 個只有一位引用。
- 首次隔離 UI 驗收選到整個清單第一筆而非被點的 S1.3，改為讀實際返回標記所在論文。00:42 session-179718014930625520000064932，Kuro 將「兩份個人稿」當單人回憶，因欠缺同伴資料而誤估共同篇數，Yuki 正確。縮小個人限定條件並補否定測試。相同原問題 session-179718020025890980000054788，gpt-6-luna 11.938 s、重疊 2.469 s、輸入 22,683、輸出 660 tokens，兩人均正確答共用 LSREP 和 EviMem、Yuki 單獨引用 STAM-ASR，Yuki 能分述兩人建議。UI 3 份來源共 5 個可點標記，S1.3 對應 arXiv 2609.16730，返回對照及原文段落通過。獨立備份、無正式資料寫入，co2 41 tests。

## 12/14 00:44–00:49　F11 真實 Git 重建

- 以 Git checkout-index 分別模擬 autocrlf=true 與 false，rd23 簽署的 33 個來源／工具鏈輸入分別有 25／5 個 byte digest 不同。限定 builder、frontend adapter、lockfile 的 LF，原始六個 Git blob 保持 -text。rd24 兩種 checkout 各 33/33 相同。Vite 輸出的 manifest 和 rd23 一樣。新增 builder --release，核對來源／工具鏈，僅在訊息完全相同時重用已提交的公開簽章，發布前後驗證。暫存建置和不可覆蓋的目錄移入，失敗不占用正式名稱。中斷後重試、偵測修改並保留現場、來源不符、無現成 bundle 的測試均通過。
- 預定提交 tree 11aaa967，index-deskQtA 單取 819 個檔案，以 Node v24.14.1、Vite 8.0.13、TypeScript 6.0.3 和相同依賴，git show 原始 commit 995c23c，重建 604ff5ef2dba24eb13b59ede08858e0f3d8db3d0796549b6bdfe98dc859e5bd6。releaseVerified=true，5 assets，無需另發私鑰。兩個 TypeScript 檢查通過。初次 K09 測試缺物理描述，補同 tree 6 個已追蹤的 Kuro JSON 後，Node 115/115。沒有提交生成檔或實機人聲。

## 12/14 00:50–00:52　正式雙角色一般啟動

- 第一批桌面 PySide 測試在第 35 項後因先建 QCoreApplication，後續需 QWidget 而中止。regression.py 對 Qt 測試在 offscreen 預先建立 QApplication，同順序 208 項 43.787 秒通過。原始碼、UI、測試與重建修復已提交 9b44878。驗證後用 git update-index 更新三個原有 CRLF 檔案的狀態，已逐檔證明和原 Git blob 內容相同。
- 00:51:11–00:51:46，Launcher 操作 009d176f、34.29 s，boot d027398750e1484c8e99f10887bfaf6c，Qt 26308、Conversation 61008、Pet 64372、Core 58192、Bridge 13540、Mail 15524。taskbar=false、revision 49b9ac7e34bc6e85、rd24、11/11 match、restartRequired=false。兩個 gpt-6-luna 各就緒，Kuro／Yuki 兩窗 visible、連線 ready、音訊閒置，兩人於重啟前、完成及穩定後 anchor 和 zoom 差為 0。保留各人現有的實際位置。Kuro MCP on、Yuki off，工作 owner ready。

## 12/14 00:55–01:07　F03／F09 研究回顧與時間範圍

- `long_memory.py` 用隔離 Memory Core 的真 grant 寫入 104 筆合成經歷。修正前僅詢問作者、共同研究或論文的中英日五題，每題竟讀到 12 筆個人經歷、10,091–10,118 字元，20.9–53.4 ms。回歸測試在改前重現 27 個失敗及 1 個錯誤，包含工作成果、自述、混合問題、跨日發表及日曆日期。現在進入 owner 前辨識主題與人稱，單問研究五題皆 0 筆、0 字元，混合提問命中指定活動 1 筆。明確只查個人經歷時不帶出研究。立即追問也不能把上題的個人 record 帶入研究。
- 明示「截至／為止／時点／as of」用當地日曆，先解析再截短檢索文字。歷史和當前聊天按實際訊息日期，另查工具回執時間，角色記憶依有效區間，研究同時檢查完稿與發表事件，較晚的成長內容不混入。明確但不存在的日子不退成不限時間。Memory Core 按事件時間查到隔日零時之前，狀態依 effective_at 讀取，仍採目前有效修訂和撤回。這與「重建當時已知的舊事實」不同，未對正式資料啟用任意歷史版本。單獨提到事件日期仍能討論後續。驗證保留當前原始對話及日文練習游標。
- 88 → 155 tests 通過。隔離時間線活動 3/4 更正為 3/6，更正後立即追問讀 v2，撤回後一般與指定引用皆 0。Qt 正式介面、WS、兩個 gpt-6-luna 與 History V2 合成授權同時使用，無「不要記憶」提示，兩人對照題皆先讀回 104 筆中 12 筆。用已完結工作副本回顧，未附個人時間線或合成活動記號。01:03 無日期重疊 2.437 秒、輸入 22,668／快取 19,587／輸出 624。01:06 加入發表日，模型入口直接解碼兩份 AGENT_NOTE_JSON，皆 3 篇、共同 2 篇。重疊 1.235 秒、輸入 22,704／快取 19,587／輸出 679。兩人均正確指出 LSREP、EviMem 為共同，STAM-ASR 僅 Yuki。合成資料留在隔離根目錄，未改正式 grant 或補寫舊紀錄。提交 7551069。自然語言的主題及日期辨識仍有限，指稱不明或範圍複合的問題應檢查來源。

## 12/14 01:08–01:21　F01／F11 發行、正式換版與還原複查

- 15 個本機提交的新增歷史物件已檢查 336 個 blobs，憑證樣式命中均為測試替身。發行範圍仍需在結尾重查。01:10 擴大回歸 779 項有 2 個發行測試錯誤。Windows 的 Python 測試用 patch.dict 還原環境變數時，原本的空值在 os.environ 中存在，原生子程序卻少了索引式 Git 配置值。重現 git cat-file 128，傳入完整現有 mapping 回到 0。a4463db 先修 Git 讀取，40 項過，整批 780 項還有 1 項失敗，Vite 套用 patch 也會使用 Git。b0dd3d6 將環境同樣傳給 Node，檢查實際建置子程序。
- rd26 指紋 `9c3b5481d142062b92b476e11030b1d3ae23e34bb52aeda4f0abca34ee97b520`。rd24 到 rd26 的五份 UI 資產及 manifest 位元相同，只有 owner-build.json 變動。與相依項共用、未含已建置資產的 826 檔 Git checkout-index 副本，公開簽章重建成功，兩套 TypeScript、115 項 Node 都過。原順序 bigFive 780 項 202.386 秒全過，含原生確認。既有 W7 的歷史指紋不作當前採用證據。rd25 隔離真實模型、Qt、共同研究與授權經歷重測雙人 3 篇/2 篇正確，未讀個人時間線，重疊 3.25 秒，22,704／22,698／881 input／cache／output。
- 01:19:29–01:20:02 受管操作 75bfd96b，33.26 秒，boot 371c60a828c84667a022dfc8cbf266d4、revision e71330aae1bf814f、Qt 55196、Conversation 60868、Bridge 27292、Core 55708、Pet 53076、Mail 6444。11/11 aligned、restartRequired=false，兩人在普通模式可見、已連線、位置縮放不變。兩個不同 client UID 都可受控，逐一透過原 tool-inventory 路由讀取。Kuro 發現 252，237 可呼叫、5 需確認、10 app_only。10 個服務已連，memory-core MCP 的 8 個唯讀 catalog 項未透過 mcp_servers.json 設定。Yuki 未啟用 MCP，原工具入口 409 mcp_unavailable。兩者的經歷由獨立的 History V2 授權控制，與是否載入一般 MCP 無關。正式 experience_probe 比對 4 個 grant 一致，4 次讀取均成功且首頁空。合成不存在收據的 404 為預期負例。未額外啟用或複製憑證。
- 01:21 依序獨立執行 --rehearse --archive 和 --rehearse --semantic。v3 共 260 成員，259 個來源逐 byte 相符，工作庫 4/16/48/8/19 工作、步驟、事件、命令、文獻證據，無成長或暫停，未啟動。副本 4/4 完成可讀。Core v5 11 個定義、generation 730、visible 362、operations 0、通知 audit 7，還原後首次及後續 100 次重掃新增 0。記憶 222 索引來源、24 episodes、24 向量、10 no_new_record（含前述 Yuki 測試），缺收據、待辦、孤兒事件與失敗皆零。兩個暫存根已清除。

## 12/14 01:22–01:33　F04／F05 身分切換與共用工具政策

- 01:23 以暫存 Qt、實際 WS 和單一服務的工具目錄重現。Kuro 選用單一 History MCP 後，換到停用 MCP 的 Yuki 仍看到「發現 1 · 可呼叫 1」，回 Kuro 也保留 37 個失效開關。舊開關停用，未發生越權呼叫。第一次另缺 AssistantSettings，補上隔離 Core API 和實際 owner，結束時設定 DB 未建立。
- `/launcher/tool-inventory` 的選用 settings_view 按目標連線回傳實載角色身分，分辨 disabled、unselected、unavailable、ready，未啟用的一般舊呼叫仍回 409。無 client 的獨立頁面不隱式改查主角色，服務更新途中 context、manager 或 executor 換掉會拒絕。Qt 同時驗 client 和 actor，原生核准與共用政策 writer 不變。角色切換先清除前人的工具列和歷史，再自動讀取。說明一般 Memory Core 工具和個人經歷的設定不同。
- rd27 `9474a3168555f825ca0a49c026cde6c1d229f519c89b3143aaa7d1d2885abb09`。先驗前端時仍是舊指紋，來源比對報 1 fail。更新後 53 個前端測試全部過，Python 90 與補測 25 通過。01:26 和 01:28 分別以 `--window --tools --history-tool --tool-window --memory` 及加 `--lag-inventory` 的簽署實際 Qt 視窗，三次分頁顯示 Kuro 1、Yuki 未啟用且僅列共用政策、Kuro 1。故意保留舊 getTools 回覆至 Yuki 清單已讀回才放行，收到一次預期 stale_completion，清單保持 Yuki。兩次皆零推理、零設定變更。提交 f662631，正式待換版。

## 12/14 01:30–01:42　F04／F05／F09 同題同時查工具

- 在隔離的真實 Host 和 Qt 通道中，臨時給兩位角色各自的 History stdio 工具。兩份合成對話的問題相同，識別章不同。以 `live_sessions.py --live --tools --history-tool --paired-history --rank --adoption` 測試。各次皆有兩個獨立 client、角色及工具執行回執，兩人均只答出自己的識別章。未啟用正式 Yuki 的一般 MCP。
- 原路徑即使已指定服務全名與工具全名，仍先查目錄，再由模型要求載入，然後呼叫、作答。初次改動只接受 service 及不帶額外搜尋詞的名字，模型把兩個名字都放入 query 或加上同義詞時仍要多問一次。改為同時具備完整服務及工具識別、所有詞都命中且僅有一個符合項，並有本回合允許的唯讀標註，才於下一次推理提供該 schema。保留其餘選擇，不會執行工具。明確 load、refresh、建議、同名多義、拒絕及需確認的操作仍走原路徑。
- 發現 stdio 的唯讀路徑未處理 readOnlyHint 與 destructiveHint 同時為真。兩例先驗出誤收及沿過期快照嘗試呼叫。統一清單、adapter、HTTP 與派送前判斷，矛盾工具不當作唯讀，也不能沿舊唯讀快照重送。修正後相關測試 42 項通過。631ef22、隔離腳本及彙總結果 3d1a865。

| 同一題兩人合計 | 模型請求 | input／cached／output tokens | 兩工具重疊秒 |
| --- | ---: | --- | ---: |
| 原行為 | 8 | 86,377／42,604／295 | 1.562 |
| 初次修正 | 8 | 86,718／42,774／308 | 1.953 |
| 第二次修正 | 6 | 64,808／63,340／248 | 2.844 |
| 重測 | 6 | 64,788／63,330／238 | 3.031 |
| 合併唯讀判斷後 | 6 | 64,336／46,641／233 | 2.406 |

第二次修正有一人本來就送出 query 加 load，重測及最後一次則兩人都只送 query 或 query 加 service，直接得到可用 schema。模型選擇與快取每次有差異，這是實測的請求與輸入量，不換算為固定加速比、成本或成功機率。

## 12/14 01:43　F11 介面由 Git 內容重建

從 3d1a865 的 Git 物件抽出包含桌面及驗收程式的 865 個檔案，沿用本機 Python 環境和前端 dependency。使用獨立目錄與 index，五個資產、releaseVerified、rd27 完整指紋均相符。Qt 和 Pet renderer 的兩個 TypeScript 檢查及 116 個 Node 測試通過。未將本機角色素材、產物和環境放入 Git。

## 12/14 01:45–01:46　rd27 正式採用

- bigFinal 共 797 項 Python 回歸，含 native review、權限切換、MCP 重新探索、各角色、工作、保存、語音、Core 和 Today，202.267 秒通過。與上一版的 791 項重疊，不累加。Qt 桌面操作、架構及維護指南 aad3d2d，保留本次開始前的產品方向及文件整理。
- 01:45:12–01:45:43 Launcher 對指定 boot 受管重啟，操作 0ee47483，31.60 秒。boot 7f16fe5c905d4218b2d5d48263865299，revision 793521601319f5fd，Qt 48932、Conversation 23420、Pet 44532、Core 36612、Bridge 2728、Mail 62604。一般桌面，11/11 match，rd27 9474a3168555，restartRequired=false。兩個 renderer 已就緒並連接，呈現可見，位置和縮放變化均 0，兩個 gpt-6-luna 分別對應 kuro 與 yuki。中央 Voice、Memory Core 未重啟。
- 逐一從正式的目標連線查 settings_view，actor 及 client 逐筆吻合。Kuro ready，252 項中 237 可呼叫、5 確認、10 app_only。Yuki disabled，0 項，舊 API 仍為 409。正式 Calendar 已同步，日文 40 項中 20 項 stale，英文連線成功 0 項且時效未知，OMI 可執行而維持停用。Mail 仍是 oauth_invalid_grant，最後一次嘗試時間維持 12/13 21:23:00，未因重啟重送。

## 12/14 01:46–01:56　E03／E05／E06／E08 三位研究員用兩種推理來源

- 將同一 Probe 的兩人固定斷言改成逐位對照作者、自身檢索和引用。以 `live_sessions.py --live --third --work --compare --rank --adoption` 從範例載入本地 Mira，題目為多角色記憶的來源歸屬、跨日推理和更正。只用公開題目、臨時三人名單和臨時工作庫。首輪 2e42765ce，兩人已完成 6 個步驟，Mira 兩次選題遇到 invalid_public_keywords。第二次保留欄位形狀，確認 focus 不是 ASCII。原檢查正確擋下不合規內容。未把中文原文、私人提示或金鑰送給開放搜尋。
- [Ollama 結構化輸出](https://docs.ollama.com/capabilities/structured-outputs) 在本機實測支援 JSON schema。規劃欄位的語法與公開關鍵字共用，仍保留敏感值及輸入檢查。第一次修正後能取 10 筆 arXiv 摘要，但本機稿件沒有引文而停下。實際同一批摘要作對照，分成「模型自行選取的來源編號、觀察」才取得可核對引文。現在每點都核對該作者取得的來源，不補猜標記，不憑輸出網址建立連結。缺欄、夾帶引文、外來編號、假網址及空內容均測試。保留一般雲端文字式引用檢查。
- 01:54 從相同工作身分續跑，只作 Mira 寫作和 Kuro 彙整。已完成 8 步逐項完全一致，10/10 完成。Mira 的三個原標記 S3.1、S3.8、S3.9 都能追到原文獻。Kuro 彙整列出三位作者，在文中指明 AirFL-Mem 的通訊衰落研究與本題無直接關聯，不能支持這個結論。這是單次有效互評，無法推論其他稿件沒有事實錯誤。
- 01:54–01:55 新工作 1080be70e 每一步僅啟動一次，三方規劃重疊 2.063 秒，三位分別取 arXiv、Crossref、arXiv 各十份摘要。兩次本機模型皆核對 digest 845dbda0ea48ed74，三人個別成長、退回、再還原也成功。三方檢索筆數含可能重複文獻。01:56 初次重開書目因驗收程式的區域變數覆蓋 server task，結束時報錯。修正後，`--window --third --mixed-papers --resume-work <原 session>` 以原工作庫獨立副本載入簽署 rd27。畫面三份個人稿及彙整可見，逐項點選本機稿三個來源，URL 各自符合研究庫，三次返回焦點正確，零推理、零 UI 錯誤。

## 12/14 01:56–02:00　E08 本機主責與長內容

- 加 `--local-lead`，讓本機模型當主責。舊路徑雖然回報完成，Mira 的 10 份摘要與彙整都只回報 2,050 input tokens。彙整沒有提到兩位同伴，個人稿也把不同研究寫成同一方向。此輪不計為品質驗收。
- 模型登錄的最大上下文 32,768，實際 /api/ps 顯示 4,096。相同 20,248 字元的材料在 [原生 API](https://docs.ollama.com/api/chat) 停止截斷後，4,096 明確 400，8,192 才能完整讀到 4,298 input tokens。[相容 API](https://docs.ollama.com/api/openai-compatibility) 本身沒有可逐次要求的上下文長度。只對已核實本機的 Ollama 結構化工作用原 client 呼叫原生介面，保留每次 /api/tags 本機驗證及禁止代理、重導。禁止截斷與滑動，核對完成原因，連線結果不明沿原工作對帳。未改服務設定、模型或帳戶權限。
- Mira YAML 示範 work_num_ctx 16,384，僅對該角色的工作請求生效，省略則用服務預設。01:59 /api/ps 真實值為 16,384。Qt 增加本機上下文不足及結構化結果不完整的說明，重新建置 rd28 `a67b6331c141fe0e13d8acf5dcb951a9d52c710c47a35c320bb8b29cf3554930`，待採用。

## 12/14 02:00–02:03　E05／E06／E08 本機主責驗收與復原

- 切換原生整體結果後，真實彙整輸入 5,095 tokens，但只有三則文獻結論，沒有比較其他成員。判為資料可讀、協作未驗。再按每份原稿建立結構欄位，每個欄位僅能選原作者實際引用的標記，還要有綜合比較、限制和下一步。標題取自實際角色設定，評議由本機模型產生。檢查拒絕跨人錯置、跳過同伴、缺少限制和偽造引用。
- 02:01 session-179718488907140680000062500，`--live --work --third --compare --local-lead --rank --adoption` 完成十步，每一步只啟動一次。主責 Mira 三次推理 input/output 各 420/55、3,776/392、4,064/811。彙整 875 字元，三位成員的評議共用到八個標記，保留各自署名，提出分開量測來源歸屬、跨日事件與更正採納。另啟 rd28 Qt 讀獨立副本，逐一核對本人稿 S1.1、S1.8、S1.10，網址及返回焦點正確，未再請求模型。兩次書目測試均未開啟遠端下載。
- 02:02 特意在暫存名單加 `--short-context`，將工作模型視窗設為 1,024，實際 Mira 個人稿因 model_local_context 被攔，沒有發布不完整答案。同伴工作不受影響。重新載入範例 16,384，`--resume-work session-179718492798645680000063288` 由新 Host 接續 e1b5436e6，先前 8 步全部相同。只多兩次本機推理 3,776/321、4,991/618，無額外雲端或文獻查詢。計畫與書目亦未重做。三人評議及判斷、限制、建議俱在，9 個標記可核對。只能證明此次資料有正確指向原始文獻，不保證每個模型判讀皆正確。
- 02:03 由待提交的 Git 樹 3dfe0936 在獨立目錄重建，rd28 簽章、5 項資產、兩個 TypeScript 檢查、116 個 Node 測試通過。

## 12/14 02:04–02:06　模型、發行與群聊回歸

- 新本機介面再驗三人群聊，先在個人對話輸入測試詞。工作重開後三位都能讀回前輪公開代號，提示不含個人詞，前輪數 1、當輪先前發言數依序 0、1、2。實際發言模型為兩個 gpt-6-luna 及本機 qwen2.5:7b。兩次 session-179718501755483270000059804、session-179718505570835620000000656。
- 本機端、個人稿與逐人評議、範例及驗收調整為 c8eb940。deskNative 800 項 Python 測試 192.491 秒全部通過，不含略過。發行檢查截至該次提交，遍歷歷史 432 個新增 Git 檔案物件，六筆符合 token 樣式的資料皆為測試替身。origin/main 仍在 83923e89。

## 12/14 02:06–02:09　rd28 正式 Qt 工具頁

- 02:06:09–02:06:45 Launcher 操作 7cc2abdf，35.4 s。boot b2470c6c028345ad96f0974fe727d9a8，revision 2c7aaa4025a049b3，Qt 63396、Conversation 53760、Pet 26580、Core 45716、Bridge 57644、Mail 39780，11 項匹配。兩位皆 ready、visible 及連線，位置和縮放未變。暫留 taskbar=true 供視窗檢查。
- 真實主視窗開啟設定，Kuro 可看見過往對話 1/1、專案工作區 63/63、OMI 市場資料 80/72，Memory Core 一般 MCP 未設定。點普通對話的 Yuki 再開工具頁，明列 Yuki／雪雪 未啟用 MCP，只有共用政策。返回 Kuro 原清單正確恢復。未按政策開關、未送訊息、未套用設定。另注意初次開助理設定的角色欄空白，手動切換角色後能顯示 Yuki 與 Kuro，須檢查首次載入。

## 12/14 02:09–02:15　F04／F05／F11 冷啟動與設定讀回

- 冷啟動時助理設定可能比第一個角色的連線更早讀取。當時還沒有可用角色清單。原先只在 confUid 改變時重讀，同一 UID 從離線變成已綁定不會觸發。補一個同 UID 初次連線測試，預期重讀 1 次，實收 0。現在對已連線的 client 和 context 變更也會重讀，過期回覆無法覆蓋。切換同一角色的 History 不重設設定及草稿。補齊測試橋接後，該組 16 項全過。
- 由 Git 內容重建 rd29，5 個發行資產、兩個 TypeScript 檢查與 117 項 Node 測試通過。簽署指紋 `03b26c67d83e0a805dbc2b914e7026bf28e50dd91bc8b84dedd215caf9ae2553`。隔離 Qt session-179718550362201740000022488 以 `--window --tools --history-tool --tool-window --memory --lag-inventory` 延後舊角色工具回覆，來回選取後顯示正確，未呼叫模型。最後一個程式提交 84d73f6，僅變更 Qt 前端補丁、簽署清單與回歸測試。
- 02:12:36–02:13:10 Launcher 23c6f63f，34.02 秒，boot 39a18dd1bb404399a65e6cbe6707a84a，revision 1b4ef078572b8729。Qt 23200、Conversation 42884、Pet 64724、Core 63216、Bridge 45600、Mail 10776。此輪 taskbar=true。02:15 核對正式 Qt 冷啟動，未切換角色即開設定，四欄分別為 Kuro／クロ、Desktop Agent Runtime、gpt-6-luna、普通。未點套用。

## 12/14 02:15–02:16　正式一般模式

- 確認工作、對話、播放、輸入及待確認狀態閒置後，02:15:24–02:15:58 受管操作 5b0cbc62，33.77 秒。boot 58eaeafc70b44a47873b6e9a823b5bdb，revision 1b4ef078572b8729。Qt 60364、Conversation 63412、Pet 63480、Core 1872、Bridge 15240、Mail 10556。已恢復 taskbar=false，ready、verified、restartRequired=false、adoption aligned 11/11、rd29。兩人均連線可見、播放器閒置，位置與縮放前後逐項相等。兩個 gpt-6-luna 的聲線分別為 kuro、yuki。沒有重啟中央 Voice 或 Memory Core。
- 再以實際對應的 client 查工具。Kuro 252 項，237 可呼叫、5 需確認、10 限應用。Yuki 未啟用 MCP，清單 0，舊入口 409。正式 Calendar synced，日文 40 筆中 20 筆過時，英文已連線 0 筆時效未知。OMI 維持停用。Mail 的 oauth_invalid_grant 最後一次嘗試仍為 12/13 21:23:00，Today 如實顯示不完整。
- rd29target 以 regression.py 執行 test_qt_owner_publish、test_qt_web_security、test_g2_tool_settings、test_qt_web_existing_window、test_agent_profiles、test_agent_workspace，84 項 23.112 秒通過。這些案例與上次 800 項有重疊。最後啟動只驗一般模式、呈現、身分、連線、來源與設定，未重做前述正式對話及研究。

## 12/14 02:16–02:17　還原與交付核對

- 兩次執行 foundation_rehearsal.py，分別驗封存與語意重建。v3 封存 260 個成員，259 份來源逐一一致，工作庫 4 份工作、16 步、48 事件、8 命令、19 份文獻證據相符，成長和暫停各 0。還原到臨時目錄，未啟用。副本的四份工作均為 completed，詳情皆可讀。
- Core schema 5、11 個定義、generation 730、visible 362、Google operations 0、通知稽核 7。還原後首次與再掃 100 次均未新增。記憶兩個 store、222 索引來源、24 episodes、24 向量、10 份 no_new_record，選中資料缺收據、待處理、失敗及孤立事件皆 0。沒有在正式資料上做還原或產生合成記憶。
- 02:17 會話與 Codex Bridge 的週額度均讀到 7%，依使用者指示停止新增實驗，整理 [Acceptance](Acceptance.md) 的六個情境、十二個問題、八組工作、風險、交付範圍和回退步驟。起點 main 83923e89，遠端核對仍是同一提交。中途 23 個提交至 84d73f6。最終一筆限 Plan.md、Progress.md、Acceptance.md。發送前檢查新增檔案物件、憑證樣式、語法、差異和文件連結。以一般 fast-forward 推送至 origin/main，完成依據為 `git rev-parse HEAD` 與 `git ls-remote --heads origin refs/heads/main` 同值。保留 AGENTS.md、治理 V2、K01 舊附件六項與 persona patch 共九項本機工作。

- 02:18 預檢 23 份 Markdown、293 處本機連結（含 5 個標題定位），無失效目標。中途 23 個提交新增 435 個 Git 檔案物件，6 筆憑證格式符合項均為測試替身。另檢查三份交付文件的 UTF-8、衝突標記、憑證與私人路徑樣式、空白差異，沒有符合項。送出前再檢查含最後一筆的全段歷史。
