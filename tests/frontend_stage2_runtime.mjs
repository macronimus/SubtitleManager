import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../frontend/app.js', import.meta.url), 'utf8');

class FakeNode {
    constructor(id = '') {
        this.id = id;
        this.children = [];
        this.childNodes = this.children;
        this.dataset = {};
        this.options = [];
        this.className = '';
        this.classList = {
            add: () => {},
            remove: () => {},
            toggle: () => {}
        };
        this.style = {};
        this.disabled = false;
        this.textContent = '';
    }

    append(...nodes) { this.children.push(...nodes); }
    appendChild(node) { this.children.push(node); return node; }
    replaceChildren(...nodes) { this.children = nodes; this.childNodes = this.children; }
    querySelector() { return null; }
    querySelectorAll() { return []; }
    setAttribute() {}
}

const elementIds = [
    'downloaded-inventory-repair-modal',
    'downloaded-inventory-repair-summary',
    'downloaded-inventory-repair-message',
    'downloaded-inventory-repair-items',
    'btn-downloaded-inventory-repair-apply',
    'btn-downloaded-inventory-repair-refresh'
];
const elements = new Map(elementIds.map((id) => [id, new FakeNode(id)]));
const calls = [];
let resolveFirst;
let resolveSecond;
const previewOne = {
    preview_id: 'preview-one',
    scope_complete: true,
    expires_at: '2099-01-01T00:00:00Z',
    summary: { high_confidence: 1, manual: 1, blocked: 0, unmatched: 0 },
    items: [
        {
            record_id: 'record-high',
            resolution: 'high_confidence',
            recommended_candidate_id: 'candidate-high',
            candidates: [{ candidate_id: 'candidate-high', selectable: true }]
        },
        {
            record_id: 'record-manual',
            resolution: 'manual',
            candidates: [{ candidate_id: 'candidate-manual', selectable: true }]
        }
    ]
};
const previewTwo = { ...previewOne, preview_id: 'preview-two' };

const document = {
    body: new FakeNode('body'),
    documentElement: { dataset: {} },
    getElementById: (id) => elements.get(id) || new FakeNode(id),
    createElement: (tag) => new FakeNode(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {}
};
const window = {
    document,
    subtitleManagerApi: {
        requestJson: async (url) => {
            calls.push(url);
            if (calls.length === 1) return await new Promise((resolve) => { resolveFirst = () => resolve(previewOne); });
            return await new Promise((resolve) => { resolveSecond = () => resolve(previewTwo); });
        }
    },
    matchMedia: () => ({ matches: false }),
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    setTimeout,
    clearTimeout,
    addEventListener: () => {},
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
    HTMLInputElement: FakeNode,
    HTMLTextAreaElement: FakeNode,
    HTMLSelectElement: FakeNode,
    console,
    Date,
    URLSearchParams,
    setTimeout,
    clearTimeout,
    Promise
});
vm.runInContext(`${source}
globalThis.stage2 = {
    state: repairPreviewState,
    load: loadDownloadedInventoryRepairPreview,
    select: updateRepairSelection,
    render: renderDownloadedInventoryRepair,
    apply: applyDownloadedInventoryRepair,
    getSubtitlePathLabel: getDownloadedInventorySubtitlePathLabel,
    canOpenMedia: canOpenDownloadedInventoryMedia
};`, context);

const stage2 = context.stage2;
stage2.state.open = true;
const firstLoad = stage2.load();
const secondLoad = stage2.load();
await new Promise((resolve) => setTimeout(resolve, 0));
resolveFirst();
resolveSecond();
await Promise.all([firstLoad, secondLoad]);
if (stage2.state.preview.preview_id !== 'preview-two') {
    throw new Error('stale repair preview response replaced the current preview');
}
if (stage2.state.selections.get('record-high') !== 'candidate-high') {
    throw new Error('high-confidence repair was not selected by default');
}
if (stage2.state.selections.has('record-manual')) {
    throw new Error('manual repair was selected without an explicit choice');
}

stage2.select('record-manual', 'candidate-manual', { type: 'radio', checked: true });
if (stage2.state.selections.get('record-manual') !== 'candidate-manual') {
    throw new Error('manual candidate selection did not update request state');
}

if (stage2.getSubtitlePathLabel({ status: 'source_unavailable', subtitle_path: '/gone/subtitle.srt', subtitle_exists: false }) !== '[unavailable] /gone/subtitle.srt') {
    throw new Error('source-unavailable subtitle was presented as missing');
}
if (stage2.canOpenMedia({ media_in_library: true, status: 'needs_review', status_reason: 'destination_conflict' })) {
    throw new Error('retained conflict was routed to media details');
}
if (!stage2.canOpenMedia({ media_in_library: true, status: 'available', status_reason: 'present' })) {
    throw new Error('available linked media was not eligible for media details');
}

window.subtitleManagerApi.requestJson = async (url) => {
    if (url.includes('/repair/apply')) {
        const error = new Error('stale');
        error.status = 409;
        error.payload = { code: 'stale_preview' };
        throw error;
    }
    return previewTwo;
};
stage2.state.open = true;
stage2.state.preview = previewTwo;
stage2.state.selections.set('record-high', 'candidate-high');
await stage2.apply();
if (stage2.state.selections.size !== 0 || stage2.state.preview !== null || !stage2.state.error.includes('stale')) {
    throw new Error('409 apply did not invalidate selections and preview state');
}

window.subtitleManagerApi.requestJson = async (url) => {
    if (url.includes('/repair/apply')) {
        const error = new Error('projection pending');
        error.status = 503;
        error.payload = { code: 'projection_pending', metadata_committed: true };
        throw error;
    }
    if (url.includes('/media')) return [];
    return previewTwo;
};
stage2.state.open = true;
stage2.state.preview = previewTwo;
stage2.state.selections.set('record-high', 'candidate-high');
await stage2.apply();
if (stage2.state.selections.size !== 0 || stage2.state.preview !== null || !stage2.state.error.includes('Links were saved')) {
    throw new Error('projection_pending did not preserve truthful committed-state handling');
}

console.log('frontend_stage2_runtime: ok');
