"""Discover and monitor first-party parish websites and feeds."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse

from .config import ROOT
from .http import (
    Response,
    fetch,
    resolve,
    robots_allowed,
    store_text,
)

FEED_TYPES = {
    "application/rss+xml",
    "application/atom+xml",
    "application/feed+json",
    "application/xml",
    "text/xml",
}
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "footer"}
BLOCK_TAGS = {
    "p",
    "div",
    "br",
    "li",
    "tr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "section",
    "article",
    "header",
    "main",
}
UPDATE_WORDS = re.compile(
    r"(news|event|calendar|service|schedule|timetable|worship|what'?s on|upcoming|"
    r"notice|parish life|liturgy|mass|services|about|contact)",
    re.I,
)
SOCIAL_HOSTS = ("facebook.com", "instagram.com", "x.com", "twitter.com", "tiktok.com")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _collapse(value: str) -> str:
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r"\n\s*\n+", "\n\n", value)
    return value.strip()


def _strip_html(value: str) -> str:
    value = re.sub(r"(?i)<br\s*/?>", "\n", value or "")
    value = re.sub(r"(?i)</p\s*>", "\n", value)
    value = re.sub(r"<[^>]+>", "", value)
    return _collapse(value)


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text_parts: list[str] = []
        self.title_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.feeds: list[dict] = []
        self.meta_description = ""
        self._skip_depth = 0
        self._in_title = False
        self._anchors: list[dict] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str]]) -> None:
        tag = tag.lower()
        values = {key.lower(): (value or "") for key, value in attrs}
        if tag in SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag in BLOCK_TAGS:
            self.text_parts.append("\n")
        if tag == "title":
            self._in_title = True
        elif tag == "a" and values.get("href"):
            self._anchors.append({"href": values["href"], "text": []})
        elif tag == "link":
            rel = values.get("rel", "").lower()
            link_type = values.get("type", "").lower()
            href = values.get("href", "")
            if href and (
                ("alternate" in rel and link_type in FEED_TYPES)
                or link_type == "text/calendar"
            ):
                self.feeds.append(
                    {
                        "href": href,
                        "type": link_type or "application/rss+xml",
                        "title": values.get("title", ""),
                    }
                )
        elif tag == "meta":
            if values.get("name", "").lower() == "description":
                self.meta_description = values.get("content", "")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str]]) -> None:
        if tag.lower() in BLOCK_TAGS:
            self.text_parts.append("\n")
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag in BLOCK_TAGS:
            self.text_parts.append("\n")
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._anchors:
            anchor = self._anchors.pop()
            self.links.append((anchor["href"], _collapse(" ".join(anchor["text"]))))

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self.text_parts.append(data)
        if self._in_title:
            self.title_parts.append(data)
        for anchor in self._anchors:
            anchor["text"].append(data)

    @property
    def title(self) -> str:
        return _collapse(" ".join(self.title_parts))

    @property
    def text(self) -> str:
        return _collapse(" ".join(self.text_parts))


def parse_feed(data: bytes, url: str) -> dict:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        return {"url": url, "error": f"invalid feed XML: {exc}", "items": []}

    title = ""
    for element in root.iter():
        if _local(element.tag) == "title" and (element.text or "").strip():
            title = _collapse(element.text or "")
            break

    items: list[dict] = []
    for element in root.iter():
        if _local(element.tag) not in ("item", "entry"):
            continue
        item: dict[str, str] = {}
        for child in element:
            tag = _local(child.tag)
            text = _collapse("".join(child.itertext()))
            if tag == "title":
                item["title"] = text
            elif tag == "link":
                item["link"] = child.get("href") or text
            elif tag in ("guid", "id"):
                item["id"] = text
            elif tag in ("pubDate", "published", "updated"):
                item["date"] = text
            elif tag in ("description", "summary", "content"):
                item["summary"] = _strip_html(text)[:800]
        item.setdefault("id", item.get("link") or item.get("title", ""))
        link = item.get("link", "")
        if link:
            item["link"] = resolve(url, link)
        if item.get("title") or item.get("link"):
            items.append(item)
        if len(items) >= 20:
            break
    return {"url": url, "type": "atom" if _local(root.tag) == "feed" else "rss", "title": title, "items": items}


def parse_ics(data: bytes, url: str) -> dict:
    text = data.decode("utf-8", errors="replace")
    text = re.sub(r"\r\n[ \t]", "", text).replace("\r\n", "\n").replace("\r", "\n")
    events: list[dict] = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        event: dict[str, str] = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            key = key.split(";", 1)[0].upper()
            mapping = {
                "SUMMARY": "summary",
                "DTSTART": "start",
                "DTEND": "end",
                "LOCATION": "location",
                "DESCRIPTION": "description",
                "UID": "uid",
                "URL": "url",
            }
            if key in mapping:
                event[mapping[key]] = _collapse(value.replace("\\n", "\n").replace("\\,", ","))
        event.setdefault("uid", event.get("summary", "") + event.get("start", ""))
        if event.get("summary"):
            events.append(event)
        if len(events) >= 50:
            break
    return {"url": url, "type": "ics", "title": "", "events": events}


def _load_state() -> dict:
    path = ROOT / "data" / "state" / "http.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    path = ROOT / "data" / "state" / "http.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def _extra_sources() -> dict:
    path = ROOT / "config" / "sources.toml"
    if not path.exists():
        return {"websites": [], "feeds": [], "exclude": []}
    import tomllib

    with path.open("rb") as handle:
        data = tomllib.load(handle)
    extra = data.get("extra", {})
    exclude = set(data.get("exclude", {}).get("urls", []))
    return {
        "websites": [str(url) for url in extra.get("websites", [])],
        "feeds": [str(url) for url in extra.get("feeds", [])],
        "exclude": exclude,
    }


def _clean_url(value: str) -> str:
    return value.split("#", 1)[0]


def build_targets(inventory: list[dict]) -> dict[str, dict]:
    extras = _extra_sources()
    targets: dict[str, dict] = {}
    for record in inventory:
        for url in record.get("websites", []):
            url = _clean_url(url)
            if url.startswith(("mailto:", "tel:")) or url in extras["exclude"]:
                continue
            entry = targets.setdefault(url, {"uids": [], "kind": "website"})
            if record["uid"] not in entry["uids"]:
                entry["uids"].append(record["uid"])
        for url in record.get("facebook", []):
            url = _clean_url(url)
            entry = targets.setdefault(url, {"uids": [], "kind": "facebook"})
            if record["uid"] not in entry["uids"]:
                entry["uids"].append(record["uid"])
    for url in extras["websites"]:
        targets.setdefault(_clean_url(url), {"uids": [], "kind": "extra"})
    return targets


def _discover_feeds(parser: PageParser, page_url: str) -> list[str]:
    found: list[str] = []
    for feed in parser.feeds:
        url = _clean_url(resolve(page_url, feed["href"]))
        if "comments/feed" in url.lower():
            continue
        if url.startswith(("http://", "https://")) and url not in found:
            found.append(url)
    for href, _text in parser.links:
        url = _clean_url(resolve(page_url, href))
        lowered = url.lower()
        if not lowered.startswith(("http://", "https://")):
            continue
        if any(host in lowered for host in SOCIAL_HOSTS):
            continue
        if "comments/feed" in lowered or "comments=rss" in lowered:
            continue
        if lowered.endswith((".ics", ".rss", ".atom")) or re.search(
            r"(/feed/?$|/rss/?$|/atom/?$|feed=rss|format=rss)", lowered
        ):
            if url not in found:
                found.append(url)
    return found


def _fetch_site(
    url: str,
    settings: dict,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    accept: str | None = None,
) -> Response:
    cfg = settings["collector"]
    kwargs = {
        "timeout": settings["map"].get("timeout", 30),
        "user_agent": cfg["user_agent"],
        "delay": cfg.get("request_delay", 1.0),
        "max_bytes": cfg.get("max_response_bytes", 5_000_000),
    }
    if accept:
        kwargs["accept"] = accept
    response = fetch(url, etag=etag, last_modified=last_modified, **kwargs)
    if response.status is None:
        parsed = urlparse(url)
        if parsed.netloc.startswith("www."):
            alternate = parsed._replace(netloc=parsed.netloc[4:]).geturl()
            fallback = fetch(alternate, etag=etag, last_modified=last_modified, **kwargs)
            if fallback.status is not None:
                return fallback
    return response


def _feed_record(url: str, settings: dict, previous: dict, state: dict) -> dict:
    cached = state.get(url, {})
    response = _fetch_site(
        url,
        settings,
        etag=cached.get("etag"),
        last_modified=cached.get("last_modified"),
        accept="application/rss+xml,application/atom+xml,text/calendar,application/xml,text/xml,*/*",
    )
    if response.status == 304 and not previous:
        state.pop(url, None)
        response = _fetch_site(
            url,
            settings,
            accept="application/rss+xml,application/atom+xml,text/calendar,application/xml,text/xml,*/*",
        )
    if response.status == 304 and previous:
        row = dict(previous)
        row.update({"fetched_at": now_iso(), "status": 304, "changed": False})
        return row
    if response.status == 304:
        return {
            "url": url,
            "type": "unknown",
            "title": "",
            "items": [],
            "events": [],
            "fetched_at": now_iso(),
            "status": 304,
            "changed": False,
            "note": "not modified; no earlier copy available",
        }
    if not response.ok:
        return {
            "url": url,
            "status": response.status,
            "error": response.error or f"HTTP {response.status}",
            "fetched_at": now_iso(),
            "items": previous.get("items", []) if previous else [],
            "events": previous.get("events", []) if previous else [],
        }

    headers = response.headers
    state[url] = {
        "etag": headers.get("etag"),
        "last_modified": headers.get("last-modified"),
        "fetched_at": now_iso(),
    }
    content_type = response.content_type
    looks_like_ics = "calendar" in content_type or urlparse(url).path.lower().endswith(".ics")
    if looks_like_ics:
        parsed = parse_ics(response.body, url)
    else:
        parsed = parse_feed(response.body, url)
    parsed.update({"status": response.status, "fetched_at": now_iso(), "changed": True})
    return parsed


def _collect_page(
    url: str,
    uids: list[str],
    settings: dict,
    previous: dict | None,
    previous_feeds: dict[str, dict],
    state: dict,
    *,
    kind: str = "website",
    parent: str | None = None,
    follow: bool = True,
) -> list[dict]:
    cfg = settings["collector"]
    if cfg.get("respect_robots", True) and not robots_allowed(
        url, user_agent=cfg["user_agent"], timeout=settings["map"].get("timeout", 30)
    ):
        return [
            {
                "url": url,
                "kind": kind,
                "uids": uids,
                "parent": parent,
                "status": None,
                "error": "blocked by robots.txt",
                "fetched_at": now_iso(),
            }
        ]

    cached = state.get(url, {})
    response = _fetch_site(
        url,
        settings,
        etag=cached.get("etag"),
        last_modified=cached.get("last_modified"),
    )

    if response.status == 304 and not previous:
        state.pop(url, None)
        response = _fetch_site(url, settings)

    if response.status == 304 and previous:
        page = dict(previous)
        page.update(
            {
                "uids": uids,
                "parent": parent,
                "fetched_at": now_iso(),
                "status": 304,
                "changed": False,
            }
        )
        page["feeds"] = []
        for feed in previous.get("feeds", []):
            if not feed.get("url"):
                continue
            feed_row = _feed_record(
                feed["url"], settings, previous_feeds.get(feed["url"], {}), state
            )
            page["feeds"].append(feed_row)
            if feed_row.get("status") == 200:
                previous_feeds[feed["url"]] = feed_row
        return [page]

    if not response.ok:
        error_page = {
            "url": url,
            "kind": kind,
            "uids": uids,
            "parent": parent,
            "status": response.status,
            "error": response.error or f"HTTP {response.status}",
            "fetched_at": now_iso(),
        }
        if previous:
            error_page["content_hash"] = previous.get("content_hash")
            error_page["text_path"] = previous.get("text_path")
            error_page["title"] = previous.get("title")
        return [error_page]

    content_type = response.content_type
    if content_type and "html" not in content_type and not response.text().lstrip().startswith("<"):
        return [
            {
                "url": url,
                "kind": kind,
                "uids": uids,
                "parent": parent,
                "status": response.status,
                "error": f"unsupported content type: {content_type}",
                "fetched_at": now_iso(),
            }
        ]

    parser = PageParser()
    try:
        parser.feed(response.text())
    except Exception as exc:  # HTMLParser is forgiving; keep the page if it fails.
        return [
            {
                "url": url,
                "kind": kind,
                "uids": uids,
                "parent": parent,
                "status": response.status,
                "error": f"HTML parse error: {exc}",
                "fetched_at": now_iso(),
            }
        ]

    title = parser.title or urlparse(url).netloc
    body_text = parser.text[:200_000]
    digest, text_path = store_text(f"{title}\n\n{body_text}")
    headers = response.headers
    state[url] = {
        "etag": headers.get("etag"),
        "last_modified": headers.get("last-modified"),
        "content_hash": digest,
        "fetched_at": now_iso(),
    }

    page = {
        "url": url,
        "final_url": response.final_url,
        "kind": kind,
        "uids": uids,
        "parent": parent,
        "status": response.status,
        "title": title,
        "description": parser.meta_description[:500],
        "content_hash": digest,
        "text_path": text_path,
        "feeds": [],
        "fetched_at": now_iso(),
        "changed": digest != (previous or {}).get("content_hash"),
        "error": None,
    }

    feed_urls = _discover_feeds(parser, url)[: cfg.get("max_feeds_per_site", 4)]
    page["feeds"] = []
    for feed_url in feed_urls:
        feed_row = _feed_record(feed_url, settings, previous_feeds.get(feed_url, {}), state)
        page["feeds"].append(feed_row)
        if feed_row.get("status") == 200:
            previous_feeds[feed_url] = feed_row

    pages = [page]
    if follow and cfg.get("follow_update_links", True):
        host = urlparse(url).netloc
        seen = {url}
        candidates: list[str] = []
        for href, text in parser.links:
            target = _clean_url(resolve(url, href))
            if target in seen or not target.startswith(("http://", "https://")):
                continue
            if urlparse(target).netloc != host:
                continue
            if any(social in target.lower() for social in SOCIAL_HOSTS):
                continue
            if UPDATE_WORDS.search(href) or UPDATE_WORDS.search(text):
                seen.add(target)
                candidates.append(target)
        for target in candidates[: max(0, cfg.get("max_pages_per_site", 3) - 1)]:
            pages.extend(
                _collect_page(
                    target,
                    uids,
                    settings,
                    None,
                    previous_feeds,
                    state,
                    kind="update_page",
                    parent=url,
                    follow=False,
                )
            )
    return pages


def collect(
    inventory: list[dict],
    settings: dict,
    previous_sources: list[dict] | None = None,
    limit: int | None = None,
) -> list[dict]:
    cfg = settings["collector"]
    previous_sources = previous_sources or []
    previous_by_url = {row["url"]: row for row in previous_sources if row.get("url")}
    previous_feeds: dict[str, dict] = {}
    previous_update_pages: dict[str, list[dict]] = {}
    for row in previous_sources:
        for feed in row.get("feeds", []) or []:
            if feed.get("url"):
                previous_feeds[feed["url"]] = feed
        if row.get("kind") == "update_page" and row.get("parent"):
            previous_update_pages.setdefault(row["parent"], []).append(row)

    state = _load_state()
    targets = build_targets(inventory)
    rows: list[dict] = []

    if not cfg.get("fetch_sites", True):
        return previous_sources

    target_items = sorted(targets.items())
    if limit is not None:
        target_items = target_items[:limit]

    for url, meta in target_items:
        if meta.get("kind") == "facebook" and not cfg.get("include_facebook", False):
            rows.append(
                {
                    "url": url,
                    "kind": "facebook",
                    "uids": meta.get("uids", []),
                    "status": None,
                    "error": None,
                    "note": "skipped: Facebook has no unauthenticated page feed",
                    "fetched_at": now_iso(),
                }
            )
            continue
        collected = _collect_page(
            url,
            meta.get("uids", []),
            settings,
            previous_by_url.get(url),
            previous_feeds,
            state,
            kind=meta.get("kind", "website"),
        )
        rows.extend(collected)

        # A 304/network error on the homepage means we cannot rediscover
        # update links this run. Keep monitoring the pages found last time.
        if meta.get("kind", "website") == "website" and (
            not collected or collected[0].get("status") != 200
        ):
            for previous in previous_update_pages.get(url, []):
                previous_url = previous.get("url")
                if not previous_url:
                    continue
                rows.extend(
                    _collect_page(
                        previous_url,
                        previous.get("uids", []),
                        settings,
                        previous,
                        previous_feeds,
                        state,
                        kind="update_page",
                        parent=url,
                        follow=False,
                    )
                )

    for feed_url in _extra_sources()["feeds"]:
        feed_row = _feed_record(feed_url, settings, previous_feeds.get(feed_url, {}), state)
        rows.append(
            {
                "url": feed_url,
                "kind": "feed",
                "uids": [],
                "status": feed_row.get("status"),
                "error": feed_row.get("error"),
                "fetched_at": now_iso(),
                "feeds": [feed_row],
            }
        )

    rows = _dedupe_pages(rows)
    _save_state(state)
    return rows


def _dedupe_pages(rows: list[dict]) -> list[dict]:
    """Drop alternate URLs that serve byte-identical content on the same host."""
    seen: set[tuple[str, str]] = set()
    kept: list[dict] = []
    for row in rows:
        if row.get("kind") in ("website", "update_page", "extra") and row.get("content_hash"):
            key = (urlparse(row["url"]).netloc.lower(), row["content_hash"])
            if key in seen:
                continue
            seen.add(key)
        kept.append(row)
    return kept


def summary(rows: list[dict]) -> dict:
    pages = [row for row in rows if row.get("kind") in ("website", "update_page", "extra")]
    changed = [row for row in pages if row.get("changed") and row.get("status") != 304]
    errors = [row for row in rows if row.get("error")]

    feeds_by_url: dict[str, dict] = {}
    for row in rows:
        for feed in row.get("feeds", []) or []:
            url = feed.get("url")
            if not url:
                continue
            existing = feeds_by_url.get(url)
            weight = len(feed.get("items", []) or []) + len(feed.get("events", []) or [])
            old_weight = (
                len(existing.get("items", []) or []) + len(existing.get("events", []) or [])
                if existing
                else -1
            )
            if existing is None or weight > old_weight:
                feeds_by_url[url] = feed
    feeds = list(feeds_by_url.values())
    items = sum(len(feed.get("items", []) or []) for feed in feeds)
    events = sum(len(feed.get("events", []) or []) for feed in feeds)
    return {
        "sources": len(rows),
        "pages": len(pages),
        "changed_pages": len(changed),
        "feeds": len(feeds),
        "feed_items": items,
        "events": events,
        "errors": len(errors),
    }
