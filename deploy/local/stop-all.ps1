# 停掉本地栈：按端口找进程，只杀「占着这些端口的进程」
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/stop-all.ps1
#       ... -StopDocker   顺带把 docker 容器也停掉

param([switch]$StopDocker)

$Root  = if ($env:ZEBRAOPS_ROOT)  { $env:ZEBRAOPS_ROOT }  else { 'F:/code/zebraops' }
$Agent = if ($env:ZEBRAAGENT_ROOT) { $env:ZEBRAAGENT_ROOT } else { 'F:/code/ZebraAgent' }

$ports = [ordered]@{
  4120 = 'ZebraAdmin (Vite)'
  4126 = '小马'
  4125 = 'agent_api'
  4124 = 'RAG'
  4122 = 'RBAC'
}

foreach ($p in $ports.Keys) {
  $conn = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $conn) { Write-Host "· $($ports[$p]) :$p 没在跑"; continue }
  $procId = $conn.OwningProcess
  try {
    Stop-Process -Id $procId -Force -ErrorAction Stop
    Write-Host "× $($ports[$p]) :$p (PID $procId) 已停"
  } catch {
    Write-Host "! $($ports[$p]) :$p (PID $procId) 停止失败：$($_.Exception.Message)"
  }
}

if ($StopDocker) {
  Write-Host '── 停止 docker 容器 ──'
  foreach ($f in @('deploy/docker-compose.services.yml', 'deploy/docker-compose.infra.yml')) {
    $path = Join-Path $Agent $f
    if (Test-Path $path) { docker compose -f $path stop }
  }
}

# 前端自动构建监听（frontend_autobuild.py，不占端口，按命令行匹配）
$ab = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -like '*frontend_autobuild.py*' }
if ($ab) {
  foreach ($x in $ab) {
    try { Stop-Process -Id $x.ProcessId -Force -ErrorAction Stop; Write-Host "× 前端自动构建 (PID $($x.ProcessId)) 已停" }
    catch { Write-Host "! 前端自动构建 (PID $($x.ProcessId)) 停止失败：$($_.Exception.Message)" }
  }
} else {
  Write-Host '· 前端自动构建 没在跑'
}
