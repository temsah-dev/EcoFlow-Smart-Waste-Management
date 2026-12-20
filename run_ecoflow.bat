@echo off
setlocal
cd /d "%~dp0hardware_cv"

set "PORT=%~1"
if "%PORT%"=="" set "PORT=auto"

set "CAM=%~2"
if "%CAM%"=="" set "CAM=auto"

set "WEB_PORT=8000"

set "CV_PY=%~dp0hardware_cv\.venv\Scripts\python.exe"
if not exist "%CV_PY%" set "CV_PY=%~dp0hardware_cv\venv\Scripts\python.exe"
if not exist "%CV_PY%" set "CV_PY=C:\EcoFlow_SWMS\new_computer_vision\public4_cv_project\venv\Scripts\python.exe"
if not exist "%CV_PY%" set "CV_PY=python"

echo ==================================================================
echo   EcoFlow SWMS - Camera AI + Arduino + 4-Bin Local Website
echo   Arduino:        %PORT% (auto-detects COM port)
echo   Camera:         %CAM% (auto-picks external red-plate camera)
echo   Local Website:  http://127.0.0.1:%WEB_PORT%
echo ------------------------------------------------------------------
echo   1. Keep red plate empty and press [B] in camera window once
echo   2. Enter User ID on Arduino LCD/Keypad then press #
echo   3. Put waste -> AI boxes object, confirms type ^& sorts (+8%%)
echo   4. Press [C] in camera window to switch cameras if needed
echo ==================================================================

start "" cmd /c "timeout /t 4 /nobreak >nul && start http://127.0.0.1:%WEB_PORT%"

"%CV_PY%" -u scripts\ecoflow_bridge.py ^
    --port %PORT% ^
    --camera %CAM% ^
    --web-port %WEB_PORT% ^
    --cloud-url ""
pause
