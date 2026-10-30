# ZebraAgent

ZebraOps 的 AI 层：**治理过的工具面（MCP） + Incident 状态机 + 审计**。
不上来就做自愈——先把「工具可授权、动作可验证、决策可回放」这三件事做出来。

## 这个仓库放什么

```
ZebraAgent/
├── contracts/            # 路由与权限的契约（自动抽取 + 校验）
│   ├── routes_actual.yaml    # 从源码抽出来的 168 条路由（勿手改，重跑脚本）
│   ├── check_contracts.py    # 契约校验：路由漂移 / 权限点缺失 / 风险冲突
│   └── permissions_matrix.md # 给人看的权限矩阵（评审用）
├── scripts/
│   └── extract_routes.py     # 从 ZebraRBAC / ZebraCICD / ZebraGateway 源码抽路由
├── db/
│   └── audit_schema.sql      # 审计表：trace_id 贯穿 plan→tool→result→verify
├── deploy/
│   ├── docker-compose.dev.yml# 一条命令起全栈（PG + Redis + 四个服务）
│   └── dockerfiles/          # 各服务的 Dockerfile（原仓库没有，这里补）
├── tools/                # MCP server（P1 起）
└── agent/                # Incident 状态机 + harness 适配层（P1/P2）
```

## 四条地基约束（任何代码不得绕过）

1. agent 不直连数据库、不直连 K8s —— 一切动作必须是一次工具调用。
2. 授权在 Gateway：tool call 带 on-behalf-of JWT，用**发起人**权限校验；agent 只持上限权限集。
3. 写操作必须 dry-run + 审批 + Verify + 回滚声明，缺一项不给模型调用资格。
4. 每个决策落 trace 与审计（`trace_id` 贯穿）。

## 常用命令

```bash
make routes      # 重新抽取路由契约（源码改了就跑）
make contracts   # 校验契约：漂移、缺权限点、风险冲突
make matrix      # 生成 permissions_matrix.md
make dev         # docker compose 起全栈
```

## 与本机源码的关系

`extract_routes.py` 默认从 `F:/code/zebraops`（同级的 5 个仓库 clone）读取源码。
CI 里通过 checkout 各仓库到 `repos/` 目录后传入路径。
