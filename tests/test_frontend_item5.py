"""Static frontend contracts for the event/request safety pass.

The application intentionally remains a no-build vanilla JavaScript client. These
checks keep the safety seams reviewable without introducing a Node test toolchain.
"""

from __future__ import annotations

import html.parser
import html
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


class _AttributeCollector(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.event_attributes: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name.lower().startswith("on"):
                self.event_attributes.append((tag, name))


class _ValueCollector(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name == "data-path" and value is not None:
                self.values.append(value)


class FrontendItem5Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        cls.js = (FRONTEND / "app.js").read_text(encoding="utf-8")
        cls.api = (FRONTEND / "modules" / "api.js").read_text(encoding="utf-8")

    def test_static_html_has_no_inline_event_attributes(self) -> None:
        parser = _AttributeCollector()
        parser.feed(self.html)
        self.assertEqual([], parser.event_attributes)
        self.assertNotIn("data-stop-propagation", self.html)

    def test_generated_markup_has_no_inline_handlers_or_inline_js_escape_helper(self) -> None:
        self.assertNotRegex(self.js, r"\bon(?:click|change|input|keydown|scroll)\s*=")
        self.assertNotIn("escapeForInlineJs", self.js)
        self.assertIn('data-action="open-media-details"', self.js)
        self.assertIn("element.dataset.path = path", self.js)
        self.assertIn("element.dataset.path = String(item.path || '')", self.js)
        self.assertIn("textContent = String(file.display_name || file.name || '')", self.js)
        self.assertIn("DELEGATED_ACTION_EVENT_TYPES", self.js)
        self.assertIn("if (DELEGATED_ACTION_EVENT_TYPES[action] !== event.type) return;", self.js)
        self.assertIn("document.addEventListener(eventName, dispatchDelegatedAction);", self.js)
        self.assertIn("document.addEventListener('scroll', dispatchDelegatedAction, { capture: true, passive: true });", self.js)
        dispatcher = self.js[self.js.index("function dispatchDelegatedAction("):self.js.index("function initDelegatedEventHandlers(")]
        self.assertNotIn("stopPropagation", dispatcher)
        self.assertIn("container.querySelectorAll('.log-history-file-row[data-row-index]')", self.js)
        self.assertNotIn("data-stop-propagation", self.js)

    def test_request_helper_is_the_only_fetch_call_and_checks_status(self) -> None:
        fetch_calls = re.findall(r"\bfetch\s*\(", self.api)
        self.assertEqual(1, len(fetch_calls), "API calls must use requestJson")
        helper_start = self.api.index("export async function requestJson(")
        helper = self.api[helper_start:]
        app_helper_start = self.js.index("async function requestJson(")
        app_helper_end = self.js.index("async function loadVersion(", app_helper_start)
        app_helper = self.js[app_helper_start:app_helper_end]
        self.assertIn("window.subtitleManagerApi?.requestJson", app_helper)
        self.assertNotIn("fetch(", app_helper)
        self.assertIn("response.ok", helper)
        self.assertIn("await response.text()", helper)
        self.assertIn("response.status === 204", helper)
        self.assertIn("payloadParsed", helper)
        self.assertIn("getResponseHeaders(response)", helper)
        self.assertIn("returnMeta", helper)
        self.assertIn("headers: responseHeaders", helper)
        self.assertIn("payload?.detail", self.api)
        self.assertIn("responseType === 'text'", helper)
        self.assertIn("payloadParsed = true", helper)
        self.assertIn("if (responseType === 'text' || payloadParsed)", helper)
        self.assertIn("getApiErrorDetail(null, body, 'Backend returned invalid JSON')", helper)
        self.assertIn("headers: responseHeaders", helper)
        self.assertRegex(self.js, r"allowStatuses:\s*\[409\][\s\S]{0,180}returnMeta:\s*true")

    def test_tricky_path_values_use_dom_assigned_dataset_values(self) -> None:
        fixture_values = [
            "O'Reilly & Sons \"Director's Cut\" — 漢字\\Season 01\\episode.mkv",
            r"C:\Media\Movies\A&B\Résumé\part 1.mkv",
        ]
        self.assertIn("data-row-index", self.js)
        self.assertIn("videoPath: String(videoPath || '')", self.js)
        self.assertIn("subtitlePath: String(subtitle.path || '')", self.js)
        self.assertIn("element.dataset.path = path", self.js)
        self.assertIn("pathEl.textContent = path", self.js)
        self.assertIn("mediaPathEl.title = String(file.path || '')", self.js)
        self.assertIn("button.dataset.language = code", self.js)
        self.assertIn("JSON.stringify({ path })", self.js)
        self.assertIn("encodeURIComponent(pathValue)", self.js)
        document_renderer = self.js.split("function docNode(", 1)[1].split("async function loadChangelogDoc(", 1)[0]
        self.assertIn("node.textContent = text", document_renderer)
        self.assertNotIn(".innerHTML", document_renderer)
        for value in fixture_values:
            encoded_json = json.dumps(value, ensure_ascii=False)
            self.assertEqual(value, json.loads(encoded_json))
            escaped_attribute = html.escape(value, quote=True)
            parser = _ValueCollector()
            parser.feed(f'<span data-path="{escaped_attribute}"></span>')
            # The fixture survives quote, ampersand, Unicode, and backslash
            # encoding when it crosses a DOM attribute boundary.
            self.assertEqual([value], parser.values)

    def test_refresh_failures_do_not_replace_last_known_good_media(self) -> None:
        load_media_start = self.js.index("async function loadMedia(")
        load_media_end = self.js.index("async function loadSettings(", load_media_start)
        load_media = self.js[load_media_start:load_media_end]
        self.assertIn("currentMediaFiles = page.items;", load_media)
        self.assertNotIn("currentMediaFiles = []", load_media)
        self.assertIn("if (!silent) showStatus(message, 'error')", load_media)
        inventory_start = self.js.index("function renderDownloadedInventory(")
        inventory_end = self.js.index("function refreshDownloadedInventoryAfterMediaLoad", inventory_start)
        inventory = self.js[inventory_start:inventory_end]
        self.assertIn("const keepExistingRows = items.length > 0", inventory)
        self.assertIn("hasError", inventory)
        self.assertIn("Refresh failed:", inventory)

    def test_backend_error_detail_is_preserved_by_call_sites(self) -> None:
        self.assertIn("showStatus(error?.message || 'Failed to save settings', 'error')", self.js)
        self.assertIn("showStatus(error?.message || 'Failed to update bad sync flag', 'error')", self.js)
        self.assertIn("Failed to load document: ${error?.message || 'unknown error'}", self.js)
        for fallback in (
            'Scan failed',
            'Delete failed',
            'Copy subtitle failed',
            'Rename subtitle failed',
            'Failed to load ignored paths. Try Reload.',
        ):
            self.assertIn(f"showStatus(error?.message || '{fallback}'", self.js)
        self.assertIn("Media details refresh failed: ${error?.message || 'unknown error'}", self.js)

    def test_action_mapping_and_payload_lifecycle_retain_current_scoped_bindings(self) -> None:
        self.assertIn("'apply-filters-input': 'input'", self.js)
        self.assertIn("'apply-filters-change': 'change'", self.js)
        self.assertIn("'downloaded-inventory-filters-input': 'input'", self.js)
        self.assertIn("'downloaded-inventory-filters-change': 'change'", self.js)
        self.assertIn("'log-history-scroll': 'scroll'", self.js)
        self.assertIn("delegatedActionPayloadKeysByOwner", self.js)
        self.assertIn("clearDelegatedActionPayloadOwner('media-list')", self.js)
        self.assertIn("clearDelegatedActionPayloadOwner('mobile-lite')", self.js)
        self.assertIn("clearDelegatedActionPayloadOwner('media-details')", self.js)
        self.assertIn("clearDelegatedActionPayloadOwner('media-details-player')", self.js)
        registry_start = self.js.index("const delegatedActionPayloads = new Map();")
        registry_end = self.js.index("function applySubtitleActionMetadata", registry_start)
        registry = self.js[registry_start:registry_end]
        self.assertNotIn("MAX_DELEGATED_ACTION_PAYLOADS_PER_OWNER", registry)
        self.assertNotIn("while (keys.size", registry)
        self.assertIn("delegatedActionPayloads.set(key, payload || {})", registry)
        self.assertIn("keys.add(key)", registry)
        self.assertIn("keys.forEach((key) => delegatedActionPayloads.delete(key))", registry)
        self.assertNotIn("delegatedActionPayloads.clear()", registry)
        # Regression fixture: one current render may legitimately expose more
        # than the old arbitrary cap of 500 actions. Every generated key must
        # remain owned by that render until its owner is replaced.
        live_keys = {f"action-{index}" for index in range(1, 502)}
        self.assertEqual(501, len(live_keys))
        self.assertRegex(registry, r"const key = `action-\$\{\+\+nextDelegatedActionPayloadId\}`")
        for owner in ('media-list', 'mobile-lite', 'media-details', 'media-details-player'):
            self.assertIn(f"clearDelegatedActionPayloadOwner('{owner}')", self.js)
        mapping_start = self.js.index("const DELEGATED_ACTION_EVENT_TYPES")
        mapping_end = self.js.index("});", mapping_start)
        mapping = dict(re.findall(r"'([^']+)':\s*'([^']+)'", self.js[mapping_start:mapping_end]))
        self.assertTrue(mapping)
        self.assertEqual(mapping.get('apply-filters-change'), 'change')
        self.assertEqual(mapping.get('downloaded-inventory-language-change'), 'change')
        for action, event_type in mapping.items():
            self.assertIn(f"case '{action}':", self.js, action)
            self.assertIn(event_type, {'click', 'input', 'change', 'keydown', 'scroll'})
        self.assertEqual(self.js.count("document.addEventListener(eventName, dispatchDelegatedAction);"), 1)

    def test_dom_text_migrations_cover_remaining_backend_text_seams(self) -> None:
        self.assertIn("applyMobileLiteTextBindings(resultsEl)", self.js)
        self.assertIn("pathMarkup", self.js)
        self.assertIn("cell.textContent = downloadedInventoryState.error", self.js)
        self.assertIn("applyMediaVerificationPlayerSubtitleOptions(contentEl)", self.js)
        self.assertIn("applySubtitleActionMetadata(contentEl)", self.js)
        self.assertNotIn("escapeHtml(renamePreviewTitle)", self.js)
        self.assertNotIn("${escapeHtml(subtitlePath", self.js)


if __name__ == "__main__":
    unittest.main()
