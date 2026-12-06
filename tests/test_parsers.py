"""Parser tests. Run with: python3 -m unittest discover -s tests -v"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from collect.config import load_legend
from collect.mymaps import (
    build_inventory,
    extract_contacts,
    parse_kml,
    parse_viewer,
)

KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <Folder>
      <name>Orthodox churches</name>
      <Placemark>
        <name>Test &amp; Church</name>
        <description><![CDATA[Address: 1 High St<br>Website: https://example.org<br>Email: a@b.c<br>Phone: +44 7476 946298]]></description>
        <styleUrl>#icon-1670-E65100-nodesc</styleUrl>
        <Point><coordinates>-0.1,51.5,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>Test &amp; Church</name>
        <description><![CDATA[Address: 1 High St<br>Website: https://example.org<br>Email: a@b.c<br>Phone: +44 7476 946298]]></description>
        <styleUrl>#icon-1670-E65100-nodesc</styleUrl>
        <Point><coordinates>-0.1,51.5,0</coordinates></Point>
      </Placemark>
    </Folder>
  </Document>
</kml>
"""

VIEWER = (
    'icon [["u"],null,1,1,[[null,[51.5,-0.1]],\\"0\\",null,\\"WN\\",'
    '[51.5,-0.1],[0,0],\\"52D148EE619054D2\\"]],[[\\"Test \\\\u0026 Church\\"]]] '
    'detail [\\"52D148EE619054D2\\",[[[51.5,-0.1]]],null,null,0,'
    '[[\\"name\\",[\\"Test \\\\u0026 Church\\"],1],'
    '[\\"description\\",[\\"Website: https://example.org\\\\nEmail: a@b.c\\"],1],'
    'null,null,[null,\\"ChIJabc\\",true]],null,0]'
)

LEGEND = """\
E65100:
  name: Greek Orthodox Archdiocese of Thyateira and Great Britain
FFD600: (yellow) 59
"""


class KmlTests(unittest.TestCase):
    def test_parse_and_contacts(self) -> None:
        records = parse_kml(KML.encode("utf-8"))
        self.assertEqual(len(records), 2)
        record = records[0]
        self.assertEqual(record["name"], "Test & Church")
        self.assertEqual(record["colour"], "E65100")
        self.assertEqual(record["address"], "1 High St")
        self.assertEqual(record["websites"], ["https://example.org"])
        self.assertEqual(record["emails"], ["a@b.c"])
        self.assertEqual(record["phones"], ["+447476946298"])
        self.assertIn("Orthodox churches", record["folder"])

    def test_extract_contacts_ignores_non_uk_numbers(self) -> None:
        contacts = extract_contacts("Call 12345 or +44 20 7946 0958")
        self.assertEqual(contacts["phones"], ["+442079460958"])


class ViewerTests(unittest.TestCase):
    def test_parse_payloads(self) -> None:
        features = parse_viewer(VIEWER)
        self.assertIn("52D148EE619054D2", features)
        feature = features["52D148EE619054D2"]
        self.assertEqual(feature["place_id"], "ChIJabc")
        self.assertIn("Test", feature["name"])
        self.assertIn("example.org", feature["description"])


class InventoryTests(unittest.TestCase):
    def test_join_dedupe_and_legend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "archdioceses.yml"
            path.write_text(LEGEND, encoding="utf-8")
            legend = load_legend(path)
        self.assertEqual(
            legend["E65100"]["name"],
            "Greek Orthodox Archdiocese of Thyateira and Great Britain",
        )
        self.assertIsNone(legend["FFD600"]["name"])
        self.assertIn("yellow", legend["FFD600"]["note"] or "")

        inventory, stats = build_inventory(
            KML.encode("utf-8"), VIEWER, legend=legend, today="2026-11-30"
        )
        self.assertEqual(stats["placemarks"], 2)
        self.assertEqual(stats["unique"], 1)
        self.assertEqual(stats["linked"], 1)
        record = inventory[0]
        self.assertEqual(record["source_count"], 2)
        self.assertEqual(record["uid"], "mm:52D148EE619054D2")
        self.assertEqual(record["place_id"], "ChIJabc")
        self.assertTrue(record["maps_url"].endswith("ChIJabc"))
        self.assertEqual(
            record["archdiocese"],
            "Greek Orthodox Archdiocese of Thyateira and Great Britain",
        )
        self.assertEqual(record["first_seen"], "2026-11-30")

    def test_uid_survives_viewer_payload_loss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "archdioceses.yml"
            path.write_text(LEGEND, encoding="utf-8")
            legend = load_legend(path)
        first, _ = build_inventory(
            KML.encode("utf-8"), VIEWER, legend=legend, today="2026-11-30"
        )
        second, _ = build_inventory(
            KML.encode("utf-8"),
            "",
            legend=legend,
            previous=first,
            today="2026-12-07",
        )
        self.assertEqual(second[0]["uid"], first[0]["uid"])
        self.assertIsNone(second[0]["place_id"])
        self.assertEqual(second[0]["first_seen"], "2026-11-30")
        self.assertEqual(second[0]["last_seen"], "2026-12-07")


if __name__ == "__main__":
    unittest.main()
