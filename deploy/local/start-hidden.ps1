# 以「脱离当前终端」的方式启动整套本地栈。
#
# 为什么必须这样起：
#   start-all.ps1 里每个服务用 `start /b` 启动，属于**调用它的那个控制台**。
#   如果直接在被托管的终端里跑 ps1（Hermes 终端、CI agent、SSH 会话），那边一超时、
#   Ctrl+C 或者会话回收，信号会发给整个控制台进程组 —— 4120/4122/4124/4125/4126
#   五个服务同时消失，而 Docker 容器（由服务管理器托管）毫发无损。
#   表现就是「项目突然挂了，但 docker ps 一切正常」。
#
#   Start-Process 会创建新的进程组，与调用者的控制台解耦；调用者退出不影响它。
#   （实测：起好后让调用方终端命令超时被 kill，5 个服务仍在。）
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-hidden.ps1
#   powershell ... -File start-hidden.ps1 -Args '-SkipDocker'

param(
  [string]$Args = ''
)

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here 'start-all.ps1'

$argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $script)
if ($Args) { $argList += $Args.Split(' ') }

Start-Process -FilePath 'powershell' -ArgumentList $argList -WindowStyle Hidden
Write-Host "[start-hidden] launched in background: $script $Args"
Write-Host "[start-hidden] log: F:\code\ZebraAgent\logs\boot-YYYYMMDD.log"
