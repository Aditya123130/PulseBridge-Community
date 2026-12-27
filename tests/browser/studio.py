"""Actual browser Studio workflows; separate from Python regression counts.

STUDIO_BROWSER chooses chromium (default) or firefox. STUDIO_BROWSER_WS connects to a
running Playwright browser server instead of starting a browser on this computer.
"""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from pi import Client, ClientConfig
from pi.studio_broker import StudioBroker
from pi.studio_http import make_server
from replay_fixtures import capture
from playwright.sync_api import Error, expect, sync_playwright


def open_browser(playwright):
    """Start the chosen browser, or connect to one that already runs."""
    kind = getattr(playwright, os.environ.get("STUDIO_BROWSER", "chromium"))
    address = os.environ.get("STUDIO_BROWSER_WS")
    return kind.connect(address) if address else kind.launch(headless=True)


WORKSPACES = ("Session workspace", "Live signal lab", "Protocol inspector", "Performance lab", "Capture and replay", "Experiment builder", "Diagnostics and settings")


def close_experiment(page):
    """A close that takes longer than the server waits has to be asked for again, and the page says so."""
    for _ in range(10):
        page.get_by_role("button", name="Close experiment", exact=True).click()
        expect(page.locator("#command-status")).to_contain_text(re.compile("^close(:| failed)"), timeout=15000)
        if "not finished in time" not in page.locator("#command-status").inner_text():
            return


class StudioBrowserTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        capture(self.root / "verified.jsonl")
        capture(self.root / "pressure.jsonl", tuple(range(64)))
        capture(self.root / "<img src=x onerror=alert(1)>.jsonl")
        (self.root / "invalid.jsonl").write_text("invalid\n")
        self.client = Client(ClientConfig(backend="simulator", boot_wait=0, rate=0, warmup_rate=0))
        self.client.open()
        self.addCleanup(self.client.close)
        self.client.read_sample(2)
        self.broker = StudioBroker(self.client, self.root)
        self.token = "browser-test-operator-token-qualification"
        self.server = make_server(self.broker, self.token)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.playwright = sync_playwright().start()
        self.addCleanup(self.playwright.stop)
        self.browser = open_browser(self.playwright)
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        self.errors = []
        self.console_error_types = []
        self.network_failures = []
        self.page.on("console", lambda message: self.console_error_types.append(message.type) if message.type == "error" else None)
        self.page.on("requestfailed", lambda request: self.network_failures.append(request.url.split("?", 1)[0]))
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.visit(self.page)

    def visit(self, page):
        """Open Studio. A browser on another system may need a moment to see the new port."""
        for remaining in range(4, -1, -1):
            try:
                page.goto(self.server.base_url)
                return
            except Error:
                if not remaining or not os.environ.get("STUDIO_BROWSER_WS"):
                    raise
                page.wait_for_timeout(500)

    def tearDown(self):
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        if directory:
            target = Path(directory)
            target.mkdir(parents=True, exist_ok=True)
            evidence = {"scenario": self.id(), "page_error_count": len(self.errors), "console_error_count": len(self.console_error_types), "network_failures": self.network_failures}
            (target / (self._testMethodName + ".json")).write_text(json.dumps(evidence, indent=2))

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def login(self):
        self.page.get_by_label("Operator token", exact=True).fill(self.token)
        self.page.get_by_role("button", name="Open Studio", exact=True).click()
        expect(self.page.locator("#connection-status")).to_contain_text("Connected")

    def nav(self, name):
        self.page.get_by_role("button", name=name, exact=True).click()

    def select_capture(self, name="verified.jsonl"):
        self.page.locator("#capture-select").select_option(label=name)

    def command(self, name):
        if name == "Close experiment":
            return close_experiment(self.page)
        self.page.get_by_role("button", name=name, exact=True).click()
        expect(self.page.locator("#command-status")).not_to_contain_text("Sending")

    def test_auth_navigation_keyboard_mobile_and_real_observations(self):
        self.page.get_by_label("Operator token", exact=True).fill("wrong")
        self.page.get_by_role("button", name="Open Studio", exact=True).click()
        expect(self.page.locator("#auth-message")).to_contain_text("failed")
        self.login()
        expect(self.page.locator("#source-kind")).to_contain_text("software_fixture")
        for name in WORKSPACES:
            self.nav(name)
            expect(self.page.locator("#view-title")).to_have_text(name)
        self.assertEqual(self.page.evaluate("Object.keys(localStorage).length + Object.keys(sessionStorage).length"), 0)
        self.assertEqual(self.page.get_by_label("Operator token", exact=True).input_value(), "")
        self.page.locator("nav button").first.focus()
        self.page.keyboard.press("Enter")
        expect(self.page.locator("#view-title")).to_have_text(WORKSPACES[0])
        for width in (375, 390, 768, 1280, 1920):
            self.page.set_viewport_size({"width": width, "height": 900})
            self.assertLessEqual(self.page.locator("body").evaluate("e => e.scrollWidth"), width)
        self.assertEqual(self.errors, [])

    def test_performance_figures_are_labelled_and_version_is_real(self):
        import re
        from pi.version import __version__
        kind = "development build" if ".dev" in __version__ else "software build"
        self.login()
        expect(self.page.locator("#software-label")).to_have_text(f"{__version__} {kind}")
        expect(self.page.locator("#software-footer")).to_contain_text(__version__)
        self.assertNotIn("candidate", self.page.locator("#software-label").inner_text())
        button = self.page.get_by_role("button", name="Performance lab", exact=True)
        button.focus()
        self.page.keyboard.press("Enter")
        expect(self.page.locator("#view-title")).to_have_text("Performance lab")
        expect(button).to_have_attribute("aria-current", "page")
        status = self.page.locator("#perf-provenance")
        expect(status).to_have_attribute("role", "status")
        expect(status).to_contain_text(re.compile("Live|Stale"))
        latency = self.page.locator("#perf-latency tr")
        expect(latency).to_have_count(5)
        self.assertEqual(self.page.locator("#perf-latency th[scope=row]").count(), 5)
        expect(latency.nth(4)).to_contain_text("Unavailable")
        for row in latency.all() + self.page.locator("#perf-flow tr").all():
            badge = row.locator(".pill").inner_text()
            self.assertIn(badge, ("Live", "Stale", "Unavailable"))
            if badge == "Unavailable":
                self.assertNotRegex(row.locator("td").first.inner_text(), r"^0")
        expect(self.page.locator("#perf-engines")).to_contain_text("auto selects")
        self.page.route("**/api/studio/v1/status*", lambda route: route.fulfill(status=503, body="unavailable"))
        expect(status).to_contain_text("the last refresh failed", timeout=10000)
        for badge in self.page.locator("#perf-flow .pill").all():
            self.assertIn(badge.inner_text(), ("Stale", "Unavailable"))
        self.page.unroute("**/api/studio/v1/status*")
        expect(status).not_to_contain_text("the last refresh failed", timeout=10000)
        self.page.set_viewport_size({"width": 375, "height": 900})
        self.assertLessEqual(self.page.locator("body").evaluate("e => e.scrollWidth"), 375)
        self.assertEqual(self.errors, [])

    def test_diagnostics_filter_severity_badge_and_shell_state(self):
        self.login()
        expect(self.page.locator("#connection-status")).to_have_attribute("data-tone", "success")
        expect(self.page.locator("#experiment-state")).to_have_attribute("data-tone", "neutral")
        self.nav("Diagnostics and settings")
        expect(self.page.locator("#view-title")).to_have_text("Diagnostics and settings")
        first = self.page.locator("#findings .finding").first
        expect(first).to_be_visible(timeout=20000)
        severity = first.get_attribute("data-severity")
        expect(first.locator(".finding-head .pill")).to_have_text(severity)
        options = self.page.locator("#finding-severity option").all_inner_texts()
        self.assertIn(severity, options)
        self.page.get_by_label("Search this page", exact=True).fill("no-such-rule-text-zz")
        expect(self.page.locator("#findings .finding:visible")).to_have_count(0)
        expect(self.page.locator("#finding-filter-status")).to_contain_text("0 of")
        self.page.get_by_label("Search this page", exact=True).fill("")
        self.page.locator("#finding-severity").select_option(severity)
        expect(self.page.locator("#finding-filter-status")).to_contain_text("match")
        expect(first).to_be_visible()
        first.locator("summary").click()
        first.get_by_role("button", name="Copy evidence JSON", exact=True).click()
        expect(self.page.locator("#command-status")).to_contain_text("lipboard")
        self.assertEqual(self.errors, [])

    def test_capture_verification_and_invalid_source(self):
        self.login()
        self.nav("Capture and replay")
        self.select_capture()
        self.command("Verify recording")
        expect(self.page.locator("#capture-result")).to_contain_text("complete_verified")
        expect(self.page.locator("#capture-result")).to_contain_text("11111111-1111-4111-8111-111111111111")
        self.select_capture("invalid.jsonl")
        self.command("Verify recording")
        expect(self.page.locator("#capture-result")).to_contain_text("invalid")

    def test_replay_steps_preserve_source_identity_and_completion(self):
        self.login()
        self.nav("Capture and replay")
        self.select_capture()
        self.command("Prepare replay")
        expect(self.page.locator("#experiment-state")).to_have_text("ready")
        self.command("Step")
        self.command("Read outputs")
        self.nav("Capture and replay")
        expect(self.page.locator("#outputs")).to_contain_text("event-1")
        expect(self.page.locator("#outputs")).to_contain_text("11111111-1111-4111-8111-111111111111")
        self.nav("Capture and replay")
        self.page.get_by_label("Logical time (ns)", exact=True).fill("1000000000000")
        self.command("Advance")
        self.command("Read outputs")
        expect(self.page.locator("#experiment-details")).to_contain_text('"delivered": 3')
        expect(self.page.locator("#experiment-details")).to_contain_text('"complete": true')
        self.command("Close experiment")

    def test_fault_models_have_separate_original_and_derived_evidence(self):
        self.login()
        for model, marker in (("none", '"source_unmodified": 3'), ("omit", '"source_omitted": 3'), ("duplicate", '"source_duplicated": 3'), ("alter", '"source_altered": 3')):
            self.nav("Experiment builder")
            self.select_capture()
            self.page.get_by_label("Fault model", exact=True).select_option(model)
            if model == "alter":
                self.page.get_by_label("Movement delta (micro %)", exact=True).fill("100")
            self.command("Prepare fault campaign")
            self.nav("Capture and replay")
            self.page.get_by_label("Logical time (ns)", exact=True).fill("1000000000000")
            self.command("Advance")
            if model == "omit":
                expect(self.page.locator("#experiment-details")).to_contain_text('"delivered": 0')
                expect(self.page.locator("#experiment-details")).to_contain_text('"complete": true')
            else:
                self.command("Read outputs")
            expect(self.page.locator("#experiment-details")).to_contain_text(marker)
            if model != "omit":
                self.nav("Capture and replay")
                expect(self.page.locator("#outputs")).to_contain_text('"derived": true')
                expect(self.page.locator("#outputs")).to_contain_text('"original_payload"')
                self.nav("Capture and replay")
            self.command("Close experiment")

    def test_invalid_uint64_input_and_stale_poll_retains_observations(self):
        self.login()
        self.nav("Experiment builder")
        self.select_capture()
        self.page.get_by_label("Seed (uint64)", exact=True).fill("18446744073709551616")
        self.command("Prepare fault campaign")
        expect(self.page.locator("#command-status")).to_contain_text("canonical")
        self.nav("Session workspace")
        previous = self.page.locator("#source-kind").inner_text()
        self.page.route("**/api/studio/v1/status*", lambda route: route.fulfill(status=503, body="unavailable"))
        expect(self.page.locator("#connection-status")).to_contain_text("Stale", timeout=10000)
        self.assertEqual(self.page.locator("#source-kind").inner_text(), previous)
        self.page.unroute("**/api/studio/v1/status*")
        expect(self.page.locator("#connection-status")).to_contain_text("Connected", timeout=10000)
        self.assertEqual(self.errors, [])

    def test_refresh_requires_explicit_authentication(self):
        self.login()
        self.page.reload()
        expect(self.page.locator("#auth-form")).to_be_visible()
        expect(self.page.locator("#connection-status")).to_contain_text("Locked")
        self.assertEqual(self.page.get_by_label("Operator token", exact=True).input_value(), "")

    def test_no_poll_overlap_and_safe_hostile_text(self):
        self.login()
        active = set()
        maximum = [0]
        def request_started(request):
            if "/api/studio/" in request.url:
                active.add(request)
                maximum[0] = max(maximum[0], len(active))
        self.page.on("request", request_started)
        self.page.on("requestfinished", lambda request: active.discard(request))
        self.page.on("requestfailed", lambda request: active.discard(request))
        self.page.wait_for_timeout(3300)
        self.assertLessEqual(maximum[0], 1)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.page.locator("script[src]").count(), 1)
        self.assertEqual(self.page.locator("[onerror]").count(), 0)

    def test_running_pause_resume_cancel_and_owned_cleanup(self):
        self.login()
        self.nav("Capture and replay")
        self.select_capture("pressure.jsonl")
        self.command("Prepare replay")
        self.command("Start")
        expect(self.page.locator("#experiment-state")).to_have_text("running")
        self.command("Pause")
        expect(self.page.locator("#experiment-state")).to_have_text("paused")
        self.command("Resume")
        expect(self.page.locator("#experiment-state")).to_have_text("running")
        self.command("Cancel experiment")
        expect(self.page.locator("#experiment-state")).to_have_text("cancelled")
        expect(self.page.locator("#experiment-details")).to_contain_text('"pending": 0')
        self.command("Close experiment")
        expect(self.page.locator("#experiment-state")).to_have_text("None")
        expect(self.page.get_by_role("button", name="Prepare replay", exact=True)).to_be_enabled()

    def test_catalog_text_is_not_executable_html(self):
        self.login()
        self.nav("Capture and replay")
        self.select_capture("<img src=x onerror=alert(1)>.jsonl")
        self.command("Verify recording")
        expect(self.page.locator("#capture-result")).to_contain_text("complete_verified")
        self.assertEqual(self.page.locator("img, [onerror]").count(), 0)
        self.assertEqual(self.errors, [])

    def test_session_ownership_isolated_between_two_pages(self):
        self.login()
        self.nav("Capture and replay")
        self.select_capture()
        self.command("Prepare replay")
        expect(self.page.locator("#experiment-state")).to_have_text("ready")
        other = self.browser.new_page()
        try:
            self.visit(other)
            other.get_by_label("Operator token", exact=True).fill(self.token)
            other.get_by_role("button", name="Open Studio", exact=True).click()
            expect(other.locator("#connection-status")).to_contain_text("Connected")
            other.get_by_role("button", name="Capture and replay", exact=True).click()
            expect(other.locator("#experiment-state")).to_have_text("None")
            expect(other.get_by_role("button", name="Step", exact=True)).to_be_disabled()
            expect(self.page.locator("#experiment-state")).to_have_text("ready")
        finally:
            other.close()

    def test_real_server_shutdown_retains_last_observation(self):
        self.login()
        previous = self.page.locator("#source-kind").inner_text()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        expect(self.page.locator("#connection-status")).to_contain_text("Stale", timeout=12000)
        self.assertEqual(self.page.locator("#source-kind").inner_text(), previous)
        expect(self.page.locator("#prepare-replay")).to_be_disabled()

    def test_lock_clears_page_credentials_even_when_logout_unconfirmed(self):
        self.login()
        self.page.route("**/api/studio/v1/action", lambda route: route.abort())
        self.page.get_by_role("button", name="Lock Studio", exact=True).click()
        expect(self.page.locator("#auth-form")).to_be_visible()
        expect(self.page.locator("#connection-status")).to_contain_text("Locked")
        self.assertEqual(self.page.get_by_label("Operator token", exact=True).input_value(), "")
        self.assertEqual(self.page.evaluate("Object.keys(localStorage).length + Object.keys(sessionStorage).length"), 0)

    def test_bfcache_restoration_locks_stale_credential_view(self):
        self.login()
        self.page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true})); window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        expect(self.page.locator('#auth-panel')).to_be_visible()
        expect(self.page.locator('#connection-status')).to_contain_text('Locked')

    def test_desktop_and_mobile_screenshots(self):
        self.login()
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        if directory:
            target = Path(directory)
            target.mkdir(parents=True, exist_ok=True)
            for width, label in ((1280, "desktop"), (375, "mobile")):
                self.page.set_viewport_size({"width": width, "height": 900})
                self.page.screenshot(path=str(target / (label + ".png")), full_page=True)
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
