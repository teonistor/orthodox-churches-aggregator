# Orthodox church directory collector

Collects the public [Google My Maps](https://www.google.com/maps/d/u/0/viewer?mid=1lV7r8sqQkIOjiSQ0IJCPhu1v9pvC8vk)
directory of Orthodox churches, attaches the Google Maps entity behind each
pin where one exists, monitors the parishes' own websites and feeds, and
writes a weekly change report.

It needs **no API key, no login and no third-party packages**. Python 3.11+ is
required.

## Quick start

```bash
cd Directory
python3 -m collect run
```

That command:

1. downloads the public KML export and the public viewer page;
2. parses 255 placemarks into a deduplicated inventory of ~252 places;
3. joins 236 of them to Google Maps place IDs;
4. fetches the parish websites and feeds found in the map descriptions and on
   those sites;
5. writes a snapshot and `data/changes/<date>.md`.

Useful variants:

```bash
python3 -m collect inventory          # map only, no website fetching
python3 -m collect enrich             # refresh sites/feeds using the last inventory
python3 -m collect report             # rebuild the change report
python3 -m collect export             # write the static HTML viewer
python3 -m collect legend             # show colour coverage and missing names
python3 -m collect status             # counts and last run time
python3 -m collect run --limit 3      # debug: check only three sources
```

Or use the wrapper: `./run.sh`.

## Browser view

`run`, `inventory`, `enrich` and `report` refresh a static HTML view
automatically. To rebuild it on demand and serve it locally:

```bash
python3 -m collect export
python3 -m http.server 8000 --directory data/site
```

Open <http://localhost:8000/>. The page has a text search, an archdiocese
filter, a Google-Maps-linked filter, expandable descriptions, links to
first-party sites/feeds and a source-status table. It also links to
`inventory.csv` and the latest Markdown report. It is plain HTML/CSS plus a
few lines of vanilla JavaScript; no external assets or build step.

If `data/current/extracted.jsonl` exists, the exporter merges it by `uid` and
adds two columns: **Schedule (usual)** and **Specific events** (from
`schedule_text` / `events_text`). Rows with no extraction simply show `—`.

## Fill in the archdioceses

Edit `archdioceses.yml`. Each colour maps to one official name:

```yaml
E65100:
  name: Greek Orthodox Archdiocese of Thyateira and Great Britain
FFD600:
  name: Romanian Orthodox Metropolis of ...
```

Until a name is filled in, the collector labels that colour
`Unassigned (FFD600)` so nothing is silently misattributed. `python3 -m collect
legend` prints the current coverage.

The `-nodesc` suffix on a KML style only controls the popup; it is not a
separate jurisdiction. The 57 style IDs collapse to 12 colours.

The pin counts in the file are raw placemark counts. Three colours have one
fewer unique pin after exact duplicate placemarks are merged; `python3 -m
collect legend` shows the deduplicated counts.

## What is collected

| Source | What it gives | Credentials |
|---|---|---|
| My Maps KML export | names, descriptions, coordinates, colours | none |
| My Maps viewer page | stable feature IDs and Google Maps place IDs | none |
| Map descriptions | addresses, priests, phones, emails, website/Facebook URLs | none |
| Parish websites | service schedules, news, event pages, RSS/Atom, ICS | none |
| YouTube channel RSS | optional; add a `channel_id` feed URL to `config/sources.toml` | none |
| Public Facebook pages | not fetched directly; Facebook has had no page RSS since 2015 | see below |

Each inventory row carries `first_seen` and `last_seen`, so additions and
removals survive across runs.

## Data layout

```
data/
  snapshots/<date>/inventory.jsonl     immutable full snapshot
  snapshots/<date>/sources.jsonl       immutable source snapshot
  snapshots/<date>/meta.json           counts and run metadata
  snapshots/<date>/raw/                KML and viewer HTML, gzipped
  current/inventory.jsonl              latest inventory
  current/inventory.csv                spreadsheet-friendly view
  current/sources.jsonl                latest source state
  current/meta.json
  changes/<date>.md                    weekly human-readable report
  changes/latest.md
  site/index.html                      generated browser view (local only)
  site/inventory.csv                   copy for download
  site/changes.md                      copy of the latest report
  text/<sha>/<sha>.txt.gz              content-addressed page text (local only)
  state/http.json                      ETag/Last-Modified cache (local only)
```

`data/snapshots/*/raw/`, `data/text/`, `data/state/`, `data/places_api/` and
`data/site/` are gitignored:
they are large or contain third-party page text. The snapshots, inventory and
change reports are the durable archive, and `git diff` over `data/current/`
gives a field-level history.

## How updates are detected

- **Map edits:** each run downloads a fresh KML and compares the inventory by
  stable `uid` (`mm:<feature-id>` when joined, a hash otherwise).
- **Website edits:** the extracted text of the homepage and up to two
  update-ish pages (news, events, services, schedule, …) is hashed. A changed
  hash produces a unified diff in the report.
- **Feeds:** RSS/Atom items are deduplicated by GUID/link; ICS events by UID.
  New items appear under "New feed items" and "New calendar events".
- **Conditional requests:** ETag/Last-Modified are reused, so unchanged pages
  return `304` and cost little bandwidth.
- **Politeness:** one request per second per host, an honest user agent, and
  `robots.txt` is respected.

Feeds are the most reliable long-term signal. A parish that publishes an ICS
calendar or an RSS feed will be tracked far more cleanly than one whose site is
only a static page.

## Scheduling

Weekly is enough for parish schedules. Add a cron entry:

```cron
17 6 * * 1 cd /path/to/Directory && ./run.sh >> data/cron.log 2>&1
```

Or a systemd timer:

```ini
# ~/.config/systemd/user/ofsjb-directory.service
[Service]
Type=oneshot
WorkingDirectory=%h/path/to/Directory
ExecStart=/usr/bin/python3 -m collect run
```

```ini
# ~/.config/systemd/user/ofsjb-directory.timer
[Unit]
Description=Weekly Orthodox directory check

[Timer]
OnCalendar=Mon 06:17
Persistent=true

[Install]
WantedBy=timers.target
```

Then `systemctl --user enable --now ofsjb-directory.timer`.

If a run fails, it exits non-zero and leaves the previous `current/` snapshot
in place. Raw downloads are written before parsing, so a parser break can be
diagnosed from `data/snapshots/<date>/raw/`.

## Optional Google Places API

Disabled by default. Google's terms allow storing **place IDs** indefinitely
but restrict caching most other place content, so the adapter writes results to
`data/places_api/<date>.jsonl` and does **not** merge them into the archive
unless `persist = true` is explicitly set.

To enable:

```toml
# config/settings.toml
[places_api]
enabled = true
```

```bash
export GOOGLE_MAPS_API_KEY="..."
python3 -m collect run --places-api
```

What it adds: `businessStatus` (including `CLOSED_PERMANENTLY`) and
`movedPlaceId`. That is the one signal the map/KML cannot provide. Website and
phone fields are usually already present in the map description or on the
parish's own site.

At ~252 places a full sweep is within the Places API free monthly allowance,
but billing must be enabled on the Google Cloud project. The adapter is
deliberately small; read `collect/places.py` before enabling it.

## Facebook and other social media

Facebook removed RSS for Pages in 2015. Public pages can still be converted by
third-party services (FetchRSS, RSS.app, Inoreader Pro, etc.) but those are
scrapers with their own reliability and terms. The collector records the
Facebook URL and marks it as skipped rather than pretending it was checked.

For a public page, the practical options are:

1. prefer the parish website's own news/events page or feed;
2. add a converter-generated feed to `config/sources.toml` under `[extra]`;
3. check the page manually for the few parishes that publish nowhere else.

YouTube channels are different: they have a native feed
(`https://www.youtube.com/feeds/videos.xml?channel_id=...`) and can be added to
`config/sources.toml`.

## Adding sources by hand

`config/sources.toml`:

```toml
[extra]
websites = ["https://example.org/parish"]
feeds = ["https://example.org/events.ics"]

[exclude]
urls = ["https://example.org/old-site"]
```

Extra sources are monitored even when they are not attached to a pin.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests use synthetic KML/viewer payloads and never touch the network.

## Fragility and recovery

The KML export is the stable path. The viewer page's embedded payload is
undocumented and may change without notice. If the join suddenly drops, check
`data/snapshots/<date>/raw/viewer.html.gz` and the regexes in
`collect/mymaps.py`; the KML inventory will still be complete. Unlinked places
are listed in every change report so coverage loss is visible rather than
silent.

Google may also change the public export endpoints. If the fetch fails, the
previous snapshot is preserved and the run exits non-zero.

## Legal note

This is a small, low-volume personal/parish project. It uses the public export
endpoints, identifies itself, respects `robots.txt` and rate-limits requests.
The Places API adapter is opt-in and respects Google's caching restrictions by
default. Do not turn the output into a bulk public rehosting of Google Maps
content; link to the place instead. Facts taken from a parish's own website
remain that parish's content — attribute and link back.
