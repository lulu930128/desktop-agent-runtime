# V01–V05 桌寵播放音量

## V01 基線
2026-12-10，使用者授權實作、隔離介面驗證、正式建置與閒置採用。main d0bbd98，開工已有 84 項。原機 .tmp/v01/status、baseline.json、before 與 private-state.json 保存開工差異基準、89 個候選檔原始位元（含舊 pin、整個已驗簽 Qt 包及 Pet renderer-dist）與本機狀態。舊包 92527faed0276cd59dd8a2aab397f267993e5c45dfee75be15cb56b96702446d。原 boot f5544c5f6d5d4664ba6db51916ccde5e，revision f744e4d214708613，Qt 31496、後端 111808、Pet 151004，Kuro idle，未選對話。舊狀態沒有播放偏好，播放器未設定音量。

沿 Pet 狀態、renderer、Qt owner 既有控制通道。試聽只取原機對應角色短句，禁止正式外放測試。正式 UI 無草稿讀回，已詢問是否有未送出內容。另以隔離 Qt 完成寬窄視窗驗證並留 PNG。

## V02–V03 實作中
舊 state 測試先紅（.tmp/v01/red），新增 50 預設、0 與恢復值後通過。Pet 實作單一 gain setter、bootstrap、即時控制、版本讀回、獨立試聽生命週期。Qt 經既有 Port、adapter、controller。使用者已確認閒置時可採用，正式未送出草稿無讀回，不能斷言為空。

初稿曾檢視參考 WAV 標頭，未播放或複製，已移除該路徑。devtools/prepare_voice_previews.py 經既有中央 synthesize 預製同一句日文，速度 1.2。原機 local_state/voice-preview 下 yuki 3.240 秒 SHA256 193ec07285875137d08adfcc212f36bf2d6afce36c2ac66b66ebaa42e07dbf81，kuro 3.720 秒 02ad25dff6a75cc4889031810a64faa86dbc9c71809e65b323e6deade29f3454，均排除版控。已讀回 Kuro 就緒。試聽指令只讀本機合成檔，無須等待合成或播完。尚待隔離回歸、建置與正式採用。

## V03–V04 已建置，尚未重啟

- Pet 的 state.js 保存共用 volume/restore，暫存後原子替換。main.js、main-process/{control-server,playback}.js 透過原 /command、IPC、/status 管理 instance、revision、套用與落盤。若 IPC 未送達，讀回只補目前音量。若回包遺失但 renderer 已套用，讀回直接對齊版本。兩者均不自動重播或重送儲存。renderer/src 下 main.ts、env.d.ts、backend/backend-client.ts 在 connect 前載入，對現有與下一段 Audio 同步套值。試聽與聊天互斥，獨立處理 starting/playing/failed/停止，無聊天 ACK。切角採 Launcher 驗證過的 local-model-set presentation，Qt 另核對正式 UID、voice_id、閒置與映射。
- Qt controller、adapter、protocol 保留身分及參數驗證，播放逾時回未知，可再查 Pet，不占聊天 mutation fence。owner-presentation.ts/css 分開合併音量與排隊停止，失敗讀回，完成手勢才存。沿既有 work-panel-history.patch 保留語音頁滑桿 DOM，只替換原感知組。原始 Git panel 未改。devtools/prepare_voice_previews.py 與 docs/central-voice-runtime.md 提供重建命令。
- 專案 Python 以 PYTHONPATH=.;tests;Open-LLM-VTuber/src;Open-LLM-VTuber、QT_QPA_PLATFORM=offscreen 執行 -B -m unittest test_playback_volume test_chat_speech_settings_qt test_qt_web_candidate test_qt_web_transport test_qt_web_security test_g6_pet_boundary test_pet_lifecycle，81 通過，exit 0。含逾時後讀回、停止、聊天、原未知鎖仍有效、錯角與離線。node --test tests/{playback_volume,g6_pet_shell,pet_capabilities,multilingual_speech_frontend,qt_web_frontend}.test.cjs tests/pet_command_geometry.test.mjs（列舉展開）59 通過，0 skip，exit 0。含雙向切角只收 local-model-set、假音訊失敗、重複按、遺失命令或回包、0 重開、儲存失敗與分段 ACK。輸出見 .tmp/v01/{python,node}.log。
- Qt 前端 tsc --noEmit、Pet 四檔 node --check、npm run check:renderer、npm run build:renderer 均成功。Vite 既有非 module Cubism script 警告，產物仍帶本機 script。Pet 正式路徑 renderer-dist/assets/pet-BBBf_rfS.js。python -B tests/playback_volume_media.py 以隔離 headless Chromium、靜音開關及全零 WAV 載入同包，模擬 preload/WS，實際 HTMLAudio 試聽開始/自然結束/停止、切角、重載首句 0.73、播中及下一段 0、四筆分段與唯一 frontend-playback-complete 通過。未播放真人聲音。
- 原 build_owner_bundle.py --output 與 --verify --output（各自新的 .runtime/volume-*.json）核對 Git lineage、5 資產、簽章，經 VerifiedOwnerBundle.load 後只換 qt_web_release.py pin 至 ba7a65de6e2b7e0a6474a40790adb2b29877babeed6825e526ab4a86685be6b3。舊 bundle 保留。
- 專案 Python -B tests/playback_volume_surface.py，以簽章包、真 Qt Port 與假 Pet，29 檢查全過。初次 WebEngine 旗標被既有 guard 拒絕，已移除，保持校驗。離屏 GPU 截圖空白改 Qt software，仍有 GPU 診斷，已目視兩張有效圖。修正元素序列化空物件的測試誤判。原生 range 內部接管 capture，外層 hasPointerCapture 不代表實際拖動，改驗 got、未 lost、焦點、移出滑桿 42px 後持續改值。跨兩次真 onState 刷新 57→81，放開只存一次，延遲儲存中立即停止成功。鍵盤至 80，連續 100 個輸入只存末值 100，靜音及恢復、失敗重試與朗讀獨立保存均通過。結果 .tmp/volume-surface-1796903044565883100/Result.json。寬 1100、窄 820。完整 [離屏預覽](volume-preview.png) SHA256 73009e83dde356d850dc522e2d4ccb0c9733c2faa48e4ea25ed37f754653eab2，OFFLINE 和 Core 狀態均為隔離資料。

## V04 局部回退與 V05 採用前

原機排除版控的 local_state/rollback/playback-20261210/ 保留 before、after、source.diff 和 files.json（SHA256 550f2e015977079315a1b21f75f09de36c0b51c6942969f38658fafc7d71bf82）。以開工工作樹比對，含舊版 dirty controller、adapter、兩個完整簽章包、pin 和 Pet 產物。54 檔核對，25 檔變動。隔離 reverse → forward → reverse dry-run 均通過，正式樹 reverse dry-run 通過。限定檔案 git diff --check exit 0。回退不覆蓋整份使用者狀態，不刪不可變包、採用紀錄、截圖或原機合成檔。

於 repo 根目錄執行下列檢查。確需回退時先核對閒置、無未送出工作並保存 boot，再執行最後兩行。雜湊不符會停止，需人工合併。重新前進時以 forward 取代 reverse 並重新核對當時 boot。兩方向都要核實原 operation 終態、簽章、PID、revision、checks 與 handshake。

```powershell
$py = '.\envs\kuro-llm310\python.exe'
$restore = 'local_state\rollback\playback-20261210\restore.py'
& $py -B $restore rehearse
& $py -B $restore reverse
$boot = (.\kuro.cmd status --json | ConvertFrom-Json).boot
& $py -B $restore reverse --apply
if ($LASTEXITCODE -eq 0) { .\kuro.cmd restart --expected-boot $boot --json }
```

採用前 .tmp/v01/check.before、identity.before 確認原 boot、舊版、restartRequired=true、5 checks、4 chat、前一 operation 已有 restarted 收據。後端 idle，無選取 history、無切換，Pet idle、無拖動/縮放、麥克風鏡頭螢幕關閉。Launcher playback 欄為 unknown，另以 Pet 與後端同時觀察。沒有觀察到進行中工作。當時 CLI 回報 visible=true，未核實 Windows 原生視窗，未送出草稿不可觀測。使用者已授權依閒置狀態採用。Voice 34284 Kuro available。下一步僅送一次原 boot restart，核對 .tmp/v01/restart.json，不重送。

## V05 第一次載入（2026-12-10 19:48 台北，桌面採用結論已撤回）

**當時後端與 Pet 已載入，Qt 誤用離屏平台，桌面採用失敗。** 下列 50% 是當時測試結束值。最新正式修復與音量見末節。

- 送出前再次跑 .tmp/v01/verify.py before，核對原 boot、閒置、角色、前次終態和進程。只執行一次 `kuro.cmd restart --expected-boot f5544c5f6d5d4664ba6db51916ccde5e --json`。原 operation bd4d2c930af54156b7e1158427b4dd4e 回 restarted，exit 0，見 .tmp/v01/restart.json。狀態中的 last.start scheduled 是同 ID 的內部啟動紀錄。獨立 status 與 verify.py after 核對新 boot 5a0bf9a729ef498c83aab8f6c7caaca7、Qt 113268、後端 103752、Pet 131220、revision 05e59b43f02a33a0 等於磁碟，ready/verified、restartRequired=false、5/5 checks、4/4 chat 含 handshake，無未知 owner。
- Qt 簽章包已裝至 assets/qt-owner，pin 與離屏測試一致。launcher_qt.py 啟動驗簽、revision 與 ready 僅支持程式版本及健康判斷，不能證明原生視窗或托盤可用。CLI 啟動丟棄 stdout，無獨立進程內 fingerprint 端點。Pet /status 直接回報執行中 asset pet-BBBf_rfS.js、kuro_01、connected、idle。Launcher 通用 playback 欄仍是 unknown，音量採專用 Pet renderer.playback 讀回。
- .tmp/v01/control.py 用正式 protocol.validate、QtLauncherController.pet_playback、Pet /command、/status、IPC 與 pet-shell-state.json 交叉驗證。全程同 instance。revision 0 預設 50，1 暫調 0（persisted=false、磁碟仍 50），2 儲存 0（磁碟 0、恢復 50），3 恢復並儲存 50（applied、persisted）。其餘 shell 欄位與開工前一致。全程無正在播放的元素，audioVolume=null。未在正式端點觸發試聽。見 control.log。
- 原中央 Voice 18890 PID 34284 未換，Kuro available、lastInference passed。兩份本機合成檔雜湊重核，git check-ignore 命中。正式 /launcher/status 兩端 Kuro，active/default 與 disk R7 digest 30a1794495bd7d4743acef0c2f8e1b6e0e2ef194cb16feec3450950b21bfe1d4 相同。只讀 POST /launcher/tool-inventory 前後均為 services 11、工具 229、model_exposed 219、allowed 214，欄位摘要 fba7df4de2b9938dd772，policy_digest 4155a0ec99d176dcc5a4aea4d29e466e34ecce11011c8292ac61adf18c24dabc。未派送業務工具。
- .tmp/m5_owner_readback.py 同算法，identity.before / identity.after 比對無差異（歷史及記憶摘要列）。Kuro 歷史 34，內容摘要 3a4ff37e7a1abffd，記憶 6、79d6b91544b10d43。yumi_01 歷史 108、da05edbe1c5cb5ee，無記憶檔。yuki_01 沒有新增資料。未選對話、角色及服裝不變。
- 重新檢查回退雜湊通過。工作樹 84 → 104 項，既有修改上的局部差異另見 source.diff。未 stage、commit 或 push。未操作正式視窗、切角、對話、麥克風、Windows 音量或其他程式音量，未重啟中央語音或 MCP。正式 UI 操作、兩角實際外放和耳聽未驗。原機合成檔若缺失，按 docs/central-voice-runtime.md 重建。


## V05 更正與 Windows 正式載入（2026-12-10 約 20:00 台北）

**已修復離屏啟動，Windows 已註冊 Kuro 托盤圖示，面板曾完整顯示。後續讀回為最小化並隱藏。** 本輪只做既有 Launcher 操作、唯讀核對與本文件更正。沒有改產品、重建、調音、操作桌面、聊天或外放。

### 原因

我在第一次正式 restart 沿用了測試命令的環境，含 QT_QPA_PLATFORM=offscreen 與測試 PYTHONPATH。kuro_launcher/cli.py 的 spawn 繼承這些變數。舊 boot 5a0bf9a729ef498c83aab8f6c7caaca7，Session 1、Qt PID 113268 實載 qoffscreen.dll，沒有 qwindows.dll。CLI 回 HWND 1、visible=true。qt_control.py 的 winId 和 Qt 內部可見狀態在離屏環境也能有值。我先前據此判定桌面採用完成有誤。原簽章、隔離測試、Pet 音量和服務資料的證據仍有效。

### 本次操作與回讀

- 新 PowerShell 查無 QT、QML、PYTHONPATH、PYTHONHOME 測試覆寫。只在本次啟動 process 指定 QT_QPA_PLATFORM=windows。未改使用者或機器環境。原 owner、boot、DLL、閒置再次核對，無選取對話、切角、收音、擷取、播音或 Pet 操作。原音量與恢復值皆 50。
- 僅一次 `kuro.cmd restart --expected-boot 5a0bf9a729ef498c83aab8f6c7caaca7 --json`。operation 4719d4743dd14dc8adf0c3b74fd732ff，啟動中曾為 unverified_profile，跟同一操作至 restarted、exit 0。新 boot 463b731badbd4ccab1331f6d1824c082，Session 1，Qt 55900、後端 134812、Pet 133776。ready/verified，5/5 checks、4/4 chat 含 handshake，restartRequired=false。revision 與磁碟同為 05e59b43f02a33a0。原簽章包 ba7a65de…685be6b3 再驗成功。
- 新 Qt 實載 qwindows.dll，未載入 qoffscreen.dll。呼叫 show 前，以 Launcher 自家 HWND 52956512 核對 IsWindow=1、GetWindowThreadProcessId 回 PID 55900 / TID 17864、IsWindowVisible=1、IsIconic=0、DWM cloaked=0。矩形 (590,290,1970,1150) 完整落在 (0,0,2560,1440) 螢幕與工作區，交集 1,186,800 平方像素。
- 僅一次 `kuro.cmd show --json`，operation d79808d3da4b4874beb942cf781b8579 回 shown、exit 0，同 boot、PID、HWND，visible=true。19:59:33 再讀同 HWND 仍有效，但 CLI visible=false、IsWindowVisible=0、IsIconic=1。符合產品最小化收至托盤的行為，觸發者未知。未再送 show，未驗前景焦點或持續可見。
- 依 [Qt 6.11.1 Windows 托盤實作](https://github.com/qt/qtbase/blob/v6.11.1/src/plugins/platforms/windows/qwindowssystemtrayicon.cpp) 的識別方式，只列舉該 Launcher GUI thread 並核對 PID、類別 Qt6111TrayIconMessageWindowClass、名稱 QTrayIconMessageWindow。以通知 HWND 23201914、uID 0 查 [Shell_NotifyIconGetRect](https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shell_notifyicongetrect)，顯示及隱藏時皆回 S_OK，矩形 (2175,1438,2207,1486)。這證實 Shell 有該註冊。矩形跨過螢幕下緣，未核實圖示是否常駐可見、位於溢位區或實際像素。沒有操作 Explorer。
- Pet 執行 pet-BBBf_rfS.js。剛啟動讀回 50/50、revision 0，19:59:50 讀回 20/20、revision 16、applied=true、persisted=true。保留目前值，不推定變更來源。中央 Voice PID 34284 未變，Kuro available、passed。正式 kuro_01 / kuro，兩角色連線端 qt-primary、pet-presentation 俱在。R7 active/default/磁碟摘要同上。唯讀 tool-inventory 回 K01 services 11、229/219/214，欄位與 policy 摘要均與前次相同。

### 後續正式採用條件

1. 離屏測試環境只給測試子行程。正式命令另開乾淨 process，檢查 QPA、Qt Quick、WebEngine、插件路徑和 PYTHONPATH，排除測試覆寫後才交 Launcher。不可直接沿用測試命令前綴。Windows 可於該次命令明訂 windows 平台。
2. 先核對互動 session、owner、boot 和閒置，再沿單一 operation 到終態。遇未知先讀回，不重送。版本、服務健康、桌面分開記錄。
3. 桌面驗收應核對新 PID 實載 qwindows.dll 且無 qoffscreen.dll。顯示時核對同 boot/原生 HWND、PID、可見、非最小化及螢幕交集。托盤另以正確 Qt 版本及自家通知視窗識別查 Shell。分列註冊、當時可見、後續狀態及未驗項。不得單靠 visible、ready 或離屏截圖宣稱正式桌面可用。
