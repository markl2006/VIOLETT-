@echo off
title VIOLETT 24/7 Neural Hub & Autonomous Daemon
echo =========================================================================
echo Starting Project VIOLETT 24/7 Autonomous Hub on NVIDIA RTX 5080...
echo =========================================================================
cd /d "%~dp0"
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" violett_daemon.py
pause
