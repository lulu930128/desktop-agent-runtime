# Kuro Electron 桌面介面

本目錄負責角色的 Live2D 與 3D 桌寵呈現、視窗和本機 control server。日常透過根目錄 VBS 與 Launcher 協同啟動。更換 GLB／VRM 模型或試用內建立體機器人，請見[桌寵 3D 外觀](../docs/guides/pet-3d.md)。

## Kuro 與 Yuki 的 Live2D 演出

右鍵點角色，進入「Live2D 演出」。預設開啟「自然待機」及「特效」。可直接試打瞌睡、哼歌、沉思、小睡、偷看、開心、無聊、放空、驚醒。哼歌只顯示動作和音符，沒有音訊。「偶爾在附近移動」預設關閉，開啟後在桌面空閒且有空間時嘗試水平小幅移動，拖曳可中止。

使用預設表情靜置，角色會依時間、心情和近期互動選擇動作。模型載入及每次注視後，隨機等待 30～60 分鐘。之後在安靜時段有游標靠近才看約 2.2 秒，持續移動不延長。低頭掃視是演出，沒有讀取螢幕內容。

- 輕點頭頂、臉頰、鼻子、領口、袖子或 Kuro 帽耳。連戳臉頰或鼻子三次會有不耐反應，摸頭可以安撫。小睡時觸碰會驚醒。
- 按住頭頂約 0.33 秒再左右移動可摸頭，單次最長約 4 秒。想搬動角色時，按下後直接拖動。判定先檢查模型網格，再依輪廓比例分區，轉頭時分界可能和圖案略有偏差。
- 同伴說話時，空閒角色偶爾會轉向對方。研究工作依角色接收狀態，呈現閱讀、寫作、等待實驗或結果反應。持續工作訊號逾 25 秒未更新就失效。訊號不含研究內容。
- 心情隨時間淡化。互動只在本機按角色保存摸頭熟悉度數值，不保存觸控履歷，不寫入人格或長期記憶。

說話、聆聽、思考、拖曳和手動表情會讓待機淡出。待機不控制張嘴、服裝或手部切換。模型若新增官方 Idle 動作，會優先採用該動作。

在 Live2D inspector 的 `model.idleBeat` 和 `model.life` 可核對當前動作與狀態。見 [動作混合](renderer/src/live2d/kuro-idle.ts)、[狀態選擇](renderer/src/live2d/pet-life.ts) 和 [回歸測試](../tests/kuro_idle.test.cjs)。

安裝兩個模型後，在專案根目錄執行 `& ./tests/run_kuro_touch.ps1`，可在隔離 Electron 視窗驗證 Kuro 觸摸、取消、拖動、表情切換及雙角色演出。測試使用模擬工作及同伴訊號，截圖保存在當次測試暫存目錄。

## 模型原生演出

右鍵「模型原生演出」可從原生動作、表情、造型與道具、細部表情選一項試用。「結束試用」會取消試用。動作播一遍，其他項目約 6 秒後還原，切換表情、開始說話或拖曳也會中止。試用不改原始模型或永久造型。

- Yuki 沿用 Cubism 呼吸、頭部與身體擺動，移除額外的常駐搖擺。保留觸摸、短暫待機、工作和同伴反應。VTube Studio 指定的 `tear` 在安靜時先播放一次，再間隔約 35～70 秒嘗試播放。它只控制動畫曲線，手動點「表情 → 眼淚」才加上可見的眼淚。另一個動作 `wave` 可在同伴互動時出現。
- 連續撫摸結束可出現愛心眼，點臉頰會鼓腮、點袖子會抬手，暈眩、開心和慶祝會使用對應原生表情。短髮、眼罩、漂浮小狗、麥克風等只供手動試用。
- Kuro 沿用原有互動與程序化待機，也可手動試播模型資料夾裡的「待機動畫_0」。
- [模型目錄](src/main-process/local-model.js) 會檢查已登記且同資料夾只有一個 model3 的本機模型。優先保留 model3 登記項目，從同名 vtube 設定辨認待機，補查 motion、motion3、exp 直接子目錄。[原生演出](renderer/src/live2d/native-performance.ts) 支援已存在於模型的 Parameter 曲線與表情參數。Inspector 的 `model.native` 提供實際載入清單、預設動作與播放中項目。缺檔、其他曲線類型或參數不相符時，目錄項目可能無法播放。

## 開發

在新的開發副本確認 Node.js 與 npm 可用後，從本目錄準備兩份鎖定的相依套件。

```powershell
npm ci
npm --prefix renderer ci --ignore-scripts --no-audit --no-fund
npm run check:renderer
npm run build:renderer
```

單獨啟動 shell：

```powershell
npm start
```

此命令先 build 再啟動 Electron，不會準備 Launcher、LLM、Bridge 或中央語音。日常操作見[入門指南](../docs/guides/getting-started.md)。

## 責任與資料

- `src/main.js`：視窗、tray、IPC、backend wiring 與生命週期。
- `src/main-process/control-server.js`：Pet control API。
- `src/main-process/briefing-store.js`：snapshot 與 memory candidates。
- `src/main-process/avatar-picker.js` 管理每個角色的本機 3D 模型選單與副本。
- `renderer/` 提供 TypeScript／Vite renderer，3D 引擎位於 `renderer/src/avatar3d/`。
- Electron `userData` 保存 local state，`renderer-dist/` 是生成檔。

展示層不擁有市場、記憶政策或工具授權。Mail／study integration 仍有架構債，不能宣稱 Core 已接管。Launcher session token 只留在 main process，不交給 renderer。

不提交 `node_modules/`、`renderer-dist/`、`.tmp/`、userData、模型或私人內容。產品版本以根目錄 `VERSION` 為準，本目錄 package 版本另有用途。

更多見[現況架構](../docs/architecture/RuntimeArchitecture.md)、[開發指南](../docs/guides/development.md)與[故障排查](../docs/guides/troubleshooting.md)。
