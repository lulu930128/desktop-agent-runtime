# Prompts

This directory contains utility prompts used in the Open-LLM-VTuber project. It also contains character persona packages.

## Examples of Utility Prompts

*   **Live2D Expressions:** Prompts that inform the LLM about available Live2D expressions.
*   **Tool Usage:** Prompts that guide the LLM on how to use available tools.
*   ... and many more.

## Character Persona Prompts

Kuro and Yuki use baseline packages under `persona/`. The character YAML binds
`persona_package_path` relative to the Open-LLM-VTuber root (absolute paths also work).
Manifest components are relative to the manifest. Reference metadata and fictional
examples are not conversation history. Keep Yuki's storage key `yumi_01` and asset
key `yumi`. Speech locale `zh-Hant` uses the `zh-TW` expression.

An explicit invalid package fails loading. Without a package, a nonblank legacy
file wins over inline text. Blank or BOM-only files fall back to inline text.
Reapply the profile, explicitly refresh or restart to load edits. Check the adopted
default and active digests at `/launcher/status`. Editing files alone does not
publish a version. For rollback restore the matching character YAML, model dictionary
and runtime code together and restart through the Launcher. Keep History and Memory.
