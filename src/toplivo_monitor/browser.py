from __future__ import annotations

import logging
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from .config import RuntimeSettings
from .session_state import SessionState, SessionStateStore


LOGGER = logging.getLogger(__name__)

PayloadPairs = Sequence[Tuple[str, str]]


class BrowserAutomationUnavailable(RuntimeError):
    """Raised when Playwright is not installed or cannot be started."""


class BarrierCheckError(RuntimeError):
    """Raised when the anti-bot barrier could not be passed."""


class SiteNavigationError(RuntimeError):
    """Raised when the site could not be opened before barrier handling."""


def is_barrier_html(html: str) -> bool:
    lowered = html.lower()
    return "включена ddos защита" in lowered or "/cdn/krtech/barrier/" in lowered


def is_map_ready_html(html: str) -> bool:
    lowered = html.lower()
    return (
        "карта заправок" in lowered
        and 'id="map"' in lowered
        and "window.fueltranslations" in lowered
        and "placemark-overlay" in lowered
    )


def _is_transient_navigation_content_error(error: Exception) -> bool:
    message = str(error).lower()
    return "page.content" in message and "page is navigating" in message


class BrowserSessionManager(AbstractContextManager):
    def __init__(self, settings: RuntimeSettings, state_store: SessionStateStore) -> None:
        self.settings = settings
        self.state_store = state_store
        self._playwright = None
        self._context = None

    def __enter__(self) -> "BrowserSessionManager":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, exc_tb: Any) -> None:
        self.stop()

    def start(self) -> None:
        if self._context is not None:
            LOGGER.debug("[browser.start] Reusing existing browser context")
            return

        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            LOGGER.error(
                "[browser.start] Playwright import failed",
                extra={"error": str(error)},
            )
            raise BrowserAutomationUnavailable(
                "Playwright is required. Install dependencies and run 'playwright install chromium'."
            ) from error

        LOGGER.debug(
            "[browser.start] Launching persistent browser context",
            extra={
                "profile_dir": str(self.settings.browser_profile_dir),
                "base_url": self.settings.base_url,
            },
        )
        self._playwright = sync_playwright().start()
        self._context = self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.settings.browser_profile_dir),
            headless=True,
            locale="ru-RU",
            timezone_id="Europe/Simferopol",
            viewport={"width": 1440, "height": 900},
        )
        LOGGER.info(
            "[browser.start] Browser context ready",
            extra={"profile_dir": str(self.settings.browser_profile_dir)},
        )

    def stop(self) -> None:
        LOGGER.debug("[browser.stop] Closing browser resources")
        if self._context is not None:
            self._context.close()
            self._context = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None
        LOGGER.info("[browser.stop] Browser resources closed")

    def fetch_post_html(self, payload_pairs: PayloadPairs) -> str:
        self.start()
        page = self._context.new_page()

        try:
            self._ensure_site_ready(page)
            LOGGER.debug(
                "[browser.fetch_post_html] Submitting in-browser POST request",
                extra={"payload_pairs": list(payload_pairs)},
            )
            response_payload = page.evaluate(
                """
                async ({ url, payloadPairs }) => {
                  const body = new URLSearchParams();
                  for (const [key, value] of payloadPairs) {
                    body.append(key, value);
                  }

                  const response = await fetch(url, {
                    method: 'POST',
                    credentials: 'include',
                    headers: {
                      'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'
                    },
                    body: body.toString()
                  });

                  return {
                    ok: response.ok,
                    status: response.status,
                    text: await response.text()
                  };
                }
                """,
                {
                    "url": self.settings.base_url,
                    "payloadPairs": [list(item) for item in payload_pairs],
                },
            )
            html = response_payload["text"]
            LOGGER.debug(
                "[browser.fetch_post_html] Browser POST response received",
                extra={
                    "status": response_payload.get("status"),
                    "ok": response_payload.get("ok"),
                    "html_length": len(html),
                },
            )
            if is_barrier_html(html):
                LOGGER.warning(
                    "[browser.fetch_post_html] Barrier returned after POST",
                    extra={"status": response_payload.get("status")},
                )
                raise BarrierCheckError("Barrier page was returned after POST submission")

            self._persist_session_state()
            return html
        finally:
            page.close()

    def export_session_state(self) -> SessionState:
        loaded_state = self.state_store.load()
        if self._context is None:
            return loaded_state

        cookies = self._context.cookies()
        LOGGER.debug(
            "[browser.export_session_state] Exporting session state",
            extra={"cookie_count": len(cookies)},
        )
        return SessionState(
            cookies=cookies,
            user_agent=loaded_state.user_agent,
            last_barrier_passed_at=loaded_state.last_barrier_passed_at,
            last_success_at=loaded_state.last_success_at,
        )

    def _ensure_site_ready(self, page: Any) -> None:
        LOGGER.debug(
            "[browser._ensure_site_ready] Checking barrier status",
            extra={"max_attempts": self.settings.max_barrier_attempts},
        )
        last_navigation_error: Optional[Exception] = None
        for attempt in range(1, self.settings.max_barrier_attempts + 1):
            LOGGER.debug(
                "[browser._ensure_site_ready] Navigating to base URL",
                extra={"attempt": attempt, "base_url": self.settings.base_url},
            )
            try:
                page.goto(
                    self.settings.base_url,
                    wait_until="domcontentloaded",
                    timeout=self.settings.navigation_timeout_seconds * 1000,
                )
            except Exception as error:
                last_navigation_error = error
                LOGGER.warning(
                    "[browser._ensure_site_ready] Initial navigation attempt failed",
                    extra={
                        "attempt": attempt,
                        "base_url": self.settings.base_url,
                        "timeout_seconds": self.settings.navigation_timeout_seconds,
                        "error": str(error),
                    },
                )
                page.wait_for_timeout(2000)
                continue
            page.wait_for_timeout(1000)
            html = self._read_page_content(page, attempt=attempt, phase="initial-load")
            if html is None:
                last_navigation_error = SiteNavigationError(
                    "Page kept navigating during barrier check after initial load"
                )
                continue
            if not is_barrier_html(html) and self._wait_for_map_ready(page, attempt=attempt, phase="initial-load"):
                LOGGER.info(
                    "[browser._ensure_site_ready] Barrier already clear and map is ready",
                    extra={"attempt": attempt},
                )
                self._persist_session_state()
                return

            LOGGER.info(
                "[browser._ensure_site_ready] Barrier detected; waiting for JS challenge",
                extra={
                    "attempt": attempt,
                    "wait_seconds": self.settings.barrier_wait_seconds,
                },
            )
            page.wait_for_timeout(self.settings.barrier_wait_seconds * 1000)
            page.wait_for_timeout(1000)
            html = self._read_page_content(page, attempt=attempt, phase="post-barrier")
            if html is None:
                last_navigation_error = SiteNavigationError(
                    "Page kept navigating during barrier check after barrier wait"
                )
                continue
            if not is_barrier_html(html) and self._wait_for_map_ready(page, attempt=attempt, phase="post-barrier"):
                LOGGER.info(
                    "[browser._ensure_site_ready] Barrier passed and map is ready after waiting",
                    extra={"attempt": attempt},
                )
                self._persist_session_state()
                return

            LOGGER.warning(
                "[browser._ensure_site_ready] Barrier still active after wait",
                extra={"attempt": attempt},
            )

        LOGGER.error(
            "[browser._ensure_site_ready] Barrier check failed",
            extra={
                "attempts": self.settings.max_barrier_attempts,
                "last_navigation_error": str(last_navigation_error) if last_navigation_error else None,
            },
        )
        if last_navigation_error is not None:
            raise SiteNavigationError(
                "Failed to open {0} after {1} attempts: {2}".format(
                    self.settings.base_url,
                    self.settings.max_barrier_attempts,
                    str(last_navigation_error),
                )
            ) from last_navigation_error
        raise BarrierCheckError("Failed to pass site barrier after repeated attempts")

    def _wait_for_map_ready(self, page: Any, attempt: int, phase: str) -> bool:
        LOGGER.debug(
            "[browser._wait_for_map_ready] Waiting for map-ready state",
            extra={"attempt": attempt, "phase": phase},
        )
        try:
            page.wait_for_load_state("networkidle", timeout=self.settings.request_timeout_seconds * 1000)
        except Exception as error:
            LOGGER.warning(
                "[browser._wait_for_map_ready] networkidle wait did not complete cleanly",
                extra={"attempt": attempt, "phase": phase, "error": str(error)},
            )

        try:
            page.wait_for_function(
                """
                () => {
                  const titleReady = document.title && document.title.includes('Карта заправок');
                  const mapElement = document.querySelector('#map');
                  const translationsReady = typeof window.fuelTranslations === 'object';
                  const placemarkReady = !!document.querySelector('ymaps[class*="placemark-overlay"], .ymaps-2-1-79-placemark-overlay');
                  return titleReady && mapElement && translationsReady && placemarkReady;
                }
                """,
                timeout=self.settings.request_timeout_seconds * 1000,
            )
        except Exception as error:
            html = self._read_page_content(page, attempt=attempt, phase="{0}-predicate-failed".format(phase))
            LOGGER.warning(
                "[browser._wait_for_map_ready] Map-ready predicate failed",
                extra={
                    "attempt": attempt,
                    "phase": phase,
                    "error": str(error),
                    "map_ready_html": is_map_ready_html(html) if html is not None else None,
                },
            )
            return False

        html = self._read_page_content(page, attempt=attempt, phase="{0}-ready".format(phase))
        if html is None:
            LOGGER.warning(
                "[browser._wait_for_map_ready] Map-ready predicate passed but page content remained unstable",
                extra={"attempt": attempt, "phase": phase},
            )
            return False
        LOGGER.info(
            "[browser._wait_for_map_ready] Map-ready state confirmed",
            extra={
                "attempt": attempt,
                "phase": phase,
                "map_ready_html": is_map_ready_html(html),
            },
        )
        return True

    def _read_page_content(self, page: Any, attempt: int, phase: str) -> Optional[str]:
        for content_attempt in range(1, 4):
            try:
                return page.content()
            except Exception as error:
                if not _is_transient_navigation_content_error(error):
                    raise
                LOGGER.warning(
                    "[browser._read_page_content] Page content requested during navigation; retrying",
                    extra={
                        "attempt": attempt,
                        "phase": phase,
                        "content_attempt": content_attempt,
                        "error": str(error),
                    },
                )
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=3000)
                except Exception as wait_error:
                    LOGGER.debug(
                        "[browser._read_page_content] domcontentloaded wait did not settle content read",
                        extra={
                            "attempt": attempt,
                            "phase": phase,
                            "content_attempt": content_attempt,
                            "error": str(wait_error),
                        },
                    )
                page.wait_for_timeout(500)
        LOGGER.warning(
            "[browser._read_page_content] Page content stayed unavailable after navigation retries",
            extra={"attempt": attempt, "phase": phase},
        )
        return None

    def _persist_session_state(self) -> None:
        if self._context is None:
            return

        cookies = self._context.cookies()
        LOGGER.debug(
            "[browser._persist_session_state] Persisting browser cookies",
            extra={"cookie_count": len(cookies)},
        )
        self.state_store.save(
            SessionState(
                cookies=cookies,
                last_barrier_passed_at=datetime.now(timezone.utc).isoformat(),
                last_success_at=datetime.now(timezone.utc).isoformat(),
            )
        )
