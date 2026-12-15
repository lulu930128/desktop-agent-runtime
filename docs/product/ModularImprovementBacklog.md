# Kuro 模組化改善清單

> 2026-12-14｜以下整理既有能力及尚待驗證的問題。[本輪驗收](../agent-runs/kuro-agent-foundation-autonomy-20261213/Acceptance.md) 區分正式雙角色、隔離的真實服務與測試替身。原始量測及失敗保存在 [Progress](../agent-runs/kuro-agent-foundation-autonomy-20261213/Progress.md)。

產品方向見 [Vision](ProductVision.md)、[Roadmap](Roadmap.md)、[QualityBar](QualityBar.md)。原 292 行改善清單的修改前完整副本保留於本機 `local_state/governance-v2-doc-backup-20261213/docs__product__ModularImprovementBacklog.md.bak`，保留原有 WIP 與全部歷史資訊。

## K01 工具使用與能力整合

- 已有動態工具探索、相同連線重用、參數保留、來源分流、業務收據、超大檔分頁與 Workspace 同權限採用等修復及分層驗證；不能將所有工具或通用 confirmation 視為正式 E2E 已完成。
- 已驗 Kuro 自然語句查原 Workspace 寫入回執，跨連線及重開後仍只有一筆寫入。另有真實 MCP 讀取、多步驟探索和重複 discovery 修復。後續逐一檢查各 domain 變更 schema、取消、拒絕和未知操作查回的契約。TW 全市場 freshness 曾在 OMI transport 約 90 秒逾時，需由原 owner 查明。
- 證據：[K01 工作紀錄](../agent-runs/kuro-k01-workspace-20261209/)、[MCP Host 驗收資料](../agent-runs/kuro-k01-mcp-host-20261210/)、[基礎修復](../agent-runs/kuro-foundation-20261212/Progress.md)。

## K02 長期記憶正式採用

- 已有跨對話／角色／專案、混合索引、版本、形成及回填機制；中央經歷與 grant／收據依 [PersonalExperience](../architecture/PersonalExperience.md)。
- 正式 grant、形成待辦及收據已有讀回。已用隔離的真實 Memory Core 完成 Kuro 接收、Yuki 依授權讀取、更正、撤回及重新讀回。待自然發生的正式新經歷驗證端到端，不補造個人紀錄。
- 持續評估混合問題中的角色工作、使用者經歷和個人觀點。研究室具名引用和個人稿分開，單問研究不應讀整頁個人時間線。[較早證據](../agent-runs/kuro-long-term-companion-20261125/Evidence.md)。

## K03 記憶品質與效率

- 公開 LoCoMo 的 [檢索結果](../agent-runs/kuro-agent-foundation-autonomy-20261213/RetrievalWindows.json) 要與自然繁中及日文經歷分開評估。仍需改善多跳完整證據、長距離關係和精確度，同時控制重排延遲。
- History 已有追加意圖與配對復原，完成 100／1,000／10,000 則量測。持續追蹤長會話冷啟動、全文及向量索引成本、跨檔中斷，特別是多來源同時改動時的恢復。
- 證據：[記憶評估](../agent-runs/kuro-long-term-companion-20261125/Evidence.md)、[基礎修復](../agent-runs/kuro-foundation-20261212/Progress.md)。

## K04 人格與互動表達

- [Kuro 和 Yuki](../guides/DesktopAgents.md) 已同時顯示並各自對話、發聲、工作。可分工查公開文獻、交接及回顧共同成果，授權工作能形成個別成長版本。
- Mira 以本機模型隔離測到三人並行、群聊、參與及主持公開研究，未裝到正式桌面。後續評估第三套實體角色素材、跨日表達偏好、成長版本品質與長期人格一致性。
- 證據：[人格實作紀錄](../agent-runs/kuro-persona-architecture-20261210/Progress.md)。

## K05 Google Calendar／跨端行程

- Google Calendar 為同步事件 owner；Core 保留本機專用 Schedule、完成／略過及本機工作。schema v5 已有正式升級、OAuth 及唯讀議程證據。
- 本輪讀回正式同步與 schema、稽核及隔離還原。跨端新增、修改、取消和手機反向驗收仍需有效操作授權及原回執。
- [Calendar 決策](GoogleCalendarIntegration.md)、[12/09 驗收](../agent-runs/kuro-google-calendar-20261209/Acceptance.md)、[CorePersistence](../architecture/CorePersistence.md)。

## K06 OMI 主動市場資訊

- Core 已沿 K01 與 OMI 的 canonical 契約讀取快取觀測，隔離 Core 實連 OMI 可判讀 partial／stale。正式設定維持停用，不能將缺少觀測解讀成市場沒有變化。
- 若日後啟用，核對時效、原始來源、資料涵蓋和提醒價值。OMI 負責分析與資料，桌面不持有交易權限。

## K07 主動工作管理／Attention

- Schedule 與 Today 保留各來源 owner。研究室已有持久工作、到期續跑、暫停、取消、署名交接、未讀成果及無新資料時的安靜檢查。已用同一工作跨過午夜並從新程序續跑。
- 後續驗證跨多週的實際關注價值、重複內容、使用者回饋與來源品質，避免靠固定頻率製造提醒。

## K08 Mail／學習／新聞工作整合

- 已修正 Today 長資料截斷、分頁和來源狀態。日文 Hub 有資料但時效需核對，英文 Hub 空清單與時效未知分開呈現。Mail 授權失效時等待授權狀態改變，待帳戶持有人恢復後再核對收件及通知。
- 公開論文已接通 arXiv、OpenAlex、Crossref。新聞與其他來源依原 owner 及明確用途擴充。

## K09 語音／Live2D

- 12/15 [中央聲線控制正式驗收](../agent-runs/kuro-central-voice-controls-20261215/Acceptance.md) 已串接雙角色設定、草稿試聽、V3 合成回條與 Pet ACK。舊設定保留原速度。正式 GPU 同稿量測中 Yuki 固定種子未逐樣本重現，Kuro 一組聯合取樣異常延長，仍需聽評音質、重音、完整性及長句。

- 12/13 [語音管線 V3](../agent-runs/kuro-speech-pipeline-v3-20261213/Progress.md) 採同輪精簡口語、舊版格式降級與無工具純口語救援。已用隔離 Qt Chat 與正式 Pet 核對播放及 History。後續觀察正式主視窗自然回合的失聲率、跨語言事實與限制、長答摘要及非日語聲線驗證。

- 12/12 有八種語音情緒、聆聽／思考及細部動作 source／採用紀錄；正式試聽 joy 有讀回，其餘不能據此推定全數實機驗收。
- 正式雙角色已測輪流播放、中斷、回執與嘴型取樣。持續檢查自然模型選情緒、日文發音、不同聲線的聽感、合成失敗和裝置切換。
- [K09 驗收](../agent-runs/kuro-k09-20261212/Progress.md)、[語音採用](../agent-runs/kuro-speech-reliability-vnext-20261123/FormalAdoption.md)、[中央語音](../central-voice-runtime.md)。

## K10 工具／模型效能

- **正式採用，部分驗收待補（2026-12-15）**。[跨模型推理控制計畫](../agent-runs/kuro-reasoning-control-20261214/Plan.md) 的 Qt、對話與工作收據已實載。Kuro／Yuki 的單回合、群聊與討論完成，Luna Low／High 同題各 8/8。正式角色預設未改，寫入僅隔離驗證。R5 Auto 仍限已測本機版本，R6 已測分級與 Thinking 開關，未做 Budget Forcing。見[進度](../agent-runs/kuro-reasoning-control-20261214/Progress.md)與[驗收](../agent-runs/kuro-reasoning-control-20261214/Acceptance.md)。

- 既有歷史案例比較不代表模型普遍效能。依代表性工具任務評估命中、重複 discovery、schema／context 重用、Owner 延遲、tokens 及完成率。
- 已驗第三個純本地模型與雲端角色並行。擴充模型仍要考量實際推理所在地、網路工具、記憶和語音路徑。[歷史結果](../agent-runs/kuro-real-api-20261123/Results.md)。

## K11 發行、Runtime 與文件

- [12/12 foundation](../agent-runs/kuro-foundation-20261212/Progress.md) 的修復已整合，已讀回正式結構及演練還原。重開機、自動登入、長時間服務復原及少見平台故障仍要觀察。
- 繼續依真實問題拆解 Qt Controller 和跨程序責任。變更要能核對受管啟動後的各 owner、有效角色設定、語音和 UI bundle。
- 整體 release、長期運行、實機互動、新機安裝、跨元件備份、整體 CI 與第三方分發授權依需要驗證。舊測試需辨別 baseline／過時斷言與新回歸。
- 已修正診斷輸出並做回歸。本機舊日誌的疑似憑證需由持有人評估及輪替，不在工程記錄中保存原文。
- [開發指南](../guides/development.md) 說明 UI 重建、環境相依及驗收界線。
