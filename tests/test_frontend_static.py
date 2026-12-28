"""Static contract checks for the shared frontend design system and its CSP-safe construction."""
from pathlib import Path
import re
import unittest

from pi.studio_http import _STATIC

STATIC = Path(__file__).resolve().parents[1] / "pi" / "static"
STUDIO_SCRIPTS = tuple(sorted(path.name for path in STATIC.glob("studio*.js")))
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
        for name in ("index.html", "studio.html", "style.css", "studio.css", "app.js", *STUDIO_SCRIPTS):
            text = self.read(name)
            self.assertNotRegex(text, r"https?://", name)
            self.assertNotIn("@import", text, name)
            self.assertNotIn("@font-face", text, name)
        for name in ("app.js", *STUDIO_SCRIPTS):
            script = self.read(name)
            for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "localStorage", "sessionStorage"):
                self.assertNotIn(unsafe, script, f"{name}: {unsafe}")

    def test_every_studio_module_is_served_and_imported(self):
        self.assertEqual({f"/{name}" for name in STUDIO_SCRIPTS}, {path for path in _STATIC if path.endswith(".js")})
        imported = {name for script in STUDIO_SCRIPTS for name in re.findall(r'from "/([\w-]+\.js)"', self.read(script))}
        self.assertEqual(imported | {"studio.js"}, set(STUDIO_SCRIPTS))
        self.assertIn('<script type="module" src="/studio.js">', self.read("studio.html"))

    def test_the_seven_workspaces_have_their_approved_names(self):
        html = self.read("studio.html")
        for name in ("Session workspace", "Live signal lab", "Protocol inspector", "Performance lab",
                     "Capture and replay", "Experiment builder", "Diagnostics and settings"):
            self.assertRegex(html, rf">\s*{name}\s*<", name)

    def test_both_pages_honour_reduced_motion_and_visible_focus(self):
        for name in ("style.css", "studio.css"):
            css = self.read(name)
            self.assertIn("prefers-reduced-motion", css, name)
            self.assertIn(":focus-visible", css, name)
            self.assertIn("var(--pb-focus)", css, name)


if __name__ == "__main__":
    unittest.main()
