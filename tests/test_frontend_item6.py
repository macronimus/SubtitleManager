"""Contracts for frontend feature-owned state and modal lifecycle behavior."""

from __future__ import annotations

import unittest
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
MODULES = FRONTEND / "modules"


class FrontendItem6Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = (FRONTEND / "app.js").read_text(encoding="utf-8")
        cls.html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        cls.styles = (FRONTEND / "styles.css").read_text(encoding="utf-8")
        cls.media_state = (MODULES / "media-state.js").read_text(encoding="utf-8")
        cls.modal = (MODULES / "modal.js").read_text(encoding="utf-8")
        cls.bootstrap = (MODULES / "bootstrap.js").read_text(encoding="utf-8")
        cls.player = (MODULES / "verification-player.js").read_text(encoding="utf-8")

    def test_mutations_use_per_item_pending_tokens_without_library_snapshots(self) -> None:
        for forbidden in (
            "cloneMediaFilesSnapshot",
            "restoreMediaFilesSnapshot",
            "applyOptimisticDeleteMutation",
            "applyOptimisticCopyMutation",
            "applyOptimisticRenameMutation",
            "applyOptimisticBadSyncEverywhere",
        ):
            self.assertNotIn(forbidden, self.app)
        self.assertIn("createMediaFeatureState", self.bootstrap)
        self.assertIn("beginPending(path, operation", self.media_state)
        self.assertIn("completePending(token", self.media_state)
        self.assertIn("beginPendingBatch", self.media_state)
        self.assertIn("completePendingBatch", self.media_state)
        self.assertIn("createPendingBatchController", self.media_state)
        self.assertIn("pendingCounts", self.media_state)
        self.assertGreaterEqual(self.app.count("beginMediaItemPending("), 7)
        self.assertGreaterEqual(self.app.count("finishMediaItemPending("), 7)
        self.assertIn("beginMediaItemsPending(paths, 'download')", self.app)
        self.assertIn("finishMediaItemsPending(pendingTokens)", self.app)
        self.assertNotIn("pendingTokens.forEach(finishMediaItemPending)", self.app)
        self.assertIn("await refreshMediaAfterMutation(videoPath", self.app)

    def test_media_requests_ignore_out_of_order_responses(self) -> None:
        load_media = self.app[
            self.app.index("async function loadMedia(") : self.app.index("async function loadSettings(")
        ]
        self.assertIn("nextMediaRequestSequence", load_media)
        self.assertIn("isCurrentMediaRequest(requestSeq)", load_media)
        details = self.app[
            self.app.index("async function fetchAndRenderMediaDetails(") : self.app.index("async function rescanMediaDetailsItem(")
        ]
        self.assertIn("mediaDetailsRequestGuard", details)
        self.assertIn("isCurrent(requestSeq)", details)
        self.assertIn("createRequestSequenceGuard", self.bootstrap)

    def test_feature_state_modules_are_loaded_by_existing_no_build_html(self) -> None:
        self.assertRegex(self.html, r'<script type="module" src="modules/bootstrap\.js\?v=')
        self.assertIn("window.subtitleManagerApi = Object.freeze", self.bootstrap)
        self.assertIn("window.subtitleManagerApi?.requestJson", self.app)
        self.assertIn("createLogFeatureState", self.bootstrap)
        self.assertIn("createSettingsFeatureState", self.bootstrap)
        self.assertIn("createVerificationPlayerState", self.bootstrap)
        self.assertIn("initFeatureStateOwnership();", self.app)
        self.assertIn("logFilterState = logsState.filter", self.app)
        self.assertIn("providerCatalogState = settingsFeatureState.providerCatalog", self.app)

    def test_modal_scroll_lock_preserves_page_scrollbar_space(self) -> None:
        self.assertRegex(self.styles, r"\bhtml\s*\{[^}]*scrollbar-gutter:\s*stable;")
        self.assertRegex(self.styles, r"body\.modal-open\s*\{[^}]*overflow:\s*hidden;")

    def test_modal_manager_owns_registration_escape_focus_and_restoration(self) -> None:
        for token in (
            "register(id, close)",
            "event.key === 'Escape'",
            "event.key !== 'Tab'",
            "focusRestoration",
            "focusInitial",
            "restoreFocus",
            "describeLauncher",
            "resolveLauncher",
            "repairFocus",
            "data-modal-initial-focus",
            "manager.closeTop",
        ):
            self.assertIn(token, self.modal)
        for modal_id in (
            "confirm-modal",
            "provider-test-modal",
            "manual-conflict-modal",
            "subtitle-language-modal",
            "media-details-modal",
            "path-browser-modal",
            "log-history-modal",
        ):
            self.assertIn(f"['{modal_id}',", self.bootstrap)
        self.assertGreaterEqual(self.html.count("data-modal-initial-focus"), 6)
        self.assertNotIn("document.addEventListener('keydown', closeTopModalOnEscape)", self.app)
        self.assertIn(".provider-test-language-options", self.styles)
        self.assertIn("max-height: min(34vh, 280px)", self.styles)
        self.assertIn("#settings-tab .settings-layout-grid", self.styles)
        self.assertIn("grid-template-columns: minmax(0, 1fr) !important;", self.styles)
        self.assertIn("Successful searches", self.app)
        self.assertIn("Provider attempts", self.app)
        self.assertIn("return 'Unknown';", self.app)
        self.assertIn("provider-status-unknown", self.app)

    def test_finish_pending_preserves_details_player_and_feature_modules_have_transitions(self) -> None:
        pending_start = self.app.index("function finishMediaItemPending(")
        pending_end = self.app.index("async function refreshMediaAfterMutation(", pending_start)
        pending = self.app[pending_start:pending_end]
        self.assertIn("renderMediaPendingState", pending)
        self.assertNotIn("mountMediaDetailsContent", pending)
        self.assertIn("await refreshOpenMediaDetailsIfMatching", self.app)
        self.assertNotIn("preserveVerificationVideoElement", self.app)
        self.assertIn("setProviderCatalog", (MODULES / "settings.js").read_text(encoding="utf-8"))
        logs = (MODULES / "logs.js").read_text(encoding="utf-8")
        self.assertIn("buildHistoryQuery", logs)
        self.assertIn("buildLatestQuery", logs)
        self.assertIn("mergeHistoryPage", logs)
        self.assertNotIn("updateFilter", logs)
        self.assertIn("toggleOpen", self.player)
        self.assertIn("reconcileInventory", self.player)
        self.assertIn("syncVideoSource", self.player)
        self.assertIn("updateMountedVerificationPlayerSection", self.player)
        self.assertIn("mountMediaDetailsMarkup", self.player)
        self.assertIn("hydrateTemplate", self.app)
        self.assertNotIn("Object.assign(state", self.player)
        self.assertIn("settingsFeatureState?.replaceSettings", self.app)

    @unittest.skipUnless(shutil.which("node"), "Node.js runtime is required for frontend behavior regressions")
    def test_frontend_item6_runtime_regressions(self) -> None:
        result = subprocess.run(
            ["node", str(ROOT / "tests" / "frontend_item6_runtime.mjs")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("frontend_item6_runtime: ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
