# config_manager/main.py
from pydantic import BaseModel, Field
from typing import Dict, ClassVar

from .system import SystemConfig
from .character import CharacterConfig
from .live import LiveConfig
from .i18n import I18nMixin, Description


class Config(I18nMixin, BaseModel):
    """
    Main configuration for the application.
    """

    launcher_profile_id: str = ""
    desktop_agents: Dict[str, dict] = Field(default_factory=dict, repr=False, exclude=True)
    desktop_aliases: Dict[str, str] = Field(default_factory=dict)
    desktop_agent_failures: Dict[str, str] = Field(default_factory=dict)
    local_only: bool = False
    work_default_model: str = ""
    headless: bool = False
    silent: bool = False
    system_config: SystemConfig = Field(default=None, alias="system_config")
    character_config: CharacterConfig = Field(..., alias="character_config")
    live_config: LiveConfig = Field(default=LiveConfig(), alias="live_config")

    DESCRIPTIONS: ClassVar[Dict[str, Description]] = {
        "system_config": Description(
            en="System configuration settings", zh="系统配置设置"
        ),
        "character_config": Description(
            en="Character configuration settings", zh="角色配置设置"
        ),
        "live_config": Description(
            en="Live streaming platform integration settings", zh="直播平台集成设置"
        ),
    }
