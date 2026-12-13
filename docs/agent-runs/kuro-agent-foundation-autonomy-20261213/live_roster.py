"""Exercise the Launcher's file discovery and composition without writing its secrets."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[3]


def from_files(controller, directory):
    from kuro_launcher.agent_profiles import compose_desktop
    from kuro_launcher.services import validate_profile_assets
    from kuro_launcher.utils import write_yaml_file, read_yaml_file

    cfg = controller.cfg
    characters = directory / "characters"
    characters.mkdir()
    recover = "--boot-recovery" in sys.argv
    # Recreate only public fields of the two known agents. No private YAML,
    # provider credentials, voice samples or existing tool configuration.
    agents = read_yaml_file(ROOT / "desktop_agents.yaml")["agents"]
    agents = [row for row in agents if row["id"] in ("kuro_01", "yumi_01")]
    for row in agents:
        record, = (r for r in controller.character_records.values() if r.conf_uid == row["id"])
        fields = {k:getattr(record, k) for k in (
            "conf_uid", "conf_name", "live2d_model_name", "character_name", "avatar",
            "default_project_id", "persona_package_path")}
        settings = dict(llm_provider="openai_llm", use_mcpp=False, mcp_enabled_servers=[])
        fields["agent_config"] = dict(conversation_agent_choice="basic_memory_agent",
                                     agent_settings=dict(basic_memory_agent=settings))
        if recover and row["id"] == "kuro_01":
            fields["asr_config"] = dict(asr_model="unsupported-fixture")
        write_yaml_file(characters / record.yaml_path.name, dict(character_config=fields))
    shutil.copyfile(ROOT / "docs/guides/examples/mira.yaml", characters / "mira.yaml")
    if "--short-context" in sys.argv:
        assert "--work" in sys.argv and "--resume-work" not in sys.argv
        mira = read_yaml_file(characters / "mira.yaml")
        mira["character_config"]["agent_config"]["llm_configs"]["ollama_llm"]["work_num_ctx"] = 1024
        write_yaml_file(characters / "mira.yaml", mira)
    agents.append(dict(id="mira_local", aliases=["Mira"], local_only=True, headless=True))
    extra = set()
    if "--preview" in sys.argv:
        assert recover
        # A different identity uses the existing local assets, no copies or
        # new voice/model configuration are written to the real desktop.
        old, = (r for r in controller.character_records.values() if r.conf_uid == "kuro_01")
        sample = dict(cfg.voice_ids)[old.yaml_path.stem]
        cfg = replace(cfg, voice_ids=tuple(cfg.voice_ids) + (("nori", sample),))
        agents.append(dict(id="nori_probe", aliases=["Nori"]))
        extra.add("nori_probe")
        write_yaml_file(characters / "nori.yaml", dict(character_config=dict(
            conf_uid="nori_probe", conf_name="Nori", character_name="Nori", avatar="",
            default_project_id=old.default_project_id, live2d_model_name=old.live2d_model_name,
            persona_prompt="你是名叫 Nori 的測試助理。", persona_package_path="", persona_prompt_path="",
            agent_config=dict(conversation_agent_choice="basic_memory_agent",
                              agent_settings=dict(basic_memory_agent=settings)))))
    if "--bad-profile" in sys.argv:
        agents.append(dict(id="missing_peer", aliases=["Missing"], headless=True))
        agents.append(dict(id="invalid_peer", aliases=["Invalid"], local_only=True, headless=True))
        invalid = read_yaml_file(characters / "mira.yaml")
        invalid["character_config"]["conf_uid"] = "invalid_peer"
        invalid["character_config"]["agent_config"]["llm_configs"]["ollama_llm"]["model"] = "fixture:cloud"
        write_yaml_file(characters / "invalid.yaml", invalid)
    write_yaml_file(directory / "desktop_agents.yaml", dict(version=1, agents=agents))
    controller.cfg = replace(cfg, root=directory, characters_dir=characters,
                             runtime_conf_path=directory/"unused.yaml")
    try:
        controller.reload_profiles()
        main = controller.selected_character()
        assert main.conf_uid == "kuro_01"
        parts, _ = compose_desktop(controller.cfg, main, controller.selected_project(),
            agents=controller.desktop_agents, records=controller.character_records,
            projects=controller.project_records, thinking="normal", model=cfg.openai_default_model,
            bootstrap=recover)
        assert not controller.cfg.runtime_conf_path.exists()
        if recover:
            assert parts["character_config"]["conf_uid"] == "yumi_01"
            controller.set_selected_character(controller._find_startup_character_key("yumi_01"))
            controller._loaded_desktop_actors = {"yumi_01", *parts["desktop_agents"]}
            assert set(parts["desktop_agents"]) == {"mira_local"} | extra
            assert set(controller._presentation_agents()) == {"yumi_01", "mira_local"} | extra
        else:
            assert set(parts["desktop_agents"]) == {"yumi_01", "mira_local"}
        local = parts["desktop_agents"]["mira_local"]
        assert local["headless"] and local["silent"] and local["local_only"]
        assert local["character_config"]["agent_config"]["llm_configs"]["ollama_llm"]["llm_api_key"] == "local"
        assert not validate_profile_assets(controller.cfg, characters / "mira.yaml",
                                          binding=controller.desktop_agents["mira_local"])[0]
        expected = {"missing_peer":"missing_profile", "invalid_peer":"invalid_local_provider"} if "--bad-profile" in sys.argv else {}
        if recover:
            expected["kuro_01"] = "invalid_profile"
        assert parts["desktop_agent_failures"] == expected
        assert all(uid not in expected for uid in parts["desktop_aliases"].values())
        for profile in (parts,*parts["desktop_agents"].values()):
            assert not profile["character_config"]["agent_config"]["agent_settings"]["basic_memory_agent"]["use_mcpp"]
            if "--voice" not in sys.argv:
                profile["silent"] = True
        return parts
    finally:
        controller.cfg = cfg
