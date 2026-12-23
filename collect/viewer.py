"""Ultra-basic static HTML viewer for the current directory.

The output is one self-contained ``index.html`` plus copies of the current CSV
and latest change report. It is meant to be served with
``python3 -m http.server`` and needs no JavaScript framework or build step.
"""

from __future__ import annotations

import html
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse


def _text(value) -> str:
    if value is None:
        return ""
    return str(value)


def _e(value) -> str:
    return html.escape(_text(value), quote=True)


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [_text(item) for item in value if item]
    return [_text(value)] if value else []


def _link(href: str, label: str, css: str = "") -> str:
    classes = f' class="{css}"' if css else ""
    return (
        f'<a href="{_e(href)}" target="_blank" rel="noopener noreferrer"{classes}>'
        f"{_e(label)}</a>"
    )


def _links(row: dict) -> str:
    links: list[str] = []
    for url in _as_list(row.get("websites")):
        if url.startswith(("http://", "https://")):
            host = urlparse(url).netloc or "Website"
            links.append(_link(url, host))
    for url in _as_list(row.get("facebook")):
        if url.startswith(("http://", "https://")):
            links.append(_link(url, "Facebook"))
    for url in _as_list(row.get("youtube")):
        if url.startswith(("http://", "https://")):
            links.append(_link(url, "YouTube"))

    maps_url = _text(row.get("maps_url"))
    if not maps_url and row.get("place_id"):
        maps_url = f"https://www.google.com/maps/place/?q=place_id:{row['place_id']}"
    if not maps_url and row.get("lat") is not None and row.get("lon") is not None:
        maps_url = (
            "https://www.google.com/maps/search/?api=1&query="
            f"{row['lat']},{row['lon']}"
        )
    if maps_url:
        links.append(_link(maps_url, "Map"))
    return "<br>".join(links) if links else "—"


def _contacts(row: dict) -> str:
    parts: list[str] = []
    for phone in _as_list(row.get("phones")):
        dial = re.sub(r"[^\d+]", "", phone)
        if dial:
            parts.append(f'<a href="tel:{_e(dial)}">{_e(phone)}</a>')
    for email in _as_list(row.get("emails")):
        parts.append(f'<a href="mailto:{_e(email)}">{_e(email)}</a>')
    return "<br>".join(parts) if parts else "—"


def _address(row: dict) -> str:
    parts: list[str] = []
    if row.get("address"):
        parts.append(_e(row["address"]))
    if row.get("lat") is not None and row.get("lon") is not None:
        parts.append(f'<div class="small">{_e(row["lat"])}, {_e(row["lon"])}</div>')
    if int(row.get("source_count") or 1) > 1:
        parts.append(f'<div class="small">{int(row["source_count"])} merged pins</div>')
    return "<br>".join(parts) if parts else "—"


def _name(row: dict) -> str:
    parts = [f"<strong>{_e(row.get('name') or '(unnamed)')}</strong>"]
    folder = _text(row.get("folder"))
    if folder and folder != "Orthodox churches":
        parts.append(f'<div class="small">{_e(folder)}</div>')
    description = _text(row.get("description"))
    if description:
        parts.append(
            '<details><summary>Description</summary>'
            f'<div class="desc">{_e(description)}</div></details>'
        )
    return "".join(parts)


def _arch(row: dict) -> str:
    colour = _text(row.get("colour")).upper()
    swatch = ""
    if re.fullmatch(r"[0-9A-F]{6}", colour):
        swatch = f'<span class="swatch" style="background:#{colour}"></span>'
    name = _text(row.get("archdiocese")) or "—"
    css = "" if row.get("archdiocese_confirmed") else "muted"
    return (
        f'{swatch}<span class="{css}">{_e(name)}</span>'
        f'<div class="small">{_e(colour or "no colour")}</div>'
    )


def _multiline(value) -> str:
    text = _text(value).strip()
    if not text:
        return "—"
    return f'<div class="cell-text">{_e(text)}</div>'


def _search_text(row: dict) -> str:
    fields = [
        row.get("name"),
        row.get("archdiocese"),
        row.get("colour"),
        row.get("address"),
        row.get("description"),
        row.get("folder"),
        row.get("place_id"),
        row.get("schedule_text"),
        row.get("events_text"),
        " ".join(_as_list(row.get("phones"))),
        " ".join(_as_list(row.get("emails"))),
        " ".join(_as_list(row.get("websites"))),
        " ".join(_as_list(row.get("facebook"))),
        " ".join(_as_list(row.get("youtube"))),
    ]
    text = " ".join(_text(value) for value in fields if value)
    return re.sub(r"\s+", " ", text).strip().lower()


def _place_rows(inventory: list[dict]) -> str:
    rows: list[str] = []
    for row in inventory:
        linked = "1" if row.get("place_id") else "0"
        rows.append(
            "<tr"
            f' data-search="{_e(_search_text(row))}"'
            f' data-arch="{_e(row.get("archdiocese") or "")}"'
            f' data-linked="{linked}">'
            f"<td>{_name(row)}</td>"
            f"<td>{_arch(row)}</td>"
            f"<td>{_address(row)}</td>"
            f"<td>{_contacts(row)}</td>"
            f"<td>{_multiline(row.get('schedule_text'))}</td>"
            f"<td>{_multiline(row.get('events_text'))}</td>"
            f"<td>{_links(row)}</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _source_feeds(row: dict) -> str:
    feeds = row.get("feeds") or []
    if not feeds:
        return "—"
    seen: set[str] = set()
    parts: list[str] = []
    for feed in feeds:
        url = _text(feed.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        items = len(feed.get("items") or [])
        events = len(feed.get("events") or [])
        bits = [f"{items} item(s)"]
        if events:
            bits.append(f"{events} event(s)")
        status = _text(feed.get("status"))
        if status:
            bits.append(f"HTTP {status}")
        if feed.get("error"):
            bits.append(_text(feed["error"]))
        parts.append(
            f'<div class="feed">{_link(url, url)} '
            f'<span class="small">{_e(" · ".join(bits))}</span></div>'
        )
    return "".join(parts) or "—"


def _source_rows(sources: list[dict]) -> str:
    ordered = sorted(
        sources,
        key=lambda row: (
            not bool(row.get("error")),
            row.get("kind") not in ("website", "update_page"),
            _text(row.get("url")),
        ),
    )
    rows: list[str] = []
    for row in ordered:
        url = _text(row.get("url"))
        kind = _text(row.get("kind")) or "source"
        labels = {
            "website": "homepage",
            "update_page": "subpage",
            "facebook": "Facebook",
            "feed": "feed",
            "extra": "extra",
        }
        kind_label = labels.get(kind, kind)
        status = row.get("status")
        if row.get("error"):
            badge = f'<span class="badge err">{_e(status or "ERR")}</span>'
        elif status == 304:
            badge = '<span class="badge">304</span>'
        elif status == 200:
            badge = '<span class="badge ok">200</span>'
        else:
            badge = f'<span class="badge">{_e(status or "—")}</span>'
        title = _text(row.get("title"))
        note = _text(row.get("note"))
        detail = f'<div class="small">{_e(title)}</div>' if title else ""
        error = (
            f'<div class="error-text">{_e(row.get("error"))}</div>'
            if row.get("error")
            else ""
        )
        rows.append(
            "<tr>"
            f"<td>{_link(url, url) if url else '—'}{detail}{error}</td>"
            f"<td>{_e(kind_label)}</td>"
            f"<td>{badge}</td>"
            f"<td>{_source_feeds(row)}</td>"
            f"<td>{_e(note) or '—'}</td>"
            "</tr>"
        )
    return "\n".join(rows)


def _unique_feeds(sources: list[dict]) -> list[dict]:
    feeds: dict[str, dict] = {}
    for row in sources:
        for feed in row.get("feeds") or []:
            url = _text(feed.get("url"))
            if not url:
                continue
            existing = feeds.get(url)
            weight = len(feed.get("items") or []) + len(feed.get("events") or [])
            old_weight = (
                len(existing.get("items") or []) + len(existing.get("events") or [])
                if existing
                else -1
            )
            if existing is None or weight > old_weight:
                feeds[url] = feed
    return list(feeds.values())


def render_html(
    inventory: list[dict],
    sources: list[dict],
    meta: dict | None = None,
    report_text: str = "",
    *,
    has_csv: bool = False,
    has_report: bool = False,
) -> str:
    meta = meta or {}
    places = len(inventory)
    linked = sum(1 for row in inventory if row.get("place_id"))
    unconfirmed = len(
        {row.get("colour") for row in inventory if not row.get("archdiocese_confirmed")}
    )
    errors = sum(1 for row in sources if row.get("error"))
    feeds = _unique_feeds(sources)
    feed_items = sum(len(feed.get("items") or []) for feed in feeds)
    events = sum(len(feed.get("events") or []) for feed in feeds)
    with_schedule = sum(1 for row in inventory if _text(row.get("schedule_text")).strip())
    with_events = sum(1 for row in inventory if _text(row.get("events_text")).strip())
    generated = _text(meta.get("generated_at") or meta.get("date")) or "unknown"
    arch_values = sorted({_text(row.get("archdiocese")) for row in inventory if row.get("archdiocese")})

    download_links = []
    if has_csv:
        download_links.append('<a href="inventory.csv">Download CSV</a>')
    if has_report:
        download_links.append('<a href="changes.md">Latest report (Markdown)</a>')
    downloads = " · ".join(download_links)

    arch_options = "\n".join(
        f'<option value="{_e(value)}">{_e(value)}</option>' for value in arch_values
    )
    report_section = ""
    if report_text:
        report_section = f"""
<section>
  <h2>Latest change report</h2>
  <details>
    <summary>Show report text</summary>
    <pre class="report">{_e(report_text)}</pre>
  </details>
</section>
"""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Orthodox churches in the UK — directory</title>
<style>{_CSS}</style>
</head>
<body>
<header>
  <h1>Orthodox churches in the UK</h1>
  <p class="muted">Generated {_e(generated)} from the public Google My Maps directory.
  {downloads}</p>
  <p class="stats">
    <span><strong>{places}</strong> places</span>
    <span><strong>{linked}</strong> linked to Google Maps</span>
    <span><strong>{len(sources)}</strong> sources</span>
    <span><strong>{len(feeds)}</strong> feeds / {feed_items} items / {events} events</span>
    <span><strong>{with_schedule}</strong> with schedule</span>
    <span><strong>{with_events}</strong> with specific events</span>
    <span><strong>{errors}</strong> source errors</span>
    <span><strong>{unconfirmed}</strong> unconfirmed colours</span>
  </p>
</header>
<main>
  <section class="controls" aria-label="Filters">
    <input id="q" type="search" placeholder="Search name, address, description…" autocomplete="off">
    <select id="arch">
      <option value="">All archdioceses</option>
      {arch_options}
    </select>
    <label><input id="linked" type="checkbox"> Google Maps linked only</label>
    <span id="shown" class="muted"></span>
  </section>

  <div class="table-wrap">
    <table id="places">
      <thead>
        <tr>
          <th>Name</th>
          <th>Archdiocese</th>
          <th>Address</th>
          <th>Contact</th>
          <th>Schedule (usual)</th>
          <th>Specific events</th>
          <th>Links</th>
        </tr>
      </thead>
      <tbody>
{_place_rows(inventory)}
      </tbody>
    </table>
  </div>

  <section>
    <h2>Monitored sources</h2>
    <p class="muted">Errors are shown first. Feeds and subpages are refreshed by the collector.</p>
    <details>
      <summary>Show {len(sources)} sources</summary>
      <div class="table-wrap">
        <table id="sources">
          <thead>
            <tr>
              <th>Source</th>
              <th>Type</th>
              <th>Status</th>
              <th>Feeds</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
{_source_rows(sources)}
          </tbody>
        </table>
      </div>
    </details>
  </section>
{report_section}
</main>
<script>{_SCRIPT}</script>
</body>
</html>
"""


def export_site(
    data_dir: Path,
    inventory: list[dict],
    sources: list[dict],
    meta: dict | None = None,
    report_path: Path | None = None,
) -> Path:
    """Write ``data/site/index.html`` and copy the CSV/report beside it."""
    site_dir = data_dir / "site"
    site_dir.mkdir(parents=True, exist_ok=True)

    csv_source = data_dir / "current" / "inventory.csv"
    has_csv = csv_source.exists()
    if has_csv:
        shutil.copyfile(csv_source, site_dir / "inventory.csv")

    report_path = report_path or data_dir / "changes" / "latest.md"
    has_report = report_path.exists()
    report_text = ""
    if has_report:
        report_text = report_path.read_text(encoding="utf-8")
        shutil.copyfile(report_path, site_dir / "changes.md")

    index = site_dir / "index.html"
    index.write_text(
        render_html(
            inventory,
            sources,
            meta,
            report_text,
            has_csv=has_csv,
            has_report=has_report,
        ),
        encoding="utf-8",
    )
    return index


_CSS = r"""
:root {
  --bg: #ffffff;
  --fg: #17202a;
  --muted: #5d6d7e;
  --line: #d5dbdb;
  --soft: #f4f6f7;
  --link: #1a5276;
  --ok: #e8f6ef;
  --ok-fg: #196f3d;
  --err: #fdecea;
  --err-fg: #922b21;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #161a1d;
    --fg: #e5e8e8;
    --muted: #aab7b8;
    --line: #34495e;
    --soft: #21272b;
    --link: #85c1e9;
    --ok: #1e3a2f;
    --ok-fg: #a9dfbf;
    --err: #3b2020;
    --err-fg: #f5b7b1;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font: 16px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
}
header {
  padding: 1.25rem 1.5rem;
  border-bottom: 1px solid var(--line);
}
main { padding: 1rem 1.5rem 3rem; }
h1 { margin: 0 0 .35rem; font-size: 1.75rem; }
h2 { margin-top: 2rem; font-size: 1.25rem; }
a { color: var(--link); }
.muted, .small { color: var(--muted); }
.small { font-size: .82rem; }
.stats span { display: inline-block; margin: .2rem 1.1rem .2rem 0; }
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: .65rem;
  align-items: center;
  margin: 1.1rem 0;
}
input, select {
  padding: .45rem .55rem;
  font: inherit;
  color: var(--fg);
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 5px;
}
input[type="search"] { min-width: min(28rem, 100%); }
.table-wrap { overflow-x: auto; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: .9rem;
}
th, td {
  padding: .55rem .6rem;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--line);
}
th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--bg);
  white-space: nowrap;
}
tr[hidden] { display: none; }
#sources td:first-child { min-width: 18rem; word-break: break-word; }
.swatch {
  display: inline-block;
  width: .9em;
  height: .9em;
  margin-right: .3em;
  border: 1px solid #0006;
  border-radius: 2px;
  vertical-align: -.08em;
}
details { margin-top: .25rem; }
details summary { cursor: pointer; color: var(--muted); font-size: .82rem; }
.desc {
  max-width: 55ch;
  max-height: 18rem;
  overflow: auto;
  margin-top: .4rem;
  padding: .55rem;
  white-space: pre-wrap;
  background: var(--soft);
  border-radius: 5px;
}
.cell-text {
  min-width: 12rem;
  max-width: 28rem;
  white-space: pre-wrap;
}
.badge {
  display: inline-block;
  padding: .08rem .45rem;
  border-radius: 999px;
  background: var(--soft);
  font-size: .78rem;
  white-space: nowrap;
}
.badge.ok { background: var(--ok); color: var(--ok-fg); }
.badge.err { background: var(--err); color: var(--err-fg); }
.error-text { color: var(--err-fg); font-size: .82rem; }
.feed { margin-bottom: .25rem; word-break: break-word; }
.report {
  max-height: 60vh;
  overflow: auto;
  padding: 1rem;
  white-space: pre-wrap;
  background: var(--soft);
  border: 1px solid var(--line);
  border-radius: 6px;
}
@media (max-width: 800px) {
  header, main { padding-left: .75rem; padding-right: .75rem; }
  th, td { padding: .45rem .4rem; }
}
"""


_SCRIPT = r"""
const rows = Array.from(document.querySelectorAll('#places tbody tr'));
const q = document.getElementById('q');
const arch = document.getElementById('arch');
const linked = document.getElementById('linked');
const shown = document.getElementById('shown');

function applyFilters() {
  const terms = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const wantArch = arch.value;
  const onlyLinked = linked.checked;
  let count = 0;
  for (const row of rows) {
    const haystack = row.dataset.search || '';
    const matchesText = terms.every(term => haystack.includes(term));
    const matchesArch = !wantArch || row.dataset.arch === wantArch;
    const matchesLinked = !onlyLinked || row.dataset.linked === '1';
    const visible = matchesText && matchesArch && matchesLinked;
    row.hidden = !visible;
    if (visible) count++;
  }
  shown.textContent = `${count} of ${rows.length} places shown`;
}

q.addEventListener('input', applyFilters);
arch.addEventListener('change', applyFilters);
linked.addEventListener('change', applyFilters);
applyFilters();
"""
