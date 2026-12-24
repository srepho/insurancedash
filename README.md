# Australian Economy, Insurance & AI-Jobs Dashboard

A static dashboard tracking Australian macro indicators, general insurance industry conditions, and AI exposure alongside labour-market trends, built entirely from public data.

It is **descriptive, not causal**: it shows what is happening and does not estimate how much of any change AI caused.

- **Pipeline:** Python 3.12 + `uv`. Each source is an isolated module in `ingest/`. Outputs are validated against `registry/series.yaml` and stored as Parquet in `data/parquet/`, the authoritative store.
- **Site:** [Observable Framework](https://observablehq.com/framework/) in `site/`, deployed to GitHub Pages by `.github/workflows/update.yml` (daily).
- **Sources (so far):** RBA F1, APRA Quarterly General Insurance Performance Statistics (AASB 17 basis), JSA Internet Vacancy Index, JSA Gen AI Capacity Study exposure scores.

## Quick start

```bash
uv sync
uv run python -m ingest.run           # fetch, validate, promote; writes data/parquet + data/status.json
uv run pytest                         # tests (offline, fixture-based)
cd site && npm ci && npm run dev      # local preview
cd site && npm run build              # static build in site/dist (+ dist/fingerprint.txt)
```

Ad-hoc querying: `duckdb -c "select * from 'data/parquet/observations/*.parquet' limit 10"`. No `.duckdb` file is committed.

## Recover a JSA source when discovery fails

Use a disposable checkout. From the [IVI downloads page](https://www.jobsandskills.gov.au/data/internet-vacancy-index)
copy the published **ANZSCO4 occupations, states and territories** workbook URL. Do not guess it from a past
month or substitute the seasonally adjusted national series. For the November 2026 release:

```bash
ivi_url='https://www.jobsandskills.gov.au/sites/default/files/2026-12/internet_vacancies_anzsco4_occupations_states_and_territories_-_november_2026.xlsx'
uv run python -m ingest.run --only jsa_ivi \
  --jsa-workbook-url "$ivi_url" --jsa-expected-period 2026-11
```

If the direct URL also fails in the runner, obtain the exact XLSX from the official publisher in a browser
where access works, and repeat the command with `--jsa-workbook-file /path/to/download.xlsx`. The URL remains
required as the source reference; a local import records it as operator-supplied, not independently verified.
For the study workbook, use `--only jsa_exposure` and the dated official data-pack URL, with an expected
date such as `2025-09-03`. That date comes from the study workbook's filename, not the current IVI month.

The override applies only to that invocation. It skips landing-page discovery, not workbook or pipeline checks.
IVI requires the expected final month and some observed data in that month; any missing or suppressed series
remain missing or suppressed. The source's displayed freshness still uses the least recent registered series.
The pipeline keeps last-good tables on rejected input; the override exits nonzero on fetch or validation failure
and records the failure in local status. An accepted input is archived with a sidecar recording the source URL,
workbook SHA-256, expected period, input mode and UTC ingestion time. These files are local, under `data/raw/`.

Before publishing separately, inspect `data/status.json` and the September–November IVI rows in the current and
history Parquet files for expected values, revisions and coverage, then run the normal build checks. If neither
workbook acquisition method works, stop and keep the last validated data. The scheduled workflow is unchanged;
the override is a one-off recovery path, not evidence that Actions can now reach JSA.

## How it stays honest

- Missing and suppressed values are stored as empty, never 0.
- Every series has a registry entry giving its units, frequency, adjustment, basis and breaks. Every chart shows its source, units, reference period and freshness.
- APRA's July 2023 reporting break is enforced. Current-basis series reject any pre-break period.
- Revisions to any past value are detected, and superseded rows are kept in `data/parquet/observations_history/`.
- A failed or malformed download keeps the last validated data and changes the source's status. An invalid required source blocks publication.

See `PLAN.md` for the design and `FINDINGS.md` for the source feasibility notes.

## Licences

Code: MIT (see `LICENSE`). Data remains under its publishers' licences: RBA (CC BY 4.0), APRA (CC BY 3.0 AU), JSA (CC BY 4.0). No endorsement is implied.
