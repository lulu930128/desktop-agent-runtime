"""Explicit offline preparation of the two pinned, optional CPU retrieval models.

Only ONNX data and the tokenizer are needed. No Hugging Face code or account.
The runtime itself never downloads assets. Run with --fetch to populate local cache.
"""
import argparse
import hashlib
import tempfile
import urllib.request
from pathlib import Path

CACHE = Path(__file__).resolve().parents[3] / "Open-LLM-VTuber" / "cache"
PROFILES = (
    (
        "companion", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
        "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f",
        "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
    ),
    (
        "recall", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
        "1427fd652930e4ba29e8149678df786c240d8825",
        "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
        "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
    ),
)


def sha(file):
    digest = hashlib.sha256()
    while block := file.read(1024 * 1024):
        digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    for name, repo, revision, model, tokens in PROFILES:
        for resource, expected in [
            ("onnx/model_quint8_avx2.onnx", model), ("tokenizer.json", tokens)
        ]:
            directory = CACHE / f"{name}-{revision[:8]}"
            target = directory / Path(resource).name
            if not target.exists() and args.fetch:
                directory.mkdir(parents=True, exist_ok=True)
                url = f"https://huggingface.co/{repo}/resolve/{revision}/{resource}"
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    path = Path(tmp) / "asset"
                    with urllib.request.urlopen(url, timeout=120) as stream, path.open("wb") as out:
                        while chunk := stream.read(1024 * 1024):
                            out.write(chunk)
                    with path.open("rb") as file:
                        if sha(file) != expected:
                            raise ValueError(f"Download digest mismatch for {name}/{resource}")
                    if not target.exists():
                        path.rename(target)
            with target.open("rb") as file:
                if sha(file) != expected:
                    raise ValueError(f"Local digest mismatch for {name}/{resource}")
            print(name, resource, "verified", target.stat().st_size, flush=True)


if __name__ == "__main__":
    main()
