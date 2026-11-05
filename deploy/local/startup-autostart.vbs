' ZebraOps 本地栈 —— 登录后自动拉起
'
' 放在「启动」文件夹里即可（无需管理员权限）：
'   %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
'
' 为什么不用计划任务：schtasks 建 onlogon 任务在这台机器上被拒绝访问（需要提权）。
' 启动文件夹等效且免提权；如果你更想要计划任务，用管理员 PowerShell 执行：
'   schtasks /create /tn 'ZebraOps-LocalStack' /tr '"F:\code\ZebraAgent\deploy\local\start-all.cmd"' /sc onlogon /delay 0001:30 /f

Dim shell, cmd
Set shell = CreateObject("WScript.Shell")

' 等 90 秒：让 Docker Desktop、网络先起来，否则 compose 会连不上 daemon
WScript.Sleep 90000

cmd = "F:\code\ZebraAgent\deploy\local\start-all.cmd"
' 0 = 隐藏窗口，False = 不等待
shell.Run cmd, 0, False
