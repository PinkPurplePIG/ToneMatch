@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "ToneMatch.exe" (
 echo Please extract the complete Windows ZIP first.
 pause
 exit /b 1
)
start "" "%CD%\ToneMatch.exe" --cpu
popd
