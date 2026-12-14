@echo off
setlocal
title VIOLETT Host Manager
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0tools\prime_host\manage.ps1" %*
exit /b %errorlevel%
