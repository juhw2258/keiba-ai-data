# NAR Stage 2 immutable race requests

Every race is submitted as a **new JSON file** in this directory. Never edit or reuse a shared request file.

## Required shape

```json
{
  "request_id": "20261230-oi-2r",
  "expected": {
    "track": "大井",
    "race_date": "2026-12-30",
    "race_no": 2,
    "runner_count": 14
  },
  "rakuten_url": "https://keiba.rakuten.co.jp/race_card/list/RACEID/202612302000000002"
}
```

Use exactly one of `rakuten_url` or `race_card_text`. For text input, keep the complete card text in the JSON string. The expected track, date and race number are mandatory; runner_count is recommended when known.

## Isolation and safety

- Add one uniquely named `.json` file per race, e.g. `20261230_oi_2r.json`. Never overwrite an existing request.
- The workflow only starts when a new request JSON is added. Normal code or documentation pushes cannot execute a race.
- The workflow selects only the request file newly added by that exact commit. It never reads legacy files such as `oi_stage2/request_url.txt` or `nar_stage2/request_card.json`.
- The request URL's date, track code and race number are checked before fetching.
- After execution, output track/date/race number, horse-number uniqueness and expected runner count are checked. A mismatch blocks artifact upload.
- Each request gets an independent workflow run and artifact; one race cannot cancel or overwrite another.
