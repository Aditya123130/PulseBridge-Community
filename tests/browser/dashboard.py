"""Real Chromium interactions against the Community HTTP handler (software only)."""
import json
import os
import re
from pathlib import Path
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pi"))
from app import ThreadingHTTPServer, handler_for
from engine import Analyzer, State
from protocol import encode, parse_response
from playwright.sync_api import sync_playwright, expect


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = State()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(cls.state))
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.start()
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True, **({"channel": "msedge"} if os.name == "nt" else {}))
        except Exception:
            cls.playwright.stop()
            cls.server.shutdown()
            cls.server.server_close()
            cls.thread.join(2)
            raise
        cls.url = "http://127.0.0.1:" + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(2)

    def setUp(self):
        type(self).state = State()
        self.server.RequestHandlerClass = handler_for(self.state)

    def test_keyboard_accessibility_and_version(self):
        page = self.browser.new_page()
        try:
            page.goto(self.url)
            expect(page.locator("#software-version")).to_have_text("8.5.0.dev1")
            expect(page.get_by_role("status")).to_have_text("HARDWARE DISCONNECTED")
            self.assertEqual(page.get_by_role("img").count(), 2)
            for canvas in page.get_by_role("img").all():
                self.assertTrue(canvas.get_attribute("aria-label"))
            page.locator("#present").focus()
            page.keyboard.press("Enter")
            expect(page.locator("body")).to_have_class(re.compile(r"(^|\s)presentation(\s|$)"))
            page.keyboard.press("Enter")
            expect(page.locator("body")).not_to_have_class(re.compile(r"(^|\s)presentation(\s|$)"))
            page.locator("#decision-filter").focus()
            page.keyboard.press("s")
            page.keyboard.press("Enter")
            self.assertIn(page.locator("#decision-filter").input_value(), ("SELL", "STAY"))
            for width in (390, 768, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                self.assertLessEqual(page.locator("body").evaluate("(e) => e.scrollWidth"), width + 20)
        finally:
            page.close()

    def test_concurrent_sessions_stale_and_recovery(self):
        pages = [self.browser.new_page() for _ in range(3)]
        errors = []
        try:
            for page in pages:
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(self.url)
                expect(page.locator("#total")).to_have_text("0")
            item = parse_response(encode("D,3,00000001,1,00000001,1,1,0,25,1,0"))
            item.update(Analyzer().process(item["symbol"], item["movement_pct"]))
            item.update(latency_us=10., analysis_us=1.)
            self.state.add(item, {})
            self.state.stale_seconds = 100
            for page in pages:
                expect(page.locator("#total")).to_have_text("1")
                expect(page.locator("#status")).to_have_text("CONNECTED")
            with self.state.lock:
                self.state.last_mono -= 200
            for page in pages:
                expect(page.locator("#status")).to_have_text("HARDWARE DISCONNECTED")
            pages[0].route("**/api/state", lambda route: route.fulfill(content_type="application/json", body="{invalid"))
            expect(pages[0].locator("#status")).to_contain_text("UNREACHABLE")
            expect(pages[1].locator("#total")).to_have_text("1")
            pages[0].unroute("**/api/state")
            self.state.status("CONNECTED", "recovered")
            with self.state.lock:
                import time
                self.state.last_mono = time.monotonic()
            for page in pages:
                expect(page.locator("#status")).to_have_text("CONNECTED")
            self.assertEqual(errors, [])
        finally:
            for page in pages:
                page.close()

    def test_dashboard_interactions_and_failures(self):
        page = self.browser.new_page(accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.url)
            expect(page.locator("#status")).to_have_text("HARDWARE DISCONNECTED")
            self.assertEqual(page.locator("#total").inner_text(), "0")
            self.assertIn("No fallback", page.locator("#signals").inner_text())
            item = parse_response(encode("D,3,00000001,1,00000001,1,1,0,25,1,0"))
            item.update(Analyzer().process(item["symbol"], item["movement_pct"]))
            item.update(decision="BUY", z=3., stats_valid=True, latency_us=10., analysis_us=1.)
            self.state.add(item, {"RELIANCE": 128})
            self.state.stale_seconds = 100
            expect(page.locator("#total")).to_have_text("1")
            page.locator("#decision-filter").select_option("SELL")
            self.assertIn("No matching", page.locator("#signals").inner_text())
            page.locator("#decision-filter").select_option("BUY")
            self.assertIn("RELIANCE", page.locator("#signals").inner_text())
            page.locator("#present").click()
            self.assertIn("presentation", page.locator("body").get_attribute("class"))
            self.assertEqual(page.locator("#present").inner_text(), "Engineering view")
            page.locator("#present").click()
            with page.expect_download() as download:
                page.locator("a.export").click()
            data = json.loads(Path(download.value.path()).read_text())
            self.assertEqual(data["total"], 1)
            self.assertEqual(data["latency"]["full_run_n"], 1)
            self.state.status("HARDWARE DISCONNECTED", "test unplug")
            expect(page.locator("#status")).to_have_text("HARDWARE DISCONNECTED")
            self.assertIn("HISTORICAL", page.locator("#latest-label").inner_text())
            page.route("**/api/state", lambda route: route.fulfill(status=500))
            expect(page.locator("#status")).to_contain_text("UNREACHABLE")
            page.unroute("**/api/state")
            expect(page.locator("#status")).to_have_text("HARDWARE DISCONNECTED")
            page.route("**/api/state", lambda route: route.fulfill(content_type="application/json", body="{}"))
            expect(page.locator("#status")).to_contain_text("UNREACHABLE")
            page.unroute("**/api/state")
            self.state.connection_kind = "software_fixture"
            self.state.status("CONNECTED", "fixture")
            expect(page.locator("#status")).to_have_text("SIMULATED")
            self.assertIn("Software", page.locator("#reason").inner_text())
            page.set_viewport_size({"width": 390, "height": 844})
            self.assertLessEqual(page.locator("body").evaluate("(e) => e.scrollWidth"), 410)
            self.assertEqual(errors, [])
        finally:
            page.close()


    def test_source_aware_labels_and_chart_readout(self):
        page = self.browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(self.url)
            expect(page.locator("#source-label")).to_have_text("DEVICE-GENERATED DEMONSTRATION FEED")
            item = parse_response(encode("D,3,00000001,1,00000001,1,1,0,25,1,0"))
            item.update(Analyzer().process(item["symbol"], item["movement_pct"]))
            item.update(decision="STAY", z=0., stats_valid=True, latency_us=10., analysis_us=1.)
            self.state.add(item, {"RELIANCE": 128})
            self.state.stale_seconds = 100
            self.state.connection_kind = "software_fixture"
            self.state.status("CONNECTED", "fixture")
            expect(page.locator("#status")).to_have_text("SIMULATED")
            expect(page.locator("#console-label")).to_contain_text("SOFTWARE FIXTURE")
            expect(page.locator("#source-label")).to_have_text("SOFTWARE FIXTURE FEED")
            expect(page.locator("#source-detail")).to_contain_text("Not hardware evidence")
            self.assertNotIn("real ESP32", page.locator("#alert").inner_text())
            page.locator("#latency-chart").hover()
            if page.locator("#chart-empty").is_visible():
                expect(page.locator("#latency-readout")).to_be_hidden()
            else:
                expect(page.locator("#latency-readout")).to_contain_text("µs")
            self.assertEqual(errors, [])
        finally:
            page.close()

if __name__ == "__main__":
    unittest.main()
