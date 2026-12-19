# A · Runtime 機器介面 v1

B/E 使用 POST http://127.0.0.1:23456/launcher/workspace，JSON {op:"ai.xxx",args:{},id?}。只收 loopback、無 Origin、Authorization: Bearer <token>。Runtime 啟動建立 %LOCALAPPDATA%/Kuro/workspace.token，B/E 本機程序讀 UTF-8 trim，不交給瀏覽器，不入 log。E 的 Python adapter 額外送 X-Kuro-Source: qt，B 不傳此欄。成功 HTTP 200 直接回以下物件，失敗 HTTP 4xx/503 {error:"BUSY"|"OFFLINE"|"UNKNOWN"|"REJECTED"|"CONFLICT"|"INVALID"|"DENIED"|其他機器碼}。所有寫入都傳唯一 UUID id，同一操作重試必須沿用原 id。actor 為 conf_uid，history 為歷史 uid，project 為穩定 ID 字串，空字串解除。? 表示可省略。

## E 立即掛接

- Web 走已載入 qt-primary 的指定 actor，**不切換 Qt 正在看的 history**。Runtime 主動送到該角色 socket 的 {type:"workspace-changed",actor,history,request,state}（peer 沿 agent-output）。E 收到後重讀 ai.history、ai.get 或 ai.receipt，只刷新符合 actor/history 的畫面。亦可用輪詢。請 E 不把 Web 輸出插到目前其他 history。
- Qt 原有 text-input 仍可用，請傳 request_id UUID，Runtime 依當前 history 自動綁定工程並記回執。若新建工程對話可先用 ai.projectUpdate bind 或用 ai.send 帶 project，之後透過原歷史選取恢復。E 可直接沿用下列 HTTP 操作。桌寵控制透過主 Qt socket 與 E 的 DeviceInbox。

## 讀取

- ai.roles {} → {roles:[{id,name,model,busy,status,history,request?,paused,live2d,voice}],qt,active}
- ai.history {actor,q?,project?} → {histories:[{id,title,at,project,request?,state?}]}
- ai.get {actor,history} → {actor,history,project,timeline:[{role:"human"|"ai",content,timestamp,message_id,turn,completion,request?}],receipts:[Receipt]}
- ai.receipt {actor,request} → Receipt。Receipt = {id,request,actor,history,project,revision,source:"web"|"qt",target:"desktop",state:"pending"|"finished"|"failed"|"cancelled"|"unknown",progress:string,text:string,error?,tools:[{name,state,server?,at,evidence?}],settings,updated}。輪詢至終態，unknown 禁自動重送。
- ai.projects {} → {projects:[Project]}。Project = {id,name,icon,actor,model,thinking,instructions,tools,memory,references,style,path,revision,voice}。tools、references 為 string[]，voice 為物件，revision 整數，其餘字串。references 為具來源的文字參考資料。path 選填。
- ai.tools {actor} → {servers:[{id,registered,connected,discovered,available,version,lastDiscovery,error,tools:[{name,description,parameters,available}]}]}，未知 null。
- ai.settings {actor,history?,project?} → {effective,sources,global,role,project,conversation,device,usage,version,capabilities}。可覆寫 model,thinking,style,voice。usage 未接為 null。
- ai.memories {actor,history?,project?,q?} → {memories:[{id,scope,text,actor?,history?,project?}]}
- ai.tasks {actor?,job?} → {tasks:[{id,title,state,error?,actor?,history?,request?}],detail?}

## 寫入

- ai.send {actor,message,history?,project?,media?,turn?,settingsVersion?} → Receipt，request=id。新對話省略 history，續聊若指定 project 必須符合綁定。
- ai.stop {actor,request} → Receipt，停止該工作，停止朗讀另走 voice。
- ai.projectUpdate {action:"create"|"update"|"delete"|"bind",project?,revision?,actor?,history?,patch?} → {project:Project|null,history?}。create 傳 patch 至少 name，update/delete 傳 project + revision，bind 傳 actor,history,project。
- ai.toolRefresh {actor,server,reconnect?:boolean} → {servers,added:string[],removed:string[],changed:string[]}
- ai.settingsUpdate {actor,scope:"global"|"role"|"project"|"conversation",project?,history?,revision?,patch} → 同 settings，省略 capabilities。patch 欄位 null 恢復繼承。
- ai.voice {actor,action,...} → 依 [D 語音契約](voice.md)，status/lookup 為讀。

## 跨端與裝置定案

- Qt text-input 保留原附件，project_id 可做綁定一致性檢查。先 create-new-history 再 ai.projectUpdate bind。settings.version 為設定快照摘要，promptDigest 為實際組合的系統提示摘要。ai.get 含最近 50 筆回執與完整文字時間軸，較舊請求依 timeline 的 request 單獨查 ai.receipt。
- 已驗證 Web owner 可明確對 device="desktop" 送 ai.voice 的 settings/policy/pin/unpin/stop/play/read，status/lookup 皆可讀。自動 focus 限 Qt。A 呼叫 voice_call(...,local=False,owner=True,message=...)。Qt 為 local=True。Web 自動生成依舊 source="web"。ai.stop 僅停止工作。ai.get.timeline 每則含穩定 message_id，play 傳 actor,history,message_id,device。
- B/C 用 ai.settingsUpdate {actor,scope:"device",patch:{action:"show-pet"|"hide-pet"|"arrange-pet"|"set-game-mode"|"set-force-ignore-mouse"|"set-outfit"|"set-expression"|"set-playback",enabled?:boolean,outfitId?:string,expressionId?:string,volume?:0..100}}。每次一動作。ai.settings 及更新回傳 device:{id:"desktop",online:boolean,request:string,desired:patch|null,state:"idle"|"pending"|"applied"|"failed"|"offline"|"unknown",error?,actual?:object}。pending 不代表成功，輪詢讀回，不自動重送。
- E 在 **主 Qt socket（不經 peer 封裝）** 收 {type:"workspace-device",actor,request,desired:patch}，依 actor 核對 presentation、執行既有 controller 命令一次，再透過 E Python 本機 HTTP adapter 以 X-Kuro-Source: qt 呼叫 ai.deviceAck {actor,request,state:"applied"|"failed"|"offline"|"unknown",error?:機器碼,actual?:{visible?,gameMode?,ignoreMouse?,outfitId?,expressionId?,volume?,outfits?:string[],expressions?:string[]}} 加新 UUID id。此 op 只供 E，請 B 不對外開放。沒有 ACK 不重播。E 可於連線後用 ai.deviceAck {actor,request:"",state:"applied"|"offline",actual} 回報初始狀態及可用選項。

## 桌寵外觀補充

接受 scope="device", patch={action:"set-appearance",opacity?,scale?,alwaysOnTop?,x?,y?}，至少一項，百分比及座標依 G pet.md。actual.appearance={opacity,scale,alwaysOnTop,x,y,scope,...} 僅回報 E 確認值。

## 參數與狀態補充

- memory 為留空、inherit、personal、role、project、conversation、none，限制模型本輪可查詢的記憶層。tools 留空繼承，非空使用 service ID 或 service::tool 名稱限制該輪範圍。thinking 支援 auto/none/minimal/low/medium/high/xhigh/max/on/off，仍須符合模型能力。Runtime 回傳 PROJECT_UNAVAILABLE、HISTORY_UNAVAILABLE、PROJECT_IN_USE、INVALID_PATH、MODEL_UNAVAILABLE、PAUSED。
- G pet.md 已讀，外觀按 actor，音量共用。opacity 0..100，scale 20..800，x/y 為整數 DIP。

## 可選升級舊分類（額外欄位，既有介面相容）

ai.projects {} 回傳 folders:[{actor,id,name,revision,histories:string[]}]，依 Qt history_projects 的原分類唯讀列出。ai.projectUpdate {action:"upgrade",actor,folderId,revision,patch?} 可明確把整個舊分類的未綁定歷史升級成工程，保留原分類與歷史，回傳 {project,histories}。E 已支援，B 目前開放逐筆 bind。ai.tasks 額外含 Core 的七日 agenda 摘要及 coverage，沿用既有 Core 讀取。

## 交接

- 裝置欄位與驗證規則依 [G 外觀](pet.md) 與 [E 本機接點](qt.md)。B 以 W 的 docs/agent-api-handoff.md 為準。Web 的 play 由 B 解開 receipt，Runtime 與 Qt 保留 {receipt}。
- 通知 read 以 task 和 version 精確配對。Gateway.voice 先驗證裝置與授權，再核對 journal 與 D 的事件版本，最後才可寫入 seen。D 已修正 workspace_turn_id 型別檢查。
- [A 隔離回歸與本機採用](runtime.md) 包含驗收紀錄與尚待正式驗證的項目。

## 私人工作台 v1 的單輪契約

- `ai.settings` 讀取回傳 `version` 與 `capabilities: {current, fixed, reason, switchable, models}`。每項含 `id, selectable, status, levels, default, providerDefault, evidence`。沿用 Launcher 角色綁定及原端能力，候選清單不保證供應商授權。固定與本機角色不開放更換模型，未知能力不允許當輪覆寫。寫入後另讀設定取得能力，寫入回執不等待探測。
- Web `ai.send` 可另帶 `settingsVersion` 及非空的 `turn: {model?, thinking?}`。每個欄位均為非空字串。舊客戶端可省略。版本不符回 CONFLICT，候選或推理不符回 MODEL_UNAVAILABLE。首則仍省略 history，附件仍為 media ID。沿用原 request UUID 與防重放，驗證在消耗附件及建歷史之前。原端在當輪副本套用，回執以 `settings.sources` 的 turn 標示。明確選 `thinking: "default"` 代表略過繼承的強度，由模型決定。Web 不傳 source 或 local。
- `ai.get` 帶最近 50 筆回合回執。較舊的 timeline 用原 request 單筆查 `ai.receipt`，核對 actor、history 及 request。同一 request 的快照只算一次。usage 陣列每筆都是一次模型請求，數值相同也保留。總數為 input_tokens 加 output_tokens，cached_tokens 和 reasoning_tokens 分屬其中。輸入或輸出缺報時不給完整合計。實際模型以 reported_model 為準，缺值不猜。
- 網頁的單則朗讀只送 `ai.voice` 的 play，附 desktop、actor、history、已完成 AI 回覆的 message_id 和新操作 UUID。試聽走 `ai.speechWrite` 的 preview，工作摘要走 `ai.workWrite` 的 readAloud。普通聊天維持 Qt 既有語音政策。工作提醒順序與已讀操作各自保留。
