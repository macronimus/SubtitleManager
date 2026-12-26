import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../frontend/app.js', import.meta.url), 'utf8');

class FakeClassList {
    constructor() { this.values = new Set(); }
    add(...values) { values.forEach((value) => this.values.add(value)); }
    remove(...values) { values.forEach((value) => this.values.delete(value)); }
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
        this.textContent = '';
        this.innerHTML = '';
        this.options = [];
    }
    append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }
    appendChild(node) { this.children.push(node); return node; }
    replaceChildren(...nodes) { this.children = nodes; this.childNodes = this.children; }
    querySelector() { return null; }
    querySelectorAll() { return []; }
    setAttribute(name, value) { this[name] = String(value); }
    removeAttribute() {}
    focus() { this.focused = true; }
}

const ids = [
    'media-details-modal', 'media-details-content', 'media-details-heading', 'media-details-title',
    'media-details-type-badge', 'btn-media-details-rescan', 'media-details-item-path', 'media-list',
    'stats-total', 'stats-library-summary',
    'media-page-size', 'media-page-info', 'btn-media-prev', 'btn-media-next', 'media-selection-count',
    'media-clear-selection', 'media-select-filtered', 'media-download-selected',
    'media-search-type', 'media-search-title', 'media-search-series', 'media-search-year',
    'media-search-season', 'media-search-episode', 'status-bar', 'status-bar-message'
];
const elements = new Map(ids.map((id) => [id, new FakeNode(id)]));
elements.get('media-details-modal').classList.add('hidden');

const document = {
    body: new FakeNode('body'),
    documentElement: { dataset: {}, classList: new FakeClassList() },
    activeElement: null,
    getElementById: (id) => elements.get(id) || null,
    createElement: (tag) => new FakeNode(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {}
};

const calls = [];
let detailsPayload = {
    media: { path: '/media/A.mkv', type: 'movie', display_name: 'Detected A' },
    search_metadata: {
        revision: 'a'.repeat(64),
        has_override: false,
        updated_at: null,
        detected: { type: 'movie', title: 'Detected A', series: null, year: 2021, season: null, episode: null },
        effective: { type: 'movie', title: 'Detected A', series: null, year: 2021, season: null, episode: null },
        overrides: null,
        search_safety: { identity_changed: false, suppressed_external_ids: [], hash_lookup_suppressed: false }
    },
    subtitle_inventory: [], automation_backoff: {}, next_auto_attempt: {}, age_policy: {}
};
let nextPut = null;
let nextDelete = null;
const api = async (url, options = {}) => {
    calls.push({ url, options });
    if (url.includes('/media/search-metadata')) {
        const method = String(options.method || 'GET').toUpperCase();
        if (method === 'PUT') {
            if (nextPut) return nextPut(options);
            detailsPayload = {
                ...detailsPayload,
                media: { ...detailsPayload.media, title: 'Correct Movie', year: 2020 },
                search_metadata: {
                    ...detailsPayload.search_metadata,
                    revision: 'b'.repeat(64),
                    has_override: true,
                    updated_at: '2026-09-22T13:00:00Z',
                    effective: { ...detailsPayload.search_metadata.detected, title: 'Correct Movie', year: 2020 },
                    overrides: { type: 'movie', title: 'Correct Movie', year: 2020 },
                    search_safety: { identity_changed: true, suppressed_external_ids: ['imdb_id', 'tmdb_id'], hash_lookup_suppressed: true }
                }
            };
            return { success: true, search_metadata: detailsPayload.search_metadata };
        }
        if (method === 'DELETE') {
            if (nextDelete) return nextDelete(options);
            detailsPayload = {
                ...detailsPayload,
                search_metadata: {
                    ...detailsPayload.search_metadata,
                    revision: 'c'.repeat(64),
                    has_override: false,
                    updated_at: '2026-09-22T14:00:00Z',
                    effective: detailsPayload.search_metadata.detected,
                    overrides: null,
                    search_safety: { identity_changed: false, suppressed_external_ids: [], hash_lookup_suppressed: false }
                }
            };
            return { success: true, search_metadata: detailsPayload.search_metadata };
        }
        return { success: true };
    }
    if (url.includes('/media/details')) return detailsPayload;
    if (url.endsWith('/media/page')) return { items: [], total: 0, offset: 0, limit: 50 };
    if (url.includes('/subtitles/worklist')) return { total: 0, offset: 0, limit: 50, items: [] };
    return {};
};

const window = {
    document,
    subtitleManagerApi: { requestJson: api },
    subtitleManagerModalManager: null,
    subtitleManagerFeatureFactories: null,
    matchMedia: () => ({ matches: false }),
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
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
globalThis.stage4 = {
    inventoryLabel: subtitleInventoryLabel,
    state: () => mediaDetailsModalState,
    open: openMediaDetailsModal,
    edit: beginMediaSearchMetadataEdit,
    save: saveMediaSearchMetadata,
    reset: resetMediaSearchMetadata,
    reload: reloadMediaSearchMetadata,
    type: onMediaSearchMetadataTypeChange,
    field: onMediaSearchMetadataFieldInput,
    validate: validateSearchMetadataDraft
};`, context);

assert.equal(context.stage4.inventoryLabel({ track: {stream_index: 0, codec: 'srt', kind: 'text',
    forced: true, title: 'Črke'} }), 'Stream 0 · SRT · text · Forced · Črke');
assert.equal(context.stage4.inventoryLabel({ track: {track_number: 4, codec: 'pgs', kind: 'image',
    hearing_impaired: true, default: true} }), 'Track 4 · PGS · image · Hearing impaired · Default');
assert.equal(context.stage4.inventoryLabel({ path: 'a.srt', subtitle_exists: false }), '[not found] a.srt');
assert.equal(context.stage4.validate({ type: '', title: 'Unknown', year: '' }).error, 'Choose Movie or TV episode.');
assert.equal(JSON.stringify(context.stage4.validate({ type: 'movie', title: 'Movie', year: '' }).values), JSON.stringify({
    type: 'movie', title: 'Movie', year: null
}));

await context.stage4.open('/media/A.mkv');
assert.equal(context.stage4.state().detailsPayload.search_metadata.detected.title, 'Detected A');
context.stage4.edit();

elements.get('media-search-type').value = 'movie';
elements.get('media-search-title').value = 'Correct Movie';
elements.get('media-search-year').value = '';
context.stage4.field(elements.get('media-search-title'));
context.stage4.field(elements.get('media-search-year'));
await context.stage4.save();

const put = calls.find((call) => call.options.method === 'PUT');
assert.ok(put, 'save uses the search metadata PUT endpoint');
assert.deepEqual(JSON.parse(put.options.body), {
    path: '/media/A.mkv',
    expected_revision: 'a'.repeat(64),
    overrides: { type: 'movie', title: 'Correct Movie', year: null }
});
assert.equal(calls.some((call) => call.url.includes('/subtitles/download')), false, 'save does not start a download');

nextDelete = async () => {
    const error = new Error('Media details changed; reload before resetting.');
    error.status = 409;
    error.payload = { code: 'search_metadata_stale' };
    throw error;
};
context.stage4.edit();
elements.get('media-search-type').value = 'movie';
elements.get('media-search-title').value = 'Draft survives stale reset';
elements.get('media-search-title').dataset.searchEditorControl = 'title';
context.stage4.field(elements.get('media-search-title'));
await context.stage4.reset();
const reset = calls.find((call) => call.options.method === 'DELETE');
assert.ok(reset, 'reset uses the search metadata DELETE endpoint');
assert.deepEqual(JSON.parse(reset.options.body), {
    path: '/media/A.mkv',
    expected_revision: 'b'.repeat(64)
});
assert.equal(context.stage4.state().searchMetadataResetErrorCode, 'search_metadata_stale');
assert.equal(context.stage4.state().edit.draft.title, 'Draft survives stale reset');
assert.ok(elements.get('media-details-content').innerHTML.includes('Reload details'));
const deleteCountAfterStale = calls.filter((call) => call.options.method === 'DELETE').length;
await context.stage4.reset();
assert.equal(calls.filter((call) => call.options.method === 'DELETE').length, deleteCountAfterStale, 'stale reset is not retried with the same token');
await context.stage4.reload();
assert.equal(context.stage4.state().searchMetadataResetErrorCode, '');
nextDelete = null;
await context.stage4.reset();

context.stage4.edit();
elements.get('media-search-type').value = 'episode';
context.stage4.type('episode');
elements.get('media-search-series').value = 'Correct Series';
elements.get('media-search-year').value = '2010';
elements.get('media-search-season').value = '1';
elements.get('media-search-episode').value = '2';
context.stage4.field(elements.get('media-search-series'));
context.stage4.field(elements.get('media-search-year'));
context.stage4.field(elements.get('media-search-season'));
context.stage4.field(elements.get('media-search-episode'));
nextPut = async (options) => ({ success: true, search_metadata: detailsPayload.search_metadata, echo: JSON.parse(options.body) });
await context.stage4.save();
const episodePut = calls.filter((call) => call.options.method === 'PUT').at(-1);
assert.deepEqual(JSON.parse(episodePut.options.body).overrides, {
    type: 'episode', series: 'Correct Series', year: 2010, season: 1, episode: 2
});
assert.equal(Object.hasOwn(JSON.parse(episodePut.options.body).overrides, 'title'), false, 'movie fields do not leak into episode body');

await context.stage4.edit();
elements.get('media-search-type').value = 'movie';
elements.get('media-search-title').value = 'Draft survives stale';
context.stage4.field(elements.get('media-search-title'));
nextPut = async () => {
    const error = new Error('Media details changed; reload before saving.');
    error.status = 409;
    error.payload = { code: 'search_metadata_stale' };
    throw error;
};
await context.stage4.save();
assert.equal(context.stage4.state().edit.draft.title, 'Draft survives stale');
assert.equal(context.stage4.state().edit.errorCode, 'search_metadata_stale');

console.log('frontend_stage4_runtime: ok');
