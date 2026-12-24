"""Focused runtime and contract checks for saved search metadata editing."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FrontendStage4Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        cls.styles = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")

    def test_phone_dialog_labels_and_offline_fonts(self) -> None:
        self.assertNotIn("fonts.googleapis.com", self.html)
        self.assertNotIn("fonts.gstatic.com", self.html)
        self.assertIn("labelMediaTableCells(contentEl)", self.app)
        self.assertIn("labelMediaTableCells(tbody.closest('table'))", self.app)
        self.assertIn(".media-details-table td[data-label]::before", self.styles)
        self.assertRegex(self.styles, r"#conflict-preview-content\s*\{[^}]*minmax\(min\(100%, [\d.]+(?:px|rem)\), 1fr\)")

    def test_mobile_inventory_messages_span_the_row_without_a_column_label(self) -> None:
        self.assertRegex(self.styles, r"\.downloaded-inventory-table td\[colspan\]\s*\{[^}]*width: auto")
        self.assertRegex(self.styles, r"\.downloaded-inventory-table td\[colspan\]::before\s*\{\s*content: none")

    def test_search_metadata_markup(self) -> None:
        for marker in (
            "Search metadata",
            "Edit search metadata",
            "Reset to detected",
            "Changes apply to this file in every subtitle language",
            "search_metadata",
            "/media/search-metadata",
            "has_search_override",
        ):
            self.assertIn(marker, self.app)
        self.assertIn("@media (max-width: 390px)", self.styles)
        self.assertIn(".search-metadata-comparison", self.styles)

    @unittest.skipUnless(shutil.which("node"), "Node.js runtime is required for frontend behavior regressions")
    def test_search_metadata_runtime(self) -> None:
        result = subprocess.run(
            ["node", str(ROOT / "tests" / "frontend_stage4_runtime.mjs")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("frontend_stage4_runtime: ok", result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js runtime is required for frontend syntax checks")
    def test_frontend_script_parses(self) -> None:
        result = subprocess.run(
            ["node", "--check", str(ROOT / "frontend" / "app.js")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
