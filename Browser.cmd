@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
title ToneMatch 4.2.2 - BROWSER
chcp 65001 >nul
if not exist "runtime\tmhost.exe" (
 echo Please extract the complete ZIP to a local folder first.
 popd
 pause
 exit /b 1
)
if not exist "models\parts.onnx" (
 echo Missing models\parts.onnx - please check ZIP extraction.
 popd
 pause
 exit /b 1
)
set "PATH=%CD%\runtime;%CD%\runtime\Lib\site-packages\onnxruntime\capi;%CD%\runtime\Lib\site-packages\numpy.libs;%PATH%"
echo Starting ToneMatch locally. Keep this console open.
"runtime\tmhost.exe" -B -X utf8 -u "start.py"
if errorlevel 1 (
 echo Launch failed. See README.txt and run Check.cmd for diagnostics.
 popd
 pause
 exit /b 1
)
popd
exit /b 0
