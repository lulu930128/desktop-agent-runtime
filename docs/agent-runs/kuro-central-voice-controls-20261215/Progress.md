# 實作進度

2026-12-15，Asia/Taipei。見 [計畫](Plan.md)、[驗收](Acceptance.md)、[檔案與變更行數](files.json)。

- 開工基準為 main 的 `13e20ac` 加上已完成的 [K10](../kuro-reasoning-control-20261214/Acceptance.md)。K09 變更共 40 檔，增加 1172 行、減少 73 行，含兩份現況文件，不含本驗收目錄。清單記錄開工與完成時工作樹的原始位元組 SHA-256，換行轉換會影響雜湊。
- 採用前確認中央服務與桌面狀態。首次仍有連線，待連線結束且服務可用後才由原 supervisor 換版。確認只有原服務管理的單一引擎。
- Launcher 由原 YAML owner、既有 revision 和原子寫入介面保存角色稀疏值。Qt worker 執行能力查詢、解析、試聽、角色及 revision 檢查。音檔經 Pet 既有 control server 和 renderer 音量、忙碌、停止流程播放。新 preview-controls 命令避免舊 Pet 播放靜態檔冒充。沿用 Pet 2 MiB JSON 上限，為 base64 及封裝保留容量。Qt 試聽等待涵蓋原合成 180 秒、Qt 一般請求及 Pet 命令的既有等待時間。
- runtime_conf 新增 voice_role、voice_controls。Pydantic 舊 text_split_method 有相容預設，中央 wire 不傳隱性 cut5。Factory、一般對話、群聊、研究室朗讀、tts-ws、Launcher 診斷和樣本工具都使用原引擎或 client。共用欄位組裝與回條檢查，保留原 BUSY、取消後等待釋放及冷卻。設定由原 Launcher 環境路徑每輪讀取，與發音、語義分段共用。語音變更只影響 nextRead，無需重啟。
- 依序在正式 Qt WebEngine 設定頁完成兩角色試聽、儲存、新對話與播放。依各自的 revision 復原，兩次設定檔雜湊均回到原值。確認播放結束、兩角色閒置後，透過 Launcher 載入群聊修正，恢復原視窗模式並確認 adoption aligned。
- 採用前基礎集 405 通過。擴大集首輪 412 中 2 error，純工具舊群聊上下文沒有 tts_engine，導致 test_legacy_group_receipt_keeps_tool_terminals_without_content 與 test_group_status_broadcast_redacts_before_cap 失敗。改為可缺省讀取引擎，不改兩項測試，重跑 412 通過。另跑 11 項播放收據。最終單聊與試聽使用之實作與驗收 boot 一致。
