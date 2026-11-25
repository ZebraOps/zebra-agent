# 运维手册（本地全栈）

> 适用：本机 Windows 11 + Docker Desktop + kind 的完整栈。生产化前的一切都在这里跑。

## 1. 启动顺序

> **一条命令起全套（含重启电脑后）**
>
> ```bash
> powershell -NoProfile -ExecutionPolicy Bypass -File F:/code/ZebraAgent/deploy/local/start-hidden.ps1
> ```
>
> 用 `Start-Process` 另起进程组（与调用终端解耦），拉起 Docker 容器 + 13 个宿主服务
> （RBAC 4122 / RAG 4124 / agent_api 4125 / 小马 4126 / stub 4199 / **ZebraAlert 4127** /
> **ZebraJob-A 4128** / **ZebraJob-B 4129** / ZebraAdmin 4120 / **ZebraWeb 5173**）**和 Cloudflare 隧道**。
> 幂等：已在跑的服务跳过；日志 `logs/boot-YYYYMMDD.log`，末行 `有 0 个服务没起来` 即全绿。
>
> **开机自启** = 计划任务 `ZebraOps-LocalStack`（用户登录后延迟 60s 触发，失败重试 3 次 × 2 分钟）：
>
> ```powershell
> schtasks /run /tn ZebraOps-LocalStack                 # 手动触发一次
> Get-ScheduledTaskInfo -TaskName ZebraOps-LocalStack   # 上次结果，0 = 成功
> ```
>
> 为什么挂在「登录后」而不是「开机时」：Docker Desktop 与用户会话绑定，开机时它还没起来，
> 脚本会等到超时并报 PG 不可用；60s 是留给 Docker 的时间。



> **入口只有一层**：`zebra-edge`（nginx 容器，`127.0.0.1:18080`）托管前端构建产物、反代全部 API，
> 并做登录限速与安全头。其余服务只绑回环或只在 docker 内网，公网入口仅 Cloudflare Tunnel。
> 前端改动要先 `npm run build` 出 `dist`（edge 直接挂载这个目录），否则线上看到的是旧包。

```bash
# ① 基础设施（PG / Jenkins / registry）
cd F:/code/ZebraAgent
docker compose -f deploy/docker-compose.infra.yml up -d

# ② 服务容器（gateway / cicd）+ 边缘入口 edge
docker compose -f deploy/docker-compose.services.yml up -d --build

# ③ 本机 Python 服务（RBAC 4122 / RAG 4124 / 控制面 4125 / 小马 4126）
cd F:/code/zebraops/ZebraRBAC && ./start.sh
cd F:/code/zebraops/ZebraRAG  && ./start.sh
cd F:/code/ZebraAgent && F:/code/.venv-mcp/Scripts/python.exe -m uvicorn agent_api.app:app --host 127.0.0.1 --port 4125
cd F:/code/ZebraAgent && F:/code/.venv-mcp/Scripts/python.exe -m assistant.api

# ④ 前端开发（只监听 127.0.0.1，不再对局域网/公网开放）
cd F:/code/zebraops/ZebraAdmin && npm run dev
```

### 端口绑定一览（2026-11-04 收敛后）

| 端口 | 进程/容器 | 绑定 | 谁能访问 |
|---|---|---|---|
| 18080 | zebra-edge（nginx） | `127.0.0.1` | 本机 + cloudflared |
| 4120 | Vite dev | `127.0.0.1` | 本机 |
| 4121 / 4123 | gateway / cicd | `127.0.0.1` + docker 内网 | 本机 + 容器 |
| 4122 / 4124 | RBAC / RAG | `127.0.0.1` | 本机 + 容器（经 host.docker.internal） |
| 4125 / 4126 | 控制面 / 小马 | `127.0.0.1` | 本机 + edge |
| 5432 / 9080 / 50000 | PG / Jenkins | `127.0.0.1` | 本机 + 容器 |
| 5000 | registry | `0.0.0.0` | **仍对局域网开放**（kind 拉镜像需要，待改造） |

Docker Desktop 的 `host.docker.internal` 能直连宿主 `127.0.0.1` 上的服务，所以宿主进程不需要绑 `0.0.0.0`。

## 2. 健康检查（一次看全）

```bash
for p in 4121 4122 4123 4124 4125 4126; do
  echo "$p -> $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$p/health)"
done
```

期望：全部 200。前端 4120 直接开页面。

## 3. 常见故障对照表

| 现象 | 根因 | 处理 |
|---|---|---|
| `agent_api` 启动报 `attempted relative import with no known parent package` | 在 `agent_api/` 目录里用 `app:app` | 回到仓库根，用 `-m uvicorn agent_api.app:app` |
| 页面白屏 + Vite 报 `Unterminated string constant` | 用脚本生成 `.tsx`，`\n` 被写成真实换行 | 改 `String.fromCharCode(10)`，源码用 patch/write_file 直接写 |
| 能力页/审批台空白但 `tsc` 通过 | 同上——`tsc` 通过 ≠ Vite 能编译 | 拉一次模块 URL：`curl -o /dev/null -w "%{http_code}" http://127.0.0.1:4120/src/views/...` |
| 网关 403 且 body 为空、带 `Vary: Origin` | CORS 白名单没含该来源 | 加进 `ZEBRA_GW_APP_ALLOWORIGINS` |
| 网关 401 | JWT 过期，或 RBAC 与 Gateway 的 `SECRET_KEY` 不一致 | 重新登录；核对两侧密钥 |
| CICD 连 K8s 报 `root certificates file with insecure flag` | `skip_verify=true` 时仍传了 `CAData` | 跳过验证时清空 `CAData` |
| CICD 连 K8s 报 `failed to find any PEM data` | kubeconfig 证书是 base64 被当 PEM | `normalizeCertData()` 兼容两种格式 |
| 小马审批通过但没执行 | 批准后没有续跑 | 审批单必须带 `session_id`，批准时调 `POST /assistant/resume` |
| 会话标题变成答案本身 | 模型把答案当标题写回 | `titles.summarize` 拒绝"标题=答案或答案前缀" |
| `go build` 报 `cannot write multiple packages to non-directory` | `-o /dev/null ./...` 用法错 | 用 `go build ./...`，`GOTMPDIR` 指到 `$LOCALAPPDATA/Temp/gobuild` |
| `git push` 卡住无输出 | Windows Git Credential Manager 弹窗（不可见） | `-c credential.helper=` 清空凭据管理器，用临时 remote |
| docker pull 超时 | 国内网络 | 镜像源 `docker.m.daocloud.io` |

## 4. 端口占用排查

```bash
netstat -ano | grep -E "412[0-6] .*LISTENING" | head
```

**重启本机 Python 服务必须走这四步**，否则很容易起成“以为重启了、其实还是旧进程”（端口被占时新进程会直接 exit，日志里只有一行 `Errno 10048`）：

```bash
# ① 拿到真正在监听的 PID（不是 TIME_WAIT 那些）
netstat -ano | grep ":4125 .*LISTENING"

# ② 杀进程。git-bash 下 taskkill //PID 会被 MSYS 改写参数导致失败，
#    用 python 走 subprocess 最稳：
python -c "import subprocess;subprocess.run(['taskkill','/PID','<pid>','/F'])"

# ③ 确认端口真的释放（列表为空才算释放）
netstat -ano | grep ":4125 .*LISTENING"

# ④ 起服务后：health 只能证明进程活着，必须再打一条**真实业务请求**
curl -s http://127.0.0.1:4125/health
curl -s http://127.0.0.1:4125/api/incidents?state=all&limit=5 -H "Authorization: Bearer <token>"
```

> 判断“跑的是新代码”的硬证据是业务响应里出现新字段（例如 `total`），不是 `/health` 返回 200。
> 另外：**同一个端口只能起一个实例**，重复启动的第二个会以 `exit 1/3` 退出并在日志里写 `Errno 10048`。看到这个报错先查端口，别改代码。

## 5. 数据库

```bash
# 进 PG
docker exec -it zebra-pg psql -U zebra -d zebra_cicd

# 看一下最近 5 次工具调用和验证结果
SELECT id, tool_name, action, exec_state, verify_status
FROM agent_tool_call ORDER BY id DESC LIMIT 5;

# 写入对账（应为 0）
SELECT count(*) FROM v_orphan_writes;

# 待审批
SELECT id, status, tool_name, created_at FROM agent_approval
WHERE status IN ('pending','approved') ORDER BY id DESC LIMIT 10;
```

## 6. 重建某条链路

| 目标 | 命令 |
|---|---|
| 重建 CICD 容器 | `docker compose -f deploy/docker-compose.services.yml up -d --build cicd` |
| 重建网关 | 同上，服务名换 `gateway` |
| 重建 RBAC 表 | `cd ZebraRBAC && python init_db.py`（会重建，慎用） |
| 重装 kind 集群 | `kind delete cluster --name zebra && kind create cluster --name zebra --image docker.m.daocloud.io/kindest/node:v1.31.0` |
| 更新小马技能 | 页面「能力管理 → 技能 → 编辑」，DB 为准 |

## 7. 测试

```bash
cd F:/code/ZebraAgent
F:/code/.venv-mcp/Scripts/python.exe -m pytest tests -q
```

当前 **90+ passed**。前端：`cd ZebraAdmin && npx tsc --noEmit`，必须 0 错误。

## 8. 凭据

| 位置 | 内容 | 是否入库 |
|---|---|---|
| `ZebraAgent/deploy/.env` | PG / JWT / 模型 key / GitLab token | 否 |
| `ZebraAgent/deploy/local/stack.env` | 本地运行环境 | 否（模板 `.example` 入库） |
| `zebraops/ZebraRBAC/.env` | PG 连接 | 否（模板 `.env.example` 入库） |
| `configs.yaml`（Go 服务） | 敏感字段已清空 | 是（值由环境变量注入） |

**任何 token / 口令 / key 都不得进代码、进 Notion、进聊天。**

### 管理员口令

仓库里**不再有任何管理员口令**（README 的示例、`create_admin.py` 的初始值都已清掉）。
口令只存在于数据库的 bcrypt 哈希里，明文只在设置它的那一刻经过终端。

```bash
# 忘记口令 / 换口令：交互输入两次，不回显、不进 shell 历史
cd F:/code/zebraops/ZebraRBAC
../.venv-rbac/Scripts/python.exe scripts/reset_password.py admin

# 首次初始化（账号不存在时）：同样交互输入；自动化可临时用 ZEBRA_ADMIN_PASSWORD
../.venv-rbac/Scripts/python.exe create_admin.py
```

`create_admin.py` 在账号已存在时**不会覆盖**，避免误改线上账号；
`reset_password.py` 会顺带把 `status` 置为 `0`、清空 `disable_at`，
所以「口令对了仍登不上」时先怀疑账号被禁用，用这个脚本一次性拉回正常态。

## 重建 Gateway / CICD 镜像

源码改了之后，容器里跑的还是旧镜像（`docker ps` 里的启动时间骗人，
要看 `docker images` 的 `CreatedSince`）。

正常做法：

```bash
cd F:/code/ZebraAgent
docker compose -f deploy/docker-compose.services.yml --env-file deploy/.env build gateway cicd
docker compose -f deploy/docker-compose.services.yml --env-file deploy/.env up -d --no-build gateway cicd
```

**已知坑（Windows + Docker Desktop）**：`docker compose build` 会**间歇性**直接失败，
报

```
GetFileAttributesEx F:\f\code\ZebraAgent\docs\.hermes-tmp.XXXX: 
或者 GetFileAttributesEx F:\c\Users\<user>\AppData\Local\Temp\.hermes-tmp.XXXX: 
The system cannot find the path specified.
```

路径里 `F:\f\code\...` / `F:\c\Users\...` 是把 git-bash 的 MSYS 路径（`/f/code/...`、
`/c/Users/...`）又拼了一次盘符。同一条命令有时成功（exit 0）、有时报这个错，
试过 `COMPOSE_BAKE=false`、切 PowerShell、`env -u PWD`、`docker builder prune`，
都不能稳定复现或消除，所以**不要在这上面耗时间**——它属 Docker Desktop 侧的
路径/文件监听问题，不是仓库配置的问题。

绕过办法（稳定可用）：把 `dockerfile_inline` 的内容落到一个临时 Dockerfile，直接用
`docker build` 构建（不经过 compose 的 bake 阶段），再 `up -d --no-build` 换容器：

```bash
docker build -f "$LOCALAPPDATA/Temp/Dockerfile.gateway" -t zebra-gateway:local F:/code/zebraops/ZebraGateway
docker build -f "$LOCALAPPDATA/Temp/Dockerfile.cicd"    -t zebra-cicd:local    F:/code/zebraops/ZebraCICD
```

Dockerfile 内容与 compose 里的 `dockerfile_inline` 保持一致即可。

**判断是否真的生效**：别信 `docker ps` 的启动时间，看镜像和容器分别用的是哪个：

```bash
docker images --format '{{.CreatedSince}} {{.Repository}}:{{.Tag}}' | grep zebra
docker inspect zebra-gateway --format '{{.Image}}'   # 与上面的 IMAGE ID 对比
```

## 登录成功后所有接口 401（登录页打转）

现象：能登录（`POST /rbac/login/access-token` 返回 token），但进入首页后所有接口都是 401，
前端不断被踢回登录页。

根因：**RBAC 与 Gateway 的 JWT 密钥不一致**。RBAC 用 `SECRET_KEY` 签发，Gateway 用
`JWT_SECRET` 验签，只要两个值不同，签出来的 token 在网关侧就是「无效的 Token」。

自检（不打印密钥，只比哈希）：

```bash
cd F:/code/zebraAgent
docker exec zebra-gateway sh -c 'echo -n "$ZEBRA_GW_APP_JWTSECRET" | sha256sum'
python - <<'PY'
import hashlib, re, pathlib
v = [l for l in pathlib.Path("deploy/local/stack.env").read_text(encoding="utf-8").splitlines() if l.startswith("export SECRET_KEY=")][0].split("=",1)[1]
print(hashlib.sha256(v.encode()).hexdigest())
PY
```

两个哈希必须一致。不一致就把 `stack.env` 的 `SECRET_KEY` 改成 `deploy/.env` 里 `JWT_SECRET` 的值，
再重启 RBAC（`start-all.ps1 -SkipDocker -SkipFrontend` 会只拉起缺的服务，不会重启动过的）。

这不是理论问题：2026-11-06 切换成 start-all 启动时就踩到了——`stack.env` 里带着一个旧的
`SECRET_KEY`，与 `JWT_SECRET` 不同，整站登录后全 401。

## 所有 /rbac、/cicd 请求 502（但直连 4121 正常）

现象：浏览器/curl 访问 `https://zebra.zops.org.cn/rbac/login/access-token` 返回 **502 Bad Gateway**
（nginx 页面），但本机 `curl http://127.0.0.1:4121/rbac/login/access-token` 是 **200**。

根因：**nginx 缓存了网关容器的旧 IP**。`upstream gateway { server gateway:4121; }` 这种写法只在
nginx 启动时解析一次域名；`docker compose up --force-recreate`（换镜像、改配置都会触发）会给
网关分配新 IP，而 nginx 还指着旧 IP → 连不上 → 502。

修法（已落地在 `deploy/nginx/default.conf`）：把 upstream 换成变量 + Docker 内置 DNS，
让 nginx 按 10s TTL 重新解析：

```nginx
resolver 127.0.0.11 valid=10s ipv6=off;
server {
    set $zb_gateway gateway:4121;
    location /rbac/ { proxy_pass http://$zb_gateway; ... }
}
```

临时救急（不用改配置时）：`docker exec zebra-edge nginx -s reload`。

**怎么区分是谁的锅**：`docker exec zebra-edge wget -qO- http://gateway:4121/` 能拿到 401 =
容器网络通，问题在 nginx 的解析；连不上 = 网关真的挂了。

## 让 kind 节点能拉本地 registry（http://172.19.0.1:5000）

本地镜像仓库是 `registry:2`，只开 HTTP；kind 节点的 containerd 默认只认 HTTPS，
结果 Pod 一直 `ImagePullBackOff`，而 Deployment 本身是「部署成功」的——
这种分裂最容易被误判成应用问题。

在 **kind 节点容器内**做两件事（节点一旦重建就要重做）：

```bash
docker exec zebra-control-plane sh -c 'mkdir -p "/etc/containerd/certs.d/172.19.0.1:5000" && cat > "/etc/containerd/certs.d/172.19.0.1:5000/hosts.toml" <<TOML
server = "http://172.19.0.1:5000"

[host."http://172.19.0.1:5000"]
  capabilities = ["pull", "resolve"]
  skip_verify = true
TOML'

# 让 containerd 读取 certs.d（已有 config_path 就跳过）
docker exec zebra-control-plane sh -c "grep -q config_path /etc/containerd/config.toml || \
  printf '\n[plugins.\"io.containerd.grpc.v1.cri\".registry]\n  config_path = \"/etc/containerd/certs.d\"\n' >> /etc/containerd/config.toml"

docker exec zebra-control-plane systemctl restart containerd
docker exec zebra-control-plane kubectl delete pod -n default -l app=zebra-demo --wait=false
```

为什么要用 `172.19.0.1`（docker 网桥地址）而不是 `localhost:5000`：
Jenkins 推镜像时用的是**宿主机** docker daemon（挂载 docker.sock），对它来说
`localhost:5000` 就是本机 registry，能直接 push；但 kind 节点是另一个容器，
它眼里的 localhost 是自己，只能走网桥地址。

## 本地栈「突然挂了」但 docker ps 一切正常

### 现象

```
4120 / 4122 / 4124 / 4125 / 4126 全部 000（连接被拒）
docker ps：cicd / gateway / pg / redis / jenkins / registry 全部 Up
zebra-admin.log 里有一行 ^C
```

### 根因

`start-all.ps1` 用 `start /b` 起服务，这些进程**属于调用它的那个控制台**。
如果在被托管的终端里直接跑 ps1（Hermes 终端、CI agent、SSH 会话），那边一旦
超时 / Ctrl+C / 会话回收，信号发给整个控制台进程组 → 5 个 Python/Vite 服务一起消失，
而 Docker 容器由服务管理器托管，毫发无损。

这不是服务自己崩的，别去翻应用日志。

### 正确启动方式

```powershell
# 脱离当前终端（新进程组 + 隐藏窗口），已验证：起好后让调用方终端超时被 kill，服务仍在
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-hidden.ps1
powershell ... -File start-hidden.ps1 -Args '-SkipDocker'
```

它只是 `Start-Process powershell -WindowStyle Hidden -File start-all.ps1`，
**不要**在托管终端里直接 `-File start-all.ps1`（那正是会被带走的用法）。

### 开机自启

`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ZebraOps-LocalStack.cmd`
→ `deploy/local/startup-autostart.cmd` → `start-hidden.ps1`。

**这台机器上 WScript.Shell.Run 不可靠**：`cscript //nologo xxx.vbs` 返回 0，
但 powershell 根本没启动、boot 日志没有新段落，排查不到原因。原 `startup-autostart.vbs`
就是这个毛病，已换成 .cmd。顺带一提：Startup 目录里其它 `.vbs`（cloudflared、
Hermes_Gateway）可能同样静默失效，需要时各自核对。

### 排查顺序

1. `for p in 4120 4122 4124 4125 4126; do curl -s -o /dev/null -w "$p=%{http_code}
" http://127.0.0.1:$p/; done`
2. 有 000 就去 `logs/boot-YYYYMMDD.log` 看最后一次启动段落是否在你操作之前
3. `tail -3 logs/zebra-admin.log`：出现 `^C` 就是被人打断，不是崩溃
4. 用 `start-hidden.ps1` 重起（幂等，已在跑的会跳过）

### 别用 MainWindowHandle 判断「有没有黑框」

控制台程序的窗口属于 `conhost.exe`，不是它自己，所以
`Get-Process cmd | ? MainWindowHandle -ne 0` **永远是 0**，看着像"没有窗口"，其实桌面上有。
我因为这个错误判断，先说"已经没有黑框了"，结果用户关掉那 5 个窗口后服务全挂。

正确判断（枚举窗口类）：

```python
# 见 deploy/local/list-console-windows.py
class == "ConsoleWindowClass" and IsWindowVisible(hwnd)
```

当前实现：服务由 `spawn_detached.py`（DETACHED_PROCESS）拉起，实测可见控制台窗口 0 个、
5 个端口正常。自检脚本：`deploy\local\status.cmd`。

### 为什么「窗口」这么难消掉（两个叠加的坑）

1. **判断方法错**：只枚举 `ConsoleWindowClass` 会漏。这台机器的默认终端是
   **Windows Terminal**，窗口类是 `CASCADIA_HOSTING_WINDOW_CLASS`，标题就是
   `F:\...\python.exe` 或 `cmd`。看到「0 个控制台窗口」不等于桌面上没窗口。
2. **python.exe 是控制台子系统程序**：即便用 `DETACHED_PROCESS` 起，仍可能被
   Windows Terminal 接走。真正的解法是用同目录的 **`pythonw.exe`**（无控制台子系统），
   标准句柄已重定向到 `logs/<key>.log`，日志不受影响。

最终形态：`spawn_detached.py --spec logs/<key>.json` 直接 spawn 目标进程
（不经 cmd、不经 `start /b`），python 服务用 pythonw.exe。
验证：`deploy/local/list-console-windows.py` 应显示与本项目相关的窗口 0 个，
`status.cmd` 8 个端口正常。
