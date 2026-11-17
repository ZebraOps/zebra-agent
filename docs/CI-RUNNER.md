# 本机自建 GitLab Runner（绕开「身份验证才能跑 CI」）

## 结论先说

GitLab.com 免费账号的 `Identity verification is required in order to run CI jobs` **只针对
GitLab 托管的共享 runner**。自己注册一台 runner 就能跑，不需要提交手机号或信用卡。

实测（2026-11-17）：

```
关掉项目共享 runner 前：POST /projects/.../pipeline → 400 Identity verification is required…
关掉之后            ：200 created → job 在 zebra-local-pc 上跑 → 117 passed → Job succeeded
```

`zebra-rag` 的流水线 `#3077654628` 就是这样跑绿的。

## 一次性搭建（本机已做完，重建机器时照这个来）

```bash
# 1) 建一个群组级 runner（用有 api scope 的 PAT，token 只在创建时返回一次，别打印、别入库）
curl -X POST -H "PRIVATE-TOKEN: $PAT" -H "Content-Type: application/json" \
  -d '{"runner_type":"group_type","group_id":105900277,"description":"zebra-local-pc",
       "tag_list":"docker,local","run_untagged":true}' \
  https://gitlab.com/api/v4/user/runners
# → 记下返回的 token（形如 glrt-…），只写进临时文件，注册完立刻删

# 2) 注册（gitlab-runner 容器里跑，config 落在一个目录）
docker run --rm -v "$CFG:/etc/gitlab-runner" \
  -e HTTP_PROXY=http://host.docker.internal:7897 -e HTTPS_PROXY=http://host.docker.internal:7897 \
  --add-host host.docker.internal:host-gateway \
  docker.m.daocloud.io/gitlab/gitlab-runner:latest register \
  --non-interactive --url https://gitlab.com --token "$TOKEN" \
  --executor docker --docker-image python:3.11-slim \
  --docker-pull-policy if-not-present

# 3) 改 config.toml：给 job 容器注入代理 + hosts（gitlab.com 在本机被墙）
#    environment = ["HTTP_PROXY=http://host.docker.internal:7897",
#                   "HTTPS_PROXY=http://host.docker.internal:7897",
#                   "NO_PROXY=localhost,127.0.0.1,postgres,127.0.0.11"]
#    extra_hosts = ["host.docker.internal:host-gateway"]

# 4) 起 runner（常驻）
docker run -d --name zebra-runner --restart unless-stopped \
  -v "$CFG:/etc/gitlab-runner" \
  docker.m.daocloud.io/gitlab/gitlab-runner:latest

# 5) 每个要跑 CI 的项目都关掉共享 runner，否则流水线创建阶段就被 400 挡住
curl -X PUT -H "PRIVATE-TOKEN: $PAT" -H "Content-Type: application/json" \
  -d '{"shared_runners_enabled": false}' \
  https://gitlab.com/api/v4/projects/zebra-ops%2Fzebra-rag
```

## 三个坑（都踩过）

1. **不能挂 `docker.sock`**：`volumes = ["//var/run/docker.sock:/var/run/docker.sock"]` 在 Windows
   Docker Desktop 下会被当 Windows 路径校验，作业直接失败：
   `ERROR: Job failed: invalid volume specification`。这条流水线不需要 docker-in-docker，删掉即可。
   真要 dinb 得用命名管道写法 `//./pipe/docker_engine:/var/run/docker.sock`。
2. **`pull_policy = ["if-not-present"]` + 本地预打标签**：国内拉 docker hub 会卡在作业启动阶段。
   本机先 `docker tag docker.m.daocloud.io/library/python:3.11-slim python:3.11-slim`、
   `docker tag docker.m.daocloud.io/pgvector/pgvector:pg16 pgvector/pgvector:pg16`。
3. **`requirements.txt` 缺包只会在 CI 暴露**：本机 venv 手工装过 `pgvector`，清单里没有，
   作业 `import app.main` 阶段就 `ModuleNotFoundError`。已补 `pgvector==0.5.1`——
   这正是「CI 存在的意义：把本地隐式环境显式化」。

## 边界

- runner 只在本机开机时在线；机器关机 → 流水线 pending，不会失败。
- 一个 runner 并发 1（`concurrent = 1`），同时推多个仓库会排队。
- 共享 runner 保持关闭：开着的话流水线创建会再次被 400 挡住（这一点容易被误判成「runner 坏了」）。
