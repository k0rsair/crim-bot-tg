from __future__ import annotations

import unittest
from types import SimpleNamespace

from toplivo_monitor.browser import BrowserSessionManager


class _DummyStateStore:
    def load(self):
        raise AssertionError("state store should not be used in this test")


class _FakePage:
    def __init__(self) -> None:
        self.content_calls = 0
        self.wait_for_load_state_calls = []
        self.wait_for_timeout_calls = []

    def goto(self, url: str, wait_until: str, timeout: int) -> None:
        self.goto_args = {"url": url, "wait_until": wait_until, "timeout": timeout}

    def wait_for_timeout(self, timeout_ms: int) -> None:
        self.wait_for_timeout_calls.append(timeout_ms)

    def content(self) -> str:
        self.content_calls += 1
        if self.content_calls == 1:
            raise Exception(
                "Page.content: Unable to retrieve content because the page is navigating and changing the content."
            )
        return """
        <html>
          <head><title>Карта заправок</title></head>
          <body>
            <div id="map"></div>
            <script>window.fuelTranslations = {};</script>
            <div class="ymaps-2-1-79-placemark-overlay"></div>
          </body>
        </html>
        """

    def wait_for_load_state(self, state: str, timeout: int) -> None:
        self.wait_for_load_state_calls.append((state, timeout))

    def wait_for_function(self, script: str, timeout: int) -> None:
        self.wait_for_function_args = {"script": script, "timeout": timeout}


class BrowserSessionManagerTests(unittest.TestCase):
    def test_ensure_site_ready_retries_transient_page_content_navigation_error(self) -> None:
        settings = SimpleNamespace(
            base_url="https://toplivo.rk.gov.ru/",
            navigation_timeout_seconds=90,
            barrier_wait_seconds=6,
            max_barrier_attempts=3,
            request_timeout_seconds=45,
        )
        manager = BrowserSessionManager(settings=settings, state_store=_DummyStateStore())
        manager._persist_session_state = lambda: None
        page = _FakePage()

        manager._ensure_site_ready(page)

        self.assertGreaterEqual(page.content_calls, 2)
        self.assertIn(("domcontentloaded", 3000), page.wait_for_load_state_calls)
        self.assertIn(("networkidle", 45000), page.wait_for_load_state_calls)


if __name__ == "__main__":
    unittest.main()
