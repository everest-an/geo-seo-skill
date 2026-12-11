# 13 · Next.js metadata audit: why SEO tags disappear

> A Next.js App Router site can look perfect in the browser and still ship
> **zero** `meta description`, `canonical`, `og:*` or `twitter:*` tags. This
> reference covers the four failure modes, the audit, and the code fix.

## The four failure modes

### 1. A manual `<head>` suppresses the Metadata API

If the root layout renders `<head>…</head>`, Next.js does not merge the
`metadata` export into it. The page can still have a `<title>` (injected) while
every other metadata tag is missing.

**Symptom:** `view-source:` shows a title but no description/canonical/OG.

**Fix:** remove the manual `<head>`. Move any `<script type="application/ld+json">`
into the body (valid), and express the other tags through `metadata`.

### 2. The root canonical is inherited by pages without their own metadata

A root `alternates.canonical` is the homepage. Every page that does not export
its own `metadata` will canonicalise to `/`, telling Google it is a duplicate.

**Fix:** remove the root canonical, or give every indexable page its own
canonical. Client-component pages (`"use client"`) cannot export `metadata`;
add a server `layout.tsx` in that route folder.

### 3. Streaming metadata lands after `</head>`

With `export const dynamic = "force-dynamic"` (or a Suspense boundary that
resolves late), Next.js can stream the shell first and place `<title>` / meta
tags later in the body. Social bots are blocked by default and get the head;
Googlebot, GPTBot and normal browsers may get the body.

**Test:** fetch the page with different UAs and compare `head` vs `body`.

**Fix options:**
- Set `htmlLimitedBots: /.*/` at the **top level** of `next.config.mjs` (not
  under `experimental`) to block metadata for every UA.
- If that still streams, remove the root `force-dynamic` and let Next decide per
  route (test auth/dashboard pages).
- Keep social bots correct either way; they are in the default list.

### 4. Client components cannot export metadata

A page starting with `"use client"` cannot export `metadata` or
`generateMetadata`. Add a `layout.tsx` in the same folder (server component)
with the metadata and `return <>{children}</>`.

## The 6-step audit

1. **Inventory.** Fetch `sitemap.xml`; list unique URLs.
2. **Fetch with four UAs.** Browser, Googlebot, GPTBot, Twitterbot.
3. **Check the `<head>` only.** Title, description, canonical, `og:title`,
   `og:description`, `og:image`, `twitter:card`.
4. **Check canonical correctness.** A non-root URL must not canonicalise to the
   homepage. Docs and locale pages need their own canonical.
5. **Check duplicates and lengths.** Title 50–60 chars, description 120–160,
   one H1, no duplicate titles/descriptions across the sitemap.
6. **Fix, deploy, re-run.** Assert the tags are inside `</head>`; use GSC URL
   Inspection for the commercial pages.

Use `scripts/metadata_audit.py` to automate steps 1–5:

```bash
py scripts/metadata_audit.py https://example.com/sitemap.xml
py scripts/metadata_audit.py https://example.com/contact --json
```

It exits non-zero when a critical tag is missing from the head or a non-root
canonical points at the homepage.

## Code patterns

### Root layout: let Metadata API own the head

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

### Client page: add a server layout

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

### Forcing blocking metadata for every crawler

```js
// next.config.mjs — top level, not experimental
const nextConfig = {
  htmlLimitedBots: /.*/,
  // ...
}
```

Check the installed Next.js version: in 15.5 the option is top-level. If the
page still streams, remove the root `force-dynamic` and test.

## Verification matrix

| UA | Expected | If it fails |
|---|---|---|
| Chrome (no JS) | description/canonical/OG in `<head>` | Metadata API not wired |
| Twitterbot | page-level title/description/canonical in `<head>` | Page metadata missing or root canonical inherited |
| Googlebot | same, or JS-rendered after hydration | Streaming metadata; fix `force-dynamic` / `htmlLimitedBots` |
| GPTBot | same, or body content still readable | AI crawler may not run JS; rely on `llms.txt` + body |

## Case study: protocolbanks.com (2026-12-10)

- 37 sitemap URLs; every page had a `<title>` but **no** description,
  canonical, OG or Twitter tags. Root cause: a manual `<head>` in
  `app/layout.tsx`.
- Fix: remove the manual head; move JSON-LD to body; add `metadataBase`,
  `alternates.types`, `other`; add metadata/canonical to eight public pages
  that lacked it (client pages got route-level server layouts).
- Verification: homepage and `/agent-api` now render description, canonical,
  OG and Twitter tags. Twitterbot gets the page-level tags in the head.
- Remaining: Googlebot/GPTBot still receive streamed metadata because the root
  layout uses `force-dynamic`; `htmlLimitedBots: /.*/` did not override it.
  Next step is to remove `force-dynamic` and re-test, with auth/dashboard
  regression checks.
- Secondary findings: 7 of 37 URLs are trading guides while `/agent-commerce`
  is ~234 words; add agent-commerce pillar pages, BreadcrumbList/Article/
  Product schema, and title/description passes.

## Checklist

- [ ] `sitemap.xml` lists every indexable page.
- [ ] Every page has one `<title>` and one `meta description` in the head.
- [ ] Every page has a self-referencing canonical (except deliberate
      cross-locale pairs).
- [ ] No client page is missing a server layout with metadata.
- [ ] `og:title`, `og:description`, `og:image`, `twitter:card` are in the head.
- [ ] JSON-LD is valid and in the body or head, not suppressed.
- [ ] Googlebot/Twitterbot/GPTBot UAs were tested, not just Chrome.
- [ ] After deploy, re-run `metadata_audit.py` and request indexing for the
      changed commercial pages.
