@echo off
title BHUMI AI - Desktop Companion
cd /d "%~dp0"
echo =========================================================
echo   Starting BHUMI AI Anime Desktop Companion
echo   Say "Bhumi" anytime! Tray icon + Ctrl+Alt+B ready.
echo =========================================================
python desktop_companion.py %*
