"""Optional Google Places API (New) adapter.

Disabled by default. Google's terms allow storing place IDs indefinitely but
restrict caching other place content, so by default results are written to a
dated report and are NOT merged into the archive.
"""

from __future__ import annotations

import json
import math
import os
from datetime import date
from difflib import SequenceMatcher
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .config import ROOT
from .http import fetch

PLACE_ENDPOINT = "https://places.googleapis.com/v1/places/{place_id}"
SEARCH_ENDPOINT = "https://places.googleapis.com/v1/places:searchText"

DETAIL_FIELDS = ",".join(
    [
        "id",
        "displayName",
        "formattedAddress",
        "websiteUri",
        "nationalPhoneNumber",
        "regularOpeningHours",
        "businessStatus",
        "movedPlace",
        "movedPlaceId",
        "googleMapsUri",
    ]
)

SEARCH_FIELDS = "places.id,places.displayName,places.formattedAddress,places.location"


class PlacesError(RuntimeError):
    pass


def _api_key(settings: dict) -> str:
    env_name = settings["places_api"].get("api_key_env", "GOOGLE_MAPS_API_KEY")
    key = os.environ.get(env_name, "").strip()
    if not key:
        raise PlacesError(f"{env_name} is not set")
    return key


def lookup(place_id: str, settings: dict) -> dict:
    key = _api_key(settings)
    response = fetch(
        PLACE_ENDPOINT.format(place_id=quote(place_id, safe="")),
        timeout=settings["map"].get("timeout", 30),
        user_agent=settings["collector"]["user_agent"],
        delay=0.0,
        extra_headers={
            "X-Goog-Api-Key": key,
            "X-Goog-FieldMask": DETAIL_FIELDS,
            "Accept": "application/json",
        },
    )
    if not response.ok:
        return {"place_id": place_id, "error": response.error or f"HTTP {response.status}"}
    try:
        data = json.loads(response.body)
    except json.JSONDecodeError as exc:
        return {"place_id": place_id, "error": f"invalid JSON: {exc}"}
    data["place_id"] = place_id
    return data


def search(name: str, lat: float, lon: float, settings: dict) -> dict:
    key = _api_key(settings)
    payload = json.dumps(
        {
            "textQuery": name,
            "maxResultCount": 3,
            "locationBias": {
                "circle": {
                    "center": {"latitude": lat, "longitude": lon},
                    "radius": 1500.0,
                }
            },
        }
    ).encode("utf-8")
    request = Request(
        SEARCH_ENDPOINT,
        data=payload,
        headers={
            "X-Goog-Api-Key": key,
            "X-Goog-FieldMask": SEARCH_FIELDS,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": settings["collector"]["user_agent"],
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=settings["map"].get("timeout", 30)) as response:
            return json.loads(response.read())
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {"query": name, "error": str(exc)}


def run(inventory: list[dict], settings: dict, today: str | None = None) -> list[dict]:
    """Look up every linked place. Returns report rows; never raises per-place."""
    today = today or date.today().isoformat()
    rows: list[dict] = []
    for record in inventory:
        place_id = record.get("place_id")
        if not place_id:
            continue
        row = lookup(place_id, settings)
        row["uid"] = record["uid"]
        row["name"] = record["name"]
        rows.append(row)

    if settings["places_api"].get("resolve_missing"):
        for record in inventory:
            if record.get("place_id"):
                continue
            result = search(record["name"], record["lat"], record["lon"], settings)
            candidates = result.get("places", []) or []
            best = _best_candidate(record, candidates)
            row = {
                "uid": record["uid"],
                "name": record["name"],
                "query": record["name"],
                "candidates": candidates,
                "resolved_place_id": best.get("id") if best else None,
                "error": result.get("error"),
            }
            if best:
                record["place_id"] = best["id"]
                record["place_id_source"] = "places_api_text_search"
                record["maps_url"] = (
                    f"https://www.google.com/maps/place/?q=place_id:{best['id']}"
                )
            rows.append(row)

    out_dir = ROOT / settings["output"]["data_dir"] / "places_api"
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / f"{today}.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    if settings["places_api"].get("persist"):
        by_uid = {row["uid"]: row for row in rows}
        for record in inventory:
            row = by_uid.get(record["uid"], {})
            record["business_status"] = row.get("businessStatus")
            record["moved_place_id"] = row.get("movedPlaceId")
            if settings["places_api"].get("use_websites") and row.get("websiteUri"):
                record.setdefault("websites", [])
                if row["websiteUri"] not in record["websites"]:
                    record["websites"].append(row["websiteUri"])

    return rows


def _best_candidate(record: dict, candidates: list[dict]) -> dict | None:
    """Pick a conservative Text Search match: similar name and very close."""
    best: tuple[float, dict] | None = None
    for candidate in candidates:
        location = candidate.get("location") or {}
        lat, lon = location.get("latitude"), location.get("longitude")
        if lat is None or lon is None:
            continue
        distance = _km(record["lat"], record["lon"], float(lat), float(lon))
        if distance > 2.0:
            continue
        display = (candidate.get("displayName") or {}).get("text", "")
        ratio = SequenceMatcher(
            None, _norm(record["name"]), _norm(display)
        ).ratio()
        if ratio < 0.6:
            continue
        score = ratio - (distance / 10.0)
        if best is None or score > best[0]:
            best = (score, candidate)
    return best[1] if best else None


def _norm(value: str) -> str:
    return " ".join((value or "").lower().replace("&", " and ").split())


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def summary(rows: list[dict]) -> dict:
    closed = [row for row in rows if row.get("businessStatus") == "CLOSED_PERMANENTLY"]
    moved = [row for row in rows if row.get("movedPlaceId")]
    errors = [row for row in rows if row.get("error")]
    resolved = [row for row in rows if row.get("resolved_place_id")]
    return {
        "checked": len(rows),
        "closed": len(closed),
        "moved": len(moved),
        "resolved": len(resolved),
        "errors": len(errors),
    }
