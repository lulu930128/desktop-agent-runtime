@echo off
setlocal
pushd "%~dp0" || exit /b 1
"envs\kuro-llm310\python.exe" -X utf8 -m kuro_launcher.cli %*
set "rc=%errorlevel%"
popd
exit /b %rc%
