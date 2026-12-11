"""Replay this run's patch inside a disposable directory. Run from the repo root."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
V = Path("Open-LLM-VTuber")
BASE = "d0bbd98ba75c2b6b5380a874ec5d5ca3fb7cac75"
SHA = "eb518e3ee222bd7f5e06661dcb0785fa8c4ae8cb5f50f7537724bcb61c855f15"
ROLES = {"kuro": "kuro", "yumi": "yuki"}


def git(*args, difference=False):
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True)
    if p.returncode != int(difference):
        raise RuntimeError((args, p.returncode, p.stderr[:240]))
    return p.stdout


def rebuild():
    data = git(
        "diff",
        "--binary",
        BASE,
        "--",
        str(V),
        "kuro_launcher",
        "launcher_qt.py",
        "tests",
    )
    extra = {
        (HERE / name).relative_to(ROOT).as_posix()
        for name in ("compare_persona.py", "probe_journey.py")
    }
    for name in git("ls-files", "--others", "--exclude-standard").decode().splitlines():
        if name in extra or name.startswith(
            (
                "Open-LLM-VTuber/prompts/persona/",
                "Open-LLM-VTuber/src/open_llm_vtuber/persona/",
                "Open-LLM-VTuber/tests/test_persona_",
                "tests/test_persona_profile.py",
            )
        ):
            data += git(
                "diff",
                "--binary",
                "--no-index",
                "--",
                "/dev/null",
                name,
                difference=True,
            )
    return data + (HERE / "character-bindings.patch").read_bytes()


async def probe(stage):
    # A fresh interpreter for each phase, with the same private fixture directory.
    from loguru import logger

    logger.remove()
    from kuro_launcher import runtime_conf
    from open_llm_vtuber import chat_history_manager as history
    from open_llm_vtuber.character_memory_repository import CharacterMemoryRepository
    from open_llm_vtuber.config_manager import Config
    from open_llm_vtuber.service_context import ServiceContext
    from open_llm_vtuber.conversations import single_conversation as speech

    root = Path.cwd()
    for module in (
        runtime_conf,
        history,
        speech,
        sys.modules[ServiceContext.__module__],
    ):
        assert Path(module.__file__).resolve().is_relative_to(root.parent)
    repo = CharacterMemoryRepository(root=root / "memories")
    legacy = stage == "legacy"
    seed = stage == "initial"
    state = Path("fixture.json")
    saved = {} if seed else json.loads(state.read_text())
    for key, voice in ROLES.items():
        uid = key + "_01"
        data, _ = runtime_conf.build_runtime_conf(
            root,
            root / "characters" / (key + ".yaml"),
            None,
            "localhost",
            23456,
            "http://localhost",
            "localhost",
            18890,
            "A",
            "openai_llm",
            "B",
            "fixture",
            "C",
            "D",
            "E",
            "F",
            voice_id=voice,
        )
        cfg = Config.model_validate(data)
        role = cfg.character_config
        assert role.conf_uid == uid and role.conf_name == role.live2d_model_name == key
        assert role.tts_config.gpt_sovits_tts.voice_id == voice
        ctx = ServiceContext()
        ctx.system_config = cfg.system_config
        ctx.character_config = role
        prompt = await ctx.construct_system_prompt(role, role.persona_prompt)
        section = "[Character Persona]" in prompt
        if legacy:
            assert role.character_name == key and role.persona_prompt.strip()
            assert role.persona_prompt_path == f"prompts/persona/{key}.txt"
            raw = Path(role.persona_prompt_path).read_text(encoding="utf-8-sig").strip()
            assert section == bool(raw) == (key == "kuro")
            assert raw in prompt if raw else role.persona_prompt.strip() not in prompt
            style = speech._load_speech_style_prompt(ctx)
            item = next(
                x
                for x in json.loads(Path("model_dict.json").read_text(encoding="utf8"))
                if x["name"] == key
            )
            assert style and style == item["speech_style_prompt_ja"].strip()
            version = "legacy"
        else:
            from open_llm_vtuber.persona import resolve

            persona = resolve(role)
            assert (
                role.character_name == {"kuro": "Kuro／クロ", "yumi": "Yuki／雪雪"}[key]
            )
            assert persona.static_text in prompt and persona.expression("ja-JP")
            version = persona.status()["content_digest"]
        if seed:
            with patch(
                "open_llm_vtuber.conversation_history_index._CONVERSATION_HISTORY_INDEX"
            ):
                thread = history.create_new_history(uid)
                history.store_message(
                    uid, thread, "ai", "synthetic-" + key, name=role.character_name
                )
            mem = repo.load(uid)
            mem["entries"].append({"content": "fixture-" + key})
            repo.save(uid, mem)
            saved[key] = [thread, version, role.character_name]
        thread, digest, name = saved[key]
        if stage == "restored":
            assert version == digest
        row = history.get_history(uid, thread, strict=True)[0]
        assert row["content"] == "synthetic-" + key and row["name"] == name
        assert repo.load(uid)["entries"][0]["content"] == "fixture-" + key
        print(
            stage,
            uid,
            voice,
            version,
            "persona_section",
            section,
            "history+memory OK",
            flush=True,
        )
    assert (
        not Path("chat_history/yuki_01").exists()
        and not repo.store_path("yuki_01").exists()
    )
    if seed:
        state.write_text(json.dumps(saved))


def main():
    assert Path.cwd() == ROOT and git("rev-parse", "HEAD").decode().strip() == BASE
    data = rebuild()
    assert hashlib.sha256(data).hexdigest() == SHA, (
        "Diff changed. Review it before replay."
    )
    archive = ROOT / ".tmp/kuro-persona-20261210-m5.patch"
    archive.parent.mkdir(exist_ok=True)
    if not archive.exists():
        with archive.open("xb") as out:
            out.write(data)
    assert archive.read_bytes() == data, "Local patch does not match this run"
    tracked = set(git("ls-files").decode().splitlines())
    with tempfile.TemporaryDirectory(dir=ROOT / ".tmp") as tmp:
        d = Path(tmp)
        delta = d / "changes.patch"
        delta.write_bytes(data)
        paths = [
            line.split("\t")[2]
            for line in git("apply", "--numstat", delta).decode().splitlines()
        ]
        assert len(paths) == 45
        # Copy only source dependencies and public templates. Never copy generated settings or stores.
        for f in tracked:
            if f.startswith(
                ("Open-LLM-VTuber/src/", "kuro_launcher/", "Open-LLM-VTuber/prompts/")
            ) and (f.endswith(".py") or f.startswith("Open-LLM-VTuber/prompts/")):
                (d / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / f, d / f)
        shutil.copyfile(
            ROOT / V / "config_templates/conf.default.yaml", d / V / "conf.yaml"
        )
        source = {}
        for f in paths:
            assert (d / f).resolve().is_relative_to(d)
            if "/characters/" in f:
                with (ROOT / f).open(encoding="utf-8") as role_file:
                    header = []
                    for line in role_file:
                        if line == "  agent_config:\n":
                            break
                        header.append(line)
                    else:
                        raise ValueError("Missing character boundary")
                prefix = "".join(header).encode()
                buf = (
                    prefix
                    + b"  agent_config:\n    agent_settings: {}\n  tts_config:\n    gpt_sovits_tts: {}\n"
                )
            else:
                buf = (ROOT / f).read_bytes()
            source[f] = buf
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_bytes(buf)

        def apply(*args):
            git("apply", "--directory=" + d.relative_to(ROOT).as_posix(), *args, delta)

        def check(stage):
            env = {
                k: os.environ[k]
                for k in ("SYSTEMROOT", "PATH", "TEMP", "TMP", "USERPROFILE")
                if k in os.environ
            }
            env.update(
                PYTHONPATH=os.pathsep.join(map(str, (d / V / "src", d / V, d, ROOT))),
                KURO_MEMORY_ROOT=str(d / V / "memories"),
                PYTHONIOENCODING="utf-8",
            )
            subprocess.run(
                [sys.executable, "-B", __file__, stage], cwd=d / V, env=env, check=True
            )

        def compare(actual, expected):
            assert actual.replace(b"\r\n", b"\n") == expected.replace(b"\r\n", b"\n")
            return int(actual == expected)

        check("initial")
        apply("--reverse", "--check")
        apply("--reverse")
        exact = 0
        for f in paths:
            if f in tracked:
                exact += compare((d / f).read_bytes(), git("show", BASE + ":" + f))
            elif "/characters/" not in f:
                assert not (d / f).exists()
        print(
            "reverse HEAD raw",
            exact,
            "normalized",
            len(tracked.intersection(paths)),
            flush=True,
        )
        check("legacy")
        apply("--check")
        apply()
        exact = sum(compare((d / f).read_bytes(), source[f]) for f in paths)
        print("forward fixture raw", exact, "normalized", len(paths), flush=True)
        # Windows Git may convert newly created package files to CRLF. The
        # compiler hashes decoded content including line endings. Measure both.
        check("default_git")

        # Use a command-scoped setting for both directions. "false" alone
        # cannot match an already CRLF-converted working copy on Windows.
        def lf(*args):
            git(
                "-c",
                "core.autocrlf=input",
                "apply",
                "--directory=" + d.relative_to(ROOT).as_posix(),
                *args,
                delta,
            )

        lf("--reverse", "--check")
        lf("--reverse")
        exact = sum(
            compare((d / f).read_bytes(), git("show", BASE + ":" + f))
            for f in paths
            if f in tracked
        )
        print("reverse LF raw", exact, flush=True)
        lf("--check")
        lf()
        for f, buf in source.items():
            if f.startswith("Open-LLM-VTuber/prompts/persona/"):
                assert (d / f).read_bytes() == buf, f
        print(
            "forward LF raw",
            sum(compare((d / f).read_bytes(), source[f]) for f in paths),
            flush=True,
        )
        # Verify the documented LF rollback directly from the restored bytes,
        # including a fresh legacy load. Keep History and Memory for all phases.
        lf("--reverse", "--check")
        lf("--reverse")
        for f in tracked.intersection(paths):
            assert (d / f).read_bytes() == git("show", BASE + ":" + f), f
        check("legacy")
        lf("--check")
        lf()
        for f, buf in source.items():
            assert (d / f).read_bytes() == buf, f
        check("restored")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    if len(sys.argv) == 1:
        main()
    elif sys.argv[1:] in (
        ["initial"],
        ["legacy"],
        ["default_git"],
        ["restored"],
    ) and Path.cwd().is_relative_to(ROOT / ".tmp"):
        asyncio.run(probe(sys.argv[1]))
    else:
        raise SystemExit("Run from the repository root without arguments.")
