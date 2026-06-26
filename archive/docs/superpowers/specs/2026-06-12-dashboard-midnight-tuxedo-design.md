# Dashboard 视觉重塑：Midnight Tuxedo × PS5 Electric Blue

日期：2026-06-12
状态：已获用户确认（经视觉伴侣浏览器会话逐项选定）

## 目标

把现有金色/琥珀 "command center" 主题重塑为融合三种气质的新视觉：

- **Apple**：克制、留白、统一的圆角与间距节奏、系统字体
- **007**：午夜底色、烟雾缭绕的背景、枪口闪焰式的光源点缀
- **PlayStation**：PS5 电光蓝作为唯一强调色，关键数字带轻微辉光

范围：**皮肤 + 布局微调**。HTML 允许小改动，`dashboard.js` 逻辑零改动。

## 涉及文件

| 文件 | 改动 |
|---|---|
| `src/mypeice/web/static/dashboard.css` | 全面重写设计令牌与组件样式（主要工作量） |
| `src/mypeice/web/index.html` | 移除 Google Fonts、背景层元素调整、cache-bust 版本号更新 |
| `src/mypeice/web/static/dashboard.js` | 不改逻辑；仅当 JS 内联了旧颜色值时同步替换 |

## 1. 设计令牌（`:root` CSS 变量重写）

```css
--bg: #08080a;            /* 午夜黑 */
--bg-2: #0d0e13;          /* 渐变深端，带蓝灰倾向 */
--panel: rgba(13, 15, 21, 0.6);
--line: rgba(255, 255, 255, 0.07);     /* 默认边框：低透明白 */
--line-strong: rgba(0, 112, 209, 0.4); /* 焦点边框：PS 蓝 */
--blue: #0070d1;          /* PS5 主蓝 */
--blue-bright: #1a9fff;   /* 亮蓝，发光文字用 */
--ink: #f2f4f8;           /* 主文字 */
--muted: #aeb6c4;         /* 次要文字 */
--dim: #7a8294;           /* 弱化文字 / kicker */
--good: #34d399;          /* 涨 */
--bad: #f87171;           /* 跌 */
--warning: #d9a648;       /* 警告琥珀，降饱和保留 */
--glow-blue: 0 0 14px rgba(26, 159, 255, 0.5);   /* 文字辉光 */
--glow-panel: 0 0 18px rgba(0, 112, 209, 0.12);  /* 面板辉光 */
```

- body 背景：`linear-gradient(160deg, #08080a 0%, #0d0e13 55%, #0a0a0d 100%)`，保持 `background-attachment: fixed`。
- 旧的 `--gold` / `--gold-soft` 等变量删除；全文件搜索替换所有金色硬编码值（`#d8b45a`、`rgba(216,180,90,…)`、`rgba(175,88,22,…)` 等）。

## 2. 背景层（替换金色 orb）

现有 `.bg-orb-gold` / `.bg-orb-amber` 替换为四个元素（仍在 `.bg-canvas` 内，HTML 相应调整）：

1. **烟雾 wisp × 3**：蓝灰色 radial-gradient 椭圆，`filter: blur(30–50px)`，各自独立的漂移动画（周期约 24s / 30s / 36s，`ease-in-out infinite alternate`），透明度峰值不超过 0.16。
2. **枪口闪焰 × 1**：固定在视口右上角，亮蓝 radial-gradient，`blur(46px)`；动画周期约 9s，其中约 86% 时间维持 `opacity: 0.10` 微光，随后两次快速起伏（峰值 0.5）模拟闪焰，回落。

- 保留现有胶片颗粒层（`html::before` 的 SVG 噪点），不透明度维持 ≈0.028。
- 新增 `@media (prefers-reduced-motion: reduce)`：所有背景动画 `animation: none`，闪焰固定在微光态。
- `.page-glow-gold` / `.page-glow-red` 元素及样式：统一替换为同一蓝色系微光（或直接删除元素，由闪焰层承担氛围）——实现时取其一，删除优先（YAGNI）。

## 3. 字体

- 从 `index.html` 移除 Google Fonts `<link>`（IBM Plex 全套），消除外部请求。
- 正文栈：`-apple-system, BlinkMacSystemFont, "Helvetica Neue", "Segoe UI", sans-serif`。
- 等宽栈：`"SF Mono", ui-monospace, Menlo, Consolas, monospace`，应用于：所有数字/金额/百分比、状态 chip、kicker 小标签（uppercase + `letter-spacing: 0.18em`）、表格数据列。
- 大标题（h1/h2/hero 文字）：`font-weight: 600; letter-spacing: -0.02em`（SF 式紧排）。

## 4. 组件样式要点

- **圆角节奏**：板块卡片 18px / 内嵌面板与单元格 14px / 按钮与 tab 10px / chip 全圆（100px）。
- **状态 chip**：等宽小字号（≈9.5px，`letter-spacing: 0.08em`，大写）、全圆胶囊、低透明白底。安全 chip（`L2 · Shadow Only`）专属蓝色描边 + 蓝字。
- **边框策略**：默认一律 `--line`（低透明白）；蓝色边框只给"当前焦点"——hero 命令面板、active tab、verdict pill。
- **辉光纪律**：`--glow-blue` 文字辉光仅用于 confidence 数值、P&L 等不超过 3 处关键数字；`--glow-panel` 仅用于 hero 面板和 active tab。其余一律无光。
- **brand mark（M 标）**：圆形细描边（蓝 0.6 透明度）+ 内外蓝色微光，替换现有样式。
- **Trading Desk 页**：去掉红色专属 glow 与红色系强调，统一进蓝色体系；live/shadow 的区分依靠 verdict pill 文案与状态色（good/bad/warning）。
- **涨跌色**：`--good` / `--bad` 用于百分比与 P&L 数字本身，不加辉光。

## 5. 布局微调（HTML 小改动）

- `.bg-canvas` 内的 orb div 替换为 wisp/flash div。
- 状态 chip 与按钮的 class 不变，纯 CSS 重塑。
- cache-bust 查询串更新为 `?v=midnight-tuxedo-20260612`（CSS 与 JS 两处）。

## 6. 不改的部分

- 两个 tab 页的 HTML 信息结构、全部 `id`（JS 依赖）。
- `dashboard.js` 的取数与渲染逻辑。
- 自动刷新、tab 切换交互。

## 7. 验收标准

1. 页面无任何金色/琥珀残留（CSS 中搜不到旧金色值）。
2. 无外部字体请求（Network 面板无 fonts.googleapis.com）。
3. 背景烟雾持续漂移，右上角闪焰约每 9 秒闪动一次；开启"减弱动态效果"后全部静止。
4. 所有数字列（ledger、positions、signals 表）等宽对齐。
5. 两个 tab 页均完整套用新主题，无样式断裂；浏览器 console 无新增报错。
6. 深色对比度：主文字对底色对比度 ≥ 7:1，弱化文字 ≥ 4.5:1。

## 8. 测试

纯视觉改动，无单元测试要求。验证方式：启动 dashboard 本地预览，逐项核对验收标准（含 reduced-motion 模拟、两 tab 切换、窄窗口响应式）。
