"""Pass the installed, reviewed local retrieval profiles to the existing hosts.

Explicit environment settings, including an empty value for lexical retrieval,
take precedence. The model loaders verify the selected release before use.
"""
from pathlib import Path

ENCODER = "KURO_MEMORY_ENCODER_DIR"
RERANKER = "KURO_MEMORY_RERANKER_DIR"
PROFILES = {ENCODER: "companion-e8f8c211", RERANKER: "recall-1427fd65"}
FILES = ("model_quint8_avx2.onnx", "tokenizer.json")


def configure_memory_profiles(env, open_llm_dir: Path):
    root = Path(open_llm_dir) / "models" / "retrieval"
    for key, name in PROFILES.items():
        if key in env:
            continue
        if key == RERANKER and not env.get(ENCODER):
            continue
        path = root / name
        if all((path / resource).is_file() for resource in FILES):
            env[key] = str(path.resolve())
