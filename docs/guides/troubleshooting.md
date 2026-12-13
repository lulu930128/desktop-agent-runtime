# 故障排查與本機資料

先確認 checkout、settings、啟動入口與 listener 身分，再決定是否重啟。不要預設清空資料、停止所有 Python／Electron 或切換舊 port。

| 現象 | 檢查與處理 |
| --- | --- |
| Pet renderer build missing | 檢查 `pet-electron/renderer-dist/index.html`，於該專案執行 `npm run build:renderer`。 |
| 找不到 Python | 確認 `envs/kuro-llm310`；clone 不包含環境，勿改指向未知 interpreter。 |
| 面板可見但不能對話 | 開啟「設定 → 診斷」查看對話服務原因，再按「重試啟動對話」。Shell 可見不代表 backend ready。 |
| 一個桌寵看不到 | 先看角色列上的顯隱狀態，檢查是否與另一位重疊。用桌寵選單並排，或在診斷頁找回位置。若模型載入失敗，先核對該角色的設定與資產。 |
| 個別角色無法對話 | 確認角色列有無設定錯誤、是否暫停，到「研究室」的「角色與成長」檢查。純本地角色須確認 loopback 上確實安裝指定模型，不能改用雲端冒充。 |
| 工作或工具逾時 | 先從原工作查看已完成的步驟和來源。若有「查原回執」，用原編號查回，結果未知時勿新建同一個有副作用的動作。 |
| 郵件顯示需要重新授權 | 由信箱持有人在原帳戶流程恢復授權。重啟服務不會修復已失效的 grant。保留最後成功時間，勿以空清單推論沒有新郵件。 |
| 點擊或拖曳桌寵時，影片區變黑，移開後恢復 | Windows 版桌寵使用 Electron `type: "toolbar"`，避免 Chromium 將跨螢幕透明視窗判成整片遮蔽物。檢查 Pet 原生視窗的 `WS_EX_TOOLWINDOW`（`0x80`）在滑鼠穿透與拖曳時是否都存在。更新 Electron 後，用持續播放的影片測試移入、按住、拖曳與移開，並確認桌寵仍置頂、透明區仍可點穿。 |
| 桌寵拖曳或滑鼠穿透 | 滑鼠穿透預設關閉並保存選擇；角色本體可拖曳，透明區仍穿透。拖曳／縮放後保留使用者位置；啟動或螢幕配置改變時，只對缺少可操作可見區域的模型做一次恢復。 |
| 顯示新版待載入 | 儲存未送出的草稿後，於診斷頁按「重新啟動 Kuro」並確認；只重建 Kuro 擁有的服務，共用中央語音保持執行。 |
| 有文字但無聲音 | 檢查 Bridge、中央服務與 voice mapping；health 不代表推論或播放成功。 |
| 關閉後程序仍在 | Qt 隱藏到 tray 是正常行為；診斷頁可明確停止對話服務，停止後不會自動恢復。明確 Quit 由 Qt 管理。 |
| Port 被占用 | 核對 PID、process 路徑與 service identity，不停止未知或共用服務。 |
| Today 空白或過期 | 看 source status、最後成功時間與錯誤；無資料不等於零事項。 |
| 工具 confirmation 被拒絕 | 查當前 executor policy、Owner 回執、支援的確認路徑與錯誤原因；既有有效授權可直接執行，未授權不以 allow 繞過。 |

G8 歷史隔離 Electron smoke 曾出現 renderer launch-failed (49)／GPU -1073741515。12 月已有局部正式 Pet 試聽／動作採用證據；遇相同症狀應依現行 Runtime、build 與實際錯誤定位，不能假定仍是同一根因，亦不藉關閉 sandbox 或修改 ACL 把失敗改標 PASS。

## 唯讀診斷

以下為預設 port，實際以 settings 為準：

```powershell
.\kuro.cmd status --json
Invoke-RestMethod http://127.0.0.1:23567/status
netstat -ano | Select-String ':1188|:18890|:23456|:23567|:23569'
```

用 PID 再確認 process；HTTP 200 不能證明 source identity。`:23568` 沒有 canonical listener，`/briefing` 已退役。Core token 不可貼到 renderer、issue 或截圖。

Pet `/status.capabilities.pet` 只回報本地 renderer／model 狀態；Launcher diagnostics 由 Qt controller 自行提供。自動恢復有次數與等待上限，達上限後保留原因，由使用者手動重試。中央語音健康檢查不合成音訊；語音失敗時保留文字，不會因等待不存在的播放回覆而卡住回合。

中央語音的登入啟動與程序恢復由語音工作區的 `scripts/voice_supervisor.py` 負責；可在該工作區執行 `scripts/install-autostart.ps1` 建立目前使用者的啟動捷徑。Kuro 不停止或接管共用語音 gateway。

## 資料與回復

| 資料 | Owner／位置 |
| --- | --- |
| Launcher 診斷 | `launcher_logs/` |
| 對話／記憶 | Conversation runtime 的 history／memory 設定，核對實際載入路徑 |
| Pet state | Electron userData 的 pet-shell-state.json；舊 briefing-store.json 是未刪除的私人歷史資料，不再是 production truth |
| 生成設定 | `Open-LLM-VTuber/conf.launcher_runtime.yaml`，由 Launcher 生成 |
| 模型與私人 reference | 獨立中央語音工作區 |

Core schema v5、備份及還原契約見 [CorePersistence](../architecture/CorePersistence.md)，中央經歷與收據見 [PersonalExperience](../architecture/PersonalExperience.md)。12/12 基礎修復已在隔離環境驗新版 memory backup／restore，不能據此宣稱正式跨元件一鍵還原。搬機或清理前盤點 owner 與路徑，停止相關 writer 後保留副本；SQLite 要使用一致性備份方式，不能承諾複製單一檔案已涵蓋全部 state。公開診斷先遮蔽私人內容。

詳見[現況架構](../architecture/RuntimeArchitecture.md)與[中央語音服務](../central-voice-runtime.md)。
