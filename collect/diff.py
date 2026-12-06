"""Compare snapshots and render a human-readable weekly change report."""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from .config import ROOT
from .http import load_stored_text

INVENTORY_FIELDS = [
    "name",
    "archdiocese",
    "colour",
    "lat",
    "lon",
    "address",
    "description",
    "phones",
    "emails",
    "websites",
    "facebook",
    "youtube",
    "place_id",
    "place_id_source",
    "business_status",
    "moved_place_id",
    "source_count",
]

FIELD_LABELS = {
    "name": "Name",
    "archdiocese": "Archdiocese",
    "colour": "Colour",
    "lat": "Latitude",
    "lon": "Longitude",
    "address": "Address",
    "description": "Description",
    "phones": "Phone",
    "emails": "Email",
    "websites": "Website",
    "facebook": "Facebook",
    "youtube": "YouTube",
    "place_id": "Place ID",
    "place_id_source": "Place ID source",
    "business_status": "Business status",
    "moved_place_id": "Moved place ID",
    "source_count": "Source placemarks",
}


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def snapshot_dirs() -> list[Path]:
    root = ROOT / "data" / "snapshots"
    if not root.exists():
        return []
    return sorted(path for path in root.iterdir() if path.is_dir() and path.name[:4].isdigit())


def find_previous(date: str) -> Path | None:
    earlier = [path for path in snapshot_dirs() if path.name < date]
    return earlier[-1] if earlier else None


def _md(value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, list):
        value = ", ".join(str(item) for item in value) or "—"
    text = str(value).replace("|", "\\|").replace("\n", " ").strip()
    return text[:180] + ("…" if len(text) > 180 else "")


def _diff_rows(previous: list[dict], current: list[dict]) -> dict:
    old = {row["uid"]: row for row in previous}
    new = {row["uid"]: row for row in current}
    added = [new[uid] for uid in new.keys() - old.keys()]
    removed = [old[uid] for uid in old.keys() - new.keys()]
    changed: list[tuple[dict, dict, list[str]]] = []
    for uid in new.keys() & old.keys():
        fields = [
            field
            for field in INVENTORY_FIELDS
            if old[uid].get(field) != new[uid].get(field)
        ]
        if fields:
            changed.append((old[uid], new[uid], fields))
    added.sort(key=lambda row: row.get("name", ""))
    removed.sort(key=lambda row: row.get("name", ""))
    changed.sort(key=lambda pair: pair[1].get("name", ""))
    return {"added": added, "removed": removed, "changed": changed}


def _page_diff(previous: dict, current: dict, max_lines: int = 80) -> str:
    old = load_stored_text(previous.get("text_path"))
    new = load_stored_text(current.get("text_path"))
    if not old and not new:
        return "_No stored text available._\n"
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile="before",
            tofile="after",
            lineterm="",
            n=1,
        )
    )
    if not diff:
        return "_Content hash changed but extracted text is identical (markup-only change)._\n"
    if len(diff) > max_lines:
        diff = diff[:max_lines] + ["… diff truncated …"]
    return "```diff\n" + "\n".join(diff) + "\n```\n"


def _source_diff(previous: list[dict], current: list[dict]) -> dict:
    old = {row["url"]: row for row in previous if row.get("url")}
    new = {row["url"]: row for row in current if row.get("url")}

    added = [new[url] for url in new.keys() - old.keys()]
    removed = [old[url] for url in old.keys() - new.keys()]
    changed = [
        (old[url], new[url])
        for url in new.keys() & old.keys()
        if new[url].get("content_hash")
        and old[url].get("content_hash")
        and new[url]["content_hash"] != old[url]["content_hash"]
    ]

    old_feed_items: dict[str, set[str]] = {}
    old_events: dict[str, set[str]] = {}
    for row in previous:
        for feed in row.get("feeds", []) or []:
            key = feed.get("url", "")
            old_feed_items[key] = {
                item.get("id") or item.get("link") or item.get("title", "")
                for item in feed.get("items", []) or []
            }
            old_events[key] = {
                event.get("uid") or event.get("summary", "")
                for event in feed.get("events", []) or []
            }

    new_items: list[tuple[dict, dict]] = []
    new_events: list[tuple[dict, dict]] = []
    seen_items: set[tuple[str, str]] = set()
    seen_events: set[tuple[str, str]] = set()
    for row in current:
        for feed in row.get("feeds", []) or []:
            key = feed.get("url", "")
            known_items = old_feed_items.get(key, set())
            for item in feed.get("items", []) or []:
                ident = item.get("id") or item.get("link") or item.get("title", "")
                marker = (key, ident)
                if ident and ident not in known_items and marker not in seen_items:
                    seen_items.add(marker)
                    new_items.append((row, item))
            known_events = old_events.get(key, set())
            for event in feed.get("events", []) or []:
                ident = event.get("uid") or event.get("summary", "")
                marker = (key, ident)
                if ident and ident not in known_events and marker not in seen_events:
                    seen_events.add(marker)
                    new_events.append((row, event))

    added.sort(key=lambda row: row.get("url", ""))
    removed.sort(key=lambda row: row.get("url", ""))
    changed.sort(key=lambda pair: pair[1].get("url", ""))
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "new_items": new_items,
        "new_events": new_events,
    }


def render(
    date: str,
    *,
    previous_inventory: list[dict],
    current_inventory: list[dict],
    previous_sources: list[dict],
    current_sources: list[dict],
    stats: dict,
    source_stats: dict,
    places_stats: dict | None = None,
) -> str:
    inventory_changes = _diff_rows(previous_inventory, current_inventory)
    source_changes = _source_diff(previous_sources, current_sources)
    baseline = not previous_inventory

    lines: list[str] = [f"# Directory changes — {date}", ""]
    lines.append(
        f"**{stats.get('unique', len(current_inventory))} places** "
        f"({stats.get('placemarks', '?')} placemarks, "
        f"{stats.get('unique', len(current_inventory)) - stats.get('linked', 0)} unlinked). "
        f"**{stats.get('linked', 0)}** linked to Google Maps entities."
    )
    lines.append("")

    if not previous_inventory:
        lines.append("_Baseline run: no earlier snapshot to compare._")
        lines.append("")

    if baseline:
        lines.extend(["## Inventory", "", "_Baseline inventory recorded._", ""])
    else:
        lines.extend(["## Inventory", ""])
    if not baseline and inventory_changes["added"]:
        lines.extend(["### Added", "", "| Name | Archdiocese | Maps |", "|---|---|---|"])
        for row in inventory_changes["added"]:
            lines.append(
                f"| {_md(row.get('name'))} | {_md(row.get('archdiocese'))} | "
                f"{_md(row.get('maps_url'))} |"
            )
        lines.append("")
    if inventory_changes["removed"]:
        lines.extend(["### Removed", "", "| Name | Archdiocese |", "|---|---|"])
        for row in inventory_changes["removed"]:
            lines.append(f"| {_md(row.get('name'))} | {_md(row.get('archdiocese'))} |")
        lines.append("")
    if inventory_changes["changed"]:
        lines.extend(
            [
                "### Changed",
                "",
                "| Name | Field | Before | After |",
                "|---|---|---|---|",
            ]
        )
        for old, new, fields in inventory_changes["changed"]:
            for field in fields:
                lines.append(
                    f"| {_md(new.get('name'))} | {FIELD_LABELS.get(field, field)} | "
                    f"{_md(old.get(field))} | {_md(new.get(field))} |"
                )
        lines.append("")
    if not any(inventory_changes[key] for key in ("added", "removed", "changed")):
        lines.append("_No inventory changes._")
        lines.append("")

    unlinked = [row for row in current_inventory if not row.get("place_id")]
    if unlinked:
        lines.extend(
            [
                f"### Unlinked places ({len(unlinked)})",
                "",
                "These pins have no joined Google Maps entity. They may be custom",
                "points, or the viewer payload may not expose them.",
                "",
            ]
        )
        for row in unlinked[:60]:
            lines.append(f"- {row.get('name')} — {row.get('archdiocese')}")
        if len(unlinked) > 60:
            lines.append(f"- … and {len(unlinked) - 60} more (see inventory JSONL)")
        lines.append("")

    lines.extend(["## Websites and feeds", ""])
    lines.append(
        f"Checked {source_stats.get('sources', 0)} sources; "
        f"{source_stats.get('changed_pages', 0)} page(s) changed; "
        f"{source_stats.get('feed_items', 0)} feed item(s); "
        f"{source_stats.get('events', 0)} calendar event(s); "
        f"{source_stats.get('errors', 0)} error(s)."
    )
    lines.append("")

    if source_changes["changed"]:
        lines.extend(["### Changed pages", ""])
        for old, new in source_changes["changed"]:
            lines.append(f"#### {new.get('title') or new.get('url')}")
            lines.append("")
            lines.append(new.get("url", ""))
            lines.append("")
            lines.append(_page_diff(old, new))
    elif previous_sources:
        lines.extend(["_No monitored page content changed._", ""])

    if source_changes["new_items"] and not baseline:
        lines.extend(["### New feed items", ""])
        for row, item in source_changes["new_items"][:40]:
            title = item.get("title") or item.get("link") or "(untitled)"
            link = item.get("link") or row.get("url", "")
            date_text = item.get("date", "")
            lines.append(f"- [{title}]({link}) — {row.get('url', '')} {date_text}".rstrip())
        if len(source_changes["new_items"]) > 40:
            lines.append(f"- … and {len(source_changes['new_items']) - 40} more")
        lines.append("")

    if source_changes["new_events"] and not baseline:
        lines.extend(["### New calendar events", ""])
        for row, event in source_changes["new_events"][:40]:
            summary = event.get("summary") or "(untitled)"
            when = event.get("start", "")
            where = event.get("location", "")
            lines.append(f"- **{when}** — {summary} {where}".rstrip())
            lines.append(f"  {row.get('url', '')}")
        if len(source_changes["new_events"]) > 40:
            lines.append(f"- … and {len(source_changes['new_events']) - 40} more")
        lines.append("")

    if source_changes["added"] and not baseline:
        lines.extend(["### New monitored URLs", ""])
        for row in source_changes["added"]:
            lines.append(f"- {row.get('url')}")
        lines.append("")
    if source_changes["removed"] and not baseline:
        lines.extend(["### No longer monitored", ""])
        for row in source_changes["removed"]:
            lines.append(f"- {row.get('url')}")
        lines.append("")

    errors = [row for row in current_sources if row.get("error")]
    if errors:
        lines.extend(["## Errors", "", "| URL | Status | Error |", "|---|---|---|"])
        for row in errors[:80]:
            lines.append(
                f"| {_md(row.get('url'))} | {_md(row.get('status'))} | {_md(row.get('error'))} |"
            )
        if len(errors) > 80:
            lines.append(f"| … | | and {len(errors) - 80} more |")
        lines.append("")

    if places_stats:
        lines.extend(
            [
                "## Places API check",
                "",
                f"Checked {places_stats.get('checked', 0)} places: "
                f"{places_stats.get('closed', 0)} permanently closed, "
                f"{places_stats.get('moved', 0)} moved, "
                f"{places_stats.get('resolved', 0)} unlinked pin(s) resolved, "
                f"{places_stats.get('errors', 0)} error(s).",
                "",
                "_Results are in `data/places_api/` and are not merged into the archive._",
                "",
            ]
        )

    unconfirmed = sorted(
        {row.get("colour") for row in current_inventory if not row.get("archdiocese_confirmed")}
        - {None}
    )
    if unconfirmed:
        lines.extend(["## Legend still needed", ""])
        lines.append(
            "Add official names to `archdioceses.yml` for: "
            + ", ".join(f"`{colour}`" for colour in unconfirmed)
            + "."
        )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_report(date: str, markdown: str) -> Path:
    changes = ROOT / "data" / "changes"
    changes.mkdir(parents=True, exist_ok=True)
    path = changes / f"{date}.md"
    path.write_text(markdown, encoding="utf-8")
    (changes / "latest.md").write_text(markdown, encoding="utf-8")
    return path
