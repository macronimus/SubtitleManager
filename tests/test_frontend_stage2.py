"""Focused runtime and syntax checks for the Stage 2 inventory UI."""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FrontendStage2Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.styles = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")
        cls.html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        cls.bootstrap = (ROOT / "frontend" / "modules" / "bootstrap.js").read_text(encoding="utf-8")

    def test_asset_cache_tokens_are_consistent(self) -> None:
        match = re.search(r'styles\.css\?v=([\w.-]+)"', self.html)
        self.assertIsNotNone(match)
        token = match.group(1)
        self.assertIn(f'studio.css?v={token}"', self.html)
        for script in ("app.js", "modules/health.js", "modules/bootstrap.js"):
            self.assertIn(f'{script}?v={token}"', self.html)
        for module in ("api.js", "settings.js", "studio.js", "verification-player.js"):
            self.assertIn(f"./{module}?v={token}'", self.bootstrap)
        self.assertNotIn("stage1-provider-ui", self.html)
        self.assertNotIn("stage1-provider-ui", self.bootstrap)

    def test_theme_selectors_offer_the_same_choices(self) -> None:
        menu = re.findall(r'data-theme-value="([^"]+)"', self.html)
        selector = self.html.split('<select id="theme-select"', 1)[1].split('</select>', 1)[0]
        self.assertEqual(menu, re.findall(r'<option value="([^"]+)"', selector))
        self.assertEqual(["studio-dark", "studio-light"], menu)

    def test_dashboard_pagination_follows_results(self) -> None:
        self.assertNotIn('id="ignored-section"', self.html)
        media = self.html.split('id="media-section"', 1)[1].split('id="health-section"', 1)[0]
        self.assertEqual(media.count('class="filter-bar mt-md"'), 1)
        selector = media.split('<select id="media-mode"', 1)[1].split('</select>', 1)[0]
        self.assertEqual(re.findall(r'<option value="([^"]+)"', selector), ['library', 'excluded'])
        self.assertIn('data-action="manage-exclusions"', media)
        self.assertNotIn('id="ignore-viewer-text"', media)
        settings = self.html.split('id="settings-tab"', 1)[1].split('id="help-tab"', 1)[0]
        self.assertIn('for="ignore-find"', settings)
        self.assertIn('id="ignore-viewer-text"', settings)
        self.assertIn('id="new-excluded-file"', settings)
        self.assertIn('id="new-excluded-path"', settings)
        self.assertIn('id="ignore-viewer-items"', media)
        self.assertNotIn('value="ignored"', media)
        for name, results in (("media", "media-list"), ("health", "health-rows"),
                              ("worklist", "worklist-tbody"), ("downloaded-inventory", "downloaded-inventory-tbody")):
            with self.subTest(section=name):
                section = self.html.split(f'id="{name}-section"', 1)[1].split('class="card mt-lg', 1)[0]
                self.assertEqual(section.count('class="dashboard-pagination"'), 1)
                body, footer = section.split('class="dashboard-pagination"')
                self.assertIn(f'id="{results}"', body)
                self.assertIn(f'for="{name}-page-size" class="small text-secondary">Per page</label>', footer)
                self.assertIn(f'id="{name}-page-size"', footer)
                self.assertIn(f'{name}-prev"', footer)
                self.assertIn(f'{name}-next"', footer)
        self.assertIn('for="downloaded-inventory-filter-query"', self.html)

    def test_mobile_lite_keeps_downloaded_inventory_accessible(self) -> None:
        self.assertNotIn(
            "body.mobile-lite-active #dashboard-tab #downloaded-inventory-section",
            self.styles,
        )
        self.assertIn("@media (max-width: 600px)", self.styles)
        mobile_styles = self.styles[self.styles.rindex("@media (max-width: 600px)"):]
        mobile_rows = mobile_styles[mobile_styles.index(".downloaded-inventory-table td {"):]
        self.assertIn("display: grid;", mobile_rows[:600])

    @unittest.skipUnless(shutil.which("node"), "Node.js runtime is required for frontend behavior regressions")
    def test_inventory_and_dashboard_runtime_regressions(self) -> None:
        for runtime_script, success_marker in (
            ("frontend_stage2_runtime.mjs", "frontend_stage2_runtime: ok"),
            ("frontend_dashboard_runtime.mjs", "frontend_dashboard_runtime: ok"),
        ):
            with self.subTest(runtime_script=runtime_script):
                result = subprocess.run(
                    ["node", str(ROOT / "tests" / runtime_script)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertIn(success_marker, result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js runtime is required for frontend syntax checks")
    def test_frontend_scripts_parse(self) -> None:
        for path in (
            ROOT / "frontend" / "app.js",
            ROOT / "frontend" / "modules" / "bootstrap.js",
        ):
            result = subprocess.run(
                ["node", "--check", str(path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
