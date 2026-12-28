"""Actual browser research closure scenarios, separate from regression tests."""
import hashlib
import os
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio as baseline
from playwright.sync_api import expect


class StudioResearchTests(unittest.TestCase):
    def setUp(self):
        baseline.StudioBrowserTests.setUp(self)
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        if directory:
            Path(directory).mkdir(parents=True, exist_ok=True)
        self.responses = []
        self.page.on("response", lambda response: self.responses.append({"endpoint": response.url.split("/")[-1].split("?")[0], "status": response.status}) if "/api/studio/" in response.url else None)

    def tearDown(self):
        baseline.StudioBrowserTests.tearDown(self)
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        if directory:
            path = Path(directory) / (self._testMethodName + ".json")
            evidence = json.loads(path.read_text())
            evidence.update(browser_version=self.browser.version, viewport=self.page.viewport_size, responses=self.responses)
            path.write_text(json.dumps(evidence, indent=2))

    stop_server = baseline.StudioBrowserTests.stop_server
    visit = baseline.StudioBrowserTests.visit
    login = baseline.StudioBrowserTests.login
    nav = baseline.StudioBrowserTests.nav
    command = baseline.StudioBrowserTests.command
    select_capture = baseline.StudioBrowserTests.select_capture

    def saved(self, download):
        # save_as also works when the browser runs on another system.
        target = self.root.parent / f"{self.root.name}-{download.suggested_filename}"
        download.save_as(target)
        self.addCleanup(target.unlink, missing_ok=True)
        return target.read_bytes()

    def retain(self, model):
        self.nav("Experiment builder")
        self.select_capture()
        self.page.get_by_label("Fault model", exact=True).select_option(model)
        self.command("Prepare fault campaign")
        self.nav("Capture and replay")
        self.page.get_by_label("Logical time (ns)", exact=True).fill("1000000000000")
        self.command("Advance")
        if model != "omit":
            self.command("Read outputs")
        self.command("Close experiment")

    def choose_pair(self):
        self.nav("Experiment builder")
        expect(self.page.locator("#research-summary")).to_contain_text("2 / 4")
        ids = self.page.locator("#research-left option").evaluate_all("nodes => nodes.map(n => n.value).filter(Boolean)")
        self.page.locator("#research-left").select_option(ids[0])
        self.page.locator("#research-right").select_option(ids[1])
        return ids

    def test_actual_omission_comparison_and_download_integrity(self):
        self.login()
        self.retain("none")
        self.retain("omit")
        ids = self.choose_pair()
        self.command("Compare retained results")
        expect(self.page.locator("#research-comparison")).to_contain_text(ids[0])
        value = json.loads(self.page.locator("#research-comparison").inner_text())
        self.assertEqual(value["source_counts"]["omitted"], {"left": 0, "right": 3, "delta": 3})
        self.assertEqual(value["output_counts"]["delivered"], {"left": 3, "right": 0, "delta": -3})
        self.assertEqual(value["source_omission"]["right"], {"numerator": 3, "denominator": 3})
        self.assertEqual(value["left_result_id"], ids[0])
        self.assertEqual(value["right_result_id"], ids[1])
        self.nav("Experiment builder")
        downloads = []
        for format_name in ("json", "bundle"):
            self.page.locator("#research-format").select_option(format_name)
            with self.page.expect_download() as pending:
                self.command("Prepare selected export")
            download = pending.value
            self.assertIsNone(download.failure())
            raw = self.saved(download)
            self.assertLessEqual(len(raw), 40960)
            document = json.loads(raw)
            directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
            if directory:
                (Path(directory) / download.suggested_filename).write_bytes(raw)
            if format_name == "json":
                self.assertEqual(document["format"], "pulsebridge.results")
                self.assertEqual([result["result_id"] for result in document["results"]], ids)
                self.assertEqual(document["results"][1]["source_counts"]["omitted"], 3)
            if format_name == "bundle":
                self.assertEqual(document["format"], "pulsebridge.evidence")
                metadata = []
                for entry in document["entries"]:
                    content = json.dumps(entry["content"], sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()
                    self.assertEqual(entry["bytes"], len(content))
                    digest = hashlib.sha256(b"PulseBridge-evidence-entry-v1\0" + entry["name"].encode("ascii") + b"\0" + content).hexdigest()
                    self.assertEqual(entry["sha256"], digest)
                    metadata.append({key: entry[key] for key in ("name", "bytes", "sha256")})
                manifest = {key: document[key] for key in ("format", "schema_version", "hash_algorithm")}
                manifest["entries"] = metadata
                expected = hashlib.sha256(b"PulseBridge-evidence-manifest-v1\0" + json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
                self.assertEqual(document["manifest_sha256"], expected)
                results = [entry["content"] for entry in document["entries"] if entry["name"].startswith("results/")]
                self.assertEqual([r["source_counts"]["eligible"] for r in results], [3, 3])
                self.assertEqual([r["source_counts"]["omitted"] for r in results], [0, 3])
                self.assertEqual([r["output_counts"]["delivered"] for r in results], [3, 0])
                self.assertEqual(results[0]["source"]["capture_id"], "11111111-1111-4111-8111-111111111111")
                self.assertEqual(results[0]["source"], results[1]["source"])
            downloads.append(download.suggested_filename)
            expect(self.page.locator("#research-export-status")).to_contain_text("download requested")
        self.assertEqual(downloads, ["pulsebridge-result.json", "pulsebridge-evidence.json"])
        self.page.locator("#research-right").select_option("")
        self.page.locator("#research-format").select_option("json")
        with self.page.expect_download() as pending:
            self.command("Prepare selected export")
        single = pending.value
        self.assertIsNone(single.failure())
        single_raw = self.saved(single)
        single_result = json.loads(single_raw)
        self.assertEqual([result["result_id"] for result in single_result["results"]], [ids[0]])
        self.assertIsNone(single_result["comparison"])
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        if directory:
            (Path(directory) / "single-result.json").write_bytes(single_raw)
        other = self.browser.new_page()
        try:
            self.visit(other)
            other.get_by_label("Operator token", exact=True).fill(self.token)
            other.get_by_role("button", name="Open Studio", exact=True).click()
            expect(other.locator("#connection-status")).to_contain_text("Connected")
            other.get_by_role("button", name="Experiment builder", exact=True).click()
            expect(other.locator("#research-summary")).to_contain_text("0 / 4")
        finally:
            other.close()
        directory = os.environ.get("STUDIO_SCREENSHOT_DIR")
        for width in (375, 1280):
            self.page.set_viewport_size({"width": width, "height": 900})
            self.assertLessEqual(self.page.locator("body").evaluate("e => e.scrollWidth"), width)
            if directory:
                self.page.screenshot(path=str(Path(directory) / f"research-evidence-{width}.png"), full_page=True)
        self.assertEqual(self.errors, [])

    def test_invalid_artifact_and_backend_failure_never_download(self):
        self.login()
        self.retain("none")
        self.retain("omit")
        ids = self.choose_pair()
        self.nav("Experiment builder")
        downloaded = []
        self.page.on("download", lambda item: downloaded.append(item))
        valid = {"filename": "pulsebridge-result.json", "mime_type": "application/json", "encoding": "base64", "bytes": 2, "content": "e30=", "sha256": hashlib.sha256(b"{}").hexdigest()}
        for changes, code in (({"sha256": "0" * 64}, "artifact_integrity"), ({"filename": "../unsafe.json"}, "invalid_artifact"), ({"bytes": 40961}, "invalid_artifact"), ({"content": "!!!!"}, "invalid_artifact"), ({"bytes": 1}, "invalid_artifact")):
            def invalid(route):
                route.fulfill(json={"schema_version": 1, "ok": True, "data": {"artifact": {**valid, **changes}}})
            self.page.route("**/api/studio/v1/action", invalid)
            self.command("Prepare selected export")
            expect(self.page.locator("#research-export-status")).to_contain_text(f"Export failed ({code})")
            self.assertEqual(downloaded, [])
            expect(self.page.locator("#research-export")).to_be_disabled()
            self.page.unroute("**/api/studio/v1/action", invalid)
            expect(self.page.locator("#connection-status")).to_contain_text("Connected", timeout=10000)
            self.assertEqual(self.page.locator("#research-left").input_value(), ids[0])
        def reject(route):
            route.fulfill(status=409, json={"schema_version": 1, "ok": False, "error": {"code": "stale_result"}})
        self.page.route("**/api/studio/v1/action", reject)
        self.command("Prepare selected export")
        expect(self.page.locator("#research-export-status")).to_contain_text("Export failed (stale_result)")
        self.assertEqual(downloaded, [])
        self.assertEqual(self.errors, [])

    def test_stale_page_can_still_lock_credentials(self):
        self.login()
        self.page.route("**/api/studio/v1/status*", lambda route: route.fulfill(status=503, body="unavailable"))
        expect(self.page.locator("#connection-status")).to_contain_text("Stale", timeout=10000)
        self.page.get_by_role("button", name="Lock Studio", exact=True).click()
        expect(self.page.locator("#auth-panel")).to_be_visible()
        self.assertEqual(self.page.get_by_label("Operator token", exact=True).input_value(), "")

    def test_empty_research_controls_are_disabled(self):
        self.login()
        self.nav("Experiment builder")
        expect(self.page.get_by_role("button", name="Compare retained results", exact=True)).to_be_disabled()
        expect(self.page.locator("#research-summary")).to_contain_text("0 / 4")
        self.nav("Experiment builder")
        expect(self.page.get_by_role("button", name="Prepare selected export", exact=True)).to_be_disabled()
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
