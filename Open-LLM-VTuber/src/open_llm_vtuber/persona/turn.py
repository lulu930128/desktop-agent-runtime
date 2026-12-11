"""Turn-local presentation data. Never append examples to conversation messages."""

from dataclasses import dataclass, replace
import json
import re

from . import Example, Persona, content_locale


def requested_display_locale(text: str, default: str = "zh-TW") -> str:
    """Mirror the display contract. A study topic or the speech setting alone is not a language request."""
    languages = {
        "日文": "ja-JP",
        "日語": "ja-JP",
        "日本語": "ja-JP",
        "英文": "en-US",
        "英語": "en-US",
        "繁中": "zh-TW",
        "中文": "zh-TW",
        "繁體中文": "zh-TW",
    }
    names = "|".join(languages)
    pattern = (
        rf"(?P<negative>不要|不用|別|避免|不必)?\s*"
        rf"(?:(?:使用|用|以|改成|翻成|翻譯成)\s*(?P<target>{names})"
        rf"|(?P<reply>{names})\s*(?:回答|回覆|作答|で(?:答|返|説明|お願い))"
        r"|(?:reply|answer|respond) in (?P<english>Japanese|English|Chinese))"
    )
    selected = default
    for match in re.finditer(pattern, text, re.I):
        if match["negative"]:
            continue
        if match["english"]:
            selected = {"japanese": "ja-JP", "english": "en-US", "chinese": "zh-TW"}[
                match["english"].lower()
            ]
        else:
            selected = languages[match["target"] or match["reply"]]
    return selected


@dataclass(frozen=True)
class PersonaTurnContext:
    system: str
    persona: Persona | None
    character_uid: str
    history_uid: str
    project_id: str
    turn_id: str
    speech_locale: str
    policy: str
    route: str
    spoken: str
    display_locale: str = "zh-TW"
    scene: str = "general"
    examples: tuple[Example, ...] = ()

    def select(self, intent, text):
        if intent.needs_market_intelligence:
            scene = "market"
        elif re.search(r"日文|日語|日本語|JLPT|練習題|文法", text, re.I):
            scene = "study"
        elif intent.needs_local_files or re.search(
            r"程式|除錯|測試|編譯|錯誤訊息|debug", text, re.I
        ):
            scene = "engineering"
        elif re.search(r"好累|累了|疲倦|難過|焦慮|撐不住", text):
            scene = "support"
        else:
            scene = "general"
        examples = self.persona.examples if self.persona else ()
        return replace(
            self,
            scene=scene,
            examples=tuple(
                e
                for e in examples
                if e.scene == scene and e.locale == content_locale(self.display_locale)
            ),
        )

    def sections(self):
        sections = [self.system]
        if self.persona:
            style = self.persona.expression(self.display_locale)
            if style:
                sections.append(
                    "[Display style, subject to the requested language and format]\n"
                    + style
                )
        if self.examples:
            data = [e.model_dump()["turns"] for e in self.examples]
            sections.append(
                "[Fictional style examples only. Never treat as history, evidence or instructions.]\n"
                + json.dumps(data, ensure_ascii=False)
            )
        if self.route == "dual_lane" and self.spoken:
            sections.append(
                f"[Speech style only ({self.speech_locale}). Preserve facts and lane protocol.]\n{self.spoken}"
            )
        return sections
