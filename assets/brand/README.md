# 品牌资产 · 斑马 IP

## 现状（2026-11-03）

品牌分两级：

| 层级 | 用什么 | 出处 |
|---|---|---|
| **完整徽章**（头像 / README / Notion / 周边） | 橙帽斑马 + 双显示器 + 立体字标 | `ref/gitlab-avatar.png`（大明 2026 年做的那版，已成品牌基准） |
| **侧边栏 / favicon** | 橙帽 + 帽徽扳手的斑马头（大明提供） | `ref/candidate-wrench-zebra.jpg` → `zebra-hero-tile-*.png` |
| 备选标记 | 同款但不带扳手，小尺寸更干净 | `generated_v4/S2.png` → `zebra-s2-tile-*.png` |

色板：橙 `#F87A30`（品牌暖色，只出现在 logo / 小马 AI 局部强调）、深蓝 `#29265B`、炭灰。
（注：2026-11 早期 v2 界面主色曾为青绿 `#14b8a6`；现管理控制台已升级为 v3 黑白灰单色设计系统，但 **logo 里的橙色仍是固定品牌资产，不随界面主题变化**。）

来源与授权：

- 造型来自 ipaslogo.com 的公开示例图（`ref/official-baby-zebra.png`），其仓库 README 写明
  “Every logo is free for commercial use”。
- **不是独占资产**：同一张图任何人都能下载，不能用于商标注册；如果要长期做品牌，应换成自绘或自建的独占 IP。
- 本地只做了**配色替换**（`recolor_reference.py`），未改动造型。

## 目录

| 路径 | 内容 |
|---|---|
| `ref/` | 原始参考图（珊瑚粉底） |
| `out/zebra_{teal,dark,alpha}*.png` | 换色后的三套变体，512/128/64/48/32 |
| `svg/` | 早期手绘矢量尝试（未采用） |
| `generated/` | 第一轮 AI 生成（6 张，提示词见 `ip-logo-prompts.json`） |
| `generated_v2/` | 第二轮按官网配方生成（6 张，`ip-logo-prompts-v2.json`） |
| `ip_logo_batch.py` | 文本出图批处理（走 Gemini 网页，CDP 驱动） |
| `render_svg.py` | SVG → 多尺寸 PNG |
| `recolor_reference.py` | 三色平涂图的整簇换色 |

## 复现

```bash
# 出图（需要那个专用 Chrome 配置已登录 Gemini）
python assets/brand/ip_logo_batch.py --prompts assets/brand/ip-logo-prompts-v2.json \
    --out assets/brand/generated_v2

# 换色 + 多尺寸
python assets/brand/recolor_reference.py
```

## 已知限制

- 第二次出图时 `B1`/`C2` 因为 Gemini 页面还没渲染出输入框而失败，已在脚本里加了 30 秒轮询；
  重跑用 `--only B1,C2`。
- 换色脚本逐像素处理 1254² 图，单次约 3–5 分钟。
