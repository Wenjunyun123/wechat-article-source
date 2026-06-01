#!/usr/bin/env python3
"""Extract metadata, body text, and links from a WeChat article HTML page."""

from __future__ import annotations

import argparse
import datetime as dt
import html as html_lib
from html.parser import HTMLParser
import json
import re
import sys
import urllib.request


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125 Safari/537.36"
)


def clean_html_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", value or "")
    return html_lib.unescape(value).strip()


def js_string(name: str, source: str) -> str:
    match = re.search(rf"var\s+{re.escape(name)}\s*=\s*(['\"])(.*?)\1", source, re.S)
    if not match:
        return ""
    value = match.group(2)
    value = value.replace("\\'", "'").replace('\\"', '"')
    value = re.sub(r"\.html\(false\)$", "", value)
    return clean_html_text(value)


def regex_text(pattern: str, source: str) -> str:
    match = re.search(pattern, source, re.S | re.I)
    return clean_html_text(match.group(1)) if match else ""


class ContentParser(HTMLParser):
    block_tags = {"p", "section", "h1", "h2", "h3", "blockquote", "li", "br"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[dict[str, str]] = []
        self._href_stack: list[str] = []
        self._link_text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        if tag in self.block_tags:
            self.parts.append("\n")
        if tag == "a":
            self._href_stack.append(attrs_dict.get("href", ""))
            self._link_text_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag in self.block_tags:
            self.parts.append("\n")
        if tag == "a" and self._href_stack:
            href = self._href_stack.pop()
            text = " ".join(part.strip() for part in self._link_text_parts if part.strip())
            if href:
                self.links.append({"text": text, "href": href})
            self._link_text_parts = []

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text:
            return
        self.parts.append(text)
        if self._href_stack:
            self._link_text_parts.append(text)

    def text(self) -> str:
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def fetch_url(url: str) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener.open(request, timeout=30) as response:
        data = response.read()
    return data.decode("utf-8", errors="ignore")


def extract(source: str, url: str = "") -> dict[str, object]:
    content_match = re.search(
        r'<div[^>]+id=["\']js_content["\'][^>]*>(.*?)</div>\s*<script',
        source,
        re.S | re.I,
    )
    content_html = content_match.group(1) if content_match else ""
    parser = ContentParser()
    parser.feed(content_html)

    ct_raw = js_string("ct", source)
    published_at = ""
    if ct_raw.isdigit():
        published_at = dt.datetime.fromtimestamp(int(ct_raw)).strftime("%Y-%m-%d %H:%M:%S")

    identifiers = {}
    for key in ("biz", "mid", "idx", "sn"):
        match = re.search(rf'{key}:\s*["\']([^"\']+)["\']', source)
        if not match:
            match = re.search(rf'{key}\s*=\s*["\']([^"\']+)["\']', source)
        if match:
            identifiers[key] = match.group(1)

    links = []
    seen = set()
    for link in parser.links:
        marker = (link["text"], link["href"])
        if marker not in seen:
            seen.add(marker)
            links.append(link)

    return {
        "url": url,
        "title": regex_text(r'<h1[^>]+id=["\']activity-name["\'][^>]*>(.*?)</h1>', source)
        or js_string("msg_title", source),
        "account_name": regex_text(r'<a[^>]+id=["\']js_name["\'][^>]*>(.*?)</a>', source)
        or js_string("nickname", source),
        "user_name": js_string("user_name", source),
        "published_at": published_at,
        "msg_source_url": js_string("msg_source_url", source),
        "cover_url": js_string("msg_cdn_url", source),
        "identifiers": identifiers,
        "body_text": parser.text(),
        "links": links,
    }


def as_markdown(data: dict[str, object]) -> str:
    lines = [
        f"# {data.get('title') or 'Untitled'}",
        "",
        f"- URL: {data.get('url') or ''}",
        f"- Account: {data.get('account_name') or ''}",
        f"- User name: {data.get('user_name') or ''}",
        f"- Published at: {data.get('published_at') or ''}",
        f"- Source URL: {data.get('msg_source_url') or ''}",
        f"- Cover URL: {data.get('cover_url') or ''}",
        f"- Identifiers: {json.dumps(data.get('identifiers') or {}, ensure_ascii=False)}",
        "",
        "## Body",
        "",
        str(data.get("body_text") or ""),
        "",
        "## Links",
        "",
    ]
    for link in data.get("links") or []:
        lines.append(f"- [{link.get('text') or link.get('href')}]({link.get('href')})")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="WeChat article URL")
    source.add_argument("--html", help="Saved HTML file path")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args()

    try:
        html_source = fetch_url(args.url) if args.url else open(args.html, encoding="utf-8", errors="ignore").read()
        data = extract(html_source, args.url or "")
    except Exception as exc:
        print(f"extract_wechat_article.py: {exc}", file=sys.stderr)
        return 1

    if args.format == "markdown":
        print(as_markdown(data), end="")
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
