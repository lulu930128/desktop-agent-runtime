import os
from copy import copy
from .persona import Persona, digest, resolve
import json
from typing import Callable
from loguru import logger
from fastapi import WebSocket

from prompts import prompt_loader
from .live2d_model import Live2dModel
from .asr.asr_interface import ASRInterface
from .tts.tts_interface import TTSInterface
from .vad.vad_interface import VADInterface
from .agent.agents.agent_interface import AgentInterface
from .translate.translate_interface import TranslateInterface

from .mcpp.server_registry import ServerRegistry
from .mcpp.tool_manager import ToolManager
from .mcpp.mcp_client import MCPClient
from .mcpp.tool_executor import ToolExecutor
from .mcpp.tool_adapter import ToolAdapter

from .asr.asr_factory import ASRFactory
from .tts.tts_factory import TTSFactory
from .vad.vad_factory import VADFactory
from .agent.agent_factory import AgentFactory
from .agent.conversation_strategy_manager import ConversationStrategy
from .translate.translate_factory import TranslateFactory

from .config_manager import (
    Config,
    AgentConfig,
    CharacterConfig,
    SystemConfig,
    ASRConfig,
    TTSConfig,
    VADConfig,
    TranslatorConfig,
    read_yaml,
    validate_config,
)


def _character_log_summary(character_config: CharacterConfig) -> dict:
    """Keep debug logs useful without dumping prompts, API keys, or full provider configs."""
    agent_settings = character_config.agent_config.agent_settings
    basic_agent = agent_settings.basic_memory_agent if agent_settings else None
    return {
        "conf_name": character_config.conf_name,
        "conf_uid": character_config.conf_uid,
        "live2d_model_name": character_config.live2d_model_name,
        "character_name": character_config.character_name,
        "tts_model": character_config.tts_config.tts_model
        if character_config.tts_config
        else None,
        "asr_model": character_config.asr_config.asr_model
        if character_config.asr_config
        else None,
        "agent": character_config.agent_config.conversation_agent_choice
        if character_config.agent_config
        else None,
        "llm_provider": basic_agent.llm_provider if basic_agent else None,
    }


class ServiceContext:
    """Initializes, stores, and updates the asr, tts, and llm instances and other
    configurations for a connected client."""

    def __init__(self):
        self.config: Config = None
        self.system_config: SystemConfig = None
        self.character_config: CharacterConfig = None

        self.live2d_model: Live2dModel = None
        self.asr_engine: ASRInterface = None
        self.tts_engine: TTSInterface = None
        self.agent_engine: AgentInterface = None
        # translate_engine can be none if translation is disabled
        self.vad_engine: VADInterface | None = None
        self.translate_engine: TranslateInterface | None = None

        self.mcp_server_registery: ServerRegistry | None = None
        self.tool_adapter: ToolAdapter | None = None
        self.tool_manager: ToolManager | None = None
        self.mcp_client: MCPClient | None = None
        self.tool_executor: ToolExecutor | None = None

        # the system prompt is a combination of the persona prompt and live2d expression prompt
        self.persona: Persona | None = None
        self.system_prompt: str = None
        self._agent_signature: tuple[str, ...] | None = None

        # Store the generated MCP prompt string (if MCP enabled)
        self.mcp_prompt: str = ""

        self.history_uid: str = ""  # Add history_uid field

        self.send_text: Callable = None
        self.client_uid: str = None

    def __str__(self):
        return f"ServiceContext(persona={self.persona_status()}, history_loaded={bool(self.history_uid)})"

    # ==== Initializers

    async def _init_mcp_components(self, use_mcpp, enabled_servers):
        """Initializes MCP components based on configuration, dynamically fetching tool info."""
        logger.debug(
            f"Initializing MCP components: use_mcpp={use_mcpp}, enabled_servers={enabled_servers}"
        )

        # Reset MCP components first
        self.mcp_server_registery = None
        self.tool_adapter = None
        self.tool_manager = None
        self.mcp_client = None
        self.tool_executor = None
        self.json_detector = None
        self.mcp_prompt = ""
        thinking_power = (
            getattr(self.system_config, "thinking_power", "normal")
            if self.system_config
            else "normal"
        )

        if use_mcpp and enabled_servers:
            # 1. Initialize ServerRegistry
            self.mcp_server_registery = ServerRegistry()
            from kuro_launcher.split_services import role_servers
            enabled_servers = role_servers(getattr(self.character_config, "conf_uid", ""), enabled_servers,
                                           self.mcp_server_registery.split_mode)
            logger.info("ServerRegistry initialized or referenced.")

            try:
                self.tool_adapter = ToolAdapter(self.mcp_server_registery)
                (
                    mcp_prompt_string,
                    openai_tools,
                    claude_tools,
                ) = await self.tool_adapter.get_tools(enabled_servers)
                # Store the generated prompt string
                self.mcp_prompt = mcp_prompt_string
                logger.info(
                    f"Dynamically generated MCP prompt string (length: {len(self.mcp_prompt)})."
                )
                logger.info(
                    f"Dynamically formatted tools - OpenAI: {len(openai_tools)}, Claude: {len(claude_tools)}."
                )

                # 3. Initialize ToolManager with the fetched formatted tools

                raw_tools_dict = self.tool_adapter.get_last_formatted_tools_dict()
                self.tool_manager = ToolManager(
                    formatted_tools_openai=openai_tools,
                    formatted_tools_claude=claude_tools,
                    initial_tools_dict=raw_tools_dict,
                    thinking_power=thinking_power,
                )
                self.tool_manager.bind_discovery(self.tool_adapter, enabled_servers)
                logger.info("ToolManager initialized with dynamically fetched tools.")

            except Exception as e:
                logger.error(
                    f"Failed during dynamic MCP tool construction: {e}", exc_info=True
                )
                # Ensure dependent components are not created if construction fails
                self.tool_manager = None
                self.mcp_prompt = "[Error constructing MCP tools/prompt]"

            # 4. Initialize MCPClient
            if self.mcp_server_registery:
                self.mcp_client = MCPClient(
                    self.mcp_server_registery, self.send_text, self.client_uid
                )
                logger.info("MCPClient initialized for this session.")
            else:
                logger.error(
                    "MCP enabled but ServerRegistry not available. MCPClient not created."
                )
                self.mcp_client = None  # Ensure it's None

            # 5. Initialize ToolExecutor
            if self.mcp_client and self.tool_manager:
                self.tool_executor = ToolExecutor(
                    self.mcp_client,
                    self.tool_manager,
                    thinking_power=thinking_power,
                    actor=getattr(self.character_config, "conf_uid", ""),
                )
                logger.info("ToolExecutor initialized for this session.")
            else:
                logger.warning(
                    "MCPClient or ToolManager not available. ToolExecutor not created."
                )
                self.tool_executor = None  # Ensure it's None

            logger.info("StreamJSONDetector initialized for this session.")

        elif use_mcpp and not enabled_servers:
            logger.warning(
                "use_mcpp is True, but mcp_enabled_servers list is empty. MCP components not initialized."
            )
        else:
            logger.debug(
                "MCP components not initialized (use_mcpp is False or no enabled servers)."
            )

    async def close(self):
        """Clean up resources, especially the MCPClient."""
        logger.info("Closing ServiceContext resources...")
        if self.mcp_client:
            logger.info(f"Closing MCPClient for context instance {id(self)}...")
            await self.mcp_client.aclose()
            self.mcp_client = None
        if self.agent_engine and hasattr(self.agent_engine, "close"):
            await self.agent_engine.close()  # Ensure agent resources are also closed
        logger.info("ServiceContext closed.")

    async def load_cache(
        self,
        config: Config,
        system_config: SystemConfig,
        character_config: CharacterConfig,
        live2d_model: Live2dModel,
        asr_engine: ASRInterface,
        tts_engine: TTSInterface,
        vad_engine: VADInterface,
        agent_engine: AgentInterface,
        translate_engine: TranslateInterface | None,
        mcp_server_registery: ServerRegistry | None = None,
        tool_adapter: ToolAdapter | None = None,
        send_text: Callable = None,
        client_uid: str = None,
        adopted: tuple[Persona, str] | None = None,
    ) -> None:
        """Share engines and accepted inputs, never a mutable BasicMemoryAgent."""
        if not character_config:
            raise ValueError("character_config cannot be None")
        if not system_config:
            raise ValueError("system_config cannot be None")

        self.config = config
        self.system_config = system_config
        self.character_config = character_config
        self.live2d_model = live2d_model
        self.asr_engine = asr_engine
        self.tts_engine = tts_engine
        self.vad_engine = vad_engine
        basic = character_config.agent_config.conversation_agent_choice == "basic_memory_agent"
        self.agent_engine = None if basic else agent_engine
        self.translate_engine = translate_engine
        # Load potentially shared components by reference
        self.mcp_server_registery = mcp_server_registery
        self.tool_adapter = tool_adapter
        self.send_text = send_text
        self.client_uid = client_uid

        # Initialize session-specific MCP components
        await self._init_mcp_components(
            self.character_config.agent_config.agent_settings.basic_memory_agent.use_mcpp,
            self.character_config.agent_config.agent_settings.basic_memory_agent.mcp_enabled_servers,
        )

        if basic or self.tool_executor is not None:
            await self.init_agent(character_config.agent_config, character_config.persona_prompt,
                                  character_config, adopted=adopted)
        elif adopted:
            self._remember(*adopted)

        logger.debug(
            f"Loaded service context with cache: {_character_log_summary(character_config)}"
        )

    def can_reuse_agent(self, config: Config) -> bool:
        old, new = self.character_config, config.character_config
        return bool(old and self.agent_engine and
                    new.agent_config.conversation_agent_choice == "basic_memory_agent" and
                    getattr(self.config, "local_only", False) == getattr(config, "local_only", False) and
                    self.system_config == config.system_config and
                    all(getattr(old, key) == getattr(new, key) for key in (
                        "conf_uid", "active_project_id", "live2d_model_name", "avatar",
                        "agent_config", "tts_preprocessor_config")))

    async def prepare_config(self, config: Config, shared: "ServiceContext | None" = None, *, force_rebuild=False):
        """Stage outside the live context. A reused agent is updated only at publication."""
        role = config.character_config
        if getattr(config, "local_only", False):
            from kuro_launcher.agent_profiles import validate_local_provider
            if role.agent_config.conversation_agent_choice != "basic_memory_agent":
                raise ValueError("local_agent_provider_required")
            provider = role.agent_config.agent_settings.basic_memory_agent.llm_provider
            validate_local_provider(provider, getattr(role.agent_config.llm_configs, provider).model_dump())
        persona = shared.persona if shared else resolve(role)
        reuse = not force_rebuild and self.can_reuse_agent(config)
        candidate = copy(self)
        candidate.system_config = config.system_config
        candidate.character_config = self.character_config.model_copy(deep=True) if self.character_config else role
        if shared:
            # Same switch and typed config. Only MCP and Agent state are session-local.
            prompt = shared.system_prompt
            for key in ("live2d_model", "asr_engine", "tts_engine", "vad_engine", "translate_engine"):
                setattr(candidate, key, getattr(shared, key))
        else:
            if not reuse:
                try:
                    candidate.live2d_model = Live2dModel("" if getattr(config, "headless", False) else role.live2d_model_name)
                except (ValueError, OSError, KeyError):
                    logger.warning("Live2D unavailable for {}", role.conf_uid)
                    candidate.live2d_model = Live2dModel("")
            prompt = await candidate.construct_system_prompt(role, role.persona_prompt, persona=persona)
            candidate.init_asr(role.asr_config)
            if getattr(config, "silent", False):
                candidate.tts_engine = None
            else:
                candidate.init_tts(role.tts_config)
            candidate.init_vad(role.vad_config)
            candidate.init_translate(role.tts_preprocessor_config.translator_config)
        candidate.config = config
        candidate.character_config = role
        if reuse:
            candidate._remember(persona, prompt)
        else:
            basic = role.agent_config.agent_settings.basic_memory_agent
            candidate.agent_engine = None
            candidate.mcp_client = None
            try:
                await candidate._init_mcp_components(basic.use_mcpp, basic.mcp_enabled_servers)
                await candidate.init_agent(role.agent_config, role.persona_prompt, role,
                                           adopted=(persona, prompt))
            except BaseException:
                await candidate.close()
                raise
        return candidate

    @staticmethod
    def publish(staged):
        """Update reused Basic agents together, before publishing either context."""
        changed = []
        try:
            for owner, candidate in staged:
                if (candidate.agent_engine is owner.agent_engine
                        and candidate.system_prompt != owner.system_prompt
                        and hasattr(owner.agent_engine, "set_system")):
                    changed.append((owner.agent_engine, owner.agent_engine._system))
                    owner.agent_engine.set_system(candidate.system_prompt)
        except Exception:
            for agent, previous in reversed(changed):
                # A failing setter may already have replaced its system.
                agent._system = previous
            raise
        for owner, candidate in staged:
            owner._adopt(candidate)

    def _adopt(self, candidate):
        # Preserve live transport and History fields which may have advanced during awaits.
        for key in ("config", "system_config", "character_config", "live2d_model",
                    "asr_engine", "tts_engine", "vad_engine", "translate_engine",
                    "agent_engine", "mcp_server_registery", "tool_adapter", "tool_manager",
                    "mcp_client", "tool_executor", "mcp_prompt", "persona", "system_prompt",
                    "_agent_signature"):
            setattr(self, key, getattr(candidate, key))
        self._bind_persona()

    async def load_from_config(self, config: Config) -> None:
        self.publish([(self, await self.prepare_config(config))])

    def init_live2d(self, live2d_model_name: str) -> None:
        logger.info(f"Initializing Live2D: {live2d_model_name}")
        try:
            self.live2d_model = Live2dModel(live2d_model_name)
            self.character_config.live2d_model_name = live2d_model_name
        except Exception as e:
            logger.critical(f"Error initializing Live2D: {e}")
            logger.critical("Try to proceed without Live2D...")

    def init_asr(self, asr_config: ASRConfig) -> None:
        if not self.asr_engine or (self.character_config.asr_config != asr_config):
            logger.info(f"Initializing ASR: {asr_config.asr_model}")
            self.asr_engine = ASRFactory.get_asr_system(
                asr_config.asr_model,
                **getattr(asr_config, asr_config.asr_model).model_dump(),
            )
            # saving config should be done after successful initialization
            self.character_config.asr_config = asr_config
        else:
            logger.info("ASR already initialized with the same config.")

    def init_tts(self, tts_config: TTSConfig) -> None:
        if not self.tts_engine or (self.character_config.tts_config != tts_config):
            logger.info(f"Initializing TTS: {tts_config.tts_model}")
            self.tts_engine = TTSFactory.get_tts_engine(
                tts_config.tts_model,
                **getattr(tts_config, tts_config.tts_model.lower()).model_dump(),
            )
            # saving config should be done after successful initialization
            self.character_config.tts_config = tts_config
        else:
            logger.info("TTS already initialized with the same config.")

    def init_vad(self, vad_config: VADConfig) -> None:
        if vad_config.vad_model is None:
            logger.info("VAD is disabled.")
            self.vad_engine = None
            return

        if not self.vad_engine or (self.character_config.vad_config != vad_config):
            logger.info(f"Initializing VAD: {vad_config.vad_model}")
            self.vad_engine = VADFactory.get_vad_engine(
                vad_config.vad_model,
                **getattr(vad_config, vad_config.vad_model.lower()).model_dump(),
            )
            # saving config should be done after successful initialization
            self.character_config.vad_config = vad_config
        else:
            logger.info("VAD already initialized with the same config.")

    def persona_status(self):
        if self.persona is None:
            return None
        system = getattr(self.agent_engine, "_system", None)
        return dict(self.persona.status(), system_digest=self._agent_signature[1],
                    agent_system_digest=digest(system) if isinstance(system, str) else None)

    def _bind_persona(self):
        from .agent.agents.basic_memory_agent import BasicMemoryAgent
        if isinstance(self.agent_engine, BasicMemoryAgent):
            self.agent_engine.persona = self.persona

    def _remember(self, persona, prompt):
        self.persona = persona
        self.system_prompt = prompt
        self._agent_signature = (persona.content_digest, digest(prompt, self.mcp_prompt))
        logger.info("Compiled persona {} chars={}", persona.status(), len(prompt))

    async def init_agent(
        self,
        agent_config: AgentConfig,
        persona_prompt: str,
        character_config: CharacterConfig | None = None,
        *, adopted=None,
    ) -> None:
        """Initialize or update the LLM engine based on agent configuration."""
        logger.info(f"Initializing Agent: {agent_config.conversation_agent_choice}")

        effective_character_config = character_config or self.character_config
        if adopted is None:
            persona = resolve(effective_character_config, inline=persona_prompt)
            system_prompt = await self.construct_system_prompt(
                effective_character_config, persona_prompt, persona=persona)
        else:
            persona, system_prompt = adopted

        # Pass avatar to agent factory
        avatar = effective_character_config.avatar or ""  # Get avatar from config

        try:
            self.agent_engine = AgentFactory.create_agent(
                conversation_agent_choice=agent_config.conversation_agent_choice,
                agent_settings=agent_config.agent_settings.model_dump(),
                llm_configs=agent_config.llm_configs.model_dump(),
                local_only=getattr(self.config, "local_only", False),
                system_prompt=system_prompt,
                live2d_model=self.live2d_model,
                tts_preprocessor_config=effective_character_config.tts_preprocessor_config,
                character_avatar=avatar,
                system_config=self.system_config.model_dump(),
                tool_manager=self.tool_manager,
                tool_executor=self.tool_executor,
                mcp_prompt_string=self.mcp_prompt,
            )

            logger.debug(f"Agent choice: {agent_config.conversation_agent_choice}")
            self._remember(persona, system_prompt)
            self._bind_persona()

        except Exception as e:
            logger.error(f"Failed to initialize agent ({type(e).__name__})")
            raise

    def init_translate(self, translator_config: TranslatorConfig) -> None:
        """Initialize or update the translation engine based on the configuration."""

        if not translator_config.translate_audio:
            logger.debug("Translation is disabled.")
            return

        if (
            not self.translate_engine
            or self.character_config.tts_preprocessor_config.translator_config
            != translator_config
        ):
            logger.info(
                f"Initializing Translator: {translator_config.translate_provider}"
            )
            self.translate_engine = TranslateFactory.get_translator(
                translator_config.translate_provider,
                getattr(
                    translator_config, translator_config.translate_provider
                ).model_dump(),
            )
            self.character_config.tts_preprocessor_config.translator_config = (
                translator_config
            )
        else:
            logger.info("Translation already initialized with the same config.")

    async def refresh_system_prompt(self, *, adopted=None, matching_default=None) -> None:
        if not self.character_config or not self.agent_engine:
            return
        if adopted is None:
            role = self.character_config
            persona = resolve(role)
            prompt = await self.construct_system_prompt(role, role.persona_prompt, persona=persona)
        else:
            persona, prompt = adopted
        # Compile once. Stage each session's signature with its own MCP prompt.
        # publish restores even a setter that mutates its system before raising.
        staged = []
        for owner in (self, matching_default):
            if owner is None:
                continue
            candidate = copy(owner)
            candidate._remember(persona, prompt)
            staged.append((owner, candidate))
        self.publish(staged)

    # ==== utils

    def _append_prompt_section(
        self, parts: list[str], title: str, content: str
    ) -> None:
        content = (content or "").strip()
        if not content:
            return
        parts.append(f"[{title}]\n{content}")

    def _load_optional_prompt_path(self, prompt_path: str) -> str:
        prompt_path = (prompt_path or "").strip()
        if not prompt_path:
            return ""
        return prompt_loader.load_path(prompt_path)

    async def construct_system_prompt(
        self,
        character_config: CharacterConfig,
        persona_prompt: str,
        *, persona: Persona | None = None,
    ) -> str:
        """
        Build a layered system prompt.

        Parameters:
        - character_config (CharacterConfig): The active character configuration.
        - persona_prompt (str): The inline persona prompt fallback.

        Returns:
        - str: The final system prompt.
        """
        persona = persona or resolve(character_config, inline=persona_prompt)
        parts: list[str] = []
        tool_prompts = self.system_config.tool_prompts or {}

        response_contract_name = tool_prompts.get("response_contract_prompt", "")
        if response_contract_name:
            self._append_prompt_section(
                parts,
                "System Contract",
                prompt_loader.load_util(response_contract_name),
            )

        runtime_policy_name = tool_prompts.get("runtime_policy_prompt", "")
        if runtime_policy_name:
            self._append_prompt_section(
                parts,
                "Runtime Policy",
                prompt_loader.load_util(runtime_policy_name),
            )

        response_policy_name = tool_prompts.get("response_policy_prompt", "")
        if response_policy_name:
            self._append_prompt_section(
                parts,
                "Response Policy",
                prompt_loader.load_util(response_policy_name),
            )

        thinking_power = (
            getattr(self.system_config, "thinking_power", "normal")
            if self.system_config
            else "normal"
        )
        self._append_prompt_section(
            parts,
            "Conversation Strategy",
            ConversationStrategy.load_default().render(thinking_power),
        )

        self._append_prompt_section(parts, "Character Persona", persona.static_text)

        self._append_prompt_section(
            parts,
            "Project Context",
            self._load_optional_prompt_path(character_config.project_prompt_path),
        )

        self._append_prompt_section(
            parts,
            "Tool Use Policy",
            self._load_optional_prompt_path(character_config.tool_prompt_path),
        )

        response_style = self._load_optional_prompt_path(
            character_config.response_style_prompt_path
        )
        self._append_prompt_section(parts, "Response Style", response_style)

        live2d_prompt_name = tool_prompts.get("live2d_expression_prompt", "")
        if live2d_prompt_name:
            live2d_prompt = prompt_loader.load_util(live2d_prompt_name)
            if self.live2d_model:
                live2d_prompt = live2d_prompt.replace(
                    "[<insert_emomap_keys>]",
                    self.live2d_model.emo_str,
                )
            self._append_prompt_section(parts, "Expression Contract", live2d_prompt)

        reserved_names = {
            "response_contract_prompt",
            "runtime_policy_prompt",
            "response_policy_prompt",
            "live2d_expression_prompt",
            "group_conversation_prompt",
            "proactive_speak_prompt",
            "mcp_prompt",
        }
        for prompt_name, prompt_file in tool_prompts.items():
            if prompt_name in reserved_names:
                continue
            self._append_prompt_section(
                parts,
                prompt_name.replace("_", " ").title(),
                prompt_loader.load_util(prompt_file),
            )

        system_prompt = "\n\n".join(parts).strip()
        return system_prompt

    async def handle_config_switch(
        self,
        websocket: WebSocket,
        config_file_name: str,
    ) -> None:
        """
        Handle the configuration switch request.
        Change the configuration to a new config and notify the client.

        Parameters:
        - websocket (WebSocket): The WebSocket connection.
        - config_file_name (str): The name of the configuration file.
        """
        try:
            new_character_config_data = None

            if config_file_name == "conf.yaml":
                # Load base config
                new_character_config_data = read_yaml("conf.yaml").get(
                    "character_config"
                )
            else:
                # Load alternative config and merge with base config
                characters_dir = self.system_config.config_alts_dir
                file_path = os.path.normpath(
                    os.path.join(characters_dir, config_file_name)
                )
                if not file_path.startswith(characters_dir):
                    raise ValueError("Invalid configuration file path")

                alt_config_data = dict(read_yaml(file_path).get("character_config") or {})
                alt_config_data.setdefault("persona_package_path", "")

                # Start with original config data and perform a deep merge
                new_character_config_data = deep_merge(
                    self.config.character_config.model_dump(), alt_config_data
                )

            if new_character_config_data:
                new_config = {
                    "system_config": self.system_config.model_dump(),
                    "character_config": new_character_config_data,
                }
                new_config = validate_config(new_config)
                # A role list replaces the base list. Keep the Launcher Schedule
                # consumer across switches while respecting disabled/empty roles.
                previous = self.character_config.agent_config.agent_settings.basic_memory_agent
                incoming = new_config.character_config.agent_config.agent_settings.basic_memory_agent
                managed = bool(os.environ.get("KURO_CORE_INSTANCE")) or (
                    previous and "kuro-schedule" in (previous.mcp_enabled_servers or [])
                )
                if (managed and incoming and incoming.use_mcpp and incoming.mcp_enabled_servers
                        and "kuro-schedule" not in incoming.mcp_enabled_servers):
                    incoming.mcp_enabled_servers = [*incoming.mcp_enabled_servers, "kuro-schedule"]
                await self.load_from_config(new_config)  # Await the async load
                # Send responses to client
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "set-model-and-conf",
                            "model_info": self.live2d_model.model_info,
                            "character_name": self.character_config.character_name,
                            "conf_name": self.character_config.conf_name,
                            "conf_uid": self.character_config.conf_uid,
                        }
                    )
                )

                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "config-switched",
                            "message": f"Switched to config: {config_file_name}",
                        }
                    )
                )

                logger.info(f"Configuration switched to {config_file_name}")
            else:
                raise ValueError(
                    f"Failed to load configuration from {config_file_name}"
                )

        except Exception as e:
            logger.error(f"Error switching configuration ({type(e).__name__})")
            logger.debug(self)
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "error",
                        "message": f"Error switching configuration ({type(e).__name__})",
                    }
                )
            )
            raise e


def deep_merge(dict1, dict2):
    """
    Recursively merges dict2 into dict1, prioritizing values from dict2.
    """
    result = dict1.copy()
    for key, value in dict2.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result
