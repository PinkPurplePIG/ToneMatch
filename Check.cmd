@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
title ToneMatch 4.2.2 - LOCAL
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
echo Testing the local engine. Please wait.
"runtime\tmhost.exe" -B -X utf8 -u "check_ai.py"
if errorlevel 1 (
 echo Diagnostics failed. See the error above and README.txt.
 popd
 pause
 exit /b 1
)
pause
popd
exit /b 0
