# toplivo-telegram-monitor

Python service for `https://toplivo.rk.gov.ru/` that fetches the shared fuel catalog once, maps stations to cities via GeoJSON, and runs a Telegram bot where users subscribe to a city and selected fuel grades.

## What it does

- opens the site through a persistent Playwright session to survive the browser-check page
- sends POST requests only after the map is actually loaded
- fetches the full station catalog and filters it locally
- validates user-entered cities against a GeoJSON directory
- lets Telegram users choose fuel grades through an inline multiselect
- sends each subscriber their own periodic report for the chosen city and fuel grades, including every 5 minutes when selected

Default monitored grades: `ai92`, `ai92p`, `ai95`, `ai95p`, `ai100`.

## Architecture

- Site access: Playwright session first, HTTP fallback second
- Geography: `TOPLIVO_GEOJSON_PATH` with `Polygon` or `MultiPolygon` city boundaries
- Bot: Telegram `getUpdates` polling, `/subscribe`, `/settings`, `/unsubscribe`
- Storage: SQLite by default, behind `TOPLIVO_DATABASE_URL` so MySQL can be added later with the same repository interface

## Quick start

1. Create the environment and install dependencies:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium
```

2. Create `.env` from `.env.example`.

3. Put a city GeoJSON file into the project, for example:

```env
TOPLIVO_GEOJSON_PATH=data/crimea-cities.geojson
TOPLIVO_GEOJSON_CITY_PROPERTIES=name,NAME,city,CITY,title,Title
```

The file must be a GeoJSON `FeatureCollection`. Each city feature should have a name property listed in `TOPLIVO_GEOJSON_CITY_PROPERTIES`, and GeoJSON coordinates must use `[longitude, latitude]`.

4. Check effective config:

```bash
PYTHONPATH=src python3 -m toplivo_monitor.main show-config
```

5. Validate city matching against the live catalog:

```bash
PYTHONPATH=src python3 -m toplivo_monitor.main city-summary
```

6. Start the bot and monitor loop:

```bash
PYTHONPATH=src python3 -m toplivo_monitor.main run
```

7. In Telegram:

- send `/subscribe`
- choose the city with a button or send its name as text
- choose one or more fuel grades
- the bot uses the standard delivery interval automatically

The first report is sent on the nearest monitor cycle.

By default the monitor loop now polls the source every 5 minutes, and all subscribers use the same standard interval of 5 minutes. You can override that shared interval through `TOPLIVO_POLL_INTERVAL_SECONDS` and `TOPLIVO_DEFAULT_SUBSCRIPTION_INTERVAL_SECONDS`.

## Database notes

- Default storage is SQLite and is enough for a typical single-process bot with low write contention.
- The code already uses a repository boundary plus `TOPLIVO_DATABASE_URL`, so moving to MySQL later is a backend task, not a bot-logic rewrite.
- Current built-in backend: `sqlite:///...`
- Planned swap-in backend later: `mysql://user:pass@host:3306/dbname`

## Useful commands

```bash
PYTHONPATH=src python3 -m toplivo_monitor.main check-now
PYTHONPATH=src python3 -m toplivo_monitor.main city-summary
PYTHONPATH=src python3 -m unittest discover -s tests
```

## Operations

Operational notes are in [docs/operations.md](/Users/k0rsair/Documents/топливо%20Крым/docs/operations.md).
