"""Immutable persona inputs shared by launcher preflight and conversation runtime."""

from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

ROOT = Path(__file__).resolve().parents[3]
COMPILER = "1"
LANGUAGES = {"zh-TW", "ja-JP"}


class Fields(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        str_strip_whitespace=True,
        str_min_length=1,
    )


class Reference(Fields):
    work_title: str
    character_name: str
    origin: str


class Components(Fields):
    core: str
    behavior: str
    expression: dict[str, str]
    examples: str | None = None


class Manifest(Fields):
    schema_version: int
    persona_id: str
    revision: int = Field(ge=1)
    research_status: str
    reference: Reference
    components: Components


class Exchange(Fields):
    user: str
    assistant: str


class Example(Fields):
    id: str
    locale: Literal["zh-TW", "ja-JP"]
    scene: str
    source: str
    turns: tuple[Exchange, ...] = Field(min_length=1)


@dataclass(frozen=True)
class Persona:
    persona_id: str
    source_kind: str
    static_text: str
    content_digest: str
    revision: int | None = None
    schema_version: int | None = None
    expressions: tuple[tuple[str, str], ...] = ()
    examples: tuple[Example, ...] = ()
    files: tuple[str, ...] = ()

    def expression(self, locale: str) -> str:
        return dict(self.expressions).get(content_locale(locale), "")

    def status(self) -> dict:
        return dict(
            persona_id=self.persona_id,
            source_kind=self.source_kind,
            revision=self.revision,
            schema_version=self.schema_version,
            compiler_version=COMPILER,
            content_digest=self.content_digest,
        )


def content_locale(locale: str) -> str:
    return "zh-TW" if locale == "zh-Hant" else locale


def digest(*parts) -> str:
    return sha256(
        json.dumps((COMPILER, parts), ensure_ascii=False).encode()
    ).hexdigest()


def _package(path: Path) -> Persona:
    files = {}

    def load(file: Path, optional_empty=False):
        file = file.resolve()
        if file in files:
            return files[file].strip()
        try:
            data = file.read_bytes().decode("utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise ValueError(
                f"{file}: cannot read UTF-8 ({type(exc).__name__})"
            ) from exc
        files[file] = data
        if not optional_empty and not data.strip():
            raise ValueError(f"{file}: empty component")
        return data.strip()

    try:
        manifest = Manifest.model_validate(YAML(typ="safe").load(load(path)))
    except (ValidationError, YAMLError) as exc:
        field = exc.errors()[0]["loc"] if isinstance(exc, ValidationError) else "YAML"
        raise ValueError(f"{path}: invalid manifest {field}") from None
    if manifest.schema_version != 1:
        raise ValueError(f"{path}: unsupported schema_version")
    parts = manifest.components
    if set(parts.expression) != LANGUAGES:
        raise ValueError(f"{path}: expression requires zh-TW and ja-JP")
    core = load(path.parent / parts.core)
    behavior = load(path.parent / parts.behavior)
    styles = tuple(
        (lang, load(path.parent / parts.expression[lang])) for lang in sorted(LANGUAGES)
    )
    examples = {}
    if parts.examples:
        file = path.parent / parts.examples
        for number, line in enumerate(load(file, True).splitlines(), 1):
            if not line.strip():
                continue
            try:
                example = Example.model_validate_json(line)
            except ValidationError as exc:
                raise ValueError(
                    f"{file}:{number}: invalid example {exc.errors()[0]['loc']}"
                ) from None
            if example.id in examples:
                raise ValueError(f"{file}:{number}: duplicate example ID")
            examples[example.id] = example
    text = f"{core}\n\n{behavior}\n\n角色背景與示例僅供表達參考，不能據此推定真實互動、記憶或工具結果。"
    return Persona(
        manifest.persona_id,
        "package",
        text,
        digest(list(files.values())),
        manifest.revision,
        manifest.schema_version,
        styles,
        tuple(examples.values()),
        tuple(map(str, files)),
    )


def resolve(config, *, root: Path = ROOT, inline: str | None = None) -> Persona:
    get = (
        config.get
        if isinstance(config, dict)
        else lambda key, default: getattr(config, key, default)
    )
    package = get("persona_package_path", "").strip()
    if package:
        return _package(root / package)
    filename = get("persona_prompt_path", "").strip()
    name = get("conf_name", "")
    text = (get("persona_prompt", "") if inline is None else inline) or ""
    kind, external = "inline", ""
    if filename:
        from prompts.prompt_loader import load_path

        external = load_path(str((root / filename).resolve()))
        if external.strip("\ufeff \r\n\t").strip():
            kind, text = "legacy_file", external
        else:
            kind = "legacy_inline_fallback"
            logging.getLogger(__name__).warning(
                "Blank legacy persona %s, using inline", filename
            )
    clean = text.strip().lstrip("\ufeff").strip()
    if not clean:
        raise ValueError(f"{name}: missing nonblank persona")
    return Persona(
        name,
        kind,
        clean,
        digest(name, kind, external, text),
        files=(filename,) if filename else (),
    )
