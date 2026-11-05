@echo off
REM ZebraOps local stack - invoked by the Startup folder item (hidden window).
REM Log: F:\code\ZebraAgent\logsoot-YYYYMMDD.log
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0start-all.ps1"
exit /b %ERRORLEVEL%
