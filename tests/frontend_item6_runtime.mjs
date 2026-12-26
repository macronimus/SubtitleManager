import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {
    createMediaFeatureState,
    createPendingBatchController
} from '../frontend/modules/media-state.js';
import { createModalManager } from '../frontend/modules/modal.js';
import { createLogFeatureState } from '../frontend/modules/logs.js';
import {
    createProviderTestRunCoordinator,
    createSettingsFeatureState
} from '../frontend/modules/settings.js';
import {
    buildVerificationCompatibilityHint,
    createRequestSequenceGuard,
    createVerificationPlayerState,
    mountMediaDetailsMarkup
} from '../frontend/modules/verification-player.js';

class FakeClassList {
    constructor(...values) { this.values = new Set(values); }
    add(...values) { values.forEach((value) => this.values.add(value)); }
    remove(...values) { values.forEach((value) => this.values.delete(value)); }
    contains(value) { return this.values.has(value); }
}

class AppLanguageElement {
    constructor() {
        this.dataset = {};
        this.children = [];
        this.attributes = new Map();
        this._textContent = '';
        this.title = '';
        this.value = '';
    }
    get textContent() {
        return this.children.length
            ? this.children.map((child) => child.textContent).join('')
            : this._textContent;
    }
    set textContent(value) {
        this._textContent = String(value ?? '');
        if (!this._textContent) this.children = [];
    }
    appendChild(child) {
        this._textContent = '';
        this.children.push(child);
        return child;
    }
    replaceChildren(...children) {
        this._textContent = '';
        this.children = children;
    }
    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name.startsWith('data-')) {
            const key = name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
            this.dataset[key] = String(value);
        }
    }
    querySelector(selector) {
        return selector === '[data-provider-language-value]' ? this.providerLanguageValue || null : null;
    }
}

class FakeElement {
    constructor(doc, { id = '', classes = [], focusable = true } = {}) {
        this.ownerDocument = doc;
        this.id = id;
        this.classList = new FakeClassList(...classes);
        this.style = { zIndex: '', removeProperty: (name) => { if (name === 'z-index') this.style.zIndex = ''; } };
        this.attributes = new Map(id ? [['id', id]] : []);
        this.dataset = {};
        this.children = [];
        this.offsetParent = focusable ? {} : null;
        this.disabled = false;
        this.isConnected = true;
        this.focusCount = 0;
    }
    append(...children) { children.forEach((child) => this.children.push(child)); }
    contains(element) { return element === this || this.children.some((child) => child === element || child.contains?.(element)); }
    closest(selector) {
        if (selector.includes('[data-action]') || selector.includes('[id]')) return this;
        return null;
    }
    focus() { this.focusCount += 1; this.ownerDocument.activeElement = this; }
    getAttribute(name) { return this.attributes.get(name) ?? null; }
    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name.startsWith('data-')) {
            const key = name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
            this.dataset[key] = String(value);
        }
    }
    removeAttribute(name) { this.attributes.delete(name); }
    hasAttribute(name) { return this.attributes.has(name); }
    querySelector(selector) {
        if (selector === '[data-modal-initial-focus]') return this.initialFocus || null;
        if (selector.startsWith('#')) return this.children.find((child) => child.id === selector.slice(1)) || null;
        return null;
    }
    querySelectorAll(selector) {
        if (selector.includes('button') || selector.includes('[href]') || selector.includes('input')) return this.focusables || [];
        return [];
    }
}

class FakeDocument {
    constructor() {
        this.body = new FakeElement(this, { id: 'body', focusable: true });
        this.activeElement = this.body;
        this.modalOverlays = [];
        this.launchers = [];
        this.listeners = new Map();
    }
    addEventListener(type, callback) { this.listeners.set(type, callback); }
    dispatch(type, event) { this.listeners.get(type)?.(event); }
    getElementById(id) { return this.modalOverlays.find((modal) => modal.id === id) || null; }
    querySelectorAll(selector) {
        if (selector === '.modal-overlay') return this.modalOverlays;
        if (selector === '[data-action], [id]') return this.launchers;
        return [];
    }
    querySelector() { return null; }
}

const view = {
    Element: FakeElement,
    HTMLElement: FakeElement,
    HTMLInputElement: class extends FakeElement {},
    HTMLTextAreaElement: class extends FakeElement {},
    HTMLSelectElement: class extends FakeElement {},
    getComputedStyle: () => ({ zIndex: '2000' })
};

// Per-item pending transitions remain independent and can complete in either
// order, which is the state contract used by bulk success/failure flows.
const media = createMediaFeatureState();
let pendingRenders = 0;
const batchController = createPendingBatchController(media, () => { pendingRenders += 1; });
const tokens = media.beginPendingBatch(['/a.mkv', '/b.mkv', '/a.mkv'], 'download');
assert.equal(tokens.length, 3);
assert.equal(media.pendingCount('/a.mkv'), 2);
assert.equal(media.pendingCount('/b.mkv'), 1);
media.completePending(tokens[1]);
assert.equal(media.isPending('/a.mkv'), true);
assert.equal(media.isPending('/b.mkv'), false);
media.completePending(tokens[2]);
assert.equal(media.pendingCount('/a.mkv'), 1);
media.completePending(tokens[0]);
assert.equal(media.isPending('/a.mkv'), false);
const boundedTokens = batchController.begin(['/c.mkv', '/d.mkv'], 'download');
batchController.complete(boundedTokens);
assert.equal(pendingRenders, 2, 'batch rendering must happen once at begin and once at completion');

// Query construction, pagination, merge, and reset remain one log feature
// transition so the DOM layer does not reproduce cursor/loaded-file rules.
const logs = createLogFeatureState(['app', 'api'], 2);
logs.restoreFilter({ level: 'ERROR', domains: ['api'], query: 'timeout' });
logs.beginBackendSearch('timeout', 2);
assert.equal(logs.beginHistoryPage({ reset: true }), true);
const historyQuery = logs.buildHistoryQuery({
    selectedDomains: logs.selectedDomains(),
    allDomains: ['app', 'api'],
    loadedFileIds: logs.selectedHistoryFileIds(),
    reset: true
});
assert.equal(historyQuery.get('level'), 'ERROR');
assert.equal(historyQuery.get('domains'), 'api');
assert.equal(historyQuery.get('query'), 'timeout');
logs.mergeHistoryPage({
    entries: [{ timestamp: '2026-01-01T00:00:00Z', level: 'ERROR', message: 'old' }],
    next_cursor: 'cursor-1',
    has_more: true,
    loaded_file_ids: ['app.log', '2026-01.log'],
    total_match_count: 1
}, { reset: true });
logs.finishHistoryPage();
assert.deepEqual(logs.selectedHistoryFileIds(), ['app.log', '2026-01.log']);
assert.equal(logs.history.entries[0].message, 'old');
assert.equal(logs.beginHistoryPage(), true);
logs.mergeHistoryPage({
    entries: [{ timestamp: '2025-12-31T23:59:00Z', level: 'ERROR', message: 'older' }],
    next_cursor: null,
    has_more: false
});
logs.finishHistoryPage();
assert.deepEqual(logs.history.entries.map((entry) => entry.message), ['older', 'old']);
logs.resetHistoryForOpen('');
assert.deepEqual(logs.history.entries, []);
assert.equal(logs.history.hasMore, true);

// The latest media/details response owns the render; older responses are
// ignored even when they resolve later.
const requests = createRequestSequenceGuard();
const older = requests.next();
const newer = requests.next();
assert.equal(requests.isCurrent(older), false);
assert.equal(requests.isCurrent(newer), true);

// A modal keeps focus inside after its original initial control is disabled
// or a rerender leaves focus on an outside node.
const doc = new FakeDocument();
const launcher = new FakeElement(doc, { id: 'open-details' });
launcher.setAttribute('data-action', 'open-media-details');
launcher.setAttribute('data-path', '/a.mkv');
doc.launchers = [launcher];
const modal = new FakeElement(doc, { id: 'media-details-modal', classes: ['modal-overlay', 'hidden'] });
const initial = new FakeElement(doc);
const fallback = new FakeElement(doc);
modal.initialFocus = initial;
modal.focusables = [initial, fallback];
modal.append(initial, fallback);
doc.modalOverlays = [modal];
const manager = createModalManager(view, doc);
manager.attach();
doc.activeElement = launcher;
manager.open(modal);
assert.equal(doc.activeElement, initial);
initial.disabled = true;
doc.activeElement = launcher;
manager.repairFocus();
assert.equal(doc.activeElement, fallback);
doc.activeElement = launcher;
const tabEvent = { key: 'Tab', shiftKey: false, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
doc.dispatch('keydown', tabEvent);
assert.equal(doc.activeElement, fallback);
assert.equal(tabEvent.defaultPrevented, true);
launcher.isConnected = false;
const replacement = new FakeElement(doc, { id: 'open-details-replacement' });
replacement.setAttribute('data-action', 'open-media-details');
replacement.setAttribute('data-path', '/a.mkv');
doc.launchers = [replacement];
manager.close(modal);
assert.equal(doc.activeElement, replacement);

// An authoritative details refresh hydrates the section in place. The old
// video remains mounted, so its playback state survives metadata/control
// updates without remove-and-reinsert choreography.
const mountedVideo = { currentTime: 42, paused: false, dataset: { mediaPath: '/a.mkv' } };
const replacementVideo = { currentTime: 0, paused: true, dataset: { mediaPath: '/a.mkv' } };
const mountedSelect = { replaceWith(node) { this.replacedWith = node; } };
const replacementSelect = { value: '/a.en.srt' };
const mountedActions = {
    childNodes: ['old-action'],
    replaceChildren(...nodes) { this.childNodes = nodes; }
};
const replacementActions = { childNodes: ['new-action'] };
const mountedPanel = { className: 'media-verification-player-panel hidden' };
const replacementPanel = { className: 'media-verification-player-panel' };
const mountedHint = { textContent: 'old hint' };
const replacementHint = { textContent: 'new hint' };
const mountedHeading = { textContent: 'old heading' };
const replacementHeading = { textContent: 'new heading' };
const mountedToolbarText = { textContent: 'old tracks' };
const replacementToolbarText = { textContent: '', dataset: { textBinding: 'tracks-binding' } };
const playerTextBindings = new Map([
    ['tracks-binding', 'External tracks: 2 subtitle files'],
    ['hint-binding', 'new hint']
]);
const hydratePlayerTemplateTextBindings = (root) => {
    [root.querySelector('.media-verification-player-toolbar [data-text-binding]'), root.querySelector('#media-verification-player-hint')]
        .forEach((element) => {
            const binding = playerTextBindings.get(element?.dataset?.textBinding);
            if (binding != null) element.textContent = binding;
        });
};
replacementHint.dataset = { textBinding: 'hint-binding' };
const section = (video, heading, toolbarText, panel, select, actions, hint) => ({
    querySelector(selector) {
        return {
            '#media-verification-player-video': video,
            h4: heading,
            '.media-verification-player-toolbar [data-text-binding]': toolbarText,
            '#btn-media-verification-player-toggle': { textContent: 'Open Player' },
            '#media-verification-player-panel': panel,
            '#media-verification-subtitle-select': select,
            '#media-verification-player-actions': actions,
            '#media-verification-player-hint': hint
        }[selector] || null;
    }
});
const existingSection = section(mountedVideo, mountedHeading, mountedToolbarText, mountedPanel, mountedSelect, mountedActions, mountedHint);
const nextSection = section(replacementVideo, replacementHeading, replacementToolbarText, replacementPanel, replacementSelect, replacementActions, replacementHint);
const detailsDocument = {
    createElement() {
        return {
            children: [nextSection],
            querySelector(selector) { return nextSection.querySelector(selector); }
        };
    }
};
const detailsContent = {
    ownerDocument: detailsDocument,
    children: [existingSection],
    querySelector(selector) { return existingSection.querySelector(selector); }
};
assert.equal(mountMediaDetailsMarkup(detailsContent, '<details>', {
    hydrateTemplate: hydratePlayerTemplateTextBindings
}), true);
assert.equal(existingSection.querySelector('#media-verification-player-video'), mountedVideo);
assert.equal(mountedVideo.currentTime, 42);
assert.equal(mountedVideo.paused, false);
assert.equal(mountedPanel.className, 'media-verification-player-panel');
assert.equal(mountedSelect.replacedWith, replacementSelect);
assert.deepEqual(mountedActions.childNodes, ['new-action']);
assert.equal(mountedToolbarText.textContent, 'External tracks: 2 subtitle files');
assert.equal(mountedHint.textContent, 'new hint');

const player = createVerificationPlayerState('/a.mkv');
assert.equal(player.toggleOpen(), true);
player.setSelectedSubtitle('/a.en.srt');
assert.equal(player.selectedSubtitlePath, '/a.en.srt');
player.reconcileInventory({
    mediaPath: '/a.mkv',
    subtitleInventory: [
        { source: 'local', path: '/a.en.srt', language: 'en' },
        { source: 'embedded', path: '/a.embedded.srt', language: 'en' }
    ],
    compatibility: buildVerificationCompatibilityHint('/a.mkv', 'h264', 'aac')
});
assert.equal(player.subtitleEntries.length, 1);
assert.equal(player.selectedEntry().path, '/a.en.srt');
const playerDocument = { createElement() { return { addEventListener() {} }; } };
const mountedPlayerVideo = {
    ownerDocument: playerDocument,
    dataset: { mediaPath: '/a.mkv', subtitlePath: '/a.en.srt' },
    currentSrc: 'https://example.test/media/stream?path=%2Fa.mkv',
    currentTime: 42,
    paused: false,
    ended: false,
    src: 'https://example.test/media/stream?path=%2Fa.mkv',
    querySelector(selector) {
        return selector === 'source' ? { src: this.currentSrc } : null;
    },
    querySelectorAll() { return []; },
    loadCount: 0,
    load() { this.loadCount += 1; },
    addEventListener() {}
};
const syncResult = player.syncVideoSource(mountedPlayerVideo, {
    sourceUrl: () => '/media/stream?path=%2Fa.mkv',
    trackUrl: () => '/media/subtitles/vtt',
    baseUrl: 'https://example.test/app'
});
assert.equal(syncResult.changed, false);
assert.equal(mountedPlayerVideo.loadCount, 0);
assert.equal(mountedPlayerVideo.currentTime, 42);
assert.equal(mountedPlayerVideo.paused, false);
const mediaEvents = {};
const changingVideo = {
    ownerDocument: {
        createElement() { return { addEventListener() {} }; }
    },
    dataset: { mediaPath: '/old.mkv', subtitlePath: '/a.en.srt' },
    currentSrc: 'https://example.test/media/stream?path=%2Fold.mkv',
    src: 'https://example.test/media/stream?path=%2Fold.mkv',
    currentTime: 42,
    duration: 120,
    paused: false,
    ended: false,
    children: [],
    querySelector(selector) {
        return selector === 'source' ? this.children.find((child) => child.tagName === 'source') || null : null;
    },
    querySelectorAll(selector) { return selector === 'track' ? this.children.filter((child) => child.tagName === 'track') : []; },
    replaceChildren(...nodes) { this.children = nodes; },
    appendChild(node) { this.children.push(node); },
    loadCount: 0,
    load() { this.loadCount += 1; },
    addEventListener(type, callback) { mediaEvents[type] = callback; },
    playCount: 0,
    play() { this.playCount += 1; return Promise.resolve(); }
};
const changedResult = player.syncVideoSource(changingVideo, {
    sourceUrl: (path) => `/media/stream?path=${encodeURIComponent(path)}`,
    trackUrl: () => '/media/subtitles/vtt',
    baseUrl: 'https://example.test/app'
});
assert.equal(changedResult.sourceChanged, true);
mediaEvents.loadedmetadata();
await Promise.resolve();
assert.equal(changingVideo.currentTime, 42);
assert.equal(changingVideo.paused, false);
assert.equal(changingVideo.playCount, 1);

// Applying a saved settings object that is already the feature's owned
// object is a no-op; it must not erase the source before copying it.
const settingsFeature = createSettingsFeatureState();
settingsFeature.replaceSettings({ languages: ['en'], providers: ['opensubtitles'] });
settingsFeature.replaceSettings(settingsFeature.settings);
assert.deepEqual(settingsFeature.settings, {
    languages: ['en'],
    providers: ['opensubtitles'],
    provider_credentials: {}
});
await settingsFeature.loadProviderCatalog(async () => ({
    available: ['OpenSubtitles', 'opensubtitles'],
    enabled: ['OpenSubtitles'],
    requires_credentials: { OpenSubtitles: ['ApiKey'] },
    supported_languages: { OpenSubtitles: ['en', 'sl'], addic7ed: null }
}));
assert.deepEqual(settingsFeature.providerCatalog.available, ['opensubtitles']);
assert.deepEqual(settingsFeature.providerCatalog.requires_credentials, { opensubtitles: ['apikey'] });
assert.deepEqual(settingsFeature.providerCatalog.supported_languages, { opensubtitles: ['en', 'sl'], addic7ed: null });
assert.deepEqual(settingsFeature.selectedProviders(), ['opensubtitles']);
assert.equal(settingsFeature.statusForProvider('unknown', false).status, 'disabled');

// Provider language labels use the current draft input and update their own
// nodes in place so their identity remains stable.
const languageInput = new AppLanguageElement();
const languageNode = new AppLanguageElement();
languageNode.dataset.providerLanguage = 'fake';
const languageMetric = new AppLanguageElement();
languageMetric.dataset.providerLanguageMetric = 'fake';
const languageMetricValue = new AppLanguageElement();
languageMetricValue.dataset.providerLanguage = 'fake';
languageMetricValue.dataset.providerLanguageValue = '1';
languageMetric.providerLanguageValue = languageMetricValue;
const appDocument = {
    documentElement: { dataset: {} },
    body: {},
    addEventListener() {},
    createElement() { return new AppLanguageElement(); },
    getElementById(id) { return id === 'languages' ? languageInput : null; },
    querySelectorAll(selector) {
        if (selector === '#provider-catalog-list .provider-languages') return [languageNode, languageMetricValue];
        if (selector === '#provider-catalog-list [data-provider-language-metric]') return [languageMetric];
        return [];
    }
};
const appContext = vm.createContext({
    console,
    document: appDocument,
    window: { addEventListener() {}, subtitleManagerFeatureFactories: null },
    HTMLElement: AppLanguageElement,
    Element: AppLanguageElement,
    HTMLInputElement: AppLanguageElement,
    HTMLButtonElement: AppLanguageElement,
    navigator: { platform: 'Linux' },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval
});
vm.runInContext(fs.readFileSync(new URL('../frontend/app.js', import.meta.url), 'utf8'), appContext);
vm.runInContext(`
    settingsFeatureState = {
        normalizeProviderToken(value) { return String(value || '').trim().toLowerCase(); },
        normalizeProviderLanguageList(values) {
            const normalized = [];
            for (const value of Array.isArray(values) ? values : []) {
                const raw = String(value || '').trim();
                if (raw && !normalized.some((item) => item.toLowerCase() === raw.toLowerCase())) normalized.push(raw);
            }
            return normalized;
        }
    };
    providerCatalogState = { supported_languages: { fake: [' EN ', 'pt-br'] } };
`, appContext);
languageInput.value = ' en, SL, en , pt, pt-BR ';
assert.equal(
    vm.runInContext("providerLanguageLabel('fake')", appContext),
    'EN: Supported · SL: Not supported · PT: Not supported · PT-BR: Supported'
);
vm.runInContext("providerCatalogState = { supported_languages: { fake: null } }", appContext);
assert.equal(vm.runInContext("providerLanguageLabel('fake')", appContext), 'EN: Unknown · SL: Unknown · PT: Unknown · PT-BR: Unknown');
vm.runInContext("providerCatalogState = { supported_languages: { fake: [] } }", appContext);
assert.equal(vm.runInContext("providerLanguageLabel('fake')", appContext), 'EN: Not supported · SL: Not supported · PT: Not supported · PT-BR: Not supported');
vm.runInContext("providerCatalogState = { supported_languages: {} }", appContext);
assert.equal(vm.runInContext("providerLanguageLabel('fake')", appContext), 'EN: Unknown · SL: Unknown · PT: Unknown · PT-BR: Unknown');
languageInput.value = ' ,  ';
assert.equal(vm.runInContext("providerLanguageLabel('fake')", appContext), 'No languages configured');
languageInput.value = 'en,sl';
vm.runInContext("providerCatalogState = { supported_languages: { fake: ['en'] } }; updateProviderLanguageLabels()", appContext);
assert.equal(languageNode.textContent, 'EN: Supported · SL: Not supported');
assert.equal(languageMetricValue.textContent, 'EN: Supported · SL: Not supported');
const languageNodeIdentity = languageNode;
languageInput.value = 'pt-BR';
vm.runInContext("providerCatalogState = { supported_languages: { fake: ['pt-br'] } }; updateProviderLanguageLabels()", appContext);
assert.equal(languageNode, languageNodeIdentity);
assert.equal(languageNode.textContent, 'PT-BR: Supported');
assert.equal(languageMetricValue.textContent, 'PT-BR: Supported');

// Stage 1 diagnostics use the exact flat v2 counters and explicit error
// classification. The run coordinator keeps a stopped request owned until
// its response releases the operation, so a later dialog cannot take it over.
settingsFeature.setProviderStatus({
    diagnostics_version: 2,
    providers: {
        OpenSubtitles: {
            status: 'error',
            failed: 3,
            last_error: 'credential rejected',
            last_error_kind: 'authentication',
            last_error_stage: 'initialize',
            diagnostics: {
                initialize_attempts: 2,
                initialize_failures: 1,
                search_attempts: 4,
                search_successes: 1,
                search_no_matches: 2,
                search_failures: 1,
                initialize_seconds: 0.4,
                search_seconds: 1.2,
                download_seconds: 0,
                candidate_count: 7,
                rejection_reasons: { bad_sync: 2, negative: -1 },
                saved_count: 2,
                last_error: 'credential rejected',
                last_error_kind: 'authentication',
                last_error_stage: 'initialize'
            }
        }
    }
});
const exactStatus = settingsFeature.statusForProvider('opensubtitles', true);
assert.equal(settingsFeature.providerStatus.diagnostics_version, 2);
assert.equal(exactStatus.failed, 3);
assert.equal(exactStatus.diagnostics.initialize_failures, 1);
assert.equal(exactStatus.diagnostics.search_seconds, 1.2);
assert.equal(exactStatus.diagnostics.rejection_reasons.bad_sync, 2);
assert.equal(exactStatus.diagnostics.rejection_reasons.negative, undefined);
assert.equal(exactStatus.last_error_kind, 'authentication');
assert.equal(exactStatus.last_error_stage, 'initialize');

const providerRuns = createProviderTestRunCoordinator();
const firstProviderRun = providerRuns.begin({ provider: 'opensubtitles' });
assert.ok(firstProviderRun);
assert.equal(providerRuns.begin({ provider: 'addic7ed' }), null);
assert.equal(providerRuns.requestStop(firstProviderRun), true);
assert.equal(firstProviderRun.stopping, true);
assert.equal(providerRuns.current(), firstProviderRun);
assert.equal(providerRuns.release(firstProviderRun), true);
const secondProviderRun = providerRuns.begin({ provider: 'addic7ed' });
assert.notEqual(secondProviderRun, firstProviderRun);
assert.equal(providerRuns.release(firstProviderRun), false);
assert.equal(providerRuns.release(secondProviderRun), true);

console.log('frontend_item6_runtime: ok');
