## First

The following link to a custom Google Maps map of religious institutions, color-coded by the archdiocese they belong to (I will come back with the official names of each of those).
https://www.google.com/maps/d/u/0/viewer?mid=1lV7r8sqQkIOjiSQ0IJCPhu1v9pvC8vk
Some are linked to, or land directly above, actual Google Maps entities; which may or may not contain additional information or have links to websites or Facebook pages; which may or may not contain up-to-date information about services and events going on, or more generic "usually it's like this" list.
I want to gather all this information which can be reasonably reached without logging into social media accounts. You could probably do it as a one-off, but what ways are there to automate or semi-automate the process of gathering it to stay on top of updates?

## Next

On closer inspection, it turns out the mapping between marker color and archdiocese isn't so good. I have pulled a vertical slice out of inventory.csv and manually confirmed most associations. I want you to:
1. One-time modify archdioceses.yml so that each color maps to a list of names (we can get rid of the `note` field) and fill this in from archConf.csv
2. Modify the script so that when a previously unseen entry arrives, its archdiocese is set as "(?) A / B / ..." with all the names under that color, or "(?) Unconfirmed" if it's a new color

## 3

What would it take to generate our own Google My Maps map, with the colors corrected and with the entries actually grouped (or placed in layers -- whatever helps _see_ them as grouped)? I am fine with manually importing something into Google My Maps from time to time.

Include links to both maps at the top of the generated export page

## 4

Something I would like to do which I don't expect is scriptable classically would be to crawl linked websites and facebook pages and extract the concepts of usual recurring schedule and specific events. However, can _you_ do it, since you're powered by LLM? What would a good prompt be so that, even if we lose this session and all the context you're aware of now, I could give you that and you could do this specific step in the process with a well confined output? Ultimately I'd like these 2 aspects to end up in columns in the export page, even if rather sparsely populated

Reusable prompt (copy/paste for a fresh session)
Task: Extract parish service schedules and specific events for the Orthodox church directory in this workspace.

Working directory: Directory/ (repo root for this collector)

Inputs (read-only):
- data/current/inventory.jsonl  (one place per line; primary key = uid)
- data/current/sources.jsonl    (fetched pages/feeds per place; may include text_path and feed items/events)
- data/text/<...>.txt.gz        (extracted page text; path given by sources.text_path)
- config/sources.toml           (optional extra/manual sources)

Goal:
For each place, produce two kinds of information:
1) schedule_text: the usual recurring schedule (weekly/monthly pattern), concise.
2) events_text: specific dated/upcoming or clearly dated one-off events, concise.

Output (well-confined):
- Write/append JSONL to data/current/extracted.jsonl
- One JSON object per processed place, with exactly these keys:
  uid, name, status, schedule_text, events_text, schedule, events,
  sources_checked, facebook_status, extracted_at, notes
- status must be one of: found, none_found, no_sources, blocked
- facebook_status must be one of: not_checked, no_facebook, public_unusable, blocked, not_public
- schedule[] items: recurrence, day, time, title, notes, source_url, evidence
- events[] items: date, start_time, end_time, title, notes, source_url, evidence
- Use empty string / empty array when unknown. Do not use null unless necessary.
- extracted_at = today’s date (YYYY-MM-DD).

Rules:
- Do not log into social media. Do not guess missing times/dates.
- Only use information visible in local collected text, public web pages, or public feeds.
- Prefer first-party parish website/calendar/feed over map descriptions.
- Distinguish recurring schedule from specific dated events; if ambiguous, put in notes and do not guess.
- Every schedule/event item must include source_url and a short evidence quote/snippet.
- Keep schedule_text/events_text short enough for a table cell (aim < 200 chars each).
- If a page is inaccessible/blocked, set status/notes accordingly; do not fabricate.
- Process in batches (e.g. 20 places at a time). Skip uids already present in data/current/extracted.jsonl unless I ask to refresh them.
- Start with places that have website/feed sources; report how many were processed, found, none_found, blocked, and no_sources.

When done:
- Print a small summary (counts by status, and any places where Facebook was the only source).
- Do not commit changes.

## 5

Facebook API

