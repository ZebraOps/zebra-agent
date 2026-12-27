# 一把拉起 ZebraOps 本地栈（Windows / PowerShell）
#
# 设计取舍：
# - 只负责「把缺的拉起来」，已经在跑的服务不动（幂等，可反复执行）
# - 每一步都写日志，失败不中断后面的服务：一个服务挂不该让整栈起不来
# - 最后打印一张端口表，谁没起来一眼能看到
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-all.ps1
#   powershell ... -File start-all.ps1 -SkipDocker      # 只起 Python + 前端
#   powershell ... -File start-all.ps1 -SkipFrontend    # 不起 Vite（用 18080 上的构建产物）

param(
  [switch]$SkipDocker,
  [switch]$SkipFrontend
)

$ErrorActionPreference = 'Continue'
# 控制台按 UTF-8 输出，否则中文日志在 cmd/PS 窗口里是乱码
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

# 从 git-bash 继承环境时会同时出现 tmp 和 TMP 这类「只差大小写」的重复键，
# Start-Process 组装子进程环境时直接抛 ArgumentException（已添加项，关键字 tmp）。
# 这里把大小写重复的键去重，只留大写那份。从计划任务启动时本来就没有重复，无副作用。
$seenKey = @{}
foreach ($k in @([Environment]::GetEnvironmentVariables('Process').Keys)) {
  $up = $k.ToUpperInvariant()
  if ($seenKey.ContainsKey($up) -and $k -cne $up) {
    Remove-Item "Env:$k" -ErrorAction SilentlyContinue
  } else {
    $seenKey[$up] = $true
  }
}
$Root  = if ($env:ZEBRAOPS_ROOT)  { $env:ZEBRAOPS_ROOT }  else { 'F:/code/zebraops' }
$Agent = if ($env:ZEBRAAGENT_ROOT) { $env:ZEBRAAGENT_ROOT } else { 'F:/code/ZebraAgent' }
$LogDir = Join-Path $Agent 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir ("boot-{0}.log" -f (Get-Date -Format 'yyyyMMdd'))

function Write-Log([string]$msg) {
  $line = "[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $msg
  Write-Host $line
  Add-Content -Path $LogFile -Value $line -Encoding utf8
}

function Import-EnvFile([string]$path) {
  if (-not (Test-Path $path)) { return }
  Get-Content $path -Encoding utf8 | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith('#')) { return }
    $line = $line -replace '^export\s+', ''
    $i = $line.IndexOf('=')
    if ($i -le 0) { return }
    $k = $line.Substring(0, $i).Trim()
    $v = $line.Substring($i + 1).Trim()
    if ($v.StartsWith('"') -and $v.EndsWith('"') -and $v.Length -ge 2) { $v = $v.Substring(1, $v.Length - 2) }
    if ($v.StartsWith("'") -and $v.EndsWith("'") -and $v.Length -ge 2) { $v = $v.Substring(1, $v.Length - 2) }
    [Environment]::SetEnvironmentVariable($k, $v, 'Process')
  }
}

function Test-Port([int]$port) {
  try {
    $c = New-Object System.Net.Sockets.TcpClient
    $ok = $c.ConnectAsync('127.0.0.1', $port).Wait(400)
    $c.Close()
    return $ok
  } catch { return $false }
}

function Wait-Port([int]$port, [string]$name, [int]$timeoutSec = 40) {
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  while ((Get-Date) -lt $deadline) {
    if (Test-Port $port) { return $true }
    Start-Sleep -Milliseconds 500
  }
  Write-Log "  ! $name 在 ${timeoutSec}s 内没起来（端口 $port 未监听）"
  return $false
}

# 用 cmd /c 跑 .cmd 启动器。不走 Start-Process：从 git-bash 继承的环境里有 tmp/TMP
# 这种只差大小写的重复键，Start-Process 组装子进程环境时会抛「已添加项。字典中的关键字」。
# 也不用 cmd /c 直接拼命令行：引号 + 重定向混在一起，cmd 的 /c 解析会吃掉引号，
# 结果就是进程瞬间退出、日志文件是空的（踩过）。落成 .cmd 文件最稳，还能手工排查。
function Start-ServiceProcess {
  param(
    [string]$Key,
    [string]$WorkDir,
    [string[]]$EnvLines,
    [string]$Exe,
    [string[]]$ArgList
  )

  # 直接 spawn 目标进程，不经 cmd、不经 start /b。
  # 只有这样才能保证它不申请控制台：这台机器的默认终端是 Windows Terminal，
  # 控制台程序一申请控制台就会多出一个标题为 "cmd" 的终端窗口，关掉等于杀服务。
  # （DETACHED_PROCESS 见 spawn_detached.py）
  $envMap = @{}
  foreach ($line in $EnvLines) {
    if ($line -match '^\s*([^=]+)=(.*)$') { $envMap[$matches[1].Trim()] = $matches[2] }
  }

  # python.exe 是控制台程序：即使 DETACHED_PROCESS 也可能被 Windows Terminal 接走，
  # 桌面上就多出「F:\...\python.exe」窗口。pythonw.exe 是无控制台子系统版本，
  # 标准句柄已经重定向到日志文件，日志照样有。
  $spawnExe = $Exe
  if ($spawnExe.ToLower().EndsWith('python.exe')) {
    $pw = $spawnExe.Substring(0, $spawnExe.Length - 'python.exe'.Length) + 'pythonw.exe'
    if (Test-Path $pw) { $spawnExe = $pw }
  }

  $specPath = Join-Path $LogDir ("{0}.json" -f $Key)
  $spec = [ordered]@{
    exe  = ($spawnExe -replace '/', '\')
    args = @($ArgList)
    cwd  = ($WorkDir -replace '/', '\')
    log  = (Join-Path $LogDir ("{0}.log" -f $Key))
    env  = $envMap
  }
  $spec | ConvertTo-Json -Depth 6 | Set-Content -Path $specPath -Encoding utf8

  $spawner = Join-Path $PSScriptRoot 'spawn_detached.py'
  $rtExe = $null; $rtPre = @()
  if (Get-Command py -ErrorAction SilentlyContinue) {
    $rtExe = 'py'; $rtPre = @('-3')
  } elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $rtExe = 'python'
  }
  if (-not $rtExe -or -not (Test-Path $spawner)) {
    throw "无窗口启动需要 Python（py/python 未找到）或缺少 spawn_detached.py"
  }

  $out = & $rtExe @($rtPre + @($spawner, '--spec', $specPath)) 2>&1
  if ($LASTEXITCODE -ne 0) { throw ("spawn 失败：" + (($out | Out-String).Trim())) }

  $childPid = 0
  $first = ("$out" -split "`n")[0]
  if ($first -and [int]::TryParse($first.Trim(), [ref]$childPid)) { return $childPid }
  return 0
}

function New-Launcher([string]$key, [string]$workDir, [string[]]$envLines, [string]$exe, [string[]]$argList) {
  $log = Join-Path $LogDir ("{0}.log" -f $key)
  $lines = @('@echo off', ('cd /d "{0}"' -f ($workDir -replace '/', '\')))
  foreach ($e in $envLines) { if ($e) { $lines += ('set ' + $e) } }
  $inner = ('"{0}" {1} >> "{2}" 2>&1' -f ($exe -replace '/', '\'), ($argList -join ' '), $log)
  # start /b 让真正干活的进程与调用方彻底脱钩：否则它继承调用方的 stdout 管道，
  # 手工跑脚本时会出现「日志都写完了、命令还卡着不返回」。
  # 末尾把 start 自身的输出也丢进 nul：否则 cmd / start 这一层仍然继承调用方的 std 句柄，
  # 手工执行时 bash/CI 会一直等管道 EOF（表现是脚本跑完了但命令不返回）。
  $lines += ('start "" /b cmd /c "' + $inner + '" > nul 2>&1')
  $path = Join-Path $LogDir ("{0}.cmd" -f $key)
  Set-Content -Path $path -Value $lines -Encoding ascii
  return $path
}

Write-Log '========================================'
Write-Log 'ZebraOps 本地栈启动'
Write-Log "  ROOT=$Root"
Write-Log "  AGENT=$Agent"

# 环境变量：两个文件都读，stack.env 管服务端口/PG，.env 管密钥
Import-EnvFile (Join-Path $Agent 'deploy/local/stack.env')
# stack.env 里的每一项都要显式传给子进程：RBAC/RAG 的 config.py 默认值是 192.168.192.87，
# 不传 PG_SERVER 它就去连那个地址，冷启动时表现为「连库超时、服务起不来」。
$stackEnvLines = @()
$stackEnvPath = Join-Path $Agent 'deploy/local/stack.env'
if (Test-Path $stackEnvPath) {
  $stackEnvLines = Get-Content $stackEnvPath -Encoding utf8 |
    Where-Object { $_ -match '^\s*export\s+\w+=' } |
    ForEach-Object { ($_ -replace '^\s*export\s+', '').Trim() } |
    Where-Object { $_ -match '^\w+=' }
}
Import-EnvFile (Join-Path $Agent 'deploy/.env')
$env:PG_DB_RBAC = if ($env:PG_DB_RBAC) { $env:PG_DB_RBAC } else { 'zebra_rbac' }

$results = New-Object System.Collections.ArrayList
function Add-Result([string]$name, [int]$port, [bool]$up) {
  [void]$results.Add([pscustomobject]@{ Name = $name; Port = $port; Up = $up })
}

# ── 1. Docker：PG / Redis / Jenkins / Registry / Gateway / CICD / Edge ──
if (-not $SkipDocker) {
  Write-Log '── Docker 基础设施与应用容器 ──'
  # 开机自启场景：Docker Desktop 可能还在启动，先等 daemon 就绪（最多 180s）
  $dockerReady = $false
  for ($i = 0; $i -lt 60; $i++) {
    docker info *> $null
    if ($LASTEXITCODE -eq 0) { $dockerReady = $true; break }
    if ($i -eq 0) { Write-Log '  Docker daemon 还没就绪，等待中…' }
    Start-Sleep -Seconds 3
  }
  if (-not $dockerReady) {
    Write-Log '  ! Docker daemon 180s 内没有就绪，跳过容器（PostgreSQL/Gateway/CICD/Edge 会缺）'
  }
  $compose = @(
    (Join-Path $Agent 'deploy/docker-compose.infra.yml'),
    (Join-Path $Agent 'deploy/docker-compose.services.yml')
  ) | Where-Object { Test-Path $_ }
  if ($dockerReady) {
    foreach ($f in $compose) {
      docker compose -f $f up -d 2>&1 | ForEach-Object { Write-Log "  $_" }
    }
  }
  # PG 的宿主端口不是常量：Windows 保留端口段会占用 5432，stack.env 里已改成 15432。
  # 写死 5432 会在每次冷启动时报「PostgreSQL 没起来」，其实是端口对不上。
  $pgPort = 5432
  if ($env:PG_SERVER -match ':([0-9]+)$') { $pgPort = [int]$Matches[1] }
  $expect = @{ $pgPort = 'PostgreSQL'; 4121 = 'Gateway'; 4123 = 'CICD'; 18080 = 'Edge' }
  foreach ($p in $expect.Keys) {
    $ok = Wait-Port $p $expect[$p] 60
    [void]$results.Add([pscustomobject]@{ Name = $expect[$p]; Port = $p; Up = $ok })
  }
} else {
  Write-Log '── 跳过 Docker（-SkipDocker）──'
}

# ── 2. Python 服务 ──
Write-Log '── Python 服务 ──'

# 解释器逐个探测：agent 两个服务目前跑在 F:/code/.venv-mcp（装了 fastapi/uvicorn/openai），
# 不是 ZebraAgent 自己的 venv；写死任何一个，换机器就是 ModuleNotFoundError。
function Resolve-Python([string[]]$candidates) {
  foreach ($c in $candidates) {
    if ($c -and (Test-Path $c)) {
      & $c -c 'import uvicorn, fastapi' 2>$null | Out-Null
      if ($LASTEXITCODE -eq 0) { return $c }
    }
  }
  return $null
}

$PyRbac  = Join-Path $Root 'ZebraRBAC/.venv/Scripts/python.exe'
$PyRag   = Join-Path $Root 'ZebraRAG/.venv/Scripts/python.exe'
$PyOps   = Resolve-Python @(
  'F:/code/.venv-mcp/Scripts/python.exe',
  (Join-Path $Root 'ZebraAlert/.venv/Scripts/python.exe'),
  (Join-Path $Agent '.venv/Scripts/python.exe')
)
$PyAgent = Resolve-Python @(
  (Join-Path $Agent '.venv-agent/Scripts/python.exe'),
  'F:/code/.venv-mcp/Scripts/python.exe',
  (Join-Path $Agent '.venv/Scripts/python.exe')
)

$pyServices = @(
  @{ Key = 'rbac';      Name = 'RBAC';      Port = 4122; Py = $PyRbac;  WorkDir = (Join-Path $Root 'ZebraRBAC'); Mod = 'app.main:app';      PgDb = 'zebra_rbac' },
  @{ Key = 'rag';       Name = 'RAG';       Port = 4124; Py = $PyRag;   WorkDir = (Join-Path $Root 'ZebraRAG');  Mod = 'app.main:app';      PgDb = 'zebra_rag'  },
  @{ Key = 'agent_api'; Name = 'agent_api'; Port = 4125; Py = $PyAgent; WorkDir = $Agent;                        Mod = 'agent_api.app:app'; PgDb = 'zebra_cicd' },
  @{ Key = 'xiaoma';    Name = 'Xiaoma';    Port = 4126; Py = $PyAgent; WorkDir = $Agent;                        Mod = 'assistant.api:app'; PgDb = 'zebra_cicd' },
  # 本地模型桩：RAG 的 embedding / LLM 都指向 4199（stack.env 里配的）。
  # 它不是业务服务但是知识库链路的硬依赖：不起它，检索会拿到 502 并给出「答案生成失败」。
  @{ Key = 'stub';      Name = 'StubModel'; Port = 4199; Py = $PyAgent; WorkDir = $Agent;                        Script = 'tools/stub_model_server.py'; PgDb = 'zebra_cicd' },
  # 告警与调度：2026-11-24 重启电脑后发现这两个不在自启清单里，
  # 表现是「平台能登录，但告警页 502、任务调度 502」——手工起过很多次，这里补上。
  @{ Key = 'alert';     Name = 'ZebraAlert'; Port = 4127; Py = $PyOps; WorkDir = (Join-Path $Root 'ZebraAlert'); Mod = 'app.main:app'; PgDb = 'zebra_alert';
     Env = @("ZEBRA_ALERT_DSN=postgresql://$($env:PG_USER):$($env:PG_PASSWORD)@$($env:PG_SERVER)/zebra_alert",
             "ZEBRA_ALERT_CICD_DSN=postgresql://$($env:PG_USER):$($env:PG_PASSWORD)@$($env:PG_SERVER)/zebra_cicd",
             "ZEBRA_ALERT_JOB_URL=http://127.0.0.1:4128",
             "ZEBRA_ALERT_TOPOLOGY_URL=http://127.0.0.1:4125/api/topology",
             "ZEBRA_ALERT_RBAC_URL=http://127.0.0.1:4121",
             "ZEBRA_ALERT_SVC_USER=$(if ($env:ADMIN_USER) { $env:ADMIN_USER } else { 'admin' })",
             "ZEBRA_ALERT_SVC_PASSWORD=$(if ($env:ADMIN_PASS) { $env:ADMIN_PASS } else { 'admin123' })",
             "ZEBRA_ALERT_INTERNAL_SCHED=0") },
  @{ Key = 'job_a';     Name = 'ZebraJob-A'; Port = 4128; Py = $PyOps; WorkDir = (Join-Path $Root 'ZebraJob');   Mod = 'app.main:app'; PgDb = 'zebra_job';
     Env = @("ZEBRA_JOB_DSN=postgresql://$($env:PG_USER):$($env:PG_PASSWORD)@$($env:PG_SERVER)/zebra_job",
             "ZEBRA_JOB_NAME=job-a", "ZEBRA_JOB_AUTOINIT=1",
             "ZEBRA_JOB_CALLBACK_URL=http://127.0.0.1:4127/alert/api/ingest/job_failure") },
  @{ Key = 'job_b';     Name = 'ZebraJob-B'; Port = 4129; Py = $PyOps; WorkDir = (Join-Path $Root 'ZebraJob');   Mod = 'app.main:app'; PgDb = 'zebra_job';
     Env = @("ZEBRA_JOB_DSN=postgresql://$($env:PG_USER):$($env:PG_PASSWORD)@$($env:PG_SERVER)/zebra_job",
             "ZEBRA_JOB_NAME=job-b", "ZEBRA_JOB_AUTOINIT=0",
             "ZEBRA_JOB_CALLBACK_URL=http://127.0.0.1:4127/alert/api/ingest/job_failure") }
)

foreach ($svc in $pyServices) {
  $py = $svc.Py
  # Script 型服务（如本地模型桩）直接跑脚本；其余走 uvicorn
  $svcArgs = if ($svc.ContainsKey('Script')) { @($svc.Script) } `
    else { @('-m', 'uvicorn', $svc.Mod, '--host', '127.0.0.1', '--port', "$($svc.Port)") }
  # 启动器每次运行都重写：logs/<key>.cmd 是给人双击排查用的单服务入口。
  # 服务已经活着时若跳过生成，这个文件会永远停在旧配置 —— 实测 11-06 那份 rag.cmd
  # 里 PG 还是 5432、也没有任何模型变量，双击它等于用错的地址和错的模型起服务。
  if ($py -and (Test-Path $py)) {
    try {
      $svcEnv = if ($svc.ContainsKey('Env')) { $svc.Env } else { @() }
      $null = New-Launcher -key $svc.Key -workDir $svc.WorkDir `
        -envLines ($stackEnvLines + @("PG_DB=$($svc.PgDb)") + $svcEnv) -exe $py -argList $svcArgs
    } catch {
      Write-Log "  ! $($svc.Name)：启动器写入失败：$($_.Exception.Message)"
    }
  }
  if (Test-Port $svc.Port) {
    Write-Log "· $($svc.Name) 已在 $($svc.Port) 运行，跳过"
    [void]$results.Add([pscustomobject]@{ Name = $svc.Name; Port = $svc.Port; Up = $true })
    continue
  }
  if (-not $py -or -not (Test-Path $py)) {
    Write-Log "  ! $($svc.Name)：找不到能跑 fastapi/uvicorn 的 python（跳过）"
    [void]$results.Add([pscustomobject]@{ Name = $svc.Name; Port = $svc.Port; Up = $false })
    continue
  }
  $workDir = $svc.WorkDir
  Write-Log "→ 启动 $($svc.Name)（无窗口：$(Split-Path -Leaf $py) $($svcArgs -join ' ')）"
  try {
    $svcEnv = if ($svc.ContainsKey('Env')) { $svc.Env } else { @() }
    $null = Start-ServiceProcess -Key $svc.Key -WorkDir $workDir `
      -EnvLines ($stackEnvLines + @("PG_DB=$($svc.PgDb)") + $svcEnv) -Exe $py -ArgList $svcArgs
  } catch {
    Write-Log "  ! $($svc.Name) 启动失败：$($_.Exception.Message)"
  }
  $ok = Wait-Port $svc.Port $svc.Name 45
  [void]$results.Add([pscustomobject]@{ Name = $svc.Name; Port = $svc.Port; Up = $ok })
}

# ── 3. 前端 Vite（4120） ──
if (-not $SkipFrontend) {
  Write-Log '── 前端 ZebraAdmin ──'
  if (Test-Port 4120) {
    Write-Log '· ZebraAdmin 已在 4120 运行，跳过'
    Add-Result 'ZebraAdmin' 4120 $true
  } else {
    $adminDir = Join-Path $Root 'ZebraAdmin'
    # 本机 node 来自 Hermes 自带环境（...\hermes\node），没有 Program Files 下那份；
    # 直接调 npm.cmd 会因 shim 路径解析失败报 MODULE_NOT_FOUND。所以用 node 跑 vite 本体。
    $nodeBin = (Get-Command node -ErrorAction SilentlyContinue).Source
    $viteBin = Join-Path $adminDir 'node_modules/vite/bin/vite.js'
    if (-not $nodeBin -or -not (Test-Path $viteBin)) {
      Write-Log "  ! ZebraAdmin：找不到 node 或 vite（$viteBin）"
      Add-Result 'ZebraAdmin' 4120 $false
    } else {
      Write-Log "→ 启动 ZebraAdmin（无窗口：$nodeBin vite --port 4120）"
      try {
        $null = Start-ServiceProcess -Key 'zebra-admin' -WorkDir $adminDir `
          -EnvLines @() -Exe $nodeBin -ArgList @($viteBin, '--port', '4120', '--host', '127.0.0.1')
      } catch {
        Write-Log "  ! ZebraAdmin 启动失败：$($_.Exception.Message)"
      }
      $ok = Wait-Port 4120 'ZebraAdmin' 60
      Add-Result 'ZebraAdmin' 4120 $ok
    }
  }
}

# ── 4. 官网 ZebraWeb（5173）+ Cloudflare 隧道 ──
# 为什么放这里：公网入口是 cloudflared → 边缘 nginx(18080) → 上游服务；
# 重启后隧道不起，站点就是「本机全绿、外网打不开」——这种状态最难自己发现。
if (-not $SkipFrontend) {
  Write-Log '── 官网 ZebraWeb ──'
  if (Test-Port 5173) {
    Write-Log '· ZebraWeb 已在 5173 运行，跳过'
    Add-Result 'ZebraWeb' 5173 $true
  } else {
    $webDir = Join-Path $Root 'ZebraWeb'
    $nodeBin = (Get-Command node -ErrorAction SilentlyContinue).Source
    $viteBin = Join-Path $webDir 'node_modules/vite/bin/vite.js'
    if (-not $nodeBin -or -not (Test-Path $viteBin)) {
      Write-Log "  ! ZebraWeb：找不到 node 或 vite（$viteBin）"
      Add-Result 'ZebraWeb' 5173 $false
    } else {
      Write-Log "→ 启动 ZebraWeb（无窗口：$nodeBin vite --port 5173）"
      try {
        $null = Start-ServiceProcess -Key 'zebra-web' -WorkDir $webDir `
          -EnvLines @() -Exe $nodeBin -ArgList @($viteBin, '--port', '5173', '--host', '127.0.0.1')
      } catch {
        Write-Log "  ! ZebraWeb 启动失败：$($_.Exception.Message)"
      }
      Add-Result 'ZebraWeb' 5173 (Wait-Port 5173 'ZebraWeb' 60)
    }
  }
}

Write-Log '── Cloudflare 隧道 ──'
$cfBin = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
$cfCfg = Join-Path $HOME '.cloudflared/config.yml'
if (Get-Process cloudflared -ErrorAction SilentlyContinue) {
  Write-Log '· cloudflared 已在运行，跳过'
} elseif (-not $cfBin -or -not (Test-Path $cfCfg)) {
  Write-Log "  ! 找不到 cloudflared 或配置（$cfCfg）——公网入口不会起来"
} else {
  Write-Log "→ 启动 cloudflared（无窗口：tunnel run）"
  try {
    $null = Start-ServiceProcess -Key 'cloudflared' -WorkDir $Agent `
      -EnvLines @() -Exe $cfBin -ArgList @('tunnel', '--config', $cfCfg, 'run')
  } catch {
    Write-Log "  ! cloudflared 启动失败：$($_.Exception.Message)"
  }
}

# ── 5. 汇总 ──
Write-Log '========================================'
Write-Log '启动结果：'
$bad = 0
foreach ($r in $results) {
  $flag = if ($r.Up) { 'OK  ' } else { 'FAIL'; if (-not $r.Up) { $bad++ } }
  Write-Log ("  [{0}] {1,-12} :{2}" -f $flag, $r.Name, $r.Port)
}
Write-Log ("入口：http://127.0.0.1:4120 （边缘 nginx：http://127.0.0.1:18080）")
Write-Log ("有 {0} 个服务没起来；日志在 {1}" -f $bad, $LogDir)
Write-Log '========================================'
exit $(if ($bad -eq 0) { 0 } else { 1 })
