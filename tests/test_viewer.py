import tempfile
import unittest
from pathlib import Path

from collect.viewer import export_site, render_html


INVENTORY = [
    {
        "name": "St <Test> & Co",
        "archdiocese": "Test Arch",
        "archdiocese_confirmed": True,
        "colour": "E65100",
        "lat": 51.5,
        "lon": -0.1,
        "address": "1 <Street>",
        "phones": ["+44 1234 567890"],
        "emails": ["hello@example.org"],
        "websites": ["https://example.org/?a=1&b=2"],
        "facebook": [],
        "youtube": [],
        "place_id": "abc123",
        "maps_url": "https://www.google.com/maps/place/?q=place_id:abc123",
        "description": "Line 1\nLine 2 <b>",
        "folder": "Folder",
        "source_count": 2,
    }
]

SOURCES = [
    {
        "url": "https://example.org/",
        "kind": "website",
        "status": 200,
        "title": "Home",
        "feeds": [
            {
                "url": "https://example.org/feed",
                "status": 200,
                "items": [{"title": "item"}],
                "events": [],
            }
        ],
        "error": None,
    }
]


class ViewerTests(unittest.TestCase):
    def test_render_escapes_html_and_builds_filters(self) -> None:
        html = render_html(
            INVENTORY,
            SOURCES,
            {"generated_at": "2026-12-06T00:00:00Z"},
        )
        self.assertIn("St &lt;Test&gt; &amp; Co", html)
        self.assertIn('data-arch="Test Arch"', html)
        self.assertIn("1 &lt;Street&gt;", html)
        self.assertIn("https://example.org/?a=1&amp;b=2", html)
        self.assertIn("1</strong> feeds / 1 items / 0 events", html)
        self.assertIn("Schedule (usual)", html)
        self.assertIn("Specific events", html)
        self.assertIn("0</strong> with schedule", html)
        self.assertNotIn("<Test>", html)
        self.assertNotIn("<b>", html)

    def test_export_writes_index_and_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            (data_dir / "current").mkdir(parents=True)
            (data_dir / "changes").mkdir(parents=True)
            (data_dir / "current" / "inventory.csv").write_text("uid\n", encoding="utf-8")
            (data_dir / "changes" / "latest.md").write_text("# Changes\n", encoding="utf-8")

            index = export_site(data_dir, INVENTORY, SOURCES, {"date": "2026-12-06"})
            self.assertTrue(index.exists())
            self.assertTrue((data_dir / "site" / "inventory.csv").exists())
            self.assertTrue((data_dir / "site" / "changes.md").exists())
            text = index.read_text(encoding="utf-8")
            self.assertIn("Download CSV", text)
            self.assertIn("Latest report", text)

    def test_render_shows_extracted_schedule_and_events(self) -> None:
        row = dict(INVENTORY[0])
        row["uid"] = "mm:1"
        row["schedule_text"] = "Sun 10:00 Liturgy"
        row["events_text"] = "2026-12-24 Nativity Vigil"
        html = render_html([row], SOURCES, {"generated_at": "2026-12-06T00:00:00Z"})
        self.assertIn("Sun 10:00 Liturgy", html)
        self.assertIn("2026-12-24 Nativity Vigil", html)
        self.assertIn("1</strong> with schedule", html)
        self.assertIn("1</strong> with specific events", html)


if __name__ == "__main__":
    unittest.main()
