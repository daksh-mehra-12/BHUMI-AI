@echo off
title BHUMI AI - 3D Emotionally Intelligent Agentic OS
cd /d "%~dp0"
echo =========================================================
echo   Starting BHUMI AI on Live Windows Desktop
echo   Say "Bhumi" once Immersive Companion opens!
echo =========================================================
python -c "import edge_tts" >nul 2>&1
if errorlevel 1 (
    echo Installing Hindi neural voice engine ^(edge-tts^)...
    python -m pip install edge-tts --quiet
)
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8000" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
)
python run.py
pause
