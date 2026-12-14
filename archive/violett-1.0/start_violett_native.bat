@echo off
setlocal
set "VIOLETT_NATIVE_HOME=%LOCALAPPDATA%\Violett\native-b12359"
if not defined VIOLETT_NATIVE_PORT set "VIOLETT_NATIVE_PORT=8081"

if not exist "%VIOLETT_NATIVE_HOME%\runtime\llama-server.exe" goto missing
if not exist "%VIOLETT_NATIVE_HOME%\audio-q4.gguf" goto missing
if not exist "%VIOLETT_NATIVE_HOME%\mmproj-q4.gguf" goto missing

"%VIOLETT_NATIVE_HOME%\runtime\llama-server.exe" ^
    -m "%VIOLETT_NATIVE_HOME%\audio-q4.gguf" ^
    --mmproj "%VIOLETT_NATIVE_HOME%\mmproj-q4.gguf" ^
    --host 127.0.0.1 --port "%VIOLETT_NATIVE_PORT%" ^
    --device Vulkan0 --mmproj-device Vulkan0 -ngl 99 --fit off ^
    -c 4096 -np 1 --temp 0 --reasoning off
exit /b %errorlevel%

:missing
echo VIOLETT native runtime or model files are missing from %VIOLETT_NATIVE_HOME%.
echo See the VIOLETT section of README.md for the Windows setup.
pause
exit /b 1
