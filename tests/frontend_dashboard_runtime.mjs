import assert from 'node:assert/strict';
import { resolveObjectURL } from 'node:buffer';
import fs from 'node:fs';
import vm from 'node:vm';
import { requestJson } from '../frontend/modules/api.js';
import { coverageGaps, matchSettings, pendingFields } from '../frontend/modules/studio.js';
import { createSettingsFeatureState } from '../frontend/modules/settings.js';
import { createVerificationPlayerState } from '../frontend/modules/verification-player.js';

const source = fs.readFileSync(new URL('../frontend/app.js', import.meta.url), 'utf8');

// The ignored-paths endpoint returns HTTP 200 with zero bytes for an empty list.
assert.equal(await requestJson('data:text/plain,', { responseType: 'text' }), '');
assert.equal(await requestJson('data:application/json,'), null);

class FakeClassList {
    constructor() { this.values = new Set(); }
    add(...values) { values.forEach((value) => this.values.add(value)); }
    remove(...values) { values.forEach((value) => this.values.delete(value)); }
    contains(value) { return this.values.has(value); }
    toggle(value, force) {
        const next = force === undefined ? !this.values.has(value) : !!force;
        if (next) this.values.add(value); else this.values.delete(value);
        return next;
    }
}

class FakeNode {
    constructor(id = '') {
        this.id = id;
        this.children = [];
        this.childNodes = this.children;
        this.dataset = {};
        this.classList = new FakeClassList();
        this.style = { removeProperty() {} };
        this.options = [];
        this.value = '';
        this.validity = { valid: true };
        this.checked = false;
        this.disabled = false;
        this.textContent = '';
        this.innerHTML = '';
    }
    append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }
    appendChild(node) { this.children.push(node); this.childNodes = this.children; return node; }
    replaceChildren(...nodes) { this.children = nodes; this.childNodes = this.children; }
    closest() { return null; }
    matches() { return false; }
    checkValidity() { return true; }
    focus() { this.focused = true; }
    scrollIntoView(options) { this.revealed = options; }
    contains(node) { return this === node; }
    getAttribute(name) { return this.dataset[name.replace('data-', '')]; }
    querySelector() { return null; }
    querySelectorAll() { return []; }
    getBoundingClientRect() { return { height: 300, top: 0, bottom: 300 }; }
    addEventListener() {}
    setAttribute(name, value) { this[name] = String(value); }
    removeAttribute() {}
}

const emptyCounters = () => ({
    eligible_now_count: 0,
    blocked_backoff_count: 0,
    blocked_age_count: 0,
    retired_count: 0,
    pending_total_count: 0
});

const makeSummary = (total, worklistMissing = 4) => ({
    generated_at: '2026-10-04T10:00:00Z',
    stale: false,
    library: {
        total,
        movie: { total: Math.floor(total / 2), has: 8, partial: 3, missing: 1 },
        episode: { total: Math.floor(total / 2), has: 9, partial: 2, missing: 2 },
        video: { total: 0, has: 0, partial: 0, missing: 0 }
    },
    queue: {
        missing_backlog: { ...emptyCounters(), eligible_now_count: 2, pending_total_count: 8 },
        upgrade_candidates: { ...emptyCounters(), eligible_now_count: 1, pending_total_count: 3 },
        combined_pending_total_count: 11
    },
    worklist: { missing: worklistMissing, upgrade: 2, total: worklistMissing + 2 }
});

const makeWorklist = (targetId = 'target-1') => ({
    total: 10,
    offset: 0,
    limit: 50,
    desired_languages: ['en'],
    facets: {
        language: { all: 10, en: 10 },
        status: { eligible: 10 },
        media_type: { movie: 10 },
        kind: { missing: 10, upgrade: 0 }
    },
    operation: { busy: false, reason: null },
    items: [{
        target_id: targetId,
        media_path: '/media/Alpha.mkv',
        media_display_name: 'Alpha',
        media_type: 'movie',
        language: 'en',
        kind: 'missing',
        reason: 'missing_required_language',
        status: 'eligible',
        status_reason: 'eligible_now',
        can_download: true,
        retry: { can_reset: false },
        current_subtitles: []
    }]
});

const deferred = () => {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
};

const waitForTask = () => new Promise((resolve) => setTimeout(resolve, 5));

function createHarness(options = {}) {
    const elements = new Map();
    const getNode = (id) => {
        if (!elements.has(id)) elements.set(id, new FakeNode(id));
        return elements.get(id);
    };
    const document = {
        body: getNode('body'),
        documentElement: getNode('html'),
        hidden: false,
        getElementById: getNode,
        createElement: (tag) => Object.assign(new FakeNode(tag), { tagName: tag.toUpperCase() }),
        createDocumentFragment: () => new FakeNode('fragment'),
        createTextNode: (text) => ({ textContent: text }),
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener() {}
    };
    const rafQueue = [];
    const intervals = new Map();
    const calls = [];
    const summaryResponses = [];
    const logResponses = [];
    const mediaResponses = [];
    const worklistResponses = [];
    const inventoryResponses = [];
    let intervalId = 0;
    let mobileViewport = !!options.mobileViewport;

    const testMedia = [{
        path: '/media/Alpha.mkv',
        type: 'movie',
        display_name: 'Alpha',
        subtitles: [],
        subtitle_languages: [],
        embedded_subtitle_languages: [],
        size: 1024,
        modified_time: 0
    }];
    const testWorklist = makeWorklist();

    const api = async (url, options = {}) => {
        calls.push({ url: String(url), options });
        if (window.testRoutes?.[url]) return window.testRoutes[url](options);
        if (String(url).endsWith('/dashboard/summary')) {
            return summaryResponses.length ? summaryResponses.shift() : makeSummary(40);
        }
        if (String(url).endsWith('/automation/status')) {
            return {
                scan: { enabled: false, running: false },
                download: {
                    enabled: false,
                    running: false,
                    queue_summary: {
                        missing_backlog: { ...emptyCounters(), pending_total_count: 999 },
                        upgrade_candidates: emptyCounters(),
                        combined_pending_total_count: 999
                    }
                }
            };
        }
        if (String(url).endsWith('/media/page') || String(url).endsWith('/media/paths')) {
            assert.equal(options.method, 'POST');
            const query = JSON.parse(options.body);
            const files = mediaResponses.length ? await mediaResponses.shift() : testMedia;
            if (query.purpose === 'missing') return { paths: files.filter(file => !file.has_subtitle).map(file => file.path) };
            if (query.purpose === 'provider') {
                const matches = files.filter(file => file.display_name.includes(query.query));
                const items = matches.slice(query.offset, query.offset + query.limit).map(file => ({ path: file.path, label: file.display_name }));
                return { items, total: matches.length };
            }
            const matching = files.filter(file => file.display_name.toLowerCase().includes(query.query.toLowerCase()));
            if (query.sort === 'name-desc') matching.reverse();
            if (query.purpose === 'filtered') return { paths: matching.map(file => file.path) };
            const { limit, selected_paths = [] } = query;
            const offset = Math.min(query.offset, Math.floor(Math.max(0, matching.length - 1) / limit) * limit);
            return {
                items: matching.slice(offset, offset + limit), offset, limit, total: matching.length,
                type_counts: { movie: files.length }, status_counts: { missing: files.length },
                selected_paths: selected_paths.filter(path => files.some(file => file.path === path)),
                selected_matching: matching.filter(file => selected_paths.includes(file.path)).length
            };
        }
        if (String(url).includes('/subtitles/worklist')) return worklistResponses.length ? worklistResponses.shift() : testWorklist;
        if (String(url).includes('/subtitles/downloaded')) return inventoryResponses.length ? inventoryResponses.shift() : {
            total: 0, offset: 0, limit: 50, has_more: false, items: [], available_languages: []
        };
        if (String(url).endsWith('/ignored/view')) return '';
        if (String(url).includes('/logs')) return logResponses.shift() || [];
        return {};
    };

    const storedValues = new Map(Object.entries({
        logsCollapsed: 'true',
        mediaCollapsed: 'true',
        downloadedInventoryCollapsed: 'true',
        worklistCollapsed: 'true',
        ...(options.storage || {})
    }));
    const localStorage = {
        getItem: (key) => storedValues.has(key) ? storedValues.get(key) : null,
        setItem: (key, value) => storedValues.set(key, String(value)),
        removeItem: (key) => storedValues.delete(key)
    };
    const window = {
        document,
        subtitleManagerApi: { requestJson: api },
        subtitleManagerFeatureFactories: { createSettingsFeatureState },
        getSelection: () => document.selection,
        queueTestLogs: (response) => logResponses.push(response),
        matchMedia: query => ({
            matches: query === '(prefers-reduced-motion: reduce)' ? !!options.reducedMotion : mobileViewport
        }),
        localStorage,
        setTimeout,
        clearTimeout,
        addEventListener() {},
        requestAnimationFrame: (callback) => { rafQueue.push(callback); return rafQueue.length; },
        cancelAnimationFrame() {},
        scrollTo() { this.pageScrolls++; },
        scrollBy() { this.pageScrolls++; },
        pageScrolls: 0,
        innerHeight: 800,
        scrollY: 0
    };
    window.window = window;
    window.testCalls = calls;
    window.testCallCount = (suffix) => calls.filter(({ url }) => url.includes(suffix)).length;
    window.testIntervals = intervals;
    window.testRafQueue = rafQueue;
    window.setTestMobileViewport = (active) => { mobileViewport = active; };
    window.queueTestSummary = (response) => summaryResponses.push(response);
    window.queueTestMedia = (response) => mediaResponses.push(response);
    window.queueTestWorklist = (response) => worklistResponses.push(response);
    window.queueTestInventory = (response) => inventoryResponses.push(response);
    const context = vm.createContext({
        window, document, localStorage,
        getComputedStyle: () => ({ lineHeight: '18px' }),
        Element: FakeNode,
        HTMLElement: FakeNode,
        HTMLButtonElement: FakeNode,
        HTMLInputElement: FakeNode,
        HTMLTextAreaElement: FakeNode,
        HTMLSelectElement: FakeNode,
        console,
        Date,
        Blob, URL, URLSearchParams,
        Set, Map, Promise, Number, String, Array, Object, Math, Intl,
        setTimeout, clearTimeout,
        setInterval: (callback, delay) => {
            const id = ++intervalId;
            intervals.set(id, { callback, delay });
            return id;
        },
        clearInterval: (id) => intervals.delete(id)
    });

    vm.runInContext(`${source}
        logFilterState = { domains: LOG_DOMAINS, query: '' };
        globalThis.dashboardHarness = {
            startScanJob,
            loadVersion, renderDocSections, addPath, removePath, toggleScanPathEnabled, scanSetup, cancelSettingsChanges,
            openPathBrowser, openPathBrowserAt, selectCurrentBrowserPath,
            renderScanOutcomes, setMediaFilters, renderWorklist,
            initFeatureStateOwnership,
            loadSettings,
            saveSettings, recomputeSettingsDirtyState, previewNextRun, syncAutomationRulePreview,
            changedSettingsKeys,
            loadSummary: loadDashboardSummary,
            toggleLogs,
            loadLogs,
            setLogQuery: query => { logFilterState.query = query; },
            showHistory(entries) {
                logHistoryState = { entries, loadedFileIds: ['app.log'], hasMore: true };
                renderLogHistoryViewer();
            },
            setAutoScroll: (enabled) => { autoScrollEnabled = enabled; },
            queueLogs: window.queueTestLogs,
            initProviderSettingsBehavior,
            settingsSnapshot: getSettingsFormSnapshot,
            settingsSectionFor, initTheme, setTheme, toggleTheme, normalizeTheme, localStorage,
            useStudio: (enabled, showChanges = () => {}) => {
                studioSettings = enabled ? { clearSearch() {}, update() {}, setSetupMode() {}, showChanges } : null;
            },
            getSubtitleCoverage,
            updateCoveragePreview,
            worklistReasonLabel,
            loadMedia,
            initFilters,
            applyFilters,
            dispatchDelegatedAction,
            downloadAll,
            renderPlayerOptions(player, root) {
                mediaDetailsModalState = { player };
                applyMediaVerificationPlayerSubtitleOptions(root);
            },
            filterProviderTestLanguages,
            openTest: () => {
                settingsFeatureState = {
                    normalizeProviderToken: value => value,
                    normalizeProviderList: values => values,
                    normalizeProviderLanguageList: values => values,
                };
                availableLanguages = [{ code: 'en', name: 'English' }, { code: 'sl', name: 'Slovenian' }];
                providerCatalogState = { available: ['fake'] };
                ensureLanguageCatalog = async () => {};
                openProviderTestModal('fake');
            },
            onProviderTestQueryInput, closeProviderTestModal, loadProviderTestMedia,
            selectSection: key => {
                for (const id of ['paths', 'providers', 'handling', 'automation', 'health', 'interface']) {
                    settingsSections.set(id, { button: document.getElementById('tab-' + id), panel: document.getElementById('panel-' + id) });
                }
                selectSettingsSection(key);
            },
            captureConfirmation: (answer = false) => {
                confirmAction = async (_, { body }) => { window.confirmation = body; return answer; };
            },
            routes: handlers => { window.testRoutes = handlers; },
            setMediaMode, reloadIgnoreViewer, saveIgnoreViewer, updateIgnoreEditor, removeIgnoreViewerItem, showIgnoredPage,
            toggleExclusionEditor, addExcludedFile,
            loadSubtitleBackups,
            restoreSubtitleBackup,
            previewManualConflict,
            closeConflictPreview,
            applyManualConflictDecisions,
            manualConflictSetDecision,
            clearStatusBarHideTimer,
            confirmation: () => window.confirmation,
            toggleDownloadedInventory,
            checkStatus: checkBackgroundStatus,
            syncPolling: syncBackgroundPolling,
            tick: delay => Array.from(window.testIntervals.values()).find(timer => timer.delay === delay)?.callback(),
            setDownloadActive: active => { activityState.download.active = active; updateActivity(); },
            initDownloadedInventory,
            initWorklist,
            loadWorklist,
            toggleMedia: toggleMediaFiles,
            toggleWorklist,
            initCollapsible,
            initMobileLite,
            syncMobileLiteMode,
            showTab,
            refreshWorklistAfterMediaLoad,
            refreshMediaAfterAutomationCompletion,
            refreshDownloadedInventoryAfterMediaLoad,
            renderMedia: () => renderMediaList(currentMediaFiles),
            updateMobileStats: updateMobileLiteStats,
            refreshMobileResults: refreshMobileLiteResults,
            setMobileQuery: (query) => { mobileLiteState.query = query; },
            setMobileActive: (active) => { mobileLiteState.active = active; },
            setMobileViewport: (active) => window.setTestMobileViewport(active),
            setWorklistQuery: (query) => {
                worklistState.query = String(query || '');
                document.getElementById('worklist-query').value = worklistState.query;
            },
            setIncludeUpgrades: (enabled) => { worklistState.includeUpgrades = !!enabled; },
            getInventoryState: () => downloadedInventoryState,
            setTab: (tab) => { activeTabId = tab; },
            getSummaryState: () => dashboardSummaryState,
            getMediaState: () => mediaLoadState,
            getCurrentMedia: () => currentMediaFiles,
            getWorklistState: () => worklistState,
            getNode: (id) => document.getElementById(id),
            flushFrame: () => window.testRafQueue.shift()?.(),
            queuedFrames: () => window.testRafQueue.length,
            pageScrolls: () => window.pageScrolls,
            queueSummary: (response) => window.queueTestSummary(response),
            queueMedia: (response) => window.queueTestMedia(response),
            queueWorklist: (response) => window.queueTestWorklist(response),
            queueInventory: (response) => window.queueTestInventory(response),
            intervalDelays: () => Array.from(window.testIntervals.values()).map((entry) => entry.delay),
            callCount: (suffix) => window.testCallCount(suffix),
            calls: window.testCalls,
            document
        };
    `, context);

    getNode('worklist-section').classList.add('collapsed');
    context.dashboardHarness.initCollapsible();
    context.dashboardHarness.initDownloadedInventory();
    context.dashboardHarness.initWorklist();
    context.dashboardHarness.initMobileLite();
    return context.dashboardHarness;
}

async function releasePreloadPaint(harness) {
    harness.flushFrame();
    harness.flushFrame();
    await waitForTask();
    await waitForTask();
}

const logs = createHarness({ reducedMotion: true });
logs.syncPolling();
assert.ok(!logs.intervalDelays().includes(3000));
await logs.loadLogs({ force: true });
assert.equal(logs.callCount('/logs'), 0, 'collapsed logs ignore forced refreshes');
const pendingLogs = deferred();
logs.queueLogs(pendingLogs.promise);
logs.toggleLogs();
assert.equal(logs.getNode('logs-section').revealed.behavior, 'instant');
logs.getNode('logs-section').revealed = null;
assert.ok(logs.intervalDelays().includes(3000));
await logs.loadLogs();
assert.equal(logs.callCount('/logs'), 1, 'expansion loads immediately and overlapping polls are skipped');
const viewer = logs.getNode('log-viewer');
const sample = [{ level: 'INFO', domain: 'app', message: 'one' }];
pendingLogs.resolve(sample);
await waitForTask();
const rendered = viewer.children[0];
assert.ok(rendered);
logs.queueLogs(sample);
await logs.loadLogs();
assert.equal(viewer.children[0], rendered, 'identical logs preserve the DOM');
const delayed = deferred();
logs.queueLogs(delayed.promise);
const loading = logs.loadLogs();
logs.document.selection = { anchorNode: viewer, toString: () => 'selected' };
delayed.resolve([{ message: 'two' }]);
await loading;
assert.equal(viewer.children[0], rendered, 'selection made during a request is preserved');
logs.document.selection = null;
logs.setAutoScroll(false);
Object.assign(viewer, { scrollHeight: 450, clientHeight: 100, scrollTop: 70 });
logs.queueLogs([{ message: 'three' }]);
await logs.loadLogs();
assert.notEqual(viewer.children[0], rendered);
assert.equal(viewer.scrollTop, 70);

const downloads = [];
const makeElement = logs.document.createElement;
logs.document.createElement = tag => {
    const node = makeElement(tag);
    if (tag === 'a') node.click = () => downloads.push(resolveObjectURL(node.href));
    return node;
};
const clickDownload = id => {
    const target = logs.getNode(id);
    target.dataset.action = 'download-logs';
    target.closest = () => target;
    logs.dispatchDelegatedAction({ type: 'click', target });
};
const recent = { timestamp_iso: '2026-10-04T10:00:00+02:00', level: 'ERROR', domain: 'scan', message: 'Čas\nDetails' };
logs.setLogQuery('scan');
logs.queueLogs([...sample, recent]);
await logs.loadLogs();
logs.showHistory([{ timestamp: 'older', level: 'INFO', domain: 'scan', message: 'start' }, recent]);
clickDownload('log-viewer-download');
clickDownload('log-history-viewer-download');
const recentText = '[2026-10-04T10:00:00+02:00] ERROR [scan] Čas\nDetails\n';
assert.equal(downloads[0].type, 'text/plain;charset=utf-8');
assert.equal(await downloads[0].text(), recentText);
assert.equal(await downloads[1].text(), '[older] INFO [scan] start\n' + recentText);
logs.queueLogs(sample);
await logs.loadLogs();
assert.equal(logs.getNode('log-viewer-download').disabled, true);
clickDownload('log-viewer-download');
assert.equal(downloads.length, 2, 'empty filters cannot export stale entries');
const redact = logs.getNode('log-history-viewer-redact');
redact.dataset.action = 'redact-log-downloads';
redact.closest = () => redact;
const allLink = new FakeNode();
logs.document.querySelectorAll = selector => selector.includes('a[download]') ? [allLink] : [];
redact.checked = true;
logs.dispatchDelegatedAction({ type: 'change', target: redact });
assert.equal(logs.getNode('log-viewer-redact').checked, true);
assert.equal(allLink.href, '/api/logs/download?redact=true');
logs.routes({ '/api/logs/download/shown': options => {
    assert.equal(JSON.parse(options.body).length, 2);
    return 'masked text';
} });
clickDownload('log-history-viewer-download');
await waitForTask();
assert.equal(await downloads[2].text(), 'masked text');
logs.routes({ '/api/logs/download/shown': () => { throw new Error('redaction failed'); } });
clickDownload('log-history-viewer-download');
await waitForTask();
assert.equal(downloads.length, 3, 'redaction failure must not download original text');
redact.checked = false;
logs.dispatchDelegatedAction({ type: 'change', target: redact });
assert.equal(allLink.href, '/api/logs/download?redact=false');
logs.toggleLogs();
assert.equal(logs.getNode('logs-section').revealed, null, 'polls and collapse do not scroll');
assert.ok(!logs.intervalDelays().includes(3000));

async function openSettings(client, settings, password) {
    client.initFeatureStateOwnership();
    const coverage = { dataset: { coverage: 'external_text' }, defaultChecked: true };
    client.document.querySelectorAll = selector => {
        if (selector === '[data-coverage]') return [coverage];
        if (password && selector.includes('data-provider-credential=')) return [password];
        return [];
    };
    client.routes({ '/api/settings': settings });
    await client.loadSettings();
}

const disclosure = createHarness();
const scanTimeout = disclosure.getNode('scan-timeout-normal-seconds');
const details = new FakeNode();
const savedDisclosure = { effective_path_mode: 'container', scan_timeout_normal_seconds: 60, automation_scan_schedule: '' };
await openSettings(disclosure, () => savedDisclosure);
disclosure.selectSection('automation');
const invalidPanel = disclosure.getNode('panel-paths');
invalidPanel.id = 'settings-panel-paths';
scanTimeout.closest = selector => selector === 'details' ? details : invalidPanel;
scanTimeout.reportValidity = () => { scanTimeout.reported = true; };
scanTimeout.value = '10';
const selectFields = disclosure.document.querySelectorAll;
disclosure.document.querySelectorAll = selector => selector.includes(':invalid') ? [scanTimeout] : selectFields(selector);
disclosure.document.querySelector = selector => selector.includes(':invalid') ? scanTimeout : null;
disclosure.recomputeSettingsDirtyState();
assert.ok(disclosure.getNode('tab-paths').classList.contains('dirty'), 'invalid edit would clamp to baseline');
assert.equal(await disclosure.saveSettings(), false);
assert.ok(!invalidPanel.hidden && details.open && scanTimeout.focused && scanTimeout.reported);
assert.equal(scanTimeout.value, '10', 'show the original invalid value');
assert.equal(disclosure.callCount('/settings'), 1, 'no save request from an invalid draft');
disclosure.routes({
    '/api/settings': ({ body }) => {
        if (body) throw new Error('automation_scan_schedule: at least one schedule token is required when enabled');
        return savedDisclosure;
    },
    '/api/automation/download/preview': () => ({
        items: [{ path: 'Movie.mkv', languages: ['en'], upgrade_languages: ['en'] }],
        eligible_count: 2, limit: 1, requested_languages: ['en'], skipped: { run_limit: 1 }
    })
});
await disclosure.previewNextRun();
assert.match(disclosure.getNode('download-preview').textContent, /Estimate.*saved limit 1.*\n.*1 over the run limit\n1. Movie.mkv.*possible upgrade for en/);
await disclosure.cancelSettingsChanges();
assert.equal(Number(scanTimeout.value), 60);
assert.equal(disclosure.getNode('download-preview').textContent, '');
disclosure.document.querySelector = () => null;
disclosure.document.querySelectorAll = selectFields;
assert.equal(disclosure.getNode('automation-scan-schedule').value, '');
disclosure.getNode('automation-scan-enabled').checked = true;
assert.equal(await disclosure.saveSettings(), false);
assert.ok(!disclosure.getNode('panel-automation').hidden && disclosure.getNode('automation-scan-schedule').focused);
disclosure.clearStatusBarHideTimer();

const docs = createHarness();
const releases = new FakeNode();
const changelog = fs.readFileSync(new URL('../CHANGELOG.md', import.meta.url), 'utf8');
docs.renderDocSections(releases, changelog);
function descendants(node, tag) {
    return (node.children || []).flatMap(child => [
        ...(child.tagName === tag ? [child] : []), ...descendants(child, tag)
    ]);
}
const versions = descendants(releases, 'SUMMARY').filter(node => node.textContent.startsWith('v'));
assert.equal(versions.length, [...changelog.matchAll(/^## \[\d/gm)].length, 'all releases remain accessible');
assert.equal(releases.children[0].open, true);
assert.equal(descendants(releases, 'LI').length, [...changelog.matchAll(/^ *- /gm)].length);
const stack = new FakeNode();
docs.renderDocSections(stack, '## Core Stack\n- **Engine:** [Example](https://example.com/)\n- **Other:** <b>text</b> [unsafe](javascript:alert)');
assert.equal(descendants(stack, 'DL').length, 1);
assert.deepEqual(descendants(stack, 'A').map(node => node.href), ['https://example.com/']);
assert.equal(descendants(stack, 'B').length, 0);
assert.ok(descendants(stack, 'DD')[1].children.includes('<b>text</b> [unsafe](javascript:alert)'));

const theme = createHarness({ storage: { theme: 'reference-stacked-light' } });
const html = theme.document.documentElement;
html.getAttribute = name => html[name];
for (const value of ['light', 'compact-light', 'reference-stacked-light', 'studio-light']) {
    assert.equal(theme.normalizeTheme(value), 'studio-light');
}
for (const value of [null, 'unknown', 'dark', 'compact-dark', 'reference-dark', 'reference-stacked-dark', 'studio-dark']) {
    assert.equal(theme.normalizeTheme(value), 'studio-dark');
}
theme.initTheme();
assert.equal(html['data-theme'], 'studio-light');
assert.equal(theme.localStorage.getItem('theme'), 'studio-light');
theme.setTheme('studio-dark');
theme.toggleTheme();
assert.equal(theme.getNode('theme-select').value, 'studio-light');
theme.toggleTheme();
assert.equal(html['data-theme'], 'studio-dark');
assert.equal(theme.localStorage.getItem('theme'), 'studio-dark');
const age = theme.getNode('automation-retire-min-age-days');
const attempts = theme.getNode('automation-retire-min-attempts');
const rule = theme.getNode('automation-rule-preview');
age.validity = attempts.validity = { valid: true };
age.value = '30';
attempts.value = '8';
theme.syncAutomationRulePreview();
assert.match(rule.textContent, /30 days in the library and 8 attempts per language/);
age.value = '0';
attempts.value = '1';
theme.syncAutomationRulePreview();
assert.match(rule.textContent, /1 attempt per language, regardless of item age/);
age.validity = { valid: false };
theme.syncAutomationRulePreview();
assert.match(rule.textContent, /Enter a valid age/);
for (const [section, fields] of Object.entries({
    paths: ['scan_paths', 'min_video_size_mb', 'scan_batch_size', 'embedded_subtitle_parser_mode'],
    interface: ['log_level', 'copy_path_mappings'],
    handling: ['provider_strategy', 'language_policies', 'subtitle_encoding', 'download_min_score_percent',
        'automation_upgrade_until_score_percent', 'automation_replace_if_better_score', 'download_skip_wrong_fps'],
    automation: ['automation_download_delay', 'automation_download_schedule', 'automation_health_enabled'],
    health: ['sync_timeout_seconds', 'sync_apply_enabled'],
    providers: ['provider_credentials', 'provider_statistics_alerts']
})) {
    for (const field of fields) assert.equal(theme.settingsSectionFor(field), section, field);
}
const catalog = {
    supports: { tv: { movie: false, episode: true } },
    supported_languages: { tv: ['en'], unknown: null },
    enabled_unavailable: ['offline']
};
assert.deepEqual(coverageGaps(['en'], [], null), []);
assert.deepEqual(coverageGaps(['en', 'sl'], ['tv', 'offline'], catalog), ['EN movies', 'SL movies', 'SL episodes']);
assert.deepEqual(coverageGaps(['en', 'sl'], ['tv', 'unknown'], catalog), []);

const settingsIndex = [
    { name: 'Scan Batch Size', context: 'Scanning Performance and timeouts', section: 'Library' },
    { name: 'Normal Scan Timeout', context: 'Scanning', section: 'Library', modified: true },
    { name: 'Scan Stall Timeout', context: 'Scanning', section: 'Library' },
    { name: 'Download Min Score (%) download-min-score-percent', context: 'Subtitles', card: 'Download quality' },
    { name: 'Preferred languages', alias: 'subtitle languages', context: 'Library', section: 'Library' },
    { name: 'Show subtitle rename action for normalized languages', context: 'Subtitles' }
];
const searchNames = query => matchSettings(settingsIndex, query).hits.map(entry => entry.name);
assert.deepEqual(searchNames('timeout SCAN'), ['Normal Scan Timeout', 'Scan Stall Timeout']);
assert.deepEqual(searchNames('scan timeout'), searchNames('timeout SCAN'));
assert.deepEqual(searchNames('download_min_score_percent'), [settingsIndex[3].name]);
assert.deepEqual(searchNames('subtitle languages'), ['Preferred languages']);
assert.deepEqual(searchNames('languages subtitle'), ['Preferred languages']);
assert.deepEqual(searchNames('Library'), ['Scan Batch Size', 'Normal Scan Timeout', 'Scan Stall Timeout', 'Preferred languages']);
assert.deepEqual(searchNames('performance'), ['Scan Batch Size']);
assert.deepEqual(searchNames('@modified'), ['Normal Scan Timeout']);
assert.deepEqual(searchNames('scan @MODIFIED timeout'), ['Normal Scan Timeout']);
assert.deepEqual(searchNames('score @modified'), []);
assert.deepEqual(searchNames('[]'), []);
assert.deepEqual(searchNames('unmatched'), []);
assert.deepEqual(matchSettings(settingsIndex, '@modified SCAN.timeout').terms, ['scan', 'timeout']);

// Returning to the factory default can still differ from the last saved value.
const review = createHarness();
const reviewSettings = { effective_path_mode: 'container', show_subtitle_rename_button: true };
await openSettings(review, ({ body }) => {
    if (body) Object.assign(reviewSettings, JSON.parse(body));
    return structuredClone(reviewSettings);
});
let pending;
review.useStudio(true, changes => { pending = pendingFields(changes); });
function editRename(checked) {
    review.getNode('show-subtitle-rename-button').checked = checked;
    review.recomputeSettingsDirtyState();
}
editRename(false);
assert.deepEqual([...pending], [['show-subtitle-rename-button', { before: true, after: false }]]);
editRename(true);
assert.equal(pending.size, 0, 'restoring the saved value clears the marker');
editRename(false);
await review.cancelSettingsChanges();
assert.equal(pending.size, 0);
assert.equal(review.getNode('show-subtitle-rename-button').checked, true);
editRename(false);
assert.equal(await review.saveSettings(), true);
assert.equal(pending.size, 0);
editRename(true);
assert.deepEqual(pending.get('show-subtitle-rename-button'), { before: false, after: true });
review.clearStatusBarHideTimer();

const compound = pendingFields({
    saved: { subtitle_coverage: { pgs: false, forced: false }, language_policies: {},
        providers: ['demo'], provider_credentials: {}, clear_provider_credentials: [],
        scan_paths: [{ path: '/demo', enabled: false }] },
    draft: { subtitle_coverage: { pgs: true, forced: false }, language_policies: { en: { min_score_percent: 55 } },
        providers: [], provider_credentials: { demo: { password: 'sample-secret' } }, clear_provider_credentials: ['demo'],
        scan_paths: [{ path: '/demo', enabled: true }] },
    keys: ['subtitle_coverage', 'language_policies', 'providers', 'provider_credentials', 'clear_provider_credentials', 'scan_paths'],
    invalid: [{ id: 'scan-timeout-normal-seconds' }]
});
assert.deepEqual([...compound.keys()], ['coverage-pgs', 'en-min', 'provider-enabled-demo', 'provider-cred-demo-password',
    'provider-clear-demo', 'path-list', 'scan-timeout-normal-seconds']);
assert.deepEqual(compound.get('en-min'), { before: null, after: 55 });
assert.deepEqual(compound.get('path-list').rows, [0]);
assert.doesNotMatch(JSON.stringify([...compound]), /sample-secret/);

const credentials = createHarness();
assert.equal(credentials.settingsSectionFor('excluded_scan_paths'), 'paths');
assert.equal(credentials.settingsSectionFor('provider_credentials'), 'providers');
assert.equal(credentials.settingsSectionFor('subtitle_coverage'), 'handling');
assert.equal(credentials.updateCoveragePreview({ forced: true }), false);
assert.equal(credentials.updateCoveragePreview({ embedded_text: true }), true);
assert.equal(credentials.getSubtitleCoverage({ coverage_status: 'missing', subtitle_languages: ['en'] }).status, 'missing');
assert.equal(credentials.worklistReasonLabel('bitmap'), 'Bitmap excluded');
const handlers = {};
credentials.getNode('settings-tab').addEventListener = (name, handler) => { handlers[name] = handler; };
const password = new FakeNode();
password.dataset = { provider: 'fake', field: 'password' };
credentials.initProviderSettingsBehavior();
let credentialUpdate;
await openSettings(credentials, ({ body }) => {
    if (body) credentialUpdate = JSON.parse(body);
    return { effective_path_mode: 'container', provider_credentials_configured: { fake: { password: true } } };
}, password);
assert.equal(JSON.stringify(credentials.settingsSnapshot().provider_credentials), '{}');
const clear = new FakeNode();
clear.dataset.provider = 'fake';
clear.closest = selector => selector.includes('data-provider-credential-clear') ? clear : null;
password.value = 'draft';
handlers.click({ target: clear });
assert.equal(password.value, '');
password.value = 'replacement';
await credentials.saveSettings();
assert.deepEqual(credentialUpdate, {
    clear_provider_credentials: ['fake'], provider_credentials: { fake: { password: 'replacement' } }
});
credentials.clearStatusBarHideTimer();

const saved = { effective_path_mode: 'container', languages: ['en'], min_video_size_mb: 100 };
const saves = [];
const clients = [createHarness(), createHarness()];
for (const client of clients) {
    await openSettings(client, ({ body }) => {
        if (body) {
            saves.push(JSON.parse(body));
            Object.assign(saved, saves.at(-1));
        }
        return structuredClone(saved);
    });
}
const [first, second] = clients;
first.getNode('languages').value = 'en, sl';
second.getNode('min-video-size').value = '0';
second.getNode('scan-metadata-cache-enabled').checked = false;
await first.saveSettings();
await second.saveSettings();
assert.deepEqual(saves, [{ languages: ['en', 'sl'] }, { min_video_size_mb: 0, scan_metadata_cache_enabled: false }]);
assert.equal(second.getNode('languages').value, 'en,sl');
assert.equal(second.changedSettingsKeys(second.settingsSnapshot()).length, 0);
first.getNode('languages').value = 'sl';
second.getNode('languages').value = '';
await first.saveSettings();
await second.saveSettings();
assert.deepEqual(saves.slice(2), [{ languages: ['sl'] }, { languages: [] }]);
assert.deepEqual(saved.languages, []);
assert.equal(saved.min_video_size_mb, 0);
for (const client of clients) client.clearStatusBarHideTimer();

const setup = createHarness({ mobileViewport: true });
const node = setup.getNode;
const config = { effective_path_mode: 'container', languages: ['en'], scan_paths: [] };
let saveFailed = false;
let scanBlocked = false;
let available = false;
let running = false;
const settings = ({ body }) => {
    if (body && saveFailed) throw new Error('Save failed');
    if (body) Object.assign(config, JSON.parse(body));
    return structuredClone(config);
};
await openSettings(setup, settings);
setup.routes({
    '/api/settings': settings,
    '/api/status': () => ({ storage: { available } }),
    '/api/automation/status': () => ({ library_scan: { running }, scan: {}, download: {} }),
    '/api/scan/sources': () => ({ sources: config.scan_paths.map(root => ({ ...root, status: 'never_scanned' })) }),
    '/api/scan/start': () => scanBlocked ? { status: 409 } : { status: 200, data: { job_id: 'scan' } },
    '/api/scan/status': () => ({ job_id: 'scan', running: false, stage: 'done' }),
    ...Object.fromEntries(['/media', '/media/movies', '/media/tv'].map(path =>
        ['/api/fs/list?path=' + encodeURIComponent(path), () => ({ path, entries: [] })]))
});
setup.queueSummary(makeSummary(0));
await setup.loadSummary();
assert.ok(node('library-setup').classList.contains('hidden'), 'wait for storage status');
await setup.loadVersion();
assert.ok(node('library-setup').classList.contains('hidden'));
assert.match(node('library-setup-status').textContent, /storage/);
available = true;
await setup.loadVersion();
await setup.checkStatus();
assert.ok(!node('library-setup').classList.contains('hidden'));
assert.equal(node('setup-scan').disabled, true);
assert.equal(setup.callCount('/fs/'), 0, 'startup does not probe mounts');
await setup.openPathBrowser('scan');
await setup.openPathBrowserAt('/media/movies');
setup.selectCurrentBrowserPath(true);
assert.ok(!node('path-browser-modal').classList.contains('hidden'));
await setup.openPathBrowserAt('/media/tv');
setup.selectCurrentBrowserPath();
assert.ok(node('path-browser-modal').classList.contains('hidden'));
setup.addPath('/media/movies/./');
setup.addPath('/media/../other');
assert.equal(setup.settingsSnapshot().scan_paths.length, 2);
setup.addPath('/media/tv/sub');
assert.match(node('folder-overlap').textContent, /nested/);
setup.removePath(2);
node('new-path').value = '/media/offline';
setup.addPath();
setup.toggleScanPathEnabled(2, false);
node('languages').value = 'en,sl';
setup.showTab('settings');
setup.queueSummary(makeSummary(0));
setup.showTab('dashboard');
await setup.saveSettings();
assert.deepEqual(config.scan_paths.map(root => root.enabled), [true, true, false]);
assert.deepEqual(config.languages, ['en', 'sl']);
assert.equal(setup.callCount('/scan/start'), 0);
await setup.loadSettings();
running = true;
await setup.checkStatus();
assert.equal(node('setup-scan').disabled, true);
running = false;
await setup.checkStatus();
setup.toggleScanPathEnabled(2, true);
saveFailed = true;
await setup.scanSetup();
assert.equal(setup.callCount('/scan/start'), 0);
assert.equal(setup.settingsSnapshot().scan_paths[2].enabled, true);
saveFailed = false;
scanBlocked = true;
setup.queueSummary(makeSummary(0));
await Promise.all([setup.scanSetup(), setup.scanSetup()]);
assert.equal(setup.callCount('/scan/start'), 1);
assert.ok(config.scan_paths.every(root => root.enabled));
assert.equal(node('setup-scan').textContent, 'Scan');
const requests = setup.callCount('/settings');
scanBlocked = false;
await setup.scanSetup();
assert.equal(setup.callCount('/settings'), requests);
assert.equal(setup.callCount('/scan/start'), 2);
assert.deepEqual(JSON.parse(setup.calls.find(call => call.url.endsWith('/scan/start')).options.body),
    { force_refresh_metadata: false }, 'use all saved roots and exclusions');
assert.ok(node('library-setup').classList.contains('hidden'), 'populated library shows overview');
setup.removePath(0);
await setup.cancelSettingsChanges();
assert.equal(setup.settingsSnapshot().scan_paths.length, 3);
setup.clearStatusBarHideTimer();

const outcomes = setup.getNode('library-sources');
const scanned = { enabled: true, last_checked: 'today', status: 'completed', candidate_count: 0 };
setup.renderScanOutcomes(outcomes, [
    { ...scanned, path: 'Small', below_min_size_count: 1, min_size_bytes: 104857600 },
    { ...scanned, path: 'Other', excluded_folder_count: 1, excluded_file_count: 3, ignored_file_count: 2 },
    { ...scanned, path: 'Empty' },
    { ...scanned, path: 'Offline', status: 'unavailable', last_error: 'permission denied' },
    { ...scanned, path: 'Ready', candidate_count: 2, returned_count: 2 }
]);
const outcomeDetails = outcomes.children[0];
assert.ok(outcomeDetails.open);
const outcomeText = outcomeDetails.children.map(row => row.textContent).join('\n');
assert.match(outcomeText, /Small · 1 video skipped below 100 MB/);
assert.match(outcomeText, /1 folder excluded · 3 video files excluded by folder · 2 video files excluded individually/);
assert.match(outcomeText, /Empty · No supported videos found/);
assert.match(outcomeText, /Offline · unavailable · permission denied/);
assert.match(outcomeText, /Ready · 2 videos found/);
assert.deepEqual(outcomeDetails.children.at(-1).children.map(button => button.textContent),
    ['Folder settings', 'Exclusions', 'Scan & Performance', 'View excluded files']);
setup.renderScanOutcomes(outcomes, [{ ...scanned, path: 'Ready', candidate_count: 2, returned_count: 2 }]);
assert.equal(outcomes.children[0].open, false);

const feedback = createHarness({ storage: { mediaCollapsed: 'false' } });
await openSettings(feedback, () => config);
feedback.initFilters();
const counts = { all: 1, has: 1, partial: 0, missing: 0 };
feedback.routes({ '/api/media/page': () => ({ items: [], total: 0, offset: 0, limit: 50, type_counts: { all: 1 }, status_counts: counts }) });
feedback.getNode('filter-status').value = 'missing';
await feedback.applyFilters();
const mediaMessage = feedback.getNode('media-list');
assert.match(mediaMessage.innerHTML, /All requested languages/);
feedback.getNode('filter-query').value = 'no match';
await feedback.applyFilters();
assert.doesNotMatch(mediaMessage.innerHTML, /covered/);
assert.equal(mediaMessage.children.at(-1).textContent, 'Clear filters');
await feedback.setMediaFilters();
assert.equal(feedback.getNode('filter-status').value, 'all');
assert.equal(feedback.getNode('filter-query').value, '');
const full = makeSummary(2);
for (const kind of ['movie', 'episode']) full.library[kind] = { total: 1, has: 1, partial: 0, missing: 0 };
feedback.queueSummary(full);
await feedback.loadSummary();
Object.assign(feedback.getWorklistState(), { loaded: true, total: 0, desiredLanguages: ['en'] });
feedback.renderWorklist();
const worklistMessage = feedback.getNode('worklist-status-message');
assert.match(worklistMessage.textContent, /All requested languages/);
feedback.setWorklistQuery('no match');
feedback.renderWorklist();
assert.match(worklistMessage.textContent, /filters/);
feedback.setWorklistQuery('');
full.library.movie = { total: 1, has: 0, partial: 1, missing: 0 };
feedback.renderWorklist();
assert.doesNotMatch(worklistMessage.textContent, /covered/);
full.library.total = 0;
feedback.renderWorklist();
assert.doesNotMatch(worklistMessage.textContent, /covered/);

const dashboard = createHarness();
const initialSummary = deferred();
dashboard.queueSummary(initialSummary.promise);
const firstSummaryRequest = dashboard.loadSummary();
assert.strictEqual(dashboard.loadSummary(), firstSummaryRequest, 'summary requests share the active fetch');
assert.equal(dashboard.callCount('/dashboard/summary'), 1);
assert.equal(dashboard.callCount('/media'), 0, 'detail requests wait for the cached summary');

initialSummary.resolve(makeSummary(40));
await firstSummaryRequest;
assert.equal(dashboard.getNode('stats-total').textContent, '40 files total');
assert.equal(dashboard.getNode('stats-queue-combined-pending-total').textContent, '11');
assert.equal(dashboard.getNode('worklist-total-badge').textContent, '4 subtitle targets', 'summary headings honor the initial missing-only worklist mode');
assert.equal(dashboard.getNode('worklist-upgrade-badge').textContent, 'Upgrades 0');
assert.equal(dashboard.callCount('/media'), 0, 'detail fan-out waits for the paint yield');
assert.equal(dashboard.getSummaryState().preloadsStarted, true);

await releasePreloadPaint(dashboard);
await waitForTask();
await dashboard.refreshMediaAfterAutomationCompletion();
for (const path of ['/media', '/subtitles/worklist', '/subtitles/downloaded', '/ignored']) {
    assert.equal(dashboard.callCount(path), 0, `collapsed section defers ${path}`);
}
assert.equal(dashboard.getNode('worklist-total-badge').textContent, '4 subtitle targets', 'collapsed worklist keeps summary counts');

assert.equal(dashboard.callCount('/ignored'), 0);
const panels = ['media', 'worklist', 'downloaded-inventory'].map(name => dashboard.getNode(name + '-section'));
assert.ok(panels.every(panel => !panel.revealed), 'initial load does not scroll');
dashboard.toggleMedia();
dashboard.toggleWorklist();
dashboard.toggleDownloadedInventory();
for (const panel of panels) {
    assert.deepEqual({ ...panel.revealed }, { block: 'start', inline: 'nearest', behavior: 'smooth' });
}
await waitForTask();
assert.ok(dashboard.getNode('media-list').innerHTML.includes('data-row-index="0"'), 'expansion renders the media row');
assert.equal(dashboard.getNode('worklist-tbody').innerHTML.includes('target-1'), true);
dashboard.flushFrame();
assert.equal(dashboard.pageScrolls(), 0, 'first inventory response must not override the expansion scroll');
assert.equal(dashboard.getNode('worklist-total-badge').textContent, '10 subtitle targets', 'detailed worklist owns its loaded headings');
dashboard.toggleMedia();
dashboard.toggleMedia();
dashboard.toggleWorklist();
dashboard.toggleWorklist();
for (const path of ['/media', '/subtitles/worklist', '/subtitles/downloaded']) {
    assert.equal(dashboard.callCount(path), 1, `expansion requests ${path} only once`);
}

dashboard.setMobileActive(true);
dashboard.updateMobileStats();
assert.equal(dashboard.getNode('mobile-lite-stats').children.map((pill) => pill.textContent).join('|'), 'Total 40|Movies 20|TV 20|Missing 3');
dashboard.setMobileQuery('Alpha');
await dashboard.refreshMobileResults();
assert.equal(dashboard.getCurrentMedia().length, 1, 'mobile search preserves the desktop page');
const worklistHeaderBeforePoll = dashboard.getNode('worklist-total-badge').textContent;
dashboard.queueSummary(makeSummary(51, 77));
await dashboard.loadSummary();
assert.equal(dashboard.getNode('stats-total').textContent, '51 files total');
assert.equal(dashboard.getNode('worklist-total-badge').textContent, worklistHeaderBeforePoll, 'summary polling preserves filtered detail-owned worklist headings');

const staleSummary = { ...makeSummary(51), stale: true };
dashboard.queueSummary(staleSummary);
await dashboard.loadSummary();
assert.equal(dashboard.getNode('stats-total').textContent, '51 files total', 'stale summaries retain their cached counts');
assert.match(dashboard.getNode('dashboard-summary-status').textContent, /stale/);

dashboard.queueSummary(Promise.reject(new Error('offline')));
await dashboard.loadSummary();
assert.equal(dashboard.getNode('stats-total').textContent, '51 files total', 'summary failure retains last-good global counts');
assert.match(dashboard.getNode('dashboard-summary-status').textContent, /showing last update/);
await dashboard.checkStatus();
assert.equal(dashboard.getNode('stats-queue-combined-pending-total').textContent, '11', 'automation status cannot overwrite summary queue counts');
assert.equal(dashboard.getNode('stats-total').textContent, '51 files total', 'media and status details cannot replace summary totals');

dashboard.syncPolling();
assert.ok(dashboard.intervalDelays().includes(2000), 'visible Dashboard polls its summary every two seconds');
dashboard.document.hidden = true;
dashboard.syncPolling();
assert.deepEqual(dashboard.intervalDelays(), [], 'hidden pages stop all Dashboard polling');
dashboard.document.hidden = false;
dashboard.setTab('settings');
dashboard.syncPolling();
assert.deepEqual(dashboard.intervalDelays(), [], 'Settings waits for the Providers subtab');
dashboard.document.hidden = true;
dashboard.syncPolling();
assert.deepEqual(dashboard.intervalDelays(), [], 'hidden Settings stops provider polling');
dashboard.document.hidden = false;
const summaryCallsBeforeReturn = dashboard.callCount('/dashboard/summary');
dashboard.setTab('dashboard');
dashboard.syncPolling({ immediate: true });
const returnedSummary = dashboard.getSummaryState().inFlight;
if (returnedSummary) await returnedSummary;
assert.equal(dashboard.callCount('/dashboard/summary'), summaryCallsBeforeReturn + 1, 'returning to Dashboard refreshes summary immediately');

const polling = createHarness();
const fast = () => assert.deepEqual(polling.intervalDelays().sort((a, b) => a - b), [2000, 5000]);
const idle = () => assert.deepEqual(polling.intervalDelays().sort((a, b) => a - b), [5000, 10000]);
polling.syncPolling({ immediate: true });
await polling.getSummaryState().inFlight;
await openSettings(polling, () => ({ effective_path_mode: 'container', providers: ['fake', 'saved'] }));
await releasePreloadPaint(polling);
assert.equal(polling.callCount('/automation/status'), 1, 'startup shares status with schedule previews');
assert.equal(polling.callCount('/providers/'), 0, 'catalog and diagnostics wait for Providers');
for (let i = 0; i < 3; i++) {
    fast();
    polling.queueSummary({ ...makeSummary(40), generated_at: '2026-10-04T10:01:0' + i + 'Z' });
    await polling.tick(2000);
}
idle();
const settle = async () => {
    for (let i = 0; i < 4; i++) await polling.loadSummary();
    idle();
};
polling.queueSummary(makeSummary(41));
await polling.tick(10000);
fast();
await settle();
polling.queueSummary({ ...makeSummary(40), stale: true });
await polling.tick(10000);
fast();
await settle();
polling.queueSummary(Promise.reject(new Error('offline')));
await polling.tick(10000);
fast();
await settle();
await polling.loadMedia();
fast();
await settle();
polling.setDownloadActive(true);
for (let i = 0; i < 4; i++) await polling.tick(2000);
fast();
polling.setDownloadActive(false);
await settle();

polling.routes({
    '/api/scan/start': () => ({ status: 200 }),
    '/api/scan/status': () => Promise.reject(new Error('offline'))
});
assert.equal(await polling.startScanJob(null, 'Scan'), false);
polling.clearStatusBarHideTimer();
await settle();

for (const previous of [{ stage: null }, { job_id: 'old', stage: 'done', found_count: 7 }]) {
    const busy = createHarness();
    busy.routes({
        '/api/scan/start': () => ({ status: 409 }),
        '/api/scan/status': () => ({ running: false, ...previous })
    });
    assert.equal(await busy.startScanJob(null, 'Scan'), false);
    assert.equal(busy.callCount('/scan/status'), 1);
    assert.ok(busy.getNode('status-overlay').classList.contains('hidden'));
    assert.match(busy.getNode('status-bar-message').textContent, /retry/i);
    assert.doesNotMatch(busy.getNode('activity-detail').textContent, /Found 7/);
    busy.clearStatusBarHideTimer();
}
const scans = [200, 409].map(async status => {
    const client = createHarness();
    const steps = [{ running: true, stage: 'queued' }, { running: false, stage: 'done', found_count: 3 }];
    client.routes({
        '/api/scan/start': () => ({ status, data: status === 200 ? { job_id: 'shared' } : {} }),
        '/api/scan/status': () => ({ job_id: 'shared', ...steps.shift() })
    });
    assert.equal(await client.startScanJob(null, 'Scan'), true);
    assert.match(client.getNode('activity-detail').textContent, /Found 3/);
    assert.equal(client.callCount('/scan/status'), 2);
    client.clearStatusBarHideTimer();
});
await Promise.all(scans);
const changedJob = createHarness();
changedJob.routes({
    '/api/scan/start': () => ({ status: 200, data: { job_id: 'started' } }),
    '/api/scan/status': () => ({ job_id: 'other', running: false, stage: 'done', found_count: 7 })
});
assert.equal(await changedJob.startScanJob(null, 'Scan'), false);
assert.doesNotMatch(changedJob.getNode('activity-detail').textContent, /Found 7/);
changedJob.clearStatusBarHideTimer();

const statusRead = deferred();
polling.routes({ '/api/automation/status': () => statusRead.promise });
const activeStatus = polling.tick(5000);
assert.strictEqual(polling.tick(5000), activeStatus);
assert.equal(polling.callCount('/automation/status'), 2);
statusRead.resolve({
    scan: { enabled: false, running: true },
    download: { enabled: true, running: false, next_runs: ['2026-10-04T10:30:00Z'] }
});
await activeStatus;
fast();
const field = id => polling.getNode(id).textContent;
assert.equal(field('stats-scan-enabled-badge'), 'Disabled');
assert.equal(field('stats-scan-runtime'), 'Scan: Running...');
assert.equal(field('stats-download-enabled-badge'), 'Enabled');
assert.equal(field('stats-download-runtime'), 'Download: Idle');
assert.match(polling.getNode('automation-scan-schedule').title, /disabled/);
assert.match(polling.getNode('automation-download-schedule').title, /next scheduled runs/);
polling.routes({ '/api/automation/status': () => ({
    scan: { enabled: true, running: false, last_run: '2026-10-04T10:30:00Z' },
    download: { enabled: false, running: true }
}) });
polling.document.hidden = true;
polling.syncPolling();
await polling.checkStatus();
assert.deepEqual(polling.intervalDelays(), []);
assert.equal(field('stats-scan-enabled-badge'), 'Enabled');
assert.equal(field('stats-scan-runtime'), 'Scan: Idle');
assert.equal(field('stats-download-enabled-badge'), 'Disabled');
assert.equal(field('stats-download-runtime'), 'Download: Running...');
assert.equal(polling.getMediaState().stale, true, 'automation completion invalidates hidden media');
assert.equal(polling.callCount('/media/page'), 0);
polling.document.hidden = false;
polling.routes({});
polling.syncPolling({ immediate: true });
await polling.getSummaryState().inFlight;
fast();
polling.toggleMedia();
await waitForTask();
assert.equal(polling.callCount('/media/page'), 1);
const providerRead = deferred();
const catalogRead = deferred();
let providerSave;
polling.routes({
    '/api/providers/status': () => providerRead.promise,
    '/api/providers/catalog': () => catalogRead.promise,
    '/api/settings': ({ body }) => {
        providerSave = JSON.parse(body);
        return { effective_path_mode: 'container', providers: ['fake', 'saved'], ...providerSave };
    }
});
polling.setTab('settings');
polling.selectSection('paths');
polling.syncPolling();
polling.getNode('min-video-size').value = '0';
await polling.saveSettings();
assert.deepEqual(providerSave, { min_video_size_mb: 0 });
assert.equal(polling.callCount('/providers/'), 0);
polling.useStudio(true);
polling.selectSection('paths');
assert.equal(polling.callCount('/providers/catalog'), 1, 'Studio Library loads coverage');
assert.equal(polling.callCount('/providers/status'), 0, 'live diagnostics wait for Providers');
polling.useStudio(false);
polling.selectSection('providers');
polling.getNode('languages').value = 'sl';
polling.tick(10000);
polling.tick(10000);
assert.equal(polling.callCount('/providers/status'), 1, 'overlapping provider polls share the request');
polling.selectSection('paths');
assert.ok(!polling.intervalDelays().includes(10000));
catalogRead.resolve({ available: ['fake'], enabled: ['fake'], requires_credentials: { fake: ['password'] } });
providerRead.resolve({});
await waitForTask();
assert.equal(polling.getNode('provider-catalog-list').children.length, 0);
polling.selectSection('providers');
assert.equal(polling.getNode('provider-catalog-list').children.length, 2);
assert.equal(polling.callCount('/providers/catalog'), 1);
assert.deepEqual([...polling.changedSettingsKeys(polling.settingsSnapshot())], ['languages']);
polling.document.hidden = true;
polling.syncPolling();
assert.ok(!polling.intervalDelays().includes(10000));
polling.clearStatusBarHideTimer();

const pages = createHarness({ storage: { mediaCollapsed: 'false' } });
pages.initFilters();
const media = Array.from({ length: 1003 }, (_, index) => {
    const name = `Movie ${String(index).padStart(4, '0')}`;
    return { type: 'movie', display_name: name, path: `/media/${name}.mkv` };
});
const list = pages.getNode('media-list');
const firstAction = new FakeNode();
firstAction.dataset.rowIndex = '0';
list.querySelectorAll = selector => selector === '[data-action][data-row-index]' ? [firstAction] : [];
const checkPage = (rows, range, first) => {
    assert.equal((list.innerHTML.match(/class="media-item" id=/g) || []).length, rows);
    assert.equal(pages.getNode('media-page-info').textContent, `Showing ${range}`);
    if (rows) assert.equal(firstAction.dataset.path, media[first].path, 'row action follows sorted page');
};
const page = async direction => {
    const button = pages.getNode(direction > 0 ? 'btn-media-next' : 'btn-media-prev');
    assert.equal(button.disabled, false);
    button.dataset = { action: 'media-page', direction: String(direction) };
    button.closest = () => button;
    pages.queueMedia(media);
    pages.dispatchDelegatedAction({ type: 'click', target: button });
    await waitForTask();
};
pages.getNode('filter-type').options = [{ value: 'movie', dataset: { baseLabel: 'Movies' } }];
pages.getNode('filter-status').options = [{ value: 'missing', dataset: { baseLabel: 'Missing' } }];
pages.queueMedia(media);
await pages.loadMedia({ passive: true });
checkPage(50, '1-50 of 1003', 0);
assert.equal(pages.getNode('filter-type').options[0].textContent, 'Movies (1003)');
assert.equal(pages.getNode('btn-media-prev').disabled, true);
await page(1);
checkPage(50, '51-100 of 1003', 50);
pages.getNode('sort-by').value = 'name-desc';
pages.queueMedia(media);
await pages.applyFilters();
checkPage(50, '1-50 of 1003', 1002);
await page(1);
pages.getNode('filter-query').value = 'movie 00';
pages.getNode('media-page-size').value = '25';
pages.queueMedia(media);
await pages.applyFilters();
checkPage(25, '1-25 of 100', 99);
await page(1);
await page(1);
await page(-1);
checkPage(25, '26-50 of 100', 74);
const lastMediaRequest = harness => JSON.parse(harness.calls.at(-1).options.body);
assert.deepEqual(lastMediaRequest(pages), {
    type: 'all', status: 'all', age_hours: null, sort: 'name-desc',
    query: 'movie 00', offset: 25, limit: 25, selected_paths: []
});
assert.equal(pages.getCurrentMedia().length, 25);
assert.equal(pages.getNode('filter-status').options[0].textContent, 'Missing (1003)');
assert.equal(pages.callCount('/media/page'), 8);
assert.ok(pages.calls.every(call => call.url !== '/api/media'));
pages.queueMedia(media.slice(0, 27));
await pages.loadMedia({ passive: true });
checkPage(2, '26-27 of 27', 1);
assert.equal(pages.getNode('btn-media-next').disabled, true);
pages.queueMedia(media.slice(0, 25));
await pages.loadMedia({ passive: true });
checkPage(25, '1-25 of 25', 24);
pages.getNode('filter-query').value = 'none';
pages.queueMedia(media);
await pages.applyFilters();
checkPage(0, '0-0 of 0');
assert.equal(pages.getNode('btn-media-next').disabled, true);
assert.equal(pages.getNode('btn-media-prev').disabled, true);

for (const mobileViewport of [false, true]) {
    const overview = createHarness({ mobileViewport });
    overview.initFilters();
    overview.getNode('filter-age').value = 'week';
    overview.getNode('filter-query').value = 'old query';
    await overview.applyFilters();
    if (mobileViewport) overview.setMobileQuery('mobile query');
    const counts = makeSummary(1);
    counts.library.video.total = 1;
    overview.queueSummary(counts);
    await overview.loadSummary();
    assert.equal(overview.getNode('stats-total').textContent, '1 file total');
    const rows = overview.getNode('stats-library-summary').children;
    const previous = rows[0].children[1].children[0];
    overview.document.activeElement = previous;
    overview.queueSummary({ ...counts, library: { ...counts.library, total: 2, movie: { total: 1, has: 1, partial: 0, missing: 0 } } });
    await overview.loadSummary();
    assert.equal(overview.getNode('stats-library-summary').children[0].children[1].children[0], previous);
    assert.equal(previous.textContent, '1');
    const section = overview.getNode('media-section');
    let clicks = 0;
    for (const [i, type] of ['movie', 'episode', 'video'].entries()) {
        const [total, badges] = rows[i].children;
        const buttons = [total, ...badges.children];
        for (const [j, status] of ['all', 'has', 'partial', 'missing'].entries()) {
            const button = buttons[j];
            assert.equal(button.type, 'button');
            assert.match(button['aria-label'], /Show (Movies|TV Shows|Unrecognized), /);
            button.closest = () => button;
            overview.dispatchDelegatedAction({ type: 'click', target: button });
            await waitForTask();
            assert.equal(overview.callCount('/media/page'), ++clicks);
            assert.deepEqual(lastMediaRequest(overview), {
                type, status, age_hours: null, sort: 'name-asc', offset: 0, limit: 50, query: '', selected_paths: []
            });
        }
    }
    assert.equal(section.classList.contains('collapsed'), false);
    assert.ok(section.focused && section.revealed);
    if (mobileViewport) assert.ok(section.classList.contains('mobile-revealed'));
}

const race = createHarness({ storage: { mediaCollapsed: 'false' } });
race.initFilters();
const slow = deferred();
race.queueMedia(slow.promise);
const earlier = race.loadMedia({ passive: true });
race.getNode('filter-age').value = 'custom';
race.getNode('filter-age-custom-input').value = '2w';
race.getNode('filter-query').value = 'm';
race.applyFilters(true);
race.getNode('filter-query').value = 'movie 1002';
race.applyFilters(true);
race.queueMedia(media);
assert.equal(race.callCount('/media/page'), 1, 'typing is debounced');
await new Promise(resolve => setTimeout(resolve, 300));
assert.equal(race.callCount('/media/page'), 2);
assert.equal(lastMediaRequest(race).age_hours, 336);
slow.resolve(media);
await earlier;
assert.equal(race.getCurrentMedia()[0].path, media[1002].path, 'old page cannot replace newer query');
race.queueMedia(Promise.reject(new Error('offline')));
assert.equal(await race.loadMedia({ silent: true, refreshDependents: false }), false);
assert.equal(race.getCurrentMedia()[0].path, media[1002].path, 'refresh errors preserve the last page');
assert.equal(race.getNode('media-page-info').textContent, 'offline');
race.toggleMedia();
await race.loadMedia({ refreshDependents: false });
assert.equal(race.callCount('/media/page'), 3, 'a collapsed page defers its mutation refresh');
race.toggleMedia();
await waitForTask();
assert.equal(race.callCount('/media/page'), 4);
assert.equal(race.getCurrentMedia().length, 0, 'expanding rechecks the current filter');

const bulk = createHarness();
bulk.queueMedia(media);
bulk.captureConfirmation();
await bulk.downloadAll();
assert.match(bulk.confirmation(), /1003 media item/, 'Download All covers the library even when collapsed');
assert.deepEqual(lastMediaRequest(bulk), { purpose: 'missing' });
assert.equal(bulk.callCount('/media/page'), 0);
bulk.captureConfirmation(true);
bulk.routes({ '/api/download': async () => ({ cancelled: true }) });
bulk.queueMedia(media);
await bulk.downloadAll();
assert.equal(JSON.parse(bulk.calls.find(call => call.url === '/api/download').options.body).missing_only, true);

const playerUI = createHarness();
const player = createVerificationPlayerState('/Movies/Example.mp4');
player.reconcileInventory({ mediaPath: player.mediaPath, subtitleInventory: [
    { source: 'local', path: '/Movies/Example.en.srt', language: 'en' },
    { source: 'local', path: '/Movies/Example.sl.srt', language: 'sl' }
] });
const trackSelect = new FakeNode();
const none = {};
const tracks = [0, 1].map(playerOptionIndex => ({ dataset: { playerOptionIndex } }));
trackSelect.querySelector = () => none;
trackSelect.querySelectorAll = () => tracks;
for (const index of [0, 1, -1]) {
    if (index !== 0) player.setSelectedSubtitle(tracks[index]?.value || '');
    playerUI.renderPlayerOptions(player, { querySelector: () => trackSelect });
    assert.equal(none.selected, index === -1);
    assert.deepEqual(tracks.map(track => track.selected), [index === 0, index === 1]);
}

const provider = createHarness();
const waitForSearch = () => new Promise(resolve => setTimeout(resolve, 300));
provider.queueMedia(media);
provider.openTest();
await waitForTask();
assert.deepEqual(lastMediaRequest(provider), { purpose: 'provider', query: '', offset: 0, limit: 20 });
assert.equal(provider.getNode('provider-test-media').children.length, 20);
const languageOptions = provider.getNode('provider-test-language-options').children;
for (const label of languageOptions) label.textContent = label.children[1].textContent;
const languageQuery = provider.getNode('provider-test-language-query');
for (const query of ['Slovenian', 'SL', 'unknown', '']) {
    languageQuery.value = query;
    provider.filterProviderTestLanguages();
    assert.equal(languageOptions.filter(label => !label.hidden).length, query === '' ? 2 : query === 'unknown' ? 0 : 1);
    assert.ok(languageOptions.every(label => label.children[0].checked), 'filtering preserves checked languages');
}
provider.queueMedia(media);
await provider.loadProviderTestMedia(true);
assert.equal(lastMediaRequest(provider).offset, 20);
assert.equal(provider.getNode('provider-test-media').children.length, 40);
const oldSearch = deferred();
provider.queueMedia(oldSearch.promise);
provider.onProviderTestQueryInput('1');
provider.onProviderTestQueryInput('100');
await waitForSearch();
assert.equal(provider.callCount('/media/paths'), 3, 'typing is debounced');
provider.queueMedia(media);
provider.onProviderTestQueryInput('1002');
assert.equal(provider.getNode('provider-test-submit').disabled, true);
await waitForSearch();
oldSearch.resolve(media.slice(0, 1001));
await waitForTask();
assert.equal(provider.getNode('provider-test-media').value, media[1002].path);
assert.equal(provider.getNode('provider-test-media').children.length, 1);
assert.ok(provider.getNode('provider-test-more').classList.contains('hidden'));
const closingSearch = deferred();
provider.queueMedia(closingSearch.promise);
provider.openTest();
provider.closeProviderTestModal();
provider.queueMedia([]);
provider.openTest();
closingSearch.resolve(media);
await waitForTask();
assert.match(provider.getNode('provider-test-media').children[0].textContent, /Library is empty/);
assert.equal(provider.getNode('provider-test-submit').disabled, true);
assert.equal(provider.callCount('/media/page'), 0);

// Media selection follows paths across pages, filters and authoritative library refreshes.
const selected = createHarness({ storage: { mediaCollapsed: 'false' } });
selected.initFilters();
const check = new FakeNode();
check.dataset = { action: 'media-select', rowIndex: '0' };
selected.getNode('media-list').querySelectorAll = selector =>
    ['[data-action][data-row-index]', '[data-action="media-select"]'].includes(selector) ? [check] : [];
const clickSelection = (action, data = {}) => {
    const target = new FakeNode();
    target.dataset = { action, ...data };
    target.closest = () => target;
    selected.dispatchDelegatedAction({ type: 'click', target });
};
const selectFirst = () => {
    check.checked = true;
    check.closest = () => check;
    selected.dispatchDelegatedAction({ type: 'change', target: check });
};
const selectionCount = () => selected.getNode('media-selection-count').textContent;
const selectionMedia = media.slice(0, 110);
selected.queueMedia(selectionMedia);
await selected.loadMedia({ passive: true });
clickSelection('media-download-selected');
assert.equal(selected.callCount('/download'), 0);
selectFirst();
selected.queueMedia(selectionMedia);
clickSelection('media-page', { direction: '1' });
await waitForTask();
assert.equal(check.checked, false);
selectFirst();
selected.getNode('sort-by').value = 'name-desc';
selected.getNode('filter-query').value = 'movie 00';
selected.queueMedia(selectionMedia);
await selected.applyFilters();
assert.equal(selectionCount(), '2 selected');
selectFirst();
selected.getNode('filter-query').value = 'movie 01';
selected.queueMedia(selectionMedia);
await selected.applyFilters();
assert.equal(selectionCount(), '3 selected (3 hidden by filters)');
const selectedPaths = lastMediaRequest(selected).selected_paths;
selected.routes({ '/api/media/page': () => ({
    items: [], total: 0, offset: 0, limit: 50, type_counts: { movie: 110 },
    status_counts: { all: 0 }, selected_paths: selectedPaths, selected_matching: 0
}) });
clickSelection('open-library-count', { type: 'episode', status: 'partial' });
await waitForTask();
assert.deepEqual(lastMediaRequest(selected).selected_paths, selectedPaths);
assert.equal(selectionCount(), '3 selected (3 hidden by filters)');
selected.routes({});
selected.queueMedia(selectionMedia);
clickSelection('open-library-count', { type: 'movie', status: 'all' });
await waitForTask();
assert.equal(selectionCount(), '3 selected');
clickSelection('media-clear-selection');
assert.equal(selectionCount(), '0 selected');
selectFirst();
selected.getNode('filter-query').value = 'movie 00';
selected.queueMedia(selectionMedia);
await selected.applyFilters();
selected.queueMedia(selectionMedia);
clickSelection('media-select-filtered');
await waitForTask();
assert.equal(lastMediaRequest(selected).purpose, 'filtered');
assert.equal(selectionCount(), '101 selected (1 hidden by filters)');
assert.equal(check.checked, true);
const lateSelection = deferred();
selected.queueMedia(lateSelection.promise);
clickSelection('media-select-filtered');
clickSelection('media-clear-selection');
lateSelection.resolve(selectionMedia);
await waitForTask();
assert.equal(selectionCount(), '0 selected', 'late path resolution cannot undo a clear');
selected.getNode('filter-query').value = '';
selected.queueMedia(selectionMedia);
await selected.applyFilters();
selected.queueMedia(selectionMedia);
clickSelection('media-select-filtered');
await waitForTask();
selected.getNode('filter-query').value = 'movie 00';
const retained = [media[50], { ...media[109], has_subtitle: true }];
selected.queueMedia(retained);
await selected.applyFilters();
assert.equal(selectionCount(), '2 selected (1 hidden by filters)');
selected.captureConfirmation();
clickSelection('media-download-selected');
await waitForTask();
assert.match(selected.confirmation(), /2 selected .*1 hidden/);
assert.equal(selected.callCount('/download'), 0);
assert.equal(selected.getNode('media-download-selected').disabled, false);
selected.captureConfirmation(true);
const conflicts = {
    session_id: 'session', conflicts: [
        { conflict_id: 'one', target_path: '/movies/One.srt' },
        { conflict_id: 'two', target_path: '/movies/Two.srt' }
    ]
};
const stopped = deferred();
selected.routes({ '/api/download': () => stopped.promise });
selected.queueMedia(retained);
clickSelection('media-download-selected');
await waitForTask();
const posted = (harness, url) => JSON.parse(harness.calls.find(call => call.url === url).options.body);
assert.deepEqual(posted(selected, '/api/download'), {
    paths: [media[109].path, media[50].path], overwrite_existing: false, overwrite_paths: []
});
assert.equal(selected.getNode('btn-stop-scan').disabled, false);
stopped.resolve({ cancelled: true });
await waitForTask();
assert.equal(selectionCount(), '2 selected (1 hidden by filters)');
assert.equal(selected.getNode('btn-stop-scan').disabled, true);
selected.routes({ '/api/download': () => ({ conflict_count: 2, conflict_resolution: conflicts }) });
selected.queueMedia(retained);
clickSelection('media-download-selected');
await waitForTask();
assert.match(selected.getNode('manual-conflict-table-body').innerHTML, /manual-conflict-preview/);
assert.equal(selected.callCount('/conflicts/preview'), 0);
const firstPreview = deferred();
const previewPayload = {
    current: { lines: ['<img src=x>', 'next'], truncated: true },
    candidate: { lines: ['candidate'], truncated: false }
};
const previewUrl = '/api/download/conflicts/preview';
selected.routes({ [previewUrl]: options => JSON.parse(options.body).conflict_id === 'one' ? firstPreview.promise : previewPayload });
const oldPreview = selected.previewManualConflict(0);
assert.deepEqual(posted(selected, previewUrl), { session_id: 'session', conflict_id: 'one' });
selected.setMobileViewport(true);
let previewScrolled = false;
selected.getNode('conflict-preview').scrollIntoView = () => { previewScrolled = true; };
await selected.previewManualConflict(1);
assert.ok(previewScrolled, 'mobile comparison scrolls past the other conflicts');
selected.setMobileViewport(false);
firstPreview.resolve({ current: { lines: ['stale'] }, candidate: { lines: [] } });
await oldPreview;
const comparison = selected.getNode('conflict-preview-content');
assert.equal(comparison.children[0].children[1].textContent, '<img src=x>\nnext\n…');
assert.equal(comparison.children[0].children[1].innerHTML, '');
assert.equal(comparison.children[1].children[1].textContent, 'candidate');
selected.routes({ [previewUrl]: () => { throw Object.assign(new Error('Changed'), { status: 409 }); } });
await selected.previewManualConflict(0);
assert.match(comparison.textContent, /download again/i);
let focusReturned = false;
selected.document.querySelector = selector => selector.includes('data-row-index="0"')
    ? { focus: () => { focusReturned = true; } } : null;
selected.closeConflictPreview(true);
assert.ok(focusReturned, 'closing the preview returns to the matching decision');
selected.document.querySelector = () => null;
selected.manualConflictSetDecision('two', 'accept');
selected.applyManualConflictDecisions();
await waitForTask();
assert.deepEqual(posted(selected, '/api/download/conflicts/resolve'), { session_id: 'session', accepted_conflict_ids: ['two'] });
assert.equal(selectionCount(), '0 selected');
assert.equal(selected.getNode('media-download-selected').disabled, true);
selected.clearStatusBarHideTimer();

// Backup metadata is fetched only on demand. Restore uses its opaque ID and the current policy.
const backups = createHarness();
const backupUrl = '/api/subtitles/backups';
const backup = { id: 'opaque', original_path: 'Sub <title>.srt', created_at: '2026-10-04T10:00:00Z', operation: 'rename', size_bytes: 4096 };
const data = { backups: [backup], max_age_days: 14, max_count: 80, replace_existing: false };
backups.routes({
    [backupUrl]: () => data,
    [backupUrl + '/restore']: () => ({ success: true, original_path: backup.original_path })
});
assert.equal(backups.callCount(backupUrl), 0);
await backups.loadSubtitleBackups();
assert.match(backups.getNode('subtitle-backups-status').textContent, /80 .*14 days/);
const row = backups.getNode('subtitle-backups-list').children[0];
assert.equal(row.children[0].children[0].textContent, backup.original_path);
assert.match(row.children[0].children[1].textContent, /rename/);
assert.equal(row.children[1].dataset.id, backup.id);
backups.captureConfirmation();
await backups.restoreSubtitleBackup(backup.id);
assert.match(backups.confirmation(), /original path to be empty/);
assert.equal(backups.callCount(backupUrl + '/restore'), 0);
data.replace_existing = true;
backups.captureConfirmation(true);
await backups.restoreSubtitleBackup(backup.id);
assert.match(backups.confirmation(), /backed up before replacement.*Renamed copies/);
assert.deepEqual(posted(backups, backupUrl + '/restore'), { id: backup.id });
assert.equal(backups.getNode('subtitle-backups').disabled, false);
assert.equal(backups.callCount(backupUrl), 3, 'list refreshed after restore');
backups.clearStatusBarHideTimer();

const mutation = createHarness({ storage: { mediaCollapsed: 'false' } });
const staleMedia = deferred();
const freshMedia = deferred();
mutation.queueMedia(staleMedia.promise);
mutation.queueMedia(freshMedia.promise);
const passiveLoad = mutation.loadMedia({ passive: true, silent: true });
const explicitRefresh = mutation.loadMedia({ silent: true, refreshDependents: false });
assert.equal(mutation.callCount('/media'), 1, 'explicit refresh joins the active passive fetch');
staleMedia.resolve([{ path: '/media/Old.mkv', type: 'movie', display_name: 'Old' }]);
await waitForTask();
assert.equal(mutation.callCount('/media'), 2, 'mutation during preload queues one fresh request');
let explicitRefreshCompleted = false;
explicitRefresh.then(() => { explicitRefreshCompleted = true; });
await Promise.resolve();
assert.equal(explicitRefreshCompleted, false, 'explicit refresh remains pending until the fresh response arrives');
freshMedia.resolve([{ path: '/media/New.mkv', type: 'movie', display_name: 'New' }]);
assert.equal(await explicitRefresh, true);
assert.equal(await passiveLoad, true);
assert.equal(mutation.getCurrentMedia()[0].display_name, 'New', 'queued refresh response wins over passive preload');

const overlap = createHarness({ storage: { mediaCollapsed: 'false' } });
const beforeSecondWrite = deferred();
overlap.queueMedia(beforeSecondWrite.promise);
overlap.queueMedia([{ path: '/media/Current.mkv', type: 'movie', display_name: 'Current' }]);
const initialRead = overlap.loadMedia();
const nextRead = overlap.refreshMediaAfterAutomationCompletion();
const lastRead = overlap.refreshMediaAfterAutomationCompletion();
beforeSecondWrite.resolve([{ path: '/media/Old.mkv', type: 'movie', display_name: 'Old' }]);
await Promise.all([initialRead, nextRead, lastRead]);
assert.equal(overlap.callCount('/media'), 2, 'overlapping writes share one trailing refresh');
assert.equal(overlap.getCurrentMedia()[0].display_name, 'Current');

const queryRace = createHarness();
const olderWorklist = deferred();
const newerWorklist = deferred();
queryRace.queueWorklist(olderWorklist.promise);
queryRace.queueWorklist(newerWorklist.promise);
queryRace.setWorklistQuery('older query');
const olderQueryLoad = queryRace.loadWorklist({ preserveSelection: true });
queryRace.setWorklistQuery('newer query');
const newerQueryLoad = queryRace.loadWorklist({ preserveSelection: true });
assert.equal(queryRace.callCount('/subtitles/worklist'), 2, 'a changed filter starts its own request');
newerWorklist.resolve(makeWorklist('newer-target'));
assert.equal(await newerQueryLoad, true);
olderWorklist.resolve(makeWorklist('older-target'));
assert.equal(await olderQueryLoad, false);
assert.equal(queryRace.getWorklistState().items[0].target_id, 'newer-target', 'the older response cannot replace newer filtered rows');

const ignored = createHarness({ storage: { mediaCollapsed: 'false', libraryFilters: '{"status":"ignored"}' } });
ignored.initFilters();
assert.equal(ignored.getNode('filter-status').value, 'all', 'retired ignored status is never posted to media search');
ignored.getNode('sort-by').value = 'date-new';
ignored.getNode('filter-query').value = 'Alpha';
await ignored.applyFilters();
assert.equal(ignored.callCount('/ignored'), 0, 'loading the library does not preload the path editor');

const pathField = ignored.getNode('ignore-viewer-text');
const ignoredRows = () => ignored.getNode('ignore-viewer-items').children;
let savedPaths = Array.from({ length: 26 }, (_, i) => '/demo/Shows/Example.' + i + '.mkv');
const lastPath = 'D:\\Films\\Night_Flight.<test>.mkv';
savedPaths.push(lastPath);
let failRead = true;
let failWrite = false;
ignored.routes({
    '/api/ignored': ({ body, method }) => {
        assert.equal(method, 'POST');
        savedPaths.push(JSON.parse(body).path);
    },
    '/api/ignored/view': ({ body }) => {
        if (failRead) throw new Error('Unavailable');
        if (body && failWrite) throw new Error('Busy');
        if (body) savedPaths = [...new Set(JSON.parse(body).text.split('\n').map(line => line.trim()).filter(Boolean))];
        return savedPaths.join('\n');
    },
    '/api/ignored/view/item': ({ body, method }) => {
        assert.equal(method, 'DELETE');
        savedPaths = savedPaths.filter(path => path !== JSON.parse(body).path);
    }
});
await ignored.setMediaMode('excluded');
assert.equal(pathField.readOnly, true);
assert.equal(ignored.getNode('edit-excluded-files').disabled, true);
assert.match(ignoredRows()[0].children[0].textContent, /Could not load/);
failRead = false;
await ignored.reloadIgnoreViewer();
assert.equal(pathField.readOnly, false);
assert.equal(pathField.value, savedPaths.join('\n'));
assert.equal(ignored.getNode('save-ignore-viewer').disabled, true);
const view = ignored.getNode('media-mode');
assert.equal(view.value, 'excluded');
const find = ignored.getNode('ignore-find');
const found = ignored.getNode('ignore-find-count');
find.dataset = { action: 'find-ignored', keydownAction: 'find-ignored-keydown' };
find.closest = () => find;
pathField.clientHeight = 180;
pathField.setSelectionRange = (start, end) => { pathField.selection = [start, end]; };
pathField.style.setProperty = (name, value) => { pathField.style[name] = value; };
pathField.style.removeProperty = name => { delete pathField.style[name]; };
const findPaths = text => {
    find.value = text;
    ignored.dispatchDelegatedAction({ type: 'input', target: find });
};
findPaths('night flight');
const settingsRows = () => ignored.getNode('excluded-file-rows').children;
assert.equal(settingsRows().length, 1);
assert.equal(settingsRows()[0].children[0].textContent, lastPath);
assert.equal(settingsRows()[0].children[1].dataset.path, lastPath);
await ignored.toggleExclusionEditor();
assert.equal(pathField.hidden, false);
assert.deepEqual(pathField.selection, [0, 0], 'show the start of the first path when opening the editor');
assert.equal(ignored.getNode('excluded-file-rows').hidden, true);
findPaths('EXAMPLE');
assert.equal(found.textContent, '1 of 26');
ignored.dispatchDelegatedAction({ type: 'keydown', target: find, key: 'Enter', shiftKey: true, preventDefault() {} });
assert.equal(found.textContent, '26 of 26');
assert.equal(pathField.style['--found-row'], 25);
assert.ok(pathField.scrollTop > 0);
findPaths('night flight');
assert.equal(found.textContent, '1 of 1');
assert.equal(pathField.style['--found-row'], 26);
assert.equal(ignored.getNode('ignore-find-next').disabled, true);
assert.equal(pathField.value, savedPaths.join('\n'), 'finding a path never filters the editable text');
assert.equal(ignored.getNode('save-ignore-viewer').disabled, true);
assert.equal(ignored.callCount('/ignored/view'), 2, 'the editor reuses the saved file list');
assert.ok(!ignored.getNode('media-pagination').classList.contains('hidden'));
ignored.getNode('media-page-size').value = '25';
ignored.showIgnoredPage(0);
assert.equal(ignoredRows().length, 25);
const ignoredNext = ignored.getNode('btn-media-next');
ignoredNext.dataset = { action: 'media-page', direction: '1' };
ignoredNext.closest = () => ignoredNext;
ignored.dispatchDelegatedAction({ type: 'click', target: ignoredNext });
assert.equal(ignored.getNode('media-page-info').textContent, 'Showing 26-27 of 27');
assert.equal(ignoredNext.disabled, true);
assert.equal(ignoredRows()[1].children[1].dataset.path, lastPath);
const draftPaths = savedPaths.slice(0, 25).join('\n');
pathField.value = draftPaths;
ignored.updateIgnoreEditor();
assert.equal(found.textContent, 'No matches', 'find searches unsaved text, not the saved list');
assert.equal(pathField.style['--found-row'], undefined);
findPaths('example.12');
assert.equal(pathField.style['--found-row'], 12);
assert.equal(ignored.getNode('save-ignore-viewer').disabled, false);
assert.match(ignored.getNode('ignore-path-count').textContent, /Unsaved paths/);
assert.ok(ignoredRows()[0].children[1].disabled);
await ignored.removeIgnoreViewerItem(lastPath);
assert.equal(ignored.callCount('/ignored/view/item'), 0, 'an unsaved edit cannot be overwritten by removal');
await ignored.setMediaMode('library');
assert.equal(ignored.getNode('filter-query').value, 'Alpha');
assert.equal(ignored.getNode('sort-by').value, 'date-new');
assert.equal(ignored.getNode('media-page-size').value, '50');
assert.equal(ignored.getNode('media-page-info').textContent, 'Showing 1-1 of 1');
await ignored.setMediaMode('excluded');
assert.equal(pathField.value, draftPaths, 'the dashboard does not overwrite the bulk editor');
assert.equal(ignored.callCount('/ignored/view'), 2);
failWrite = true;
await ignored.saveIgnoreViewer();
assert.equal(pathField.value, draftPaths);
assert.equal(ignored.getNode('save-ignore-viewer').disabled, false);
failWrite = false;
pathField.value += '\n  ' + savedPaths[0] + '  \n';
await ignored.saveIgnoreViewer();
assert.equal(pathField.value, draftPaths, 'use the saved list after the server removes duplicate paths');
assert.equal(ignored.getNode('save-ignore-viewer').disabled, true);
assert.equal(ignored.callCount('/api/settings'), 0);
await ignored.toggleExclusionEditor();
assert.equal(pathField.hidden, true);
assert.equal(ignored.getNode('media-page-info').textContent, 'Showing 1-25 of 25');
assert.equal(ignored.getNode('btn-media-prev').disabled, true);
savedPaths.push(lastPath);
await ignored.reloadIgnoreViewer();
ignored.getNode('ignored-query').value = 'night-flight';
ignored.showIgnoredPage(0);
assert.equal(ignoredRows()[0].children[1].dataset.path, lastPath, 'separator differences do not hide results');
ignored.getNode('ignored-query').value = 'NIGHT flight';
ignored.showIgnoredPage(0);
assert.equal(ignoredRows()[0].children[0].children[0].textContent, 'Night Flight <test>');
assert.equal(ignoredRows()[0].children[1].dataset.path, lastPath);
await ignored.removeIgnoreViewerItem(lastPath);
assert.equal(ignoredRows()[0].children[0].textContent, 'No matching excluded files.');
assert.equal(pathField.value, savedPaths.join('\n'));
assert.equal(ignored.callCount('/ignored/view/item'), 1);
findPaths('');
ignored.getNode('ignored-query').value = '';
await ignored.toggleExclusionEditor();
pathField.value = '';
await ignored.saveIgnoreViewer();
assert.deepEqual(savedPaths, []);
assert.equal(pathField.readOnly, false);
assert.equal(ignored.getNode('ignore-path-count').textContent, '0');
await ignored.toggleExclusionEditor();
assert.equal(settingsRows()[0].textContent, 'No excluded files.');
const addFile = ignored.getNode('new-excluded-file');
addFile.value = lastPath;
await ignored.addExcludedFile();
assert.equal(addFile.value, '');
assert.equal(ignoredRows()[0].children[1].dataset.path, lastPath);
assert.equal(settingsRows()[0].children[1].textContent, 'Restore');
addFile.value = lastPath;
await ignored.addExcludedFile();
assert.deepEqual(savedPaths, [lastPath], 'duplicate exclusions are not added');
await ignored.removeIgnoreViewerItem(lastPath);
assert.equal(ignoredRows()[0].children[0].textContent, 'No excluded files.');
assert.equal(ignored.getNode('edit-excluded-files').disabled, false);
ignored.clearStatusBarHideTimer();

const inactive = createHarness({ storage: { mediaCollapsed: 'false', worklistCollapsed: 'false' } });
await inactive.loadSummary();
inactive.showTab('settings');
await releasePreloadPaint(inactive);
assert.equal(inactive.callCount('/media'), 0, 'leaving during the paint yield defers details');
assert.equal(inactive.callCount('/subtitles/worklist'), 0);
inactive.showTab('dashboard');
await waitForTask();
assert.equal(inactive.callCount('/media'), 1);
assert.equal(inactive.callCount('/subtitles/worklist'), 1);

const restored = createHarness({ storage: { mediaCollapsed: 'false', worklistCollapsed: 'false' } });
const restoredSummary = deferred();
restored.queueSummary(restoredSummary.promise);
const restoredLoad = restored.loadSummary();
assert.equal(restored.getNode('media-section').classList.contains('collapsed'), false, 'saved expanded media state is restored before loading');
assert.equal(restored.getNode('worklist-section').classList.contains('collapsed'), false, 'saved expanded worklist state is restored before loading');
assert.equal(restored.callCount('/media'), 0, 'restored expanded sections still wait for the summary paint gate');
restoredSummary.resolve(makeSummary(20));
await restoredLoad;
assert.equal(restored.callCount('/subtitles/worklist'), 0, 'saved expanded worklist still waits for the summary paint gate');
await releasePreloadPaint(restored);
await waitForTask();
assert.ok(restored.getNode('media-list').innerHTML.includes('data-row-index="0"'), 'restored expanded media renders after preload');
assert.ok(restored.getNode('worklist-tbody').innerHTML.includes('target-1'), 'restored expanded worklist renders after preload');

const mobile = createHarness({
    mobileViewport: true,
    storage: { mediaCollapsed: 'false', worklistCollapsed: 'false', downloadedInventoryCollapsed: 'false' }
});
const mobileSummary = deferred();
mobile.queueSummary(mobileSummary.promise);
const mobileLoad = mobile.loadSummary();
mobileSummary.resolve(makeSummary(30));
await mobileLoad;
await releasePreloadPaint(mobile);
await waitForTask();
assert.equal(mobile.callCount('/media'), 0, 'mobile defers media until a search');
assert.equal(mobile.callCount('/subtitles/worklist'), 1, 'mobile loads a restored expanded worklist');
assert.ok(mobile.getNode('worklist-tbody').innerHTML.includes('target-1'), 'mobile renders the restored worklist');
assert.equal(mobile.getInventoryState().loaded, true, 'the expanded inventory remains visible on mobile');
mobile.queueMedia(media);
mobile.setMobileQuery('Movie');
await mobile.refreshMobileResults();
assert.deepEqual(lastMediaRequest(mobile), { mobile: true, query: 'Movie', limit: 20, offset: 0 });
assert.match(mobile.getNode('mobile-lite-results').innerHTML, /Showing first 20 of 1003/);
await waitForTask();
assert.ok(mobile.getNode('mobile-lite-results').innerHTML.includes('mobile-lite-result-item'));
assert.equal(mobile.getNode('media-list').innerHTML, '', 'mobile search keeps desktop media rows unrendered');
mobile.setMobileViewport(false);
mobile.syncMobileLiteMode();
await waitForTask();
assert.ok(mobile.getNode('media-list').innerHTML.includes('data-row-index="0"'), 'desktop rows render when leaving mobile mode');
assert.ok(mobile.getNode('worklist-tbody').innerHTML.includes('target-1'), 'desktop worklist renders when leaving mobile mode');
assert.equal(mobile.callCount('/media/page'), 2, 'desktop reentry requests its own page');
assert.equal(mobile.callCount('/subtitles/worklist'), 1, 'desktop reentry reuses the loaded worklist');

const mobileCollapsed = createHarness({ mobileViewport: true });
await mobileCollapsed.loadSummary();
await releasePreloadPaint(mobileCollapsed);
assert.equal(mobileCollapsed.callCount('/subtitles/worklist'), 0, 'collapsed mobile worklist defers loading');
mobileCollapsed.toggleWorklist();
await waitForTask();
assert.equal(mobileCollapsed.callCount('/subtitles/worklist'), 1);
assert.ok(mobileCollapsed.getNode('worklist-tbody').innerHTML.includes('target-1'), 'mobile expansion renders worklist rows');

const staleDetails = createHarness({
    storage: {
        mediaCollapsed: 'false',
        worklistCollapsed: 'false',
        downloadedInventoryCollapsed: 'false'
    }
});
const staleDetailsSummary = deferred();
staleDetails.queueSummary(staleDetailsSummary.promise);
const staleDetailsLoad = staleDetails.loadSummary();
staleDetailsSummary.resolve(makeSummary(30));
await staleDetailsLoad;
await releasePreloadPaint(staleDetails);
await waitForTask();
staleDetails.showTab('settings');
staleDetails.refreshWorklistAfterMediaLoad();
staleDetails.refreshDownloadedInventoryAfterMediaLoad();
assert.equal(staleDetails.getWorklistState().stale, true, 'settings-side mutation marks the visible worklist stale');
assert.equal(staleDetails.getInventoryState().stale, true, 'settings-side mutation marks the visible inventory stale');
const worklistBeforeReturn = staleDetails.callCount('/subtitles/worklist');
const inventoryBeforeReturn = staleDetails.callCount('/subtitles/downloaded');
const refreshedWorklist = deferred();
const refreshedInventory = deferred();
staleDetails.queueWorklist(refreshedWorklist.promise);
staleDetails.queueInventory(refreshedInventory.promise);
staleDetails.showTab('dashboard');
assert.equal(staleDetails.callCount('/subtitles/worklist'), worklistBeforeReturn + 1, 'Dashboard return refreshes a visible stale worklist');
assert.equal(staleDetails.callCount('/subtitles/downloaded'), inventoryBeforeReturn + 1, 'Dashboard return refreshes a visible stale inventory');
assert.ok(staleDetails.getNode('worklist-tbody').innerHTML.includes('target-1'), 'cached worklist remains rendered while refresh is pending');
refreshedWorklist.resolve(makeWorklist('fresh-target'));
refreshedInventory.resolve({
    total: 1, offset: 0, limit: 50, has_more: false,
    items: [{ media_path: '/media/Alpha.mkv', path: '/media/Alpha.en.srt', language: 'en' }],
    available_languages: []
});
await waitForTask();
assert.equal(staleDetails.getWorklistState().items[0].target_id, 'fresh-target', 'return refresh replaces stale target IDs');
assert.equal(staleDetails.getInventoryState().items[0].path, '/media/Alpha.en.srt', 'return refresh replaces stale inventory rows');

const throttledFrames = createHarness({ storage: { mediaCollapsed: 'false', worklistCollapsed: 'false' } });
const throttledSummary = deferred();
throttledFrames.queueSummary(throttledSummary.promise);
const throttledLoad = throttledFrames.loadSummary();
throttledSummary.resolve(makeSummary(12));
await throttledLoad;
assert.equal(throttledFrames.callCount('/media'), 0, 'the normal paint path waits for animation frames');
assert.equal(throttledFrames.queuedFrames(), 1);
await new Promise((resolve) => setTimeout(resolve, 300));
await waitForTask();
assert.equal(throttledFrames.getSummaryState().preloadReleased, true, 'a bounded timer releases preloads when frames are throttled');
assert.equal(throttledFrames.callCount('/media'), 1);
assert.equal(throttledFrames.callCount('/subtitles/worklist'), 1);
throttledFrames.flushFrame();
await waitForTask();
assert.equal(throttledFrames.queuedFrames(), 0, 'a late frame does not queue another paint task');
assert.equal(throttledFrames.callCount('/media'), 1, 'a late frame cannot duplicate detail fan-out');
assert.equal(throttledFrames.callCount('/subtitles/worklist'), 1, 'a late frame cannot duplicate worklist fan-out');

const initialFailure = createHarness();
initialFailure.queueSummary(Promise.reject(new Error('offline')));
await initialFailure.loadSummary();
assert.equal(initialFailure.getNode('stats-total').textContent, '— files');
assert.equal(initialFailure.getNode('dashboard-summary-status').textContent, 'Cached counts unavailable; retrying.');

console.log('frontend_dashboard_runtime: ok');
