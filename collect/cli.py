"""Command line entry points for the directory collector."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date as date_type
from datetime import datetime, timezone
from pathlib import Path

from . import diff, mymaps, places, sites, viewer
from .config import ROOT, load_legend, load_settings
from .http import fetch, save_gzip

CSV_FIELDS = [
    "uid",
    "name",
    "archdiocese",
    "archdiocese_confirmed",
    "colour",
    "lat",
    "lon",
    "address",
    "phones",
    "emails",
    "websites",
    "facebook",
    "youtube",
    "place_id",
    "place_id_source",
    "business_status",
    "moved_place_id",
    "maps_url",
    "feature_id",
    "folder",
    "description",
    "schedule_text",
    "events_text",
    "extracted_at",
    "extraction_status",
    "source_count",
    "first_seen",
    "last_seen",
]


def _today() -> str:
    return date_type.today().isoformat()


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            values = {}
            for field in CSV_FIELDS:
                value = row.get(field)
                if isinstance(value, list):
                    value = "; ".join(str(item) for item in value)
                values[field] = value
            writer.writerow(values)


def _data_dir(settings: dict) -> Path:
    path = ROOT / settings["output"]["data_dir"]
    path.mkdir(parents=True, exist_ok=True)
    return path


def _fetch_map(settings: dict, date_dir: Path) -> tuple[bytes, str]:
    kml_url, viewer_url = mymaps.map_urls(settings)
    timeout = settings["map"].get("timeout", 30)
    ua = settings["collector"]["user_agent"]
    delay = settings["collector"].get("request_delay", 1.0)

    kml_response = fetch(kml_url, timeout=timeout, user_agent=ua, delay=delay)
    if not kml_response.ok:
        raise RuntimeError(
            f"could not fetch KML ({kml_response.error or kml_response.status})"
        )
    raw_dir = date_dir / "raw"
    save_gzip(raw_dir / "mymaps.kml.gz", kml_response.body)

    viewer_response = fetch(viewer_url, timeout=timeout, user_agent=ua, delay=delay)
    if not viewer_response.ok:
        raise RuntimeError(
            f"could not fetch viewer page ({viewer_response.error or viewer_response.status})"
        )

    save_gzip(raw_dir / "viewer.html.gz", viewer_response.body)
    return kml_response.body, viewer_response.text()


def _write_snapshot(
    snapshot_dir: Path,
    inventory: list[dict],
    sources: list[dict],
    meta: dict,
) -> None:
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(snapshot_dir / "inventory.jsonl", inventory)
    _write_jsonl(snapshot_dir / "sources.jsonl", sources)
    (snapshot_dir / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _previous_snapshot(date: str) -> Path | None:
    return diff.find_previous(date)


def _load_previous(date: str) -> tuple[list[dict], list[dict]]:
    previous = _previous_snapshot(date)
    if not previous:
        return [], []
    return (
        diff.load_jsonl(previous / "inventory.jsonl"),
        diff.load_jsonl(previous / "sources.jsonl"),
    )


def _load_extracted(data_dir: Path) -> dict[str, dict]:
    rows = diff.load_jsonl(data_dir / "current" / "extracted.jsonl")
    out: dict[str, dict] = {}
    for row in rows:
        uid = row.get("uid")
        if uid:
            out[uid] = row
    return out


def _merge_extracted(inventory: list[dict], data_dir: Path) -> list[dict]:
    extracted = _load_extracted(data_dir)
    for row in inventory:
        extra = extracted.get(row.get("uid"), {})
        row["schedule_text"] = extra.get("schedule_text", "")
        row["events_text"] = extra.get("events_text", "")
        row["extracted_at"] = extra.get("extracted_at", "")
        row["extraction_status"] = extra.get("status", "")
    return inventory


def _build_report(
    date: str,
    inventory: list[dict],
    sources: list[dict],
    stats: dict,
    source_stats: dict,
    places_stats: dict | None,
    previous_inventory: list[dict],
    previous_sources: list[dict],
) -> Path:
    markdown = diff.render(
        date,
        previous_inventory=previous_inventory,
        current_inventory=inventory,
        previous_sources=previous_sources,
        current_sources=sources,
        stats=stats,
        source_stats=source_stats,
        places_stats=places_stats,
    )
    return diff.write_report(date, markdown)


def _export_site(
    data_dir: Path,
    inventory: list[dict],
    sources: list[dict],
    meta: dict,
    report_path: Path | None = None,
) -> Path | None:
    try:
        path = viewer.export_site(data_dir, inventory, sources, meta, report_path)
    except OSError as exc:
        print(f"warning: could not write HTML viewer: {exc}", file=sys.stderr)
        return None
    print(f"HTML: {path.relative_to(ROOT)}")
    return path


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings()
    date = args.date or _today()
    data_dir = _data_dir(settings)
    snapshot_dir = data_dir / "snapshots" / date

    previous_inventory, previous_sources = _load_previous(date)

    print(f"Fetching map {settings['map']['mid']} …")
    try:
        kml_data, viewer_html = _fetch_map(settings, snapshot_dir)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    inventory, stats = mymaps.build_inventory(
        kml_data,
        viewer_html,
        legend=load_legend(),
        previous=previous_inventory,
        today=date,
    )
    print(
        f"Parsed {stats['placemarks']} placemarks -> {stats['unique']} unique places "
        f"({stats['linked']} linked, {stats['unlinked']} unlinked)"
    )

    places_stats = None
    if args.places_api:
        if not settings["places_api"].get("enabled", False) and not args.force_places:
            print(
                "warning: Places API is disabled in config; use --force-places to override",
                file=sys.stderr,
            )
        else:
            try:
                rows = places.run(inventory, settings, date)
                places_stats = places.summary(rows)
                print(f"Places API: {places_stats}")
            except places.PlacesError as exc:
                print(f"warning: Places API skipped: {exc}", file=sys.stderr)

    if args.skip_sites:
        sources = previous_sources or diff.load_jsonl(data_dir / "current" / "sources.jsonl")
        source_stats = sites.summary(sources)
        print("Skipping site enrichment; keeping previous sources.")
    else:
        print("Checking parish websites and feeds …")
        sources = sites.collect(
            inventory, settings, previous_sources, limit=args.limit
        )
        source_stats = sites.summary(sources)
        print(f"Sources: {source_stats}")

    meta = {
        "date": date,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "map_mid": settings["map"]["mid"],
        "inventory": stats,
        "sources": source_stats,
        "places_api": places_stats,
        "sites_skipped": bool(args.skip_sites),
    }

    _write_snapshot(snapshot_dir, inventory, sources, meta)
    _write_jsonl(data_dir / "current" / "inventory.jsonl", inventory)
    _write_jsonl(data_dir / "current" / "sources.jsonl", sources)
    (data_dir / "current" / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    report_path = None
    if not args.no_report:
        report_path = _build_report(
            date,
            inventory,
            sources,
            stats,
            source_stats,
            places_stats,
            previous_inventory,
            previous_sources,
        )
        print(f"Report: {report_path.relative_to(ROOT)}")

    _merge_extracted(inventory, data_dir)
    _write_csv(data_dir / "current" / "inventory.csv", inventory)
    _export_site(data_dir, inventory, sources, meta, report_path)
    print(f"Snapshot: {snapshot_dir.relative_to(ROOT)}")
    return 0


def cmd_inventory(args: argparse.Namespace) -> int:
    args.skip_sites = True
    args.no_report = True
    args.places_api = False
    args.force_places = False
    return cmd_run(args)


def cmd_enrich(args: argparse.Namespace) -> int:
    settings = load_settings()
    date = args.date or _today()
    data_dir = _data_dir(settings)
    current = data_dir / "current"
    inventory = diff.load_jsonl(current / "inventory.jsonl")
    if not inventory:
        print("error: no current inventory; run `python3 -m collect run` first", file=sys.stderr)
        return 1
    previous_sources = diff.load_jsonl(current / "sources.jsonl")
    sources = sites.collect(inventory, settings, previous_sources, limit=args.limit)
    source_stats = sites.summary(sources)

    snapshot_dir = data_dir / "snapshots" / date
    previous_inventory, previous_sources_snapshot = _load_previous(date)
    meta_path = snapshot_dir / "meta.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    meta.update(
        {
            "date": date,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "sources": source_stats,
        }
    )
    _write_jsonl(current / "sources.jsonl", sources)
    _write_snapshot(snapshot_dir, inventory, sources, meta)
    (current / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    path = _build_report(
        date,
        inventory,
        sources,
        meta.get("inventory", {}),
        source_stats,
        meta.get("places_api"),
        previous_inventory,
        previous_sources_snapshot,
    )
    print(f"Sources: {source_stats}")
    print(f"Report: {path.relative_to(ROOT)}")
    _merge_extracted(inventory, data_dir)
    _write_csv(current / "inventory.csv", inventory)
    _export_site(data_dir, inventory, sources, meta, path)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    settings = load_settings()
    date = args.date or _today()
    data_dir = _data_dir(settings)
    inventory = diff.load_jsonl(data_dir / "current" / "inventory.jsonl")
    sources = diff.load_jsonl(data_dir / "current" / "sources.jsonl")
    if not inventory:
        print("error: no current inventory; run a collection first", file=sys.stderr)
        return 1
    previous_inventory, previous_sources = _load_previous(date)
    meta_path = data_dir / "current" / "meta.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    path = _build_report(
        date,
        inventory,
        sources,
        meta.get("inventory", {}),
        meta.get("sources", sites.summary(sources)),
        meta.get("places_api"),
        previous_inventory,
        previous_sources,
    )
    print(f"Report: {path.relative_to(ROOT)}")
    _merge_extracted(inventory, data_dir)
    _write_csv(data_dir / "current" / "inventory.csv", inventory)
    _export_site(data_dir, inventory, sources, meta, path)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    settings = load_settings()
    data_dir = _data_dir(settings)
    inventory = diff.load_jsonl(data_dir / "current" / "inventory.jsonl")
    sources = diff.load_jsonl(data_dir / "current" / "sources.jsonl")
    if not inventory:
        print("error: no current inventory; run a collection first", file=sys.stderr)
        return 1
    meta_path = data_dir / "current" / "meta.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    _merge_extracted(inventory, data_dir)
    _write_csv(data_dir / "current" / "inventory.csv", inventory)
    path = viewer.export_site(data_dir, inventory, sources, meta)
    print(f"HTML: {path.relative_to(ROOT)}")
    print(
        f"Serve with: cd {path.parent.relative_to(ROOT)} "
        "&& python3 -m http.server 8000"
    )
    return 0


def cmd_legend(args: argparse.Namespace) -> int:
    settings = load_settings()
    legend = load_legend()
    data_dir = _data_dir(settings)
    inventory = diff.load_jsonl(data_dir / "current" / "inventory.jsonl")
    counts: dict[str, int] = {}
    for row in inventory:
        colour = row.get("colour") or "—"
        counts[colour] = counts.get(colour, 0) + 1
    print(f"{'Colour':8} {'Pins':>5}  Name")
    for colour in sorted(legend, key=lambda value: (-counts.get(value, 0), value)):
        entry = legend[colour]
        print(
            f"{colour:8} {counts.get(colour, 0):>5}  "
            f"{entry.get('name') or '—'}  ({entry.get('note') or ''})"
        )
    extras = sorted(set(counts) - set(legend))
    for colour in extras:
        print(f"{colour:8} {counts[colour]:>5}  (not in archdioceses.yml)")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    settings = load_settings()
    data_dir = _data_dir(settings)
    current = data_dir / "current"
    inventory = diff.load_jsonl(current / "inventory.jsonl")
    sources = diff.load_jsonl(current / "sources.jsonl")
    meta_path = current / "meta.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    print(f"Places: {len(inventory)}")
    print(f"Linked: {sum(1 for row in inventory if row.get('place_id'))}")
    print(f"Sources: {len(sources)}")
    print(f"Last run: {meta.get('generated_at', 'never')}")
    print(f"Snapshots: {len(diff.snapshot_dirs())}")
    if meta.get("inventory"):
        print(f"Inventory: {meta['inventory']}")
    if meta.get("sources"):
        print(f"Source summary: {meta['sources']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="collect",
        description="Collect and monitor the OFSJB Orthodox church directory.",
    )
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="fetch, parse, enrich, snapshot and report")
    run.add_argument("--date", help="snapshot date (YYYY-MM-DD); defaults to today")
    run.add_argument("--skip-sites", action="store_true", help="do not fetch parish websites")
    run.add_argument("--limit", type=int, default=None, help="check at most N sources (debugging)")
    run.add_argument("--no-report", action="store_true", help="skip the Markdown report")
    run.add_argument("--places-api", action="store_true", help="run the optional Places API check")
    run.add_argument(
        "--force-places",
        action="store_true",
        help="run Places API even if disabled in config",
    )

    inventory = sub.add_parser("inventory", help="fetch and parse the map only")
    inventory.add_argument("--date", help="snapshot date (YYYY-MM-DD)")
    inventory.add_argument("--skip-sites", action="store_true", help=argparse.SUPPRESS)
    inventory.add_argument("--limit", type=int, default=None, help=argparse.SUPPRESS)
    inventory.add_argument("--no-report", action="store_true", help=argparse.SUPPRESS)
    inventory.add_argument("--places-api", action="store_true", help=argparse.SUPPRESS)
    inventory.add_argument("--force-places", action="store_true", help=argparse.SUPPRESS)

    enrich = sub.add_parser("enrich", help="refresh websites and feeds using current inventory")
    enrich.add_argument("--date", help="snapshot date (YYYY-MM-DD)")
    enrich.add_argument("--limit", type=int, default=None, help="check at most N sources")

    report = sub.add_parser("report", help="rebuild the change report from current files")
    report.add_argument("--date", help="report date (YYYY-MM-DD)")

    sub.add_parser("export", help="write the static HTML viewer")
    sub.add_parser("legend", help="show colour coverage and legend names")
    sub.add_parser("status", help="show counts and last run time")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    commands = {
        "run": cmd_run,
        "inventory": cmd_inventory,
        "enrich": cmd_enrich,
        "report": cmd_report,
        "export": cmd_export,
        "legend": cmd_legend,
        "status": cmd_status,
    }
    return commands[args.command](args)
