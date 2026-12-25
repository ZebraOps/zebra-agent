# ZebraOps 架构图（SeeCode 生成）

这两张图由 [SeeCode](https://github.com/Aryanutkarsh/SeeCode) 从 **JSON spec** 渲染，不是手画。
改架构只改 spec，重渲染即可；导出 PNG / SVG / GIF / MP4 都在命令行里完成。

| 文件 | 内容 |
|---|---|
| `zebra-architecture.{json,html,png,gif}` | 网络架构：用户 → Cloudflare → 隧道 → edge → 服务 → 数据 |
| `zebra-delivery.{json,html,png}` | 发布链路：发布页 → Gateway → CI/CD → Jenkins → Registry → kind |

`*.html` 是**可交互版**：悬停看链路、点节点看细节、Lane/Path 高亮、内置深浅色切换，
适合直接发给别人看或做成 artifact；PNG/GIF 给文档、README、文章配图。

## 怎么重新生成

SeeCode 不在本仓库里（它是第三方技能，见 <https://github.com/Aryanutkarsh/SeeCode>），在本地克隆的 SeeCode 目录中执行：

```bash
cd <path-to-SeeCode>
SC="node skills/seecode/scripts/seecode.mjs"

$SC render diagrams/zebra-architecture.json     # 改完 spec 先渲染，会报 W_ 警告
$SC export diagrams/zebra-architecture.html --formats png,gif,svg
```

本仓库里的 `*.json` 是同一份 spec 的备份，改完记回这里，两边保持一致。

## spec 的三条硬约束（来自 SeeCode 技能）

1. **预算**：≤ 9 个节点 / 12 条边，超了必须拆图。所以「网络架构」和「发布链路」是两张，
   而不是把 18 个节点塞一张——这正是之前手绘图最大的问题：信息全但读不动。
2. **焦点**：只允许 1–2 个 `focal` 节点 + 一组 `primary` 主路径，其余一律不强调。
3. **标签**：节点 1–3 个词，`sub` 写技术细节，边上标签 1–2 个词。

## 和系统内「系统架构」页的区别

| | 这两张图 | 系统内的 /agent/topology |
|---|---|---|
| 数据 | 写死在 spec 里 | 实时探测（每 5 秒一轮） |
| 用途 | 文档、文章、评审、给别人看 | 排障：现在哪一段挂了 |
| 更新 | 改 spec 重渲染 | 自动 |

简单说：**静态表达用 SeeCode，实时健康用页面**。SeeCode 渲染的是快照，不能代替监控。
