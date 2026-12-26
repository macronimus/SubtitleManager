import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../frontend/app.js', import.meta.url), 'utf8');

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
        this.value = '';
        this.checked = false;
        this.disabled = false;
        this.indeterminate = false;
        this.textContent = '';
        this.innerHTML = '';
        this.options = [];
    }
    append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }
    appendChild(node) { this.children.push(node); this.childNodes = this.children; return node; }
    replaceChildren(...nodes) { this.children = nodes; this.childNodes = this.children; }
    scrollIntoView(options) { this.revealed = options; }
    querySelector() { return null; }
    querySelectorAll() { return []; }
    setAttribute(name, value) { this[name] = String(value); }
    removeAttribute() {}
}

const ids = [
    'worklist-section', 'worklist-total-badge', 'worklist-missing-badge', 'worklist-upgrade-badge',
    'worklist-language', 'worklist-query', 'worklist-include-upgrades', 'worklist-status',
    'worklist-media-type', 'worklist-sort', 'worklist-page-size', 'worklist-facets',
    'worklist-status-message', 'worklist-selection-summary', 'worklist-download-selected',
    'worklist-reset-selected', 'worklist-select-all', 'worklist-page-info', 'worklist-prev',
    'worklist-next', 'worklist-tbody', 'status-bar', 'status-bar-message', 'media-list',
    'mobile-lite-section', 'mobile-lite-stats', 'mobile-lite-results', 'app-version'
];
const elements = new Map(ids.map((id) => [id, new FakeNode(id)]));
elements.get('worklist-section').classList.remove('collapsed');
elements.get('worklist-page-size').value = '50';
elements.get('worklist-status').value = 'all';
elements.get('worklist-media-type').value = 'all';
elements.get('worklist-sort').value = 'title';

const document = {
    body: new FakeNode('body'),
    documentElement: { dataset: {}, classList: new FakeClassList() },
    getElementById: (id) => elements.get(id) || new FakeNode(id),
    createElement: (tag) => new FakeNode(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {}
};

const calls = [];
let nextGetPayload = null;
let postHandler = null;
let requestMode = 'normal';
const pendingGets = [];
const api = async (url, options = {}) => {
    calls.push({ url, options });
    if (url.endsWith('/media/page')) return { items: [], total: 0, offset: 0, limit: 50 };
    if (String(options.method || 'GET').toUpperCase() === 'POST') {
        if (postHandler) return postHandler(url, options);
        return { success: true };
    }
    if (String(url).includes('/logs')) return { entries: [] };
    if (nextGetPayload) {
        const payload = nextGetPayload;
        nextGetPayload = null;
        return payload;
    }
    if (requestMode === 'race') {
        return await new Promise((resolve) => pendingGets.push(resolve));
    }
    return { total: 0, offset: 0, limit: 50, desired_languages: ['en', 'sl'], items: [] };
};

const savedPreferences = new Map();
const localStorage = {
    getItem: (key) => savedPreferences.get(key) ?? null,
    setItem: (key, value) => savedPreferences.set(key, String(value)),
    removeItem: (key) => savedPreferences.delete(key)
};
const window = {
    document,
    subtitleManagerApi: { requestJson: api },
    matchMedia: () => ({ matches: false }),
    localStorage,
    setTimeout,
    clearTimeout,
    addEventListener() {},
    requestAnimationFrame: (callback) => setTimeout(callback, 0),
    cancelAnimationFrame: clearTimeout,
    scrollY: 0
};
window.window = window;

const context = vm.createContext({
    window,
    document,
    localStorage,
    Element: FakeNode,
    HTMLElement: FakeNode,
    HTMLButtonElement: FakeNode,
    HTMLInputElement: FakeNode,
    HTMLTextAreaElement: FakeNode,
    HTMLSelectElement: FakeNode,
    console,
    Date,
    URLSearchParams,
    Set,
    Map,
    Promise,
    Number,
    String,
    Array,
    Object,
    Math,
    Intl,
    setTimeout,
    clearTimeout
});
vm.runInContext(`${source}
globalThis.stage3 = {
    state: worklistState,
    load: loadWorklist,
    filter: onWorklistFilterChange,
    select: toggleWorklistSelection,
    download: downloadWorklistSelected,
    reset: resetWorklistSelected,
    score: worklistScoreSummary,
    evidence: renderWorklistEvidence,
    facets: renderWorklistFacets,
    init: initWorklist,
    toggle: toggleWorklist,
    isConflictBusy: isConflictBusyError,
    resolveConflict: resolveWorklistConflictSession
};`, context);

const payload = (items) => ({
    generated_at: '2026-09-22T10:00:00Z',
    total: items.length,
    offset: 0,
    limit: 50,
    desired_languages: ['en', 'sl'],
    facets: {
        language: { en: items.filter((item) => item.language === 'en').length, sl: items.filter((item) => item.language === 'sl').length },
        status: { eligible: items.filter((item) => item.status === 'eligible').length, blocked_backoff: 0, blocked_age: 0, retired: 0 },
        media_type: { movie: items.length, episode: 0, video: 0 },
        kind: { missing: items.filter((item) => item.kind === 'missing').length, upgrade: items.filter((item) => item.kind === 'upgrade').length }
    },
    operation: { busy: false, reason: null },
    items
});
const itemA = {
    target_id: 'a'.repeat(64), media_path: '/media/A.mkv', media_display_name: 'A', media_type: 'movie',
    language: 'en', kind: 'missing', reason: 'missing_required_language', status: 'eligible',
    status_reason: 'eligible_now', can_download: true, retry: { can_reset: false }, current_subtitles: []
};
const itemB = {
    target_id: 'b'.repeat(64), media_path: '/media/B.mkv', media_display_name: 'B', media_type: 'movie',
    language: 'sl', kind: 'missing', reason: 'missing_required_language', status: 'blocked_backoff',
    status_reason: 'retry_backoff', can_download: false, retry: { can_reset: true }, current_subtitles: []
};

const unknownScores = context.stage3.score({ current_subtitles: [{ score_raw: null, score_percent: null, provider: 'Provider X' }] });
assert.equal(unknownScores, 'Unknown score · Provider X');
const unknownEvidence = context.stage3.evidence({ current_subtitles: [{ score_raw: null, score_percent: null, source: 'local' }] });
assert.ok(unknownEvidence.includes('raw score unknown'));
assert.ok(unknownEvidence.includes('percentage unknown'));
assert.ok(!unknownEvidence.includes('raw 0'));
assert.ok(!unknownEvidence.includes('0%'));
assert.equal(context.stage3.isConflictBusy({
    status: 409,
    message: 'A scan or download operation is active; retry after it finishes.'
}), true);
assert.equal(context.stage3.isConflictBusy({
    status: 404,
    message: 'Conflict session not found or expired'
}), false);

nextGetPayload = payload([itemA, itemB]);
await context.stage3.load({ preserveSelection: true });
assert.equal(context.stage3.state.items.length, 2);
assert.equal(elements.get('worklist-total-badge').textContent, '2 subtitle targets');
assert.equal(elements.get('worklist-missing-badge').textContent, 'Missing 2');
assert.equal(elements.get('worklist-upgrade-badge').textContent, 'Upgrades 0');
assert.equal(elements.get('worklist-status-message').textContent, '');
const facetTexts = elements.get('worklist-facets').children.map((child) => child.textContent);
assert.ok(facetTexts.includes('Language: EN 1'));
assert.ok(facetTexts.includes('Eligible now 1'));
assert.ok(!facetTexts.some((text) => text.endsWith(' 0')));
const initialWorklistMarkup = elements.get('worklist-tbody').innerHTML;
assert.ok(initialWorklistMarkup.includes(`data-action="worklist-download-row" data-target-id="${itemB.target_id}" disabled`));
assert.ok(initialWorklistMarkup.includes(`data-action="worklist-reset-row" data-target-id="${itemB.target_id}" title="Reset retry gates for this target"`));
context.stage3.select(itemA.target_id, true);

nextGetPayload = payload([itemB, itemA]);
await context.stage3.load({ preserveSelection: true });
assert.equal(context.stage3.state.items[1].target_id, itemA.target_id);
assert.equal(context.stage3.state.selected.has(itemA.target_id), true);

context.stage3.state.items = [itemA, itemB];
context.stage3.state.selected = new Set([itemB.target_id]);
let rowDownloadBody = null;
postHandler = async (_url, options) => {
    rowDownloadBody = JSON.parse(options.body);
    return { success: true, worklist: { selected_target_ids: [itemA.target_id], submitted_target_ids: [itemA.target_id], skipped_targets: [] } };
};
nextGetPayload = payload([itemA, itemB]);
await context.stage3.download(itemA.target_id);
assert.deepEqual(rowDownloadBody, { target_ids: [itemA.target_id] }, 'row download sends only its exact target');
assert.equal(context.stage3.state.selected.has(itemB.target_id), true, 'row download preserves unrelated bulk selection');

context.stage3.state.items = [itemA, itemB];
context.stage3.state.selected = new Set([itemA.target_id]);
let rowResetBody = null;
postHandler = async (_url, options) => {
    rowResetBody = JSON.parse(options.body);
    return { success: true, reset_count: 1, unchanged_count: 0, message: 'Retry state reset for 1 subtitle target.' };
};
nextGetPayload = payload([itemA, itemB]);
await context.stage3.reset(itemB.target_id);
assert.deepEqual(rowResetBody, { target_ids: [itemB.target_id] }, 'row retry reset sends only its exact target');
assert.equal(context.stage3.state.selected.has(itemA.target_id), true, 'row retry reset preserves unrelated bulk selection');

elements.get('worklist-language').value = 'sl';
nextGetPayload = payload([itemB]);
await context.stage3.filter();
assert.equal(context.stage3.state.selected.size, 0);
assert.ok(calls.at(-1).url.includes('language=sl'));

context.stage3.state.items = [itemA, itemB];
context.stage3.state.selected = new Set([itemA.target_id, itemB.target_id]);
context.stage3.state.language = 'all';
context.stage3.state.loaded = true;
let downloadBody = null;
postHandler = async (_url, options) => {
    downloadBody = JSON.parse(options.body);
    return { success: true, worklist: { selected_target_ids: [itemA.target_id], submitted_target_ids: [itemA.target_id], skipped_targets: [] } };
};
nextGetPayload = payload([itemB]);
await context.stage3.download();
assert.deepEqual(downloadBody, { target_ids: [itemA.target_id] });

context.stage3.state.items = [itemA];
context.stage3.state.selected = new Set([itemA.target_id]);
let postCount = 0;
postHandler = async () => {
    postCount += 1;
    const error = new Error('selection changed');
    error.status = 409;
    error.payload = { code: 'selection_stale', targets: [{ target_id: itemA.target_id, reason: 'target_changed' }] };
    throw error;
};
nextGetPayload = payload([]);
await context.stage3.download();
assert.equal(postCount, 1);
assert.equal(context.stage3.state.selected.has(itemA.target_id), false);

context.stage3.state.items = [itemB];
context.stage3.state.selected = new Set([itemB.target_id]);
let resetBody = null;
postHandler = async (_url, options) => {
    resetBody = JSON.parse(options.body);
    return { success: true, reset_count: 1, unchanged_count: 0, message: 'Retry state reset for 1 subtitle target.' };
};
nextGetPayload = payload([itemB]);
await context.stage3.reset();
assert.deepEqual(resetBody, { target_ids: [itemB.target_id] });

let conflictModalCount = 0;
let conflictResolveCount = 0;
const conflictSession = { session_id: 'session-stable', conflicts: [{ conflict_id: 'conflict-1' }] };
context.openManualConflictResolutionModal = async (session) => {
    conflictModalCount += 1;
    assert.equal(session.session_id, 'session-stable');
    return ['conflict-1'];
};
context.requestManualConflictResolve = async (sessionId) => {
    conflictResolveCount += 1;
    assert.equal(sessionId, 'session-stable');
    if (conflictResolveCount === 1) {
        const error = new Error('A scan or download operation is active; retry after it finishes.');
        error.status = 409;
        error.payload = { detail: error.message };
        throw error;
    }
    return { success: true, session_id: sessionId };
};
const conflictResult = await context.stage3.resolveConflict(conflictSession, 1);
assert.equal(conflictResult.success, true);
assert.equal(conflictResolveCount, 2, 'busy conflict resolution requires an explicit second decision');
assert.equal(conflictModalCount, 2, 'busy conflict resolution reopens the same session');

requestMode = 'race';
const older = context.stage3.load({ preserveSelection: true });
await new Promise((resolve) => setTimeout(resolve, 0));
context.stage3.state.query = 'newer query';
elements.get('worklist-query').value = 'newer query';
const newer = context.stage3.load({ preserveSelection: true });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(pendingGets.length, 2, 'a changed query starts a distinct request');
pendingGets[1](payload([itemA]));
await newer;
pendingGets[0](payload([itemB]));
await older;
assert.equal(context.stage3.state.items[0].target_id, itemA.target_id, 'stale GET response was ignored');
context.stage3.state.query = '';
elements.get('worklist-query').value = '';

requestMode = 'normal';
const section = elements.get('worklist-section');
context.stage3.state.open = false;
section.classList.add('collapsed');
context.stage3.init();
assert.equal(section.classList.contains('collapsed'), true, 'new users start collapsed');
context.stage3.toggle();
assert.equal(section.classList.contains('collapsed'), false);
assert.equal(savedPreferences.get('worklistCollapsed'), 'false');
assert.equal(section.revealed.block, 'start', 'opening the worklist scrolls it into view');
section.revealed = null;
section.classList.add('collapsed');
context.stage3.state.open = false;
context.stage3.init();
assert.equal(section.classList.contains('collapsed'), false, 'saved open choice survives reload');
context.stage3.toggle();
assert.equal(savedPreferences.get('worklistCollapsed'), 'true');
assert.equal(section.revealed, null, 'restoring and collapsing the worklist do not scroll');

console.log('frontend_stage3_runtime: ok');
