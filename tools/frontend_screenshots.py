"""Capture illustrative frontend screenshots from software fixtures only.

Development tool. The dashboard runs the explicit software fixture
(``pulsebridge simulate``: synthetic demonstration movements, no hardware);
Studio runs the simulator backend over a temporary capture catalog built from
the test fixtures. No result shown is a hardware or performance measurement.

Usage: python tools/frontend_screenshots.py OUTPUT_DIR [--prefix before] [--viewports all|key]
Requires the Playwright Python package and an installed Chromium.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

VIEWPORTS = {
    "1920x1080": (1920, 1080), "1440x900": (1440, 900), "1280x800": (1280, 800),
    "1024x768": (1024, 768), "768x1024": (768, 1024), "390x844": (390, 844),
}
TOKEN = "illustrative-screenshot-operator-token-0001"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_text(page, selector, predicate, timeout=20.0):
    """Poll element text from Python; the page CSP forbids eval-based waits."""
    deadline = time.monotonic() + timeout
    while True:
        value = page.locator(selector).inner_text()
        if predicate(value):
            return value
        if time.monotonic() > deadline:
            raise TimeoutError(selector + " did not reach the expected state: " + value[:80])
        page.wait_for_timeout(250)


def top(page):
    """Full-page captures start at the top so the sticky top bar is drawn in place."""
    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(150)


def layout_report(page, width):
    """Horizontal overflow and clipped-text indicators for the current view."""
    return page.evaluate(
        """(width) => {
          const doc = document.documentElement;
          const offenders = [], scrollers = [];
          for (const node of document.querySelectorAll('body *')) {
            const style = getComputedStyle(node);
            if (style.display === 'none' || style.visibility === 'hidden' || node.closest('[hidden]')) continue;
            const r = node.getBoundingClientRect();
            if (!r.width || (r.right <= width + 1 && r.left >= -1)) continue;
            const label = (node.id ? '#' + node.id : node.tagName.toLowerCase() + '.' + node.className).slice(0, 60);
            // Content inside an element that scrolls on its own (tables, code, the mobile nav strip) is contained.
            if (node.closest('nav')) { scrollers.push(label); continue; }
            if (!node.closest('.table-wrap,pre,.canvas-wrap,.table-scroll')) {
              offenders.push(label);
            }
          }
          return {scrollWidth: doc.scrollWidth, viewport: width, overflowing: offenders.slice(0, 12), contained_in_scrolling_nav: scrollers.length};
        }""", width)


def dashboard(browser, out, prefix, viewports, results):
    port = free_port()
    with tempfile.TemporaryDirectory() as runs:
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        code = ("import sys,pi.cli as c; sys.exit(c.main(['simulate','--http-port','%d','--out',%r,"
                "'--quiet','--log','off','--seconds','60']))" % (port, runs))
        process = subprocess.Popen([sys.executable, "-B", "-c", code], cwd=runs, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            deadline = time.monotonic() + 20
            while True:
                try:
                    page.goto("http://127.0.0.1:%d/" % port)
                    break
                except Exception:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.5)
            wait_text(page, "#total", lambda value: value.strip() not in ("", "0", "—"))
            page.wait_for_timeout(6000)
            for label in viewports:
                width, height = VIEWPORTS[label]
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(700)
                name = "%s_dashboard_%s.png" % (prefix, label)
                top(page); page.screenshot(path=str(out / name), full_page=label in ("1440x900", "390x844"))
                results.append(dict(file=name, page="dashboard", viewport=label, layout=layout_report(page, width)))
            results.append(dict(page="dashboard", page_errors=errors))
            page.close()
        finally:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()


def studio(browser, out, prefix, viewports, results):
    from pi import Client, ClientConfig
    from pi.studio_broker import StudioBroker
    from pi.studio_http import make_server
    from replay_fixtures import capture
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        capture(root / "verified.jsonl")
        capture(root / "pressure.jsonl", tuple(range(64)))
        (root / "invalid.jsonl").write_text("invalid\n")
        client = Client(ClientConfig(backend="simulator", boot_wait=0))
        client.open()
        try:
            client.read_sample(2)
            broker = StudioBroker(client, root)
            server = make_server(broker, TOKEN)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(server.base_url)
                page.wait_for_timeout(400)
                name = "%s_studio_locked_1440x900.png" % prefix
                top(page); page.screenshot(path=str(out / name))
                results.append(dict(file=name, page="studio-locked", viewport="1440x900"))
                page.get_by_label("Operator token", exact=True).fill(TOKEN)
                page.get_by_role("button", name="Open Studio", exact=True).click()
                wait_text(page, "#connection-status", lambda value: "Connected" in value)
                page.wait_for_timeout(9000)
                for label in viewports:
                    width, height = VIEWPORTS[label]
                    page.set_viewport_size({"width": width, "height": height})
                    page.wait_for_timeout(1200)
                    name = "%s_studio_overview_%s.png" % (prefix, label)
                    top(page); page.screenshot(path=str(out / name), full_page=label in ("1440x900", "390x844"))
                    results.append(dict(file=name, page="studio-overview", viewport=label, layout=layout_report(page, width)))
                page.set_viewport_size({"width": 1440, "height": 900})
                page.get_by_role("button", name="Captures", exact=True).click()
                page.locator("#capture-select").select_option(label="verified.jsonl")
                page.get_by_role("button", name="Inspect capture", exact=True).click()
                wait_text(page, "#capture-result", lambda value: "complete_verified" in value)
                page.wait_for_timeout(600)
                name = "%s_studio_captures_1440x900.png" % prefix
                top(page); page.screenshot(path=str(out / name), full_page=True)
                results.append(dict(file=name, page="studio-captures", viewport="1440x900", layout=layout_report(page, 1440)))
                page.get_by_role("button", name="Replay", exact=True).click()
                page.get_by_role("button", name="Prepare replay", exact=True).click()
                wait_text(page, "#experiment-state", lambda value: value.strip() == "ready")
                page.get_by_role("button", name="Step", exact=True).click()
                page.wait_for_timeout(1500)
                name = "%s_studio_replay_1440x900.png" % prefix
                top(page); page.screenshot(path=str(out / name), full_page=True)
                results.append(dict(file=name, page="studio-replay", viewport="1440x900", layout=layout_report(page, 1440)))
                page.get_by_role("button", name="Diagnostics", exact=True).click()
                page.wait_for_timeout(1500)
                name = "%s_studio_diagnostics_1440x900.png" % prefix
                top(page); page.screenshot(path=str(out / name), full_page=True)
                results.append(dict(file=name, page="studio-diagnostics", viewport="1440x900", layout=layout_report(page, 1440)))
                page.get_by_role("button", name="Configuration", exact=True).click()
                page.wait_for_timeout(800)
                name = "%s_studio_configuration_1440x900.png" % prefix
                top(page); page.screenshot(path=str(out / name))
                results.append(dict(file=name, page="studio-configuration", viewport="1440x900", layout=layout_report(page, 1440)))
                results.append(dict(page="studio", page_errors=errors))
                page.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(5)
        finally:
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", default="shot")
    parser.add_argument("--viewports", choices=["all", "key"], default="key")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    viewports = list(VIEWPORTS) if args.viewports == "all" else ["1440x900", "390x844"]
    results = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            dashboard(browser, out, args.prefix, viewports, results)
            studio(browser, out, args.prefix, viewports, results)
        finally:
            browser.close()
    (out / ("%s_layout.json" % args.prefix)).write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
