from __future__ import annotations

import logging
from typing import Optional, Sequence, Tuple
from urllib import error, parse, request

from .browser import BarrierCheckError, BrowserSessionManager, is_barrier_html
from .config import RuntimeSettings
from .payloads import build_filter_pairs, encode_filter_pairs
from .session_state import SessionStateStore


LOGGER = logging.getLogger(__name__)
PayloadPair = Tuple[str, str]


class ToplivoClientError(RuntimeError):
    """Raised when site data could not be fetched."""


class HttpFallbackClient:
    def __init__(self, settings: RuntimeSettings, state_store: SessionStateStore) -> None:
        self.settings = settings
        self.state_store = state_store

    def fetch_post_html(self, payload_pairs: Sequence[PayloadPair]) -> str:
        session_state = self.state_store.load()
        encoded_payload = encode_filter_pairs(payload_pairs).encode("utf-8")
        cookie_header = session_state.cookie_header()
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": session_state.user_agent or "toplivo-monitor/0.1 (+python urllib)",
        }
        if cookie_header:
            headers["Cookie"] = cookie_header

        LOGGER.warning(
            "[client.HttpFallbackClient.fetch_post_html] Activating HTTP fallback transport",
            extra={
                "base_url": self.settings.base_url,
                "cookie_count": len(session_state.cookies),
                "payload_pairs": payload_pairs,
            },
        )
        req = request.Request(self.settings.base_url, data=encoded_payload, headers=headers, method="POST")
        try:
            with request.urlopen(req, timeout=self.settings.request_timeout_seconds) as response:
                html = response.read().decode("utf-8", errors="replace")
        except error.URLError as err:
            LOGGER.error(
                "[client.HttpFallbackClient.fetch_post_html] HTTP fallback failed",
                extra={"error": str(err)},
            )
            raise ToplivoClientError("HTTP fallback request failed") from err

        LOGGER.debug(
            "[client.HttpFallbackClient.fetch_post_html] HTTP fallback response received",
            extra={"html_length": len(html)},
        )
        if is_barrier_html(html):
            LOGGER.warning(
                "[client.HttpFallbackClient.fetch_post_html] HTTP fallback still hit barrier",
                extra={"base_url": self.settings.base_url},
            )
            raise ToplivoClientError("HTTP fallback returned barrier page")
        return html


class ToplivoClient:
    def __init__(
        self,
        settings: RuntimeSettings,
        browser_session: BrowserSessionManager,
        fallback_client: Optional[HttpFallbackClient] = None,
    ) -> None:
        self.settings = settings
        self.browser_session = browser_session
        self.fallback_client = fallback_client

    def fetch_filtered_html(self) -> str:
        payload_pairs = self._build_request_payload_pairs()
        return self._fetch_html(payload_pairs, request_kind="filtered")

    def fetch_catalog_html(self) -> str:
        payload_pairs = self._build_catalog_payload_pairs()
        return self._fetch_html(payload_pairs, request_kind="catalog")

    def _fetch_html(self, payload_pairs: Sequence[PayloadPair], request_kind: str) -> str:
        LOGGER.info(
            "[client.ToplivoClient._fetch_html] Starting logical fetch",
            extra={
                "request_kind": request_kind,
                "base_url": self.settings.base_url,
                "target_city": self.settings.target_city,
                "station_hints": list(self.settings.station_hints),
                "geojson_path": str(self.settings.geojson_path) if self.settings.geojson_path else None,
                "categories": list(self.settings.monitored_categories),
                "payment_methods": list(self.settings.payment_methods),
                "remote_payload_pair_count": len(payload_pairs),
            },
        )
        try:
            html = self.browser_session.fetch_post_html(payload_pairs)
        except BarrierCheckError as error:
            LOGGER.warning(
                "[client.ToplivoClient._fetch_html] Browser barrier flow failed",
                extra={"error": str(error), "request_kind": request_kind},
            )
            if self.fallback_client is None:
                raise ToplivoClientError("Browser fetch failed and no fallback is configured") from error
            html = self.fallback_client.fetch_post_html(payload_pairs)

        if not html.strip():
            LOGGER.error(
                "[client.ToplivoClient._fetch_html] Empty HTML response",
                extra={"base_url": self.settings.base_url, "request_kind": request_kind},
            )
            raise ToplivoClientError("Received empty HTML response")

        LOGGER.debug(
            "[client.ToplivoClient._fetch_html] Logical fetch completed",
            extra={"html_length": len(html), "request_kind": request_kind},
        )
        return html

    def _build_request_payload_pairs(self):
        if self.settings.should_use_full_catalog_fetch():
            LOGGER.info(
                "[client.ToplivoClient._build_request_payload_pairs] Full catalog mode is enabled; using empty POST payload and filtering locally",
                extra={
                    "station_hints": list(self.settings.station_hints),
                    "geojson_path": str(self.settings.geojson_path) if self.settings.geojson_path else None,
                },
            )
            return []
        LOGGER.info(
            "[client.ToplivoClient._build_request_payload_pairs] No station whitelist configured; using remote site filters",
            extra={
                "categories": list(self.settings.monitored_categories),
                "payment_methods": list(self.settings.payment_methods),
            },
        )
        return build_filter_pairs(
            categories=self.settings.monitored_categories,
            payment_methods=self.settings.payment_methods,
        )

    def _build_catalog_payload_pairs(self):
        LOGGER.info(
            "[client.ToplivoClient._build_catalog_payload_pairs] Building catalog POST payload with remote payment and category filters",
            extra={
                "categories": list(self.settings.monitored_categories),
                "payment_methods": list(self.settings.payment_methods),
            },
        )
        return build_filter_pairs(
            categories=self.settings.monitored_categories,
            payment_methods=self.settings.payment_methods,
        )
