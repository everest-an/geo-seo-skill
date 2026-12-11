#!/usr/bin/env python3
"""
metadata_audit.py — audit <head> metadata for a URL or every URL in a sitemap.

Checks, per URL and per user agent:
  - title, meta description, canonical
  - og:title, og:description, og:image, twitter:card
  - tags only in the streamed body (after </head>)
  - a non-root URL whose canonical points at the homepage
  - duplicate titles / descriptions across the sitemap

Usage:
  py metadata_audit.py https://example.com/sitemap.xml
  py metadata_audit.py https://example.com/contact --json
  py metadata_audit.py <sitemap-or-url> --uas browser,googlebot,gptbot,twitterbot --max-pages 50

Exit code:
  0 = no critical head-metadata problem for the browser UA
  1 = missing description/canonical/OG in the browser head, wrong canonical,
      or duplicate titles/descriptions

Pure Python 3 standard library. No dependencies.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

UAS = {
    "browser": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "googlebot": "Googlebot/2.1 (+http://www.google.com/bot.html)",
    "gptbot": "Mozilla/5.0 (compatible; GPTBot/1.0; +https://openai.com/gptbot)",
    "twitterbot": "Twitterbot/1.0",
}


class HeadParser(HTMLParser):
    """Collect title/meta/link tags with their location (head vs body)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_head = False
        self.head_seen = False
        self.in_title = False
        self.title = ""
        self.streamed_title = ""
        self.metas: list[dict] = []
        self.links: list[dict] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        where = "head" if self.in_head else "body"
        if tag == "head":
            self.in_head = True
            self.head_seen = True
        elif tag == "title":
            self.in_title = True
        elif tag == "meta":
            self.metas.append({"where": where, **a})
        elif tag == "link":
            self.links.append({"where": where, **a})

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "head":
            self.in_head = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            text = " ".join(data.split())
            if self.in_head:
                self.title = (self.title + " " + text).strip()
            else:
                self.streamed_title = (self.streamed_title + " " + text).strip()

    def close_title(self) -> None:
        self.in_title = False


def fetch(url: str, ua: str, timeout: int = 20) -> tuple[str, int, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "identity",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace"), resp.status, resp.geturl()


def sitemap_urls(target: str, ua: str, timeout: int) -> list[str]:
    if not target.lower().endswith((".xml", ".xml.gz")) and "sitemap" not in target.lower():
        return [target]
    body, _, _ = fetch(target, ua, timeout)
    root = ET.fromstring(body)
    locs = [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text]
    if root.tag.endswith("sitemapindex"):
        out: list[str] = []
        for child in locs:
            try:
                sub, _, _ = fetch(child, ua, timeout)
                sub_root = ET.fromstring(sub)
                out.extend(
                    e.text.strip()
                    for e in sub_root.iter()
                    if e.tag.endswith("loc") and e.text
                )
            except Exception:
                continue
        return sorted(set(out))
    return sorted(set(locs))


def meta_content(parser: HeadParser, key: str, value: str, where: str = "head") -> str:
    for m in parser.metas:
        if m.get("where") != where:
            continue
        if m.get("name", "").lower() == key or m.get("property", "").lower() == key:
            if m.get("content", "") and (value == "" or m.get("content") == value):
                return m["content"]
            if value == "":
                return m.get("content", "")
    return ""


def canonical(parser: HeadParser, where: str = "head") -> str:
    for link in parser.links:
        if link.get("where") == where and "canonical" in link.get("rel", "").lower().split():
            return link.get("href", "")
    return ""


def audit_one(url: str, ua_name: str, timeout: int) -> dict:
    ua = UAS[ua_name]
    try:
        html, status, final = fetch(url, ua, timeout)
    except Exception as exc:  # noqa: BLE001 - report and continue
        return {"url": url, "ua": ua_name, "error": str(exc)}

    parser = HeadParser()
    parser.feed(html)
    parser.close()

    head = {
        "title": parser.title,
        "description": meta_content(parser, "description", ""),
        "canonical": canonical(parser),
        "og_title": meta_content(parser, "og:title", ""),
        "og_description": meta_content(parser, "og:description", ""),
        "og_image": meta_content(parser, "og:image", ""),
        "twitter_card": meta_content(parser, "twitter:card", ""),
    }
    body = {
        "title": parser.streamed_title,
        "description": meta_content(parser, "description", "", "body"),
        "canonical": canonical(parser, "body"),
        "og_title": meta_content(parser, "og:title", "", "body"),
        "og_description": meta_content(parser, "og:description", "", "body"),
        "og_image": meta_content(parser, "og:image", "", "body"),
        "twitter_card": meta_content(parser, "twitter:card", "", "body"),
    }
    required = ("title", "description", "canonical", "og_title", "og_image", "twitter_card")
    missing = [k for k in required if not head[k]]

    parsed = urllib.parse.urlparse(url)
    canon = head["canonical"] or body["canonical"]
    canon_path = urllib.parse.urlparse(canon).path.rstrip("/") if canon else ""
    is_root = parsed.path.rstrip("/") in ("", "/")
    canonical_to_home = bool(canon and not is_root and canon_path == "")

    return {
        "url": url,
        "ua": ua_name,
        "status": status,
        "final": final,
        "head": head,
        "body_only": {k: v for k, v in body.items() if v and not head.get(k)},
        "missing_in_head": missing,
        "canonical_to_home": canonical_to_home,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit head metadata for a URL or sitemap.")
    ap.add_argument("target", help="URL, sitemap.xml, or sitemap index")
    ap.add_argument("--uas", default="browser,googlebot,gptbot,twitterbot")
    ap.add_argument("--max-pages", type=int, default=100)
    ap.add_argument("--timeout", type=int, default=20)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    ua_names = [u.strip() for u in args.uas.split(",") if u.strip() in UAS]
    if not ua_names:
        print("No valid UA. Use: " + ", ".join(UAS), file=sys.stderr)
        return 2

    try:
        urls = sitemap_urls(args.target, UAS["browser"], args.timeout)[: args.max_pages]
    except Exception as exc:  # noqa: BLE001
        print(f"Could not read sitemap: {exc}", file=sys.stderr)
        return 2

    tasks = [(url, ua) for url in urls for ua in ua_names]
    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [pool.submit(audit_one, url, ua, args.timeout) for url, ua in tasks]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda r: (r.get("url", ""), ua_names.index(r.get("ua", ""))))

    if args.json:
        print(json.dumps({"target": args.target, "urls": urls, "results": results}, indent=2, ensure_ascii=False))
    else:
        print(f"Metadata audit — {len(urls)} URL(s), UAs: {', '.join(ua_names)}\n")
        for r in results:
            if "error" in r:
                print(f"{r['ua']:>10}  ERROR  {r['url']}  {r['error']}")
                continue
            head = r["head"]
            flags = []
            if r["missing_in_head"]:
                flags.append("missing:" + ",".join(r["missing_in_head"]))
            if r["canonical_to_home"]:
                flags.append("CANONICAL->HOME")
            if r["body_only"]:
                flags.append("streamed:" + ",".join(r["body_only"].keys()))
            print(
                f"{r['ua']:>10}  {r['status']:>3}  {r['url']}  "
                f"title={'Y' if head['title'] else 'N'} "
                f"desc={'Y' if head['description'] else 'N'} "
                f"canon={'Y' if head['canonical'] else 'N'} "
                f"og={'Y' if head['og_title'] and head['og_image'] else 'N'} "
                + ("  " + " | ".join(flags) if flags else "")
            )

        browser = [r for r in results if r.get("ua") == "browser" and "error" not in r]
        critical = [r for r in browser if r["missing_in_head"] or r["canonical_to_home"]]
        titles: dict[str, list[str]] = {}
        descs: dict[str, list[str]] = {}
        for r in browser:
            if r["head"]["title"]:
                titles.setdefault(r["head"]["title"], []).append(r["url"])
            if r["head"]["description"]:
                descs.setdefault(r["head"]["description"], []).append(r["url"])
        dup_titles = {k: v for k, v in titles.items() if len(v) > 1}
        dup_descs = {k: v for k, v in descs.items() if len(v) > 1}

        print(f"\nBrowser-head critical issues: {len(critical)}/{len(browser)}")
        if dup_titles:
            print(f"Duplicate titles: {len(dup_titles)}")
            for title, pages in list(dup_titles.items())[:5]:
                print(f"  - {title!r}: {len(pages)} pages (e.g. {pages[0]})")
        if dup_descs:
            print(f"Duplicate descriptions: {len(dup_descs)}")
        streamed = [r for r in results if r.get("body_only")]
        if streamed:
            print(f"Streamed metadata (not in head): {len(streamed)} result(s) — check Googlebot/GPTBot.")

    browser = [r for r in results if r.get("ua") == "browser" and "error" not in r]
    critical = [r for r in browser if r["missing_in_head"] or r["canonical_to_home"]]
    titles = {}
    for r in browser:
        if r["head"]["title"]:
            titles.setdefault(r["head"]["title"], []).append(r["url"])
    duplicate_titles = any(len(v) > 1 for v in titles.values())
    return 1 if critical or duplicate_titles else 0


if __name__ == "__main__":
    raise SystemExit(main())
