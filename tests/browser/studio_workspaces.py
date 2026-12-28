"""Actual browser checks of the seven Studio workspaces with a session that Studio owns."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio as baseline
from pi import ReplaySession, ReplayTimeout, studio_runtime
from pi.native_session import session_engines
from pi.studio_broker import StudioBroker
from pi.studio_http import make_server
from pi.studio_runtime import StudioRuntime
from replay_fixtures import capture
from playwright.sync_api import expect, sync_playwright

ENGINES = session_engines()
NATIVE = ENGINES["native"]
WAIT = 15000
# Every visible text against the background behind it, as WCAG 2 measures it. Controls that
# are switched off are exempt there, and so here.
CONTRAST = """async () => {
  await Promise.all(document.getAnimations().map(fade => fade.finished.catch(() => null)));  // A button changes its colour slowly.
  const channel = v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4;
  const parse = c => { const m = c.match(/[\\d.]+/g).map(Number); return c.startsWith('color(srgb') ? [m[0]*255, m[1]*255, m[2]*255, m[3] ?? 1] : [m[0], m[1], m[2], m[3] ?? 1]; };
  const over = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const light = c => .2126 * channel(c[0]) + .7152 * channel(c[1]) + .0722 * channel(c[2]);
  const back = node => { const layers = []; for (; node; node = node.parentElement) layers.push(parse(getComputedStyle(node).backgroundColor)); return layers.reverse().reduce((under, layer) => over(layer, under), [255, 255, 255, 1]); };
  const bad = [];
  for (const node of document.querySelectorAll('body *')) {
    if (![...node.childNodes].some(child => child.nodeType === 3 && child.data.trim()) || !node.checkVisibility({visibilityProperty: true})) continue;
    if (node.closest(':disabled, [aria-disabled=true], option, script, label:has(:disabled)')) continue;
    const style = getComputedStyle(node), under = back(node), a = light(over(parse(style.color), under)), b = light(under);
    const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05), size = parseFloat(style.fontSize);
    const need = size >= 24 || size >= 18.66 && Number(style.fontWeight) >= 700 ? 3 : 4.5;
    if (ratio < need) bad.push(`${node.tagName}#${node.id}.${node.className} "${node.textContent.trim().slice(0, 30)}" ${ratio.toFixed(2)}`);
  }
  return bad;
}"""
UNNAMED = """() => [...document.querySelectorAll('button, input, select, a[href], [tabindex="0"]')]
  .filter(node => node.checkVisibility() && !(node.getAttribute('aria-label') || node.getAttribute('aria-labelledby') || node.labels?.length || node.closest('details') && node.tagName === 'SUMMARY' || node.textContent.trim()))
  .map(node => node.outerHTML.slice(0, 90))"""


class WorkspaceTests(unittest.TestCase):
    launch = dict(backend="simulator", port="auto", engine="python", profile="demo", rate=200)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "captures"
        self.root.mkdir()
        capture(self.root / "verified.jsonl")
        self.runtime = StudioRuntime(self.root, launch=self.launch)
        self.broker = StudioBroker(None, self.root, runtime=self.runtime)
        self.token = "browser-test-operator-token-qualification"
        self.server = make_server(self.broker, self.token)
        self.runtime.start()
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.playwright = sync_playwright().start()
        self.addCleanup(self.playwright.stop)
        self.browser = baseline.open_browser(self.playwright)
        self.addCleanup(self.browser.close)
        self.errors = []
        self.page = self.new_page()
        self.visit(self.page)

    def new_page(self, **options):
        page = self.browser.new_page(viewport={"width": 1280, "height": 900}, color_scheme="dark", **options)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        return page

    def tearDown(self):
        self.assertEqual(self.errors, [])

    stop_server = baseline.StudioBrowserTests.stop_server
    visit = baseline.StudioBrowserTests.visit
    nav = baseline.StudioBrowserTests.nav

    def login(self, page=None):
        page = page or self.page
        page.get_by_label("Operator token", exact=True).fill(self.token)
        page.get_by_role("button", name="Open Studio", exact=True).click()
        expect(page.locator("#connect-form")).to_have_attribute("data-ready", "true", timeout=WAIT)

    def press(self, name, done=None):
        self.page.get_by_role("button", name=name, exact=True).click()
        if done:
            expect(self.page.locator("#command-status")).to_contain_text(done, timeout=WAIT)

    def connect(self, engine="python", profile="demo", rate="200"):
        self.page.locator("#connect-engine").select_option(engine)
        self.page.locator("#connect-profile").select_option(profile)
        self.page.locator("#connect-rate").fill(rate)
        self.press("Connect", "connect: done")
        expect(self.page.locator("#lifecycle")).to_have_text("open")
        expect(self.page.locator("#delivered")).to_have_text(re.compile(r"^[\d,]+$"), timeout=WAIT)

    def number(self, selector):
        return int(self.page.locator(selector).text_content().replace(",", ""))

    def term(self, host, name):
        return self.page.locator(f"#{host} dt", has_text=name).first.locator("xpath=following-sibling::dd[1]")

    def shot(self, name, page=None):
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        if directory:
            Path(directory).mkdir(parents=True, exist_ok=True)
            (page or self.page).screenshot(path=str(Path(directory) / f"{name}.png"), full_page=True)

    def test_connect_record_verify_replay_and_disconnect(self):
        """The approved demonstration, on each installed engine."""
        self.login()
        expect(self.page.locator("#top-mode")).to_have_text("No session")
        expect(self.page.locator("#delivered")).to_have_text("Unavailable")  # Not zero: nothing was counted.
        for engine, profile, shown in (("python", "demo", "Python"),) + ((("native", "fast", "Native C++"),) if NATIVE else ()):
            self.nav("Session workspace")
            self.connect(engine, profile)
            expect(self.page.locator("#top-engine")).to_have_text(shown)
            expect(self.page.locator("#top-mode")).to_have_text("Simulator")
            expect(self.page.locator("#source-kind")).to_contain_text("SIMULATED")
            expect(self.page.locator("#connect")).to_be_disabled()
            self.nav("Capture and replay")
            before = set(self.page.locator("#capture-select option").all_inner_texts())
            self.press("Start recording", "record start: done")
            expect(self.page.locator("#recording-state")).to_have_text("recording")
            expect(self.term("recording-details", "Policy")).to_have_text("batch, 16 records")
            expect(self.term("recording-details", "On disk")).to_have_text("not confirmed")
            self.page.wait_for_timeout(1500)
            self.press("Stop recording", "record stop: done")
            expect(self.term("recording-details", "Finished")).to_have_text("yes, complete")
            expect(self.page.locator("#capture-select option")).to_have_count(len(before) + 1, timeout=WAIT)
            name = (set(self.page.locator("#capture-select option").all_inner_texts()) - before).pop()
            self.page.locator("#capture-select").select_option(label=name)
            self.press("Verify recording", "inspect: done")
            expect(self.page.locator("#capture-result")).to_contain_text("complete_verified")
            self.press("Prepare replay", re.compile("prepare: (done|pending)"))  # Slow preparation goes on in the server.
            expect(self.page.locator("#experiment-state")).to_have_text("ready", timeout=WAIT)
            self.page.locator("#play-speed").select_option("4")
            self.press("Play", "play: done")
            expect(self.page.locator("#experiment-details")).to_contain_text('"complete": true', timeout=30000)
            expect(self.page.locator("#outputs .output").first).to_be_visible()
            baseline.close_experiment(self.page)
            expect(self.page.locator("#command-status")).to_contain_text("close: done")
            self.nav("Session workspace")
            self.press("Disconnect", "disconnect: done")
            expect(self.page.locator("#lifecycle")).to_have_text("closed")
            expect(self.page.locator("#connect")).to_be_enabled()

    def test_an_engine_that_is_not_there_is_refused_and_never_replaced(self):
        with mock.patch.object(studio_runtime, "session_engines", return_value={**ENGINES, "native": False, "native_unavailable": "not_installed"}):
            self.login()
            expect(self.page.locator("#connect-note")).to_contain_text("Python engine only")
            self.assertTrue(self.page.locator("#connect-engine option[value=native]").evaluate("node => node.disabled"))
            self.page.locator("#connect-engine").evaluate("node => { node.options[1].disabled = false; node.value = 'native'; }")
            self.press("Connect", "native engine is not installed")
        expect(self.page.locator("#lifecycle")).to_have_text("disconnected")
        expect(self.page.locator("#top-engine")).to_have_text("None")
        self.shot("error-engine-refused")

    def test_settings_that_do_not_fit_are_refused_with_a_reason(self):
        self.login()
        self.page.locator("#connect-rate").fill("-1")
        self.press("Connect")
        self.assertFalse(self.page.locator("#connect-rate").evaluate("node => node.checkValidity()"))
        if NATIVE:
            self.page.locator("#connect-rate").fill("100")
            self.page.locator("#connect-engine").select_option("native")
            self.page.locator("#connect-profile").select_option("compat")
            self.press("Connect", "do not fit together")
            expect(self.page.locator("#lifecycle")).to_have_text("disconnected")
            self.nav("Diagnostics and settings")
            self.shot("error-invalid-settings")

    def test_a_device_that_fails_to_open_is_a_failed_session_with_a_next_step(self):
        devices = [mock.Mock(port="/dev/pulsebridge-no-such-device")]
        with mock.patch.object(studio_runtime.Client, "devices", return_value=devices):
            self.login()
            self.page.locator("#connect-backend").select_option("serial")
            expect(self.page.locator("#command-status")).to_contain_text("options read", timeout=WAIT)
            self.page.locator("#connect-port").select_option("/dev/pulsebridge-no-such-device")
            self.press("Connect", "connect failed")
        expect(self.page.locator("#lifecycle")).to_have_text("failed")
        expect(self.page.locator("#top-mode")).not_to_have_text("Simulator")
        self.assertNotEqual(self.term("acquisition-identity", "Next step").inner_text(), "none")
        expect(self.page.locator("#connect")).to_be_enabled()
        self.shot("error-device-failed")

    def test_pause_stops_the_display_and_nothing_else(self):
        self.login()
        self.connect()
        self.nav("Live signal lab")
        self.press("Pause display")
        expect(self.page.locator("#pause-display")).to_have_attribute("aria-pressed", "true")
        expect(self.page.locator("#bar-display")).to_have_text("Display paused")
        self.page.locator("#live-table-box summary").click()
        expect(self.page.locator("#live-rows tr").first).to_be_visible()  # Opening the table fills it.
        rows = self.page.locator("#live-rows tr").count()
        before = self.number("#delivered")
        self.page.wait_for_timeout(2500)
        self.assertEqual(self.page.locator("#live-rows tr").count(), rows)
        self.assertGreater(self.number("#delivered"), before + 200)
        self.press("Resume display")
        expect(self.page.locator("#live-rows tr").nth(rows)).to_be_visible()

    def test_plots_are_read_with_the_keyboard_and_a_moved_window(self):
        self.login()
        self.connect()
        self.nav("Live signal lab")
        self.page.wait_for_timeout(4000)
        plot = self.page.locator("#plot-rate canvas")
        plot.focus()
        self.page.keyboard.press("ArrowLeft")
        expect(self.page.locator("#plot-rate output")).to_be_visible()
        self.assertRegex(self.page.locator("#plot-rate output").inner_text(), r"before the latest")
        self.assertRegex(plot.get_attribute("aria-label"), r"Latest: Records / s [\d.,]+")
        self.page.locator("#live-back").focus()
        for _ in range(3):
            self.page.keyboard.press("ArrowRight")
        expect(self.page.locator("#live-back-value")).to_have_text("30 s back")
        expect(self.page.locator("#plot-rate-value")).to_have_text("Unavailable")  # Nothing was measured there.

    def test_the_record_table_is_bounded_filtered_and_reached_by_keyboard(self):
        self.login()
        self.connect(rate="1000")
        self.nav("Protocol inspector")
        note = self.page.locator("#record-note")
        expect(note).to_contain_text("2,000 of 2,000", timeout=60000)
        self.page.wait_for_timeout(1500)
        expect(note).to_contain_text("2,000 of 2,000")
        self.assertLess(self.page.locator("#record-table tbody tr").count(), 40)
        self.assertGreater(int(self.page.locator("#inspect-losses dd").nth(1).text_content().replace(",", "")), 0)
        table = self.page.locator("#record-table")
        table.focus()
        self.page.keyboard.press("Home")
        expect(self.page.locator("#record-follow")).not_to_be_checked()
        expect(self.page.locator("#inspect-record")).to_contain_text("nonce")
        chosen = lambda: int(self.term("inspect-record-list", "Number").inner_text())
        first = chosen()
        self.page.wait_for_timeout(1500)  # The list is full, so the oldest record has left it by now.
        self.nav("Live signal lab")
        self.press("Pause display")
        self.nav("Protocol inspector")
        table.focus()
        for row in (2, 3):  # On from the place where the chosen record was, then one row at a time.
            self.page.keyboard.press("ArrowDown")
            expect(self.page.locator("#record-table tr[aria-selected=true]")).to_have_attribute("aria-rowindex", str(row))
            self.assertGreater(chosen(), first)
            first = chosen()
        self.page.keyboard.press("ArrowUp")
        self.assertEqual(chosen(), first - 1)
        self.nav("Live signal lab")
        self.press("Resume display")
        self.nav("Protocol inspector")
        self.page.locator("#record-filter").fill("no such record")
        expect(note).to_contain_text("0 of")
        self.page.locator("#record-filter").fill("TCS")
        for row in self.page.locator("#record-table tbody tr[data-number]").all_inner_texts():
            self.assertIn("TCS", row)

    def saved(self, name):
        with self.page.expect_download() as pending:
            self.press(name)
        target = self.root.parent / pending.value.suggested_filename
        pending.value.save_as(target)
        return target.read_text()

    def test_exports_say_what_they_are_and_hold_no_secret(self):
        self.login()
        self.nav("Protocol inspector")
        self.press("Export shown records", "No records to export")
        self.nav("Session workspace")
        self.connect()
        self.page.wait_for_timeout(1500)
        self.nav("Protocol inspector")
        expect(self.page.locator("#record-note")).not_to_contain_text("0 of 0 records")  # The page asks for them now.
        records = json.loads(self.saved("Export shown records"))
        self.assertIs(records["complete"], False)
        self.assertEqual(records["mode"], "simulation")
        numbers = [item["number"] for item in records["records"]]
        self.assertEqual(numbers, sorted(set(numbers)))
        self.nav("Capture and replay")
        self.press("Start recording", "record start: done")
        name = self.term("recording-details", "File").inner_text()
        self.nav("Diagnostics and settings")
        raw = self.saved("Download diagnostic bundle")
        bundle = json.loads(raw)
        self.assertEqual(bundle["runtime"]["session"]["engine"], "python")
        self.assertGreater(len(bundle["runtime"]["history"]), 0)
        for secret in (self.token, str(self.root), str(Path.home()), name, "verified.jsonl"):
            self.assertNotIn(secret, raw)

    def test_a_paired_comparison_runs_to_its_end_and_gives_every_run(self):
        self.login()
        self.nav("Experiment builder")
        expect(self.page.locator("#paired-save")).to_be_disabled()
        self.page.locator("#paired-pairs").fill("3")
        self.page.locator("#paired-seconds").fill("0.5")
        self.press("Run comparison")
        expect(self.page.locator("#paired-state")).to_contain_text("runs", timeout=WAIT)
        expect(self.page.locator("#paired-result table").first).to_be_visible(timeout=60000)
        expect(self.page.locator("#paired-result")).to_contain_text("6 of 6 runs usable")
        result = json.loads(self.saved("Download all runs"))
        self.assertIn("exploratory", result["qualification"])
        self.assertEqual(sorted((run["pair"], run["arm"]) for run in result["runs"]), [(pair, arm) for pair in range(1, 4) for arm in range(2)])
        self.shot("comparison")
        self.press("Run comparison")
        self.press("Cancel comparison")
        expect(self.page.locator("#paired-state")).to_contain_text("cancelled", timeout=30000)

    def test_a_refresh_and_a_second_page_leave_the_session_alone(self):
        self.login()
        self.connect()
        identity = self.term("acquisition-identity", "Session id").inner_text()
        second = self.new_page()
        self.visit(second)
        self.login(second)
        expect(second.locator("#lifecycle")).to_have_text("open")
        for _ in range(6):  # The server has four places. A page that goes away gives its place back.
            self.page.reload()
            self.login()
            expect(self.page.locator("#lifecycle")).to_have_text("open")
        self.assertEqual(self.term("acquisition-identity", "Session id").inner_text(), identity)
        second.get_by_role("button", name="Disconnect", exact=True).click()
        expect(self.page.locator("#lifecycle")).to_have_text("closed", timeout=WAIT)
        second.close()

    def test_both_places_count_what_was_left_when_the_session_closed(self):
        self.login()
        self.connect()
        client = self.runtime.client
        real = client._runtime_snapshot

        def closed(**options):
            raw = real(**options)
            return dict(raw, queue=dict(raw["queue"], dropped=3000, discarded=256))

        client._runtime_snapshot = closed
        expect(self.term("inspect-losses", "Not shown")).to_have_text("3,256", timeout=WAIT)
        expect(self.page.locator("#bar-losses")).to_contain_text("Not shown 3,256 ")

    def test_a_lost_link_is_not_shown_as_an_open_session(self):
        self.login()
        self.connect()
        client = self.runtime.client
        real = client._runtime_snapshot
        client._runtime_snapshot = lambda **options: dict(real(**options), connected=False)
        expect(self.page.locator("#lifecycle")).to_have_text("link lost", timeout=WAIT)
        expect(self.page.locator("#top-session")).to_have_text("link lost")
        expect(self.term("acquisition-identity", "Error")).to_contain_text("The device does not answer.")
        expect(self.page.locator("#disconnect")).to_be_enabled()
        self.shot("error-link-lost")
        client._runtime_snapshot = real
        expect(self.page.locator("#lifecycle")).to_have_text("open", timeout=WAIT)

    def test_a_reading_that_gets_old_is_marked_and_commands_are_held(self):
        self.login()
        self.connect()
        self.page.route("**/api/studio/v1/runtime*", lambda route: route.abort())
        expect(self.page.locator("#connection-status")).to_contain_text("Stale", timeout=WAIT)
        expect(self.page.locator("#freshness")).to_contain_text("not live")
        self.assertGreater(self.number("#delivered"), 0)
        expect(self.page.locator("#disconnect")).to_be_disabled()
        self.shot("error-stale")
        self.page.unroute("**/api/studio/v1/runtime*")
        expect(self.page.locator("#connection-status")).to_contain_text("Connected", timeout=WAIT)
        expect(self.page.locator("#disconnect")).to_be_enabled()

    def test_a_session_the_server_forgot_asks_for_a_new_sign_in(self):
        self.login()
        with self.broker._lock:
            for owner in self.broker._sessions.values():
                owner.expires = 0
        expect(self.page.locator("#auth-panel")).to_be_visible(timeout=WAIT)
        expect(self.page.locator("#auth-message")).to_contain_text("Sign in again")
        self.login()

    def test_signing_in_does_not_take_the_focus_away_later(self):
        self.page.route("**/api/studio/v1/action", lambda route: (self.page.wait_for_timeout(700), route.continue_()))
        self.page.get_by_label("Operator token", exact=True).fill(self.token)
        self.page.get_by_role("button", name="Open Studio", exact=True).click()
        button = self.page.get_by_role("button", name="Performance lab", exact=True)
        button.focus()
        expect(self.page.locator("#connect-form")).to_have_attribute("data-ready", "true", timeout=WAIT)
        self.page.wait_for_timeout(300)
        expect(button).to_be_focused()
        self.page.unroute("**/api/studio/v1/action")

    def test_signing_in_leaves_a_control_that_was_chosen_meanwhile(self):
        page = self.page
        button = page.get_by_role("button", name="Performance lab", exact=True)

        def slow(route):
            button.focus()  # The person moves on before the server has answered.
            page.wait_for_timeout(300)
            route.continue_()

        page.route("**/api/studio/v1/session", slow)
        self.login()
        expect(button).to_be_focused()
        page.unroute("**/api/studio/v1/session")
        page.locator("#logout").click()
        self.login()
        expect(page.locator("#main")).to_be_focused()  # Nothing else was chosen: the content is next.

    def test_rapid_clicks_send_one_command(self):
        self.login()
        sent = []
        self.page.on("request", lambda request: sent.append(json.loads(request.post_data)["action"]) if request.url.endswith("/action") else None)
        expect(self.page.locator("#connect")).to_be_enabled(timeout=WAIT)  # The first refresh after the sign-in has ended.
        self.page.locator("#connect").evaluate("node => { for (let i = 0; i < 20; i++) node.click(); }")
        expect(self.page.locator("#lifecycle")).to_have_text("open", timeout=WAIT)
        self.page.locator("#disconnect").evaluate("node => { for (let i = 0; i < 20; i++) node.click(); }")
        expect(self.page.locator("#lifecycle")).to_have_text("closed", timeout=WAIT)
        self.assertEqual(sent, ["connect", "disconnect"])

    def test_a_command_takes_the_place_of_a_refresh_whose_answer_still_arrives(self):
        # The answer can already be here when the page gives the request up. This makes that short moment long.
        self.page.add_init_script("""(() => { const real = window.fetch; window.fetch = (url, options = {}) => {
          if (!String(url).includes('/runtime')) return real(url, options);
          const {signal, ...rest} = options;
          return real(url, rest).then(answer => new Promise(done => setTimeout(() => done(answer), 300)));
        }; })()""")
        self.visit(self.page)
        self.login()
        self.connect()
        for _ in range(3):
            for name in ("Start recording", "Stop recording"):
                button = self.page.get_by_role("button", name=name, exact=True)
                self.nav("Protocol inspector")
                self.nav("Capture and replay")  # The page starts to read what this workspace shows.
                button.click()
                expect(self.page.locator("#command-status")).to_contain_text(re.compile("done|failed"), timeout=WAIT)
                expect(self.page.locator("#command-status")).not_to_contain_text("failed")
                expect(button).to_be_disabled(timeout=WAIT)

    def test_a_command_waits_for_a_reading_that_the_server_still_makes(self):
        # The page gives its reading up for the command, but the server is still at it and refuses a second request.
        self.login()
        self.nav("Capture and replay")
        self.page.locator("#capture-select").select_option(label="verified.jsonl")
        real, began = self.runtime.view, threading.Event()

        def slow(*args, **options):
            began.set()
            time.sleep(.8)
            return real(*args, **options)

        for name, done in (("Prepare replay", "prepare: done"), ("Close experiment", "close: done")):
            began.clear()
            with mock.patch.object(self.runtime, "view", side_effect=slow):
                self.assertTrue(began.wait(10))
                self.press(name, re.compile("done|failed|not finished"))
            expect(self.page.locator("#command-status")).to_contain_text(done)

    def test_a_slow_close_says_that_it_must_be_asked_for_again(self):
        self.login()
        self.nav("Capture and replay")
        self.page.locator("#capture-select").select_option(label="verified.jsonl")
        self.press("Prepare replay", re.compile("prepare: (done|pending)"))
        expect(self.page.locator("#experiment-state")).to_have_text("ready", timeout=WAIT)
        with mock.patch.object(ReplaySession, "close", side_effect=ReplayTimeout("slow")):
            self.press("Close experiment", "close: not finished in time. Select Close experiment again.")
        expect(self.page.locator("#prepare-replay")).to_be_disabled()  # The old replay is still there, as the message says.
        self.press("Close experiment", "close: done")
        expect(self.page.locator("#prepare-replay")).to_be_enabled(timeout=WAIT)

    def test_the_command_search_and_the_panel_edge_work_without_a_mouse(self):
        self.login()
        self.page.keyboard.press("Control+k")
        expect(self.page.locator("#palette")).to_be_visible()
        self.page.keyboard.type("live signal")
        self.page.keyboard.press("Enter")
        expect(self.page.locator("#view-title")).to_have_text("Live signal lab")
        self.assertTrue(self.page.url.endswith("#live"))
        self.page.keyboard.press("Control+k")
        self.page.keyboard.type("stop recording")
        expect(self.page.locator("#palette-list li").first).to_have_attribute("aria-disabled", "true")
        self.page.keyboard.press("Enter")
        expect(self.page.locator("#palette")).to_be_visible()  # A command that is not possible does nothing.
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#palette")).to_be_hidden()
        self.page.go_back()
        expect(self.page.locator("#view-title")).to_have_text("Session workspace")
        edge = self.page.locator("#inspector-resize")
        edge.focus()
        before = self.page.locator("#inspector").bounding_box()["width"]
        self.page.keyboard.press("ArrowLeft")
        self.assertAlmostEqual(self.page.locator("#inspector").bounding_box()["width"], before + 20, delta=1)
        for _ in range(30):
            self.page.keyboard.press("ArrowRight")
        expect(edge).to_have_attribute("aria-valuenow", "220")

    def test_text_contrast_names_and_width_in_both_themes(self):
        self.login()
        self.connect()
        self.nav("Capture and replay")
        self.press("Start recording", "record start: done")
        self.page.wait_for_timeout(2500)
        for theme in ("dark", "light"):
            self.nav("Diagnostics and settings")
            self.page.locator("#theme-select").select_option(theme)
            expect(self.page.locator("html")).to_have_attribute("data-theme", theme)
            for width in (1920, 1280, 768, 390):
                self.page.set_viewport_size({"width": width, "height": 900})
                for name in baseline.WORKSPACES:
                    self.nav(name)
                    with self.subTest(theme=theme, width=width, workspace=name):
                        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)
                        self.assertEqual(self.page.evaluate(CONTRAST), [])
                        self.assertEqual(self.page.evaluate(UNNAMED), [])
                    self.page.wait_for_timeout(250)
                    self.shot(f"{theme}-{width}-{name.lower().replace(' ', '-')}")


if __name__ == "__main__":
    unittest.main()
