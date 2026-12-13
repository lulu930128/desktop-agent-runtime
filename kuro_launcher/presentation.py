"""Resolve the selected character through the canonical local model catalog."""
import json
import math
from pathlib import Path
from urllib.parse import unquote


def presentation_descriptor(open_llm_dir: Path, character) -> dict:
    if character is None:
        raise ValueError('尚未選擇角色')
    catalog = json.loads((open_llm_dir / 'model_dict.json').read_text(encoding='utf-8-sig'))
    model = next((m for m in catalog if m.get('name') == character.live2d_model_name), None)
    if not model:
        raise ValueError('角色模型未登錄')
    relative = unquote(str(model.get('url', ''))).replace('\\', '/')
    if not relative.startswith('/live2d-models/'):
        raise ValueError('角色模型必須位於本機 live2d-models')
    root = (open_llm_dir / 'live2d-models').resolve()
    target = (open_llm_dir / relative.lstrip('/')).resolve()
    if not target.is_relative_to(root) or not target.is_file() or not target.name.endswith('.model3.json'):
        raise ValueError('角色模型缺少檔案或超出允許目錄')
    scale = float(model.get('kScale', 0.45)) * 2
    if not math.isfinite(scale):
        raise ValueError('角色模型比例無效')
    return {'confUid': character.conf_uid, 'confName': character.conf_name,
            'modelPath': target.relative_to(root).as_posix(), 'scaleWidth': max(0.8, min(scale, 4))}

# Keep the pre-roster public names while reading each model's own bindings.
_EXPRESSION_NAMES = {
    "joy": ("happy", "開心"), "smirk": ("smirk", "微笑"), "surprise": ("surprise", "驚訝"),
    "sadness": ("sad", "難過"), "anger": ("angry", "生氣"), "fear": ("fear", "害怕"),
    "disgust": ("disgust", "嫌棄"),
}


def model_controls(open_llm_dir, character):
    """Use only parameters of the selected model. Missing optional data hides controls."""
    empty = {"outfits": {}, "expressions": {}}
    try:
        desc = presentation_descriptor(open_llm_dir, character)
        model = open_llm_dir / "live2d-models" / desc["modelPath"]
        doc = json.loads(model.read_bytes())
        cdi = (model.parent / doc["FileReferences"]["DisplayInfo"]).resolve()
        profile_path = (model.parent / "performance.json").resolve()
        if cdi.parent != model.parent or profile_path.parent != model.parent:
            return empty
        params = {p["Id"] for p in json.loads(cdi.read_bytes())["Parameters"]}
        profile = json.loads(profile_path.read_bytes())
        if profile.get("model") != model.name or profile.get("version") != 1:
            return empty
        outfits = {}
        expressions = {"neutral": {"label": "一般", "parameters": {}}}
        for key, row in profile.get("outfits", {}).items():
            if row["parameterId"] in params and 0 <= row["value"] <= 1:
                outfits[key] = {k: row[k] for k in ("label", "parameterId", "value")}
        for cue, values in profile["expressions"].items():
            if cue in _EXPRESSION_NAMES:
                key, label = _EXPRESSION_NAMES[cue]
                values = {profile["bindings"][k]: v for k, v in values.items()}
                if set(values) <= params and all(-1 <= v <= 1 for v in values.values()):
                    expressions[key] = dict(label=label, parameters=values)
        for key, row in profile.get("manualExpressions", {}).items():
            values = row["parameters"]
            if set(values) <= params and all(-1 <= v <= 1 for v in values.values()):
                expressions[key] = dict(label=row["label"], parameters=values)
        return {"outfits": outfits, "expressions": expressions}
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return empty
