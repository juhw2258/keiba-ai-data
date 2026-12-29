# Central-racing Stage 2 immutable requests

Create one new JSON file per race in this directory. Do not update or reuse a shared request file.

```json
{
  "request_id": "20261230-nakayama-8r",
  "date": "2026-12-30",
  "venue": "中山",
  "race_number": 8
}
```

The workflow is triggered only by a newly added `.json` file in this directory. It selects the one request added by that exact commit. A modified or old request file is never read. The request_id is mandatory for push-triggered requests. Workflow dispatch remains available for direct date/venue/R entry.

The workflow validates the target race, every runner, each runner's available latest four official JRA history rows, and top-five follow-up evidence before publishing the race-specific artifact.
