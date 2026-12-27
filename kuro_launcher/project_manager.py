from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Iterable, List

import yaml

from .utils import sanitize_ascii

LOG = logging.getLogger(__name__)


def profile_key(value: str) -> str:
    return sanitize_ascii(value).strip().lower().replace(" ", "").replace("_", "").replace("-", "")


@dataclass(frozen=True)
class ProjectDefinition:
    path: Path
    project_id: str
    display_name: str
    project_root: Path
    project_prompt_path: Path
    tool_prompt_path: Path
    response_style_prompt_path: Path | None = None
    notes: str = ""
    schema_version: int = 1
    revision: int = 1


def _resolve_local_path(base_dir: Path, raw_value: str, fallback: str) -> Path:
    value = (raw_value or fallback).strip()
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate.resolve()
    return (base_dir / candidate).resolve()


def load_project_definition(project_yaml: Path, *, read_yaml=None) -> ProjectDefinition:
    project_yaml = Path(project_yaml).resolve()
    try:
        data = (read_yaml(project_yaml) if read_yaml else
                yaml.safe_load(project_yaml.read_text(encoding="utf-8-sig")))
    except (yaml.YAMLError, UnicodeError):
        raise ValueError("Invalid project YAML") from None
    if not isinstance(data, dict) or not data:
        raise ValueError("Project definition must be a non-empty mapping")
    version = data.get("schema_version", 1)
    revision = data.get("revision", 1)
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported project schema_version")
    if type(revision) is not int or revision < 1:
        raise ValueError("Invalid project revision")
    prompts = data.get("prompts", {})
    if not isinstance(prompts, dict):
        raise ValueError("Invalid project prompts")
    for key in ("project_id", "display_name", "project_root"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            raise ValueError(f"Invalid project field: {key}")

    project_dir = project_yaml.parent
    project_id = str(data.get("project_id") or project_dir.name).strip() or project_dir.name
    if not profile_key(project_id):
        raise ValueError("Invalid project_id")
    display_name = str(data.get("display_name") or project_id).strip() or project_id
    project_root = _resolve_local_path(
        project_dir,
        str(data.get("project_root") or project_dir),
        ".",
    )
    if not project_root.is_dir():
        raise ValueError("Missing project_root")

    def prompt_file(key: str) -> Path:
        value = prompts.get(key, f"prompts/{key}.txt")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Invalid prompt path: {key}")
        path = _resolve_local_path(project_dir, value, "")
        if not path.is_file():
            raise ValueError(f"Missing prompt: {key}")
        return path

    return ProjectDefinition(
        path=project_yaml,
        project_id=project_id,
        display_name=display_name,
        project_root=project_root,
        project_prompt_path=prompt_file("project_prompt"),
        tool_prompt_path=prompt_file("tool_prompt"),
        response_style_prompt_path=(
            prompt_file("response_style_prompt") if "response_style_prompt" in prompts else None
        ),
        notes=str(data.get("notes") or "").strip(),
        schema_version=version,
        revision=revision,
    )


def iter_project_files(projects_dir: Path) -> Iterable[Path]:
    projects_dir = Path(projects_dir)
    if not projects_dir.exists():
        return []
    files = sorted(projects_dir.rglob("project.yaml"))
    return [path for path in files if path.is_file()]


def list_project_definitions(projects_dir: Path, *, read_yaml=None) -> List[ProjectDefinition]:
    groups: dict[str, list[ProjectDefinition]] = {}
    for path in iter_project_files(projects_dir):
        try:
            project = load_project_definition(path, read_yaml=read_yaml)
        except (ValueError, OSError, RuntimeError) as exc:
            if read_yaml and isinstance(exc, OSError):
                raise  # A revision scan cannot attest an unreadable project.
            LOG.warning("Skipping project %s (%s)", path, exc)
        else:
            groups.setdefault(profile_key(project.project_id), []).append(project)
    items = []
    for group in groups.values():
        if len(group) > 1:
            LOG.warning("Ambiguous project_id in %s", [str(item.path) for item in group])
        else:
            items.append(group[0])
    return items
