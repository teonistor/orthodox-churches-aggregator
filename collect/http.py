"""Small, polite HTTP layer built only on the standard library."""

from __future__ import annotations

import gzip
import time
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from .config import ROOT


@dataclass
class Response:
    url: str
    final_url: str
    status: int | None
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 300

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    def text(self) -> str:
        charset = "utf-8"
        raw_type = self.headers.get("content-type", "")
        if "charset=" in raw_type:
            charset = raw_type.split("charset=", 1)[1].split(";")[0].strip() or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


_last_request: dict[str, float] = {}
_robots_cache: dict[str, str] = {}


def _throttle(host: str, delay: float) -> None:
    now = time.monotonic()
    previous = _last_request.get(host)
    if previous is not None:
        wait = delay - (now - previous)
        if wait > 0:
            time.sleep(wait)
    _last_request[host] = time.monotonic()


def fetch(
    url: str,
    *,
    timeout: float = 30,
    user_agent: str = "OFSJB-Directory-Collector/1.0",
    delay: float = 1.0,
    max_bytes: int = 5_000_000,
    etag: str | None = None,
    last_modified: str | None = None,
    accept: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Fetch a URL without raising on ordinary HTTP/network errors."""
    parsed = urlparse(url)
    _throttle(parsed.netloc, delay)
    headers = {
        "User-Agent": user_agent,
        "Accept": accept or "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    if extra_headers:
        headers.update(extra_headers)

    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                body = body[:max_bytes]
            return Response(
                url=url,
                final_url=response.geturl(),
                status=response.status,
                headers={k.lower(): v for k, v in response.headers.items()},
                body=body,
            )
    except HTTPError as exc:
        if exc.code == 304:
            return Response(
                url=url,
                final_url=url,
                status=304,
                headers={k.lower(): v for k, v in exc.headers.items()},
            )
        return Response(url=url, final_url=url, status=exc.code, error=f"HTTP {exc.code}")
    except (URLError, TimeoutError, OSError, HTTPException, ValueError) as exc:
        return Response(url=url, final_url=url, status=None, error=str(exc))


def _robots_rules(text: str, agent: str) -> list[tuple[bool, str]]:
    """Return (allow, path-prefix) rules for the first matching group."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif key in ("allow", "disallow") and agents:
            rules.append((key == "allow", value))
    if rules:
        groups.append((agents, rules))

    token = agent.split("/")[0].lower()
    for group_agents, group_rules in groups:
        if "*" in group_agents or token in group_agents:
            return group_rules
    return []


def robots_allowed(url: str, *, user_agent: str, timeout: float = 15) -> bool:
    """Best-effort robots.txt check; network failures are treated as allowed."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    base = f"{parsed.scheme}://{parsed.netloc}"
    if base not in _robots_cache:
        response = fetch(
            base + "/robots.txt",
            timeout=timeout,
            user_agent=user_agent,
            delay=0.0,
            max_bytes=200_000,
            accept="text/plain,*/*",
        )
        _robots_cache[base] = response.text() if response.ok or response.status == 404 else ""
    rules = _robots_rules(_robots_cache[base], user_agent)
    if not rules:
        return True

    path = parsed.path or "/"
    best: tuple[int, bool] | None = None
    for allow, prefix in rules:
        if not prefix:
            continue
        if path.startswith(prefix):
            candidate = (len(prefix), allow)
            if best is None or candidate[0] > best[0] or (
                candidate[0] == best[0] and allow
            ):
                best = candidate
    return True if best is None else best[1]


def save_gzip(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb") as handle:
        handle.write(data)


def read_gzip(path: Path) -> bytes:
    with gzip.open(path, "rb") as handle:
        return handle.read()


def text_store_path(digest: str) -> Path:
    return ROOT / "data" / "text" / digest[:2] / f"{digest}.txt.gz"


def store_text(text: str) -> tuple[str, str]:
    """Content-address extracted page text. Returns (digest, relative path)."""
    import hashlib

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    path = text_store_path(digest)
    if not path.exists():
        save_gzip(path, text.encode("utf-8"))
    return digest, str(path.relative_to(ROOT))


def load_stored_text(relative_path: str | None) -> str:
    if not relative_path:
        return ""
    path = ROOT / relative_path
    if not path.exists():
        return ""
    try:
        return read_gzip(path).decode("utf-8", errors="replace")
    except OSError:
        return ""


def resolve(base: str, href: str) -> str:
    return urljoin(base, href.strip())
