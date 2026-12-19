# 2026-12-18 地端自主研究恢復

台北時間。08:00 的 Kuro 原工作已完成選題及讀取 10 筆文獻。Ollama 回報 10,503 tokens 超過 8,192，HTTP 400。舊版記為 model_local_response，缺用量，工作 blocked。沒有重置額度或直接修改資料庫。

## 修正與驗證

- [使用說明](../../guides/PrivateActivity.md)。相同 10,514 tokens 合成輸入在本機 8K 被拒，16K 成功。模型顯存分別為 5,862,210,928 和 6,147,423,600 bytes。一般對話設定維持原值。
- 隔離的長文測試發現自由撰文可能缺少引用。沿用既有 findings 結構與逐段核對後，10 筆合成文獻、思考關閉、實際本機模型輸入 13,173、輸出 181 tokens，完成引用及存檔。
- 使用 ProjectTestTemp、envs/kuro-llm310 與 KURO_LAB_CONTEXT_SMOKE=1，test_local_lab、test_autonomous_life、test_private_activity、test_agent_profiles、test_web_work 合計 64 項，61 通過，3 跳過，退出 0。跳過選用的公開網路、雙角色模型及相鄰私人 Gateway 案例。TypeScript noEmit 通過。Qt 正式 owner builder 驗簽通過，life_surface 離屏 6 項通過，Chromium 出現 GPU context lost 訊息。未做人眼驗收。
- 新 Qt 指紋 4cb5c61db330a8ba2599af172246e562bdaa80cdccb648b6d41e8fc81b0519e5。[舊版](Production.md) 保留。Launcher 操作 898559e2537b40f2b7d2d08972c1986b 回報 restarted，boot cf331f3a711040d0b76e9682bf0d5f7f。Qt 19676、Conversation 6408，五項 checks 通過，另讀回 launcher、qtBundle、conversation 均 match。

## 正式工作

經既有 Workspace 核對原請求並恢復原工作。兩筆操作 dd792481-8952-4697-a197-d3a82d63be36、f91ddc73-fc00-4460-a94d-41c8c81303ee 均按原 ID 讀回一致回執。選題、讀取 attempt 未變。寫作四次推理均完成，實載 16,384，單次輸入 9,745、10,212、10,213、10,217。正式 save 成功，3 筆引用均屬原文獻，1,402 bytes 檔案 SHA-256 與回執相符。另存個人檔案的兩次工具回傳 tool_error，重複要求由 no_progress_finish_task 結束，未確認另存成功。

舊請求仍列在未知用量歷史，已無待核對阻擋。Kuro 新一期與 Yuki 原定下一期均排在 14:00。未驗證該時點自然執行。
