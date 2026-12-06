"""Fetch and parse the public Google My Maps export and viewer payload."""

from __future__ import annotations

import hashlib
import html
import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date

from .config import archdiocese_for, load_legend, style_colour

KML_URL = "https://www.google.com/maps/d/u/0/kml?mid={mid}&hl={hl}&forcekml=1"
VIEWER_URL = "https://www.google.com/maps/d/u/0/viewer?mid={mid}&hl={hl}"

FEATURE_ID = r"52[0-9A-F]{14}"
PLACE_ID_RE = re.compile(r"ChIJ[A-Za-z0-9_-]+")
FEATURE_BLOCK_RE = re.compile(
    r'\["(' + FEATURE_ID + r')",\[\[\[(-?[\d.]+),(-?[\d.]+)\]\]\]'
)
ICON_FEATURE_RE = re.compile(
    r'\[\[null,\[(-?[\d.]+),(-?[\d.]+)\]\],"0",null,"[^"]*",'
    r'\[-?[\d.]+,-?[\d.]+\],\[[^\]]*\],"(' + FEATURE_ID + r')"\]\],\[\["(.*?)"\]\]',
    re.S,
)
NAME_FIELD_RE = re.compile(r'\["name",\["(.*?)"\],1\]', re.S)
DESC_FIELD_RE = re.compile(r'\["description",\["(.*?)"\],1\]', re.S)

URL_RE = re.compile(r"(?:(?:https?://|www\.)[^\s<>\"')\]]+)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
PHONE_RE = re.compile(r"(?:(?:\+44|0044)\s?|0)(?:[\d\s().-]{9,14}\d)")
STYLE_RE = re.compile(r"icon-1670-([0-9A-Fa-f]{6})")

TRAILING_PUNCT = ".,;:!?'\")]}"
TYPOGRAPHIC = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"'})


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element, name: str):
    for child in element:
        if _local(child.tag) == name:
            yield child


def _child_text(element, name: str) -> str:
    for child in _children(element, name):
        return "".join(child.itertext()).strip()
    return ""


def _descendant(element, name: str):
    for child in element.iter():
        if _local(child.tag) == name:
            return child
    return None


def html_to_text(raw: str) -> str:
    """Turn the small HTML fragments used in KML descriptions into text."""
    if not raw:
        return ""
    value = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    value = re.sub(r"(?i)</p\s*>", "\n\n", value)
    value = re.sub(r"(?i)<li\s*>", "\n- ", value)
    value = re.sub(r"<[^>]+>", "", value)
    value = html.unescape(value)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in value.splitlines()]
    value = "\n".join(lines)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def normalise_url(value: str) -> str:
    value = value.strip().rstrip(TRAILING_PUNCT)
    if value.lower().startswith("www."):
        value = "https://" + value
    return value


def normalise_name(value: str) -> str:
    value = html.unescape(value or "").translate(TYPOGRAPHIC)
    value = re.sub(r"\s+", " ", value)
    return value.strip().lower()


def extract_contacts(text: str) -> dict[str, list[str]]:
    websites: list[str] = []
    facebook: list[str] = []
    youtube: list[str] = []
    for match in URL_RE.finditer(text or ""):
        url = normalise_url(match.group(0))
        lowered = url.lower()
        if "facebook.com" in lowered:
            target = facebook
        elif "youtube.com" in lowered or "youtu.be" in lowered:
            target = youtube
        else:
            target = websites
        if url not in target:
            target.append(url)

    emails: list[str] = []
    for match in EMAIL_RE.finditer(text or ""):
        value = match.group(0).strip(TRAILING_PUNCT).lower()
        if value not in emails:
            emails.append(value)

    phones: list[str] = []
    seen_digits: set[str] = set()
    for match in PHONE_RE.finditer(text or ""):
        raw = match.group(0).strip()
        digits = re.sub(r"\D", "", raw)
        if digits.startswith("0044"):
            digits = "44" + digits[4:]
        if len(digits) == 12 and digits.startswith("44"):
            normalised = "+" + digits
        elif len(digits) == 11 and digits.startswith("0"):
            normalised = digits
        else:
            continue
        if normalised not in seen_digits:
            seen_digits.add(normalised)
            phones.append(normalised)

    return {
        "websites": websites,
        "facebook": facebook,
        "youtube": youtube,
        "emails": emails,
        "phones": phones,
    }


def _unescape_js(value: str) -> str:
    value = re.sub(
        r"\\+u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), value
    )
    value = (
        value.replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace("\\/", "/")
    )
    value = re.sub(r"\\(.)", r"\1", value)
    return html.unescape(value)


def parse_kml(data: bytes) -> list[dict]:
    """Parse the My Maps KML export into flat place records."""
    root = ET.fromstring(data)
    records: list[dict] = []

    def walk(element, folder_path: list[str]) -> None:
        for child in element:
            tag = _local(child.tag)
            if tag == "Folder":
                name = _child_text(child, "name")
                walk(child, folder_path + ([name] if name else []))
            elif tag == "Document":
                walk(child, folder_path)
            elif tag == "Placemark":
                record = placemark(child, folder_path)
                if record:
                    records.append(record)

    walk(root, [])
    return records


def placemark(element, folder_path: list[str]) -> dict | None:
    name = _unescape_js(_child_text(element, "name"))
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return None
    point = _descendant(element, "coordinates")
    if point is None or not point.text:
        return None
    parts = point.text.strip().split(",")
    if len(parts) < 2:
        return None
    try:
        lon, lat = float(parts[0]), float(parts[1])
    except ValueError:
        return None

    raw_description = _child_text(element, "description")
    description = html_to_text(raw_description)
    style_url = _child_text(element, "styleUrl")
    colour = style_colour(style_url)
    if colour is None:
        inline = _descendant(element, "color")
        if inline is not None and inline.text and len(inline.text.strip()) >= 6:
            # KML colours are AABBGGRR; reverse to the familiar RRGGBB.
            bgr = inline.text.strip()[-6:]
            colour = (bgr[4:6] + bgr[2:4] + bgr[0:2]).upper()

    contacts = extract_contacts(description)
    return {
        "name": name.strip(),
        "lat": lat,
        "lon": lon,
        "description": description,
        "raw_description": raw_description,
        "style_url": style_url,
        "colour": colour,
        "folder": " / ".join(folder_path),
        "address": _extract_address(description),
        "feature_id": None,
        "place_id": None,
        **contacts,
    }


def _extract_address(text: str) -> str | None:
    match = re.search(r"(?im)^\s*address:\s*(.+)$", text or "")
    if match:
        return match.group(1).strip()
    return None


def parse_viewer(raw_html: str) -> dict[str, dict]:
    """Extract feature IDs, names, descriptions and place IDs from the viewer page.

    The viewer embeds two escaped JS payloads: an icon/label list and a
    feature-detail list. Both are undocumented and may change; the raw page is
    always archived so a parser break does not lose data.
    """
    text = raw_html.replace('\\"', '"')
    features: dict[str, dict] = {}

    for chunk in re.split(r'(?=\["' + FEATURE_ID + r'")', text):
        match = FEATURE_BLOCK_RE.match(chunk)
        if not match:
            continue
        feature_id, lat, lon = match.group(1), float(match.group(2)), float(match.group(3))
        name_match = NAME_FIELD_RE.search(chunk)
        desc_match = DESC_FIELD_RE.search(chunk)
        place_match = PLACE_ID_RE.search(chunk)
        features[feature_id] = {
            "feature_id": feature_id,
            "lat": lat,
            "lon": lon,
            "name": _unescape_js(name_match.group(1)) if name_match else "",
            "description": html_to_text(_unescape_js(desc_match.group(1)))
            if desc_match
            else "",
            "place_id": place_match.group(0) if place_match else None,
        }

    for match in ICON_FEATURE_RE.finditer(text):
        lat, lon, feature_id, name = match.groups()
        entry = features.setdefault(
            feature_id,
            {
                "feature_id": feature_id,
                "lat": float(lat),
                "lon": float(lon),
                "name": "",
                "description": "",
                "place_id": None,
            },
        )
        if not entry["name"]:
            entry["name"] = _unescape_js(name)
        entry.setdefault("lat", float(lat))
        entry.setdefault("lon", float(lon))

    return features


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


def join_records(records: list[dict], features: dict[str, dict]) -> None:
    """Attach feature IDs and place IDs to KML records by name and location."""
    by_key: dict[tuple, list[dict]] = defaultdict(list)
    by_coord: dict[tuple, list[dict]] = defaultdict(list)
    by_name: dict[str, list[dict]] = defaultdict(list)
    for feature in features.values():
        key = (
            normalise_name(feature.get("name", "")),
            round(feature["lat"], 5),
            round(feature["lon"], 5),
        )
        by_key[key].append(feature)
        by_coord[(round(feature["lat"], 5), round(feature["lon"], 5))].append(feature)
        if feature.get("name"):
            by_name[normalise_name(feature["name"])].append(feature)

    for record in records:
        key = (
            normalise_name(record["name"]),
            round(record["lat"], 5),
            round(record["lon"], 5),
        )
        candidate: dict | None = None
        if by_key.get(key):
            candidate = by_key[key][0]
        elif by_coord.get((round(record["lat"], 5), round(record["lon"], 5))):
            candidate = by_coord[(round(record["lat"], 5), round(record["lon"], 5))][0]
        else:
            near = [
                feature
                for feature in by_name.get(normalise_name(record["name"]), [])
                if _km(record["lat"], record["lon"], feature["lat"], feature["lon"]) < 20
            ]
            if len(near) == 1:
                candidate = near[0]

        if not candidate:
            continue
        record["feature_id"] = candidate["feature_id"]
        record["place_id"] = candidate.get("place_id")
        if not record.get("description") and candidate.get("description"):
            record["description"] = candidate["description"]
        if not record.get("name") and candidate.get("name"):
            record["name"] = candidate["name"]


def merge_duplicates(records: list[dict]) -> list[dict]:
    """Collapse placemarks that are exact name+coordinate duplicates."""
    grouped: dict[tuple, dict] = {}
    order: list[tuple] = []
    for record in records:
        key = (
            normalise_name(record["name"]),
            round(record["lat"], 5),
            round(record["lon"], 5),
        )
        if key not in grouped:
            record["source_count"] = 1
            grouped[key] = record
            order.append(key)
            continue
        existing = grouped[key]
        existing["source_count"] += 1
        for field in ("description", "place_id", "feature_id", "address"):
            if not existing.get(field) and record.get(field):
                existing[field] = record[field]
        for field in ("websites", "facebook", "youtube", "emails", "phones"):
            existing[field] = list(dict.fromkeys(existing[field] + record[field]))
    return [grouped[key] for key in order]


def _uid(record: dict) -> str:
    if record.get("feature_id"):
        return f"mm:{record['feature_id']}"
    digest = hashlib.sha1(
        f"{normalise_name(record['name'])}|{record['lat']:.5f}|{record['lon']:.5f}".encode()
    ).hexdigest()[:12]
    return f"kml:{digest}"


def build_inventory(
    kml_data: bytes,
    viewer_html: str,
    *,
    legend: dict | None = None,
    previous: list[dict] | None = None,
    today: str | None = None,
) -> tuple[list[dict], dict]:
    """Build the canonical, deduplicated inventory."""
    legend = legend if legend is not None else load_legend()
    today = today or date.today().isoformat()
    previous_by_uid = {row["uid"]: row for row in (previous or [])}
    previous_by_key = {
        (
            normalise_name(row.get("name", "")),
            round(row.get("lat", 0), 5),
            round(row.get("lon", 0), 5),
        ): row
        for row in (previous or [])
    }
    previous_by_feature = {
        row["feature_id"]: row for row in (previous or []) if row.get("feature_id")
    }

    records = parse_kml(kml_data)
    placemark_count = len(records)
    features = parse_viewer(viewer_html)
    join_records(records, features)
    records = merge_duplicates(records)

    for record in records:
        key = (
            normalise_name(record["name"]),
            round(record["lat"], 5),
            round(record["lon"], 5),
        )
        previous_row = previous_by_key.get(key)
        if previous_row is None and record.get("feature_id"):
            previous_row = previous_by_feature.get(record["feature_id"])
        record["uid"] = previous_row["uid"] if previous_row else _uid(record)
        record["colour"] = (record.get("colour") or "").upper() or None
        name, confirmed = archdiocese_for(record.get("colour"), legend)
        record["archdiocese"] = name
        record["archdiocese_confirmed"] = confirmed
        record["maps_url"] = (
            f"https://www.google.com/maps/place/?q=place_id:{record['place_id']}"
            if record.get("place_id")
            else None
        )
        previous_row = previous_by_uid.get(record["uid"])
        record["first_seen"] = previous_row.get("first_seen") if previous_row else today
        record["last_seen"] = today

    records.sort(key=lambda row: row["uid"])
    stats = {
        "placemarks": placemark_count,
        "unique": len(records),
        "linked": sum(1 for row in records if row.get("place_id")),
        "unlinked": sum(1 for row in records if not row.get("place_id")),
        "archdioceses": len({row["archdiocese"] for row in records}),
        "unconfirmed_colours": len(
            {row["colour"] for row in records if not row["archdiocese_confirmed"]}
        ),
    }
    return records, stats


def map_urls(settings: dict) -> tuple[str, str]:
    mid = settings["map"]["mid"]
    hl = settings["map"].get("hl", "en")
    return KML_URL.format(mid=mid, hl=hl), VIEWER_URL.format(mid=mid, hl=hl)
