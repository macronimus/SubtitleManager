"""Focused runtime and contract checks for the Stage 3 Missing / Upgrade UI."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FrontendStage3Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        cls.styles = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")

    def test_worklist_markup(self) -> None:
        for marker in (
            'id="worklist-section"',
            'id="worklist-include-upgrades"',
            'id="worklist-download-selected"',
            'id="worklist-reset-selected"',
            'data-action="worklist-select-all"',
            'data-action="worklist-clear-selection"',
            'data-action="clear-worklist-query"',
            'aria-controls="worklist-facets"',
            'data-action="toggle-worklist-breakdown"',
            'id="worklist-total-badge"',
            'id="worklist-missing-badge"',
            'id="worklist-upgrade-badge"',
        ):
            self.assertIn(marker, self.html)
        self.assertIn('data-action="worklist-download-row"', self.app)
        self.assertIn('data-action="worklist-reset-row"', self.app)
        self.assertIn('table-layout: fixed;', self.styles)
        self.assertIn("${API_BASE}/subtitles/worklist", self.app)
        self.assertIn("${API_BASE}/subtitles/worklist/download", self.app)
        self.assertIn("${API_BASE}/subtitles/worklist/reset-retry", self.app)

    def test_worklist_order_and_initial_collapse(self) -> None:
        section_ids = (
            'id="logs-section"',
            'id="media-section"',
            'id="ignored-section"',
            'id="worklist-section"',
            'id="downloaded-inventory-section"',
        )
        positions = [self.html.index(marker) for marker in section_ids]
        self.assertEqual(sorted(positions), positions)
        self.assertIn('class="card mt-lg collapsible-section collapsed" id="worklist-section"', self.html)
        heading = self.html.split('id="worklist-section"', 1)[1].split('id="worklist-content"', 1)[0]
        self.assertNotIn("Required subtitle languages", heading)
        worklist = self.html.split('id="worklist-content"', 1)[1].split('id="downloaded-inventory-section"', 1)[0]
        self.assertNotIn("Required subtitle languages", worklist)
        help_tab = self.html.split('id="help-tab"', 1)[1].split('id="about-tab"', 1)[0]
        self.assertIn("Missing / Upgrade", help_tab)
        self.assertIn('data-action="open-worklist"', help_tab)
        self.assertIn("hides categories with no targets", help_tab)
        rows = ('class="filter-bar mt-md"', 'id="worklist-select-all"', 'id="worklist-download-selected"',
                'data-action="toggle-worklist-breakdown"', 'id="worklist-facets"', 'class="worklist-table-wrap"',
                'id="worklist-page-info"', 'id="worklist-page-size"', 'id="worklist-next"')
        positions = [worklist.index(marker) for marker in rows]
        self.assertEqual(sorted(positions), positions)

    def test_mobile_worklist_has_stacked_rows_and_tap_targets(self) -> None:
        self.assertIn("@media (max-width: 390px)", self.styles)
        self.assertIn(".worklist-table td::before", self.styles)
        self.assertIn(".worklist-table td:nth-child(n)", self.styles)
        self.assertIn("min-height: 44px", self.styles)
        self.assertIn(".worklist-row-actions", self.styles)
        self.assertIn(".dashboard-pagination-controls", self.styles)
        self.assertIn(".worklist-facet-badge", self.styles)
        self.assertIn(".worklist-status-message:empty", self.styles)
        mobile_actions = self.styles.rsplit(".worklist-row-actions {", 1)[1].split("}", 1)[0]
        self.assertIn("flex-direction: row;", mobile_actions)
        self.assertIn("flex-wrap: wrap;", mobile_actions)
        mobile_path = self.styles.rsplit(".worklist-media-secondary .worklist-path {", 1)[1].split("}", 1)[0]
        self.assertIn("flex: 0 1 auto;", mobile_path)
        self.assertIn("width: 100%;", mobile_path)
        self.assertNotIn("body.mobile-lite-active #dashboard-tab #worklist-section", self.styles)

    @unittest.skipUnless(shutil.which("node"), "Node.js runtime is required for frontend behavior regressions")
    def test_worklist_selection_stale_refresh_and_reset_runtime(self) -> None:
        result = subprocess.run(
            ["node", str(ROOT / "tests" / "frontend_stage3_runtime.mjs")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("frontend_stage3_runtime: ok", result.stdout)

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
