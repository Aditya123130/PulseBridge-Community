"""Static contract checks for the shared frontend design system and its CSP-safe construction."""
from pathlib import Path
import re
import unittest

STATIC = Path(__file__).resolve().parents[1] / "pi" / "static"
TOKENS = re.compile(r"/\* pb-tokens:start \*/.*?/\* pb-tokens:end \*/", re.S)


class FrontendStaticTests(unittest.TestCase):
    def read(self, name):
        return (STATIC / name).read_text(encoding="utf-8")

    def test_dashboard_and_studio_share_one_token_block(self):
        dashboard = TOKENS.findall(self.read("style.css"))
        studio = TOKENS.findall(self.read("studio.css"))
        self.assertEqual(len(dashboard), 1)
        self.assertEqual(len(studio), 1)
        self.assertEqual(dashboard[0], studio[0])
        for token in ("--pb-bg", "--pb-accent", "--pb-success", "--pb-warning", "--pb-error", "--pb-focus", "--pb-chart-1"):
            self.assertIn(token + ":", dashboard[0])

    def test_markup_has_no_inline_script_style_or_handlers(self):
        for name in ("index.html", "studio.html"):
            html = self.read(name)
            self.assertNotRegex(html, r"\sstyle\s*=", name)
            self.assertNotRegex(html, r"<style", name)
            self.assertNotRegex(html, r"\son[a-z]+\s*=", name)
            self.assertNotRegex(html, r"<script(?![^>]*\ssrc=)", name)
            self.assertNotRegex(html, r"<img\b", name)

    def test_no_external_resources_or_dynamic_html(self):
        for name in ("index.html", "studio.html", "style.css", "studio.css", "app.js", "studio.js"):
            text = self.read(name)
            self.assertNotRegex(text, r"https?://", name)
            self.assertNotIn("@import", text, name)
            self.assertNotIn("@font-face", text, name)
        for name in ("app.js", "studio.js"):
            script = self.read(name)
            for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "localStorage", "sessionStorage"):
                self.assertNotIn(unsafe, script, f"{name}: {unsafe}")

    def test_both_pages_honour_reduced_motion_and_visible_focus(self):
        for name in ("style.css", "studio.css"):
            css = self.read(name)
            self.assertIn("prefers-reduced-motion", css, name)
            self.assertIn(":focus-visible", css, name)
            self.assertIn("var(--pb-focus)", css, name)


if __name__ == "__main__":
    unittest.main()
