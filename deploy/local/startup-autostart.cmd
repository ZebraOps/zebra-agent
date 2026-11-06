@echo off
REM ZebraOps local stack - startup entry (run at logon).
REM
REM Why not a .vbs: WScript.Shell.Run fails silently on this box (cscript returns 0,
REM powershell never starts, no new boot log section). Use cmd -> start-hidden.ps1,
REM which is verified (new process group + hidden window).
REM
REM start-all.ps1 waits for the Docker daemon itself, so no extra sleep is needed.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-hidden.ps1"
exit /b 0
