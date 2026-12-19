# 桌寵 3D 外觀

## 更換角色的外觀

在要更換的桌寵身上按右鍵，開啟 **桌寵外觀**。兩個角色各自記住上次成功儲存的外觀。

| 選項 | 使用方式 |
| --- | --- |
| 角色原有外觀 · Live2D | 載入這位角色目前登錄的模型，保留原有換裝設定。 |
| 星環機器人 · 3D 預覽 | 直接使用內建的立體機器人，可先檢查顯示、表情與語音同步。選取後會記住此設定。 |
| 匯入本機 3D 模型… | 選擇有權使用的 GLB 或 VRM 單檔。渲染成功後，檔名出現在同一個選單裡。 |
| 已匯入的檔名 | 從本機保存的副本切換，不需要再次選檔。 |

拖曳模型能移動桌寵。一般滾輪以游標所在位置縮放，**Shift ＋ 滾輪** 每格轉動相機 15 度，不會移動腳底錨點。切換模型或重新開啟時回到預設視角。若轉到側面或動畫離開畫面，請從桌面主介面用 **找回桌寵位置**，或從系統匣用 **重新定位桌寵**。這會同時回正視角並將一般 GLB 動畫停回起始姿勢，重新選取模型即可恢復待機動畫。透明區域讓滑鼠穿過。如果已開啟強制穿透、遊戲模式或隱藏角色，先從桌面控制恢復可互動狀態。

外觀可以在使用中直接切換。切換期間會保留目前可用的模型，直到新模型準備好。語音、對話和工作任務由原角色繼續執行。若正在使用 3D，Live2D 專屬換裝指令會回報 `outfit-unsupported`。要調整原服裝請先切回 Live2D。

## 模型準備

- 使用二進位 glTF 2.0 單檔 `.glb`，或 VRM 0.x / 1.0 單檔 `.vrm`。模型需要有可見網格，貼圖使用內嵌 PNG、JPEG 或 WebP。請勿將 `.gltf` 直接改副檔名。
- 建議將模型正面對著 +Z，使用 Y 作為上方。VRM 0.x 會校正朝向。一般 GLB 可帶動畫，以 `Idle`、`Breath`、`Wait` 命名待機片段，其餘動作比對現有動作指令的群組名稱前綴及序號。若沒有動畫，仍可轉動視角和追視。
- VRM 使用標準人形骨架、既有表情與視線。一般 GLB 的嘴型可用 `jawOpen`、`mouthOpen`、`aa`、`viseme_aa` morph target。眨眼支援 `blink`、`eyeBlinkLeft`、`eyeBlinkRight`，情緒可用 `happy`、`sad`、`angry`、`relaxed`、`surprised`。沒有對應變形或骨架的部位無法單獨驅動。
- 使用未經 Draco、Meshopt 或 KTX2 壓縮的網格與貼圖。只接受本機一般檔案，無外部網址、資料 URI 或旁檔。匯入上限為 96 MiB，單張貼圖每邊至多 8192 像素，所有貼圖合計至多 128 × 1024² 像素，網格合計至多 200 萬頂點。建議使用較輕量的桌寵模型。
- 3D 沿用現有 Launcher 所登錄的角色身分。每個角色仍需有效的 Live2D 登錄，讓原外觀可隨時恢復。上次儲存 3D 的角色下次開啟會直接載入 3D。此版本沒有新增獨立的 3D 角色註冊流程、模型編輯器或線上模型庫。

## 儲存和排查

選擇檔案由本機 Electron 主程序處理。Renderer 只會得到該視窗該次選取所需的模型資料。私有副本位於 Electron `userData/pets/<角色 ID>/avatars/` 下，檔名依內容摘要建立，`catalog.json` 記錄可選名稱及最後成功儲存的外觀。重新匯入不會更改選取的原始檔。後續修改原始檔時，請重新匯入。

| 遇到的情形 | 建議處理 |
| --- | --- |
| 不見「桌寵外觀」 | 確認使用多角色 Launcher 啟動，並已載入新的 Electron 主程序及渲染資產。 |
| 找不到 3D 模組 | 重建完整 renderer。只複製主 JS 會漏掉延後載入的 `stage-*.js`。 |
| WebGL 2 畫面建立失敗或中斷 | 檢查顯示驅動與圖形加速。使用中的 3D 畫面中斷時會顯示提示，並嘗試恢復同一位角色的 Live2D。若兩種外觀都無法建立 WebGL，需先處理圖形環境。 |
| 單檔無法載入或模型全透明 | 確認檔案包含材質、貼圖與網格，檢查正面朝向、材質透明度、檔案大小和壓縮方式。 |
| 儲存失敗 | 目前視窗仍可使用新外觀，下次啟動會沿用上次成功儲存的外觀。保留原檔及清單，檢查可用空間與使用者資料目錄。 |

本機 Pet 狀態回傳 `avatar.kind`、`pending`、`persisted` 及 `problem`，不帶原始完整路徑。既有 Inspector 額外顯示 3D 格式、視角、頂點數、可用表情、嘴型、眨眼、動畫片段數和 Alpha 命中狀態。

## 建置與隔離驗證

在新的開發副本準備 Electron 與獨立 renderer 的相依套件。已運作中的桌面不應直接替換頂層 `node_modules`。頂層鎖檔仍供 Qt 的既有發行流程使用。以下命令從專案根目錄執行。

```powershell
npm.cmd --prefix pet-electron ci
npm.cmd --prefix pet-electron/renderer ci --ignore-scripts --no-audit --no-fund
& ./tests/run_pet_3d.ps1
```

[隔離驗證腳本](../../tests/run_pet_3d.ps1) 透過 ProjectTestTemp 在當次 `temp/run-*/` 建置前端，建立隱藏的 Electron 測試視窗，使用自製網格、合成骨架、靜音測試波形及隔離設定。測試會阻擋外部請求，檢查 3D 顯示、角色選單、來源邊界、縮放與旋轉、動畫、嘴型、回讀及重載。Live2D 切回測試使用替身模型。預設使用 SwiftShader，另可執行 `& ./tests/run_pet_3d.ps1 -Hardware` 檢查裝置 GPU，核對報告中的實際 WebGL 渲染器。私人角色素材與正式桌面互動需另做驗收。

確認採用時執行 `npm.cmd --prefix pet-electron run build:renderer`。這會更新 `pet-electron/renderer-dist/`。依桌面既有流程重新載入主程序，使用 `.\kuro.cmd status --json` 核對實載狀態及兩位角色。其餘開發流程見[開發與驗證](development.md)。

3D 渲染使用 [Three.js](https://threejs.org/docs/pages/GLTFLoader.html) 與 [@pixiv/three-vrm](https://github.com/pixiv/three-vrm)。[第三方授權聲明](../../pet-electron/renderer/public/3d-notices.txt) 會一起輸出到渲染目錄。匯入的模型與貼圖沿用各自的授權條件。
