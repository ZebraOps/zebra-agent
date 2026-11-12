# shadcn/ui 能不能用在 ZebraAdmin？— 评估与结论

> 评估时间：2026-11-12。对象：https://ui.shadcn.com/docs/installation
> 提问：喜欢它的灰黑白风格，问能不能用。
>
> **决定（2026-11-12，看完样张后）：保持现状，不引入 shadcn 风格，也不装组件库。**
> 本文留档，供以后再被问到同一个问题时直接引用。

## 结论

**风格可以用，组件库不要整套装。**

你喜欢的那套东西——近白底、zinc 灰、1px 细边框、8px 圆角、无阴影、11px 大写小标题——
**本质是一套 CSS 变量 + 少量表面规则，不是组件库本身**。我们已经有 Tailwind v4、
已有 53 个 `--zb-*` 品牌变量，色值同源（`#0a0a0a` / `#525252` / `#737373` / `#f8f8f8` / 深色 `#09090b`），
所以「换成 shadcn 的观感」在一处 ConfigProvider + 一份 CSS 里就能做到，不需要引入任何依赖。

但 shadcn/ui 的组件是**复制进项目的源码**（Radix + CVA + Tailwind），跟 antd 5 是两套平行体系。
我们 41 个页面、81 个登记组件、全站表格都跑在 antd + ProComponents + 自封装的 `ZProTable` 上，
整套迁过去的成本远超收益。

## 分层对照

| 层 | shadcn/ui 给的 | 我们已有的 | 差距/动作 |
|---|---|---|---|
| 色彩与表面语言 | zinc 灰阶 + `--background/--foreground/--border` 变量 | `index.css` 里 53 个 `--zb-*`，色值几乎一样 | **直接借**：把 `--zb-*` 对齐成 zinc 命名/数值，零依赖 |
| 圆角 / 边框 / 阴影 | 8px 圆角、1px `#e4e4e7`、无阴影 | 6/10/4px 混用、`rgba(0,0,0,.08)` 半透明边、卡片有轻阴影 | **直接借**：改 `App.tsx` 的 `borderRadius*` + 覆盖 `.ant-card` 阴影 |
| 表头 | 11px 大写、字距 0.06em、`#fafafa` 底 | 12px 常规、`#f3f3f3` 底、深色字 | **直接借**：一条 CSS 就能改（样张里已验证） |
| 按钮 | 主按钮近黑 `#18181b`、次按钮细边框、无阴影 | 主按钮青绿 `#14b8a6`、圆角 4px、有阴影 | 需决策：主色要不要从青绿改成近黑 |
| 组件实现（Dialog/Select/Table/Form…） | Radix 源码组件，自己维护 | antd 5 + ProComponents，开箱 + 中文生态 | **不要换**：等价物已存在且在用 |
| 复杂表格 | 需要自己接 TanStack Table | `ZProTable`（截断/滚动/分页/权限已包好） | **不要换**：换了等于重写 26 个页面 |
| 表单 | react-hook-form + zod | ProForm | **不要换** |
| 图标 | lucide-react | @ant-design/icons + iconify | 可选：lucide 更细，但换图标是纯观感、会牵动 100+ 处 |

## 值得借的（都零依赖）

1. **表头语言**：`11px / 600 / letter-spacing .06em / uppercase / #fafafa`。
2. **边框改用实色** `#e4e4e7`，不要 `rgba(0,0,0,.08)`——实色在浅灰底上更"硬"，这就是 shadcn 显得利落的原因。
3. **去掉卡片/弹窗阴影**，全靠 1px 边框分层。
4. **主按钮近黑**（`#18181b`，hover `#27272a`），青绿退成强调色（链接、选中、徽标）。
5. **圆角统一 6/8/10**（控件 6、卡片 10、弹窗 12），别再出现 4px。
6. 行分隔线用更浅的 `#f4f4f5`，hover 行底色 `#fafafa`。

## 不要碰的

- **不要执行 `npx shadcn init`**：它会写 `components.json`、改 `src/index.css`、装 Radix/CVA/lucide，
  并假定 Tailwind 的 `@theme` 是样式唯一入口——我们 `index.css` 有 1942 行 antd 覆盖，会被打乱。
- **不要混用两套 Dialog/Dropdown**：z-index、焦点锁、Portal 容器各一套，模态叠模态时会互相抢焦点，
  这类 bug 排查成本极高。
- **不要为了"看起来像 shadcn"把表格换成 TanStack Table**：我们刚在 `ZProTable` 上修完截断、滚动条、
  NaN 三件事，换底座等于把这三件事重做一遍。

## 落地建议（三档，按代价排序）

| 档 | 做什么 | 代价 | 风险 |
|---|---|---|---|
| **A（推荐）** | 只换 token：`App.tsx` 的 `borderRadius*`/`colorPrimary` + `index.css` 的表面规则（表头、边框、阴影、行 hover） | 半天，改 2 个文件 | 低：不动组件、不动逻辑 |
| B | A + 登录页/首页这两处非 antd 场景用 shadcn 组件 | 2–3 天，引入 Radix 约 15 个包 | 中：两套体系并存 |
| C | 全站迁 shadcn | 数周 | 高：等于重写前端 |

**样张已经做出来了**（同一份 DOM，只注入 token 覆盖，不是画的图）：

- `a-before.png` 现状
- `b-after.png` 换成 zinc 灰黑白之后

实测计算样式变化（不是"应该会变"，是真读的 computed style）：

```
改前 表头 bg rgb(243,243,243) / 12px / 无大写 / 字色 rgb(10,10,10) / 边框 rgba(0,0,0,.08)
改后 表头 bg rgb(250,250,250) / 11px / uppercase / 字色 rgb(113,113,122) / 边框 rgb(228,228,231)
改前 主按钮 rgb(20,184,166) 圆角 4px   →   改后 rgb(24,24,27) 圆角 6px
```

## 需要你定的一件事

**主色要不要从青绿改成近黑？**

- 改成近黑：最像 shadcn，整站会更"工具感/专业感"，但品牌识别度下降（现在青绿是我们唯一的彩色记忆点）。
- 保留青绿只做主按钮：色板保留灰黑白，青绿只在主按钮和选中态出现——这是我倾向的方案，
  样张里也是这么做的（主按钮近黑，但 `--zb-accent` 没动）。

看完样张给一句"按 A 做"，我就把样式落进代码（改完照例跑 `check-all --fast` + 页面体检 + 重建 dist）。
