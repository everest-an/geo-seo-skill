# 13 · Next.js Metadata 审计：为什么 SEO 标签消失

> 浏览器里看起来正常，`view-source` 里却只有 `<title>`，没有
> `meta description`、`canonical`、`og:*`、`twitter:*`。这不是小问题：
> Google 拿不到摘要，社交分享没有卡片，AI 爬虫拿不到实体信息。

## 四种失败模式

### 1. 根 layout 手写 `<head>`，压制 Metadata API

Next.js App Router 里，只要 layout 渲染了 `<head>…</head>`，`metadata`
导出就不会被合并进去。页面可能仍有 `<title>`，但描述、canonical、OG 全部丢失。

**症状：** `view-source:` 有 title，没有 description/canonical/OG。

**修复：** 删掉手写 `<head>`；JSON-LD 可以放 body；其余标签用 `metadata`
表达。

### 2. 根 canonical 被没有 metadata 的页面继承

根 layout 的 `alternates.canonical` 是首页。任何没有自己 `metadata` 的页面
都会 canonical 到 `/`，等于告诉 Google 它是首页的重复页。

**修复：** 去掉根 canonical，或给每个可索引页面加自己的 canonical。
`"use client"` 页面不能导出 `metadata`，在该路由目录加一个 server
`layout.tsx`。

### 3. 流式 metadata 落在 `</head>` 之后

根 layout 有 `export const dynamic = "force-dynamic"`（或 Suspense 边界较晚
完成）时，Next.js 可能先流式输出 shell，再把 `<title>`/meta 放到 body。
社交爬虫默认被 block，能拿到 head；Googlebot、GPTBot、普通浏览器可能拿到
body 里的版本。

**验证：** 用不同 UA 抓取，比较 head 和 body。

**修复顺序：**
- 在 `next.config.mjs` **顶层**（不是 `experimental`）设
  `htmlLimitedBots: /.*/`，让所有 UA 都 block metadata。
- 如果仍然流式，移除根 `force-dynamic`，让 Next 按路由决定；先回归测试
  auth/dashboard 页面。

### 4. Client component 不能导出 metadata

以 `"use client"` 开头的页面不能导出 `metadata`/`generateMetadata`。
在同目录加 server `layout.tsx`，导出 metadata 并 `return <>{children}</>`。

## 6 步审计

1. **清点**：抓 `sitemap.xml`，列出所有唯一 URL。
2. **四种 UA 抓取**：浏览器、Googlebot、GPTBot、Twitterbot。
3. **只看 `<head>`**：title、description、canonical、`og:title`、
   `og:description`、`og:image`、`twitter:card`。
4. **检查 canonical**：非首页 URL 不能 canonical 到首页；docs/locale 页要有
   自己的 canonical。
5. **检查重复和长度**：title 50–60 字符，description 120–160，一个 H1，
   sitemap 内 title/description 不重复。
6. **修复、部署、重跑**：确认标签在 `</head>` 内；对商业页面用 GSC URL
   Inspection 请求重新索引。

用 `scripts/metadata_audit.py` 自动跑 1–5 步：

```bash
py scripts/metadata_audit.py https://example.com/sitemap.xml
py scripts/metadata_audit.py https://example.com/contact --json
```

head 里缺关键标签、或非首页 canonical 指向首页时，脚本退出码为 1。

## 代码修复

### 根 layout：让 Metadata API 接管 head

```tsx
import type { Metadata } from "next"

export const metadata: Metadata = {
  metadataBase: new URL("https://example.com"),
  title: "Example — the control plane for agent commerce",
  description: "One credential, one server-enforced mandate…",
  applicationName: "Example",
  alternates: {
    canonical: "https://example.com",
    types: {
      "application/json": "/.well-known/agent.json",
      "text/plain": "/llms.txt",
      "application/vnd.oai.openapi+json": "/api/agent.openapi.json",
    },
  },
  other: {
    google: "notranslate",
    "mobile-web-app-capable": "yes",
  },
  openGraph: { type: "website", url: "https://example.com", images: ["/og.png"] },
  twitter: { card: "summary_large_image" },
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(graph) }}
        />
        {children}
      </body>
    </html>
  )
}
```

### Client 页面：加 server layout

```tsx
// app/(app)/trading/layout.tsx
import type { Metadata } from "next"

export const metadata: Metadata = {
  title: "Trading cockpit — a budget the agent cannot widen",
  description: "A trading-only wallet; paper mode uses real market data.",
  alternates: { canonical: "https://example.com/trading" },
}

export default function TradingLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>
}
```

### 强制所有爬虫拿到 blocking metadata

```js
// next.config.mjs — 顶层，不是 experimental
const nextConfig = {
  htmlLimitedBots: /.*/,
  // ...
}
```

注意 Next.js 15.5 里这个选项在顶层。如果仍然流式，移除根
`force-dynamic` 再测。

## 验证矩阵

| UA | 期望 | 失败时 |
|---|---|---|
| Chrome（无 JS） | description/canonical/OG 在 `<head>` | Metadata API 没接上 |
| Twitterbot | page-level title/description/canonical 在 `<head>` | 页面 metadata 缺失，或继承了根 canonical |
| Googlebot | 同上，或 JS 渲染后可读 | 流式 metadata；处理 `force-dynamic` / `htmlLimitedBots` |
| GPTBot | 同上，或 body 内容可读 | AI 爬虫可能不执行 JS；依赖 `llms.txt` + body |

## 案例：protocolbanks.com（2026-12-10）

- 37 个 sitemap URL，每个页面都有 `<title>`，但**没有** description、
  canonical、OG、Twitter。根因是 `app/layout.tsx` 手写 `<head>`。
- 修复：删手写 head；JSON-LD 移到 body；加 `metadataBase`、
  `alternates.types`、`other`；给 8 个缺 metadata 的公开页补 title/
  description/canonical（client 页面加 server layout）。
- 验证：首页和 `/agent-api` 现在有 description/canonical/OG/Twitter；
  Twitterbot 在 head 拿到 page-level 标签。
- 后续：Googlebot/GPTBot 仍因根 `force-dynamic` 拿到流式 metadata；
  `htmlLimitedBots: /.*/` 没有覆盖它。下一步移除 `force-dynamic` 再测，
  同时回归 auth/dashboard。
- 额外发现：37 个 URL 里 7 个是 trading guides，`/agent-commerce` 只有
  234 词；需要加 agent-commerce pillar、BreadcrumbList/Article/Product
  schema，并做 title/description 优化。

## 检查清单

- [ ] `sitemap.xml` 覆盖所有可索引页面。
- [ ] 每个页面在 head 里有一个 `<title>` 和一个 `meta description`。
- [ ] 每个页面有 self-referencing canonical（跨语言对除外）。
- [ ] 没有 client 页面缺少 server layout metadata。
- [ ] `og:title`、`og:description`、`og:image`、`twitter:card` 在 head。
- [ ] JSON-LD 有效，且在 body 或 head 中。
- [ ] 测过 Googlebot/Twitterbot/GPTBot，不只测 Chrome。
- [ ] 部署后用 `metadata_audit.py` 重跑，并对商业页面请求重新索引。
