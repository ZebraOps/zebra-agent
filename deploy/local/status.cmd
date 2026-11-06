@echo off
REM Quick health check for the local ZebraOps stack (no window juggling needed).
REM Usage: deploy\local\status.cmd
setlocal
set PORTS=4120 4121 4122 4123 4124 4125 4126 18080
echo === ZebraOps local stack ===
for %%p in (%PORTS%) do (
  powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 4 -Uri 'http://127.0.0.1:%%p/' -ErrorAction Stop; '{0,-6} {1}' -f %%p, $r.StatusCode } catch { $c = $_.Exception.Response.StatusCode.value__; if ($c) { '{0,-6} {1}' -f %%p, $c } else { '{0,-6} DOWN' -f %%p } }"
)
echo.
echo Entry: http://127.0.0.1:4120/   Edge: http://127.0.0.1:18080/
echo Start: powershell -NoProfile -ExecutionPolicy Bypass -File %~dp0start-hidden.ps1
endlocal
