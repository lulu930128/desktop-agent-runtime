# 自主生活 v2 正式採用

2026-12-17 01:47 Asia/Taipei · [隔離驗收](LifeAcceptance.md) · [設定與回退](../../guides/PrivateActivity.md) · [正式工作台](https://lululab-site.vercel.app/workspace/ai)

本次追加授權涵蓋桌面及網站採用，明選兩角 GPT-6.3 Astra、模型預設推理強度、下一個基礎點開始，Yuki 原有每日工作轉入。先前隔離驗收紀錄中的正式狀態為切換前快照。

## 採用與讀回

- Launcher 以原 boot 提交一次 restart，操作 a688210a150b443989cdb851a22de39e。Qt 25404 → 18636，Conversation Host 47816 → 53084。獨立 status 複查 ready / verified、adoption aligned、restartRequired=false、五項檢查及聊天握手正常，兩角與 Pet 均 ready。Qt 實載 a81ec857f97ea17e9c0419b8b71bd8fbf28080abe5a50db9fdc17a38036ae02c 與[簽章驗證](LifeRelease.json)一致。Launcher 同時採用工作樹當下已變動的 Core、Bridge、profiles 與 tools。
- 經私人站原有 desktop 適配器讀取正式 Host，兩角都可選 gpt-6.3-astra。按 actor 各做一次 lifePreview、lifeSave、依原 operation 讀 receipt 並再讀 life。Kuro 操作 34ce9bf0d6964868a12216bd12d704b6，Yuki 操作 c007f9719ab14883b145bfd7f4196b5b。兩角皆版本 1、enabled、thinking=default，沒有全域或個別暫停。時間為 Asia/Taipei 08:00 含至 23:00 不含，09:00、14:00、20:00。每日每角 100,000 tokens 軟額度，90 分鐘只觀察。
- 唯讀核對工作庫，兩角各只有一個有效 explore，皆 queued 於 2026-12-17 09:00。Yuki 原每日 00:50 工作 cancelled，原系列延續，已保存可回復的原排程。未提前喚醒，查核時自主用量為 0。
- Gateway 使用原監督程式。初次 StopIdle 遇到活動連線而拒絕，等待閒置後正常換版。Node 62000 → 28136，WatchActive、Enabled、Running、FunnelRoute 與 TailscaleOnline 皆 true，Maintenance=false，Local=healthy。原始探針通過，另經 43971 正式簽章讀取兩角 life，核對設定版本、模型、時間、啟用狀態與轉接。
- 新 Gateway 快照 007d18d355fd5f8f3693cfa5f4ba77d8642d5520bec562cc603990a7335b8418，只改 agent-actions.mjs。前版 32c32f4d649f6c390c4beefec39cd4df17a072b93f713d19b70d63b0c5e80d9f 留存。

## 網站

私人站清單核對 290 個來源。正式 manifest 為 596f8faaa3eb3bb835066b68c27960f535b6c330b78f17c89b3c45d9a3d78573。候選部署核對專案、production READY 與工作台動態資產後，再次確認原 alias 並提升。正式 alias 讀回 dpl_EiqMHC2bDFjmMNANGqryX8dBZJ6K，前版 dpl_AgoSDF2fsSFg2ZLAsNcKP4WxirCm。首頁、工作台、六區及匿名 session HTTP 200。正式工作台動態載入 06xdm.iczaq18.js，包含 lf-settings、lifeSave、lifePreview 與 lifeControl。正確登入路徑 auth/login 回 302 到 accounts.google.com，未跟隨授權。無 Cookie 帶正式 Origin 的 call 和 auth/renew 均回 401 LOGIN，缺 nonce 的 diagnostics 回 400。公開展示輸出 154 檔與 GitHub main ab1b47c5674b4d255c0e35412758da9cf5db8d08 完全一致，無推送。

## 01:54 更新 · 移除舊排程回復

本節取代初次採用的回復操作。Qt 與私人站均移除「回復原排程」，Host 和 Gateway 不再接受 rollback。轉入後保留歷史紀錄，停用不會復活舊排程。一般暫停與恢復、手動工作仍可使用。

正式換版前後經簽章讀回，兩角當下均為版本 2、GPT-6.1 Terra、medium。工作 ID、09:00 喚醒時間、模型、用量及完整設定一致。Qt 實載 0f2c8122334c36653e29fa5573e2ed16bdf095006adc7709575930651020ac65，兩角與 Pet 均 ready。Gateway 7fc6fd4f07ecbcae92eaa74d65aeda2082aae2c4bdb856ac2997a757c8c019f7 健康。Vercel 正式站 dpl_2w2pkzx1jUzyR9oaZatENjykQAwF 為 READY，動態載入 07hsg-udas5f~.js 已確認移除舊指令。公開展示 154 檔無差異。Python 48、Gateway 23、桌機與手機 4、Qt 6 項隔離檢查通過。未代登入正式網站。

## 限制與回退

尚未代登入 Google 或操作使用者的私人瀏覽器。正式 09:00 首輪、真實推理計費、跨日及長期行為待實際發生。若需停止自主生活，請逐角停用並核對排程及未決回執。保留最新角色資料。程式回退依原 Launcher、Gateway 與 Vercel 的版本切換流程分別處理，單獨回退網站不會停止後端活動。
