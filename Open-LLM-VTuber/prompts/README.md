# Prompts

This directory contains utility prompts used in the Open-LLM-VTuber project. It also contains character persona packages.

## Examples of Utility Prompts

*   **Live2D Expressions:** Prompts that inform the LLM about available Live2D expressions.
*   **Tool Usage:** Prompts that guide the LLM on how to use available tools.
*   ... and many more.

## Character Persona Prompts

Kuro and Yuki use baseline packages under `persona/`. The character YAML binds
`persona_package_path` relative to the Open-LLM-VTuber root (absolute paths also work).
Manifest components are relative to the manifest. Reference metadata and fictional
examples are not conversation history. Keep Yuki's storage key `yumi_01` and asset
key `yumi`. Speech locale `zh-Hant` uses the `zh-TW` expression.

An explicit invalid package fails loading. Without a package, a nonblank legacy
file wins over inline text. Blank or BOM-only files fall back to inline text.
Reapply the profile, explicitly refresh or restart to load edits. Check the adopted
default and active digests at `/launcher/status`. Editing files alone does not
publish a version. For rollback restore the matching character YAML, model dictionary
and runtime code together and restart through the Launcher. Keep History and Memory.


## 行為治理與演進（2026-12-14）

產品方向見 [ProductVision](../../docs/product/ProductVision.md)，目標責任見 [OperatingModel](../../docs/product/OperatingModel.md)。Conversation Host 依角色 UID 分別組合上述 loader、manifest、locale 與 digest，桌面焦點只決定新輸入的對象。角色名單與加入純本機角色的方式見[桌面操作](../../docs/guides/DesktopAgents.md)。

- Persona 負責角色的身分、觀點、互動與表達；system／runtime policy 負責有效授權及真實資料邊界；tool guidance 描述可用能力；response／speech contract 維持 consumer 需要的事件與格式。不要把工程、domain 判斷或權限塞入角色人格。
- 研究 Prompt 時先確認真正載入的 composer、profile、package、project pack、utility prompts 與 tool policy；使用實際模型及 Provider 能力，不因舊模型 workaround 一概限制新模型，也不假定新模型必然支援所有模態或參數。
- 一般對話與研究保留自然性，讓 Agent 在既有授權內選擇工具、資料與工作步驟；不要強制每輪搜尋、每輪提醒或無價值發言。實際政策、格式契約與權限不因文件或 persona 自我描述而改變。
- 角色的初始設定保留在原人格套件。使用者在研究工作中授權成長後，每位參與者可根據該項研究更新自己的興趣、觀點及表達偏好。「研究室」可查看證據、比較及還原相容版本。還原會新增一版。成長紀錄不會改寫人格套件、工程、政策、同伴或使用者的正式事實。
- Prompt 行為變更用代表性任務前後比較，分開核對 persona、工具、記憶、模型／Provider、文字及語音；文件改寫不等於已載入 prompt。歷史證據留於 [人格實作紀錄](../../docs/agent-runs/kuro-persona-architecture-20261210/Progress.md)。

## Chat 私有語音契約

正式 dual_lane 由 [speech_lanes_prompt](utils/speech_lanes_prompt.txt) 與 [response_contract_prompt](utils/response_contract_prompt.txt) 描述。完整 Display 後以獨立一行 `<<<KURO_SPEECH_V2>>>` 分隔，接單一私有物件如 `{"speech":"お疲れさま。","emotion":"joy"}`。口語為字串，空字串代表刻意不發聲。情緒缺省或無法辨識時使用 neutral。Runtime 採回合開始時的語言、policy、角色、聲線與識別，不採信模型變更路由。仍接收原 V1 和有 anchors 的 V2，Markdown 字面範例沿用原規則。

[speech_presentation](../src/open_llm_vtuber/conversations/speech_presentation.py) 保留格式錯因與私有候選。[speech_recovery](../src/open_llm_vtuber/conversations/speech_recovery.py) 依完整 Display、執行回執與設定判斷候選，必要時呼叫同一 Agent 的無工具純口語渲染。拒絕的原文只留在本機遮蔽後的失敗紀錄。語意仍有不確定性可標 semantic_unverified。播放階段依實際段落回執判定 completed、partial、fallback 或失敗，completed 只證明播放。詳見 [V3 驗收](../../docs/agent-runs/kuro-speech-pipeline-v3-20261213/Progress.md)。
