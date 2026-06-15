# Implementation Plan: Monitor nalichiya topliva na toplivo.rk.gov.ru s dostavkoy v Telegram

Branch: master (no new branch created; `.git` is read-only in this workspace)
Created: 2026-06-14

## Settings
- Testing: yes
- Logging: verbose
- Docs: yes

## Scope
Build a standalone Python 3.12 service that checks fuel availability on `https://toplivo.rk.gov.ru/` for `ai92`, `ai92p`, `ai95`, and `ai95p` with `payment[]=money`, resolves stations to cities via GeoJSON boundaries, and powers a Telegram bot where multiple users can subscribe to a city, choose fuel grades via multiselect, and receive periodic updates.

## Constraints
- Runtime: Python 3.12
- Secrets: Telegram bot token and chat ID must come from `.env`
- Filtering scope: prefer an explicit whitelist of station names from `hintContent`; fall back to Евпатория heuristics if no station list is configured
- Anti-bot: use a Playwright persistent browser session as the primary access path
- Fallback: keep an HTTP client fallback path behind an interface so we can reuse cookies or switch to direct POST if the site relaxes protection
- Schedule: default polling interval is 15 minutes
- Bot UX: users should configure subscriptions inside Telegram without editing `.env`
- Geography: use GeoJSON city polygons to validate user-entered cities and map stations to those cities

## Technical Findings
- Plain HTTP requests currently return the Krimtekh DDOS barrier page instead of station data.
- The barrier page loads `/cdn/krtech/barrier/scripts/short.js`, waits 5 seconds, requests `/cdn/krtech/barrier/img/res.png`, then reloads the page.
- Replaying the barrier image request with `curl` and cookie jar was not enough to pass the protection, so direct HTTP polling is not reliable as the primary strategy.
- The monitor should therefore treat browser automation as the default path and log barrier re-checks explicitly.

## Commit Plan
- **Commit 1** (after tasks 1-3): `feat: bootstrap toplivo monitor foundation`
- **Commit 2** (after tasks 4-6): `feat: fetch and parse fuel availability`
- **Commit 3** (after tasks 7-8): `feat: deliver telegram updates on a schedule`

## Tasks

### Phase 1: Foundation
- [x] Task 1: Scaffold the Python service and local developer workflow.
  Deliverable: create `pyproject.toml`, `.python-version` or equivalent runtime hint, `.gitignore`, `.env.example`, package root under `src/toplivo_monitor/`, and a small CLI entrypoint.
  Files: `pyproject.toml`, `.gitignore`, `.env.example`, `src/toplivo_monitor/__init__.py`, `src/toplivo_monitor/main.py`.
  Logging requirements: initialize verbose structured logging from the first runnable command; log startup configuration summary at `INFO` with secrets redacted, dependency versions at `DEBUG`, and invalid environment or bootstrap errors at `ERROR`.

- [x] Task 2: Implement configuration loading, validation, and logging bootstrap.
  Deliverable: central settings object for site URL, category list, payment list, polling interval, Telegram credentials, timeout/retry values, and profile/state directories; reusable logging formatter and logger factory.
  Files: `src/toplivo_monitor/config.py`, `src/toplivo_monitor/logging.py`, `tests/test_config.py`.
  Logging requirements: log every config source that is loaded at `DEBUG`, effective non-secret settings at `INFO`, fallback/defaulted values at `WARN`, and schema/validation failures at `ERROR`.

### Phase 2: Site Access
- [x] Task 3: Build the Playwright session manager that can survive the browser check.
  Deliverable: persistent browser context management, barrier detection, wait-and-retry flow for the Krimtekh check, storage/cookie reuse across runs, and clean shutdown hooks.
  Files: `src/toplivo_monitor/browser.py`, `src/toplivo_monitor/session_state.py`, `tests/fixtures/barrier_page.html`.
  Logging requirements: log browser launch parameters and profile path at `DEBUG`, barrier detection and pass/fail outcome at `INFO`, repeated challenge loops or slow page transitions at `WARN`, and browser launch/navigation failures at `ERROR`.

- [x] Task 4: Implement the fuel fetcher that submits the required POST payload and captures the resulting HTML.
  Deliverable: request orchestration that submits `category[]=ai92`, `category[]=ai92p`, `category[]=ai95`, `category[]=ai95p`, and `payment[]=money` to the root URL after the barrier is cleared; include an interface for optional HTTP fallback using exported cookies/session headers.
  Files: `src/toplivo_monitor/client.py`, `src/toplivo_monitor/payloads.py`, `tests/test_client_payload.py`.
  Logging requirements: log outgoing logical request intent and selected filters at `INFO`, low-level navigation/form-submit steps and response metadata at `DEBUG`, fallback activation or repeated empty responses at `WARN`, and hard fetch failures at `ERROR`.

### Phase 3: Parsing And State
- [x] Task 5: Model and parse fuel availability results into stable domain objects.
  Deliverable: parser that converts the returned page into normalized station records with station identity, address or label, available fuel grades, and timestamped snapshot metadata; include fixtures from real HTML samples.
  Files: `src/toplivo_monitor/models.py`, `src/toplivo_monitor/parser.py`, `tests/fixtures/results_page.html`, `tests/test_parser.py`.
  Logging requirements: log parser entry with snapshot metadata at `DEBUG`, parsed station/fuel counts at `INFO`, unexpected markup drift or missing critical fields at `WARN`, and parse aborts with snippet/context pointers at `ERROR`.

- [x] Task 6: Persist previous snapshots and compute meaningful diffs.
  Deliverable: local state store and comparison logic that can decide when fuel status changed enough to notify, avoid duplicate alerts every 15 minutes, and preserve last successful run metadata.
  Files: `src/toplivo_monitor/state.py`, `src/toplivo_monitor/diff.py`, `tests/test_diff.py`.
  Logging requirements: log state file path and load/save operations at `DEBUG`, number of changed stations/fuel grades at `INFO`, corrupted or missing state recovery at `WARN`, and unrecoverable persistence errors at `ERROR`.

### Phase 4: Delivery And Operations
- [x] Task 7: Implement Telegram delivery with concise human-readable messages.
  Deliverable: Telegram sender plus formatter that can send initial snapshot summaries, change-only alerts, and failure or recovery notifications to the configured chat.
  Files: `src/toplivo_monitor/notifier.py`, `src/toplivo_monitor/message_builder.py`, `tests/test_notifier_format.py`.
  Logging requirements: log message type, station count, and Telegram API round-trip timing at `INFO`, payload previews with secrets redacted at `DEBUG`, transient send failures and retry decisions at `WARN`, and permanent Telegram API or auth errors at `ERROR`.

- [x] Task 8: Add the scheduler, one-shot command mode, tests, and operator documentation.
  Deliverable: a polling loop or scheduler that runs every 15 minutes, a one-shot `check-now` mode for debugging, end-to-end orchestration tests around fixtures/mocks, and docs covering setup, `.env`, first anti-bot warm-up, and running the service continuously.
  Files: `src/toplivo_monitor/scheduler.py`, `src/toplivo_monitor/main.py`, `tests/test_scheduler.py`, `README.md`, `docs/operations.md`.
  Logging requirements: log each tick start/end and run duration at `INFO`, per-step orchestration timings at `DEBUG`, skipped runs or partial degradation at `WARN`, and uncaught top-level loop exceptions at `ERROR`.

### Phase 5: Multi-Subscriber Telegram Bot
- [x] Task 9: Add GeoJSON-based city directory and persistent subscriber storage.
  Deliverable: runtime support for GeoJSON city boundaries, a city directory for validation/suggestions, and a SQLite-backed store for subscribers, per-chat dialog state, delivery state, and Telegram update offsets.
  Files: `src/toplivo_monitor/config.py`, `src/toplivo_monitor/city_resolver.py`, `src/toplivo_monitor/subscriber_store.py`, tests covering config and storage.
  Logging requirements: log GeoJSON path usage and loaded city counts at `INFO`, SQLite schema/bootstrap and state reads/writes at `DEBUG`, invalid city lookups or malformed stored state at `WARN`, and unrecoverable storage failures at `ERROR`.

- [x] Task 10: Implement Telegram bot interaction flow for self-service subscriptions.
  Deliverable: `getUpdates` polling, `/start`, `/subscribe`, `/unsubscribe`, `/settings`, city validation with suggestions, inline-keyboard fuel multiselect, and interval selection flow.
  Files: `src/toplivo_monitor/telegram_api.py`, `src/toplivo_monitor/bot.py`, tests for command and callback handling.
  Logging requirements: log update batch sizes and handled action types at `INFO`, API payload previews and callback transitions at `DEBUG`, invalid user input or stale callback payloads at `WARN`, and Telegram API failures at `ERROR`.

- [x] Task 11: Rework monitoring to fetch one shared station catalog and deliver per-subscriber updates.
  Deliverable: a shared catalog polling cycle, per-subscriber snapshot filtering by city and selected fuels, diff-based notifications for each subscriber, and optional failure/recovery fan-out to active subscribers.
  Files: `src/toplivo_monitor/scheduler.py`, `src/toplivo_monitor/message_builder.py`, `src/toplivo_monitor/models.py`, plus any helper modules needed.
  Logging requirements: log active subscriber counts, per-cycle catalog station counts, and sent-notification counts at `INFO`, per-subscriber filtering/diff decisions at `DEBUG`, skipped subscribers or invalid settings at `WARN`, and uncaught delivery errors at `ERROR`.

- [x] Task 12: Refresh docs, examples, and verification for subscriber mode.
  Deliverable: updated `.env.example`, README, operations guide, and test coverage showing how to run the bot with GeoJSON and how users subscribe through Telegram.
  Files: `.env.example`, `README.md`, `docs/operations.md`, `tests/*`.
  Logging requirements: keep operator guidance aligned with actual runtime behavior and document the required GeoJSON setup and bot commands.

## Risks And Mitigations
- Anti-bot behavior may change without notice.
  Mitigation: keep the browser-check handling isolated in `browser.py`, store HTML fixtures for regression tests, and emit explicit warnings when the barrier flow deviates.
- The result page markup may drift.
  Mitigation: write parser tests against saved fixtures and fail loudly with actionable logs instead of silently sending wrong fuel data.
- Telegram spam risk if the site flips transiently.
  Mitigation: persist last snapshot, deduplicate unchanged results, and optionally add a cooldown or hysteresis rule during implementation if early runs prove noisy.

## Next Step For Implementation
Start with Task 1 and Task 2 together so the service has configuration, logging, and a runnable shell before touching Playwright or Telegram delivery.
