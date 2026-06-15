# Operations

## Required environment

- `TELEGRAM_BOT_TOKEN`
- `TOPLIVO_GEOJSON_PATH`
- Optional: `TOPLIVO_DATABASE_URL`
- Optional: `TELEGRAM_CHAT_ID` for legacy debug/broadcast usage

## Core runtime

- one shared fetch of the station catalog per cycle, every 5 minutes by default
- subscriber-specific filtering by city and selected fuel grades
- Telegram bot polling through `getUpdates`
- SQLite by default, replaceable later through `TOPLIVO_DATABASE_URL`

## First browser warm-up

The site is protected by a Krimtekh DDOS/browser-check page. On the first run, or when the protection resets, the service waits for the challenge to finish inside Playwright and only then issues the POST request.

If the challenge flow changes, look for logs from:

- `browser._ensure_site_ready`
- `browser.fetch_post_html`
- `client.HttpFallbackClient.fetch_post_html`

## City mapping

The service fetches the full point set and filters locally.

If the site returns map feature objects, station names are taken from `properties.hintContent`, and fuel availability is inferred from `properties.iconContent`.

If `TOPLIVO_GEOJSON_PATH` is set, the monitor resolves station cities from GeoJSON polygons using the point coordinates returned by the map response. The site returns station coordinates in `latitude, longitude` order, while the GeoJSON file must follow the standard `[longitude, latitude]` order.

The GeoJSON file must contain:

- `FeatureCollection`
- `Polygon` or `MultiPolygon` features
- a city name property such as `name`, `city`, or another field listed in `TOPLIVO_GEOJSON_CITY_PROPERTIES`

Use `city-summary` to validate city matching quickly:

```bash
PYTHONPATH=src python3 -m toplivo_monitor.main city-summary
```

## Subscriber flow

Each user configures their own subscription in Telegram:

1. `/subscribe`
2. city selection through inline buttons, with text input kept as a fallback
3. inline multiselect for fuel grades
4. the subscription is saved immediately with the standard interval

The default shared subscription interval is 5 minutes unless you override `TOPLIVO_DEFAULT_SUBSCRIPTION_INTERVAL_SECONDS` in the environment.

Available management commands:

- `/subscribe`
- `/settings`
- `/unsubscribe`

## Running continuously

Recommended approaches:

- `systemd --user`
- `launchd`
- `supervisord`
- a long-running tmux/screen session

## Troubleshooting

- If every request returns the barrier page, delete the persistent profile directory and let the browser warm up again.
- If city selection fails, check the GeoJSON feature names and the configured `TOPLIVO_GEOJSON_CITY_PROPERTIES`.
- If Telegram delivery fails, use `TOPLIVO_DRY_RUN=true` to validate parsing and subscription logic without making real Bot API calls.
- If you later outgrow SQLite, keep the same bot logic and switch the repository backend behind `TOPLIVO_DATABASE_URL`.
