@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title ToneMatch 4.2.2 - Desktop
pushd "%~dp0" || exit /b 1
if not exist "runtime\tmhost.exe" (
  echo Missing runtime. Please extract the complete ZIP to a local folder first.
  popd
  pause
  exit /b 1
)
"runtime\tmhost.exe" -B -X utf8 -u "shortcut.py"
set "result=%errorlevel%"
popd
pause
exit /b %result%
