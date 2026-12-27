/**
 * SubtitleManager Frontend Logic
 */

const API_BASE = '/api';
let currentSettings = {};
let currentMediaFiles = [];
let mediaMode = 'library';
const mediaPageSizes = { library: 50, excluded: 50 };
const ignoredMedia = { paths: null, page: 0, findIndex: 0, editing: false, busy: false, error: '' };
let autoScanStatusInterval = null;
const automationStatusRequests = { current: null };
const providerStatusRequests = { current: null };
let dashboardSummaryInterval = null;
let logRefreshInterval = null;
let logRequestInFlight = false;
let logRefreshPending = false;
let renderedLogSignature = null;
const logDownloadEntries = new WeakMap();
let activeTabId = 'dashboard';
let configuredLogRefreshSeconds = 3;
let activeDownloadCount = 0;
let themeTransitionTimeout = null;
let settingsBaseline = null;
let settingsDraftDirty = false;
let settingsSaving = false;
const librarySetup = { storageReady: null, settingsFailed: false, sources: null, scan: null, total: null };
let availableLanguages = null;
let subtitleLanguageModalState = null;
let mediaDetailsModalState = null;
let manualConflictModalState = null;
let mediaDetailsRequestGuard = null;
let mediaFeatureState = null;
let mediaPendingBatchController = null;
let settingsFeatureState = null;
let logsFeatureState = null;
let effectivePathMode = 'windows';
let mediaRoot = '/media';
let pathWarnings = [];
let providerCatalogState;
let providerCatalogReady = false;
let providerCatalogRequest = null;
let providerMediaTimer = null;
let providerMediaRequest = 0;
let providerStatusPollTimer = null;
let providerTestModalState = {
    provider: '',
    path: '',
    query: '',
    languages: [],
    result: null,
    error: '',
    running: false,
    stopping: false,
    controller: null
};
let providerTestRequestSequence = 0;
let providerTestRunCoordinator = {
    begin: () => null,
    current: () => null,
    requestStop: () => false,
    release: () => false
};
const providerDisclosureState = new Map();
const PROVIDER_STATUS_POLL_INTERVAL_MS = 10000;
let pathBrowserState = {
    target: null,
    currentPath: '/media'
};
let automationStatusTracker = {
    failed: false,
    scan: { running: false, lastRun: null },
    download: { running: false, lastRun: null }
};
const THEME_TRANSITION_LIST_THRESHOLD = 50;
let activityState = {
    scan: { running: false, processed: 0, total: 0, stage: null, lastSummary: null },
    download: { active: false, count: 0 },
    auto: { running: false }
};

const DASHBOARD_SUMMARY_POLL_INTERVAL_MS = 2000;
const DASHBOARD_SUMMARY_IDLE_INTERVAL_MS = 10000;
const DASHBOARD_UNCHANGED_LIMIT = 3;
let dashboardSummaryState = {
    unchanged: 0,
    intervalMs: DASHBOARD_SUMMARY_POLL_INTERVAL_MS,
    payload: null,
    loading: false,
    error: '',
    inFlight: null,
    preloadReleased: false,
    preloadsStarted: false
};
let mediaLoadCoordinator = { current: null };
let mediaLoadState = { loaded: false, stale: false, error: '', total: 0, offset: 0, limit: 50 };
let mediaSearchTimer = null;
let mediaPage = 0;
const selectedMediaPaths = new Set();
let hiddenMediaCount = 0;
let mediaSelectionRequest = null;
let worklistLoadCoordinator = { current: null };

const WORKLIST_DEFAULT_LIMIT = 50;
const WORKLIST_STATUSES = ['eligible', 'blocked_backoff', 'blocked_age', 'retired'];
const WORKLIST_MEDIA_TYPES = ['movie', 'episode', 'video'];
let worklistState = {
    open: false,
    loaded: false,
    loading: false,
    submitting: false,
    resetting: false,
    error: '',
    query: '',
    includeUpgrades: false,
    language: 'all',
    status: 'all',
    mediaType: 'all',
    sort: 'title',
    offset: 0,
    limit: WORKLIST_DEFAULT_LIMIT,
    total: 0,
    desiredLanguages: [],
    facets: { language: {}, status: {}, media_type: {}, kind: {} },
    operation: { busy: false, reason: null },
    policy: {},
    providerCooldowns: [],
    items: [],
    generatedAt: null,
    detailHeadingsOwned: false,
    stale: false,
    requestSequence: 0,
    selected: new Set()
};

// Log Viewer State
let autoScrollEnabled = true;
let logWrapEnabled = true;
const LOG_DOMAINS = ['app', 'api', 'scan', 'download', 'subliminal', 'scheduler', 'storage'];
const LOG_DISPLAY_LEVELS = ['DEBUG', 'INFO', 'ACTIVITY', 'WARNING', 'ERROR'];
let logFilterState;
const LOG_HISTORY_PAGE_SIZE = 300;
let logHistoryState;

// Filter & Sort State
let libraryFilters = {
    type: 'all',
    status: 'all',
    age: 'all',
    ageCustomInput: '6m',
    sort: 'name-asc',
    query: ''
};
const DEFAULT_CUSTOM_AGE_INPUT = '6m';
let lastValidCustomAgeInput = DEFAULT_CUSTOM_AGE_INPUT;
const DOWNLOADED_INVENTORY_DEFAULT_LIMIT = 50;
const DOWNLOADED_INVENTORY_MAX_LIMIT = 200;
const MOBILE_LITE_BREAKPOINT_QUERY = '(max-width: 960px)';
const MEDIA_SEARCH_DEBOUNCE_MS = 250;
const delegatedActionPayloads = new Map();
const delegatedActionPayloadKeysByOwner = new Map();
let nextDelegatedActionPayloadId = 0;
const mediaDetailsTextBindings = new Map();
let nextMediaDetailsTextBindingId = 0;
const mobileLiteTextBindings = new Map();
let nextMobileLiteTextBindingId = 0;
const DELEGATED_ACTION_EVENT_TYPES = Object.freeze({
    'save-settings': 'click',
    'setup-scan': 'click',
    'scan-settings': 'click',
    'review-media': 'click',
    'review-ignored': 'click',
    'manage-exclusions': 'click',
    'toggle-exclusion-editor': 'click',
    'add-excluded-file': 'click',
    'clear-media-filters': 'click',
    'open-library-count': 'click',
    'clear-worklist-filters': 'click',
    'review-providers': 'click',
    'check-folder': 'click',
    'continue-browser-path': 'click',
    'cancel-settings': 'click',
    'open-provider-test': 'click',
    'close-provider-test': 'click',
    'submit-provider-test': 'click',
    'provider-test-media-change': 'change',
    'provider-test-language-change': 'change',
    'provider-test-language-filter': 'input',
    'provider-test-query-input': 'input',
    'provider-test-more': 'click',
    'show-tab': 'click',
    'toggle-theme': 'click',
    'scan-media': 'click',
    'deep-scan-media': 'click',
    'download-all': 'click',
    'open-worklist': 'click',
    'toggle-worklist': 'click',
    'refresh-worklist': 'click',
    'worklist-query-input': 'input',
    'clear-worklist-query': 'click',
    'toggle-worklist-breakdown': 'click',
    'worklist-filter-change': 'change',
    'worklist-page-size': 'change',
    'worklist-page': 'click',
    'worklist-select-all': 'click',
    'worklist-clear-selection': 'click',
    'worklist-row-selection': 'change',
    'worklist-download-selected': 'click',
    'worklist-reset-selected': 'click',
    'worklist-download-row': 'click',
    'worklist-reset-row': 'click',
    'trigger-automation-scan': 'click',
    'trigger-automation-download': 'click',
    'preview-next-run': 'click',
    'stop-scan': 'click',
    'mobile-lite-query-input': 'input',
    'clear-mobile-lite-query': 'click',
    'toggle-logs': 'click',
    'log-filter-change': 'change',
    'toggle-all-log-domains': 'change',
    'log-domain-selection-change': 'change',
    'log-query-input': 'input',
    'log-query-keydown': 'keydown',
    'handle-filter-query-keydown': 'keydown',
    'handle-downloaded-inventory-query-keydown': 'keydown',
    'clear-log-query': 'click',
    'toggle-auto-scroll': 'click',
    'toggle-log-wrap': 'click',
    'load-logs': 'click',
    'download-logs': 'click',
    'redact-log-downloads': 'change',
    'open-log-history': 'click',
    'toggle-media-files': 'click',
    'apply-filters-input': 'input',
    'apply-filters-change': 'change',
    'media-page': 'click',
    'media-select': 'change',
    'media-select-filtered': 'click',
    'media-clear-selection': 'click',
    'media-download-selected': 'click',
    'clear-filter-query': 'click',
    'media-mode': 'change',
    'find-ignored': 'input',
    'find-ignored-keydown': 'keydown',
    'step-ignored-find': 'click',
    'clear-ignored-find': 'click',
    'media-page-size': 'change',
    'ignored-search': 'input',
    'ignored-sort': 'change',
    'clear-ignored-search': 'click',
    'refresh-ignored': 'click',
    'toggle-downloaded-inventory': 'click',
    'downloaded-inventory-filters-input': 'input',
    'downloaded-inventory-filters-change': 'change',
    'downloaded-inventory-repair': 'click',
    'downloaded-inventory-details': 'click',
    'close-inventory-details': 'click',
    'open-inventory-media': 'click',
    'close-repair-modal': 'click',
    'repair-refresh-preview': 'click',
    'repair-next-records': 'click',
    'repair-selection-toggle': 'change',
    'repair-apply': 'click',
    'toggle-all-downloaded-inventory-languages': 'change',
    'downloaded-inventory-language-change': 'change',
    'downloaded-inventory-query-input': 'input',
    'clear-downloaded-inventory-query': 'click',
    'downloaded-inventory-page-size': 'change',
    'downloaded-inventory-page': 'click',
    'edit-ignored-paths': 'input',
    'save-ignore-viewer': 'click',
    'reload-ignore-viewer': 'click',
    'open-path-browser': 'click',
    'add-path': 'click',
    'add-excluded-path': 'click',
    'add-copy-path-mapping': 'click',
    'set-theme': 'change',
    'scroll-top': 'click',
    'scroll-bottom': 'click',
    'close-confirm-modal': 'click',
    'close-manual-conflict-modal': 'click',
    'manual-conflict-accept-all': 'click',
    'manual-conflict-reject-all': 'click',
    'apply-manual-conflict-decisions': 'click',
    'close-subtitle-language-modal': 'click',
    'confirm-subtitle-language-rename': 'click',
    'rescan-media-details': 'click',
    'close-media-details': 'click',
    'copy-media-details-path': 'click',
    'ignore-media-details-item': 'click',
    'edit-media-details-search': 'click',
    'cancel-media-details-search': 'click',
    'save-media-details-search': 'click',
    'reset-media-details-search': 'click',
    'subtitle-candidate': 'click',
    'clear-rejected-subtitles': 'click',
    'reload-media-details-search': 'click',
    'media-search-type-change': 'change',
    'media-search-field-input': 'input',
    'close-path-browser': 'click',
    'path-browser-up': 'click',
    'select-current-browser-path': 'click',
    'refresh-log-history': 'click',
    'jump-to-newest-log-history': 'click',
    'close-log-history': 'click',
    'load-all-log-history': 'click',
    'log-history-filter-change': 'change',
    'toggle-all-log-history-domains': 'change',
    'log-history-domain-selection-change': 'change',
    'log-history-query-input': 'input',
    'log-history-query-keydown': 'keydown',
    'clear-log-history-query': 'click',
    'submit-log-history-search': 'click',
    'log-history-scroll': 'scroll',
    'remove-path': 'click',
    'toggle-scan-path': 'change',
    'update-scan-path': 'input',
    'remove-excluded-path': 'click',
    'toggle-excluded-path': 'change',
    'update-excluded-path': 'input',
    'remove-copy-path-mapping': 'click',
    'update-copy-path-mapping-input': 'input',
    'update-copy-path-mapping-change': 'change',
    'open-media-details': 'click',
    'load-log-history-file': 'click',
    'open-path-browser-at': 'click',
    'rescan-item': 'click',
    'copy-parent-path': 'click',
    'ignore-item': 'click',
    'download-single': 'click',
    'delete-subtitle': 'click',
    'toggle-subtitle-bad-sync': 'click',
    'copy-subdir-subtitle': 'click',
    'rename-subtitle-normalized': 'click',
    'open-subtitle-language-modal': 'click',
    'set-subtitle-language-input': 'click',
    'manual-conflict-set-decision': 'click',
    'manual-conflict-preview': 'click',
    'close-conflict-preview': 'click',
    'load-subtitle-backups': 'click',
    'restore-subtitle-backup': 'click',
    'toggle-media-verification-player': 'click',
    'media-verification-subtitle-change': 'change',
    'remove-ignore-viewer-item': 'click',
    'close-modal-on-overlay': 'click'
});

function clearDelegatedActionPayloadOwner(owner) {
    const ownerKey = String(owner || 'general');
    const keys = delegatedActionPayloadKeysByOwner.get(ownerKey);
    if (!keys) return;
    keys.forEach((key) => delegatedActionPayloads.delete(key));
    keys.clear();
}

function registerDelegatedActionPayload(owner, payload) {
    const ownerKey = String(owner || 'general');
    let keys = delegatedActionPayloadKeysByOwner.get(ownerKey);
    if (!keys) {
        keys = new Set();
        delegatedActionPayloadKeysByOwner.set(ownerKey, keys);
    }
    const key = `action-${++nextDelegatedActionPayloadId}`;
    delegatedActionPayloads.set(key, payload || {});
    keys.add(key);
    return key;
}

function applySubtitleActionMetadata(root) {
    root.querySelectorAll('[data-action="rename-subtitle-normalized"][data-action-key]').forEach((button) => {
        const payload = delegatedActionPayloads.get(String(button.dataset.actionKey || '')) || {};
        const previewPath = String(payload.previewPath || '').trim();
        button.title = previewPath
            ? `Apply normalized filename: ${previewPath}`
            : 'Apply normalized filename';
    });
}

function clearMediaDetailsTextBindings() {
    mediaDetailsTextBindings.clear();
}

function registerMediaDetailsText(value, title = null) {
    const key = `media-details-text-${++nextMediaDetailsTextBindingId}`;
    mediaDetailsTextBindings.set(key, { text: String(value ?? ''), title: title == null ? null : String(title) });
    return key;
}

function applyMediaDetailsTextBindings(root) {
    root.querySelectorAll('[data-text-binding]').forEach((element) => {
        const binding = mediaDetailsTextBindings.get(element.dataset.textBinding);
        if (!binding) return;
        element.textContent = binding.text;
        if (binding.title != null) element.title = binding.title;
    });
}

function clearMobileLiteTextBindings() {
    mobileLiteTextBindings.clear();
}

function registerMobileLiteText(value, title = null) {
    const key = `mobile-lite-text-${++nextMobileLiteTextBindingId}`;
    mobileLiteTextBindings.set(key, {
        text: String(value ?? ''),
        title: title == null ? null : String(title)
    });
    return key;
}

function applyMobileLiteTextBindings(root) {
    root.querySelectorAll('[data-mobile-text-binding]').forEach((element) => {
        const binding = mobileLiteTextBindings.get(element.dataset.mobileTextBinding);
        if (!binding) return;
        element.textContent = binding.text;
        if (binding.title != null) element.title = binding.title;
    });
}

function getDefaultDownloadedInventoryTypeCounts() {
    return {
        all: 0,
        movie: 0,
        episode: 0,
        video: 0
    };
}

let downloadedInventoryFilters = {
    mediaType: 'all',
    status: 'all',
    languages: [],
    age: 'all',
    ageCustomInput: DEFAULT_CUSTOM_AGE_INPUT,
    query: '',
    sort: 'downloaded_new',
    pageSize: DOWNLOADED_INVENTORY_DEFAULT_LIMIT
};
let lastValidDownloadedInventoryAgeInput = DEFAULT_CUSTOM_AGE_INPUT;
let downloadedInventoryState = {
    items: [],
    availableLanguages: [],
    typeCounts: getDefaultDownloadedInventoryTypeCounts(),
    statusCounts: {
        all: 0,
        available: 0,
        missing: 0,
        source_unavailable: 0,
        needs_review: 0
    },
    total: 0,
    limit: DOWNLOADED_INVENTORY_DEFAULT_LIMIT,
    offset: 0,
    hasMore: false,
    checkedAt: null,
    loading: false,
    error: '',
    loaded: false,
    stale: false,
    requestSeq: 0
};
let downloadedInventoryLoadCoordinator = { current: null };
let downloadedInventoryDetailsState = null;
let repairPreviewState = {
    open: false,
    preview: null,
    selections: new Map(),
    loading: false,
    applying: false,
    error: '',
    requestSeq: 0
};
let repairPreviewExpiryTimer = null;
let downloadedInventorySearchDebounceTimer = null;
let downloadedInventoryInitialized = false;
let downloadedInventorySpacerPx = 0;
let downloadedInventorySpacerReleaseRaf = null;
let downloadedInventorySpacerReleasePendingOnScroll = false;
let mobileLiteSearchDebounceTimer = null;
let mobileLiteState = {
    active: false,
    query: '',
    results: [],
    maxVisible: 20,
    loaded: false,
    error: '',
    total: 0
};

function initFeatureStateOwnership() {
    const factories = window.subtitleManagerFeatureFactories;
    if (!factories) return;

    settingsFeatureState = factories.createSettingsFeatureState?.() || null;
    providerTestRunCoordinator = factories.createProviderTestRunCoordinator?.() || providerTestRunCoordinator;
    if (settingsFeatureState) {
        currentSettings = settingsFeatureState.settings;
        providerCatalogState = settingsFeatureState.providerCatalog;
    }

    const logsState = factories.createLogFeatureState?.(LOG_DOMAINS, LOG_HISTORY_PAGE_SIZE) || null;
    logsFeatureState = logsState;
    if (logsState) {
        logFilterState = logsState.filter;
        logHistoryState = logsState.history;
    }

    mediaFeatureState = factories.createMediaFeatureState?.() || null;
    mediaPendingBatchController = mediaFeatureState && factories.createPendingBatchController
        ? factories.createPendingBatchController(
            mediaFeatureState,
            (tokens) => renderMediaPendingState(tokens.map((token) => token?.mediaPath))
        )
        : null;
    mediaDetailsRequestGuard = factories.createRequestSequenceGuard?.() || null;
}

function replaceCurrentSettings(settings) {
    settingsFeatureState?.replaceSettings?.(settings);
    return currentSettings;
}

const SETTINGS_TOOLTIPS = Object.freeze({
    'new-path': 'Add a scan root. Files under this path are considered for media detection.',
    'new-excluded-path': 'Exclude this folder recursively, even if it is inside a configured scan root.',
    'new-copy-source-prefix': 'Path prefix to match when translating copied paths (for example: /media/movies).',
    'new-copy-target-prefix': 'Replacement prefix for copied paths (for example: \\\\server\\share\\movies).',
    'languages': 'Desired subtitle languages as comma-separated ISO codes, for example: en,sl. Used for coverage status and download targeting.',
    'detect-subdir-external-subtitles': 'Include subtitle files found in media subdirectories as valid external subtitles.',
    'copy-subdir-subtitles-next-to-media': 'When subdirectory subtitles are detected, copy them next to the media file automatically.',
    'automation-retire-min-age-days': 'Automation retires missing subtitles only after this item age and the minimum attempt count are both reached.',
    'automation-retire-min-attempts': 'Automation attempts per media item/language before retirement is allowed. Backoff still controls retry spacing.',
    'automation-download-release-max-age-years': 'Optional release-year gate. Uses parsed media year; items with missing year are not blocked.',
    'automation-download-delay': 'Pause between media items in one download batch (manual and automation). Applied before item 2+ only; 0 disables it. Does not delay provider checks within a single item.',
    'download-min-score-percent': 'Minimum subtitle quality threshold as a percent of Subliminal hash max score (0-100).',
    'automation-upgrade-until-score-percent': 'Automation stops periodic better-subtitle checks once the existing known score reaches this percent. Manual downloads can still check for better subtitles.',
    'download-skip-wrong-fps': 'Reject subtitle candidates with mismatched FPS when provider metadata contains FPS.',
    'automation-download-dry-run': 'Automation planning/logging only. No subtitle files are written.',
    'automation-download-backoff-enabled': 'Automation-only retry backoff per item/language. Delay ladder: 0h, 6h, 24h, 3d, 7d, 14d, 30d; resets on success.',
    'automation-replace-if-better-score': 'Automation can replace existing subtitle files only when an existing known score is present and the candidate score is strictly better.',
    'scan-batch-size': 'Controls scan chunking; 0 processes files per scan path.',
    'min-video-size': 'Skip files below this size before media parsing; helps filter non-media noise.',
    'scan-cache-ttl-days': 'Retention window for cached scan metadata. 0 disables TTL aging.',
    'embedded-subtitle-parser-mode': 'Select embedded subtitle parser strategy. AUTO picks the best available parser.',
    'embedded-subtitle-detection-enabled': 'Enable embedded subtitle track detection during scans (more metadata work when enabled).',
    'scan-metadata-cache-enabled': 'Reuse unchanged scan metadata for faster rescans; disable for always-fresh scan metadata.',
    'max-path-display': 'UI-only path truncation length; does not change stored paths.',
    'log-flush-interval': 'Explicit flush cadence for buffered logs. 0 keeps automatic flushing behavior.',
    'ignore-leading-the': "Sort titles ignoring leading 'The' (UI ordering only)."
});

function makeSafeId(value) {
    let hash = 0;
    for (let i = 0; i < value.length; i++) {
        hash = ((hash << 5) - hash) + value.charCodeAt(i);
        hash |= 0;
    }
    return `item-${Math.abs(hash).toString(36)}-${value.length}`;
}

function initLogFilters() {
    setLogDownloadRedaction(true);
    const saved = localStorage.getItem('logFilterState');
    if (saved) {
        try {
            const parsed = JSON.parse(saved);
            const parsedDomains = Array.isArray(parsed.domains)
                ? parsed.domains.map(item => String(item || '').trim().toLowerCase()).filter(Boolean)
                : (parsed.domain ? [String(parsed.domain).trim().toLowerCase()] : []);
            logsFeatureState?.restoreFilter?.({
                level: String(parsed.level || ''),
                domains: parsedDomains.length ? Array.from(new Set(parsedDomains)).filter(domain => LOG_DOMAINS.includes(domain)) : [...LOG_DOMAINS],
                query: String(parsed.query || '')
            });
        } catch (error) {
            // Keep defaults on invalid state.
        }
    }
    syncLogFilterControls();
}

function initLogDomainDropdownAutoClose(detailsId, controlsSelector) {
    const detailsEl = document.getElementById(detailsId);
    if (!detailsEl) return;
    const controlsEl = document.querySelector(controlsSelector);

    document.addEventListener('click', (event) => {
        if (!detailsEl.open) return;
        if (detailsEl.contains(event.target)) return;
        detailsEl.open = false;
    });

    // Handle Escape in the dropdown before the modal's document capture listener.
    window.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && detailsEl.open) {
            if (detailsEl.contains(event.target)) {
                event.preventDefault();
                detailsEl.querySelector('summary')?.focus();
            }
            detailsEl.open = false;
        }
    }, true);

    if (controlsEl) {
        controlsEl.addEventListener('click', (event) => {
            if (!detailsEl.open) return;
            if (detailsEl.contains(event.target)) return;
            detailsEl.open = false;
        });
    }
}

function initAutomationScheduleTooltipRefresh() {
    const scheduleInputIds = ['automation-scan-schedule', 'automation-download-schedule'];
    scheduleInputIds.forEach((id) => {
        const input = document.getElementById(id);
        if (!input) return;
        input.addEventListener('mouseenter', () => checkBackgroundStatus());
        input.addEventListener('focus', () => checkBackgroundStatus());
    });
}

function applySettingsTooltips() {
    Object.entries(SETTINGS_TOOLTIPS).forEach(([id, tooltip]) => {
        const text = String(tooltip || '').trim();
        if (!text) return;
        const control = document.getElementById(id);
        if (!(control instanceof HTMLElement)) return;
        control.title = text;
        const explicitLabel = document.querySelector(`label[for="${id}"]`);
        if (explicitLabel instanceof HTMLElement) {
            explicitLabel.title = text;
        }
        const wrappedLabel = control.closest('label');
        if (wrappedLabel instanceof HTMLElement) {
            wrappedLabel.title = text;
        }
    });
}

function getLogDomainCheckboxes(scope = 'compact') {
    const selector = scope === 'history' ? '.log-history-domain-item' : '.log-domain-item';
    return Array.from(document.querySelectorAll(selector));
}

function applyLogDomainSelectionToUI(selectedDomains, scope = 'compact') {
    const selected = Array.from(new Set((selectedDomains || []).filter(domain => LOG_DOMAINS.includes(domain))));
    const domainSet = new Set(selected);
    getLogDomainCheckboxes(scope).forEach((checkbox) => {
        checkbox.checked = domainSet.has(String(checkbox.dataset.domain || '').toLowerCase());
    });

    const allCheckbox = document.getElementById(scope === 'history' ? 'log-history-domain-all' : 'log-domain-all');
    if (allCheckbox) {
        allCheckbox.checked = selected.length === LOG_DOMAINS.length;
        allCheckbox.indeterminate = selected.length > 0 && selected.length < LOG_DOMAINS.length;
    }
    updateLogDomainSummary(selected, scope);
}

function updateLogDomainSummary(selectedDomains, scope = 'compact') {
    const summaryEl = document.getElementById(scope === 'history' ? 'log-history-domain-summary' : 'log-domain-summary');
    if (!summaryEl) return;

    const selected = Array.isArray(selectedDomains) ? selectedDomains : [];
    let label = 'Sources: All';
    if (selected.length === 0) {
        label = 'Sources: None';
    } else if (selected.length === 1) {
        label = `Sources: ${selected[0]}`;
    } else if (selected.length < LOG_DOMAINS.length) {
        label = `Sources: ${selected.length} selected`;
    }
    summaryEl.textContent = label;
    summaryEl.title = selected.length ? `Sources: ${selected.join(', ')}` : 'No sources selected';
}

function getSelectedLogDomainsFromUI(scope = 'compact') {
    return getLogDomainCheckboxes(scope)
        .filter((checkbox) => checkbox.checked)
        .map((checkbox) => String(checkbox.dataset.domain || '').toLowerCase())
        .filter((domain) => LOG_DOMAINS.includes(domain));
}

function saveLogFilterState() {
    localStorage.setItem('logFilterState', JSON.stringify(logFilterState));
}

function syncLogFilterControls() {
    const compactLevelEl = document.getElementById('log-level-filter');
    const historyLevelEl = document.getElementById('log-history-level-filter');
    if (compactLevelEl) compactLevelEl.value = logFilterState.level;
    if (historyLevelEl) historyLevelEl.value = logFilterState.level;

    const compactQueryEl = document.getElementById('log-query');
    const historyQueryEl = document.getElementById('log-history-query');
    if (compactQueryEl && compactQueryEl.value !== logFilterState.query) compactQueryEl.value = logFilterState.query;
    if (historyQueryEl && historyQueryEl.value !== logFilterState.query) historyQueryEl.value = logFilterState.query;

    applyLogDomainSelectionToUI(logFilterState.domains, 'compact');
    applyLogDomainSelectionToUI(logFilterState.domains, 'history');
    updateLogQueryClearButton();
}

function getHistoryQueryForRendering() {
    return logsFeatureState?.queryForRendering?.()
        || (logHistoryState.backendSearchActive ? logHistoryState.activeBackendQuery || '' : logFilterState.query || '');
}

function tokenizeLogQuery(query) {
    const normalized = String(query || '').trim().toLowerCase();
    if (!normalized) return [];

    const tokens = [];
    const remaining = normalized.replace(/"([^"]+)"/g, (_, phrase) => {
        const normalizedPhrase = String(phrase || '').trim();
        if (normalizedPhrase) tokens.push(normalizedPhrase);
        return ' ';
    });

    remaining
        .replace(/"/g, ' ')
        .split(/\s+/)
        .map((item) => item.trim())
        .filter(Boolean)
        .forEach((item) => tokens.push(item));

    return tokens;
}

function matchesLogQuery(entry, tokens) {
    if (!Array.isArray(tokens) || tokens.length === 0) return true;
    const message = String(entry?.message || '').toLowerCase();
    const domain = String(entry?.domain || '').toLowerCase();
    const level = String(entry?.level || '').toLowerCase();
    const searchableText = `${message} ${domain} ${level}`;
    return tokens.every((token) => searchableText.includes(token));
}

function updateLogQueryClearButton() {
    const disabled = !String(logFilterState.query || '').trim();
    const compactClearButton = document.getElementById('btn-log-query-clear');
    const historyClearButton = document.getElementById('btn-log-history-query-clear');
    if (compactClearButton) compactClearButton.disabled = disabled;
    if (historyClearButton) historyClearButton.disabled = disabled;
}

function onLogQueryInput() {
    const queryInput = document.getElementById('log-query');
    logsFeatureState?.setFilterQuery?.(queryInput ? String(queryInput.value || '') : '');
    logsFeatureState?.setPendingHistoryQuery?.(logFilterState.query);
    saveLogFilterState();
    syncLogFilterControls();
    updateLogQueryClearButton();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        renderLogHistoryViewer();
    }
}

function clearLogQuery() {
    logsFeatureState?.setFilterQuery?.('');
    logsFeatureState?.setPendingHistoryQuery?.('');
    saveLogFilterState();
    syncLogFilterControls();
    updateLogQueryClearButton();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        if (logHistoryState.backendSearchActive) {
            clearLogHistoryBackendSearch().catch(() => {});
            return;
        }
        renderLogHistoryViewer();
        const queryInput = document.getElementById('log-history-query') || document.getElementById('log-query');
        if (queryInput) queryInput.focus();
        return;
    }
    const queryInput = document.getElementById('log-query');
    if (queryInput) queryInput.focus();
}

function handleLogQueryKeydown(event) {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    clearLogQuery();
}

function onLogDomainSelectionChange() {
    logsFeatureState?.setFilterDomains?.(getSelectedLogDomainsFromUI('compact'));
    saveLogFilterState();
    syncLogFilterControls();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        refreshLatestLogHistory();
    }
}

function toggleAllLogDomains(isChecked) {
    getLogDomainCheckboxes('compact').forEach((checkbox) => {
        checkbox.checked = !!isChecked;
    });
    onLogDomainSelectionChange();
}

function onLogHistoryFilterChange() {
    const levelEl = document.getElementById('log-history-level-filter');
    logsFeatureState?.setFilterLevel?.(levelEl ? String(levelEl.value || '') : '');
    saveLogFilterState();
    syncLogFilterControls();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        refreshLatestLogHistory();
    }
}

function onLogHistoryQueryInput() {
    const queryInput = document.getElementById('log-history-query');
    logsFeatureState?.setFilterQuery?.(queryInput ? String(queryInput.value || '') : '');
    logsFeatureState?.setPendingHistoryQuery?.(logFilterState.query);
    saveLogFilterState();
    syncLogFilterControls();
    updateLogQueryClearButton();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        renderLogHistoryViewer();
    }
}

function clearLogHistoryQuery() {
    clearLogHistoryBackendSearch();
}

function handleLogHistoryQueryKeydown(event) {
    if (event.key === 'Enter') {
        event.preventDefault();
        submitLogHistoryBackendSearch();
        return;
    }
    if (event.key === 'Escape') {
        event.preventDefault();
        clearLogHistoryQuery();
    }
}

function onLogHistoryDomainSelectionChange() {
    logsFeatureState?.setFilterDomains?.(getSelectedLogDomainsFromUI('history'));
    saveLogFilterState();
    syncLogFilterControls();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        refreshLatestLogHistory();
    }
}

function toggleAllLogHistoryDomains(isChecked) {
    getLogDomainCheckboxes('history').forEach((checkbox) => {
        checkbox.checked = !!isChecked;
    });
    onLogHistoryDomainSelectionChange();
}

function updateScrollFabVisibility() {
    const topBtn = document.getElementById('btn-scroll-top');
    const bottomBtn = document.getElementById('btn-scroll-bottom');
    if (!topBtn || !bottomBtn) return;

    const viewportHeight = window.innerHeight || document.documentElement.clientHeight || 0;
    const docHeight = Math.max(
        document.body.scrollHeight,
        document.documentElement.scrollHeight,
        document.body.offsetHeight,
        document.documentElement.offsetHeight
    );
    const scrollY = window.scrollY || document.documentElement.scrollTop || 0;
    const distanceToBottom = Math.max(0, docHeight - (scrollY + viewportHeight));

    topBtn.classList.toggle('hidden', scrollY <= 280);
    bottomBtn.classList.toggle('hidden', distanceToBottom <= 180);
}

function updateScrollFabOverlayOffset() {
    const container = document.getElementById('scroll-fab-container');
    const overlay = document.getElementById('status-overlay');
    if (!container || !overlay) return;
    container.classList.toggle('overlay-offset', !overlay.classList.contains('hidden'));
}

function scrollToTop() {
    window.scrollTo({ top: 0, behavior: 'smooth' });
}

function scrollToBottom() {
    const target = Math.max(
        document.body.scrollHeight,
        document.documentElement.scrollHeight
    );
    window.scrollTo({ top: target, behavior: 'smooth' });
}

function isDashboardActive() {
    return activeTabId === 'dashboard';
}

function isPageVisible() {
    return !document.hidden;
}

function shouldPollLogs() {
    return canRenderDashboardDetails('logs-section');
}

function shouldPollAutoScanStatus() {
    return isDashboardActive() && isPageVisible();
}

function shouldPollDashboardSummary() {
    return isDashboardActive() && isPageVisible();
}

function canRenderDashboardDetails(sectionId) {
    if (!isDashboardActive() || !isPageVisible()) return false;
    const section = sectionId ? document.getElementById(sectionId) : null;
    if (mobileLiteState.active && !['worklist-section', 'downloaded-inventory-section'].includes(sectionId)
        && !section?.classList.contains('mobile-revealed')) return false;
    if (!section?.classList || typeof section.classList.contains !== 'function') return true;
    return !section.classList.contains('collapsed');
}

function mergeRefreshRequestOptions(previous, next) {
    const merged = { ...(previous || {}), ...(next || {}), passive: false };
    if (previous?.silent === false || next?.silent === false) merged.silent = false;
    return merged;
}

function runCoalescedRefresh(coordinator, key, options, runAttempt) {
    const requestKey = String(key || '');
    const passive = options?.passive === true;
    const active = coordinator.current;
    if (active && active.key === requestKey) {
        // A write can finish after the current read began. Share a single trailing
        // read for all such writes, even when the first read also followed a write.
        if (!passive && (active.passive || options.afterMutation)) {
            active.queuedOptions = mergeRefreshRequestOptions(active.queuedOptions, options);
        }
        return active.promise;
    }

    if (active) active.superseded = true;
    const context = {
        key: requestKey,
        passive,
        queuedOptions: null,
        superseded: false,
        promise: null
    };
    coordinator.current = context;
    const worker = (async () => {
        let currentOptions = options || {};
        let result = false;
        do {
            context.passive = currentOptions.passive === true;
            context.queuedOptions = null;
            result = await runAttempt(currentOptions, context);
            if (coordinator.current !== context || context.superseded) break;
            currentOptions = context.queuedOptions;
        } while (currentOptions);
        return result;
    })();
    context.promise = worker.finally(() => {
        if (coordinator.current === context) coordinator.current = null;
    });
    return context.promise;
}

function yieldDashboardPaint() {
    return new Promise((resolve) => {
        let settled = false;
        let fallbackTimer = null;
        const settle = () => {
            if (settled) return;
            settled = true;
            clearTimeout(fallbackTimer);
            resolve();
        };
        const yieldTask = () => {
            if (!settled) setTimeout(settle, 0);
        };
        fallbackTimer = setTimeout(settle, 250);
        if (document.hidden || typeof window.requestAnimationFrame !== 'function') {
            yieldTask();
            return;
        }
        window.requestAnimationFrame(() => {
            if (settled) return;
            window.requestAnimationFrame(yieldTask);
        });
    });
}

async function startDashboardPreloadsAfterPaint() {
    if (dashboardSummaryState.preloadsStarted) return;
    dashboardSummaryState.preloadsStarted = true;
    await yieldDashboardPaint();
    dashboardSummaryState.preloadReleased = true;
    refreshVisibleStaleDashboardDetails();
}

function clearBackgroundPollingIntervals() {
    if (dashboardSummaryInterval) {
        clearInterval(dashboardSummaryInterval);
        dashboardSummaryInterval = null;
    }
    if (autoScanStatusInterval) {
        clearInterval(autoScanStatusInterval);
        autoScanStatusInterval = null;
    }
    if (logRefreshInterval) {
        clearInterval(logRefreshInterval);
        logRefreshInterval = null;
    }
}

function syncLogPolling() {
    if (logRefreshInterval) clearInterval(logRefreshInterval);
    logRefreshInterval = null;
    if (!shouldPollLogs()) return;
    const refreshSeconds = Math.max(1, Number(configuredLogRefreshSeconds) || 3);
    logRefreshInterval = setInterval(loadLogs, refreshSeconds * 1000);
}

function syncSummaryInterval() {
    const intervalMs = dashboardSummaryState.unchanged >= DASHBOARD_UNCHANGED_LIMIT
        ? DASHBOARD_SUMMARY_IDLE_INTERVAL_MS : DASHBOARD_SUMMARY_POLL_INTERVAL_MS;
    if (dashboardSummaryInterval && dashboardSummaryState.intervalMs === intervalMs) return;
    if (dashboardSummaryInterval) clearInterval(dashboardSummaryInterval);
    dashboardSummaryState.intervalMs = intervalMs;
    dashboardSummaryInterval = setInterval(loadDashboardSummary, intervalMs);
}

function wakeDashboardSummary() {
    dashboardSummaryState.unchanged = 0;
    if (dashboardSummaryInterval && shouldPollDashboardSummary()) syncSummaryInterval();
}

function dashboardBusy() {
    return activityState.scan.running || activityState.download.active || activityState.auto.running;
}

function syncBackgroundPolling({ immediate = false } = {}) {
    clearBackgroundPollingIntervals();
    syncProviderStatusPolling();

    if (shouldPollDashboardSummary()) {
        if (immediate) dashboardSummaryState.unchanged = 0;
        syncSummaryInterval();
    }

    if (shouldPollAutoScanStatus()) {
        autoScanStatusInterval = setInterval(checkBackgroundStatus, 5000);
    }

    syncLogPolling();

    if (immediate) {
        if (shouldPollDashboardSummary()) {
            loadDashboardSummary();
        }
        if (shouldPollAutoScanStatus()) {
            checkBackgroundStatus();
        }
        if (shouldPollLogs()) {
            loadLogs();
        }
    }
}

function delegatedActionTarget(event) {
    const target = event.target;
    return target instanceof Element ? target.closest('[data-action], [data-keydown-action]') : null;
}

function dispatchDelegatedAction(event) {
    const actionTarget = delegatedActionTarget(event);
    if (!actionTarget) return;

    const action = String(
        event.type === 'keydown' && actionTarget.dataset.keydownAction
            ? actionTarget.dataset.keydownAction
            : actionTarget.dataset.action || ''
    ).trim();
    if (DELEGATED_ACTION_EVENT_TYPES[action] !== event.type) return;
    const payload = delegatedActionPayloads.get(String(actionTarget.dataset.actionKey || '')) || {};
    const value = (key) => String(payload[key] ?? actionTarget.dataset[key] ?? '');
    const index = () => Number(actionTarget.dataset.index);
    switch (action) {
        case 'save-settings': saveSettings(); break;
        case 'setup-scan': scanSetup(); break;
        case 'scan-settings':
            revealSettingsField(document.getElementById(value('control')), value('section'));
            break;
        case 'manage-exclusions':
            revealSettingsField(document.getElementById('ignore-find'), 'paths');
            document.getElementById('settings-exclusions').scrollIntoView({ block: 'start' });
            break;
        case 'review-media':
        case 'review-ignored':
            event.preventDefault();
            if (activeTabId !== 'dashboard') showTab('dashboard');
            if (activeTabId !== 'dashboard') return;
            revealMediaFiles();
            setMediaMode(action === 'review-media' ? 'library' : 'excluded');
            refreshVisibleStaleDashboardDetails();
            break;
        case 'clear-media-filters': setMediaFilters(); break;
        case 'open-library-count': openLibraryCount(value('type'), value('status')); break;
        case 'clear-worklist-filters':
            for (const id of ['worklist-language', 'worklist-status', 'worklist-media-type']) document.getElementById(id).value = 'all';
            document.getElementById('worklist-query').value = worklistState.query = '';
            onWorklistFilterChange();
            break;
        case 'review-providers': showTab('settings'); selectSettingsSection('providers', true); break;
        case 'check-folder': checkFolderAccess(index(), actionTarget); break;
        case 'continue-browser-path': selectCurrentBrowserPath(true); break;
        case 'cancel-settings': cancelSettingsChanges(); break;
        case 'open-provider-test': openProviderTestModal(value('provider')); break;
        case 'close-provider-test': closeProviderTestModal(); break;
        case 'submit-provider-test': submitProviderTest(); break;
        case 'provider-test-media-change': onProviderTestMediaChange(actionTarget.value); break;
        case 'provider-test-language-change': onProviderTestLanguageChange(); break;
        case 'provider-test-language-filter': filterProviderTestLanguages(); break;
        case 'provider-test-query-input': onProviderTestQueryInput(actionTarget.value); break;
        case 'provider-test-more': loadProviderTestMedia(true); break;
        case 'show-tab': showTab(value('tab')); break;
        case 'toggle-theme': toggleTheme(); break;
        case 'scan-media': scanMedia(); break;
        case 'deep-scan-media': deepScanMedia(); break;
        case 'download-all': downloadAll(); break;
        case 'open-worklist': {
            showTab('dashboard');
            const section = document.getElementById('worklist-section');
            if (section.classList.contains('collapsed')) toggleWorklist();
            else scrollToDashboardSection(section);
            document.getElementById('worklist-query').focus({ preventScroll: true });
            break;
        }
        case 'toggle-worklist': toggleWorklist(); break;
        case 'refresh-worklist': loadWorklist({ preserveSelection: true }); break;
        case 'worklist-query-input': onWorklistQueryInput(); break;
        case 'clear-worklist-query': {
            const query = document.getElementById('worklist-query');
            query.value = '';
            query.focus();
            onWorklistQueryInput();
            break;
        }
        case 'toggle-worklist-breakdown': {
            const hidden = document.getElementById('worklist-facets').classList.toggle('hidden');
            actionTarget.setAttribute('aria-expanded', String(!hidden));
            break;
        }
        case 'worklist-filter-change': onWorklistFilterChange(); break;
        case 'worklist-page-size': onWorklistPageSizeChange(); break;
        case 'worklist-page': changeWorklistPage(Number(value('direction')) || 0); break;
        case 'worklist-select-all': toggleWorklistSelectAll(true); break;
        case 'worklist-clear-selection': toggleWorklistSelectAll(false); break;
        case 'worklist-row-selection': toggleWorklistSelection(value('targetId'), actionTarget.checked); break;
        case 'worklist-download-selected': downloadWorklistSelected(); break;
        case 'worklist-reset-selected': resetWorklistSelected(); break;
        case 'worklist-download-row': downloadWorklistSelected(value('targetId')); break;
        case 'worklist-reset-row': resetWorklistSelected(value('targetId')); break;
        case 'trigger-automation-scan': triggerAutomationScan(); break;
        case 'trigger-automation-download': triggerAutomationDownload(); break;
        case 'preview-next-run': previewNextRun(); break;
        case 'stop-scan': stopScan(); break;
        case 'mobile-lite-query-input': onMobileLiteQueryInput(); break;
        case 'clear-mobile-lite-query': clearMobileLiteQuery(); break;
        case 'toggle-logs': toggleLogs(); break;
        case 'log-filter-change': onLogFilterChange(); break;
        case 'toggle-all-log-domains': toggleAllLogDomains(actionTarget.checked); break;
        case 'log-domain-selection-change': onLogDomainSelectionChange(); break;
        case 'log-query-input': onLogQueryInput(); break;
        case 'log-query-keydown': handleLogQueryKeydown(event); break;
        case 'handle-filter-query-keydown': handleFilterQueryKeydown(event); break;
        case 'handle-downloaded-inventory-query-keydown': handleDownloadedInventoryQueryKeydown(event); break;
        case 'clear-log-query': clearLogQuery(); break;
        case 'toggle-auto-scroll': toggleAutoScroll(); break;
        case 'toggle-log-wrap': toggleLogWrap(); break;
        case 'load-logs': loadLogs(); break;
        case 'download-logs': downloadLogs(actionTarget); break;
        case 'redact-log-downloads': setLogDownloadRedaction(actionTarget.checked); break;
        case 'open-log-history': openLogHistoryModal(); break;
        case 'toggle-media-files': toggleMediaFiles(); break;
        case 'apply-filters-input': applyFilters(true); break;
        case 'apply-filters-change': applyFilters(); break;
        case 'media-select':
            if (mediaLoadState.stale || !currentMediaFiles.some(file => file.path === value('path'))) break;
            mediaSelectionRequest = null;
            if (actionTarget.checked) selectedMediaPaths.add(value('path'));
            else selectedMediaPaths.delete(value('path'));
            updateMediaSelection();
            break;
        case 'media-select-filtered':
            selectFilteredMedia();
            break;
        case 'media-clear-selection':
            mediaSelectionRequest = null;
            selectedMediaPaths.clear();
            hiddenMediaCount = 0;
            updateMediaSelection();
            break;
        case 'media-download-selected': downloadMediaBatch([...selectedMediaPaths], true); break;
        case 'media-mode': setMediaMode(actionTarget.value); break;
        case 'find-ignored': findIgnoredPath(0); break;
        case 'step-ignored-find': findIgnoredPath(Number(value('direction'))); break;
        case 'find-ignored-keydown':
            if (event.key === 'Enter' && !event.isComposing) {
                event.preventDefault();
                findIgnoredPath(event.shiftKey ? -1 : 1);
            }
            break;
        case 'clear-ignored-find': {
            const query = document.getElementById('ignore-find');
            query.value = '';
            findIgnoredPath(0);
            query.focus();
            break;
        }
        case 'media-page-size':
            if (mediaMode === 'excluded') showIgnoredPage(0);
            else applyFilters();
            break;
        case 'media-page':
            if (mediaMode === 'excluded') {
                showIgnoredPage(ignoredMedia.page + Number(value('direction')));
                break;
            }
            mediaPage = Math.max(0, mediaPage + Number(value('direction')));
            resetPageScroll(document.getElementById('media-list'));
            loadMedia({ passive: true });
            break;
        case 'clear-filter-query': clearFilterQuery(); break;
        case 'ignored-search':
        case 'ignored-sort': showIgnoredPage(0); break;
        case 'clear-ignored-search': {
            const query = document.getElementById('ignored-query');
            query.value = '';
            showIgnoredPage(0);
            query.focus();
            break;
        }
        case 'refresh-ignored': reloadIgnoreViewer(); break;
        case 'toggle-downloaded-inventory': toggleDownloadedInventory(); break;
        case 'downloaded-inventory-filters-input': applyDownloadedInventoryFilters(); break;
        case 'downloaded-inventory-filters-change': applyDownloadedInventoryFilters(); break;
        case 'downloaded-inventory-repair': openDownloadedInventoryRepair(); break;
        case 'downloaded-inventory-details': openDownloadedInventoryDetails(value('recordId')); break;
        case 'close-inventory-details': closeDownloadedInventoryDetails(); break;
        case 'open-inventory-media': openMediaDetailsModal(value('path')); break;
        case 'close-repair-modal': closeDownloadedInventoryRepair(); break;
        case 'repair-refresh-preview': loadDownloadedInventoryRepairPreview(); break;
        case 'repair-next-records': previewNextDownloadedInventoryRepairRecords(); break;
        case 'repair-selection-toggle': updateRepairSelection(value('recordId'), value('candidateId'), actionTarget); break;
        case 'repair-apply': applyDownloadedInventoryRepair(); break;
        case 'toggle-all-downloaded-inventory-languages': toggleAllDownloadedInventoryLanguages(actionTarget.checked); break;
        case 'downloaded-inventory-language-change': onDownloadedInventoryLanguageSelectionChange(); break;
        case 'downloaded-inventory-query-input': onDownloadedInventoryQueryInput(); break;
        case 'clear-downloaded-inventory-query': clearDownloadedInventoryQuery(); break;
        case 'downloaded-inventory-page-size': onDownloadedInventoryPageSizeChange(); break;
        case 'downloaded-inventory-page': changeDownloadedInventoryPage(Number(value('direction')) || 0); break;
        case 'toggle-exclusion-editor': toggleExclusionEditor(); break;
        case 'add-excluded-file': addExcludedFile(); break;
        case 'edit-ignored-paths': updateIgnoreEditor(); break;
        case 'save-ignore-viewer': saveIgnoreViewer(); break;
        case 'reload-ignore-viewer': reloadIgnoreViewer(); break;
        case 'open-path-browser': openPathBrowser(value('target')); break;
        case 'add-path': addPath(); break;
        case 'add-excluded-path': addExcludedPath(); break;
        case 'add-copy-path-mapping': addCopyPathMapping(); break;
        case 'set-theme': setTheme(actionTarget.value); break;
        case 'scroll-top': scrollToTop(); break;
        case 'scroll-bottom': scrollToBottom(); break;
        case 'close-confirm-modal': closeConfirmModal(false); break;
        case 'close-manual-conflict-modal': closeManualConflictModal(); break;
        case 'manual-conflict-accept-all': manualConflictAcceptAll(); break;
        case 'manual-conflict-reject-all': manualConflictRejectAll(); break;
        case 'apply-manual-conflict-decisions': applyManualConflictDecisions(); break;
        case 'close-subtitle-language-modal': closeSubtitleLanguageModal(); break;
        case 'confirm-subtitle-language-rename': confirmSubtitleLanguageRename(); break;
        case 'rescan-media-details': rescanMediaDetailsItem(); break;
        case 'close-media-details': closeMediaDetailsModal(); break;
        case 'copy-media-details-path': copyMediaDetailsPath(); break;
        case 'ignore-media-details-item': ignoreMediaDetailsItem(); break;
        case 'edit-media-details-search': beginMediaSearchMetadataEdit(); break;
        case 'cancel-media-details-search': cancelMediaSearchMetadataEdit(); break;
        case 'save-media-details-search': saveMediaSearchMetadata(); break;
        case 'reset-media-details-search': resetMediaSearchMetadata(); break;
        case 'subtitle-candidate': searchSubtitleCandidates(value('intent'), value('token')); break;
        case 'clear-rejected-subtitles': clearRejectedSubtitles(value('language')); break;
        case 'reload-media-details-search': reloadMediaSearchMetadata(); break;
        case 'media-search-type-change': onMediaSearchMetadataTypeChange(actionTarget.value); break;
        case 'media-search-field-input': onMediaSearchMetadataFieldInput(actionTarget); break;
        case 'close-path-browser': closePathBrowser(); break;
        case 'path-browser-up': pathBrowserUp(); break;
        case 'select-current-browser-path': selectCurrentBrowserPath(); break;
        case 'refresh-log-history': refreshLatestLogHistory(); break;
        case 'jump-to-newest-log-history': jumpToNewestLogHistory(); break;
        case 'close-log-history': closeLogHistoryModal(); break;
        case 'load-all-log-history': loadAllLogHistoryFiles(); break;
        case 'log-history-filter-change': onLogHistoryFilterChange(); break;
        case 'toggle-all-log-history-domains': toggleAllLogHistoryDomains(actionTarget.checked); break;
        case 'log-history-domain-selection-change': onLogHistoryDomainSelectionChange(); break;
        case 'log-history-query-input': onLogHistoryQueryInput(); break;
        case 'log-history-query-keydown': handleLogHistoryQueryKeydown(event); break;
        case 'clear-log-history-query': clearLogHistoryQuery(); break;
        case 'submit-log-history-search': submitLogHistoryBackendSearch(); break;
        case 'log-history-scroll': onLogHistoryViewerScroll(); break;
        case 'remove-path': removePath(index()); break;
        case 'toggle-scan-path': toggleScanPathEnabled(index(), actionTarget.checked); break;
        case 'update-scan-path': updateScanPathValue(index(), actionTarget.value); break;
        case 'remove-excluded-path': removeExcludedPath(index()); break;
        case 'toggle-excluded-path': toggleExcludedPathEnabled(index(), actionTarget.checked); break;
        case 'update-excluded-path': updateExcludedPathValue(index(), actionTarget.value); break;
        case 'remove-copy-path-mapping': removeCopyPathMapping(index()); break;
        case 'update-copy-path-mapping-input': updateCopyPathMapping(
            index(),
            value('key'),
            actionTarget.value
        ); break;
        case 'update-copy-path-mapping-change': updateCopyPathMapping(
            index(),
            value('key'),
            actionTarget.type === 'checkbox' ? actionTarget.checked : actionTarget.value
        ); break;
        case 'open-media-details': openMediaDetailsModal(value('path')); break;
        case 'load-log-history-file': loadLogHistoryFile(value('fileId')); break;
        case 'open-path-browser-at': openPathBrowserAt(value('path')); break;
        case 'rescan-item': rescanItem(value('path')); break;
        case 'copy-parent-path': copyParentPath(value('path')); break;
        case 'ignore-item': ignoreItem(value('path')); break;
        case 'download-single': downloadSingle(value('path')); break;
        case 'delete-subtitle': deleteSubtitle(value('videoPath'), value('language'), value('subtitlePath')); break;
        case 'toggle-subtitle-bad-sync': toggleSubtitleBadSync(value('videoPath'), value('subtitlePath'), value('badSync') === 'true'); break;
        case 'copy-subdir-subtitle': copySubdirSubtitle(value('videoPath'), value('subtitlePath'), value('language')); break;
        case 'rename-subtitle-normalized': renameSubtitleNormalized(value('videoPath'), value('subtitlePath'), value('normalizedLang'), value('normalizedLanguageName'), value('normalizedFlags'), value('previewPath')); break;
        case 'open-subtitle-language-modal': openSubtitleLanguageModal(value('videoPath'), value('subtitlePath'), value('rawLanguage')); break;
        case 'set-subtitle-language-input': setSubtitleLanguageInput(value('language')); break;
        case 'manual-conflict-preview': previewManualConflict(Number(value('rowIndex'))); break;
        case 'close-conflict-preview': closeConflictPreview(true); break;
        case 'load-subtitle-backups': loadSubtitleBackups(); break;
        case 'restore-subtitle-backup': restoreSubtitleBackup(value('id')); break;
        case 'manual-conflict-set-decision': manualConflictSetDecision(value('id'), value('decision')); break;
        case 'toggle-media-verification-player': toggleMediaVerificationPlayer(); break;
        case 'media-verification-subtitle-change': onMediaVerificationSubtitleChange(actionTarget.value); break;
        case 'remove-ignore-viewer-item': removeIgnoreViewerItem(value('path')); break;
        case 'close-modal-on-overlay':
            if (event.target === actionTarget) {
                const modalAction = value('modalAction');
                if (modalAction === 'confirm') closeConfirmModal(false);
                if (modalAction === 'provider-test') closeProviderTestModal();
                if (modalAction === 'manual-conflict') closeManualConflictModal();
                if (modalAction === 'subtitle-language') closeSubtitleLanguageModal();
                if (modalAction === 'media-details') closeMediaDetailsModal();
                if (modalAction === 'inventory-details') closeDownloadedInventoryDetails();
                if (modalAction === 'repair') closeDownloadedInventoryRepair();
                if (modalAction === 'path-browser') closePathBrowser();
                if (modalAction === 'log-history') closeLogHistoryModal();
            }
            break;
        default:
            break;
    }
}

function initDelegatedEventHandlers() {
    if (document.documentElement.dataset.delegatedEventsInitialized === 'true') return;
    document.documentElement.dataset.delegatedEventsInitialized = 'true';
    ['click', 'input', 'change', 'keydown'].forEach((eventName) => {
        document.addEventListener(eventName, dispatchDelegatedAction);
    });
    // Element scroll events do not bubble; capture only this event, without
    // suppressing target or descendant listeners.
    document.addEventListener('scroll', dispatchDelegatedAction, { capture: true, passive: true });
}

// Initialization
document.addEventListener('DOMContentLoaded', () => {
    initFeatureStateOwnership();
    initDelegatedEventHandlers();
    initTheme();
    initThemeMenuControls();
    initSettingsSections();
    initProviderStatistics();
    initSettingsDirtyTracking();
    initAutomationRulePreview();
    initSubdirSubtitleSettingsBehavior();
    initProviderSettingsBehavior();
    initLogFilters();
    initLogDomainDropdownAutoClose('log-domain-details', '#logs-content .filter-bar');
    initLogDomainDropdownAutoClose('log-download-options', '#logs-section .log-controls');
    initLogDomainDropdownAutoClose('log-history-domain-details', '#log-history-modal .log-filter-bar');
    initLogDomainDropdownAutoClose('log-history-download-options', '#log-history-modal .log-controls');
    initLogDomainDropdownAutoClose('downloaded-inventory-language-details', '#downloaded-inventory-content .filter-bar');
    initAutomationScheduleTooltipRefresh();
    initFilters();
    initDownloadedInventory();
    initCollapsible();
    initWorklist();
    window.subtitleHealth?.init();
    initMobileLite();
    showTab('dashboard');
    loadSettings();
    loadVersion();
    updateScrollFabOverlayOffset();
    updateScrollFabVisibility();

    window.addEventListener('scroll', updateScrollFabVisibility, { passive: true });
    window.addEventListener('scroll', maybeReleaseDownloadedInventorySpacerOnScroll, { passive: true });
    window.addEventListener('resize', updateScrollFabVisibility);
    window.addEventListener('resize', maybeReleaseDownloadedInventorySpacerOnScroll);
    window.addEventListener('resize', syncMobileLiteMode, { passive: true });
    window.addEventListener('orientationchange', syncMobileLiteMode, { passive: true });
    document.addEventListener('visibilitychange', () => {
        if (isPageVisible() && isDashboardActive()) {
            renderDashboardCachedViews();
            refreshVisibleStaleDashboardDetails();
        }
        syncBackgroundPolling({ immediate: isPageVisible() && isDashboardActive() });
    });
});

window.addEventListener('beforeunload', (event) => {
    if (!settingsDraftDirty && !ignoreViewerDirty()) return;
    event.preventDefault();
    event.returnValue = '';
});

function normalizeAgeMode(value) {
    const mode = String(value || 'all').trim().toLowerCase();
    return ['all', 'today', 'week', 'month', 'custom'].includes(mode) ? mode : 'all';
}

function parseCustomAgeInput(rawValue) {
    const text = String(rawValue || '').trim().toLowerCase();
    const match = text.match(/^(\d+)\s*([dwmy])?$/i);
    if (!match) return null;
    const value = parseInt(match[1], 10);
    if (!Number.isFinite(value) || value < 1) return null;
    const unit = (match[2] || 'd').toLowerCase();
    if (!['d', 'w', 'm', 'y'].includes(unit)) return null;

    let thresholdHours = value * 24;
    if (unit === 'w') {
        thresholdHours = value * 7 * 24;
    } else if (unit === 'm') {
        thresholdHours = value * 30 * 24;
    } else if (unit === 'y') {
        thresholdHours = value * 365 * 24;
    }

    return {
        value,
        unit,
        thresholdHours,
        canonical: `${value}${unit}`
    };
}

function parseLegacyCustomAgeInput(filters) {
    const rawValue = parseInt(filters?.ageCustomValue, 10);
    if (!Number.isFinite(rawValue) || rawValue < 1) return null;
    const rawUnit = String(filters?.ageCustomUnit || '').trim().toLowerCase();
    if (!['d', 'w', 'm', 'y'].includes(rawUnit)) return null;
    return parseCustomAgeInput(`${rawValue}${rawUnit}`);
}

function resolveCustomAgeInput(rawValue, fallbackRawValue = lastValidCustomAgeInput) {
    const parsed = parseCustomAgeInput(rawValue);
    if (parsed) return parsed;
    const fallbackParsed = parseCustomAgeInput(fallbackRawValue);
    if (fallbackParsed) return fallbackParsed;
    return parseCustomAgeInput(DEFAULT_CUSTOM_AGE_INPUT);
}

function mediaPageQuery() {
    const { type, status, age, query, sort, ageCustomInput } = libraryFilters;
    const ageHours = age === 'custom' ? resolveCustomAgeInput(ageCustomInput).thresholdHours
        : { today: 24, week: 168, month: 720 }[age] || null;
    const limit = mediaMode === 'library' ? Number(document.getElementById('media-page-size').value) || 50 : mediaPageSizes.library;
    return { type, status, age_hours: ageHours, query, sort, offset: mediaPage * limit, limit };
}

function updateCustomAgeControlVisibility() {
    const wrap = document.getElementById('filter-age-custom-wrap');
    if (!wrap) return;
    wrap.classList.toggle('hidden', normalizeAgeMode(libraryFilters.age) !== 'custom');
}

function initFilters() {
    const saved = localStorage.getItem('libraryFilters');
    if (saved) {
        try {
            const parsed = JSON.parse(saved);
            libraryFilters = {
                ...libraryFilters,
                ...parsed
            };
        } catch (error) {
            // Keep defaults when persisted JSON is invalid.
        }
    }
    if (libraryFilters.status === 'ignored') libraryFilters.status = 'all';
    libraryFilters.age = normalizeAgeMode(libraryFilters.age);
    const initialCustomAge = resolveCustomAgeInput(
        libraryFilters.ageCustomInput,
        parseLegacyCustomAgeInput(libraryFilters)?.canonical || DEFAULT_CUSTOM_AGE_INPUT
    );
    libraryFilters.ageCustomInput = initialCustomAge.canonical;
    lastValidCustomAgeInput = initialCustomAge.canonical;
    document.getElementById('filter-type').value = libraryFilters.type || 'all';
    document.getElementById('filter-status').value = libraryFilters.status || 'all';
    document.getElementById('filter-age').value = libraryFilters.age || 'all';
    document.getElementById('filter-age-custom-input').value = libraryFilters.ageCustomInput;
    document.getElementById('sort-by').value = libraryFilters.sort || 'name-asc';
    document.getElementById('filter-query').value = libraryFilters.query || '';
    updateCustomAgeControlVisibility();
    updateFilterQueryControls();
}

function setMediaFilters(type = 'all', status = 'all') {
    document.getElementById('filter-type').value = type;
    document.getElementById('filter-status').value = status;
    document.getElementById('filter-age').value = 'all';
    document.getElementById('filter-query').value = '';
    return applyFilters();
}

function scrollToDashboardSection(section) {
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    section.scrollIntoView({ block: 'start', inline: 'nearest', behavior: reducedMotion ? 'instant' : 'smooth' });
}

function resetPageScroll(results) {
    if (!results) return;
    results.scrollTop = 0;
    results.scrollLeft = 0;
    // On narrow screens the entire section body scrolls, including its filters.
    if (results.parentElement) results.parentElement.scrollTop = 0;
}

function revealMediaFiles() {
    const section = document.getElementById('media-section');
    if (mobileLiteState.active) {
        clearMobileLiteQuery();
        section.classList.add('mobile-revealed');
    }
    section.classList.remove('collapsed');
    localStorage.setItem('mediaCollapsed', 'false');
    section.focus({ preventScroll: true });
    scrollToDashboardSection(section);
}

function openLibraryCount(type, status) {
    revealMediaFiles();
    setMediaMode('library');
    return setMediaFilters(type, status);
}

function applyFilters(debounce = false) {
    libraryFilters.type = document.getElementById('filter-type').value;
    libraryFilters.status = document.getElementById('filter-status').value;
    libraryFilters.age = normalizeAgeMode(document.getElementById('filter-age').value);
    const customAgeInput = document.getElementById('filter-age-custom-input');
    const parsedCustomAge = parseCustomAgeInput(customAgeInput.value);
    if (parsedCustomAge) {
        libraryFilters.ageCustomInput = parsedCustomAge.canonical;
        lastValidCustomAgeInput = parsedCustomAge.canonical;
    } else {
        const fallbackCustomAge = resolveCustomAgeInput(lastValidCustomAgeInput, DEFAULT_CUSTOM_AGE_INPUT);
        libraryFilters.ageCustomInput = fallbackCustomAge.canonical;
        lastValidCustomAgeInput = fallbackCustomAge.canonical;
        customAgeInput.value = fallbackCustomAge.canonical;
    }
    libraryFilters.sort = document.getElementById('sort-by').value;
    libraryFilters.query = (document.getElementById('filter-query').value || '').trim();
    updateCustomAgeControlVisibility();
    localStorage.setItem('libraryFilters', JSON.stringify(libraryFilters));
    updateFilterQueryControls();
    mediaPage = 0;
    resetPageScroll(document.getElementById('media-list'));
    clearTimeout(mediaSearchTimer);
    mediaSearchTimer = null;
    if (!debounce) return loadMedia({ passive: true });
    invalidateMediaPage();
    updateMediaControls();
    mediaSearchTimer = setTimeout(() => {
        mediaSearchTimer = null;
        loadMedia({ passive: true });
    }, MEDIA_SEARCH_DEBOUNCE_MS);
}

function updateFilterQueryControls() {
    const clearBtn = document.getElementById('btn-filter-query-clear');
    if (!clearBtn) return;
    const hasQuery = Boolean((libraryFilters.query || '').trim());
    clearBtn.disabled = !hasQuery;
}

function createLibrarySummaryRow(type) {
    const row = document.createElement('div');
    row.className = 'library-summary-row';
    row.dataset.type = type;
    const badgesEl = document.createElement('div');
    badgesEl.className = 'library-summary-badges';
    [
        ['all', 'library-summary-label', 'All statuses'],
        ['has', 'badge badge-success', 'Has Subtitles'],
        ['partial', 'badge badge-partial', 'Partial Subtitles'],
        ['missing', 'badge badge-warning', 'Missing Subtitles']
    ].forEach(([status, className, title]) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = className;
        button.title = title;
        button.setAttribute('aria-controls', 'media-section');
        Object.assign(button.dataset, { action: 'open-library-count', type, status });
        (status === 'all' ? row : badgesEl).appendChild(button);
    });
    row.appendChild(badgesEl);
    return row;
}

function applySelectOptionCounts(selectId, countsByValue) {
    const select = document.getElementById(selectId);
    if (!select) return;
    Array.from(select.options).forEach((option) => {
        const value = String(option.value || '').trim();
        const baseLabel = option.dataset.baseLabel
            || String(option.textContent || '').replace(/\s*\(\d+\)\s*$/, '').trim();
        const rawCount = countsByValue && Object.prototype.hasOwnProperty.call(countsByValue, value)
            ? countsByValue[value]
            : 0;
        const count = Number.isFinite(Number(rawCount)) ? Number(rawCount) : 0;
        option.textContent = `${baseLabel} (${count})`;
    });
}

function clearFilterQuery() {
    const queryInput = document.getElementById('filter-query');
    if (!queryInput) return;
    queryInput.value = '';
    applyFilters();
    queryInput.focus();
}

function handleFilterQueryKeydown(event) {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    clearFilterQuery();
}

function normalizeDownloadedInventoryAgeMode(value) {
    const mode = String(value || 'all').trim().toLowerCase();
    return ['all', 'today', 'week', 'month', 'custom'].includes(mode) ? mode : 'all';
}

function normalizeDownloadedInventoryPageSize(value, fallback = DOWNLOADED_INVENTORY_DEFAULT_LIMIT) {
    const parsed = Number.parseInt(value, 10);
    if (!Number.isFinite(parsed)) {
        return Math.max(1, Math.min(DOWNLOADED_INVENTORY_MAX_LIMIT, Number(fallback) || DOWNLOADED_INVENTORY_DEFAULT_LIMIT));
    }
    return Math.max(1, Math.min(DOWNLOADED_INVENTORY_MAX_LIMIT, parsed));
}

function normalizeDownloadedInventoryTypeCounts(value) {
    const source = value && typeof value === 'object' ? value : {};
    return {
        all: Math.max(0, Number.parseInt(source.all, 10) || 0),
        movie: Math.max(0, Number.parseInt(source.movie, 10) || 0),
        episode: Math.max(0, Number.parseInt(source.episode, 10) || 0),
        video: Math.max(0, Number.parseInt(source.video, 10) || 0)
    };
}

const DOWNLOADED_INVENTORY_STATUSES = Object.freeze([
    'all',
    'available',
    'missing',
    'source_unavailable',
    'needs_review'
]);

function normalizeDownloadedInventoryStatus(value) {
    const status = String(value || 'all').trim().toLowerCase();
    return DOWNLOADED_INVENTORY_STATUSES.includes(status) ? status : 'all';
}

function normalizeDownloadedInventoryStatusCounts(value) {
    const source = value && typeof value === 'object' ? value : {};
    return DOWNLOADED_INVENTORY_STATUSES.reduce((counts, status) => {
        counts[status] = Math.max(0, Number.parseInt(source[status], 10) || 0);
        return counts;
    }, {});
}

function getDownloadedInventoryStatusLabel(status) {
    return {
        available: 'Available',
        missing: 'Missing',
        source_unavailable: 'Source unavailable',
        needs_review: 'Needs review'
    }[normalizeDownloadedInventoryStatus(status)] || 'Unknown';
}

function getDownloadedInventoryStatusBadgeClass(status) {
    return {
        available: 'badge-success',
        missing: 'badge-warning',
        source_unavailable: 'badge-info',
        needs_review: 'badge-primary'
    }[normalizeDownloadedInventoryStatus(status)] || 'badge-info';
}

function getDownloadedInventoryItemStatus(item) {
    const raw = String(item?.status || '').trim().toLowerCase();
    if (DOWNLOADED_INVENTORY_STATUSES.includes(raw) && raw !== 'all') return raw;
    return 'available';
}

function getDownloadedInventorySubtitlePathLabel(item) {
    const path = String(item?.subtitle_path || '').trim();
    const status = getDownloadedInventoryItemStatus(item);
    if (status === 'source_unavailable') return `[unavailable] ${path || 'Subtitle location unavailable'}`;
    if (status === 'missing') return `[not found] ${path || 'Subtitle path unavailable'}`;
    if (status === 'needs_review') return `[needs review] ${path || 'Subtitle path unresolved'}`;
    return path || 'Subtitle path unavailable';
}

function canOpenDownloadedInventoryMedia(item) {
    return Boolean(
        item?.media_in_library
        && getDownloadedInventoryItemStatus(item) === 'available'
        && String(item?.status_reason || '').trim().toLowerCase() === 'present'
        && !String(item?.destination_record_id || '').trim()
    );
}

function getRepairReasonLabel(reason) {
    const code = String(reason || '').trim().toLowerCase();
    const labels = {
        ambiguous_media: 'Multiple media destinations match',
        ambiguous_subtitle: 'Multiple subtitle candidates match',
        destination_conflict: 'Destination provenance conflict',
        insufficient_identity: 'Identity information is insufficient',
        source_still_exists: 'Original source still exists',
        no_candidate: 'No compatible candidate found',
        scan_incomplete: 'Scan evidence is incomplete',
        root_unavailable: 'Configured source is unavailable'
    };
    return labels[code] ? `${labels[code]} (${code})` : (code || 'Unknown reason');
}

function isProjectionPendingRepairError(error) {
    return Number(error?.status) === 503
        && (
            String(error?.payload?.code || '').trim().toLowerCase() === 'projection_pending'
            || error?.payload?.metadata_committed === true
        );
}

function clearDownloadedInventorySpacerReleaseAnimation() {
    if (downloadedInventorySpacerReleaseRaf === null) return;
    window.cancelAnimationFrame(downloadedInventorySpacerReleaseRaf);
    downloadedInventorySpacerReleaseRaf = null;
}

function getDownloadedInventoryShrinkSpacerEl() {
    const dashboardTab = document.getElementById('dashboard-tab');
    const section = document.getElementById('downloaded-inventory-section');
    if (!dashboardTab || !section || section.parentElement !== dashboardTab) return null;

    let spacerEl = document.getElementById('downloaded-inventory-shrink-spacer');
    if (!spacerEl) {
        spacerEl = document.createElement('div');
        spacerEl.id = 'downloaded-inventory-shrink-spacer';
        spacerEl.setAttribute('aria-hidden', 'true');
        spacerEl.style.display = 'none';
        spacerEl.style.height = '0px';
        spacerEl.style.width = '100%';
        spacerEl.style.pointerEvents = 'none';
        section.insertAdjacentElement('afterend', spacerEl);
    } else if (section.nextElementSibling !== spacerEl) {
        section.insertAdjacentElement('afterend', spacerEl);
    }
    return spacerEl;
}

function setDownloadedInventoryShrinkSpacer(px) {
    downloadedInventorySpacerPx = Math.max(0, Math.ceil(Number(px) || 0));
    const spacerEl = getDownloadedInventoryShrinkSpacerEl();
    if (!spacerEl) return;
    if (downloadedInventorySpacerPx <= 0) {
        spacerEl.style.height = '0px';
        spacerEl.style.display = 'none';
        downloadedInventorySpacerReleasePendingOnScroll = false;
        clearDownloadedInventorySpacerReleaseAnimation();
        return;
    }
    spacerEl.style.display = 'block';
    spacerEl.style.height = `${downloadedInventorySpacerPx}px`;
}

function isDownloadedInventorySpacerVisible() {
    const spacerEl = document.getElementById('downloaded-inventory-shrink-spacer');
    if (!spacerEl || downloadedInventorySpacerPx <= 0 || spacerEl.style.display === 'none') return false;
    const rect = spacerEl.getBoundingClientRect();
    return rect.height > 0 && rect.bottom > 0 && rect.top < window.innerHeight;
}

function startDownloadedInventorySpacerRelease() {
    if (downloadedInventorySpacerPx <= 0) {
        setDownloadedInventoryShrinkSpacer(0);
        return;
    }
    clearDownloadedInventorySpacerReleaseAnimation();
    const releaseStep = () => {
        if (downloadedInventorySpacerPx <= 0) {
            setDownloadedInventoryShrinkSpacer(0);
            downloadedInventorySpacerReleaseRaf = null;
            return;
        }
        const stepSize = Math.max(8, Math.ceil(downloadedInventorySpacerPx * 0.35));
        const nextValue = Math.max(0, downloadedInventorySpacerPx - stepSize);
        setDownloadedInventoryShrinkSpacer(nextValue);
        if (nextValue > 0) {
            downloadedInventorySpacerReleaseRaf = window.requestAnimationFrame(releaseStep);
            return;
        }
        downloadedInventorySpacerReleaseRaf = null;
    };
    downloadedInventorySpacerReleaseRaf = window.requestAnimationFrame(releaseStep);
}

function armDownloadedInventorySpacerReleaseOnScroll() {
    if (downloadedInventorySpacerPx <= 0) {
        downloadedInventorySpacerReleasePendingOnScroll = false;
        return;
    }
    downloadedInventorySpacerReleasePendingOnScroll = true;
}

function maybeReleaseDownloadedInventorySpacerOnScroll() {
    if (!downloadedInventorySpacerReleasePendingOnScroll || downloadedInventorySpacerPx <= 0) return;
    if (activeTabId !== 'dashboard') return;
    if (isDownloadedInventorySpacerVisible()) return;
    downloadedInventorySpacerReleasePendingOnScroll = false;
    startDownloadedInventorySpacerRelease();
}

function resetDownloadedInventoryShrinkSpacer() {
    downloadedInventorySpacerReleasePendingOnScroll = false;
    clearDownloadedInventorySpacerReleaseAnimation();
    setDownloadedInventoryShrinkSpacer(0);
}

function getDownloadedInventorySectionHeight() {
    const section = document.getElementById('downloaded-inventory-section');
    if (!section || section.classList.contains('collapsed')) return 0;
    return section.getBoundingClientRect().height || 0;
}

function getDownloadedInventorySectionTop() {
    const section = document.getElementById('downloaded-inventory-section');
    if (!section || section.classList.contains('collapsed')) return null;
    return section.getBoundingClientRect().top;
}

function restoreDownloadedInventoryViewportPosition(beforeTop, beforeScrollY) {
    if (activeTabId !== 'dashboard') return;
    const section = document.getElementById('downloaded-inventory-section');
    if (!section || section.classList.contains('collapsed')) return;
    const targetTop = Number(beforeTop);
    if (!Number.isFinite(targetTop)) return;

    window.requestAnimationFrame(() => {
        // A refresh must not cancel an expansion scroll or undo a user's scroll.
        if (window.scrollY !== beforeScrollY || section.classList.contains('collapsed') || activeTabId !== 'dashboard') return;
        const currentTop = section.getBoundingClientRect().top;
        const delta = currentTop - targetTop;
        if (Math.abs(delta) >= 1) {
            window.scrollBy(0, delta);
        }
    });
}

function applyDownloadedInventoryShrinkCompensation(beforeHeight) {
    const before = Math.max(0, Number(beforeHeight) || 0);
    if (before <= 0) return;
    const after = getDownloadedInventorySectionHeight();
    const shrink = Math.max(0, before - after);
    const growth = Math.max(0, after - before);
    if (shrink > 0) {
        setDownloadedInventoryShrinkSpacer(downloadedInventorySpacerPx + shrink);
        armDownloadedInventorySpacerReleaseOnScroll();
        return;
    }
    if (growth > 0 && downloadedInventorySpacerPx > 0) {
        setDownloadedInventoryShrinkSpacer(Math.max(0, downloadedInventorySpacerPx - growth));
    }
}

function normalizeDownloadedInventoryLanguageToken(value) {
    const token = normalizeLanguageToken(value) || String(value || '').trim().toLowerCase();
    return token || null;
}

function normalizeDownloadedInventoryLanguageList(values) {
    const rawValues = Array.isArray(values)
        ? values
        : String(values || '').split(/[,\s]+/);
    const seen = new Set();
    const normalized = [];
    rawValues.forEach((value) => {
        const token = normalizeDownloadedInventoryLanguageToken(value);
        if (!token || seen.has(token)) return;
        seen.add(token);
        normalized.push(token);
    });
    return normalized.sort();
}

function getDownloadedInventoryLanguageCheckboxes() {
    return Array.from(document.querySelectorAll('.downloaded-inventory-language-item'));
}

function updateDownloadedInventoryLanguageSummary(selectedLanguages) {
    const summaryEl = document.getElementById('downloaded-inventory-language-summary');
    if (!summaryEl) return;

    const selected = normalizeDownloadedInventoryLanguageList(selectedLanguages);
    if (selected.length === 0) {
        summaryEl.textContent = 'Lang: All';
        summaryEl.title = 'All downloaded subtitle languages';
        return;
    }

    if (selected.length === 1) {
        const single = String(selected[0] || '').toUpperCase();
        summaryEl.textContent = `Lang: ${single}`;
        summaryEl.title = `Language filter: ${single}`;
        return;
    }

    summaryEl.textContent = `Lang: ${selected.length} selected`;
    summaryEl.title = `Language filter: ${selected.map((token) => token.toUpperCase()).join(', ')}`;
}

function syncDownloadedInventoryLanguageSelectionUI() {
    const selected = normalizeDownloadedInventoryLanguageList(downloadedInventoryFilters.languages);
    const selectedSet = new Set(selected);
    const checkboxes = getDownloadedInventoryLanguageCheckboxes();
    let selectedKnownCount = 0;

    checkboxes.forEach((checkbox) => {
        const token = normalizeDownloadedInventoryLanguageToken(checkbox.dataset.language);
        const checked = Boolean(token && selectedSet.has(token));
        checkbox.checked = checked;
        if (checked) selectedKnownCount += 1;
    });

    const allCheckbox = document.getElementById('downloaded-inventory-language-all');
    if (allCheckbox) {
        const availableCount = checkboxes.length;
        allCheckbox.checked = selected.length === 0;
        allCheckbox.indeterminate = selected.length > 0 && selectedKnownCount > 0 && selectedKnownCount < availableCount;
    }

    updateDownloadedInventoryLanguageSummary(selected);
}

function renderDownloadedInventoryLanguageOptions() {
    const optionsWrap = document.getElementById('downloaded-inventory-language-options');
    if (!optionsWrap) return;

    const available = normalizeDownloadedInventoryLanguageList(downloadedInventoryState.availableLanguages);
    optionsWrap.innerHTML = '';

    if (available.length === 0) {
        const emptyEl = document.createElement('p');
        emptyEl.className = 'downloaded-inventory-language-empty text-tertiary';
        emptyEl.textContent = 'No downloaded languages';
        optionsWrap.appendChild(emptyEl);
        syncDownloadedInventoryLanguageSelectionUI();
        return;
    }

    available.forEach((languageToken) => {
        const labelEl = document.createElement('label');
        labelEl.className = 'log-domain-option';

        const inputEl = document.createElement('input');
        inputEl.type = 'checkbox';
        inputEl.className = 'downloaded-inventory-language-item';
        inputEl.dataset.action = 'downloaded-inventory-language-change';
        inputEl.dataset.language = languageToken;

        const textEl = document.createElement('span');
        textEl.textContent = languageToken.toUpperCase();

        labelEl.appendChild(inputEl);
        labelEl.appendChild(textEl);
        optionsWrap.appendChild(labelEl);
    });

    syncDownloadedInventoryLanguageSelectionUI();
}

function getSelectedDownloadedInventoryLanguagesFromUI() {
    return normalizeDownloadedInventoryLanguageList(
        getDownloadedInventoryLanguageCheckboxes()
            .filter((checkbox) => checkbox.checked)
            .map((checkbox) => checkbox.dataset.language)
    );
}

function getRepairConflictMessage(error) {
    const code = String(error?.payload?.code || '').trim().toLowerCase();
    if (code === 'repair_busy') return 'Repair is busy while another scan or download is active; refresh the preview when it finishes.';
    if (code === 'preview_expired') return 'Repair preview expired; refresh the preview.';
    return 'Repair preview is stale; refresh the preview.';
}

function toggleAllDownloadedInventoryLanguages(checked) {
    if (!downloadedInventoryInitialized) return;
    if (!checked) {
        const allCheckbox = document.getElementById('downloaded-inventory-language-all');
        if (allCheckbox) allCheckbox.checked = true;
        return;
    }
    downloadedInventoryFilters.languages = [];
    syncDownloadedInventoryLanguageSelectionUI();
    applyDownloadedInventoryFilters({ resetOffset: true });
}

function onDownloadedInventoryLanguageSelectionChange() {
    if (!downloadedInventoryInitialized) return;
    downloadedInventoryFilters.languages = getSelectedDownloadedInventoryLanguagesFromUI();
    syncDownloadedInventoryLanguageSelectionUI();
    applyDownloadedInventoryFilters({ resetOffset: true });
}

function resolveDownloadedInventoryCustomAgeInput(rawValue, fallbackRawValue = lastValidDownloadedInventoryAgeInput) {
    const parsed = parseCustomAgeInput(rawValue);
    if (parsed) return parsed;
    const fallbackParsed = parseCustomAgeInput(fallbackRawValue);
    if (fallbackParsed) return fallbackParsed;
    return parseCustomAgeInput(DEFAULT_CUSTOM_AGE_INPUT);
}

function getDownloadedInventoryEffectiveAgeFilter(filters) {
    const mode = normalizeDownloadedInventoryAgeMode(filters?.age);
    if (mode === 'today') return { mode, maxAgeHours: 24 };
    if (mode === 'week') return { mode, maxAgeHours: 168 };
    if (mode === 'month') return { mode, maxAgeHours: 720 };
    if (mode !== 'custom') return { mode, maxAgeHours: null };
    const resolved = resolveDownloadedInventoryCustomAgeInput(filters?.ageCustomInput);
    return {
        mode: 'custom',
        maxAgeHours: resolved.thresholdHours,
        input: resolved.canonical
    };
}

function updateDownloadedInventoryCustomAgeControlVisibility() {
    const wrap = document.getElementById('downloaded-inventory-filter-age-custom-wrap');
    if (!wrap) return;
    wrap.classList.toggle('hidden', normalizeDownloadedInventoryAgeMode(downloadedInventoryFilters.age) !== 'custom');
}

function updateDownloadedInventoryQueryControls() {
    const clearBtn = document.getElementById('btn-downloaded-inventory-query-clear');
    if (!clearBtn) return;
    const hasQuery = Boolean((downloadedInventoryFilters.query || '').trim());
    clearBtn.disabled = !hasQuery;
}

function initDownloadedInventory() {
    const saved = localStorage.getItem('downloadedInventoryFilters');
    if (saved) {
        try {
            const parsed = JSON.parse(saved);
            downloadedInventoryFilters = {
                ...downloadedInventoryFilters,
                ...parsed
            };
            if (Object.prototype.hasOwnProperty.call(downloadedInventoryFilters, 'provider')) {
                delete downloadedInventoryFilters.provider;
            }
            downloadedInventoryFilters.languages = normalizeDownloadedInventoryLanguageList(
                downloadedInventoryFilters.languages
            );
            if (
                downloadedInventoryFilters.languages.length === 0
                && Object.prototype.hasOwnProperty.call(downloadedInventoryFilters, 'language')
            ) {
                downloadedInventoryFilters.languages = normalizeDownloadedInventoryLanguageList(downloadedInventoryFilters.language);
            }
            if (Object.prototype.hasOwnProperty.call(downloadedInventoryFilters, 'language')) {
                delete downloadedInventoryFilters.language;
            }
        } catch (error) {
            // Ignore malformed persisted state and keep defaults.
        }
    }

    downloadedInventoryFilters.mediaType = String(downloadedInventoryFilters.mediaType || 'all').trim().toLowerCase();
    if (!['all', 'movie', 'episode', 'video'].includes(downloadedInventoryFilters.mediaType)) {
        downloadedInventoryFilters.mediaType = 'all';
    }
    downloadedInventoryFilters.status = normalizeDownloadedInventoryStatus(downloadedInventoryFilters.status);
    downloadedInventoryFilters.age = normalizeDownloadedInventoryAgeMode(downloadedInventoryFilters.age);
    const customAge = resolveDownloadedInventoryCustomAgeInput(downloadedInventoryFilters.ageCustomInput);
    downloadedInventoryFilters.ageCustomInput = customAge.canonical;
    lastValidDownloadedInventoryAgeInput = customAge.canonical;
    downloadedInventoryFilters.sort = String(downloadedInventoryFilters.sort || 'downloaded_new').trim().toLowerCase();
    if (!['downloaded_new', 'downloaded_old', 'score_desc', 'score_asc', 'media_name_asc', 'media_name_desc'].includes(downloadedInventoryFilters.sort)) {
        downloadedInventoryFilters.sort = 'downloaded_new';
    }
    downloadedInventoryFilters.languages = normalizeDownloadedInventoryLanguageList(downloadedInventoryFilters.languages);
    downloadedInventoryFilters.pageSize = normalizeDownloadedInventoryPageSize(downloadedInventoryFilters.pageSize);

    const typeEl = document.getElementById('downloaded-inventory-filter-type');
    const statusEl = document.getElementById('downloaded-inventory-filter-status');
    const ageEl = document.getElementById('downloaded-inventory-filter-age');
    const ageCustomEl = document.getElementById('downloaded-inventory-filter-age-custom-input');
    const queryEl = document.getElementById('downloaded-inventory-filter-query');
    const sortEl = document.getElementById('downloaded-inventory-sort');
    const pageSizeEl = document.getElementById('downloaded-inventory-page-size');

    if (typeEl) typeEl.value = downloadedInventoryFilters.mediaType;
    if (statusEl) statusEl.value = downloadedInventoryFilters.status;
    if (ageEl) ageEl.value = downloadedInventoryFilters.age;
    if (ageCustomEl) ageCustomEl.value = downloadedInventoryFilters.ageCustomInput;
    if (queryEl) queryEl.value = downloadedInventoryFilters.query || '';
    if (sortEl) sortEl.value = downloadedInventoryFilters.sort;
    if (pageSizeEl) pageSizeEl.value = String(downloadedInventoryFilters.pageSize);

    downloadedInventoryState.limit = downloadedInventoryFilters.pageSize;
    downloadedInventoryState.offset = 0;
    downloadedInventoryInitialized = true;
    updateDownloadedInventoryCustomAgeControlVisibility();
    updateDownloadedInventoryQueryControls();
    downloadedInventoryState.typeCounts = getDefaultDownloadedInventoryTypeCounts();
    downloadedInventoryState.statusCounts = normalizeDownloadedInventoryStatusCounts();
    applySelectOptionCounts('downloaded-inventory-filter-type', downloadedInventoryState.typeCounts);
    applySelectOptionCounts('downloaded-inventory-filter-status', downloadedInventoryState.statusCounts);
    renderDownloadedInventoryLanguageOptions();
}

function applyDownloadedInventoryFilters(options = {}) {
    if (!downloadedInventoryInitialized) return;
    const resetOffset = options.resetOffset !== false;
    const debounceMs = Number.isFinite(Number(options.debounceMs)) ? Number(options.debounceMs) : 0;

    downloadedInventoryFilters.mediaType = String(document.getElementById('downloaded-inventory-filter-type')?.value || 'all').trim().toLowerCase();
    downloadedInventoryFilters.status = normalizeDownloadedInventoryStatus(
        document.getElementById('downloaded-inventory-filter-status')?.value || 'all'
    );
    downloadedInventoryFilters.languages = getSelectedDownloadedInventoryLanguagesFromUI();
    downloadedInventoryFilters.age = normalizeDownloadedInventoryAgeMode(document.getElementById('downloaded-inventory-filter-age')?.value || 'all');

    const customAgeInput = document.getElementById('downloaded-inventory-filter-age-custom-input');
    const parsedCustomAge = parseCustomAgeInput(customAgeInput?.value || '');
    if (parsedCustomAge) {
        downloadedInventoryFilters.ageCustomInput = parsedCustomAge.canonical;
        lastValidDownloadedInventoryAgeInput = parsedCustomAge.canonical;
    } else {
        const fallbackCustomAge = resolveDownloadedInventoryCustomAgeInput(lastValidDownloadedInventoryAgeInput, DEFAULT_CUSTOM_AGE_INPUT);
        downloadedInventoryFilters.ageCustomInput = fallbackCustomAge.canonical;
        lastValidDownloadedInventoryAgeInput = fallbackCustomAge.canonical;
        if (customAgeInput) customAgeInput.value = fallbackCustomAge.canonical;
    }

    downloadedInventoryFilters.query = String(document.getElementById('downloaded-inventory-filter-query')?.value || '').trim();
    downloadedInventoryFilters.sort = String(document.getElementById('downloaded-inventory-sort')?.value || 'downloaded_new').trim().toLowerCase();
    downloadedInventoryFilters.pageSize = normalizeDownloadedInventoryPageSize(
        document.getElementById('downloaded-inventory-page-size')?.value,
        downloadedInventoryState.limit
    );

    downloadedInventoryState.limit = downloadedInventoryFilters.pageSize;
    if (resetOffset) {
        downloadedInventoryState.offset = 0;
    }

    localStorage.setItem('downloadedInventoryFilters', JSON.stringify(downloadedInventoryFilters));
    updateDownloadedInventoryCustomAgeControlVisibility();
    updateDownloadedInventoryQueryControls();

    if (downloadedInventorySearchDebounceTimer) {
        clearTimeout(downloadedInventorySearchDebounceTimer);
        downloadedInventorySearchDebounceTimer = null;
    }
    if (debounceMs > 0) {
        downloadedInventorySearchDebounceTimer = setTimeout(() => {
            loadDownloadedInventoryPage({ preserveOffset: !resetOffset }).catch(() => {});
        }, debounceMs);
        return;
    }
    loadDownloadedInventoryPage({ preserveOffset: !resetOffset }).catch(() => {});
}

function onDownloadedInventoryQueryInput() {
    updateDownloadedInventoryQueryControls();
    applyDownloadedInventoryFilters({ resetOffset: true, debounceMs: 250 });
}

function handleDownloadedInventoryQueryKeydown(event) {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    clearDownloadedInventoryQuery();
}

function clearDownloadedInventoryQuery() {
    const queryInput = document.getElementById('downloaded-inventory-filter-query');
    if (!queryInput) return;
    queryInput.value = '';
    applyDownloadedInventoryFilters({ resetOffset: true });
    queryInput.focus();
}

function onDownloadedInventoryPageSizeChange() {
    resetPageScroll(document.querySelector('.downloaded-inventory-table-wrap'));
    applyDownloadedInventoryFilters({ resetOffset: true });
}

function changeDownloadedInventoryPage(direction) {
    if (!downloadedInventoryInitialized) return;
    const step = Number.parseInt(direction, 10);
    if (!Number.isFinite(step) || step === 0) return;
    if (step > 0 && !downloadedInventoryState.hasMore) return;
    const nextOffset = Math.max(0, downloadedInventoryState.offset + (step * downloadedInventoryState.limit));
    if (nextOffset === downloadedInventoryState.offset) return;
    downloadedInventoryState.offset = nextOffset;
    resetPageScroll(document.querySelector('.downloaded-inventory-table-wrap'));
    loadDownloadedInventoryPage({ preserveOffset: true }).catch(() => {});
}

function buildDownloadedInventoryUrl() {
    const params = new URLSearchParams();
    params.set('limit', String(downloadedInventoryState.limit));
    params.set('offset', String(downloadedInventoryState.offset));
    params.set('sort', downloadedInventoryFilters.sort || 'downloaded_new');
    if (downloadedInventoryFilters.query) params.set('query', downloadedInventoryFilters.query);
    if (downloadedInventoryFilters.mediaType && downloadedInventoryFilters.mediaType !== 'all') {
        params.set('media_type', downloadedInventoryFilters.mediaType);
    }
    params.set('status', normalizeDownloadedInventoryStatus(downloadedInventoryFilters.status));
    const selectedLanguages = normalizeDownloadedInventoryLanguageList(downloadedInventoryFilters.languages);
    if (selectedLanguages.length > 0) params.set('language', selectedLanguages.join(','));
    const ageFilter = getDownloadedInventoryEffectiveAgeFilter(downloadedInventoryFilters);
    if (Number.isFinite(Number(ageFilter.maxAgeHours)) && Number(ageFilter.maxAgeHours) > 0) {
        params.set('max_age_hours', String(Number(ageFilter.maxAgeHours)));
    }
    return `${API_BASE}/subtitles/downloaded?${params.toString()}`;
}

async function loadDownloadedInventoryPage(options = {}) {
    if (!downloadedInventoryInitialized) return false;
    if (options.resetOffset === true) downloadedInventoryState.offset = 0;
    const url = buildDownloadedInventoryUrl();
    return runCoalescedRefresh(downloadedInventoryLoadCoordinator, url, options, async (requestOptions) => {
        const requestSeq = ++downloadedInventoryState.requestSeq;
        const canAdjustViewport = canRenderDashboardDetails('downloaded-inventory-section');
        const beforeHeight = canAdjustViewport ? getDownloadedInventorySectionHeight() : null;
        const beforeTop = canAdjustViewport ? getDownloadedInventorySectionTop() : null;
        const beforeScrollY = canAdjustViewport
            ? (window.scrollY || document.documentElement.scrollTop || 0)
            : null;
        downloadedInventoryState.loading = true;
        downloadedInventoryState.error = '';
        renderDownloadedInventory({ preserveRowsWhileLoading: true });

        try {
            let payload = await requestJson(url, { cache: 'no-store' });
            if (requestSeq !== downloadedInventoryState.requestSeq) return false;
            let items = Array.isArray(payload?.items) ? payload.items : [];
            let offset = Math.max(0, Number(payload?.offset || 0));
            const total = Math.max(0, Number(payload?.total || 0));
            if (!items.length && total > 0 && offset > 0) {
                offset = Math.max(0, offset - Math.max(1, downloadedInventoryState.limit));
                const [path, query] = url.split('?', 2);
                const retryParams = new URLSearchParams(query || '');
                retryParams.set('offset', String(offset));
                payload = await requestJson(`${path}?${retryParams.toString()}`, { cache: 'no-store' });
                if (requestSeq !== downloadedInventoryState.requestSeq) return false;
                items = Array.isArray(payload?.items) ? payload.items : [];
            }

            downloadedInventoryState.items = items;
            downloadedInventoryState.availableLanguages = normalizeDownloadedInventoryLanguageList(payload?.available_languages);
            downloadedInventoryState.typeCounts = normalizeDownloadedInventoryTypeCounts(payload?.type_counts);
            downloadedInventoryState.statusCounts = normalizeDownloadedInventoryStatusCounts(payload?.status_counts);
            downloadedInventoryState.total = Math.max(0, Number(payload?.total || 0));
            downloadedInventoryState.limit = normalizeDownloadedInventoryPageSize(payload?.limit, downloadedInventoryState.limit);
            downloadedInventoryState.offset = Math.max(0, Number(payload?.offset ?? offset));
            downloadedInventoryState.hasMore = Boolean(payload?.has_more);
            downloadedInventoryState.checkedAt = payload?.checked_at || null;
            downloadedInventoryState.loading = false;
            downloadedInventoryState.loaded = true;
            downloadedInventoryState.stale = false;
            downloadedInventoryState.error = '';
            const didRender = renderDownloadedInventory();
            if (didRender && canAdjustViewport) {
                applyDownloadedInventoryShrinkCompensation(beforeHeight);
                restoreDownloadedInventoryViewportPosition(beforeTop, beforeScrollY);
            }
            return true;
        } catch (error) {
            if (requestSeq !== downloadedInventoryState.requestSeq) return false;
            downloadedInventoryState.loading = false;
            downloadedInventoryState.error = String(error?.message || 'Failed to load downloaded subtitle inventory');
            const didRender = renderDownloadedInventory();
            if (didRender && !requestOptions.passive) showStatus(downloadedInventoryState.error, 'error');
            if (didRender && canAdjustViewport) {
                applyDownloadedInventoryShrinkCompensation(beforeHeight);
                restoreDownloadedInventoryViewportPosition(beforeTop, beforeScrollY);
            }
            return false;
        }
    });
}
function renderDownloadedInventory(options = {}) {
    if (!canRenderDashboardDetails('downloaded-inventory-section')) return false;
    const tbody = document.getElementById('downloaded-inventory-tbody');
    const pageInfo = document.getElementById('downloaded-inventory-page-info');
    const prevBtn = document.getElementById('btn-downloaded-inventory-prev');
    const nextBtn = document.getElementById('btn-downloaded-inventory-next');
    if (!tbody || !pageInfo || !prevBtn || !nextBtn) return false;

    applySelectOptionCounts('downloaded-inventory-filter-type', downloadedInventoryState.typeCounts);
    applySelectOptionCounts('downloaded-inventory-filter-status', downloadedInventoryState.statusCounts);
    renderDownloadedInventoryLanguageOptions();

    const preserveRowsWhileLoading = Boolean(options?.preserveRowsWhileLoading);
    const isLoading = !!downloadedInventoryState.loading;
    const hasError = Boolean(downloadedInventoryState.error);
    const items = Array.isArray(downloadedInventoryState.items) ? downloadedInventoryState.items : [];
    const total = Math.max(0, Number(downloadedInventoryState.total || 0));
    const offset = Math.max(0, Number(downloadedInventoryState.offset || 0));
    const maxPathChars = Number(currentSettings?.max_path_display_chars || 150);
    const keepExistingRows = items.length > 0 && (
        (isLoading && preserveRowsWhileLoading) || hasError
    );

    if (keepExistingRows) {
        // Keep last-known-good rows rendered during refresh and failure states.
    } else if (isLoading) {
        tbody.innerHTML = '<tr><td colspan="7" class="text-secondary">Loading downloaded subtitle inventory...</td></tr>';
    } else if (hasError) {
        tbody.replaceChildren();
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 7;
        cell.className = 'text-secondary';
        cell.textContent = downloadedInventoryState.error;
        row.appendChild(cell);
        tbody.appendChild(row);
    } else if (items.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="text-secondary">No downloaded subtitle records match current filters.</td></tr>';
    } else {
        tbody.innerHTML = items.map((item, itemIndex) => {
            const mediaPath = String(item?.media_path || '').trim();
            const mediaType = String(item?.media_type || 'video').trim().toLowerCase();
            const mediaTypeBadge = mediaType === 'movie'
                ? 'badge badge-primary downloaded-inventory-type-badge'
                : (mediaType === 'episode'
                    ? 'badge badge-info downloaded-inventory-type-badge'
                    : 'badge badge-warning downloaded-inventory-type-badge');
            const subtitlePath = String(item?.subtitle_path || '').trim();
            const subtitlePathLabel = getDownloadedInventorySubtitlePathLabel(item);
            const inventoryStatus = getDownloadedInventoryItemStatus(item);
            const subtitlePathClass = inventoryStatus === 'available'
                ? 'downloaded-inventory-path'
                : (inventoryStatus === 'source_unavailable'
                    ? 'downloaded-inventory-path downloaded-inventory-path-unavailable'
                    : (inventoryStatus === 'needs_review'
                        ? 'downloaded-inventory-path downloaded-inventory-path-review'
                        : 'downloaded-inventory-path downloaded-inventory-path-missing'));
            const badSyncBadge = isSubtitleBadSync(item?.bad_sync) ? renderSubtitleBadSyncBadge() : '';
            return `
                <tr class="downloaded-inventory-row" data-action="downloaded-inventory-details" data-row-index="${itemIndex}">
                    <td data-field="downloaded-at"></td>
                    <td data-field="score"></td>
                    <td><span class="downloaded-inventory-lang-cell"><span class="lang-tag downloaded-inventory-lang-tag" data-field="language"></span>${badSyncBadge}</span></td>
                    <td class="downloaded-inventory-media-cell">
                        <div class="downloaded-inventory-media-inline">
                            <span class="downloaded-inventory-media-name-inline" data-field="media-name"></span>
                            <span class="${mediaTypeBadge}" data-field="media-type"></span>
                        </div>
                    </td>
                    <td><span class="downloaded-inventory-status-badge" data-field="status"></span></td>
                    <td data-field="subtitle-path-cell">
                        <span class="${subtitlePathClass}" data-field="subtitle-path-short"></span>
                    </td>
                    <td>
                        <button
                            class="btn btn-secondary media-action-icon-btn-muted media-status-info-btn"
                            title="Open details"
                            aria-label="Open details"
                            data-action="downloaded-inventory-details" data-row-index="${itemIndex}">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                <circle cx="12" cy="12" r="10"></circle>
                                <line x1="12" y1="16" x2="12" y2="11"></line>
                                <circle cx="12" cy="8" r="1.2" fill="currentColor" stroke="none"></circle>
                            </svg>
                        </button>
                    </td>
                </tr>
            `;
        }).join('');
        tbody.querySelectorAll('[data-action="downloaded-inventory-details"][data-row-index]').forEach((element) => {
            const item = items[Number(element.dataset.rowIndex)];
            if (item) element.dataset.recordId = String(item.record_id || '').trim();
        });
        tbody.querySelectorAll('tr[data-row-index]').forEach((row) => {
            const item = items[Number(row.dataset.rowIndex)];
            if (!item) return;
            const mediaPath = String(item.media_path || '').trim();
            const subtitlePath = String(item.subtitle_path || '').trim();
            const subtitleLabel = getDownloadedInventorySubtitlePathLabel(item);
            const languageToken = normalizeLanguageToken(item.language) || String(item.language || 'und').trim().toLowerCase() || 'und';
            const mediaType = String(item.media_type || 'video').trim().toLowerCase();
            const mediaTypeLabel = mediaType === 'movie' ? 'Movie' : (mediaType === 'episode' ? 'TV Show' : 'Unrecognized');
            const mediaName = String(item.media_display_name || mediaPath || 'Unknown media');
            const mediaNameEl = row.querySelector('[data-field="media-name"]');
            const subtitleCellEl = row.querySelector('[data-field="subtitle-path-cell"]');
            const subtitleShortEl = row.querySelector('[data-field="subtitle-path-short"]');
            const downloadedAtEl = row.querySelector('[data-field="downloaded-at"]');
            const scoreEl = row.querySelector('[data-field="score"]');
            const languageEl = row.querySelector('[data-field="language"]');
            const mediaTypeEl = row.querySelector('[data-field="media-type"]');
            const statusEl = row.querySelector('[data-field="status"]');
            if (mediaNameEl) mediaNameEl.textContent = mediaName;
            if (downloadedAtEl) {
                downloadedAtEl.textContent = item.downloaded_at ? formatDateMinutes(item.downloaded_at) : 'n/a';
                downloadedAtEl.className = item.downloaded_at ? '' : 'text-secondary';
            }
            if (scoreEl) scoreEl.textContent = formatSubtitleScoreText(item.score_raw, item.score_percent);
            if (languageEl) languageEl.textContent = languageToken.toUpperCase();
            if (mediaTypeEl) mediaTypeEl.textContent = mediaTypeLabel;
            if (statusEl) {
                const status = getDownloadedInventoryItemStatus(item);
                statusEl.className = `badge ${getDownloadedInventoryStatusBadgeClass(status)} downloaded-inventory-status-badge`;
                statusEl.textContent = getDownloadedInventoryStatusLabel(status);
                statusEl.title = String(item.status_reason || status);
            }
            if (subtitleCellEl) subtitleCellEl.title = subtitleLabel;
            if (subtitleShortEl) subtitleShortEl.textContent = shortenPathForDisplay(subtitleLabel, maxPathChars);
        });
    }

    const start = total === 0 ? 0 : (offset + 1);
    const end = total === 0 ? 0 : Math.min(offset + items.length, total);
    const statusSuffix = hasError
        ? ` (Refresh failed: ${downloadedInventoryState.error})`
        : (keepExistingRows ? ' (Updating...)' : '');
    const checkedSuffix = downloadedInventoryState.checkedAt
        ? ` · Checked ${formatDateMinutes(downloadedInventoryState.checkedAt)}`
        : '';
    pageInfo.textContent = `Showing ${start}-${end} of ${total}${checkedSuffix}${statusSuffix}`;
    prevBtn.disabled = isLoading || offset <= 0;
    nextBtn.disabled = isLoading || !downloadedInventoryState.hasMore;
    return true;
}

function appendInventoryDetailRow(parent, label, value, options = {}) {
    const row = document.createElement('div');
    row.className = 'inventory-details-row';
    const labelEl = document.createElement('span');
    labelEl.className = 'inventory-details-label text-secondary';
    labelEl.textContent = String(label || '');
    const valueEl = document.createElement('span');
    valueEl.className = options.path ? 'inventory-details-value inventory-details-path' : 'inventory-details-value';
    valueEl.textContent = String(value ?? '') || 'Unknown';
    if (options.path) valueEl.title = String(value || '');
    row.append(labelEl, valueEl);
    parent.appendChild(row);
}

function openDownloadedInventoryDetails(recordId) {
    const normalizedId = String(recordId || '').trim().toLowerCase();
    const item = downloadedInventoryState.items.find((entry) => String(entry?.record_id || '').trim().toLowerCase() === normalizedId);
    if (!item) return;

    if (canOpenDownloadedInventoryMedia(item)) {
        openMediaDetailsModal(String(item.media_path || '').trim());
        return;
    }

    downloadedInventoryDetailsState = { item };
    const modal = document.getElementById('inventory-details-modal');
    const content = document.getElementById('inventory-details-content');
    if (!modal || !content) return;
    content.replaceChildren();

    const heading = document.createElement('h4');
    heading.textContent = String(item.media_display_name || item.media_path || 'Retained subtitle record');
    content.appendChild(heading);

    const status = getDownloadedInventoryItemStatus(item);
    const statusBadge = document.createElement('span');
    statusBadge.className = `badge ${getDownloadedInventoryStatusBadgeClass(status)} inventory-details-status-badge`;
    statusBadge.textContent = getDownloadedInventoryStatusLabel(status);
    statusBadge.title = String(item.status_reason || status);
    content.appendChild(statusBadge);

    const reason = document.createElement('p');
    reason.className = 'text-secondary inventory-details-reason';
    reason.textContent = `Reason: ${String(item.status_reason || 'unknown')}`;
    content.appendChild(reason);

    const current = document.createElement('section');
    current.className = 'inventory-details-section';
    const currentHeading = document.createElement('h5');
    currentHeading.textContent = 'Current location';
    current.appendChild(currentHeading);
    appendInventoryDetailRow(current, 'Media', item.media_path, { path: true });
    appendInventoryDetailRow(current, 'Subtitle', item.subtitle_path, { path: true });
    content.appendChild(current);

    const original = document.createElement('section');
    original.className = 'inventory-details-section';
    const originalHeading = document.createElement('h5');
    originalHeading.textContent = 'Original location';
    original.appendChild(originalHeading);
    appendInventoryDetailRow(original, 'Media', item.original_media_path, { path: true });
    appendInventoryDetailRow(original, 'Subtitle', item.original_subtitle_path, { path: true });
    appendInventoryDetailRow(original, 'Location inferred', item.original_location_inferred ? 'Yes' : 'No');
    content.appendChild(original);

    const provenance = document.createElement('section');
    provenance.className = 'inventory-details-section';
    const provenanceHeading = document.createElement('h5');
    provenanceHeading.textContent = 'Provenance';
    provenance.appendChild(provenanceHeading);
    appendInventoryDetailRow(provenance, 'Record ID', item.record_id);
    appendInventoryDetailRow(provenance, 'Destination record', item.destination_record_id);
    appendInventoryDetailRow(provenance, 'Provider', item.provider);
    appendInventoryDetailRow(provenance, 'Subtitle ID', item.subtitle_id);
    appendInventoryDetailRow(provenance, 'Bad sync', item.bad_sync ? 'Yes' : 'No');
    appendInventoryDetailRow(provenance, 'Download mode', item.download_mode);
    appendInventoryDetailRow(provenance, 'Download batch', item.download_batch_id);
    appendInventoryDetailRow(provenance, 'Downloaded', item.downloaded_at ? formatDateMinutes(item.downloaded_at) : null);
    appendInventoryDetailRow(provenance, 'Relinked', item.relinked_at ? formatDateMinutes(item.relinked_at) : null);
    appendInventoryDetailRow(provenance, 'Last checked', downloadedInventoryState.checkedAt ? formatDateMinutes(downloadedInventoryState.checkedAt) : null);
    content.appendChild(provenance);

    const actions = document.createElement('div');
    actions.className = 'inventory-details-actions flex justify-end gap-sm mt-md';
    const mediaButton = document.createElement('button');
    mediaButton.type = 'button';
    mediaButton.className = 'btn btn-secondary btn-sm';
    mediaButton.textContent = 'Open media';
    mediaButton.disabled = !canOpenDownloadedInventoryMedia(item);
    mediaButton.title = mediaButton.disabled
        ? 'Media details are unavailable for this retained or unresolved record'
        : 'Open media details';
    if (!mediaButton.disabled) {
        mediaButton.dataset.action = 'open-inventory-media';
        mediaButton.dataset.actionKey = registerDelegatedActionPayload('inventory-details', {
            path: String(item.media_path || '').trim()
        });
    }
    actions.appendChild(mediaButton);
    content.appendChild(actions);
    openModalOverlay(modal);
}

function closeDownloadedInventoryDetails() {
    downloadedInventoryDetailsState = null;
    clearDelegatedActionPayloadOwner('inventory-details');
    closeModalOverlay(document.getElementById('inventory-details-modal'));
    document.getElementById('inventory-details-content')?.replaceChildren();
}

function getRepairPreviewItems() {
    return Array.isArray(repairPreviewState.preview?.items) ? repairPreviewState.preview.items : [];
}

function isRepairHighConfidence(item) {
    return item?.resolution === 'high_confidence' && item?.candidates_truncated !== true;
}

function appendRepairLocationBlock(parent, heading, mediaPath, subtitlePath) {
    const section = document.createElement('section');
    section.className = 'downloaded-inventory-repair-location';
    const headingEl = document.createElement('h5');
    headingEl.textContent = heading;
    section.appendChild(headingEl);
    appendInventoryDetailRow(section, 'Media', mediaPath, { path: true });
    appendInventoryDetailRow(section, 'Subtitle', subtitlePath, { path: true });
    parent.appendChild(section);
}

function updateRepairApplyButton() {
    const applyButton = document.getElementById('btn-downloaded-inventory-repair-apply');
    const refreshButton = document.getElementById('btn-downloaded-inventory-repair-refresh');
    if (!applyButton || !refreshButton) return;
    const expiresAt = Date.parse(String(repairPreviewState.preview?.expires_at || ''));
    const expired = Number.isFinite(expiresAt) && expiresAt <= Date.now();
    const scopeComplete = repairPreviewState.preview?.scope_complete === true;
    applyButton.disabled = repairPreviewState.loading
        || repairPreviewState.applying
        || !scopeComplete
        || expired
        || repairPreviewState.selections.size === 0;
    refreshButton.disabled = repairPreviewState.loading || repairPreviewState.applying;
}

function scheduleRepairPreviewExpiry() {
    if (repairPreviewExpiryTimer !== null) {
        window.clearTimeout(repairPreviewExpiryTimer);
        repairPreviewExpiryTimer = null;
    }
    const expiresAt = Date.parse(String(repairPreviewState.preview?.expires_at || ''));
    const delay = expiresAt - Date.now();
    if (!Number.isFinite(delay) || delay <= 0 || delay > 24 * 60 * 60 * 1000) return;
    repairPreviewExpiryTimer = window.setTimeout(() => {
        repairPreviewExpiryTimer = null;
        updateRepairApplyButton();
        renderDownloadedInventoryRepair();
    }, delay);
}

function renderDownloadedInventoryRepair() {
    const summaryEl = document.getElementById('downloaded-inventory-repair-summary');
    const messageEl = document.getElementById('downloaded-inventory-repair-message');
    const itemsEl = document.getElementById('downloaded-inventory-repair-items');
    if (!summaryEl || !messageEl || !itemsEl) return;
    const preview = repairPreviewState.preview;
    const summary = preview?.summary || {};
    const parts = [
        `High confidence: ${Number(summary.high_confidence || 0)}`,
        `Manual: ${Number(summary.manual || 0)}`,
        `Blocked: ${Number(summary.blocked || 0)}`,
        `Unmatched: ${Number(summary.unmatched || 0)}`
    ];
    if (preview?.expires_at) parts.push(`Expires ${formatDateMinutes(preview.expires_at)}`);
    summaryEl.textContent = preview ? parts.join(' · ') : 'Previewing metadata-only repairs...';
    messageEl.textContent = repairPreviewState.error || (repairPreviewState.loading ? 'Collecting read-only filesystem evidence...' : '');
    itemsEl.replaceChildren();
    if (repairPreviewState.loading && !preview) {
        const loading = document.createElement('p');
        loading.className = 'text-secondary';
        loading.textContent = 'Loading repair preview...';
        itemsEl.appendChild(loading);
        updateRepairApplyButton();
        return;
    }
    if (!preview) {
        const empty = document.createElement('p');
        empty.className = 'text-secondary';
        empty.textContent = 'Open a fresh preview to inspect unresolved records.';
        itemsEl.appendChild(empty);
        updateRepairApplyButton();
        return;
    }
    const items = getRepairPreviewItems();
    if (!items.length) {
        const empty = document.createElement('p');
        empty.className = 'text-secondary';
        empty.textContent = 'No unresolved records require repair.';
        itemsEl.appendChild(empty);
    }
    items.forEach((item, index) => {
        const card = document.createElement('article');
        card.className = 'downloaded-inventory-repair-item';
        const heading = document.createElement('div');
        heading.className = 'downloaded-inventory-repair-item-heading';
        const title = document.createElement('strong');
        title.textContent = String(item.media_display_name || item.media_path || item.record_id || 'Inventory record');
        heading.appendChild(title);
        const resolution = document.createElement('span');
        resolution.className = `badge ${isRepairHighConfidence(item) ? 'badge-success' : 'badge-warning'}`;
        resolution.textContent = isRepairHighConfidence(item) ? 'High confidence' : String(item.resolution || 'Unresolved');
        heading.appendChild(resolution);
        card.appendChild(heading);

        appendRepairLocationBlock(
            card,
            'Original location',
            item.original_media_path,
            item.original_subtitle_path
        );
        appendRepairLocationBlock(card, 'Current location', item.media_path, item.subtitle_path);

        const reason = document.createElement('p');
        reason.className = 'text-secondary small downloaded-inventory-repair-reason';
        const statusReason = String(item.status_reason || '').trim();
        const resolutionReason = String(item.reason || '').trim();
        reason.textContent = `Status: ${getRepairReasonLabel(statusReason || 'unknown')} · Resolution: ${getRepairReasonLabel(resolutionReason || 'unknown')}`;
        card.appendChild(reason);

        const candidates = Array.isArray(item.candidates) ? item.candidates : [];
        if (!candidates.length) {
            const blocked = document.createElement('p');
            blocked.className = 'text-secondary small';
            blocked.textContent = item.resolution === 'blocked' ? 'Repair is blocked until scan evidence is complete.' : 'No compatible candidate was found.';
            card.appendChild(blocked);
        } else {
            const candidateList = document.createElement('div');
            candidateList.className = 'downloaded-inventory-repair-candidates';
            candidates.forEach((candidate, candidateIndex) => {
                const label = document.createElement('label');
                label.className = 'downloaded-inventory-repair-candidate';
                const input = document.createElement('input');
                const isHigh = isRepairHighConfidence(item);
                input.type = isHigh ? 'checkbox' : 'radio';
                input.name = isHigh ? `repair-${index}` : `repair-${index}-candidate`;
                input.dataset.action = 'repair-selection-toggle';
                input.dataset.recordId = String(item.record_id || '');
                input.dataset.candidateId = String(candidate.candidate_id || '');
                input.disabled = candidate.selectable === false || repairPreviewState.preview.scope_complete !== true;
                input.checked = repairPreviewState.selections.get(String(item.record_id || '')) === String(candidate.candidate_id || '');
                const candidateText = document.createElement('span');
                candidateText.className = 'downloaded-inventory-repair-candidate-text';
                candidateText.textContent = `Proposed destination: ${String(candidate.media_path || '')} · ${String(candidate.subtitle_path || '')}`;
                label.append(input, candidateText);
                candidateList.appendChild(label);
                const conflicts = Array.isArray(candidate.metadata_conflicts)
                    ? candidate.metadata_conflicts.map((field) => String(field || '').trim()).filter(Boolean)
                    : [];
                const destinationRecordId = String(candidate.destination_record_id || item.destination_record_id || '').trim();
                if (destinationRecordId || conflicts.length) {
                    const conflict = document.createElement('span');
                    conflict.className = 'text-secondary small downloaded-inventory-repair-conflict';
                    const conflictFields = conflicts.length ? ` Fields: ${conflicts.join(', ')}.` : '';
                    conflict.textContent = `Destination provenance conflict: ${destinationRecordId || 'existing record'}.${conflictFields}`;
                    label.appendChild(conflict);
                }
                if (candidate.reason) {
                    const candidateReason = document.createElement('span');
                    candidateReason.className = 'text-secondary small downloaded-inventory-repair-conflict';
                    candidateReason.textContent = `Candidate reason: ${getRepairReasonLabel(candidate.reason)}`;
                    label.appendChild(candidateReason);
                }
            });
            card.appendChild(candidateList);
            if (item.candidates_truncated || Number(item.candidate_count || 0) > candidates.length) {
                const more = document.createElement('p');
                more.className = 'text-secondary small';
                more.textContent = 'More candidates exist. Narrow the configured scan scope before choosing a repair.';
                card.appendChild(more);
            }
        }
        itemsEl.appendChild(card);
    });
    if (Number(preview.remaining_count || 0) > 0) {
        const remaining = document.createElement('p');
        remaining.className = 'text-secondary small';
        remaining.textContent = `${Number(preview.remaining_count)} more records remain. Use the inventory pages to review the next batch.`;
        itemsEl.appendChild(remaining);
        const nextButton = document.createElement('button');
        nextButton.type = 'button';
        nextButton.className = 'btn btn-secondary btn-sm';
        nextButton.dataset.action = 'repair-next-records';
        nextButton.textContent = 'Preview next records';
        nextButton.disabled = repairPreviewState.loading || repairPreviewState.applying;
        itemsEl.appendChild(nextButton);
    }
    updateRepairApplyButton();
}

function updateRepairSelection(recordId, candidateId, input) {
    const normalizedRecordId = String(recordId || '').trim();
    const normalizedCandidateId = String(candidateId || '').trim();
    if (!normalizedRecordId || !normalizedCandidateId) return;
    if (input?.type === 'checkbox' && !input.checked) {
        repairPreviewState.selections.delete(normalizedRecordId);
    } else {
        repairPreviewState.selections.set(normalizedRecordId, normalizedCandidateId);
    }
    updateRepairApplyButton();
}

async function loadDownloadedInventoryRepairPreview(recordIds = null) {
    if (!repairPreviewState.open || repairPreviewState.applying) return;
    const requestSeq = ++repairPreviewState.requestSeq;
    repairPreviewState.loading = true;
    repairPreviewState.error = '';
    repairPreviewState.preview = null;
    repairPreviewState.selections.clear();
    renderDownloadedInventoryRepair();
    try {
        const preview = await requestJson(`${API_BASE}/subtitles/downloaded/repair/preview`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ record_ids: Array.isArray(recordIds) && recordIds.length ? recordIds : null }),
            cache: 'no-store'
        });
        if (requestSeq !== repairPreviewState.requestSeq || !repairPreviewState.open) return;
        repairPreviewState.preview = preview || null;
        getRepairPreviewItems().forEach((item) => {
            if (isRepairHighConfidence(item) && item.recommended_candidate_id) {
                repairPreviewState.selections.set(String(item.record_id || ''), String(item.recommended_candidate_id));
            }
        });
        repairPreviewState.loading = false;
        scheduleRepairPreviewExpiry();
        renderDownloadedInventoryRepair();
    } catch (error) {
        if (requestSeq !== repairPreviewState.requestSeq || !repairPreviewState.open) return;
        repairPreviewState.loading = false;
        repairPreviewState.error = String(error?.message || 'Failed to load repair preview');
        renderDownloadedInventoryRepair();
    }
}

function previewNextDownloadedInventoryRepairRecords() {
    const shownIds = new Set(getRepairPreviewItems().map((item) => String(item?.record_id || '').trim()).filter(Boolean));
    const nextIds = downloadedInventoryState.items
        .filter((item) => getDownloadedInventoryItemStatus(item) !== 'available')
        .map((item) => String(item?.record_id || '').trim())
        .filter((recordId) => recordId && !shownIds.has(recordId))
        .slice(0, 200);
    if (!nextIds.length) {
        repairPreviewState.error = 'Use the inventory pagination to load the next records, then preview them explicitly.';
        renderDownloadedInventoryRepair();
        return;
    }
    loadDownloadedInventoryRepairPreview(nextIds).catch(() => {});
}

function openDownloadedInventoryRepair() {
    const modal = document.getElementById('downloaded-inventory-repair-modal');
    if (!modal || repairPreviewState.open) return;
    repairPreviewState.open = true;
    repairPreviewState.preview = null;
    repairPreviewState.selections.clear();
    repairPreviewState.error = '';
    openModalOverlay(modal);
    loadDownloadedInventoryRepairPreview().catch(() => {});
}

function closeDownloadedInventoryRepair() {
    repairPreviewState.requestSeq += 1;
    repairPreviewState.open = false;
    repairPreviewState.loading = false;
    repairPreviewState.applying = false;
    repairPreviewState.preview = null;
    repairPreviewState.selections.clear();
    repairPreviewState.error = '';
    if (repairPreviewExpiryTimer !== null) {
        window.clearTimeout(repairPreviewExpiryTimer);
        repairPreviewExpiryTimer = null;
    }
    closeModalOverlay(document.getElementById('downloaded-inventory-repair-modal'));
    renderDownloadedInventoryRepair();
}

async function applyDownloadedInventoryRepair() {
    if (!repairPreviewState.open || repairPreviewState.loading || repairPreviewState.applying) return;
    const preview = repairPreviewState.preview;
    const expiresAt = Date.parse(String(preview?.expires_at || ''));
    if (!preview || (Number.isFinite(expiresAt) && expiresAt <= Date.now())) {
        repairPreviewState.error = 'Repair preview expired; refresh the preview.';
        repairPreviewState.selections.clear();
        renderDownloadedInventoryRepair();
        return;
    }
    const selections = Array.from(repairPreviewState.selections.entries()).map(([record_id, candidate_id]) => ({ record_id, candidate_id }));
    if (!selections.length || preview.scope_complete !== true) return;
    repairPreviewState.applying = true;
    repairPreviewState.error = '';
    renderDownloadedInventoryRepair();
    try {
        const response = await requestJson(`${API_BASE}/subtitles/downloaded/repair/apply`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ preview_id: String(preview.preview_id || ''), selections }),
            cache: 'no-store'
        });
        repairPreviewState.applying = false;
        repairPreviewState.selections.clear();
        await Promise.allSettled([
            loadDownloadedInventoryPage({ preserveOffset: true }),
            loadMedia({ silent: true })
        ]);
        if (!repairPreviewState.open) return;
        const repaired = Number(response?.summary?.repaired || 0);
        repairPreviewState.error = `Applied ${repaired} metadata-only repair${repaired === 1 ? '' : 's'}.`;
        renderDownloadedInventoryRepair();
        await loadDownloadedInventoryRepairPreview();
    } catch (error) {
        repairPreviewState.applying = false;
        repairPreviewState.selections.clear();
        if (Number(error?.status) === 409) {
            repairPreviewState.preview = null;
            repairPreviewState.error = getRepairConflictMessage(error);
        } else if (isProjectionPendingRepairError(error)) {
            repairPreviewState.preview = null;
            repairPreviewState.error = 'Links were saved; library metadata projection is pending. Refreshing inventory.';
            await Promise.allSettled([
                loadDownloadedInventoryPage({ preserveOffset: true }),
                loadMedia({ silent: true })
            ]);
        } else {
            repairPreviewState.error = String(error?.message || 'Failed to apply repairs');
        }
        if (repairPreviewState.open) renderDownloadedInventoryRepair();
    }
}

function refreshDownloadedInventoryAfterMediaLoad() {
    if (!downloadedInventoryInitialized) return;
    if (canRenderDashboardDetails('downloaded-inventory-section') || downloadedInventoryState.loading) {
        loadDownloadedInventoryPage({ preserveOffset: true, afterMutation: true }).catch(() => {});
    } else {
        downloadedInventoryState.stale = true;
    }
}

// Theme Management
// Preserve brightness for preferences saved before Studio became the only layout.
const LIGHT_THEME_OPTIONS = new Set(['light', 'studio-light', 'compact-light', 'reference-stacked-light']);

function normalizeTheme(value) {
    const token = String(value || '').trim().toLowerCase();
    return LIGHT_THEME_OPTIONS.has(token) ? 'studio-light' : 'studio-dark';
}

function initTheme() {
    const savedTheme = localStorage.getItem('theme');
    const theme = normalizeTheme(savedTheme);
    if (savedTheme && theme !== savedTheme) localStorage.setItem('theme', theme);
    document.documentElement.setAttribute('data-theme', theme);
    updateThemeControl(theme);

    // Init Log Viewer States
    autoScrollEnabled = localStorage.getItem('logAutoScroll') !== 'false';
    logWrapEnabled = localStorage.getItem('logWrap') === 'true';

    document.getElementById('btn-log-autoscroll').textContent = `Auto Scroll: ${autoScrollEnabled ? 'On' : 'Off'}`;
    document.getElementById('btn-log-wrap').textContent = `Wrap: ${logWrapEnabled ? 'On' : 'Off'}`;
    const historyWrapBtn = document.getElementById('btn-log-history-wrap');
    if (historyWrapBtn) {
        historyWrapBtn.textContent = `Wrap: ${logWrapEnabled ? 'On' : 'Off'}`;
    }
    document.getElementById('log-viewer').classList.toggle('no-wrap', !logWrapEnabled);
    const historyViewer = document.getElementById('log-history-viewer');
    if (historyViewer) {
        historyViewer.classList.toggle('no-wrap', !logWrapEnabled);
    }
}

function initThemeMenuControls() {
    const picker = document.getElementById('theme-picker');
    const toggleBtn = document.getElementById('theme-menu-toggle-btn');
    const menu = document.getElementById('theme-menu');
    if (!picker || !toggleBtn || !menu) return;

    toggleBtn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        toggleThemeMenu();
    });

    menu.addEventListener('click', (event) => {
        const option = event.target instanceof Element
            ? event.target.closest('.theme-menu-option')
            : null;
        if (!(option instanceof HTMLButtonElement)) return;
        event.preventDefault();
        setTheme(option.dataset.themeValue);
        closeThemeMenu({ focusToggle: true });
    });

    menu.addEventListener('keydown', handleThemeMenuKeydown);

    document.addEventListener('click', (event) => {
        if (picker.contains(event.target)) return;
        closeThemeMenu();
    });

    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && isThemeMenuOpen()) {
            event.preventDefault();
            closeThemeMenu({ focusToggle: true });
        }
    });

    window.addEventListener('resize', closeThemeMenu, { passive: true });
}

function isThemeMenuOpen() {
    const menu = document.getElementById('theme-menu');
    return !!menu && !menu.classList.contains('hidden');
}

function toggleThemeMenu() {
    if (isThemeMenuOpen()) {
        closeThemeMenu({ focusToggle: true });
        return;
    }
    openThemeMenu();
}

function openThemeMenu() {
    const toggleBtn = document.getElementById('theme-menu-toggle-btn');
    const menu = document.getElementById('theme-menu');
    if (!toggleBtn || !menu) return;
    menu.classList.remove('hidden');
    toggleBtn.setAttribute('aria-expanded', 'true');
}

function closeThemeMenu(options = {}) {
    const toggleBtn = document.getElementById('theme-menu-toggle-btn');
    const menu = document.getElementById('theme-menu');
    if (!toggleBtn || !menu || menu.classList.contains('hidden')) return;
    menu.classList.add('hidden');
    toggleBtn.setAttribute('aria-expanded', 'false');
    if (options.focusToggle && toggleBtn instanceof HTMLElement) {
        toggleBtn.focus();
    }
}

function handleThemeMenuKeydown(event) {
    const menu = document.getElementById('theme-menu');
    if (!menu) return;
    const options = Array.from(menu.querySelectorAll('.theme-menu-option'))
        .filter((item) => item instanceof HTMLButtonElement);
    if (!options.length) return;

    const currentIndex = Math.max(0, options.indexOf(document.activeElement));
    if (event.key === 'Escape') {
        event.preventDefault();
        closeThemeMenu({ focusToggle: true });
        return;
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const direction = event.key === 'ArrowDown' ? 1 : -1;
        const nextIndex = (currentIndex + direction + options.length) % options.length;
        options[nextIndex].focus();
        return;
    }
    if (event.key === 'Home' || event.key === 'End') {
        event.preventDefault();
        options[event.key === 'Home' ? 0 : options.length - 1].focus();
    }
}

function updateThemeMenuSelection(theme) {
    const menu = document.getElementById('theme-menu');
    if (!menu) return;
    menu.querySelectorAll('.theme-menu-option').forEach((option) => {
        if (!(option instanceof HTMLButtonElement)) return;
        const isActive = option.dataset.themeValue === theme;
        option.classList.toggle('active', isActive);
        option.setAttribute('aria-checked', isActive ? 'true' : 'false');
    });
}

function initCollapsible() {
    const isCollapsed = localStorage.getItem('logsCollapsed') === 'true';
    if (isCollapsed) {
        document.getElementById('logs-section').classList.add('collapsed');
    }
    const mediaCollapsed = localStorage.getItem('mediaCollapsed') === 'true';
    if (mediaCollapsed) {
        document.getElementById('media-section').classList.add('collapsed');
    }
    const downloadedInventoryCollapsed = localStorage.getItem('downloadedInventoryCollapsed') === 'true';
    if (downloadedInventoryCollapsed) {
        document.getElementById('downloaded-inventory-section').classList.add('collapsed');
    }
}

function isMobileLiteViewport() {
    return window.matchMedia(MOBILE_LITE_BREAKPOINT_QUERY).matches;
}

function updateMobileLiteQueryControls() {
    const clearBtn = document.getElementById('btn-mobile-lite-query-clear');
    if (!clearBtn) return;
    clearBtn.disabled = !(mobileLiteState.query || '').trim();
}

function getMobileLiteTypeBadge(file) {
    const mediaType = String(file?.type || '').trim().toLowerCase();
    if (mediaType === 'movie') {
        return { label: 'Movie', badgeClass: 'badge-primary' };
    }
    if (mediaType === 'episode') {
        return { label: 'TV Show', badgeClass: 'badge-info' };
    }
    return { label: 'Unknown', badgeClass: 'badge-warning' };
}

function getMobileLiteSubtitleSourceMeta(source) {
    const token = String(source || 'local').trim().toLowerCase();
    if (token === 'subdir') {
        return { label: 'Subdir', badgeClass: 'badge-warning' };
    }
    if (token === 'embedded') {
        return { label: 'Embedded', badgeClass: 'badge-info' };
    }
    return { label: 'Local', badgeClass: 'badge-success' };
}

function renderMobileLiteLanguageTag(languageToken, source) {
    const token = normalizeLanguageToken(languageToken) || String(languageToken || 'und').trim().toLowerCase() || 'und';
    const sourceToken = String(source || 'local').trim().toLowerCase();
    let className = sourceToken === 'embedded'
        ? 'lang-tag lang-tag-embedded'
        : (sourceToken === 'subdir' ? 'lang-tag lang-tag-subdir' : 'lang-tag');
    if (isUnresolvedLanguage(token)) {
        className += ' lang-tag-und';
    }
    const tag = document.createElement('span');
    tag.className = className;
    tag.textContent = token.toUpperCase();
    return tag.outerHTML;
}

function renderMobileLiteSubtitleInventory(file) {
    const desiredLanguageKeys = normalizeStringList((currentSettings.languages || []).map(normalizeLanguageToken));
    const {
        detailedSubtitles,
        detailedExternalLanguageKeys,
        externalLanguageKeys,
        subdirLanguageKeys,
        embeddedLanguageKeys,
    } = getFilteredSubtitleLanguageData(file, desiredLanguageKeys);

    const rows = [];
    detailedSubtitles.forEach((subtitle) => {
        const languageToken = normalizeLanguageToken(subtitle?.language) || 'und';
        const sourceToken = String(subtitle?.source || 'local').trim().toLowerCase() || 'local';
        const sourceMeta = getMobileLiteSubtitleSourceMeta(sourceToken);
        const subtitlePath = String(subtitle?.path || '');
        const pathMarkup = subtitlePath
            ? `<span class="mobile-lite-subtitle-path" data-mobile-text-binding="${registerMobileLiteText(shortenPathForDisplay(subtitlePath, 90), subtitlePath)}"></span>`
            : '<span class="mobile-lite-subtitle-path text-secondary">No subtitle path</span>';
        const badSyncBadge = isSubtitleBadSync(subtitle?.bad_sync) ? renderSubtitleBadSyncBadge() : '';
        const actionsHtml = subtitlePath
            ? buildSubtitleActionButtons(file.path, subtitle, {
                includeBadSyncToggle: true,
                buttonClass: 'mobile-lite-subtitle-action-btn',
                iconSize: 16,
                payloadOwner: 'mobile-lite'
            })
            : '';
        rows.push(`
            <div class="mobile-lite-subtitle-row">
                <div class="mobile-lite-subtitle-top">
                    <div class="mobile-lite-subtitle-head">
                        ${renderMobileLiteLanguageTag(languageToken, sourceToken)}
                        <span class="badge ${sourceMeta.badgeClass} mobile-lite-subtitle-source-badge" data-mobile-text-binding="${registerMobileLiteText(sourceMeta.label)}"></span>
                        ${badSyncBadge}
                    </div>
                    <div class="mobile-lite-subtitle-actions">${actionsHtml}</div>
                </div>
                ${pathMarkup}
            </div>
        `);
    });

    Array.from(externalLanguageKeys)
        .filter((lang) => !detailedExternalLanguageKeys.has(lang))
        .sort((a, b) => subtitleBadgeCollator.compare(String(a || ''), String(b || '')))
        .forEach((lang) => {
            const sourceToken = subdirLanguageKeys.has(lang) ? 'subdir' : 'local';
            const sourceMeta = getMobileLiteSubtitleSourceMeta(sourceToken);
            const fallbackLabel = sourceToken === 'subdir' ? 'Detected in subdirectory subtitle' : 'Detected external subtitle';
            rows.push(`
                <div class="mobile-lite-subtitle-row mobile-lite-subtitle-row-readonly">
                    <div class="mobile-lite-subtitle-top">
                        <div class="mobile-lite-subtitle-head">
                            ${renderMobileLiteLanguageTag(lang, sourceToken)}
                            <span class="badge ${sourceMeta.badgeClass} mobile-lite-subtitle-source-badge" data-mobile-text-binding="${registerMobileLiteText(sourceMeta.label)}"></span>
                        </div>
                    </div>
                    <span class="mobile-lite-subtitle-path text-secondary" data-mobile-text-binding="${registerMobileLiteText(fallbackLabel)}"></span>
                </div>
            `);
        });

    embeddedLanguageKeys
        .slice()
        .sort((a, b) => subtitleBadgeCollator.compare(String(a || ''), String(b || '')))
        .forEach((lang) => {
            rows.push(`
                <div class="mobile-lite-subtitle-row mobile-lite-subtitle-row-readonly">
                    <div class="mobile-lite-subtitle-top">
                        <div class="mobile-lite-subtitle-head">
                            ${renderMobileLiteLanguageTag(lang, 'embedded')}
                            <span class="badge badge-info mobile-lite-subtitle-source-badge">Embedded</span>
                        </div>
                    </div>
                    <span class="mobile-lite-subtitle-path text-secondary">Embedded subtitle track</span>
                </div>
            `);
        });

    if (!rows.length) {
        return '<div class="mobile-lite-subtitle-empty text-secondary">No subtitle records for this media item.</div>';
    }
    return `<div class="mobile-lite-subtitle-list">${rows.join('')}</div>`;
}

function renderMobileLiteSection() {
    clearDelegatedActionPayloadOwner('mobile-lite');
    clearMobileLiteTextBindings();
    const section = document.getElementById('mobile-lite-section');
    const statsEl = document.getElementById('mobile-lite-stats');
    const resultsEl = document.getElementById('mobile-lite-results');
    if (!section || !statsEl || !resultsEl) return;

    section.classList.toggle('hidden', !mobileLiteState.active);
    document.body.classList.toggle('mobile-lite-active', mobileLiteState.active);
    updateMobileLiteQueryControls();

    if (!mobileLiteState.active) {
        return;
    }

    updateMobileLiteStats();

    const query = (mobileLiteState.query || '').trim();
    if (!query) {
        resultsEl.innerHTML = '<p class="text-secondary">Search media name or path to run manual subtitle actions.</p>';
        return;
    }

    if (!mobileLiteState.loaded) {
        resultsEl.textContent = mobileLiteState.error || 'Loading media\u2026';
        return;
    }

    if (!mobileLiteState.results.length) {
        resultsEl.innerHTML = '<p class="text-secondary">No matching media items found.</p><button class="btn btn-secondary btn-sm" data-action="clear-mobile-lite-query">Clear filters</button>';
        return;
    }

    const items = mobileLiteState.results;
    const rows = items.map((file, itemIndex) => {
        const path = String(file?.path || '');
        const pending = !!mediaFeatureState?.isPending(path);
        const typeMeta = getMobileLiteTypeBadge(file);
        const coverage = getSubtitleCoverage(file);
        return `
            <div class="mobile-lite-result-item${pending ? ' is-pending' : ''}" aria-busy="${pending ? 'true' : 'false'}">
                <div class="mobile-lite-result-top">
                    <div class="mobile-lite-result-main">
                        <div class="mobile-lite-result-title-line">
                            <span class="mobile-lite-result-title" data-field="media-name"></span>
                            <span class="badge ${typeMeta.badgeClass} mobile-lite-inline-badge" data-mobile-text-binding="${registerMobileLiteText(typeMeta.label)}"></span>
                            <span class="badge ${coverage.badgeClass} mobile-lite-inline-badge" data-mobile-text-binding="${registerMobileLiteText(coverage.label)}"></span>
                        </div>
                        <p class="mobile-lite-result-path" data-field="media-path"></p>
                    </div>
                    <div class="mobile-lite-result-actions">
                        <button
                            class="btn btn-secondary media-action-icon-btn"
                            title="Download subtitles"
                            aria-label="Download subtitles"
                            data-action="download-single" data-row-index="${itemIndex}">
                            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                                <polyline points="7 10 12 15 17 10"></polyline>
                                <line x1="12" y1="15" x2="12" y2="3"></line>
                            </svg>
                        </button>
                    </div>
                </div>
                ${renderMobileLiteSubtitleInventory(file)}
            </div>`;
    }).join('');
    const hasMore = mobileLiteState.total > items.length;
    resultsEl.innerHTML = hasMore
        ? `${rows}<p class="text-secondary small mt-sm">Showing first ${items.length} of ${mobileLiteState.total} matches. Refine search for fewer results.</p>`
        : rows;
    applyMobileLiteTextBindings(resultsEl);
    applySubtitleActionMetadata(resultsEl);
    resultsEl.querySelectorAll('[data-action="download-single"][data-row-index]').forEach((element) => {
        const item = items[Number(element.dataset.rowIndex)];
        if (item) element.dataset.path = String(item.path || '');
    });
    resultsEl.querySelectorAll('.mobile-lite-result-item').forEach((row, rowIndex) => {
        const item = items[rowIndex];
        if (!item) return;
        const path = String(item.path || '');
        const title = String(item.display_name || item.name || path || 'Unknown media');
        const titleEl = row.querySelector('[data-field="media-name"]');
        const pathEl = row.querySelector('[data-field="media-path"]');
        if (titleEl) titleEl.textContent = title;
        if (pathEl) {
            pathEl.textContent = shortenPathForDisplay(path, 110);
            pathEl.title = path;
        }
        if (mediaFeatureState?.isPending(path)) {
            row.querySelectorAll('[data-action]').forEach((element) => {
                if (element instanceof HTMLButtonElement || element instanceof HTMLInputElement) {
                    element.disabled = true;
                    element.setAttribute('aria-disabled', 'true');
                }
            });
        }
    });
}

function updateMobileLiteStats() {
    const statsEl = document.getElementById('mobile-lite-stats');
    if (!statsEl || !mobileLiteState.active) return;
    const summary = dashboardSummaryState.payload?.library;
    const values = summary ? [
        ['Total', toNonNegativeInteger(summary.total)],
        ['Movies', toNonNegativeInteger(summary.movie?.total)],
        ['TV', toNonNegativeInteger(summary.episode?.total)],
        ['Missing', toNonNegativeInteger(summary.movie?.missing)
            + toNonNegativeInteger(summary.episode?.missing)
            + toNonNegativeInteger(summary.video?.missing)]
    ] : [['Total', '—'], ['Movies', '—'], ['TV', '—'], ['Missing', '—']];
    statsEl.replaceChildren();
    values.forEach(([label, value]) => {
        const pill = document.createElement('span');
        pill.className = 'mobile-lite-stat-pill';
        pill.textContent = `${label} ${value}`;
        statsEl.appendChild(pill);
    });
}
function refreshMobileLiteResults() {
    renderMobileLiteSection();
    if (mobileLiteState.active && mobileLiteState.query && !mobileLiteState.loaded) {
        return loadMedia({ passive: true, silent: true });
    }
}

function onMobileLiteQueryInput() {
    document.getElementById('media-section').classList.remove('mobile-revealed');
    const queryInput = document.getElementById('mobile-lite-query');
    mobileLiteState.query = String(queryInput?.value || '').trim();
    mobileLiteState.loaded = false;
    mobileLiteState.error = '';
    renderMobileLiteSection();
    updateMobileLiteQueryControls();
    if (mobileLiteSearchDebounceTimer) {
        clearTimeout(mobileLiteSearchDebounceTimer);
    }
    mobileLiteSearchDebounceTimer = setTimeout(() => {
        mobileLiteSearchDebounceTimer = null;
        refreshMobileLiteResults();
    }, MEDIA_SEARCH_DEBOUNCE_MS);
}

function clearMobileLiteQuery() {
    const queryInput = document.getElementById('mobile-lite-query');
    if (queryInput) {
        queryInput.value = '';
    }
    mobileLiteState.query = '';
    mobileLiteState.loaded = false;
    if (mobileLiteSearchDebounceTimer) {
        clearTimeout(mobileLiteSearchDebounceTimer);
        mobileLiteSearchDebounceTimer = null;
    }
    refreshMobileLiteResults();
}

function syncMobileLiteMode() {
    const shouldBeActive = activeTabId === 'dashboard' && isMobileLiteViewport();
    if (shouldBeActive === mobileLiteState.active) return false;

    const wasActive = mobileLiteState.active;
    mobileLiteState.active = shouldBeActive;
    syncLogPolling();
    if (shouldPollLogs()) loadLogs({ force: true });
    refreshMobileLiteResults();
    if (wasActive && !shouldBeActive && isDashboardActive()) {
        renderDashboardCachedViews();
        refreshVisibleStaleDashboardDetails();
        return true;
    }
    return false;
}

function initMobileLite() {
    const queryInput = document.getElementById('mobile-lite-query');
    if (queryInput) {
        queryInput.value = mobileLiteState.query || '';
    }
    updateMobileLiteQueryControls();
    syncMobileLiteMode();
}

function toggleLogs() {
    const section = document.getElementById('logs-section');
    const isCollapsed = section.classList.toggle('collapsed');
    localStorage.setItem('logsCollapsed', isCollapsed);
    syncLogPolling();
    if (!isCollapsed) {
        loadLogs({ force: true });
        scrollToDashboardSection(section);
    }
}

function toggleTheme() {
    const light = document.documentElement.getAttribute('data-theme') === 'studio-light';
    setTheme(light ? 'studio-dark' : 'studio-light');
}

function setTheme(theme) {
    const newTheme = normalizeTheme(theme);
    startThemeTransition();
    document.documentElement.setAttribute('data-theme', newTheme);
    localStorage.setItem('theme', newTheme);
    updateThemeControl(newTheme);
}

function toggleMediaFiles() {
    const section = document.getElementById('media-section');
    const isCollapsed = section.classList.toggle('collapsed');
    localStorage.setItem('mediaCollapsed', isCollapsed);
    if (!isCollapsed) {
        if (mediaLoadState.loaded) renderMediaList(currentMediaFiles);
        if (!mediaLoadState.loaded || mediaLoadState.error || mediaLoadState.stale) {
            loadMedia({ passive: true, silent: true });
        }
        scrollToDashboardSection(section);
    }
}

function toggleDownloadedInventory() {
    const section = document.getElementById('downloaded-inventory-section');
    const isCollapsed = section.classList.toggle('collapsed');
    if (isCollapsed) {
        resetDownloadedInventoryShrinkSpacer();
    } else {
        renderDownloadedInventory();
        if (!downloadedInventoryState.loaded || downloadedInventoryState.error || downloadedInventoryState.stale) {
            loadDownloadedInventoryPage({
                passive: !downloadedInventoryState.stale,
                preserveOffset: downloadedInventoryState.loaded,
                resetOffset: !downloadedInventoryState.loaded
            }).catch(() => {});
        }
        scrollToDashboardSection(section);
    }
    localStorage.setItem('downloadedInventoryCollapsed', isCollapsed);
}

function initWorklist() {
    const section = document.getElementById('worklist-section');
    if (!section) return;
    const collapsed = localStorage.getItem('worklistCollapsed');
    if (collapsed === 'false') {
        section.classList.remove('collapsed');
        worklistState.open = true;
    }
    renderWorklist();
}

function toggleWorklist() {
    const section = document.getElementById('worklist-section');
    if (!section) return;
    const isCollapsed = section.classList.toggle('collapsed');
    worklistState.open = !isCollapsed;
    localStorage.setItem('worklistCollapsed', isCollapsed);
    if (!isCollapsed) {
        renderWorklist();
        if (!worklistState.loaded || worklistState.error || worklistState.stale) {
            loadWorklist({ passive: !worklistState.stale, preserveSelection: true });
        }
        scrollToDashboardSection(section);
    }
}

function worklistBuildQuery() {
    const params = new URLSearchParams();
    const query = String(worklistState.query || '').trim();
    if (query) params.set('q', query.slice(0, 300));
    params.set('include_upgrades', worklistState.includeUpgrades ? 'true' : 'false');
    if (worklistState.language && worklistState.language !== 'all') params.set('language', worklistState.language);
    if (worklistState.status && worklistState.status !== 'all') params.set('status', worklistState.status);
    if (worklistState.mediaType && worklistState.mediaType !== 'all') params.set('media_type', worklistState.mediaType);
    params.set('sort', worklistState.sort || 'title');
    params.set('offset', String(Math.max(0, Number(worklistState.offset) || 0)));
    params.set('limit', String(Math.min(200, Math.max(1, Number(worklistState.limit) || WORKLIST_DEFAULT_LIMIT))));
    return params;
}

function worklistFacetCount(facets, group, value) {
    return Math.max(0, Number(facets?.[group]?.[value]) || 0);
}

function syncWorklistLanguageOptions(desiredLanguages) {
    const select = document.getElementById('worklist-language');
    if (!select) return;
    const desired = Array.isArray(desiredLanguages) ? desiredLanguages : [];
    const current = worklistState.language;
    select.replaceChildren();
    const all = document.createElement('option');
    all.value = 'all';
    all.textContent = `All languages (${worklistFacetCount(worklistState.facets, 'language', 'all') || worklistState.total})`;
    select.appendChild(all);
    desired.forEach((language) => {
        const token = String(language || '').trim().toLowerCase();
        if (!token) return;
        const option = document.createElement('option');
        option.value = token;
        option.textContent = `${token.toUpperCase()} (${worklistFacetCount(worklistState.facets, 'language', token)})`;
        select.appendChild(option);
    });
    const valid = current === 'all' || desired.includes(current);
    worklistState.language = valid ? current : 'all';
    select.value = worklistState.language;
}

function renderWorklistFacets() {
    const root = document.getElementById('worklist-facets');
    if (!root) return;
    const facets = worklistState.facets || {};
    const labels = {
        blocked_age: 'Blocked by release age',
        blocked_backoff: 'Blocked by backoff',
        episode: 'TV shows',
        eligible: 'Eligible now',
        missing: 'Missing',
        movie: 'Movies',
        retired: 'Retired',
        upgrade: 'Upgrades',
        video: 'Video'
    };
    const entries = [];
    Object.entries(facets.language || {}).forEach(([language, value]) => {
        const count = Math.max(0, Number(value) || 0);
        if (count) entries.push({ label: `Language: ${String(language).toUpperCase()}`, count });
    });
    [['status', WORKLIST_STATUSES], ['media_type', WORKLIST_MEDIA_TYPES], ['kind', ['missing', 'upgrade']]].forEach(([group, values]) => {
        values.forEach((value) => {
            const count = worklistFacetCount(facets, group, value);
            if (count) entries.push({ label: labels[value] || String(value), count });
        });
    });
    root.replaceChildren();
    entries.forEach(({ label, count }) => {
        const badge = document.createElement('span');
        badge.className = 'badge worklist-facet-badge';
        badge.textContent = `${label} ${count}`;
        root.appendChild(badge);
    });
}

function worklistDateLabel(value) {
    return value ? formatDate(value) : '—';
}

function worklistStatusLabel(status) {
    return {
        eligible: 'Eligible now',
        blocked_backoff: 'Blocked by backoff',
        blocked_age: 'Blocked by release age',
        retired: 'Retired'
    }[String(status || '')] || 'Unknown status';
}

const coverageReasonLabels = {
    forced: 'Forced only', bitmap: 'Bitmap excluded', hearing_impaired: 'Hearing-impaired tracks excluded',
    embedded_disabled: 'Embedded text excluded', external_disabled: 'External text excluded',
    unknown_codec: 'Review format', unknown_flags: 'Review track flags', bad_sync: 'Bad Sync', health_problem: 'Confirmed problem'
};

function worklistReasonLabel(reason) {
    return {
        ...coverageReasonLabels,
        missing_required_language: 'Missing required language',
        below_upgrade_threshold: 'Below upgrade threshold',
        upgrade_score_percent_unknown: 'Upgrade score percentage unknown'
    }[String(reason || '')] || String(reason || 'Policy evaluation');
}

function worklistStatusReasonLabel(reason) {
    return {
        eligible_now: 'Eligible now',
        retry_backoff: 'Retry backoff',
        release_age_limit: 'Release age limit',
        retry_retired: 'Retry retired'
    }[String(reason || '')] || String(reason || '');
}

function worklistScoreSummary(item) {
    const entries = Array.isArray(item?.current_subtitles) ? item.current_subtitles : [];
    if (!entries.length) return 'No current subtitle evidence';
    return entries.map((entry) => {
        const percent = isKnownScoreValue(entry?.score_percent) ? `${Number(entry.score_percent)}%` : 'Unknown score';
        const provider = String(entry?.provider || entry?.source || '').trim();
        return provider ? `${percent} · ${provider}` : percent;
    }).join(' · ');
}

function renderWorklistEvidence(item) {
    const entries = Array.isArray(item?.current_subtitles) ? item.current_subtitles : [];
    const evidence = entries.length
        ? entries.map((entry) => {
            const path = String(entry?.path || '').trim();
            const score = isKnownScoreValue(entry?.score_raw) ? `raw ${Number(entry.score_raw)}` : 'raw score unknown';
            const percent = isKnownScoreValue(entry?.score_percent) ? `${Number(entry.score_percent)}%` : 'percentage unknown';
            const source = String(entry?.source || 'unknown');
            return `<li>${escapeHtml(source)} · ${escapeHtml(percent)} (${escapeHtml(score)})${path ? ` · <span class="worklist-path">${escapeHtml(path)}</span>` : ''}</li>`;
        }).join('')
        : '<li>No current subtitle evidence.</li>';
    return `<details class="worklist-evidence"><summary>Evidence</summary><ul>${evidence}</ul></details>`;
}

function libraryCovered() {
    const { payload, error } = dashboardSummaryState;
    const library = payload?.library;
    return !error && !payload?.stale && library?.total > 0
        && ['movie', 'episode', 'video'].every(kind => library[kind].has === library[kind].total);
}

function renderWorklist() {
    const state = worklistState;
    const total = Math.max(0, Number(state.total) || 0);
    const facets = state.facets || {};
    const missingCount = worklistFacetCount(facets, 'kind', 'missing');
    const upgradeCount = worklistFacetCount(facets, 'kind', 'upgrade');
    const totalBadge = document.getElementById('worklist-total-badge');
    const missingBadge = document.getElementById('worklist-missing-badge');
    const upgradeBadge = document.getElementById('worklist-upgrade-badge');
    if (state.detailHeadingsOwned || state.loaded) {
        const headingTotal = missingCount + upgradeCount;
        if (totalBadge) totalBadge.textContent = `${headingTotal} subtitle target${headingTotal === 1 ? '' : 's'}`;
        if (missingBadge) missingBadge.textContent = `Missing ${missingCount}`;
        if (upgradeBadge) upgradeBadge.textContent = `Upgrades ${upgradeCount}`;
    } else if (dashboardSummaryState.payload?.worklist) {
        updateWorklistSummaryBadges(dashboardSummaryState.payload.worklist);
    } else {
        if (totalBadge) totalBadge.textContent = 'Loading…';
        if (missingBadge) missingBadge.textContent = 'Missing —';
        if (upgradeBadge) upgradeBadge.textContent = 'Upgrades —';
    }

    const statusEl = document.getElementById('worklist-status-message');
    if (statusEl) {
        let message = '';
        const filtered = state.query || state.language !== 'all' || state.status !== 'all' || state.mediaType !== 'all';
        if (state.error) message = state.error;
        else if (state.loading && !state.loaded) message = 'Loading worklist…';
        else if (!state.loaded) message = dashboardSummaryState.payload
            ? 'Expand to load the current worklist.'
            : 'Loading cached dashboard summary…';
        else if (!Array.isArray(state.desiredLanguages) || !state.desiredLanguages.length) message = 'No required subtitle languages are configured.';
        else if (!total && filtered) message = 'No worklist targets match these filters.';
        else if (!total) message = libraryCovered()
            ? 'All requested languages are covered.' : 'No subtitle targets found.';
        else if (state.operation?.busy) message = 'Another operation is running; downloads and retry resets are temporarily unavailable.';
        else message = state.loading ? 'Refreshing worklist…' : '';
        statusEl.textContent = message;
        if (!total && filtered && state.loaded && !state.error) {
            statusEl.appendChild(smallActionButton('Clear filters', 'clear-worklist-filters'));
        }
        statusEl.classList.toggle('worklist-error', !!state.error);
    }

    if (!canRenderDashboardDetails('worklist-section')) return;
    syncWorklistLanguageOptions(state.desiredLanguages);
    renderWorklistFacets();
    document.getElementById('worklist-query-clear').disabled = !state.query;

    const selectedRows = (Array.isArray(state.items) ? state.items : []).filter((item) => state.selected.has(String(item?.target_id || '')));
    const eligibleCount = selectedRows.filter((item) => item?.status === 'eligible').length;
    const resetCount = selectedRows.filter((item) => item?.retry?.can_reset === true).length;
    const selectionSummary = document.getElementById('worklist-selection-summary');
    if (selectionSummary) selectionSummary.textContent = `${selectedRows.length} selected · ${eligibleCount} eligible`;
    const downloadButton = document.getElementById('worklist-download-selected');
    const resetButton = document.getElementById('worklist-reset-selected');
    if (downloadButton) {
        downloadButton.textContent = `Download selected eligible (${eligibleCount})`;
        downloadButton.disabled = state.submitting || state.resetting || !!state.operation?.busy || eligibleCount === 0;
        downloadButton.title = eligibleCount ? 'Download exactly the selected eligible targets' : 'Select eligible targets to download';
    }
    if (resetButton) {
        resetButton.textContent = `Reset selected retry (${resetCount})`;
        resetButton.disabled = state.submitting || state.resetting || !!state.operation?.busy || resetCount === 0;
        resetButton.title = resetCount ? 'Reset retry gates for selected targets with retry state' : 'Select targets with retry state to reset';
    }

    const selectionLocked = state.loading || state.submitting || state.resetting;
    document.getElementById('worklist-select-all').disabled = selectionLocked || selectedRows.length === state.items.length;
    document.getElementById('worklist-clear-selection').disabled = selectionLocked || !selectedRows.length;
    const pageInfo = document.getElementById('worklist-page-info');
    const start = total ? Math.min(total, Math.max(0, Number(state.offset) || 0) + 1) : 0;
    const end = total ? Math.min(total, Math.max(0, Number(state.offset) || 0) + (Array.isArray(state.items) ? state.items.length : 0)) : 0;
    if (pageInfo) pageInfo.textContent = `Showing ${start}-${end} of ${total}`;
    const prev = document.getElementById('worklist-prev');
    const next = document.getElementById('worklist-next');
    if (prev) prev.disabled = state.loading || Number(state.offset) <= 0;
    if (next) next.disabled = state.loading || Number(state.offset) + (Number(state.limit) || WORKLIST_DEFAULT_LIMIT) >= total;

    const tbody = document.getElementById('worklist-tbody');
    if (!tbody) return;
    if (!state.loaded && state.loading) {
        tbody.innerHTML = '<tr><td colspan="7" class="text-secondary">Loading worklist…</td></tr>';
        return;
    }
    if (!Array.isArray(state.items) || !state.items.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="text-secondary">${escapeHtml(state.error || (state.loaded ? 'No targets on this page.' : 'Expand to load the current worklist.'))}</td></tr>`;
        return;
    }
    tbody.innerHTML = state.items.map((item) => {
        const targetId = String(item?.target_id || '');
        const checked = state.selected.has(targetId);
        const status = String(item?.status || '');
        const statusClass = status === 'eligible' ? 'badge-success' : (status === 'retired' ? 'badge-error' : 'badge-warning');
        const title = String(item?.media_display_name || item?.media_path || 'Unknown media');
        const path = String(item?.media_path || '');
        const editedBadge = item?.has_search_override === true
            ? '<span class="badge badge-info worklist-edited-badge" title="A saved search identity correction is active">Edited</span>'
            : '';
        const nextEligible = item?.next_eligible_at ? worklistDateLabel(item.next_eligible_at) : '—';
        const lastAttempt = item?.last_attempt_at ? worklistDateLabel(item.last_attempt_at) : 'No attempt recorded';
        const retirement = item?.retry?.retirement_projected ? '<span class="badge badge-warning">Projected retirement</span>' : '';
        const statusReason = worklistStatusReasonLabel(item?.status_reason);
        const statusLabel = worklistStatusLabel(status);
        const canDownload = status === 'eligible';
        const canReset = item?.retry?.can_reset === true;
        const rowActionsDisabled = state.submitting || state.resetting || !!state.operation?.busy;
        const statusDetail = !statusReason || statusReason.toLowerCase() === statusLabel.toLowerCase()
            ? '' : `<div class="text-tertiary small">${escapeHtml(statusReason)}</div>`;
        return `<tr class="worklist-row" data-target-id="${escapeHtml(targetId)}">
            <td class="worklist-select-column" data-label="Select"><input type="checkbox" data-action="worklist-row-selection" data-target-id="${escapeHtml(targetId)}" ${checked ? 'checked' : ''} aria-label="Select ${escapeHtml(title)} ${escapeHtml(item?.language || '')}"></td>
            <td data-label="Media"><div class="worklist-media-title"><span class="worklist-title-text" title="${escapeHtml(title)}">${escapeHtml(title)}</span>${editedBadge}</div><div class="worklist-media-secondary"><span class="worklist-path" title="${escapeHtml(path)}">${escapeHtml(path)}</span><button class="btn-link worklist-details-link" data-action="open-media-details" data-path="${escapeHtml(path)}">Details</button></div></td>
            <td data-label="Language / kind"><span class="lang-tag">${escapeHtml(String(item?.language || '').toUpperCase())}</span> <span class="badge badge-secondary">${escapeHtml(String(item?.kind || '').toUpperCase())}</span></td>
            <td data-label="Reason / status"><div class="worklist-reason-line"><span>${escapeHtml(worklistReasonLabel(item?.reason))}</span><span class="badge ${statusClass}">${escapeHtml(statusLabel)}</span>${retirement}</div>${statusDetail}</td>
            <td data-label="Attempt / next eligible"><div>${escapeHtml(lastAttempt)}</div><div class="text-secondary small worklist-next-eligible">Next: ${escapeHtml(nextEligible)}</div></td>
            <td data-label="Current subtitle"><div>${escapeHtml(worklistScoreSummary(item))}</div>${renderWorklistEvidence(item)}</td>
            <td data-label="Actions"><div class="worklist-row-actions"><button type="button" class="btn btn-primary btn-sm" data-action="worklist-download-row" data-target-id="${escapeHtml(targetId)}"${!canDownload || rowActionsDisabled ? ' disabled' : ''} title="${canDownload ? 'Download this eligible subtitle target' : 'Download is available for eligible targets'}">Download</button><button type="button" class="btn btn-secondary btn-sm" data-action="worklist-reset-row" data-target-id="${escapeHtml(targetId)}"${!canReset || rowActionsDisabled ? ' disabled' : ''} title="${canReset ? 'Reset retry gates for this target' : 'No retry state to reset'}">Reset retry</button></div></td>
        </tr>`;
    }).join('');
}

function onWorklistQueryInput() {
    worklistState.query = String(document.getElementById('worklist-query')?.value || '').slice(0, 300);
    worklistState.offset = 0;
    worklistState.selected.clear();
    loadWorklist({ preserveSelection: true });
}

function onWorklistFilterChange() {
    worklistState.includeUpgrades = !!document.getElementById('worklist-include-upgrades')?.checked;
    worklistState.language = String(document.getElementById('worklist-language')?.value || 'all');
    worklistState.status = String(document.getElementById('worklist-status')?.value || 'all');
    worklistState.mediaType = String(document.getElementById('worklist-media-type')?.value || 'all');
    worklistState.sort = String(document.getElementById('worklist-sort')?.value || 'title');
    worklistState.offset = 0;
    worklistState.selected.clear();
    loadWorklist({ preserveSelection: true });
}

function onWorklistPageSizeChange() {
    resetPageScroll(document.querySelector('#worklist-content .worklist-table-wrap'));
    worklistState.limit = Math.min(200, Math.max(1, Number(document.getElementById('worklist-page-size')?.value) || WORKLIST_DEFAULT_LIMIT));
    worklistState.offset = 0;
    worklistState.selected.clear();
    loadWorklist({ preserveSelection: true });
}

function changeWorklistPage(direction) {
    const delta = Number(direction) || 0;
    if (!delta || worklistState.loading) return;
    const nextOffset = Math.max(0, Number(worklistState.offset) + delta * Number(worklistState.limit));
    if (nextOffset === Number(worklistState.offset) || nextOffset >= Number(worklistState.total)) return;
    worklistState.offset = nextOffset;
    resetPageScroll(document.querySelector('#worklist-content .worklist-table-wrap'));
    worklistState.selected.clear();
    loadWorklist({ preserveSelection: true });
}

function toggleWorklistSelection(targetId, checked) {
    const id = String(targetId || '');
    if (!id) return;
    if (checked) worklistState.selected.add(id);
    else worklistState.selected.delete(id);
    renderWorklist();
}

function toggleWorklistSelectAll(checked) {
    (Array.isArray(worklistState.items) ? worklistState.items : []).forEach((item) => {
        const id = String(item?.target_id || '');
        if (!id) return;
        if (checked) worklistState.selected.add(id);
        else worklistState.selected.delete(id);
    });
    renderWorklist();
}

function worklistSelectedRows() {
    return (Array.isArray(worklistState.items) ? worklistState.items : [])
        .filter((item) => worklistState.selected.has(String(item?.target_id || '')));
}

function worklistErrorCode(error) {
    return String(error?.payload?.code || error?.data?.code || '').trim();
}

function isConflictBusyError(error) {
    const payload = error?.payload || error?.data || {};
    const code = String(payload?.code || '').trim().toLowerCase();
    if (['worklist_busy', 'conflict_busy', 'busy'].includes(code)) return true;
    if (Number(error?.status) !== 409) return false;
    const detail = String(payload?.detail || error?.message || '').trim().toLowerCase();
    return detail.includes('scan or download operation is active')
        || detail.includes('operation is active; retry after it finishes')
        || detail.includes('retry after it finishes');
}

async function refreshWorklistAfterStaleSelection(error) {
    const payload = error?.payload || error?.data || {};
    const staleIds = Array.isArray(payload?.targets) ? payload.targets.map((target) => String(target?.target_id || '')) : [];
    staleIds.forEach((id) => worklistState.selected.delete(id));
    await loadWorklist({ preserveSelection: true });
    worklistState.error = 'Selection changed while you were reviewing it. Refresh completed; choose the targets again.';
    renderWorklist();
}

async function loadWorklist(options = {}) {
    const preserveSelection = options.preserveSelection !== false;
    const url = `${API_BASE}/subtitles/worklist?${worklistBuildQuery().toString()}`;
    return runCoalescedRefresh(worklistLoadCoordinator, url, options, async () => {
        const sequence = ++worklistState.requestSequence;
        worklistState.loading = true;
        if (!preserveSelection) worklistState.selected.clear();
        renderWorklist();
        try {
            const payload = await requestJson(url, { cache: 'no-store' });
            if (sequence !== worklistState.requestSequence) return false;
            const nextItems = Array.isArray(payload?.items) ? payload.items : [];
            const visibleIds = new Set(nextItems.map((item) => String(item?.target_id || '')).filter(Boolean));
            worklistState.items = nextItems;
            worklistState.total = Math.max(0, Number(payload?.total) || 0);
            worklistState.offset = Math.max(0, Number(payload?.offset) || 0);
            worklistState.limit = Math.min(200, Math.max(1, Number(payload?.limit) || worklistState.limit));
            worklistState.desiredLanguages = Array.isArray(payload?.desired_languages)
                ? payload.desired_languages.map((value) => String(value).toLowerCase())
                : [];
            worklistState.facets = payload?.facets && typeof payload.facets === 'object'
                ? payload.facets
                : { language: {}, status: {}, media_type: {}, kind: {} };
            worklistState.operation = payload?.operation && typeof payload.operation === 'object'
                ? payload.operation
                : { busy: false, reason: null };
            worklistState.policy = payload?.policy && typeof payload.policy === 'object' ? payload.policy : {};
            worklistState.providerCooldowns = Array.isArray(payload?.provider_cooldowns) ? payload.provider_cooldowns : [];
            worklistState.generatedAt = payload?.generated_at || null;
            worklistState.error = '';
            worklistState.loaded = true;
            worklistState.stale = false;
            worklistState.detailHeadingsOwned = true;
            worklistState.selected = new Set(Array.from(worklistState.selected).filter((id) => visibleIds.has(id)));
            if (canRenderDashboardDetails('worklist-section')) {
                const queryInput = document.getElementById('worklist-query');
                if (queryInput && queryInput.value !== worklistState.query) queryInput.value = worklistState.query;
                const includeToggle = document.getElementById('worklist-include-upgrades');
                if (includeToggle) includeToggle.checked = !!worklistState.includeUpgrades;
                ['status', 'media-type', 'sort', 'page-size'].forEach((suffix) => {
                    const id = `worklist-${suffix}`;
                    const control = document.getElementById(id);
                    const value = suffix === 'status' ? worklistState.status
                        : suffix === 'media-type' ? worklistState.mediaType
                            : suffix === 'sort' ? worklistState.sort : worklistState.limit;
                    if (control) control.value = String(value);
                });
            }
            return true;
        } catch (error) {
            if (sequence !== worklistState.requestSequence) return false;
            worklistState.error = error?.message || 'Failed to load worklist';
            return false;
        } finally {
            if (sequence === worklistState.requestSequence) {
                worklistState.loading = false;
                renderWorklist();
            }
        }
    });
}
function worklistActionRows(targetId) {
    const normalizedTargetId = String(targetId || '');
    if (!normalizedTargetId) return [];
    const target = (Array.isArray(worklistState.items) ? worklistState.items : [])
        .find((item) => String(item?.target_id || '') === normalizedTargetId);
    return target ? [target] : [];
}

async function downloadWorklistSelected(targetId = null) {
    if (worklistState.submitting || worklistState.resetting || worklistState.operation?.busy) return;
    const singleTarget = targetId !== null;
    const rows = singleTarget ? worklistActionRows(targetId) : worklistSelectedRows();
    const eligibleIds = rows.filter((item) => item?.status === 'eligible').map((item) => String(item.target_id));
    if (!eligibleIds.length) {
        showStatus(singleTarget ? 'This subtitle target is no longer eligible' : 'Select at least one eligible worklist target', 'info');
        return;
    }
    worklistState.submitting = true;
    worklistState.error = '';
    renderWorklist();
    activeDownloadCount = eligibleIds.length;
    activityState.download.active = true;
    activityState.download.count = eligibleIds.length;
    updateActivity();
    showOverlay(singleTarget ? 'Downloading subtitle target…' : 'Downloading selected subtitles…', `Processing ${eligibleIds.length} exact target${eligibleIds.length === 1 ? '' : 's'}`);
    try {
        let result = await requestJson(`${API_BASE}/subtitles/worklist/download`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ target_ids: eligibleIds })
        });
        const conflictCount = Number(result?.conflict_count || 0);
        const conflictResolution = result?.conflict_resolution;
        if (conflictCount > 0 && conflictResolution?.session_id && Array.isArray(conflictResolution?.conflicts) && conflictResolution.conflicts.length) {
            const resolved = await resolveWorklistConflictSession(
                conflictResolution,
                new Set(rows.map((item) => item.media_path)).size
            );
            result = Object.assign({}, result, { conflict_resolution_applied: resolved });
        }
        if (!singleTarget) worklistState.selected.clear();
        await loadMedia({ silent: true, refreshDependents: false });
        refreshDownloadedInventoryAfterMediaLoad();
        await loadWorklist({ preserveSelection: singleTarget });
        if (result?.cancelled) showStatus(result.message || 'Download stopped', 'info');
        else if (result?.worklist?.skipped_targets?.length) showStatus('Some selected targets changed while downloading; review the refreshed worklist', 'warning');
        else showStatus(singleTarget ? 'Subtitle target processed' : 'Selected subtitle targets processed', 'success');
    } catch (error) {
        if (Number(error?.status) === 409 && worklistErrorCode(error) === 'selection_stale') {
            await refreshWorklistAfterStaleSelection(error);
        } else if (Number(error?.status) === 409 && worklistErrorCode(error) === 'worklist_busy') {
            await loadWorklist({ preserveSelection: true });
            worklistState.error = error?.message || 'Worklist is busy';
            renderWorklist();
        } else {
            await loadWorklist({ preserveSelection: true });
            worklistState.error = error?.message || 'Selected download failed; refreshing worklist state.';
            renderWorklist();
        }
    } finally {
        worklistState.submitting = false;
        activeDownloadCount = 0;
        activityState.download.active = false;
        activityState.download.count = 0;
        updateActivity();
        hideOverlay();
        loadLogs();
        renderWorklist();
    }
}

async function resolveWorklistConflictSession(conflictResolution, pathCount) {
    // A busy conflict resolver keeps the existing session valid. Re-open the
    // shared decision modal so the user can retry explicitly after the other
    // mutation releases its reservation.
    while (true) {
        const accepted = await openManualConflictResolutionModal(conflictResolution, pathCount);
        try {
            return await requestManualConflictResolve(String(conflictResolution.session_id), accepted);
        } catch (error) {
            if (!isConflictBusyError(error)) throw error;
            showStatus(error?.message || 'Conflict resolution is busy; retry your decision when the active operation finishes', 'warning');
        }
    }
}

async function resetWorklistSelected(targetId = null) {
    if (worklistState.submitting || worklistState.resetting || worklistState.operation?.busy) return;
    const singleTarget = targetId !== null;
    const rows = singleTarget ? worklistActionRows(targetId) : worklistSelectedRows();
    const targetIds = rows.filter((item) => item?.retry?.can_reset === true).map((item) => String(item.target_id));
    if (!targetIds.length) {
        showStatus(singleTarget ? 'This target has no retry state to reset' : 'Select targets with retry state to reset', 'info');
        return;
    }
    wakeDashboardSummary();
    worklistState.resetting = true;
    worklistState.error = '';
    renderWorklist();
    try {
        const result = await requestJson(`${API_BASE}/subtitles/worklist/reset-retry`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ target_ids: targetIds })
        });
        if (!singleTarget) worklistState.selected.clear();
        await loadWorklist({ preserveSelection: singleTarget });
        showStatus(result?.message || `Retry state reset for ${Number(result?.reset_count) || 0} subtitle targets`, 'success');
    } catch (error) {
        if (Number(error?.status) === 409 && worklistErrorCode(error) === 'selection_stale') {
            await refreshWorklistAfterStaleSelection(error);
        } else if (Number(error?.status) === 409 && worklistErrorCode(error) === 'worklist_busy') {
            await loadWorklist({ preserveSelection: true });
            worklistState.error = error?.message || 'Worklist is busy';
            renderWorklist();
        } else {
            await loadWorklist({ preserveSelection: true });
            worklistState.error = error?.message || 'Retry reset failed; refreshing worklist state.';
            renderWorklist();
        }
    } finally {
        worklistState.resetting = false;
        renderWorklist();
    }
}

function startThemeTransition() {
    const root = document.documentElement;
    const hasLargeList = currentMediaFiles.length >= THEME_TRANSITION_LIST_THRESHOLD;
    if (hasLargeList) {
        root.classList.add('no-list-transitions');
    }
    root.classList.add('theme-transition');
    if (themeTransitionTimeout) {
        clearTimeout(themeTransitionTimeout);
    }
    themeTransitionTimeout = setTimeout(() => {
        root.classList.remove('theme-transition');
        root.classList.remove('no-list-transitions');
    }, 300);
}

function updateThemeControl(theme) {
    const select = document.getElementById('theme-select');
    if (select) select.value = theme;
    updateThemeMenuSelection(theme);
    updateThemeIcon(theme);
}

function updateThemeIcon(theme) {
    const icon = document.getElementById('theme-icon');
    if (!icon) return;

    if (theme === 'studio-light') {
        icon.innerHTML = '<circle cx="12" cy="12" r="5"></circle><line x1="12" y1="1" x2="12" y2="3"></line><line x1="12" y1="21" x2="12" y2="23"></line><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"></line><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"></line><line x1="1" y1="12" x2="3" y2="12"></line><line x1="21" y1="12" x2="23" y2="12"></line><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"></line><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"></line>';
        return;
    }
    icon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path>';
}

function formatAutomationRulePreviewValue(value, unit) {
    const numericValue = Number(value);
    const safeValue = Number.isFinite(numericValue) ? numericValue : value;
    const plural = Number(safeValue) === 1 ? unit : `${unit}s`;
    return `${safeValue} ${plural}`;
}

function syncAutomationRulePreview() {
    const preview = document.getElementById('automation-rule-preview');
    const ageInput = document.getElementById('automation-retire-min-age-days');
    const attemptsInput = document.getElementById('automation-retire-min-attempts');
    if (!preview || !ageInput || !attemptsInput) return;

    const ageDays = clampNumber(ageInput.value, 0, 3650, 30, true);
    const attempts = clampNumber(attemptsInput.value, 1, 100, 8, true);
    const age = formatAutomationRulePreviewValue(ageDays, 'day');
    const tries = formatAutomationRulePreviewValue(attempts, 'attempt');
    preview.textContent = !ageInput.validity.valid || !attemptsInput.validity.valid
        ? 'Enter a valid age and attempt count.'
        : ageDays ? `Stop retries only after ${age} in the library and ${tries} per language.`
            : `Stop retries after ${tries} per language, regardless of item age.`;
}

function initAutomationRulePreview() {
    ['automation-retire-min-age-days', 'automation-retire-min-attempts'].forEach((id) => {
        const input = document.getElementById(id);
        if (input) {
            input.addEventListener('input', syncAutomationRulePreview);
            input.addEventListener('change', syncAutomationRulePreview);
        }
    });
    syncAutomationRulePreview();
}

// Navigation
function renderDashboardCachedViews() {
    updateStats();
    updateMobileLiteStats();
    if (mediaLoadState.loaded) renderMediaList(currentMediaFiles);
    if (worklistState.loaded || worklistState.loading) renderWorklist();
    if (downloadedInventoryState.loaded || downloadedInventoryState.loading) renderDownloadedInventory();
}

function refreshVisibleStaleDashboardDetails() {
    if (!dashboardSummaryState.preloadReleased) return;
    if (!mediaSearchTimer && (!mediaLoadState.loaded || mediaLoadState.error || mediaLoadState.stale)
        && canRenderDashboardDetails('media-section')) {
        loadMedia({ passive: true, silent: true });
    }
    if (mobileLiteState.active && mobileLiteState.query && !mobileLiteState.loaded && !mobileLiteSearchDebounceTimer) {
        refreshMobileLiteResults();
    }
    if ((!worklistState.loaded || worklistState.stale || worklistState.error)
        && canRenderDashboardDetails('worklist-section')) {
        loadWorklist({ passive: true, preserveSelection: true });
    }
    if ((!downloadedInventoryState.loaded || downloadedInventoryState.stale || downloadedInventoryState.error)
        && canRenderDashboardDetails('downloaded-inventory-section')) {
        loadDownloadedInventoryPage({ passive: true, preserveOffset: true }).catch(() => {});
    }
}

function showTab(tabId) {
    const settingsVisible = !document.getElementById('settings-tab').classList.contains('hidden');
    const sharedDraft = tabId === 'dashboard' && isSettingUpLibrary();
    if (settingsVisible && tabId !== 'settings' && settingsDraftDirty && !sharedDraft) {
        const confirmed = window.confirm('You have unsaved settings changes. Leave without saving?');
        if (!confirmed) {
            return;
        }
        setSettingsDirtyState(false);
        loadSettings();
    }

    const tabs = ['dashboard', 'settings', 'help', 'about'];
    tabs.forEach(t => {
        document.getElementById(`${t}-tab`).classList.add('hidden');
        document.getElementById(`nav-${t}`).classList.remove('btn-primary');
        document.getElementById(`nav-${t}`).classList.add('btn-secondary');
    });

    document.getElementById(`${tabId}-tab`).classList.remove('hidden');
    document.getElementById(`nav-${tabId}`).classList.add('btn-primary');
    document.getElementById(`nav-${tabId}`).classList.remove('btn-secondary');
    activeTabId = tabId;
    renderLibrarySetup();
    if (tabId !== 'dashboard') {
        resetDownloadedInventoryShrinkSpacer();
    }

    const desktopViewsRendered = syncMobileLiteMode();
    if (tabId === 'dashboard') {
        if (!desktopViewsRendered) renderDashboardCachedViews();
        if (mediaMode === 'excluded') renderIgnoredList();
        refreshVisibleStaleDashboardDetails();
    }
    if (tabId === 'about') {
        loadChangelogDoc();
        loadAboutDoc();
    }
    updateSettingsActionState();
    updateScrollFabVisibility();
    syncBackgroundPolling({ immediate: tabId === 'dashboard' });
    if (tabId === 'settings' && isPageVisible()) {
        loadScanSourceHealth();
        if (studioSettings && !ignoreViewerDirty()) reloadIgnoreViewer();
    }
}

let subtitleBackupList = null;

async function loadSubtitleBackups() {
    const controls = document.getElementById('subtitle-backups');
    const status = document.getElementById('subtitle-backups-status');
    const list = document.getElementById('subtitle-backups-list');
    controls.disabled = true;
    status.textContent = 'Loading backups…';
    list.replaceChildren();
    subtitleBackupList = null;
    try {
        const data = await requestJson(`${API_BASE}/subtitles/backups`, { cache: 'no-store' });
        for (const backup of data.backups) {
            const row = document.createElement('div');
            row.className = 'flex align-center justify-between gap-sm';
            const details = document.createElement('div');
            const path = document.createElement('p');
            path.textContent = backup.original_path;
            const info = document.createElement('span');
            info.className = 'text-secondary small';
            info.textContent = `${formatDate(backup.created_at)} · ${backup.operation} · ${formatBytes(backup.size_bytes) || '0 B'}`;
            details.append(path, info);
            const restore = document.createElement('button');
            restore.className = 'btn btn-secondary btn-sm';
            restore.textContent = 'Restore';
            restore.setAttribute('aria-label', `Restore ${backup.original_path} from ${formatDate(backup.created_at)}`);
            restore.dataset.action = 'restore-subtitle-backup';
            restore.dataset.id = backup.id;
            row.append(details, restore);
            list.appendChild(row);
        }
        subtitleBackupList = data;
        const count = data.backups.length;
        status.textContent = `Available backups: ${count}. Retention limits: ${data.max_count} backups, ${data.max_age_days} days.`;
        document.getElementById('load-subtitle-backups').textContent = 'Refresh backups';
    } catch (error) {
        status.textContent = error?.message || 'Unable to load backups';
    } finally {
        controls.disabled = false;
    }
}

async function restoreSubtitleBackup(id) {
    const backup = subtitleBackupList?.backups.find(item => item.id === id);
    const controls = document.getElementById('subtitle-backups');
    if (!backup || controls.disabled) return;
    const policy = subtitleBackupList.replace_existing
        ? 'If a file exists there, it will be backed up before replacement.'
        : 'Restore requires the original path to be empty.';
    const confirmed = await confirmAction('Restore subtitle backup?', {
        body: `Restore the ${backup.operation} backup from ${formatDate(backup.created_at)}? ${policy} Renamed copies will remain in place.`,
        fileLabel: 'Original path',
        filePath: backup.original_path,
        confirmLabel: 'Restore'
    });
    if (!confirmed) return;
    controls.disabled = true;
    try {
        const result = await requestJson(`${API_BASE}/subtitles/backups/restore`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id })
        });
        showStatus(`Restored ${result.original_path}`, 'success');
        await loadMedia();
        await loadSubtitleBackups();
        return true;
    } catch (error) {
        showStatus(error?.message || 'Restore failed', 'error');
    } finally {
        controls.disabled = false;
    }
}

function isSettingUpLibrary() {
    return librarySetup.storageReady && settingsBaseline && librarySetup.total === 0;
}

function renderLibrarySetup() {
    const panel = document.getElementById('library-setup');
    if (!panel) return;
    const populated = librarySetup.total > 0;
    const setup = isSettingUpLibrary();
    const scanning = activityState.scan.running || librarySetup.scan?.running;
    panel.classList.toggle('hidden', !setup);
    panel.disabled = settingsSaving || !!scanning;
    document.getElementById('library-actions').classList.toggle('hidden', !populated);
    document.getElementById('library-sources').classList.toggle('hidden', !setup);
    for (const id of ['stats-total', 'stats-library-summary']) {
        document.getElementById(id).classList.toggle('hidden', !!setup);
    }

    // Both views use the same controls so navigating to Providers preserves the draft.
    const host = setup && activeTabId === 'dashboard' ? 'setup' : 'settings';
    studioSettings?.setSetupMode(host === 'setup');
    for (const [slot, id] of [['folders', 'folder-editor'], ['languages', 'language-editor']]) {
        const destination = document.getElementById(host + '-' + slot);
        const editor = document.getElementById(id);
        if (editor.parentNode !== destination) destination.append(editor);
    }

    const status = document.getElementById('library-setup-status');
    if (librarySetup.storageReady === false || librarySetup.settingsFailed) {
        status.textContent = 'Library settings unavailable. Check storage and reload the page.';
    } else if (populated) {
        status.textContent = '';
    } else if (!setup) {
        status.textContent = dashboardSummaryState.error ? 'Library counts unavailable. Retrying…' : 'Loading library settings…';
    } else {
        const enabled = currentSettings.scan_paths.some(entry => entry.enabled && entry.path.trim());
        const scanned = librarySetup.sources?.some(source => source.enabled && source.last_checked);
        status.textContent = scanning ? 'Scanning media…'
            : !librarySetup.scan ? 'Waiting for scan status. Refresh if the connection fails.'
            : !enabled ? 'Add or enable a media folder to scan.'
            : !librarySetup.sources ? 'Check folder access before scanning.'
            : scanned ? 'No titles found. Check the folders below and retry.'
            : 'Review your folders and languages, then run your first scan.';
        document.getElementById('setup-save').disabled = !settingsDraftDirty;
        document.getElementById('setup-cancel').disabled = !settingsDraftDirty;
        document.getElementById('setup-scan').disabled = !enabled || !librarySetup.scan || !!scanning || settingsSaving;
        document.getElementById('setup-scan').textContent = settingsDraftDirty ? 'Save and scan' : 'Scan';
        const providers = currentSettings.providers.length;
        document.getElementById('setup-providers').textContent = providers + (providers === 1 ? ' provider enabled' : ' providers enabled');
    }
}

async function scanSetup() {
    if (document.getElementById('setup-scan').disabled) return;
    if (settingsDraftDirty && !await saveSettings()) return;
    if (settingsBaseline.scan_paths.some(entry => entry.enabled)) await scanMedia();
}

function smallActionButton(label, action, data = {}) {
    const button = document.createElement('button');
    button.className = 'btn btn-secondary btn-sm';
    button.textContent = label;
    Object.assign(button.dataset, { action }, data);
    return button;
}

function scanOutcome(source) {
    if (!source.enabled) return 'Disabled';
    const parts = [];
    const count = (n, item) => n + ' ' + item + (n === 1 ? '' : 's');
    if (source.status !== 'completed') parts.push(source.status.replaceAll('_', ' '));
    if (source.last_error && source.last_error !== source.status) parts.push(source.last_error);
    if (source.returned_count) parts.push(count(source.returned_count, 'video') + ' found');
    if (source.below_min_size_count) {
        parts.push(count(source.below_min_size_count, 'video') + ' skipped below ' + source.min_size_bytes / 1048576 + ' MB');
    }
    if (source.excluded_folder_count) parts.push(count(source.excluded_folder_count, 'folder') + ' excluded');
    if (source.excluded_file_count) parts.push(count(source.excluded_file_count, 'video file') + ' excluded by folder');
    if (source.ignored_file_count) parts.push(count(source.ignored_file_count, 'video file') + ' excluded individually');
    return parts.join(' · ') || (source.candidate_count === 0 ? 'No supported videos found' : 'Scan completed');
}

function renderScanOutcomes(container, sources) {
    const checked = sources.filter(source => source.enabled && source.last_checked);
    container.replaceChildren();
    if (!checked.length) return;
    const details = document.createElement('details');
    details.open = checked.some(source => source.status !== 'completed' || !source.returned_count);
    const summary = document.createElement('summary');
    summary.textContent = 'Last scan by folder';
    details.appendChild(summary);
    for (const source of checked) {
        const row = document.createElement('p');
        row.textContent = source.path + ' · ' + scanOutcome(source);
        details.appendChild(row);
    }
    const actions = document.createElement('div');
    actions.className = 'setup-actions';
    actions.appendChild(smallActionButton('Folder settings', 'scan-settings', { section: 'paths', control: 'new-path' }));
    if (checked.some(source => source.excluded_folder_count || source.excluded_file_count || source.status === 'excluded')) {
        actions.appendChild(smallActionButton('Exclusions', 'scan-settings', { section: 'paths', control: 'new-excluded-path' }));
    }
    if (checked.some(source => source.below_min_size_count)) {
        actions.appendChild(smallActionButton('Scan & Performance', 'scan-settings', { section: 'advanced', control: 'min-video-size' }));
    }
    if (checked.some(source => source.ignored_file_count)) actions.appendChild(smallActionButton('View excluded files', 'review-ignored'));
    details.appendChild(actions);
    container.appendChild(details);
}

let sourceRequest = 0;
async function loadScanSourceHealth() {
    const container = document.getElementById('scan-source-health');
    if (!container) return;
    const warnings = document.getElementById('library-sources');
    const request = ++sourceRequest;
    try {
        const sources = settingsBaseline?.scan_paths?.length
            ? (await requestJson(`${API_BASE}/scan/sources`)).sources : [];
        if (request !== sourceRequest) return;
        librarySetup.sources = sources;
        container.replaceChildren();
        renderScanOutcomes(warnings, sources);
        for (const source of sources) {
            const row = document.createElement('p');
            const last = source.last_success ? formatDateMinutes(source.last_success) : 'never';
            const checked = source.last_checked ? ` as of ${formatDateMinutes(source.last_checked)}` : '';
            row.textContent = `${source.path} · ${scanOutcome(source)}${checked} · Last successful scan ${last}`;
            container.appendChild(row);
        }
    } catch {
        if (request !== sourceRequest) return;
        librarySetup.sources = null;
        warnings.textContent = 'Scan history unavailable. Check storage and reload.';
        container.textContent = 'Scan history unavailable. Check storage and reload.';
    }
    renderLibrarySetup();
}

function normalizeStringList(items) {
    return (items || []).map(item => String(item || '').trim()).filter(Boolean);
}

function normalizePathEntries(items) {
    const normalized = [];
    for (const item of (items || [])) {
        if (typeof item === 'string') {
            const path = item.trim();
            if (path) normalized.push({ path, enabled: true });
            continue;
        }
        const path = String(item?.path || '').trim();
        if (!path) continue;
        normalized.push({
            path,
            enabled: item?.enabled !== false
        });
    }
    return normalized;
}

function normalizeCopyPathMappings(items) {
    const cleaned = [];
    const seen = new Set();
    for (const item of (items || [])) {
        const sourcePrefix = String(item?.source_prefix || '').trim();
        const targetPrefix = String(item?.target_prefix || '').trim();
        if (!sourcePrefix || !targetPrefix) continue;
        const key = `${sourcePrefix.toLowerCase()}|${targetPrefix.toLowerCase()}`;
        if (seen.has(key)) continue;
        seen.add(key);
        cleaned.push({
            source_prefix: sourcePrefix,
            target_prefix: targetPrefix,
            enabled: item?.enabled !== false
        });
    }
    return cleaned;
}

function getAvailableEmbeddedParserModes(settings) {
    const ffprobeAvailable = !!settings?.tool_status?.ffprobe?.available;
    const modes = ['AUTO', 'ENZYME', 'SUBLIMINAL'];
    if (ffprobeAvailable) {
        modes.splice(2, 0, 'FFPROBE');
    }
    return modes;
}

function updateEmbeddedParserModeUI(settings) {
    const selectEl = document.getElementById('embedded-subtitle-parser-mode');
    const statusEl = document.getElementById('ffprobe-status');
    if (!selectEl || !statusEl) return;

    const availableModes = getAvailableEmbeddedParserModes(settings);
    const requestedMode = String(settings?.embedded_subtitle_parser_mode || 'AUTO').toUpperCase();
    const effectiveMode = availableModes.includes(requestedMode) ? requestedMode : 'AUTO';

    selectEl.innerHTML = availableModes
        .map((mode) => `<option value="${mode}">${mode}</option>`)
        .join('');
    selectEl.value = effectiveMode;

    const ffprobe = settings?.tool_status?.ffprobe || {};
    if (ffprobe.available) {
        const source = ffprobe.source || 'path';
        const path = ffprobe.path ? ` (${ffprobe.path})` : '';
        statusEl.textContent = `ffprobe: available via ${source}${path}`;
        statusEl.title = ffprobe.path || '';
    } else {
        statusEl.textContent = 'ffprobe: not detected (place ffprobe in ./external or PATH)';
        statusEl.title = '';
    }
}

function clampNumber(value, min, max, fallback, integer = true) {
    const parsed = integer ? parseInt(value, 10) : parseFloat(value);
    if (!Number.isFinite(parsed)) {
        return fallback;
    }
    return Math.min(max, Math.max(min, parsed));
}

function updateSubdirCopySettingState() {
    const detectCheckbox = document.getElementById('detect-subdir-external-subtitles');
    const copyCheckbox = document.getElementById('copy-subdir-subtitles-next-to-media');
    const copyWrap = document.getElementById('copy-subdir-subtitles-wrap');
    if (!detectCheckbox || !copyCheckbox || !copyWrap) return;

    const detectEnabled = !!detectCheckbox.checked;
    copyCheckbox.disabled = !detectEnabled;
    if (!detectEnabled) {
        copyCheckbox.checked = false;
    }
    copyWrap.classList.toggle('setting-dependent-disabled', !detectEnabled);
}

function initSubdirSubtitleSettingsBehavior() {
    const detectCheckbox = document.getElementById('detect-subdir-external-subtitles');
    if (!detectCheckbox) return;
    detectCheckbox.addEventListener('change', () => {
        updateSubdirCopySettingState();
    });
    updateSubdirCopySettingState();
}

function normalizeProviderToken(value) {
    return settingsFeatureState?.normalizeProviderToken?.(value) || '';
}

function normalizeProviderList(values) {
    return settingsFeatureState?.normalizeProviderList?.(values) || [];
}

function normalizeProviderLanguageList(values) {
    return settingsFeatureState?.normalizeProviderLanguageList?.(values) || [];
}

function normalizeProviderCredentials(value) {
    return settingsFeatureState?.normalizeProviderCredentials?.(value) || {};
}

function providerStatusLabel(status, cooldownRemainingSeconds) {
    const token = normalizeProviderToken(status || 'idle');
    if (token === 'healthy') return 'Healthy';
    if (token === 'rate_limited') return 'Rate Limited';
    if (token === 'cooldown') {
        const minutes = Math.max(1, Math.ceil((Number(cooldownRemainingSeconds || 0)) / 60));
        return `Cooldown ${minutes}m`;
    }
    if (token === 'retired') return 'Retired';
    if (token === 'disabled') return 'Disabled';
    if (token === 'no_matches') return 'Search OK · No matches';
    if (token === 'unsupported') return 'Unsupported request';
    if (token === 'error') return 'Failed · See details';
    if (token === 'idle') return 'Idle';
    return 'Unknown';
}

function providerStatusClass(status) {
    const token = normalizeProviderToken(status || 'idle');
    if (token === 'healthy') return 'provider-status-healthy';
    if (token === 'rate_limited') return 'provider-status-rate-limited';
    if (token === 'cooldown') return 'provider-status-cooldown';
    if (token === 'disabled') return 'provider-status-disabled';
    if (token === 'idle') return 'provider-status-idle';
    return 'provider-status-unknown';
}

function formatProviderAvgSeconds(value) {
    const numeric = Number(value || 0);
    if (!Number.isFinite(numeric) || numeric <= 0) return '-';
    if (numeric >= 100) return `${Math.round(numeric)}s`;
    return `${numeric.toFixed(1)}s`;
}

function providerStatusTooltip(providerName, statusData, effectiveStatusLabel) {
    const lines = [
        `${providerName}: ${effectiveStatusLabel}`
    ];
    if (statusData.cooldown_remaining_seconds > 0) {
        const until = new Date(Date.now() + (statusData.cooldown_remaining_seconds * 1000));
        lines.push(`cooldown until ${until.toLocaleString()}`);
    }
    if (statusData.last_result_at) {
        lines.push(`last result ${formatDate(statusData.last_result_at)}`);
    }
    if (statusData.last_error) {
        lines.push(`last error ${statusData.last_error}`);
    }
    return lines.join('\n');
}

function providerMetricValue(statusData, key, fallback = 0) {
    const diagnostics = statusData?.diagnostics || {};
    const value = statusData?.[key] ?? diagnostics?.[key];
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : fallback;
}

function providerDiagnosticErrorCount(statusData) {
    const diagnostics = statusData?.diagnostics || {};
    const failures = Number(diagnostics.initialize_failures || 0)
        + Number(diagnostics.search_failures || 0)
        + Number(diagnostics.download_failures || 0)
        + Number(diagnostics.invalid_content || 0);
    const listed = Array.isArray(statusData?.errors) ? statusData.errors.length : 0;
    const failed = Number(statusData?.failed || 0);
    return Math.max(0, failures, listed, failed, statusData?.last_error || diagnostics.last_error ? 1 : 0);
}

function configuredProviderLanguages() {
    const input = document.getElementById('languages');
    const values = input
        ? String(input.value || '').split(',')
        : (currentSettings.languages || []);
    return normalizeProviderLanguageList(values);
}

function providerSupportMetadata(providerToken) {
    const supportedLanguages = providerCatalogState?.supported_languages;
    if (!supportedLanguages || !Object.prototype.hasOwnProperty.call(supportedLanguages, providerToken)) {
        return null;
    }
    const values = supportedLanguages[providerToken];
    return values === null || values === undefined
        ? null
        : normalizeProviderLanguageList(values);
}

function providerLanguageStatuses(providerToken) {
    const configured = configuredProviderLanguages();
    if (!configured.length) return [];
    const supported = providerSupportMetadata(providerToken);
    const supportedSet = new Set((supported || []).map(language => language.toLowerCase()));
    const status = supported === null
        ? 'Unknown'
        : null;
    return configured.map(language => ({
        language,
        label: `${language.toUpperCase()}: ${status || (supportedSet.has(language.toLowerCase()) ? 'Supported' : 'Not supported')}`
    }));
}

function providerLanguageLabel(providerToken) {
    const configured = configuredProviderLanguages();
    if (!configured.length) return 'No languages configured';
    return providerLanguageStatuses(providerToken).map(entry => entry.label).join(' · ');
}

function renderProviderLanguageNode(node, providerToken) {
    if (!(node instanceof HTMLElement)) return;
    const entries = providerLanguageStatuses(providerToken);
    node.replaceChildren();
    if (!entries.length) {
        node.textContent = 'No languages configured';
        node.setAttribute('aria-label', node.textContent);
        node.title = `Configured language support: ${node.textContent}; live coverage may vary`;
        return;
    }
    entries.forEach((entry, index) => {
        const language = document.createElement('span');
        language.className = 'provider-language-entry';
        language.textContent = `${index ? ' · ' : ''}${entry.label}`;
        node.appendChild(language);
    });
    const label = entries.map(entry => entry.label).join(' · ');
    node.setAttribute('aria-label', label);
    node.title = `Configured language support: ${label}; live coverage may vary`;
}

function updateProviderLanguageLabels() {
    document.querySelectorAll('#provider-catalog-list .provider-languages').forEach((node) => {
        const providerToken = normalizeProviderToken(node.dataset.providerLanguage || '');
        if (providerToken) renderProviderLanguageNode(node, providerToken);
    });
    document.querySelectorAll('#provider-catalog-list [data-provider-language-metric]').forEach((node) => {
        const providerToken = normalizeProviderToken(node.dataset.providerLanguageMetric || '');
        const value = node.querySelector('[data-provider-language-value]');
        if (!providerToken || !(value instanceof HTMLElement)) return;
        const label = providerLanguageLabel(providerToken);
        renderProviderLanguageNode(value, providerToken);
        node.title = `Configured language support: ${label}; live coverage may vary`;
    });
}

function formatProviderCount(value) {
    return String(Math.max(0, Math.round(Number(value) || 0)));
}

function formatProviderDuration(value) {
    const seconds = Number(value || 0);
    if (!Number.isFinite(seconds) || seconds <= 0) return '-';
    if (seconds >= 100) return `${Math.round(seconds)}s`;
    return `${seconds.toFixed(1)}s`;
}

function providerLegacyStats() {
    const legacy = settingsFeatureState?.providerStatus?.legacy;
    if (!legacy || typeof legacy !== 'object') return null;
    return legacy;
}

function captureProviderDisclosureState() {
    document.querySelectorAll('#provider-catalog-list .provider-item').forEach((item) => {
        const provider = normalizeProviderToken(item.dataset.provider || item.querySelector('[data-provider-runtime]')?.getAttribute('data-provider-runtime'));
        if (!provider) return;
        providerDisclosureState.set(provider, {
            expanded: !!item.querySelector('.studio-provider')?.open,
            credentialsOpen: !!item.querySelector('.provider-credentials-details')?.open,
            diagnosticsOpen: !!item.querySelector('.provider-diagnostics-details')?.open
        });
    });
}

function restoreProviderDisclosureState(item, providerToken) {
    const state = providerDisclosureState.get(providerToken);
    if (!state) return;
    const expanded = item.querySelector('.studio-provider');
    if (expanded) expanded.open = state.expanded;
    const credentials = item.querySelector('.provider-credentials-details');
    const diagnostics = item.querySelector('.provider-diagnostics-details');
    if (credentials) credentials.open = !!state.credentialsOpen;
    if (diagnostics) diagnostics.open = !!state.diagnosticsOpen;
}

function appendProviderLabel(parent, label, value, title = '') {
    const element = document.createElement('span');
    element.className = 'provider-diagnostic-metric';
    if (label === 'Last error') {
        element.classList.add('provider-diagnostic-long-value');
    }
    element.title = title || `${label}: ${value}`;
    const strong = document.createElement('strong');
    strong.textContent = `${label}:`;
    element.append(strong, document.createTextNode(` ${value}`));
    parent.appendChild(element);
    return element;
}

function renderProviderDiagnosticDetails(container, providerToken, statusData) {
    container.replaceChildren();
    const diagnostics = statusData?.diagnostics || {};
    const stageDurations = diagnostics.stage_durations || {};
    const stageText = Object.entries(stageDurations)
        .map(([stage, seconds]) => `${stage} ${formatProviderDuration(seconds)}`)
        .join(' · ');
    const summary = document.createElement('div');
    summary.className = 'provider-diagnostics-grid';
    appendProviderLabel(summary, 'Initialize attempts', formatProviderCount(diagnostics.initialize_attempts));
    appendProviderLabel(summary, 'Provider attempts', formatProviderCount(providerMetricValue(statusData, 'attempted') || diagnostics.search_attempts));
    appendProviderLabel(summary, 'Successful searches', formatProviderCount(providerMetricValue(statusData, 'successful') || diagnostics.search_successes));
    appendProviderLabel(summary, 'No matches', formatProviderCount(providerMetricValue(statusData, 'no_result') || diagnostics.search_no_matches));
    appendProviderLabel(summary, 'Candidates', formatProviderCount(diagnostics.candidate_count));
    appendProviderLabel(summary, 'Saved this window', formatProviderCount(diagnostics.saved_count));
    appendProviderLabel(summary, 'Lifetime saved', formatProviderCount(statusData?.downloaded_subtitles_total));
    appendProviderLabel(summary, 'Download attempts', formatProviderCount(diagnostics.download_attempts));
    appendProviderLabel(summary, 'Content downloads', formatProviderCount(diagnostics.content_downloads));
    appendProviderLabel(summary, 'Rejections', Object.entries(diagnostics.rejection_reasons || {})
        .map(([reason, count]) => reason.replaceAll('_', ' ') + ' ' + count).join(', ') || '—');
    appendProviderLabel(summary, 'Rejected score/FPS', `${formatProviderCount(diagnostics.rejected_score)}/${formatProviderCount(diagnostics.rejected_fps)}`);
    appendProviderLabel(summary, 'Unsupported media/lang', `${formatProviderCount(diagnostics.unsupported_media)}/${formatProviderCount(diagnostics.unsupported_languages)}`);
    appendProviderLabel(summary, 'Skipped cooldown', formatProviderCount(diagnostics.skipped_cooldown));
    appendProviderLabel(summary, 'Stage failures', `${formatProviderCount(diagnostics.initialize_failures)}/${formatProviderCount(diagnostics.search_failures)}/${formatProviderCount(diagnostics.download_failures)}`);
    appendProviderLabel(summary, 'Errors', formatProviderCount(providerDiagnosticErrorCount(statusData)));
    if (stageText) appendProviderLabel(summary, 'Stages', stageText);
    const languageMetric = document.createElement('span');
    languageMetric.className = 'provider-diagnostic-metric provider-diagnostic-long-value';
    languageMetric.dataset.providerLanguageMetric = providerToken;
    languageMetric.title = `Configured language support: ${providerLanguageLabel(providerToken)}; live coverage may vary`;
    const languageMetricLabel = document.createElement('strong');
    languageMetricLabel.textContent = 'Configured languages:';
    const languageMetricValue = document.createElement('span');
    languageMetricValue.className = 'provider-languages provider-diagnostic-language-value';
    languageMetricValue.dataset.providerLanguage = providerToken;
    languageMetricValue.dataset.providerLanguageValue = '1';
    renderProviderLanguageNode(languageMetricValue, providerToken);
    languageMetric.append(languageMetricLabel, document.createTextNode(' '), languageMetricValue);
    summary.appendChild(languageMetric);
    container.appendChild(summary);

    const windowStarted = settingsFeatureState?.providerStatus?.window_started_at;
    const windowLine = document.createElement('p');
    windowLine.className = 'provider-diagnostics-window text-tertiary small';
    windowLine.textContent = windowStarted
        ? `Measured window started: ${formatDate(windowStarted)}`
        : 'Measured window start: unavailable';
    container.appendChild(windowLine);

    const listedErrors = Array.isArray(statusData?.errors) && statusData.errors.length
        ? statusData.errors
        : (Array.isArray(diagnostics.errors) ? diagnostics.errors : []);
    const errors = listedErrors.length
        ? listedErrors
        : ((statusData?.last_error || diagnostics.last_error)
            ? [{
                error: statusData.last_error || diagnostics.last_error,
                kind: statusData.last_error_kind || diagnostics.last_error_kind || '',
                stage: statusData.last_error_stage || diagnostics.last_error_stage || ''
            }]
            : []);
    if (errors.length) {
        const heading = document.createElement('p');
        heading.className = 'provider-diagnostics-subheading';
        heading.textContent = 'Sanitized errors';
        container.appendChild(heading);
        const errorList = document.createElement('ul');
        errorList.className = 'provider-diagnostics-errors';
        errors.slice(-8).forEach((entry) => {
            const li = document.createElement('li');
            const kind = entry.kind ? `${entry.kind}${entry.stage ? ` / ${entry.stage}` : ''}: ` : '';
            li.textContent = `${kind}${entry.error || entry.message || entry}`;
            errorList.appendChild(li);
        });
        container.appendChild(errorList);
    }
    const legacy = providerLegacyStats();
    const legacyProvider = legacy?.providers?.[providerToken] || legacy?.[providerToken];
    if (legacyProvider && typeof legacyProvider === 'object') {
        const heading = document.createElement('p');
        heading.className = 'provider-diagnostics-subheading';
        heading.textContent = 'Legacy statistics';
        container.appendChild(heading);
        const legacyLine = document.createElement('p');
        legacyLine.className = 'text-tertiary small';
        const started = legacy.window_started_at || legacy.window_start || legacy.started_at;
        const dateText = started ? ` (${formatDate(started)})` : '';
        const avg = Number(legacyProvider.avg_seconds || legacyProvider.average_seconds || 0);
        legacyLine.textContent = `Old window${dateText}: ${formatProviderCount(legacyProvider.attempted)} searches · ${formatProviderCount(legacyProvider.successful)} successful · ${formatProviderCount(legacyProvider.failed)} failed · avg ${formatProviderDuration(avg)} · ${formatProviderCount(legacyProvider.downloaded_subtitles_total || legacyProvider.downloaded)} lifetime-era saved`;
        container.appendChild(legacyLine);
    }
}

function updateProviderCatalogNote() {
    const noteEl = document.getElementById('provider-catalog-note');
    if (!noteEl) return;
    const available = normalizeProviderList(providerCatalogState.available || []);
    const selected = settingsFeatureState?.selectedProviders?.() || [];
    const unavailableCount = selected.filter(provider => !available.includes(provider)).length;
    const selectionNote = unavailableCount
        ? `${selected.length} selected (${unavailableCount} unavailable in current runtime).`
        : `${selected.length} selected from ${available.length} available providers.`;
    const measuredStarted = settingsFeatureState?.providerStatus?.window_started_at;
    const measuredNote = measuredStarted ? `Measured since ${formatDate(measuredStarted)}.` : 'Measured window start unavailable.';
    const legacyNote = providerLegacyStats() ? 'Legacy statistics are retained in details.' : 'No legacy statistics.';
    noteEl.textContent = `${selectionNote} ${measuredNote} Lifetime saved counts remain separate. ${legacyNote}`;
}

function applyProviderRuntimeStatusToUI() {
    const rows = document.querySelectorAll('#provider-catalog-list [data-provider-runtime]');
    rows.forEach((row) => {
        if (!(row instanceof HTMLElement)) return;
        const providerToken = normalizeProviderToken(row.getAttribute('data-provider-runtime'));
        if (!providerToken) return;
        const providerItem = row.closest('.provider-item');
        const checkbox = providerItem
            ? Array.from(providerItem.querySelectorAll('.provider-item-checkbox'))
                .find((input) => normalizeProviderToken(input.dataset.provider) === providerToken)
            : null;
        const selected = checkbox instanceof HTMLInputElement ? !!checkbox.checked : false;
        const statusData = settingsFeatureState?.statusForProvider?.(providerToken, selected);
        if (!statusData) return;
        const effectiveStatus = providerToken === 'podnapisi' ? 'retired' : (selected ? statusData.status : 'disabled');
        const statusChip = row.querySelector('[data-provider-badge="status"]');
        const metrics = row.querySelector('[data-provider-diagnostics-summary]');
        const details = row.querySelector('[data-provider-diagnostics]');
        const statusLabel = selected && effectiveStatus === 'disabled'
            ? 'Save to enable' : providerStatusLabel(effectiveStatus, statusData.cooldown_remaining_seconds);
        if (statusChip instanceof HTMLElement) {
            statusChip.className = `provider-status-chip ${providerStatusClass(effectiveStatus)}`;
            statusChip.classList.toggle('studio-quiet', ['Idle', 'Disabled', 'Healthy'].includes(statusLabel));
            statusChip.textContent = statusLabel;
            statusChip.title = providerStatusTooltip(providerToken, statusData, statusLabel);
        }
        if (metrics instanceof HTMLElement) {
            const searches = providerMetricValue(statusData, 'attempted') || providerMetricValue(statusData, 'search_attempts');
            const successful = providerMetricValue(statusData, 'successful') || providerMetricValue(statusData, 'search_successes');
            const saved = Number(statusData?.downloaded_subtitles_total ?? 0);
            const errors = providerDiagnosticErrorCount(statusData);
            metrics.textContent = '';
            appendProviderLabel(metrics, 'Searches', `${formatProviderCount(successful)}/${formatProviderCount(searches)}`, 'Successful searches / provider attempts');
            appendProviderLabel(metrics, 'Saved', formatProviderCount(saved), 'Lifetime saved');
            appendProviderLabel(metrics, 'Errors', formatProviderCount(errors));
        }
        if (details?.parentElement?.open) renderProviderDiagnosticDetails(details, providerToken, statusData);
    });
    updateProviderCatalogNote();
}

function providerSupportLabel(providerToken) {
    const support = providerCatalogState.supports?.[providerToken];
    if (!support) return 'Support unknown';
    if (support.movie && support.episode) return 'Movies + episodes';
    if (support.movie) return 'Movies only';
    if (support.episode) return 'Episodes only';
    return 'Support unknown';
}

function providerCredentialInputType(fieldName) {
    const token = normalizeProviderToken(fieldName);
    if (token === 'password' || token === 'apikey' || token === 'api_key' || token === 'token') {
        return 'password';
    }
    return 'text';
}

function getSelectedProvidersFromUI() {
    const inputs = Array.from(document.querySelectorAll('.provider-item-checkbox'));
    if (!inputs.length) {
        return settingsFeatureState?.selectedProviders?.() || [];
    }
    return settingsFeatureState?.normalizeProviderList?.(
        inputs
            .filter(input => !!input.checked)
            .map(input => input.getAttribute('data-provider') || '')
    ) || [];
}

function getProviderCredentialsFromUI() {
    const normalized = {};
    document.querySelectorAll('#provider-catalog-list input[data-provider-credential="1"]').forEach((input) => {
        const providerToken = normalizeProviderToken(input.getAttribute('data-provider'));
        const fieldToken = normalizeProviderToken(input.getAttribute('data-field'));
        const value = String(input.value || '').trim();
        if (!providerToken || !fieldToken || !value) {
            return;
        }
        if (!normalized[providerToken]) {
            normalized[providerToken] = {};
        }
        normalized[providerToken][fieldToken] = value;
    });
    return normalized;
}

function renderProviderSettings() {
    const catalogEl = document.getElementById('provider-catalog-list');
    const noteEl = document.getElementById('provider-catalog-note');
    if (!catalogEl || !noteEl) return;

    captureProviderDisclosureState();
    const available = normalizeProviderList(providerCatalogState.available || []);
    const availableSet = new Set(available);
    const selected = settingsFeatureState?.selectedProviders?.() || [];
    const selectedSet = new Set(selected);
    const requiresCredentials = providerCatalogState.requires_credentials || {};
    const providerCredentials = settingsFeatureState?.providerCredentials?.() || {};

    // Saving unrelated settings must preserve fast-first provider priority.
    const providersToRender = [...selected, ...available.filter(token => !selectedSet.has(token))];

    if (!providersToRender.length) {
        catalogEl.replaceChildren();
        if (studioSettings) studioSettings.groupProviders(catalogEl);
        const empty = document.createElement('p');
        empty.className = 'text-tertiary small';
        empty.textContent = 'No providers detected in this runtime.';
        catalogEl.appendChild(empty);
        noteEl.textContent = 'Providers: none detected';
        return;
    }

    catalogEl.replaceChildren();
    providersToRender.forEach((providerToken) => {
        const supportsLabel = providerSupportLabel(providerToken);
        const requires = Array.isArray(requiresCredentials[providerToken]) ? requiresCredentials[providerToken] : [];
        const retired = providerToken === 'podnapisi';
        const unavailable = retired || !availableSet.has(providerToken);
        const checked = selectedSet.has(providerToken);
        const providerHint = unavailable
            ? `${providerToken} (${supportsLabel}) - unavailable in current runtime`
            : `${providerToken} (${supportsLabel})`;
        const safeProvider = providerToken.replace(/[^a-z0-9_-]/g, '-');
        const checkboxId = 'provider-enabled-' + safeProvider;
        const providerItem = document.createElement('div');
        providerItem.className = 'provider-item';
        providerItem.dataset.provider = providerToken;
        if (unavailable) providerItem.classList.add('provider-item-unavailable');
        if (checked) providerItem.classList.add('provider-item-enabled');
        const top = document.createElement('details');
        top.className = 'studio-provider';
        top.dataset.providerRuntime = providerToken;

        const header = document.createElement('summary');
        header.className = 'provider-item-header';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.id = checkboxId;
        checkbox.className = 'provider-item-checkbox';
        checkbox.dataset.provider = providerToken;
        checkbox.title = providerHint;
        checkbox.checked = checked;
        const providerLabel = document.createElement('label');
        providerLabel.htmlFor = checkboxId;
        providerLabel.className = 'provider-name-label';
        providerLabel.title = providerHint;
        providerLabel.textContent = providerToken === 'slopodnapisi' ? 'Slo-Podnapisi (slopodnapisi)' : providerToken;
        header.append(checkbox, providerLabel);

        const supportCol = document.createElement('div');
        supportCol.className = 'provider-support-col';
        const supportEl = document.createElement('span');
        supportEl.className = 'provider-support';
        supportEl.title = providerHint;
        supportEl.textContent = supportsLabel;
        supportCol.appendChild(supportEl);
        const languageEl = document.createElement('span');
        languageEl.className = 'provider-languages';
        languageEl.dataset.providerLanguage = providerToken;
        languageEl.title = 'Configured language support; live coverage may vary';
        renderProviderLanguageNode(languageEl, providerToken);
        supportCol.appendChild(languageEl);
        const account = document.createElement('span');
        account.className = 'text-secondary small';
        const requirement = providerCatalogState.credential_requirements?.[providerToken];
        if (requirement === 'required') {
            const configured = currentSettings.provider_credentials_configured?.[providerToken];
            const saved = requires.every(field => configured?.[field]) && !currentSettings.clear_provider_credentials?.includes(providerToken);
            const fields = requires.includes('api_key') ? 'API key' : 'Username and password';
            account.textContent = fields + (saved ? ' required · Saved' : ' required · Add credentials');
        } else if (requirement === 'optional') {
            account.textContent = 'Optional username and password' + (requires.includes('apikey') ? ' · Optional API key' : '');
        } else {
            account.textContent = requirement === 'none' ? 'No account needed' : 'Account requirements unknown';
        }
        supportCol.appendChild(account);
        const replacement = { opensubtitles: 'opensubtitlescom', opensubtitlesvip: 'opensubtitlescomvip',
            podnapisi: 'slopodnapisi' }[providerToken];
        if (replacement) {
            const note = document.createElement('span');
            note.className = 'text-tertiary small';
            note.textContent = retired
                ? 'Podnapisi.net is retired and skipped. Slo-Podnapisi is a separate site for Slovenian, Croatian and English.'
                : 'Legacy .org API. Check .com credentials separately.';
            supportCol.appendChild(note);
            if (selectedSet.has(providerToken) && availableSet.has(replacement)) {
                const migrate = document.createElement('button');
                migrate.type = 'button';
                migrate.className = 'btn btn-secondary btn-sm';
                migrate.textContent = retired ? 'Switch to Slo-Podnapisi' : 'Switch to ' + replacement;
                migrate.addEventListener('click', () => {
                    const replace = list => normalizeProviderList(list.map(name => name === providerToken ? replacement : name));
                    settingsFeatureState.setProviderCredentials(getProviderCredentialsFromUI());
                    settingsFeatureState.setSelectedProviders(replace(getSelectedProvidersFromUI()));
                    for (const code of ['sl', 'en']) {
                        const priority = document.getElementById(code + '-priority');
                        if (priority) priority.value = replace(normalizeProviderList(priority.value.split(/[\s,]+/))).join(', ');
                    }
                    renderProviderSettings();
                    recomputeSettingsDirtyState();
                    showStatus(retired ? 'Save settings to enable Slo-Podnapisi. No account is needed.'
                        : 'Review credentials and save settings to apply the provider change.', 'info');
                });
                supportCol.appendChild(migrate);
            }
        }
        if (unavailable && !retired) {
            const unavailableEl = document.createElement('span');
            unavailableEl.className = 'provider-unavailable';
            unavailableEl.textContent = 'Unavailable';
            supportCol.appendChild(unavailableEl);
        }

        const statusChip = document.createElement('span');
        statusChip.className = 'provider-status-chip provider-status-idle';
        statusChip.dataset.providerBadge = 'status';
        statusChip.textContent = 'Idle';

        const runtimeRow = document.createElement('div');
        runtimeRow.className = 'provider-card-runtime-row';
        const runtime = document.createElement('div');
        runtime.className = 'provider-card-summary';
        runtime.dataset.providerDiagnosticsSummary = '1';
        [['Searches', '0/0'], ['Saved', '0'], ['Errors', '0']]
            .forEach(([label, value]) => appendProviderLabel(runtime, label, value));
        top.append(header, supportCol);

        const diagnosticsDetails = document.createElement('details');
        diagnosticsDetails.className = 'provider-diagnostics-details';
        const diagnosticsSummary = document.createElement('summary');
        diagnosticsSummary.textContent = 'Details';
        const diagnosticsContent = document.createElement('div');
        diagnosticsContent.className = 'provider-diagnostics-content';
        diagnosticsContent.dataset.providerDiagnostics = '1';
        diagnosticsDetails.append(diagnosticsSummary, diagnosticsContent);
        diagnosticsDetails.addEventListener('toggle', () => {
            if (diagnosticsDetails.open) {
                renderProviderDiagnosticDetails(diagnosticsContent, providerToken, settingsFeatureState.statusForProvider(providerToken, checked));
            }
        });
        runtimeRow.append(runtime, diagnosticsDetails);

        if (!unavailable) {
            const testButton = document.createElement('button');
            testButton.type = 'button';
            testButton.className = 'btn btn-secondary btn-sm provider-test-button';
            testButton.dataset.action = 'open-provider-test';
            testButton.dataset.provider = providerToken;
            testButton.textContent = 'Test search';
            testButton.title = `Search existing media with ${providerToken}; no subtitles will be downloaded`;
            supportCol.appendChild(testButton);
        }

        if (requires.length) {
            const details = document.createElement('details');
            details.className = 'provider-credentials-details';
            if (checked) details.classList.add('provider-credentials-enabled');
            const summary = document.createElement('summary');
            summary.textContent = 'Credentials';
            const credentials = document.createElement('div');
            credentials.className = 'provider-item-credentials';
            requires.forEach((fieldName) => {
                const safeField = fieldName.replace(/[^a-z0-9_-]/g, '-');
                const inputId = `provider-cred-${safeProvider}-${safeField}`;
                const inputType = providerCredentialInputType(fieldName);
                const fieldTooltip = `${providerToken}: ${fieldName}`;
                const makeInput = () => {
                    const input = document.createElement('input');
                    input.type = inputType;
                    input.id = inputId;
                    input.className = 'provider-credential-input';
                    if (inputType === 'password') input.classList.add('provider-credential-input-secret');
                    input.dataset.providerCredential = '1';
                    input.dataset.provider = providerToken;
                    input.dataset.field = fieldName;
                    const configured = currentSettings.provider_credentials_configured?.[providerToken]?.[fieldName];
                    const clearing = currentSettings.clear_provider_credentials?.includes(providerToken);
                    const hint = configured ? (clearing ? 'clear on save' : 'saved') : '';
                    input.placeholder = hint ? `${fieldName} (${hint})` : fieldName;
                    input.title = hint ? `${fieldTooltip} (${hint})` : fieldTooltip;
                    input.autocomplete = 'off';
                    input.value = String((providerCredentials[providerToken] || {})[fieldName] || '');
                    return input;
                };
                if (inputType === 'password') {
                    const wrap = document.createElement('div');
                    wrap.className = 'provider-credential-input-wrap';
                    const input = makeInput();
                    const toggle = document.createElement('button');
                    toggle.type = 'button';
                    toggle.className = 'provider-password-toggle';
                    toggle.dataset.providerPasswordToggle = '1';
                    toggle.dataset.inputId = inputId;
                    toggle.ariaLabel = 'Show password';
                    toggle.title = 'Show password';
                    toggle.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8S1 12 1 12z"></path><circle cx="12" cy="12" r="3"></circle></svg>';
                    wrap.append(input, toggle);
                    credentials.appendChild(wrap);
                } else {
                    credentials.appendChild(makeInput());
                }
            });
            const clear = document.createElement('button');
            clear.type = 'button';
            clear.id = 'provider-clear-' + safeProvider;
            clear.className = 'btn btn-secondary btn-sm provider-credential-clear';
            clear.dataset.providerCredentialClear = '1';
            clear.dataset.provider = providerToken;
            clear.title = `Clear credentials for ${providerToken}`;
            clear.textContent = 'Clear';
            const collapse = document.createElement('button');
            collapse.type = 'button';
            collapse.className = 'btn btn-secondary btn-sm provider-credential-collapse';
            collapse.dataset.providerCredentialCollapse = '1';
            collapse.ariaLabel = 'Close credentials';
            collapse.title = 'Close credentials';
            collapse.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="18 15 12 9 6 15"></polyline></svg>';
            credentials.append(clear, collapse);
            details.append(summary, credentials);
            top.appendChild(details);
        }
        top.appendChild(runtimeRow);
        if (studioSettings) studioSettings.providerRow(header, supportEl, account, statusChip, providerToken, requirement);
        providerItem.appendChild(top);
        catalogEl.appendChild(providerItem);
        restoreProviderDisclosureState(providerItem, providerToken);
    });

    if (studioSettings) studioSettings.groupProviders(catalogEl);
    applyProviderRuntimeStatusToUI();
    applySettingsTooltips();
}

let statisticsRequest = 0;

function initProviderStatistics() {
    const panel = document.getElementById('provider-statistics');
    panel.addEventListener('toggle', () => { if (panel.open) loadProviderStatistics(); });
    panel.addEventListener('change', event => {
        if (event.target.matches('select')) loadProviderStatistics();
    });
    document.getElementById('statistics-refresh').addEventListener('click', loadProviderStatistics);
}

async function loadProviderStatistics() {
    // Search opens the settings disclosure, but leaves its statistics table hidden.
    if (!providersVisible() || document.getElementById('provider-statistics').hasAttribute('data-search-part')) return;
    const request = ++statisticsRequest;
    const language = document.getElementById('statistics-language');
    const status = document.getElementById('statistics-status');
    const table = document.getElementById('statistics-results');
    const params = new URLSearchParams({
        period: document.getElementById('statistics-period').value,
        language: language.value,
        media: document.getElementById('statistics-media').value
    });
    status.textContent = 'Loading statistics…';
    table.replaceChildren();
    try {
        const data = await requestJson(API_BASE + '/providers/statistics?' + params, { cache: 'no-store' });
        if (request !== statisticsRequest) return;
        const selected = language.value;
        const codes = new Set([...data.languages, ...(currentSettings.languages || []), selected]);
        codes.delete('*');
        language.replaceChildren(new Option('All languages', '*'),
            ...[...codes].sort().map(code => new Option(code.toUpperCase(), code)));
        language.value = selected;
        const warnings = {
            match_drop: 'Fewer matches over the last three complete days',
            authentication: 'Repeated login errors', rate_limit: 'Repeated rate limits',
            dns: 'Repeated DNS failures', timeout: 'Repeated timeouts',
            network: 'Repeated connection failures', provider_error: 'Repeated provider errors',
            other: 'Repeated failures'
        };
        const reasons = counts => Object.entries(counts).map(([key, n]) =>
            key.replaceAll('_', ' ') + ' (' + n + ')').join(', ') || '—';
        const total = counts => Object.values(counts).reduce((sum, n) => sum + n, 0);
        for (const row of data.items) {
            const tr = table.insertRow();
            const warn = warnings[row.warning];
            const values = [row.provider, row.attempts, row.empty, row.matched, row.eligible,
                total(row.rejections), row.fetched + ' / ' + row.fetches, row.saved, row.bad_sync,
                row.mean_ms == null ? '—' : row.mean_ms + ' ms', total(row.failures)];
            for (const value of values) tr.insertCell().textContent = value;
            const details = document.createElement('details');
            const summary = document.createElement('summary');
            summary.textContent = warn || 'Details';
            if (warn) summary.className = 'statistics-warning';
            details.append(summary);
            for (const line of ['Rejections — ' + reasons(row.rejections), 'Failures — ' + reasons(row.failures),
                'Cooldown skips ' + row.cooldown + ', unsupported ' + row.unsupported,
                'Probes ' + row.probe + ', browses ' + row.browse + ', previews ' + row.preview]) {
                const text = document.createElement('p');
                text.textContent = line;
                details.append(text);
            }
            tr.insertCell().append(details);
        }
        status.textContent = data.items.length
            ? 'A search for multiple languages counts once in All languages. Fetches show valid content / attempts. Open Details for failures and skips.'
            : 'No activity for these filters. Statistics begin when recording is enabled.';
    } catch (error) {
        if (request === statisticsRequest) status.textContent = error.message || 'Statistics unavailable.';
    }
}

function initProviderSettingsBehavior() {
    const settingsTab = document.getElementById('settings-tab');
    if (!settingsTab) return;
    settingsTab.addEventListener('change', (event) => {
        const target = event.target;
        if (!(target instanceof HTMLElement)) return;
        if (target.id === 'languages') updateProviderLanguageLabels();
        if (target.classList.contains('provider-item-checkbox')) {
            settingsFeatureState?.setSelectedProviders?.(getSelectedProvidersFromUI());
            renderProviderSettings();
            recomputeSettingsDirtyState();
        }
    });
    settingsTab.addEventListener('input', (event) => {
        const target = event.target;
        if (!(target instanceof HTMLElement)) return;
        if (target.id === 'languages') updateProviderLanguageLabels();
        if (target.matches('#provider-catalog-list input[data-provider-credential="1"]')) {
            settingsFeatureState?.setProviderCredentials?.(getProviderCredentialsFromUI());
            recomputeSettingsDirtyState();
        }
    });
    settingsTab.addEventListener('click', (event) => {
        const target = event.target;
        if (!(target instanceof Element)) return;
        const toggleBtn = target.closest('#provider-catalog-list button[data-provider-password-toggle="1"]');
        if (toggleBtn instanceof HTMLButtonElement) {
            const inputId = String(toggleBtn.getAttribute('data-input-id') || '');
            const inputEl = document.getElementById(inputId);
            if (inputEl instanceof HTMLInputElement) {
                const show = inputEl.type === 'password';
                inputEl.type = show ? 'text' : 'password';
                inputEl.classList.toggle('provider-credential-input-secret', !show);
                toggleBtn.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
                toggleBtn.setAttribute('title', show ? 'Hide password' : 'Show password');
            }
            return;
        }
        const collapseBtn = target.closest('#provider-catalog-list button[data-provider-credential-collapse="1"]');
        if (collapseBtn instanceof HTMLButtonElement) {
            const details = collapseBtn.closest('.provider-credentials-details');
            if (details instanceof HTMLDetailsElement) {
                details.open = false;
            }
            return;
        }
        const clearBtn = target.closest('#provider-catalog-list button[data-provider-credential-clear="1"]');
        if (!(clearBtn instanceof HTMLButtonElement)) return;
        const providerToken = normalizeProviderToken(clearBtn.getAttribute('data-provider'));
        if (!providerToken) return;
        document.querySelectorAll('#provider-catalog-list input[data-provider-credential="1"]').forEach((inputEl) => {
            if (!(inputEl instanceof HTMLInputElement)) return;
            if (normalizeProviderToken(inputEl.getAttribute('data-provider')) !== providerToken) return;
            inputEl.value = '';
        });
        settingsFeatureState?.setProviderCredentials?.(getProviderCredentialsFromUI());
        if (currentSettings.provider_credentials_configured?.[providerToken]) {
            const clear = new Set(currentSettings.clear_provider_credentials || []);
            clear.add(providerToken);
            currentSettings.clear_provider_credentials = [...clear];
            renderProviderSettings();
        }
        recomputeSettingsDirtyState();
    });
}

function providerTestLanguageChoices() {
    const choices = [];
    const append = (value) => {
        const token = String(value || '').trim();
        if (!token || choices.some(item => item.toLowerCase() === token.toLowerCase())) return;
        choices.push(token);
    };
    normalizeProviderLanguageList(currentSettings.languages || []).forEach(append);
    (providerSupportMetadata(providerTestModalState.provider) || []).forEach(append);
    ['en', 'sl'].forEach(append);
    (Array.isArray(availableLanguages) ? availableLanguages : []).forEach((entry) => {
        append(entry && typeof entry === 'object' ? entry.code : entry);
    });
    return choices;
}

function providerTestLanguages() {
    const saved = normalizeProviderLanguageList(currentSettings.languages || []);
    return saved.length ? saved : ['en', 'sl'];
}

function providerTestModalElements() {
    return {
        modal: document.getElementById('provider-test-modal'),
        provider: document.getElementById('provider-test-provider'),
        mediaQuery: document.getElementById('provider-test-media-query'),
        media: document.getElementById('provider-test-media'),
        more: document.getElementById('provider-test-more'),
        languages: document.getElementById('provider-test-language-options'),
        languageQuery: document.getElementById('provider-test-language-query'),
        languageStatus: document.getElementById('provider-test-language-status'),
        submit: document.getElementById('provider-test-submit'),
        status: document.getElementById('provider-test-status'),
        result: document.getElementById('provider-test-result')
    };
}

function renderProviderTestMediaOptions() {
    const elements = providerTestModalElements();
    if (!elements.media) return;
    const options = providerTestModalState.media || [];
    elements.more.classList.toggle('hidden', options.length >= providerTestModalState.total);
    elements.more.disabled = providerTestModalState.loading || providerTestModalState.running;
    elements.mediaQuery.disabled = providerTestModalState.running;
    elements.media.replaceChildren();
    if (!options.length) {
        const empty = document.createElement('option');
        empty.value = '';
        empty.textContent = providerTestModalState.media
            ? (providerTestModalState.query ? 'No matching library media' : 'Library is empty. Scan a media folder first.')
            : providerTestModalState.error || 'Loading media\u2026';
        elements.media.appendChild(empty);
        elements.media.disabled = true;
        providerTestModalState.path = '';
        return;
    }
    elements.media.disabled = providerTestModalState.running;
    options.forEach((item) => {
        const option = document.createElement('option');
        option.value = item.path;
        option.textContent = item.label === item.path ? item.path : `${item.label} — ${item.path}`;
        elements.media.appendChild(option);
    });
    const selected = options.some(item => item.path === providerTestModalState.path)
        ? providerTestModalState.path
        : options[0].path;
    elements.media.value = selected;
    providerTestModalState.path = selected;
}

function filterProviderTestLanguages() {
    const { languages, languageQuery, languageStatus } = providerTestModalElements();
    const query = languageQuery.value.trim().toLowerCase();
    let matches = 0;
    for (const label of languages.children) {
        label.hidden = !label.textContent.toLowerCase().includes(query);
        if (!label.hidden) matches++;
    }
    const count = providerTestModalState.languages.length;
    languageStatus.textContent = matches ? `${count} selected` : `No matches · ${count} selected`;
}

function renderProviderTestLanguages() {
    const elements = providerTestModalElements();
    if (!elements.languages) return;
    const selected = new Set(normalizeProviderLanguageList(providerTestModalState.languages).map(value => value.toLowerCase()));
    elements.languages.replaceChildren();
    const languageChoices = providerTestLanguageChoices();
    const names = new Map((availableLanguages || []).map(lang => [normalizeLanguageToken(lang.code), lang.name]));
    providerTestModalState.languages = languageChoices.filter((language) => {
        const token = String(language || '').trim();
        return token && selected.has(token.toLowerCase());
    });
    languageChoices.forEach((language) => {
        const token = String(language || '').trim();
        if (!token) return;
        const label = document.createElement('label');
        label.className = 'provider-test-language-option';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = token;
        checkbox.checked = selected.has(token.toLowerCase());
        checkbox.dataset.action = 'provider-test-language-change';
        checkbox.disabled = providerTestModalState.running;
        const name = names.get(token.toLowerCase());
        label.append(checkbox, document.createTextNode(name ? ` ${name} (${token})` : ` ${token}`));
        elements.languages.appendChild(label);
    });
    filterProviderTestLanguages();
}

function providerTestStatusText() {
    if (providerTestModalState.stopping) return 'Stopping provider test… waiting for the provider operation to finish.';
    if (providerTestModalState.running) return 'Testing…';
    if (providerTestModalState.error) return providerTestModalState.error;
    if (providerTestModalState.loading) return 'Loading media…';
    if (providerTestModalState.media?.length) return `Showing ${providerTestModalState.media.length} of ${providerTestModalState.total} titles. Select one to test.`;
    return 'Select an existing library item and requested languages.';
}

function appendProviderTestValue(parent, label, value) {
    const row = document.createElement('div');
    row.className = 'provider-test-result-row';
    const key = document.createElement('strong');
    key.textContent = `${label}:`;
    row.append(key, document.createTextNode(` ${value}`));
    parent.appendChild(row);
}

function renderProviderTestResult() {
    const elements = providerTestModalElements();
    if (!elements.result) return;
    elements.result.replaceChildren();
    const response = providerTestModalState.result;
    if (!response) return;
    const heading = document.createElement('p');
    heading.className = response.success ? 'provider-test-result-success' : 'provider-test-result-error';
    heading.textContent = ({
        unsupported: response.diagnostics?.unsupported_media
            ? 'Unsupported media type. Choose another title or provider.'
            : 'Unsupported language. Choose a language this provider supports.',
        cooldown: 'Provider cooling down. Wait before retrying.',
        no_matches: 'Search succeeded with no matches. Try another title or provider.',
        error: 'Search failed. Check the reason below before retrying.',
        rejected: 'Matches found, but none met the download rules.',
        matches: 'Eligible matches found.',
        cancelled: 'Search stopped.'
    })[response.outcome] || (response.success ? 'Search completed' : 'Search failed');
    elements.result.appendChild(heading);
    const grid = document.createElement('div');
    grid.className = 'provider-test-result-grid';
    appendProviderTestValue(grid, 'Provider', response.provider || providerTestModalState.provider);
    appendProviderTestValue(grid, 'Requested languages', normalizeProviderLanguageList(response.requested_languages || providerTestModalState.languages).join(', ') || 'none');
    appendProviderTestValue(grid, 'Supported', normalizeProviderLanguageList(response.supported_languages || []).join(', ') || 'none');
    appendProviderTestValue(grid, 'Unsupported', normalizeProviderLanguageList(response.unsupported_languages || []).join(', ') || 'none');
    appendProviderTestValue(grid, 'Candidates', formatProviderCount(response.candidate_count));
    appendProviderTestValue(grid, 'Eligible before download', Object.entries(response.eligible_by_language || {})
        .map(([language, count]) => language + ' ' + count).join(', ') || '—');
    appendProviderTestValue(grid, 'Rejected', Object.entries(response.diagnostics?.rejection_reasons || {})
        .map(([reason, count]) => reason.replaceAll('_', ' ') + ' ' + count).join(', ') || '—');
    appendProviderTestValue(grid, 'Candidates by language', Object.entries(response.candidates_by_language || {})
        .map(([language, count]) => `${language} ${formatProviderCount(count)}`).join(' · ') || 'none');
    appendProviderTestValue(grid, 'Elapsed', formatProviderDuration(response.elapsed_seconds));
    appendProviderTestValue(grid, 'Cooldown', response.cooldown_remaining_seconds ? `${formatProviderCount(response.cooldown_remaining_seconds)}s` : 'none');
    if (response.error) appendProviderTestValue(grid, 'Reason', response.error);
    elements.result.appendChild(grid);

    if (response.diagnostics && typeof response.diagnostics === 'object') {
        const details = document.createElement('details');
        details.className = 'provider-test-diagnostics';
        const summary = document.createElement('summary');
        summary.textContent = 'Diagnostic stages';
        const content = document.createElement('div');
        content.className = 'provider-diagnostics-grid';
        appendProviderLabel(content, 'Search attempts', formatProviderCount(response.diagnostics.search_attempts));
        appendProviderLabel(content, 'Successful searches', formatProviderCount(response.diagnostics.search_successes));
        appendProviderLabel(content, 'No matches', formatProviderCount(response.diagnostics.search_no_matches));
         appendProviderLabel(content, 'Candidates', formatProviderCount(response.diagnostics.candidate_count));
         appendProviderLabel(content, 'Download attempts', formatProviderCount(response.diagnostics.download_attempts));
         appendProviderLabel(content, 'Content downloads', formatProviderCount(response.diagnostics.content_downloads));
         appendProviderLabel(content, 'Rejected score/FPS', `${formatProviderCount(response.diagnostics.rejected_score)}/${formatProviderCount(response.diagnostics.rejected_fps)}`);
         appendProviderLabel(content, 'Stage time', `init ${formatProviderDuration(response.diagnostics.initialize_seconds)} · search ${formatProviderDuration(response.diagnostics.search_seconds)} · download ${formatProviderDuration(response.diagnostics.download_seconds)}`);
         appendProviderLabel(content, 'Stage failures', `${formatProviderCount(response.diagnostics.initialize_failures)}/${formatProviderCount(response.diagnostics.search_failures)}/${formatProviderCount(response.diagnostics.download_failures)}`);
         const diagnosticsErrors = Number(response.diagnostics.initialize_failures || 0)
             + Number(response.diagnostics.search_failures || 0)
             + Number(response.diagnostics.download_failures || 0)
             + Number(response.diagnostics.invalid_content || 0);
         const responseErrors = Number(response.failed || 0) + Number(response.diagnostics.failed || 0);
         appendProviderLabel(content, 'Errors', formatProviderCount(
             diagnosticsErrors || responseErrors || response.diagnostics.last_error ? Math.max(diagnosticsErrors, responseErrors, 1) : 0
         ));
         if (response.diagnostics.last_error) {
             const errorKind = response.diagnostics.last_error_kind || 'provider_error';
             const errorStage = response.diagnostics.last_error_stage ? ` / ${response.diagnostics.last_error_stage}` : '';
             appendProviderLabel(content, 'Last error', `${errorKind}${errorStage}: ${response.diagnostics.last_error}`);
         }
        details.append(summary, content);
        elements.result.appendChild(details);
    }
}

function renderProviderTestModal() {
    const elements = providerTestModalElements();
    if (!elements.modal) return;
    if (elements.provider) elements.provider.textContent = providerTestModalState.provider || 'Provider';
    if (elements.mediaQuery && elements.mediaQuery.value !== providerTestModalState.query) {
        elements.mediaQuery.value = providerTestModalState.query;
    }
    renderProviderTestMediaOptions();
    renderProviderTestLanguages();
    if (elements.submit) elements.submit.disabled = providerTestModalState.running || providerTestModalState.loading || !!providerTestRunCoordinator.current() || !providerTestModalState.path;
    if (elements.status) {
        elements.status.textContent = providerTestStatusText();
        elements.status.classList.toggle('text-error', !!providerTestModalState.error);
    }
    renderProviderTestResult();
}

function openProviderTestModal(provider) {
    const providerToken = normalizeProviderToken(provider);
    if (!providerToken || !normalizeProviderList(providerCatalogState.available || []).includes(providerToken)) return;
    providerTestModalElements().languageQuery.value = '';
    const activeRun = providerTestRunCoordinator.current();
    if (activeRun) {
        providerTestModalState.provider = activeRun.provider;
        providerTestModalState.running = true;
        providerTestModalState.stopping = !!activeRun.stopping;
        providerTestModalState.controller = activeRun.controller;
        renderProviderTestModal();
        openModalOverlay(document.getElementById('provider-test-modal'));
        return;
    }
    providerTestModalState = {
        provider: providerToken,
        path: '',
        query: '',
        total: 0,
        languages: providerTestLanguages(),
        result: null,
        error: '',
        running: false,
        stopping: false,
        controller: null
    };
    openModalOverlay(document.getElementById('provider-test-modal'));
    loadProviderTestMedia();
    const state = providerTestModalState;
    ensureLanguageCatalog()
        .then(() => {
            if (state === providerTestModalState && !state.running) {
                renderProviderTestModal();
            }
        })
        .catch(() => {});
}

function closeProviderTestModal() {
    clearTimeout(providerMediaTimer);
    providerMediaRequest++;
    const activeRun = providerTestRunCoordinator.current();
    if (activeRun && !activeRun.stopping) {
        providerTestRunCoordinator.requestStop(activeRun);
        providerTestModalState.stopping = true;
        providerTestModalState.running = true;
        void requestJson(`${API_BASE}/download/stop`, { method: 'POST' })
            .then((payload) => {
                if (providerTestRunCoordinator.current() !== activeRun) return;
                activeRun.stopAcknowledged = !!payload?.running;
                renderProviderTestModal();
            })
            .catch((error) => {
                if (providerTestRunCoordinator.current() !== activeRun) return;
                activeRun.stopError = error?.message || 'Unable to request provider test stop';
                providerTestModalState.error = activeRun.stopError;
                renderProviderTestModal();
            });
    }
    closeModalOverlay(document.getElementById('provider-test-modal'));
}

async function loadProviderTestMedia(append = false) {
    const state = providerTestModalState;
    const sequence = ++providerMediaRequest;
    const offset = append ? state.media.length : 0;
    state.loading = true;
    state.error = '';
    renderProviderTestModal();
    try {
        const page = await requestMedia('paths', { purpose: 'provider', query: state.query, offset, limit: 20 });
        if (sequence !== providerMediaRequest || state !== providerTestModalState) return;
        state.media = append ? state.media.concat(page.items) : page.items;
        state.total = page.total;
    } catch (error) {
        if (sequence !== providerMediaRequest || state !== providerTestModalState) return;
        state.error = error?.message || 'Failed to load provider test media';
    }
    state.loading = false;
    renderProviderTestModal();
}

function onProviderTestQueryInput(value) {
    clearTimeout(providerMediaTimer);
    providerMediaRequest++;
    Object.assign(providerTestModalState, { query: value, media: null, total: 0, path: '', loading: true, error: '', result: null });
    renderProviderTestModal();
    providerMediaTimer = setTimeout(() => loadProviderTestMedia(), MEDIA_SEARCH_DEBOUNCE_MS);
}

function onProviderTestMediaChange(value) {
    providerTestModalState.path = String(value || '').trim();
    providerTestModalState.result = null;
    renderProviderTestModal();
}

function onProviderTestLanguageChange() {
    const elements = providerTestModalElements();
    providerTestModalState.result = null;
    providerTestModalState.error = '';
    providerTestModalState.languages = Array.from(elements.languages?.querySelectorAll('input[type="checkbox"]') || [])
        .filter(input => input.checked)
        .map(input => String(input.value || '').trim())
        .filter(Boolean);
    filterProviderTestLanguages();
    elements.status.textContent = providerTestStatusText();
    elements.status.classList.remove('text-error');
    renderProviderTestResult();
}

async function submitProviderTest() {
    if (providerTestModalState.running || providerTestModalState.loading || providerTestRunCoordinator.current()) return;
    const provider = normalizeProviderToken(providerTestModalState.provider);
    const path = String(providerTestModalState.path || '').trim();
    const languages = normalizeProviderLanguageList(providerTestModalState.languages);
    if (!provider || !path || !languages.length) {
        providerTestModalState.error = !path ? 'Select an existing library item.' : 'Select at least one language.';
        renderProviderTestModal();
        return;
    }
    providerTestModalState.running = true;
    providerTestModalState.stopping = false;
    providerTestModalState.error = '';
    providerTestModalState.result = null;
    const requestSequence = ++providerTestRequestSequence;
    const controller = new AbortController();
    const activeRun = providerTestRunCoordinator.begin({
        requestSequence,
        controller,
        provider,
        path,
        languages: [...languages],
        stopRequested: false,
        stopAcknowledged: false,
        stopError: ''
    });
    if (!activeRun) return;
    providerTestModalState.controller = controller;
    renderProviderTestModal();
    try {
        const result = await requestJson(`${API_BASE}/providers/test`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path, provider, languages }),
            signal: controller.signal
        });
        if (providerTestRunCoordinator.current() !== activeRun || requestSequence !== providerTestRequestSequence) return;
        providerTestModalState.result = result && typeof result === 'object'
            ? result
            : { success: false, outcome: 'error', error: 'Backend returned an invalid provider test result.' };
        await loadProviderStatus({ afterMutation: true }).catch(() => {});
    } catch (error) {
        if (providerTestRunCoordinator.current() !== activeRun || requestSequence !== providerTestRequestSequence) return;
        if (error?.name === 'AbortError' || controller.signal.aborted) {
            providerTestModalState.result = { success: false, outcome: 'cancelled', error: 'Provider test cancelled.' };
        } else {
            providerTestModalState.error = error?.message || 'Provider test failed';
            providerTestModalState.result = { success: false, outcome: 'error', error: providerTestModalState.error };
        }
    } finally {
        if (providerTestRunCoordinator.current() !== activeRun || requestSequence !== providerTestRequestSequence) return;
        providerTestRunCoordinator.release(activeRun);
        providerTestModalState.running = false;
        providerTestModalState.stopping = false;
        providerTestModalState.controller = null;
        renderProviderTestModal();
    }
}

async function loadProviderCatalog() {
    try {
        await settingsFeatureState?.loadProviderCatalog?.(
            () => requestJson(`${API_BASE}/providers/catalog`, { cache: 'no-store' })
        );
        providerCatalogReady = true;
    } catch (error) {
        console.error('Failed to load provider catalog:', error);
        showStatus(error?.message || 'Failed to load provider catalog', 'error');
        if (!providerCatalogState?.available?.length && !providerCatalogState?.enabled?.length) {
            const fallbackCatalog = settingsFeatureState?.fallbackProviderCatalog?.(
                normalizeProviderList(currentSettings.providers || [])
            );
            settingsFeatureState?.setProviderCatalog?.(fallbackCatalog);
        }
    }
    if (providersVisible()) renderProviderSettings();
    updateStudioSettings();
}

function loadProviderStatus(options = {}) {
    if (!providersVisible()) return Promise.resolve();
    return runCoalescedRefresh(providerStatusRequests, 'providers', options, fetchProviderStatus);
}

async function fetchProviderStatus() {
    if (!providersVisible()) return;
    try {
        await settingsFeatureState?.loadProviderStatus?.(
            () => requestJson(`${API_BASE}/providers/status`, { cache: 'no-store' })
        );
    } catch (error) {
        console.error('Failed to load provider status:', error);
        showStatus(error?.message || 'Failed to load provider status', 'error');
        // Preserve the last successful provider diagnostics during a transient refresh failure.
    }
    if (providersVisible()) applyProviderRuntimeStatusToUI();
}

function stopProviderStatusPolling() {
    if (providerStatusPollTimer) {
        clearInterval(providerStatusPollTimer);
        providerStatusPollTimer = null;
    }
}

function providersVisible() {
    return activeTabId === 'settings' && settingsSections.get('providers')?.panel.hidden === false && isPageVisible();
}

function syncProviderStatusPolling() {
    // Studio's Library shows coverage too, but only Providers needs live status.
    const showProviders = providersVisible();
    const libraryVisible = studioSettings && activeTabId === 'settings' &&
        settingsSections.get('paths')?.panel.hidden === false && isPageVisible();
    if ((libraryVisible || showProviders) && settingsBaseline && !providerCatalogReady && !providerCatalogRequest) {
        providerCatalogRequest = loadProviderCatalog().finally(() => { providerCatalogRequest = null; });
    }
    if (!showProviders) return stopProviderStatusPolling();
    if (providerStatusPollTimer || !settingsBaseline) return;
    if (providerCatalogReady) {
        if (!document.querySelector('#provider-catalog-list .provider-item')) renderProviderSettings();
        else updateProviderLanguageLabels();
    }
    loadProviderStatus();
    if (document.getElementById('provider-statistics').open) loadProviderStatistics();
    providerStatusPollTimer = setInterval(() => loadProviderStatus(), PROVIDER_STATUS_POLL_INTERVAL_MS);
}

function collectLanguagePolicies() {
    const policies = {};
    for (const code of ['sl', 'en']) {
        const input = suffix => document.getElementById(code + '-' + suffix);
        if (!input('min')) continue;
        const percent = suffix => input(suffix).value === '' ? null : Number(input(suffix).value);
        const policy = {
            min_score_percent: percent('min'),
            upgrade_until_score_percent: percent('upgrade'),
            provider_strategy: input('strategy').value || null,
            provider_priority: normalizeProviderList(input('priority').value.split(/[\s,]+/)),
            hearing_impaired: input('hi').value,
            allow_machine_translated: input('machine').checked
        };
        if (policy.min_score_percent !== null || policy.upgrade_until_score_percent !== null ||
            policy.provider_strategy || policy.provider_priority.length || policy.hearing_impaired !== 'any' ||
            !policy.allow_machine_translated) policies[code] = policy;
    }
    return policies;
}

const settingsSections = new Map();

const checkTimers = {};
async function healthJob(kind, action = 'status') {
    clearTimeout(checkTimers[kind]);
    const message = document.getElementById(kind + '-progress');
    const run = document.getElementById(kind + '-run');
    const stop = document.getElementById(kind + '-stop');
    run.disabled = true;
    try {
        const job = await requestJson(API_BASE + '/subtitles/' + kind + '/' + action,
            { method: action === 'status' ? 'GET' : 'POST', cache: 'no-store' });
        run.disabled = !!job.running;
        stop.disabled = !job.running;
        const state = job.running ? 'Checking' : job.cancelled ? 'Stopped' : 'Finished';
        message.textContent = job.error || (job.mode
            ? state + ' · ' + job.mode + ' · ' + job.done + ' of ' + job.total + ' subtitles · ' + (job.reused || 0) + ' reused'
            : 'No checks this session.');
        if (kind === 'sync') {
            message.textContent = job.error || ((job.mode ? state + ' · ' + job.done + ' of ' + job.total + ' · ' : '') +
                job.pending + ' pending');
            const history = document.getElementById('sync-history');
            history.replaceChildren();
            if (!job.history?.length) history.textContent = 'No completed sync jobs.';
            for (const result of job.history || []) {
                const line = document.createElement('p');
                const link = document.createElement('button');
                link.className = 'btn-link';
                link.type = 'button';
                link.textContent = result.path.split(/[\\/]/).pop();
                link.title = result.path;
                link.addEventListener('click', () => openMediaDetailsModal(result.video));
                line.append(link, ' · ' + result.message);
                history.append(line);
            }
        }
        if (!job.running && job.mode) window.subtitleHealth?.refresh();
        if (job.running) checkTimers[kind] = setTimeout(() => healthJob(kind), 1200);
    } catch (error) {
        run.disabled = false;
        message.textContent = error.message || 'Check unavailable';
    }
}

function settingsSectionFor(key) {
    if (key === 'sync_apply_enabled' || key === 'sync_timeout_seconds' || key.startsWith('health_')) return 'health';
    if (['languages', 'excluded_scan_paths'].includes(key) || /^(scan_|min_video_size|embedded_subtitle)/.test(key)) return 'paths';
    if (key.startsWith('provider_statistics') || ['providers', 'provider_credentials', 'clear_provider_credentials'].includes(key)) return 'providers';
    if (['subtitle_encoding', 'provider_strategy', 'download_min_score_percent', 'download_skip_wrong_fps',
        'automation_replace_if_better_score', 'automation_upgrade_until_score_percent', 'language_policies',
        'enable_delete_feature', 'show_subtitle_rename_button', 'detect_subdir_external_subtitles',
        'copy_subdir_subtitles_next_to_media', 'subtitle_coverage'].includes(key)) return 'handling';
    if (key.startsWith('log_') || ['copy_path_mappings', 'max_path_display_chars', 'time_display_format', 'ignore_leading_the'].includes(key)) return 'interface';
    return 'automation';
}

function selectSettingsSection(key, focus = false) {
    studioSettings?.clearSearch();
    if (key === 'advanced') key = 'paths';
    if (key === 'logging') key = 'interface';
    if (!settingsSections.has(key)) return;
    for (const [name, { button, panel }] of settingsSections) {
        const active = name === key;
        panel.hidden = !active;
        button.setAttribute('aria-selected', String(active));
        button.tabIndex = active ? 0 : -1;
    }
    syncProviderStatusPolling();
    if (focus) settingsSections.get(key).button.focus();
    if (key === 'health') {
        healthJob('health');
        healthJob('sync');
    }
}

let studioSettings = null;

function updateStudioSettings() {
    if (!studioSettings) return;
    studioSettings.update({
        languages: configuredProviderLanguages(),
        providers: getSelectedProvidersFromUI(),
        catalog: providerCatalogReady ? providerCatalogState : null,
        dirty: settingsDraftDirty,
        canScan: !!settingsBaseline && !settingsSaving && !activityState.scan.running &&
            currentSettings.scan_paths.some(entry => entry.enabled && entry.path.trim())
    });
}

function initSettingsSections() {
    const nav = document.querySelector('#settings-tab .settings-subtabs');
    if (!nav || settingsSections.size) return;
    for (const panel of document.querySelectorAll('#settings-tab .settings-section')) {
        const key = Array.from(panel.classList).find(name => name.startsWith('settings-section-')).slice('settings-section-'.length);
        panel.id = 'settings-panel-' + key;
        panel.hidden = true;
    }
    studioSettings = window.subtitleManagerFeatureFactories.mountStudioSettings({
        nav, reveal: revealSettingsField, select: selectSettingsSection,
        ensureProviders: () => {
            // Search the existing catalog even before the Providers tab is opened.
            if (providerCatalogReady && !document.querySelector('#provider-catalog-list .provider-item')) {
                renderProviderSettings();
            }
        },
        scan: async () => {
            if (settingsDraftDirty && !await saveSettings()) return;
            await scanMedia();
        }
    });
    const fileSection = document.getElementById('file-exclusions').closest('details');
    fileSection.addEventListener('toggle', () => {
        if (fileSection.open) findIgnoredPath();
    });
    for (const [key, label] of Object.entries(studioSettings.tabs)) {
        const panel = document.getElementById('settings-panel-' + key);
        const button = document.createElement('button');
        button.type = 'button';
        button.id = 'settings-nav-' + key;
        button.textContent = label;
        panel.setAttribute('role', 'tabpanel');
        panel.setAttribute('aria-labelledby', button.id);
        button.setAttribute('role', 'tab');
        button.setAttribute('aria-controls', panel.id);
        button.addEventListener('click', () => selectSettingsSection(key));
        button.addEventListener('keydown', event => {
            const keys = [...settingsSections.keys()];
            const i = keys.indexOf(key);
            const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: keys.length - 1 }[event.key];
            if (next === undefined) return;
            event.preventDefault();
            selectSettingsSection(keys[(next + keys.length) % keys.length], true);
        });
        settingsSections.set(key, { button, panel });
        nav.append(button);
    }
    selectSettingsSection('paths');
    for (const kind of ['health', 'sync']) {
        for (const action of ['run', 'stop']) {
            document.getElementById(kind + '-' + action).addEventListener('click', () => healthJob(kind, action));
        }
        document.getElementById(kind + '-schedule').addEventListener('click', () => {
            selectSettingsSection('automation');
            document.getElementById('automation-' + kind + '-schedule').focus();
        });
    }
    document.querySelectorAll('a[href="#settings-panel-providers"]').forEach(link => {
        link.addEventListener('click', event => {
            event.preventDefault();
            selectSettingsSection('providers', true);
        });
    });
    document.getElementById('settings-go-backups').addEventListener('click', event => {
        event.preventDefault();
        selectSettingsSection('handling');
        document.getElementById('load-subtitle-backups').focus();
    });
}

function updateCoveragePreview(rules) {
    const preview = document.getElementById('coverage-preview');
    const valid = Boolean(rules.external_text || rules.embedded_text || rules.pgs || rules.vobsub);
    const outcome = counts => counts ? 'covered' : 'keep looking';
    preview.textContent = valid ? [
        'Embedded PGS: ' + outcome(rules.pgs),
        'Forced SRT: ' + outcome(rules.external_text && rules.forced),
        'Hearing-impaired SRT: ' + outcome(rules.external_text && rules.hearing_impaired)
    ].join('  /  ') : 'Select at least one source for full subtitles.';
    if (valid && !rules.external_text) {
        preview.textContent += ' Automatic downloads and subfolder copies pause while external text is excluded.';
    }
    return valid;
}

function getSettingsFormSnapshot(applyNormalizedValues = false) {
    const languages = normalizeStringList((document.getElementById('languages').value || '').split(','));
    const automationScanEnabled = !!document.getElementById('automation-scan-enabled').checked;
    const automationScanSchedule = String(document.getElementById('automation-scan-schedule').value || '').trim();
    const automationDownloadEnabled = !!document.getElementById('automation-download-enabled').checked;
    const automationDownloadSchedule = String(document.getElementById('automation-download-schedule').value || '').trim();
    const automationDownloadMaxItems = clampNumber(document.getElementById('automation-download-max-items').value, 1, 100, 10, true);
    const automationRetireMinAgeDays = clampNumber(document.getElementById('automation-retire-min-age-days').value, 0, 3650, 30, true);
    const automationRetireMinAttempts = clampNumber(document.getElementById('automation-retire-min-attempts').value, 1, 100, 8, true);
    const automationDownloadReleaseMaxAgeYears = clampNumber(document.getElementById('automation-download-release-max-age-years').value, 0, 200, 0, true);
    const automationDownloadBackoffEnabled = !!document.getElementById('automation-download-backoff-enabled').checked;
    const automationReplaceIfBetterScore = !!document.getElementById('automation-replace-if-better-score').checked;
    const automationDownloadDryRun = !!document.getElementById('automation-download-dry-run').checked;
    const downloadMinScorePercent = clampNumber(document.getElementById('download-min-score-percent').value, 0, 100, 60, true);
    const automationUpgradeUntilScorePercent = clampNumber(document.getElementById('automation-upgrade-until-score-percent').value, 0, 100, 80, true);
    const downloadSkipWrongFps = !!document.getElementById('download-skip-wrong-fps').checked;
    const timeout = clampNumber(document.getElementById('download-item-timeout').value, 0, 1800, 120);
    const delay = clampNumber(document.getElementById('automation-download-delay').value, 0, 60, 1.0, false);
    const scanBatchSize = clampNumber(document.getElementById('scan-batch-size').value, 0, 100, 10, true);
    const scanTimeoutNormalSeconds = clampNumber(document.getElementById('scan-timeout-normal-seconds').value, 60, 21600, 1200, true);
    const scanTimeoutDeepSeconds = clampNumber(document.getElementById('scan-timeout-deep-seconds').value, 60, 21600, 7200, true);
    const scanStallTimeoutSeconds = clampNumber(document.getElementById('scan-stall-timeout-seconds').value, 30, 3600, 480, true);
    const scanCacheTtlDays = clampNumber(document.getElementById('scan-cache-ttl-days').value, 0, 3650, 180, true);
    const minVideoSize = clampNumber(document.getElementById('min-video-size').value, 0, Number.MAX_SAFE_INTEGER, 100, true);
    const embeddedSubtitleDetectionEnabled = !!document.getElementById('embedded-subtitle-detection-enabled').checked;
    const embeddedSubtitleParserMode = String(document.getElementById('embedded-subtitle-parser-mode').value || 'AUTO').toUpperCase();
    const scanMetadataCacheEnabled = !!document.getElementById('scan-metadata-cache-enabled').checked;
    const maxPathDisplayChars = clampNumber(document.getElementById('max-path-display').value, 50, 500, 150, true);
    const logRefresh = clampNumber(document.getElementById('log-refresh').value, 1, 10, 3, true);
    const rawTimeDisplayFormat = String(document.getElementById('time-display-format').value || 'locale').toLowerCase();
    const timeDisplayFormat = ['locale', '24h', '12h'].includes(rawTimeDisplayFormat) ? rawTimeDisplayFormat : 'locale';
    const logLevel = String(document.getElementById('log-level').value || 'INFO').toUpperCase();
    const logMaxFileMb = clampNumber(document.getElementById('log-max-file-mb').value, 1, 100, 5, true);
    const logBackupCount = clampNumber(document.getElementById('log-backup-count').value, 1, 10, 5, true);
    const logFlushInterval = clampNumber(document.getElementById('log-flush-interval').value, 0, 60, 0, true);
    const subtitleEncoding = String(document.getElementById('encoding').value || 'utf-8-sig');
    const enableDelete = !!document.getElementById('enable-delete').checked;
    const ignoreLeadingThe = !!document.getElementById('ignore-leading-the').checked;
    const showSubtitleRenameButton = !!document.getElementById('show-subtitle-rename-button').checked;
    const detectSubdirExternalSubtitles = !!document.getElementById('detect-subdir-external-subtitles').checked;
    const copySubdirSubtitlesNextToMedia = detectSubdirExternalSubtitles
        ? !!document.getElementById('copy-subdir-subtitles-next-to-media').checked
        : false;
    const providers = getSelectedProvidersFromUI();
    const providerCredentials = getProviderCredentialsFromUI();
    const scanPaths = normalizePathEntries(currentSettings.scan_paths || []);
    const excludedScanPaths = normalizePathEntries(currentSettings.excluded_scan_paths || []);
    const copyPathMappings = normalizeCopyPathMappings(currentSettings.copy_path_mappings || []);

    if (applyNormalizedValues) {
        document.getElementById('languages').value = languages.join(',');
        document.getElementById('automation-scan-schedule').value = automationScanSchedule;
        document.getElementById('automation-download-schedule').value = automationDownloadSchedule;
        document.getElementById('automation-download-max-items').value = automationDownloadMaxItems;
        document.getElementById('automation-retire-min-age-days').value = automationRetireMinAgeDays;
        document.getElementById('automation-retire-min-attempts').value = automationRetireMinAttempts;
        syncAutomationRulePreview();
        document.getElementById('automation-download-release-max-age-years').value = automationDownloadReleaseMaxAgeYears;
        document.getElementById('automation-download-backoff-enabled').checked = automationDownloadBackoffEnabled;
        document.getElementById('automation-replace-if-better-score').checked = automationReplaceIfBetterScore;
        document.getElementById('download-min-score-percent').value = downloadMinScorePercent;
        document.getElementById('automation-upgrade-until-score-percent').value = automationUpgradeUntilScorePercent;
        document.getElementById('download-skip-wrong-fps').checked = downloadSkipWrongFps;
        document.getElementById('download-item-timeout').value = timeout;
        document.getElementById('automation-download-delay').value = delay;
        document.getElementById('scan-batch-size').value = scanBatchSize;
        document.getElementById('scan-timeout-normal-seconds').value = scanTimeoutNormalSeconds;
        document.getElementById('scan-timeout-deep-seconds').value = scanTimeoutDeepSeconds;
        document.getElementById('scan-stall-timeout-seconds').value = scanStallTimeoutSeconds;
        document.getElementById('scan-cache-ttl-days').value = scanCacheTtlDays;
        document.getElementById('min-video-size').value = minVideoSize;
        document.getElementById('max-path-display').value = maxPathDisplayChars;
        document.getElementById('log-refresh').value = logRefresh;
        document.getElementById('time-display-format').value = timeDisplayFormat;
        document.getElementById('log-level').value = logLevel;
        document.getElementById('log-max-file-mb').value = logMaxFileMb;
        document.getElementById('log-backup-count').value = logBackupCount;
        document.getElementById('log-flush-interval').value = logFlushInterval;
        currentSettings.scan_paths = scanPaths;
        currentSettings.excluded_scan_paths = excludedScanPaths;
        currentSettings.copy_path_mappings = copyPathMappings;
        settingsFeatureState?.setSelectedProviders?.(providers);
        settingsFeatureState?.setProviderCredentials?.(providerCredentials);
    }

    return {
        languages,
        automation_scan_enabled: automationScanEnabled,
        sync_apply_enabled: document.getElementById('sync-apply-enabled').checked,
        automation_sync_enabled: document.getElementById('automation-sync-enabled').checked,
        automation_sync_schedule: document.getElementById('automation-sync-schedule').value.trim(),
        automation_sync_max_items: Number(document.getElementById('automation-sync-max-items').value),
        sync_timeout_seconds: Number(document.getElementById('sync-timeout-seconds').value),
        health_repair_enabled: document.getElementById('health-repair-enabled').checked,
        health_incremental: document.getElementById('health-incremental').checked,
        automation_health_enabled: document.getElementById('automation-health-enabled').checked,
        automation_health_schedule: document.getElementById('automation-health-schedule').value.trim(),
        automation_health_max_items: Number(document.getElementById('automation-health-max-items').value),
        automation_scan_schedule: automationScanSchedule,
        automation_download_enabled: automationDownloadEnabled,
        automation_download_schedule: automationDownloadSchedule,
        automation_download_max_items_per_run: automationDownloadMaxItems,
        automation_retire_min_age_days: automationRetireMinAgeDays,
        automation_retire_min_attempts: automationRetireMinAttempts,
        automation_download_release_max_age_years: automationDownloadReleaseMaxAgeYears,
        automation_download_backoff_enabled: automationDownloadBackoffEnabled,
        automation_replace_if_better_score: automationReplaceIfBetterScore,
        automation_download_dry_run: automationDownloadDryRun,
        download_min_score_percent: downloadMinScorePercent,
        automation_upgrade_until_score_percent: automationUpgradeUntilScorePercent,
        download_skip_wrong_fps: downloadSkipWrongFps,
        language_policies: collectLanguagePolicies(),
        provider_strategy: document.getElementById('provider-strategy').value,
        provider_statistics_enabled: document.getElementById('provider-statistics-enabled').checked,
        provider_statistics_alerts: document.getElementById('provider-statistics-alerts').checked,
        download_item_timeout_seconds: timeout,
        delay_between_downloads: delay,
        scan_batch_size: scanBatchSize,
        scan_timeout_normal_seconds: scanTimeoutNormalSeconds,
        scan_timeout_deep_seconds: scanTimeoutDeepSeconds,
        scan_stall_timeout_seconds: scanStallTimeoutSeconds,
        scan_cache_ttl_days: scanCacheTtlDays,
        min_video_size_mb: minVideoSize,
        embedded_subtitle_detection_enabled: embeddedSubtitleDetectionEnabled,
        embedded_subtitle_parser_mode: ['AUTO', 'ENZYME', 'FFPROBE', 'SUBLIMINAL'].includes(embeddedSubtitleParserMode)
            ? embeddedSubtitleParserMode
            : 'AUTO',
        scan_metadata_cache_enabled: scanMetadataCacheEnabled,
        max_path_display_chars: maxPathDisplayChars,
        log_refresh_interval_seconds: logRefresh,
        time_display_format: timeDisplayFormat,
        log_level: ['DEBUG', 'INFO', 'WARNING', 'ERROR'].includes(logLevel) ? logLevel : 'INFO',
        log_max_file_mb: logMaxFileMb,
        log_backup_count: logBackupCount,
        log_flush_interval_seconds: logFlushInterval,
        subtitle_encoding: subtitleEncoding,
        subtitle_coverage: Object.fromEntries(Array.from(document.querySelectorAll('[data-coverage]'),
            input => [input.dataset.coverage, input.checked])),
        providers,
        provider_credentials: providerCredentials,
        clear_provider_credentials: [...(currentSettings.clear_provider_credentials || [])],
        enable_delete_feature: enableDelete,
        show_subtitle_rename_button: showSubtitleRenameButton,
        detect_subdir_external_subtitles: detectSubdirExternalSubtitles,
        copy_subdir_subtitles_next_to_media: copySubdirSubtitlesNextToMedia,
        ignore_leading_the: ignoreLeadingThe,
        scan_paths: scanPaths,
        excluded_scan_paths: excludedScanPaths,
        copy_path_mappings: copyPathMappings
    };
}

function applySettingsToForm(settings) {
    document.getElementById('download-preview').textContent = '';
    replaceCurrentSettings(settings);
    currentSettings.scan_paths = normalizePathEntries(currentSettings.scan_paths || []);
    currentSettings.excluded_scan_paths = normalizePathEntries(currentSettings.excluded_scan_paths || []);
    currentSettings.copy_path_mappings = normalizeCopyPathMappings(currentSettings.copy_path_mappings || []);
    // Provider normalization and reconciliation are owned by settings.js.
    effectivePathMode = settings.effective_path_mode || (navigator.platform.includes('Win') ? 'windows' : 'container');
    mediaRoot = settings.media_root || '/media';
    pathWarnings = Array.isArray(settings.path_warnings) ? settings.path_warnings : [];

    document.getElementById('languages').value = (settings.languages || []).join(',');
    document.getElementById('automation-scan-enabled').checked = !!settings.automation_scan_enabled;
    document.getElementById('sync-apply-enabled').checked = !!settings.sync_apply_enabled;
    document.getElementById('automation-sync-enabled').checked = !!settings.automation_sync_enabled;
    document.getElementById('automation-sync-schedule').value = settings.automation_sync_schedule ?? '04:00';
    document.getElementById('automation-sync-max-items').value = settings.automation_sync_max_items ?? 10;
    document.getElementById('sync-timeout-seconds').value = settings.sync_timeout_seconds ?? 300;
    document.getElementById('health-repair-enabled').checked = !!settings.health_repair_enabled;
    document.getElementById('health-incremental').checked = settings.health_incremental !== false;
    document.getElementById('automation-health-enabled').checked = !!settings.automation_health_enabled;
    document.getElementById('automation-health-schedule').value = settings.automation_health_schedule ?? 'cron:0 3 * * 0';
    document.getElementById('automation-health-max-items').value = settings.automation_health_max_items ?? 100;
    document.getElementById('automation-scan-schedule').value = settings.automation_scan_schedule ?? 'every:6h';
    document.getElementById('automation-download-enabled').checked = !!settings.automation_download_enabled;
    document.getElementById('automation-download-schedule').value = settings.automation_download_schedule ?? 'every:6h';
    document.getElementById('automation-download-max-items').value = settings.automation_download_max_items_per_run ?? 10;
    document.getElementById('automation-retire-min-age-days').value = settings.automation_retire_min_age_days ?? 30;
    document.getElementById('automation-retire-min-attempts').value = settings.automation_retire_min_attempts ?? 8;
    syncAutomationRulePreview();
    document.getElementById('automation-download-release-max-age-years').value = settings.automation_download_release_max_age_years ?? 0;
    document.getElementById('automation-download-backoff-enabled').checked = settings.automation_download_backoff_enabled !== false;
    document.getElementById('automation-replace-if-better-score').checked = settings.automation_replace_if_better_score !== false;
    document.getElementById('automation-download-dry-run').checked = !!settings.automation_download_dry_run;
    document.getElementById('download-min-score-percent').value = settings.download_min_score_percent ?? 60;
    document.getElementById('automation-upgrade-until-score-percent').value = settings.automation_upgrade_until_score_percent ?? 80;
    document.getElementById('download-skip-wrong-fps').checked = settings.download_skip_wrong_fps !== false;
    document.getElementById('provider-strategy').value = settings.provider_strategy || 'balanced';
    document.getElementById('provider-statistics-enabled').checked = settings.provider_statistics_enabled !== false;
    document.getElementById('provider-statistics-alerts').checked = settings.provider_statistics_alerts !== false;
    if (document.getElementById('provider-statistics').open) loadProviderStatistics();
    for (const code of ['sl', 'en']) {
        const policy = settings.language_policies?.[code] || {};
        const input = suffix => document.getElementById(code + '-' + suffix);
        if (!input('min')) continue;
        input('min').value = policy.min_score_percent ?? '';
        input('upgrade').value = policy.upgrade_until_score_percent ?? '';
        input('strategy').value = policy.provider_strategy || '';
        input('priority').value = (policy.provider_priority || []).join(', ');
        input('hi').value = policy.hearing_impaired || 'any';
        input('machine').checked = policy.allow_machine_translated !== false;
    }
    document.getElementById('download-item-timeout').value = settings.download_item_timeout_seconds ?? 120;
    document.getElementById('automation-download-delay').value = settings.delay_between_downloads;
    document.getElementById('scan-batch-size').value = settings.scan_batch_size ?? 10;
    document.getElementById('scan-timeout-normal-seconds').value = settings.scan_timeout_normal_seconds ?? 1200;
    document.getElementById('scan-timeout-deep-seconds').value = settings.scan_timeout_deep_seconds ?? 7200;
    document.getElementById('scan-stall-timeout-seconds').value = settings.scan_stall_timeout_seconds ?? 480;
    document.getElementById('scan-cache-ttl-days').value = settings.scan_cache_ttl_days ?? 180;
    document.getElementById('min-video-size').value = settings.min_video_size_mb ?? 100;
    document.getElementById('embedded-subtitle-detection-enabled').checked = settings.embedded_subtitle_detection_enabled !== false;
    updateEmbeddedParserModeUI(settings);
    document.getElementById('scan-metadata-cache-enabled').checked = settings.scan_metadata_cache_enabled !== false;
    document.getElementById('max-path-display').value = settings.max_path_display_chars ?? 150;
    document.getElementById('log-refresh').value = settings.log_refresh_interval_seconds || 3;
    const configuredTimeDisplay = String(settings.time_display_format || 'locale').toLowerCase();
    document.getElementById('time-display-format').value = ['locale', '24h', '12h'].includes(configuredTimeDisplay)
        ? configuredTimeDisplay
        : 'locale';
    const configuredLogLevel = String(settings.log_level || 'INFO').toUpperCase();
    document.getElementById('log-level').value = ['DEBUG', 'INFO', 'WARNING', 'ERROR'].includes(configuredLogLevel)
        ? configuredLogLevel
        : 'INFO';
    document.getElementById('log-max-file-mb').value = settings.log_max_file_mb ?? 5;
    document.getElementById('log-backup-count').value = settings.log_backup_count ?? 5;
    document.getElementById('log-flush-interval').value = settings.log_flush_interval_seconds ?? 0;
    document.getElementById('encoding').value = settings.subtitle_encoding || 'utf-8-sig';
    for (const input of document.querySelectorAll('[data-coverage]')) {
        input.checked = settings.subtitle_coverage?.[input.dataset.coverage] ?? input.defaultChecked;
    }
    if (settings.subtitle_coverage) updateCoveragePreview(settings.subtitle_coverage);
    document.getElementById('enable-delete').checked = !!settings.enable_delete_feature;
    document.getElementById('show-subtitle-rename-button').checked = !!settings.show_subtitle_rename_button;
    document.getElementById('detect-subdir-external-subtitles').checked = !!settings.detect_subdir_external_subtitles;
    document.getElementById('copy-subdir-subtitles-next-to-media').checked = !!settings.copy_subdir_subtitles_next_to_media;
    updateSubdirCopySettingState();
    document.getElementById('ignore-leading-the').checked = !!settings.ignore_leading_the;

    renderPathList();
    renderExcludedPathList();
    renderCopyPathMappingList();
    captureProviderDisclosureState();
    document.getElementById('provider-catalog-list').replaceChildren();
    if (providerCatalogReady && providersVisible()) renderProviderSettings();
    updatePathModeUI();
    applySettingsTooltips();
    settingsBaseline = getSettingsFormSnapshot(false);
    setSettingsDirtyState(false);
    loadScanSourceHealth();
}

function setSettingsDirtyState(isDirty, sections = new Set(), changes) {
    for (const [key, { button }] of settingsSections) {
        const dirty = sections.has(key);
        button.classList.toggle('dirty', dirty);
        button.setAttribute('aria-label', button.textContent + (dirty ? ', unsaved changes' : ''));
    }
    settingsDraftDirty = !!isDirty;
    studioSettings?.showChanges(changes);
    updateSettingsActionState();
}

function changedSettingsKeys(snapshot) {
    return Object.keys(snapshot)
        .filter(key => JSON.stringify(snapshot[key]) !== JSON.stringify(settingsBaseline[key]));
}

function settingsPanelKey(field) {
    return field.closest('.settings-section').id.slice('settings-panel-'.length);
}

function recomputeSettingsDirtyState() {
    if (!settingsBaseline) return;
    const snapshot = getSettingsFormSnapshot(false);
    const keys = changedSettingsKeys(snapshot);
    const sections = new Set(keys.map(settingsSectionFor));
    const invalid = document.querySelectorAll('#settings-tab .settings-section :invalid');
    for (const field of invalid) {
        sections.add(settingsPanelKey(field));
    }
    if (snapshot.subtitle_coverage) updateCoveragePreview(snapshot.subtitle_coverage);
    setSettingsDirtyState(sections.size > 0, sections, { saved: settingsBaseline, draft: snapshot, keys, invalid });
}

function updateSettingsActionState() {
    renderLibrarySetup();
    updateStudioSettings();
    const settingsTabVisible = !document.getElementById('settings-tab').classList.contains('hidden');
    const settingsActionsWrap = document.getElementById('settings-nav-actions');
    const settingsActionsSeparator = document.getElementById('settings-nav-separator');
    const saveBtn = document.getElementById('btn-settings-save-top');
    const cancelBtn = document.getElementById('btn-settings-cancel-top');
    const unsavedIndicator = document.getElementById('settings-unsaved-indicator');
    const settingsNavBtn = document.getElementById('nav-settings');
    const actionable = settingsTabVisible && settingsDraftDirty && !settingsSaving;

    settingsActionsWrap.classList.toggle('hidden', !settingsTabVisible);
    settingsActionsSeparator.classList.toggle('hidden', !settingsTabVisible);
    saveBtn.disabled = !actionable;
    cancelBtn.disabled = !actionable;
    saveBtn.classList.toggle('btn-settings-action-active', actionable);
    cancelBtn.classList.toggle('btn-settings-action-active', actionable);
    settingsActionsWrap.classList.toggle('dirty', settingsDraftDirty);
    unsavedIndicator.classList.toggle('hidden', !settingsDraftDirty);
    unsavedIndicator.textContent = 'Unsaved changes';
    settingsNavBtn.classList.toggle('nav-settings-dirty', settingsDraftDirty);
}

function initSettingsDirtyTracking() {
    const settingsTab = document.getElementById('settings-tab');
    const transientInputIds = new Set([
        'new-path',
        'new-excluded-path',
        'new-copy-source-prefix',
        'new-copy-target-prefix',
        'studio-search',
        'theme-select'
    ]);
    const handleSettingsChange = (event) => {
        const target = event.target;
        if (!target || !target.id) return;
        if (transientInputIds.has(target.id) || target.closest('#file-exclusions')) return;
        if (!(target.matches('input') || target.matches('select') || target.matches('textarea'))) return;
        recomputeSettingsDirtyState();
    };

    settingsTab.addEventListener('input', handleSettingsChange);
    settingsTab.addEventListener('change', handleSettingsChange);
    document.getElementById('library-setup').addEventListener('input', handleSettingsChange);
}

// API Calls are owned by modules/api.js and exposed by modules/bootstrap.js.
async function requestJson(url, options = {}) {
    const sharedRequestJson = window.subtitleManagerApi?.requestJson;
    if (typeof sharedRequestJson !== 'function') {
        throw new Error('Frontend API adapter is unavailable');
    }
    return sharedRequestJson(url, options);
}

async function loadVersion() {
    try {
        const data = await requestJson(`${API_BASE}/status`);
        librarySetup.storageReady = data.storage?.available === true;
        if (data.version) {
            document.getElementById('app-version').textContent = `v${data.version.full}`;
        }
        applyStorageDiagnostics(
            data.storage_errors || data.storage?.errors || [],
            data.storage_write_errors || data.storage?.write_errors || []
        );
    } catch (error) {
        console.error('Failed to load version:', error);
        librarySetup.storageReady = false;
        showStatus(error?.message || 'Failed to load application status', 'error');
    }
    renderLibrarySetup();
}

function applyStorageDiagnostics(errors, writeErrors) {
    const banner = document.getElementById('storage-error-banner');
    if (!banner) return;
    const entries = Array.isArray(errors) ? errors : [];
    const retryableEntries = Array.isArray(writeErrors) ? writeErrors : [];
    if (!entries.length && !retryableEntries.length) {
        banner.classList.add('hidden');
        banner.textContent = '';
        return;
    }
    const labels = entries.map((entry) => {
        const store = String(entry?.store || 'storage').trim() || 'storage';
        const reason = String(entry?.error || 'unavailable').trim() || 'unavailable';
        return `${store}: ${reason}`;
    });
    const retryableLabels = retryableEntries.map((entry) => {
        const store = String(entry?.store || 'storage').trim() || 'storage';
        const reason = String(entry?.error || 'save failed').trim() || 'save failed';
        return `${store}: ${reason}`;
    });
    const messages = [];
    if (labels.length) {
        messages.push(`Persistent storage needs repair. Affected operations are disabled until restart. ${labels.join(' | ')}`);
    }
    if (retryableLabels.length) {
        messages.push(`A persistent save failed; the last durable state is still active. Retry the operation. ${retryableLabels.join(' | ')}`);
    }
    banner.textContent = messages.join(' ');
    banner.classList.remove('hidden');
}

// The bundled documents use sections, lists and a few inline Markdown styles.
// Build DOM nodes explicitly so document text can never supply HTML.
function docNode(parent, tag, text = '') {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
}

function appendDocText(parent, text) {
    const inline = /`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g;
    let offset = 0;
    for (const match of text.matchAll(inline)) {
        parent.append(text.slice(offset, match.index));
        const [, code, bold, label, url] = match;
        if (url) {
            const link = docNode(parent, 'a', label);
            link.href = url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
        } else {
            docNode(parent, code ? 'code' : 'strong', code || bold);
        }
        offset = match.index + match[0].length;
    }
    parent.append(text.slice(offset));
}

function renderDocBody(parent, body) {
    let list;
    for (const line of body.split('\n')) {
        const text = line.trim();
        if (!text) continue;
        const pair = text.match(/^- \*\*(.+?):\*\* (.+)$/);
        if (pair) {
            if (list?.tagName !== 'DL') list = docNode(parent, 'dl');
            docNode(list, 'dt', pair[1]);
            appendDocText(docNode(list, 'dd'), pair[2]);
        } else if (text.startsWith('- ')) {
            if (list?.tagName !== 'UL') list = docNode(parent, 'ul');
            const item = docNode(list, 'li');
            if (line.startsWith(' ')) item.className = 'doc-subitem';
            appendDocText(item, text.slice(2));
        } else {
            list = null;
            const heading = text.match(/^#{1,3} (.+)$/);
            appendDocText(docNode(parent, heading ? 'h4' : 'p'), heading ? heading[1] : text);
        }
    }
}

function renderDocSections(parent, content) {
    const [, ...sections] = content.replace(/\r\n/g, '\n').split(/^## /m);
    if (!sections.length) {
        renderDocBody(parent, content);
        return;
    }
    // Keep the five most recent releases in reach and fold the archive.
    let container = parent;
    let releases = 0;
    let first = true;
    for (const section of sections) {
        const [title, ...lines] = section.trim().split('\n');
        if (!lines.length) continue;
        const version = title.match(/^\[([\d.]+)\] - (\d{4}-\d{2}-\d{2})$/);
        if (version) releases++;
        if (version && releases === 6) {
            container = docNode(parent, 'details');
            docNode(container, 'summary', 'Older releases');
        }
        const details = docNode(container, 'details');
        details.open = first;
        first = false;
        const summary = docNode(details, 'summary', version ? 'v' + version[1] : title.replace(/^\[(.+)\]$/, '$1'));
        if (version) {
            if (releases === 1) docNode(summary, 'span', 'Latest').className = 'badge badge-info';
            docNode(summary, 'small', formatDateOnly(version[2] + 'T00:00:00'));
        }
        renderDocBody(details, lines.join('\n'));
    }
}

const renderedDocs = new Map();

async function fetchDoc(endpoint, contentElementId, updatedElementId) {
    const contentEl = document.getElementById(contentElementId);
    const updatedEl = document.getElementById(updatedElementId);
    if (!contentEl || !updatedEl) return;

    try {
        const payload = await requestJson(endpoint, { cache: 'no-store' });
        const content = String(payload?.content || '').trim();
        updatedEl.textContent = payload?.updated_at ? 'Updated ' + formatDateOnly(payload.updated_at) : '';
        // Leave open sections intact when returning to About.
        if (renderedDocs.get(endpoint) === content) return;
        const fragment = document.createDocumentFragment();
        renderDocSections(fragment, content);
        if (!fragment.childNodes.length) docNode(fragment, 'p', 'No content available.');
        contentEl.replaceChildren(fragment);
        renderedDocs.set(endpoint, content);
    } catch (error) {
        console.error(`Failed to load document from ${endpoint}:`, error);
        if (renderedDocs.has(endpoint)) {
            showStatus(`Document refresh failed: ${error.message}`, 'error');
        } else {
            contentEl.textContent = `Failed to load document: ${error?.message || 'unknown error'}. Reopen About to retry.`;
        }
    }
}

async function loadChangelogDoc() {
    await fetchDoc(`${API_BASE}/docs/changelog`, 'changelog-content', 'changelog-updated');
}

async function loadAboutDoc() {
    await fetchDoc(`${API_BASE}/docs/about`, 'about-content', 'about-updated');
}

function requestMedia(resource, body) {
    return requestJson(`${API_BASE}/media/${resource}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        cache: 'no-store'
    });
}

function invalidateMediaPage() {
    mediaLoadState.stale = true;
    mediaLoadState.error = '';
    mediaSelectionRequest = null;
    if (mediaLoadCoordinator.current) {
        mediaLoadCoordinator.current.superseded = true;
        mediaLoadCoordinator.current = null;
    }
}

async function loadMedia(options = {}) {
    const mobile = mobileLiteState.active && !document.getElementById('media-section').classList.contains('mobile-revealed');
    const visible = mobile ? isPageVisible() && !!mobileLiteState.query : canRenderDashboardDetails('media-section');
    if (!options.passive) {
        wakeDashboardSummary();
        mobileLiteState.loaded = false;
        if (!visible || mobile) invalidateMediaPage();
        if (options.refreshDependents !== false) {
            refreshDownloadedInventoryAfterMediaLoad();
            refreshWorklistAfterMediaLoad();
        }
    }
    if (!visible) return true;
    const query = mobile
        ? { mobile: true, query: mobileLiteState.query, offset: 0, limit: mobileLiteState.maxVisible }
        : mediaPageQuery();
    if (!mobile) {
        clearTimeout(mediaSearchTimer);
        mediaSearchTimer = null;
        mediaLoadState.stale = true;
        mediaLoadState.error = '';
        mediaSelectionRequest = null;
        updateMediaControls();
    }
    const refresh = { ...options, afterMutation: !options.passive };
    return runCoalescedRefresh(mediaLoadCoordinator, JSON.stringify(query), refresh, async (requestOptions, context) => {
        const silent = !!requestOptions.silent;
        const requestSeq = mediaFeatureState?.nextMediaRequestSequence?.() || null;
        const obsolete = () => context.superseded || context.queuedOptions
            || (mobile && query.query !== mobileLiteState.query)
            || (requestSeq !== null && !mediaFeatureState.isCurrentMediaRequest(requestSeq));
        try {
            const page = await requestMedia('page', mobile ? query : { ...query, selected_paths: [...selectedMediaPaths] });
            if (obsolete()) return false;
            if (!Array.isArray(page?.items)) throw new Error('Invalid media page');
            if (mobile) {
                Object.assign(mobileLiteState, { loaded: true, error: '', results: page.items, total: page.total });
                renderMobileLiteSection();
                return true;
            }

            currentMediaFiles = page.items;
            mediaPage = Math.floor(page.offset / page.limit);
            const { total, offset, limit, type_counts, status_counts } = page;
            mediaLoadState = { loaded: true, stale: false, error: '', total, offset, limit, type_counts, status_counts };
            if (selectedMediaPaths.size) {
                const valid = new Set(page.selected_paths);
                selectedMediaPaths.forEach(path => {
                    if (!valid.has(path)) selectedMediaPaths.delete(path);
                });
                hiddenMediaCount = selectedMediaPaths.size - page.selected_matching;
            }
            renderMediaList(currentMediaFiles);
            return true;
        } catch (error) {
            if (obsolete()) return false;
            const message = error?.message || 'Failed to load media library';
            if (mobile) {
                mobileLiteState.error = message;
                renderMobileLiteSection();
            } else {
                mediaLoadState.error = message;
                if (canRenderDashboardDetails('media-section')) {
                    updateMediaControls();
                    if (!mediaLoadState.loaded) document.getElementById('media-list').textContent = message;
                }
            }
            if (!silent) showStatus(message, 'error');
            return false;
        }
    });
}

function renderMediaPendingState(paths = []) {
    renderMediaList(currentMediaFiles);
    if (mobileLiteState.active) renderMobileLiteSection();
    const openPath = mediaDetailsModalState?.detailsPayload ? mediaDetailsModalState.path : '';
    if (!openPath) return;
    const affected = Array.isArray(paths) && paths.length
        ? paths.some((path) => isSameMediaPath(openPath, path))
        : true;
    if (affected) {
        updateMediaDetailsPendingState(
            document.getElementById('media-details-content'),
            openPath
        );
    }
}

function beginMediaItemPending(path, operation, options = {}) {
    const token = mediaFeatureState?.beginPending?.(path, operation);
    if (options.render !== false) renderMediaPendingState([path]);
    return token;
}

function beginMediaItemsPending(paths, operation) {
    const values = Array.isArray(paths) ? paths : [];
    if (mediaPendingBatchController) return mediaPendingBatchController.begin(values, operation);
    const tokens = mediaFeatureState?.beginPendingBatch?.(values, operation)
        || values.map((path) => mediaFeatureState?.beginPending?.(path, operation));
    renderMediaPendingState(values);
    return tokens;
}

function finishMediaItemPending(token, options = {}) {
    if (!token) return;
    mediaFeatureState?.completePending?.(token);
    if (options.render !== false) renderMediaPendingState([token.mediaPath]);
}

function finishMediaItemsPending(tokens) {
    const values = Array.isArray(tokens) ? tokens : [];
    if (mediaPendingBatchController) {
        mediaPendingBatchController.complete(values);
        return;
    }
    if (mediaFeatureState?.completePendingBatch) {
        mediaFeatureState.completePendingBatch(values);
    } else {
        values.forEach((token) => mediaFeatureState?.completePending?.(token));
    }
    renderMediaPendingState(values.map((token) => token?.mediaPath));
}

async function refreshMediaAfterMutation(videoPath, reason) {
    const refreshed = await loadMedia({ silent: true });
    if (!refreshed) {
        showStatus('Action completed, but the media library could not be refreshed', 'warning');
    }
    await refreshOpenMediaDetailsIfMatching(videoPath, reason);
}

function refreshWorklistAfterMediaLoad() {
    window.subtitleHealth?.refresh();
    if ((worklistState.open && canRenderDashboardDetails('worklist-section')) || worklistState.loading) {
        loadWorklist({ preserveSelection: true, afterMutation: true });
    } else if (worklistState.loaded) {
        worklistState.stale = true;
    }
}

async function loadSettings() {
    try {
        const settings = await requestJson(`${API_BASE}/settings`);
        librarySetup.settingsFailed = false;
        applySettingsToForm(settings);
        syncProviderStatusPolling();
        renderMediaList(currentMediaFiles);
        refreshMobileLiteResults();
        updateLogInterval(settings.log_refresh_interval_seconds || 3);
        return true;
    } catch (error) {
        librarySetup.settingsFailed = true;
        renderLibrarySetup();
        console.error('Failed to load settings:', error);
        showStatus(error?.message || 'Failed to load settings', 'error');
    }
}

function validateScanFolders() {
    if (JSON.stringify(currentSettings.scan_paths) === JSON.stringify(settingsBaseline.scan_paths)) return true;
    const rootKeys = new Set();
    for (const { path } of currentSettings.scan_paths) {
        const key = folderKey(path);
        const error = validatePathForCurrentMode(path, 'Scan path');
        if (error || rootKeys.has(key)) {
            showStatus(error || 'Remove duplicate media folders before saving.', 'error');
            selectSettingsSection('paths');
            return false;
        }
        rootKeys.add(key);
    }
    return true;
}

function revealSettingsField(field, section) {
    if (activeTabId !== 'settings') showTab('settings');
    selectSettingsSection(section || settingsPanelKey(field), !field);
    if (!field) return;
    for (let details = field.closest('details'); details; details = details.parentElement?.closest('details')) {
        details.open = true;
    }
    field.focus();
}

async function saveSettings() {
    if (settingsSaving || !settingsBaseline || !validateScanFolders()) return false;
    const invalid = document.querySelector('#settings-tab .settings-section :invalid');
    if (invalid) {
        revealSettingsField(invalid);
        invalid.reportValidity();
        return false;
    }
    const snapshot = getSettingsFormSnapshot(true);
    if (!updateCoveragePreview(snapshot.subtitle_coverage)) {
        revealSettingsField(document.getElementById('coverage-external_text'), 'handling');
        showStatus('Select at least one source for full subtitles.', 'error');
        return false;
    }

    const updates = Object.fromEntries(changedSettingsKeys(snapshot).map(key => [key, snapshot[key]]));
    settingsSaving = true;
    updateSettingsActionState();
    try {
        const saved = await requestJson(`${API_BASE}/settings`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(updates)
        });
        applySettingsToForm(saved);
        invalidateMediaPage();
        mobileLiteState.loaded = false;
        refreshWorklistAfterMediaLoad();
        showStatus('Settings saved successfully', 'success');
        loadProviderStatus({ afterMutation: true }).catch(() => {});
        loadLogs(); // Log the update
        updateLogInterval(currentSettings.log_refresh_interval_seconds);
        checkBackgroundStatus({ afterMutation: true });
        return true;
    } catch (error) {
        console.error('Failed to save settings:', error);
        const field = Object.keys(snapshot).find(key => error?.message?.includes(key));
        if (field) revealSettingsField(document.getElementById(field.replaceAll('_', '-')), settingsSectionFor(field));
        showStatus(error?.message || 'Failed to save settings', 'error');
        return false;
    } finally {
        settingsSaving = false;
        updateSettingsActionState();
    }
}

async function cancelSettingsChanges() {
    if (!settingsDraftDirty) return;
    if (await loadSettings()) showStatus('Unsaved settings changes discarded', 'info');
}

function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function updateScanOverlay(status) {
    const total = status.total || 0;
    const processed = status.processed || 0;
    const currentPath = status.current_path || '';

    if (status.stage === 'discovering' || total === 0) {
        document.getElementById('overlay-sub-message').textContent = 'Discovering files...';
        return;
    }

    let message = `Scanning candidate files ${processed} / ${total}`;
    if (currentPath) {
        const trimmed = currentPath.length > 60 ? `...${currentPath.slice(-57)}` : currentPath;
        message = `${message} — ${trimmed}`;
    }
    document.getElementById('overlay-sub-message').textContent = message;
}

function setActivity(statusText, detailText) {
    const statusEl = document.getElementById('activity-status');
    const detailEl = document.getElementById('activity-detail');
    if (!statusEl || !detailEl) return;
    statusEl.textContent = statusText;
    detailEl.textContent = detailText || '—';
}

function updateActivity() {
    if (dashboardBusy()) wakeDashboardSummary();
    document.getElementById('media-download-selected').disabled = mediaLoadState.stale || !!mediaSelectionRequest || !selectedMediaPaths.size || activityState.download.active;
    const stopBtn = document.getElementById('btn-stop-scan');
    if (stopBtn) {
        stopBtn.disabled = !dashboardBusy();
    }
    if (activityState.scan.running) {
        const total = activityState.scan.total || 0;
        const processed = activityState.scan.processed || 0;
        if (activityState.scan.stage === 'discovering' || total === 0) {
            setActivity('Scanning', 'Discovering...');
        } else {
            setActivity('Scanning', `${processed} / ${total}`);
        }
        return;
    }

    if (activityState.download.active) {
        const count = activityState.download.count || 0;
        setActivity('Downloading', `${count} / ${count}`);
        return;
    }

    if (activityState.auto.running) {
        setActivity('Automation running', '—');
        return;
    }

    if (activityState.scan.lastSummary) {
        setActivity('Idle', activityState.scan.lastSummary);
        return;
    }

    setActivity('Idle', '—');
}

async function pollScanStatus(startResponse) {
    let jobId = startResponse.data?.job_id;
    while (true) {
        let status;
        try {
            status = await requestJson(`${API_BASE}/scan/status`);
        } catch (error) {
            return { stage: 'error', error: error?.message || 'Failed to fetch scan status' };
        }
        if (startResponse.status === 409 && !jobId) {
            if (!status.running || !status.job_id) {
                return { stage: 'error', error: 'Scan could not start. Retry after the current operation finishes.' };
            }
            jobId = status.job_id;
            showStatus('Following the scan already in progress', 'info');
        }
        if (status.job_id !== jobId) {
            return { stage: 'error', error: 'The scan job changed. Refresh the library to check the results.' };
        }
        updateScanOverlay(status);
        activityState.scan.running = !!status.running;
        activityState.scan.processed = status.processed || 0;
        activityState.scan.total = status.total || 0;
        activityState.scan.stage = status.stage || null;
        activityState.scan.lastSummary = status.last_summary || activityState.scan.lastSummary;
        updateActivity();

        if (!status.running) {
            if (['done', 'error', 'cancelled'].includes(status.stage)) return status;
            return { stage: 'error', error: 'The scan stopped without a result. Retry the scan.' };
        }
        await sleep(750);
    }
}

function buildScanSummary(status) {
    if (!status) return null;
    const found = Number(status.found_count ?? status.count ?? 0);
    const errors = Number(status.error_count || 0);
    const reused = Number(status.cached_reused || 0);
    const rescanned = Number(status.rescanned || 0);
    const embeddedRefined = Number(status.embedded_refined || 0);
    if (found === 0 && errors === 0 && reused === 0 && rescanned === 0 && embeddedRefined === 0) {
        return null;
    }
    return `Found ${found}, errors ${errors}, reused ${reused}, rescanned ${rescanned}, embedded refined ${embeddedRefined}`;
}

async function startScanJob(paths, overlayTitle, forceRefreshMetadata = false) {
    if (activityState.scan.running) return false;
    showOverlay(overlayTitle, 'Discovering files...');
    try {
        activityState.scan.running = true;
        activityState.scan.stage = 'discovering';
        activityState.scan.processed = 0;
        activityState.scan.total = 0;
        activityState.scan.lastSummary = null;
        renderLibrarySetup();
        updateStudioSettings();
        updateActivity();
        const startResponse = await requestJson(`${API_BASE}/scan/start`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                ...(paths ? { paths } : {}),
                force_refresh_metadata: !!forceRefreshMetadata
            }),
            allowStatuses: [409],
            returnMeta: true
        });
        const status = await pollScanStatus(startResponse);
        if (!paths) {
            loadScanSourceHealth();
            loadDashboardSummary();
        }
        activityState.scan.lastSummary = buildScanSummary(status);
        updateActivity();
        if (status.stage === 'error') {
            showStatus(status.error || 'Scan failed', 'error');
            return false;
        }
        if (status.stage === 'cancelled') {
            showStatus('Scan stopped', 'info');
            return true;
        }
        return true;
    } catch (error) {
        console.error('Scan failed:', error);
        showStatus(error?.message || 'Scan failed', 'error');
        return false;
    } finally {
        // Transport errors can end the local scan watcher before a terminal status.
        activityState.scan.running = false;
        renderLibrarySetup();
        updateStudioSettings();
        updateActivity();
        hideOverlay();
        loadLogs();
    }
}

async function scanMedia() {
    const success = await startScanJob(null, 'Scanning Media...', false);
    if (success) {
        await loadMedia();
    }
}

async function deepScanMedia() {
    const success = await startScanJob(null, 'Deep Scanning Media...', true);
    if (success) {
        await loadMedia();
    }
}

async function stopScan() {
    let requested = false;
    try {
        const scanPayload = await requestJson(`${API_BASE}/scan/stop`, { method: 'POST' });
        if (scanPayload?.running) {
            requested = true;
        }

        const automationPayload = await requestJson(`${API_BASE}/automation/stop`, { method: 'POST' });
        if (automationPayload?.running) {
            requested = true;
        }

        const manualDownloadPayload = await requestJson(`${API_BASE}/download/stop`, { method: 'POST' });
        if (manualDownloadPayload?.running) {
            requested = true;
        }

        if (requested) {
            showStatus('Stopping active task...', 'info');
        } else {
            showStatus('No active scan, automation, or download task', 'info');
        }
        if (worklistState.loaded && worklistState.open) {
            loadWorklist({ preserveSelection: true }).catch(() => {});
        }
    } catch (error) {
        console.error('Failed to stop active task:', error);
        showStatus(error?.message || 'Failed to stop active task', 'error');
    }
}

async function downloadSingle(path, candidateToken = null) {
    const pendingToken = beginMediaItemPending(path, 'download');
    activeDownloadCount = 1;
    activityState.download.active = true;
    activityState.download.count = 1;
    updateActivity();
    showOverlay('Downloading Subtitle...', 'Requesting from providers');
    try {
        const result = await downloadManualWithOverwriteFlow([path], candidateToken);
        await loadMedia();
        if (result?.cancelled) {
            showStatus(result.message || 'Download stopped', 'info');
            return;
        }
        const conflictCount = Number(result?.conflict_count || 0);
        const resolved = result?.conflict_resolution_applied;
        if (Array.isArray(resolved?.resolved_video_paths)) {
            resolved.resolved_video_paths.forEach((videoPath) => {
                refreshOpenMediaDetailsIfMatching(videoPath, 'manual-conflict-resolve');
            });
        }
        if (resolved && typeof resolved === 'object') {
            const accepted = Number(resolved.accepted_count || 0);
            const failed = Number(resolved.failed_count || 0);
            if (failed > 0) {
                showStatus(`Applied ${accepted} overwrite decision(s), ${failed} failed`, 'warning');
            } else if (accepted > 0) {
                showStatus(`Applied ${accepted} overwrite decision(s)`, 'success');
            } else {
                showStatus('No overwrite changes applied (all conflicts rejected)', 'info');
            }
        } else if (conflictCount > 0) {
            showStatus(`Skipped ${conflictCount} existing subtitle conflict(s)`, 'warning');
        } else if (candidateToken) {
            showStatus(result.successful ? 'Selected subtitle saved' : 'Candidate unavailable, identical or rejected. Search again.',
                result.successful ? 'success' : 'warning');
        } else if ((result.partial || 0) > 0) {
            showStatus(`Downloaded with partial language coverage for ${result.partial} item(s)`, 'warning');
        }
    } catch (error) {
        console.error('Download failed:', error);
        showStatus(error?.message || 'Download failed', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
        activeDownloadCount = 0;
        activityState.download.active = false;
        activityState.download.count = 0;
        updateActivity();
        hideOverlay();
        loadLogs();
    }
}

async function requestManualDownload(paths, options = {}) {
    const overwriteExisting = options?.overwriteExisting === true;
    const overwritePaths = Array.isArray(options?.overwritePaths) ? options.overwritePaths : [];
    return requestJson(`${API_BASE}/download`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            paths,
            ...(options.missingOnly ? { missing_only: true } : {}),
            overwrite_existing: overwriteExisting,
            overwrite_paths: overwritePaths
        })
    });
}

async function requestManualConflictResolve(sessionId, acceptedConflictIds) {
    return requestJson(`${API_BASE}/download/conflicts/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            session_id: sessionId,
            accepted_conflict_ids: Array.isArray(acceptedConflictIds) ? acceptedConflictIds : []
        })
    });
}

async function downloadManualWithOverwriteFlow(paths, candidateToken = null, missingOnly = false) {
    const firstResult = candidateToken ? await requestJson(API_BASE + '/subtitles/candidates/choose', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: paths[0], token: candidateToken, action: 'download' })
    }) : await requestManualDownload(paths, {
        missingOnly,
        overwriteExisting: false,
        overwritePaths: []
    });

    const conflictCount = Number(firstResult?.conflict_count || 0);
    const conflictResolution = firstResult?.conflict_resolution;
    const conflictRows = Array.isArray(conflictResolution?.conflicts)
        ? conflictResolution.conflicts
        : [];
    const hasConflictResolution = (
        Boolean(conflictResolution?.session_id)
        && conflictCount > 0
        && conflictRows.length > 0
    );
    if (!hasConflictResolution) {
        return firstResult;
    }

    const acceptedConflictIds = await openManualConflictResolutionModal(
        conflictResolution,
        paths.length
    );
    const resolved = await requestManualConflictResolve(
        String(conflictResolution.session_id),
        acceptedConflictIds
    );
    return Object.assign({}, firstResult, {
        conflict_resolution_applied: resolved
    });
}

async function selectFilteredMedia() {
    if (mediaMode !== 'library' || mediaLoadState.stale || mediaSelectionRequest) return;
    const query = mediaPageQuery();
    mediaSelectionRequest = query;
    updateMediaSelection();
    try {
        const { paths } = await requestMedia('paths', { ...query, purpose: 'filtered' });
        if (mediaSelectionRequest === query) paths.forEach(path => selectedMediaPaths.add(path));
    } catch (error) {
        if (mediaSelectionRequest === query) showStatus(error?.message || 'Failed to select matching media', 'error');
    } finally {
        if (mediaSelectionRequest === query) {
            mediaSelectionRequest = null;
            updateMediaSelection();
        }
    }
}

async function downloadAll() {
    let missingFiles;
    try {
        const { paths } = await requestMedia('paths', { purpose: 'missing' });
        missingFiles = paths;
    } catch (error) {
        showStatus(error?.message || 'Failed to load missing subtitles', 'error');
        return;
    }
    if (missingFiles.length === 0) {
        showStatus('No missing subtitles found', 'info');
        return;
    }
    return downloadMediaBatch(missingFiles);
}

function mediaSelectionSummary() {
    const hidden = Math.max(0, hiddenMediaCount);
    return `${selectedMediaPaths.size} selected` + (hidden ? ` (${hidden} hidden by filters)` : '');
}

function updateMediaSelection() {
    document.getElementById('media-selection-count').textContent = mediaSelectionSummary();
    document.getElementById('media-select-filtered').disabled = mediaLoadState.stale || !mediaLoadState.total || !!mediaSelectionRequest;
    document.getElementById('media-clear-selection').disabled = !selectedMediaPaths.size;
    document.getElementById('media-download-selected').disabled = mediaLoadState.stale || !!mediaSelectionRequest || !selectedMediaPaths.size || activityState.download.active;
    document.getElementById('media-list').querySelectorAll('[data-action="media-select"]').forEach(input => {
        input.checked = selectedMediaPaths.has(input.dataset.path);
    });
}

async function downloadMediaBatch(paths, selected = false) {
    if (!paths.length || (selected && (activityState.download.active || mediaLoadState.stale || mediaSelectionRequest))) return;
    const confirmed = await confirmAction(selected ? 'Download Selected Subtitles' : 'Download All Subtitles', {
        body: selected ? `Start subtitle download for ${mediaSelectionSummary()}?`
            : `Start subtitle download for ${paths.length} media item(s)?`,
        confirmLabel: 'Start Download',
        confirmButtonClass: 'btn-primary'
    });
    if (!confirmed) {
        return;
    }

    if (selected && paths.some(path => !selectedMediaPaths.has(path))) {
        showStatus('Selection changed. Review the selected files and try again.', 'warning');
        return;
    }
    activeDownloadCount = paths.length;
    activityState.download.active = true;
    const pendingTokens = beginMediaItemsPending(paths, 'download');
    activityState.download.count = activeDownloadCount;
    updateActivity();
    showOverlay('Downloading Subtitles...', `Processing ${paths.length} files`);
    try {
        const result = await downloadManualWithOverwriteFlow(paths, null, !selected);
        if (selected && !result?.cancelled) {
            paths.forEach(path => selectedMediaPaths.delete(path));
            hiddenMediaCount = 0;
        }
        await loadMedia();
        if (result?.cancelled) {
            showStatus(result.message || 'Download stopped', 'info');
            return;
        }
        const conflictCount = Number(result?.conflict_count || 0);
        const resolved = result?.conflict_resolution_applied;
        if (Array.isArray(resolved?.resolved_video_paths)) {
            resolved.resolved_video_paths.forEach((videoPath) => {
                refreshOpenMediaDetailsIfMatching(videoPath, 'manual-conflict-resolve');
            });
        }
        if (resolved && typeof resolved === 'object') {
            const accepted = Number(resolved.accepted_count || 0);
            const failed = Number(resolved.failed_count || 0);
            if (failed > 0) {
                showStatus(`Applied ${accepted} overwrite decision(s), ${failed} failed`, 'warning');
            } else if (accepted > 0) {
                showStatus(`Applied ${accepted} overwrite decision(s)`, 'success');
            } else {
                showStatus('No overwrite changes applied (all conflicts rejected)', 'info');
            }
        } else if (conflictCount > 0) {
            showStatus(`Skipped ${conflictCount} existing subtitle conflict(s)`, 'warning');
        } else if ((result.partial || 0) > 0) {
            showStatus(`Downloaded with partial language coverage for ${result.partial} item(s)`, 'warning');
        } else if (selected) {
            showStatus(`Selected download finished. Successful: ${result.successful || 0}. Failed: ${result.failed || 0}.`,
                result.failed ? 'warning' : 'success');
        }
    } catch (error) {
        console.error('Bulk download failed:', error);
        showStatus(error?.message || 'Bulk download failed', 'error');
    } finally {
        finishMediaItemsPending(pendingTokens);
        activeDownloadCount = 0;
        activityState.download.active = false;
        activityState.download.count = 0;
        updateActivity();
        hideOverlay();
        loadLogs();
    }
}

async function scanSpecificFiles(paths) {
    const success = await startScanJob(paths, 'Rescanning Media...', true);
    if (success) {
        await loadMedia();
        return true;
    }
    return false;
}

async function triggerAutomationScan() {
    try {
        await requestJson(`${API_BASE}/automation/scan/trigger`, { method: 'POST' });
        await checkBackgroundStatus({ afterMutation: true });
        refreshLogsAfterAutomationTrigger();
    } catch (error) {
        console.error('Trigger failed:', error);
        showStatus(error?.message || 'Failed to trigger automation scan', 'error');
    }
}

async function previewNextRun() {
    const button = document.getElementById('preview-next-run');
    const output = document.getElementById('download-preview');
    const baseline = settingsBaseline;
    button.disabled = true;
    output.textContent = 'Checking the download queue…';
    try {
        const preview = await requestJson(`${API_BASE}/automation/download/preview`, { cache: 'no-store' });
        if (baseline !== settingsBaseline) return;
        const { items, skipped, limit, requested_languages, eligible_count } = preview;
        const reasons = {
            run_limit: 'over the run limit', blocked_age: 'above the release age limit',
            blocked_backoff: 'waiting to retry', retired: 'retired',
            outside_queue: 'outside the queue (covered, ignored or excluded by policy)'
        };
        const skippedCounts = Object.keys(reasons).filter(key => skipped[key])
            .map(key => `${skipped[key]} ${reasons[key]}`);
        const lines = [
            `Estimate · ${items.length} of ${eligible_count} eligible · saved limit ${limit} · languages ${requested_languages.join(', ') || 'none'}`,
            `Skipped · ${skippedCounts.join(' · ') || 'none'}`
        ];
        if (!items.length) lines.push('No downloads are currently eligible.');
        items.forEach(({ path, languages, upgrade_languages }, i) => {
            const upgrade = upgrade_languages.length ? ` · possible upgrade for ${upgrade_languages.join(', ')}` : '';
            lines.push(`${i + 1}. ${path} · ${languages.join(', ')}${upgrade}`);
        });
        output.textContent = lines.join('\n');
    } catch (error) {
        if (baseline === settingsBaseline) output.textContent = error?.message || 'Could not preview the next run.';
    } finally {
        button.disabled = false;
    }
}

async function triggerAutomationDownload() {
    try {
        await requestJson(`${API_BASE}/automation/download/trigger`, { method: 'POST' });
        await checkBackgroundStatus({ afterMutation: true });
        refreshLogsAfterAutomationTrigger();
    } catch (error) {
        console.error('Trigger failed:', error);
        showStatus(error?.message || 'Failed to trigger automation download', 'error');
    }
}

function refreshLogsAfterAutomationTrigger() {
    loadLogs({ force: true }).catch(() => {});
    setTimeout(() => {
        loadLogs({ force: true }).catch(() => {});
    }, 1000);
    setTimeout(() => {
        loadLogs({ force: true }).catch(() => {});
    }, 3000);
}

function toNonNegativeInteger(value) {
    const parsed = Number(value);
    if (!Number.isFinite(parsed) || parsed < 0) return 0;
    return Math.floor(parsed);
}

function normalizeQueueCounters(summary) {
    const source = summary && typeof summary === 'object' ? summary : {};
    return {
        eligible_now_count: toNonNegativeInteger(source.eligible_now_count),
        blocked_backoff_count: toNonNegativeInteger(source.blocked_backoff_count),
        blocked_age_count: toNonNegativeInteger(source.blocked_age_count),
        retired_count: toNonNegativeInteger(source.retired_count),
        pending_total_count: toNonNegativeInteger(source.pending_total_count),
    };
}

function resolveAutomationQueueSummary(status) {
    const queueSummary = status?.download?.queue_summary && typeof status.download.queue_summary === 'object'
        ? status.download.queue_summary
        : {};
    const hasDomainShape = !!queueSummary.missing_backlog || !!queueSummary.upgrade_candidates;
    if (hasDomainShape) {
        const missing = normalizeQueueCounters(queueSummary.missing_backlog);
        const upgrade = normalizeQueueCounters(queueSummary.upgrade_candidates);
        const hasCombined = Object.prototype.hasOwnProperty.call(queueSummary, 'combined_pending_total_count');
        const combined = hasCombined
            ? toNonNegativeInteger(queueSummary.combined_pending_total_count)
            : (missing.pending_total_count + upgrade.pending_total_count);
        return { missing, upgrade, combined };
    }

    // Backward compatibility with older flat payload.
    const legacy = normalizeQueueCounters(queueSummary);
    return {
        missing: legacy,
        upgrade: normalizeQueueCounters({}),
        combined: legacy.pending_total_count,
    };
}

function updateAutomationQueueStats(status) {
    const resolved = resolveAutomationQueueSummary(status);
    const missing = resolved.missing;
    const upgrade = resolved.upgrade;

    const valueMap = {
        'stats-queue-missing-eligible': missing.eligible_now_count,
        'stats-queue-missing-blocked-backoff': missing.blocked_backoff_count,
        'stats-queue-missing-blocked-age': missing.blocked_age_count,
        'stats-queue-missing-retired': missing.retired_count,
        'stats-queue-missing-pending-total': missing.pending_total_count,
        'stats-queue-upgrade-eligible': upgrade.eligible_now_count,
        'stats-queue-upgrade-blocked-backoff': upgrade.blocked_backoff_count,
        'stats-queue-upgrade-blocked-age': upgrade.blocked_age_count,
        'stats-queue-upgrade-retired': upgrade.retired_count,
        'stats-queue-upgrade-pending-total': upgrade.pending_total_count,
        'stats-queue-combined-pending-total': resolved.combined,
    };
    Object.entries(valueMap).forEach(([id, value]) => {
        const el = document.getElementById(id);
        if (el) {
            el.textContent = String(value);
        }
    });
}

function updateWorklistSummaryBadges(summary) {
    if (worklistState.detailHeadingsOwned) return;
    const missing = toNonNegativeInteger(summary?.missing);
    const upgrades = worklistState.includeUpgrades ? toNonNegativeInteger(summary?.upgrade) : 0;
    const total = missing + upgrades;
    const totalBadge = document.getElementById('worklist-total-badge');
    const missingBadge = document.getElementById('worklist-missing-badge');
    const upgradeBadge = document.getElementById('worklist-upgrade-badge');
    if (totalBadge) totalBadge.textContent = `${total} subtitle target${total === 1 ? '' : 's'}`;
    if (missingBadge) missingBadge.textContent = `Missing ${missing}`;
    if (upgradeBadge) upgradeBadge.textContent = `Upgrades ${upgrades}`;
}

function updateDashboardSummaryStatus() {
    const status = document.getElementById('dashboard-summary-status');
    if (!status) return;
    const payload = dashboardSummaryState.payload;
    if (!payload) {
        status.textContent = dashboardSummaryState.error
            ? 'Cached counts unavailable; retrying.'
            : 'Loading cached counts…';
        return;
    }
    if (dashboardSummaryState.error) {
        status.textContent = 'Refresh failed, showing last update.';
    } else if (payload.stale) {
        status.textContent = 'Cached counts are stale.';
    } else {
        status.textContent = '';
    }
}

function summaryCounts(payload) {
    return JSON.stringify([payload?.library, payload?.queue, payload?.worklist]);
}

function loadDashboardSummary() {
    if (dashboardSummaryState.inFlight) return dashboardSummaryState.inFlight;
    dashboardSummaryState.loading = true;
    const request = requestJson(`${API_BASE}/dashboard/summary`, { cache: 'no-store' })
        .then((payload) => {
            if (!payload || typeof payload !== 'object') throw new Error('Invalid dashboard summary response');
            const previous = dashboardSummaryState.payload;
            const stable = !dashboardBusy() && !automationStatusTracker.failed
                && !dashboardSummaryState.error && !payload.stale && previous && !previous.stale
                && summaryCounts(payload) === summaryCounts(previous);
            dashboardSummaryState.unchanged = stable ? dashboardSummaryState.unchanged + 1 : 0;
            dashboardSummaryState.payload = payload;
            if (!payload.stale) librarySetup.total = payload.library?.total;
            dashboardSummaryState.error = '';
            updateStats();
            updateAutomationQueueStats({ download: { queue_summary: payload.queue } });
            updateWorklistSummaryBadges(payload.worklist);
            updateMobileLiteStats();
            updateDashboardSummaryStatus();
            return true;
        })
        .catch((error) => {
            dashboardSummaryState.unchanged = 0;
            dashboardSummaryState.error = error?.message || 'Dashboard summary unavailable';
            updateStats();
            updateDashboardSummaryStatus();
            return false;
        })
        .finally(() => {
            renderLibrarySetup();
            if (dashboardSummaryInterval && shouldPollDashboardSummary()) syncSummaryInterval();
            dashboardSummaryState.loading = false;
            dashboardSummaryState.inFlight = null;
            if (!dashboardSummaryState.preloadsStarted) startDashboardPreloadsAfterPaint();
        });
    dashboardSummaryState.inFlight = request;
    return request;
}

function checkBackgroundStatus(options = {}) {
    if (options.afterMutation) wakeDashboardSummary();
    return runCoalescedRefresh(automationStatusRequests, 'automation', options, fetchBackgroundStatus);
}

async function fetchBackgroundStatus() {
    try {
        const status = await requestJson(`${API_BASE}/automation/status`, { cache: 'no-store' });
        const previousScan = librarySetup.scan;
        librarySetup.scan = status.library_scan;
        if (!activityState.scan.running && previousScan && status.library_scan?.last_run !== previousScan.last_run) {
            loadScanSourceHealth();
        }
        renderLibrarySetup();
        automationStatusTracker.failed = false;
        if (status?.download?.queue_summary_stale) wakeDashboardSummary();

        const scanEnabledBadgeEl = document.getElementById('stats-scan-enabled-badge');
        const downloadEnabledBadgeEl = document.getElementById('stats-download-enabled-badge');
        const scanRuntimeEl = document.getElementById('stats-scan-runtime');
        const downloadRuntimeEl = document.getElementById('stats-download-runtime');
        const scanStatusEl = document.getElementById('stats-scan-status');
        const downloadStatusEl = document.getElementById('stats-download-status');
        const lastScanRunEl = document.getElementById('stats-last-scan-run');
        const lastDownloadRunEl = document.getElementById('stats-last-download-run');

        const scanEnabled = typeof status?.scan?.enabled === 'boolean'
            ? status.scan.enabled
            : !!currentSettings?.automation_scan_enabled;
        const downloadEnabled = typeof status?.download?.enabled === 'boolean'
            ? status.download.enabled
            : !!currentSettings?.automation_download_enabled;
        setScheduleTooltip('automation-scan-schedule', buildScheduleTooltipLines('Scan', scanEnabled, status?.scan?.next_runs));
        setScheduleTooltip('automation-download-schedule', buildScheduleTooltipLines('Download', downloadEnabled, status?.download?.next_runs));
        const scanRunning = !!status?.scan?.running;
        const downloadRunning = !!status?.download?.running;
        const scanLastRun = status?.scan?.last_run || null;
        const downloadLastRun = status?.download?.last_run || null;
        const previousScanRunning = !!automationStatusTracker.scan.running;
        const previousDownloadRunning = !!automationStatusTracker.download.running;
        const previousScanLastRun = automationStatusTracker.scan.lastRun;
        const previousDownloadLastRun = automationStatusTracker.download.lastRun;
        if (scanEnabledBadgeEl) {
            scanEnabledBadgeEl.textContent = scanEnabled ? 'Enabled' : 'Disabled';
            scanEnabledBadgeEl.className = `badge automation-inline-badge ${scanEnabled ? 'badge-success' : 'badge-warning'}`;
        }
        if (downloadEnabledBadgeEl) {
            downloadEnabledBadgeEl.textContent = downloadEnabled ? 'Enabled' : 'Disabled';
            downloadEnabledBadgeEl.className = `badge automation-inline-badge ${downloadEnabled ? 'badge-success' : 'badge-warning'}`;
        }
        if (scanRuntimeEl) {
            scanRuntimeEl.textContent = `Scan: ${scanRunning ? 'Running...' : 'Idle'}`;
            scanRuntimeEl.classList.toggle('text-accent-primary', scanRunning);
        } else if (scanStatusEl) {
            scanStatusEl.textContent = `Scan: ${scanRunning ? 'Running...' : 'Idle'}`;
            scanStatusEl.classList.toggle('text-accent-primary', scanRunning);
        }
        if (downloadRuntimeEl) {
            downloadRuntimeEl.textContent = `Download: ${downloadRunning ? 'Running...' : 'Idle'}`;
            downloadRuntimeEl.classList.toggle('text-accent-primary', downloadRunning);
        } else if (downloadStatusEl) {
            downloadStatusEl.textContent = `Download: ${downloadRunning ? 'Running...' : 'Idle'}`;
            downloadStatusEl.classList.toggle('text-accent-primary', downloadRunning);
        }
        if (lastScanRunEl) {
            lastScanRunEl.textContent = `Last Scan: ${scanLastRun ? formatDate(scanLastRun) : 'Never'}`;
        }
        if (lastDownloadRunEl) {
            lastDownloadRunEl.textContent = `Last Download: ${downloadLastRun ? formatDate(downloadLastRun) : 'Never'}`;
        }

        activityState.auto.running = scanRunning || downloadRunning;
        updateActivity();

        const scanCompleted = (previousScanRunning && !scanRunning)
            || (!!scanLastRun && scanLastRun !== previousScanLastRun && !scanRunning);
        const downloadCompleted = (previousDownloadRunning && !downloadRunning)
            || (!!downloadLastRun && downloadLastRun !== previousDownloadLastRun && !downloadRunning);
        if (scanCompleted || downloadCompleted) {
            if (dashboardSummaryState.preloadReleased) {
                refreshMediaAfterAutomationCompletion();
            }
        }

        automationStatusTracker.scan.running = scanRunning;
        automationStatusTracker.scan.lastRun = scanLastRun;
        automationStatusTracker.download.running = downloadRunning;
        automationStatusTracker.download.lastRun = downloadLastRun;
    } catch (error) {
        automationStatusTracker.failed = true;
        wakeDashboardSummary();
        setScheduleTooltip('automation-scan-schedule', ['Schedule preview unavailable right now.']);
        setScheduleTooltip('automation-download-schedule', ['Schedule preview unavailable right now.']);
        console.error('Status check failed:', error);
        showStatus(error?.message || 'Failed to load automation status', 'error');
    }
}

async function refreshMediaAfterAutomationCompletion() {
    try {
        await loadMedia();
    } catch (error) {
        console.error('Failed to refresh media after automation completion:', error);
        showStatus(error?.message || 'Failed to refresh media after automation completion', 'error');
    }
}

function setScheduleTooltip(inputId, lines) {
    const input = document.getElementById(inputId);
    if (!input) return;
    input.title = (lines || []).join('\n').trim();
}

function buildScheduleTooltipLines(label, enabled, nextRuns) {
    if (!enabled) {
        return [`${label} automation is disabled.`];
    }
    const runs = Array.isArray(nextRuns) ? nextRuns.filter(Boolean) : [];
    if (!runs.length) {
        return [
            `${label} automation has no upcoming runs.`,
            'Save settings to apply schedule changes.'
        ];
    }
    const lines = [`${label} next scheduled runs:`];
    runs.slice(0, 5).forEach((run, index) => {
        lines.push(`${index + 1}. ${formatDateMinutes(run)}`);
    });
    return lines;
}

function getActiveLogDomains() {
    return logsFeatureState?.selectedDomains?.() || (Array.isArray(logFilterState.domains) ? logFilterState.domains : [...LOG_DOMAINS]);
}

function applyClientSideLogFilters(logs, queryText = null) {
    const selectedDomainSet = new Set(getActiveLogDomains());
    const domainFilteredLogs = selectedDomainSet.size && selectedDomainSet.size < LOG_DOMAINS.length
        ? logs.filter((entry) => selectedDomainSet.has(String(entry.domain || '').toLowerCase()))
        : logs;
    const queryTokens = tokenizeLogQuery(queryText == null ? logFilterState.query : queryText);
    const filteredLogs = queryTokens.length
        ? domainFilteredLogs.filter((entry) => matchesLogQuery(entry, queryTokens))
        : domainFilteredLogs;
    return { filteredLogs, queryTokens };
}

function setLogDownloadRedaction(enabled) {
    document.getElementById('log-viewer-redact').checked = enabled;
    document.getElementById('log-history-viewer-redact').checked = enabled;
    document.querySelectorAll('a[download][href^="/api/logs/download"]').forEach(link => {
        link.href = `${API_BASE}/logs/download?redact=${enabled}`;
    });
}

async function downloadLogs(button) {
    const entries = logDownloadEntries.get(button);
    if (!entries?.length) return;
    const redact = document.getElementById('log-viewer-redact').checked;
    let lines;
    if (redact) {
        try {
            const text = await requestJson(`${API_BASE}/logs/download/shown`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(entries),
                responseType: 'text'
            });
            if (!text) throw new Error();
            lines = [text];
        } catch {
            showStatus('Redacted download failed. Refresh the logs and try again.', 'error');
            return;
        }
    } else {
        lines = entries.map(log => {
            const timestamp = log.timestamp_iso || log.timestamp || '';
            return `[${timestamp}] ${log.level} [${log.domain}] ${log.message}\n`;
        });
    }
    const url = URL.createObjectURL(new Blob(lines, { type: 'text/plain;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `subtitlemanager-logs-${redact ? 'redacted-' : ''}${new Date().toISOString().replace(/[:.]/g, '-')}.txt`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderLogEntries(viewer, logs, emptyMessage = 'No logs available.') {
    const fragment = document.createDocumentFragment();
    const entries = (logs || []).filter(log => log.message && log.message.trim() !== '');
    const download = document.getElementById(`${viewer.id}-download`);
    download.disabled = !entries.length;
    logDownloadEntries.set(download, entries);
    if (!entries.length) {
        const empty = document.createElement('div');
        empty.className = 'log-entry';
        empty.textContent = emptyMessage;
        viewer.replaceChildren(empty);
        return;
    }

    entries.forEach((log) => {
        const rawLevel = String(log.level || '').trim().toUpperCase();
        const level = LOG_DISPLAY_LEVELS.includes(rawLevel) ? rawLevel : 'INFO';
        const domain = String(log.domain || '').trim().toLowerCase();
        const domainClass = domain.replace(/[^a-z0-9_-]/g, '');
        const entry = document.createElement('div');
        entry.className = `log-entry log-${level}`;
        const time = document.createElement('span');
        time.className = 'log-time';
        time.textContent = `[${formatLogTimestamp(log.timestamp_iso || log.timestamp)}]`;
        const levelEl = document.createElement('span');
        levelEl.className = 'log-level';
        levelEl.textContent = level;
        const message = document.createElement('span');
        message.className = 'log-msg';
        if (domain) {
            const domainEl = document.createElement('span');
            domainEl.className = `log-domain-text log-domain-${domainClass}`;
            domainEl.textContent = `[${domain}]`;
            message.appendChild(domainEl);
        }
        message.appendChild(document.createTextNode(String(log.message || '')));
        entry.append(time, levelEl, message);
        fragment.appendChild(entry);
    });
    viewer.replaceChildren(fragment);
}

function getSelectedHistoryFileIds() {
    return logsFeatureState?.selectedHistoryFileIds?.()
        || (Array.isArray(logHistoryState.loadedFileIds) && logHistoryState.loadedFileIds.length
            ? Array.from(new Set(logHistoryState.loadedFileIds))
            : ['app.log']);
}

async function loadLogHistoryFilesManifest() {
    const payload = await requestJson(`${API_BASE}/logs/files`, { cache: 'no-store' });
    logsFeatureState?.setAvailableFiles?.(payload.files);
    renderLogHistoryFiles();
}

function renderLogHistoryFiles() {
    const container = document.getElementById('log-history-files');
    const retainedEl = document.getElementById('log-history-retained-size');
    if (!container) return;

    const totalBytes = (logHistoryState.availableFiles || []).reduce((sum, file) => sum + Number(file.size_bytes || 0), 0);
    if (retainedEl) {
        retainedEl.textContent = totalBytes > 0 ? `Retained: ${formatBytes(totalBytes)}` : 'Retained: 0 B';
    }

    if (!Array.isArray(logHistoryState.availableFiles) || logHistoryState.availableFiles.length === 0) {
        container.innerHTML = '<div class="text-secondary small">No retained log files found.</div>';
        return;
    }

    const loadedSet = new Set(getSelectedHistoryFileIds());
    container.innerHTML = logHistoryState.availableFiles.map((file, fileIndex) => {
        const fileId = String(file.id || '');
        const isLoaded = loadedSet.has(fileId);
        const kindLabel = String(file.kind || '') === 'current' ? 'Current' : 'Rotated';
        const sizeText = formatBytes(Number(file.size_bytes || 0));
        const modifiedText = file.modified_at ? formatDateMinutes(file.modified_at) : 'Unknown';
        const entryCount = Number(file.entry_count || 0);
        const actionHtml = isLoaded
            ? '<span class="badge badge-success" title="Included in expanded history scope. Older entries from this file are fetched as you scroll upward.">Included</span>'
            : `<button class="btn btn-secondary btn-sm" data-action="load-log-history-file" data-row-index="${fileIndex}" title="Include this file in expanded history scope">Include</button>`;
        return `<div class="log-history-file-row" data-row-index="${fileIndex}">
            <div class="log-history-file-meta">
                <div class="log-history-file-name" data-field="file-name"></div>
                <div class="log-history-file-details" data-field="file-details"></div>
            </div>
            <div class="log-history-file-action">${actionHtml}</div>
        </div>`;
    }).join('');
    container.querySelectorAll('.log-history-file-row[data-row-index]').forEach((row) => {
        const index = Number(row.dataset.rowIndex);
        const file = logHistoryState.availableFiles[index];
        if (!file) return;
        const nameEl = row.querySelector('[data-field="file-name"]');
        if (nameEl) nameEl.textContent = String(file.name || file.id || '');
        const detailsEl = row.querySelector('[data-field="file-details"]');
        if (detailsEl) {
            const kindLabel = String(file.kind || '') === 'current' ? 'Current' : 'Rotated';
            const sizeText = formatBytes(Number(file.size_bytes || 0));
            const modifiedText = file.modified_at ? formatDateMinutes(file.modified_at) : 'Unknown';
            detailsEl.textContent = `${kindLabel} - ${sizeText} - ${Number(file.entry_count || 0)} entries - ${modifiedText}`;
        }
    });
    container.querySelectorAll('[data-action="load-log-history-file"][data-row-index]').forEach((element) => {
        const file = logHistoryState.availableFiles[Number(element.dataset.rowIndex)];
        if (file) element.dataset.fileId = String(file.id || '');
    });
}

function renderLogHistoryViewer() {
    const viewer = document.getElementById('log-history-viewer');
    const statusEl = document.getElementById('log-history-status');
    const searchStatusEl = document.getElementById('log-history-search-status');
    const loaderEl = document.getElementById('log-history-loader');
    if (!viewer) return;
    const selectedDomains = getActiveLogDomains();

    if (selectedDomains.length === 0) {
        renderLogEntries(viewer, [], 'No log sources selected.');
        if (statusEl) {
            statusEl.textContent = `0 loaded - ${getSelectedHistoryFileIds().length} files`;
        }
        if (searchStatusEl) {
            searchStatusEl.textContent = 'No log sources selected.';
        }
        if (loaderEl) loaderEl.textContent = '';
        return;
    }

    const { filteredLogs, queryTokens } = applyClientSideLogFilters(logHistoryState.entries || [], getHistoryQueryForRendering());
    const emptyMessage = logHistoryState.backendSearchActive
        ? 'No logs match current search in included files.'
        : (queryTokens.length ? 'No logs match current search.' : 'No logs loaded.');
    renderLogEntries(viewer, filteredLogs, emptyMessage);
    viewer.classList.toggle('no-wrap', !logWrapEnabled);

    if (statusEl) {
        const loadedCount = Array.isArray(logHistoryState.entries) ? logHistoryState.entries.length : 0;
        const fileCount = getSelectedHistoryFileIds().length;
        statusEl.textContent = `${loadedCount} loaded - ${fileCount} file${fileCount === 1 ? '' : 's'}`;
    }
    if (searchStatusEl) {
        if (logHistoryState.backendSearchActive) {
            const fileCount = Number(logHistoryState.searchScopeFileCount || getSelectedHistoryFileIds().length || 0);
            const totalMatchCount = Number.isFinite(Number(logHistoryState.totalMatchCount))
                ? Number(logHistoryState.totalMatchCount)
                : 0;
            const lineLabel = totalMatchCount === 1 ? 'matching line' : 'matching lines';
            searchStatusEl.textContent = logHistoryState.searchInFlight
                ? `Searching ${fileCount} included file${fileCount === 1 ? '' : 's'}...`
                : `Backend search active in ${fileCount} included file${fileCount === 1 ? '' : 's'} - ${totalMatchCount} ${lineLabel}.`;
        } else {
            const fileCount = getSelectedHistoryFileIds().length;
            searchStatusEl.textContent = `Browsing included history - ${fileCount} file${fileCount === 1 ? '' : 's'}.`;
        }
    }
    if (loaderEl) {
        if (logHistoryState.loadingOlder) {
            loaderEl.textContent = logHistoryState.backendSearchActive ? 'Loading older matches...' : 'Loading older logs...';
        } else if (!logHistoryState.hasMore && (logHistoryState.entries || []).length > 0) {
            loaderEl.textContent = logHistoryState.backendSearchActive ? 'Start of matching results reached.' : 'Start of retained history reached.';
        } else {
            loaderEl.textContent = '';
        }
    }
}

async function loadLogHistoryPage(options = {}) {
    const reset = options?.reset === true;
    const preserveScroll = options?.preserveScroll === true;
    const viewer = document.getElementById('log-history-viewer');
    if (!viewer || logHistoryState.loadingOlder) return;
    if (!reset && !logHistoryState.hasMore) return;
    if (getActiveLogDomains().length === 0) {
        logsFeatureState?.clearHistoryForNoDomains?.();
        renderLogHistoryViewer();
        return;
    }

    if (!logsFeatureState?.beginHistoryPage?.({ reset })) return;
    renderLogHistoryViewer();

    const previousHeight = viewer.scrollHeight;
    const previousTop = viewer.scrollTop;

    try {
        const selectedDomains = getActiveLogDomains();
        const loadedFileIds = getSelectedHistoryFileIds();
        const params = logsFeatureState.buildHistoryQuery({
            selectedDomains,
            allDomains: LOG_DOMAINS,
            loadedFileIds,
            reset
        });

        const payload = await requestJson(`${API_BASE}/logs/history?${params.toString()}`, { cache: 'no-store' });
        logsFeatureState.mergeHistoryPage(payload, { reset, loadedFileIds });
        renderLogHistoryFiles();
        renderLogHistoryViewer();

        if (reset) {
            requestAnimationFrame(() => {
                viewer.scrollTop = viewer.scrollHeight;
            });
        } else if (preserveScroll) {
            requestAnimationFrame(() => {
                const newHeight = viewer.scrollHeight;
                viewer.scrollTop = Math.max(0, newHeight - previousHeight + previousTop);
            });
        }
    } catch (error) {
        console.error('Failed to load log history:', error);
        showStatus(error?.message || 'Failed to load expanded log history', 'error');
    } finally {
        logsFeatureState.finishHistoryPage();
        renderLogHistoryViewer();
    }
}

async function refreshLatestLogHistory() {
    if (!logHistoryState.open) return;
    await loadLogHistoryPage({ reset: true });
}

async function loadOlderLogHistory() {
    if (!logHistoryState.open) return;
    await loadLogHistoryPage({ preserveScroll: true });
}

async function loadLogHistoryFile(fileId) {
    const token = String(fileId || '').trim();
    if (!token) return;
    if (!getSelectedHistoryFileIds().includes(token)) {
        logsFeatureState?.includeHistoryFile?.(token);
    }
    renderLogHistoryFiles();
    if (logHistoryState.backendSearchActive) {
        await refreshLatestLogHistory();
    }
}

async function loadAllLogHistoryFiles() {
    const allFileIds = (logHistoryState.availableFiles || []).map((file) => String(file.id || '')).filter(Boolean);
    if (!allFileIds.length) return;
    logsFeatureState?.setHistoryLoadedFiles?.(allFileIds);
    renderLogHistoryFiles();
    if (logHistoryState.backendSearchActive) {
        await refreshLatestLogHistory();
    }
}

function jumpToNewestLogHistory() {
    const viewer = document.getElementById('log-history-viewer');
    if (!viewer) return;
    viewer.scrollTop = viewer.scrollHeight;
}

function onLogHistoryViewerScroll() {
    const viewer = document.getElementById('log-history-viewer');
    if (!viewer || !logHistoryState.open) return;
    if (viewer.scrollTop <= 120) {
        loadOlderLogHistory().catch(() => {});
    }
}

async function submitLogHistoryBackendSearch() {
    const pendingQuery = String(logFilterState.query || '');
    logsFeatureState?.beginBackendSearch?.(pendingQuery, getSelectedHistoryFileIds().length);
    renderLogHistoryViewer();
    if (logHistoryState.open) {
        await refreshLatestLogHistory();
    }
}

async function clearLogHistoryBackendSearch() {
    logsFeatureState?.clearBackendSearch?.();
    logsFeatureState?.setFilterQuery?.('');
    saveLogFilterState();
    syncLogFilterControls();
    updateLogQueryClearButton();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        await refreshLatestLogHistory();
        const queryInput = document.getElementById('log-history-query');
        if (queryInput) queryInput.focus();
    }
}

const STATUS_BAR_BASE_Z_INDEX = 2000;
const STATUS_OVERLAY_BASE_Z_INDEX = 1000;
const NOTIFICATION_Z_GAP = 40;
let statusBarHideTimer = null;
let statusBarMessageSeq = 0;

function getTopVisibleModalOverlay() {
    return window.subtitleManagerModalManager?.getTopVisibleOverlay?.() || null;
}

function getNotificationZIndex(baseZIndex) {
    const topModal = getTopVisibleModalOverlay();
    if (!topModal) {
        return baseZIndex;
    }
    return (window.subtitleManagerModalManager?.getModalZIndex?.(topModal) || 2000) + NOTIFICATION_Z_GAP;
}

function applyNotificationLayering(el, baseZIndex) {
    if (!el) return;
    const computed = getNotificationZIndex(baseZIndex);
    if (!Number.isFinite(computed)) return;
    el.style.zIndex = String(computed);
}

function refreshNotificationLayering() {
    const bar = document.getElementById('status-bar');
    if (bar && bar.classList.contains('active')) {
        applyNotificationLayering(bar, STATUS_BAR_BASE_Z_INDEX);
    }

    const overlay = document.getElementById('status-overlay');
    if (overlay && !overlay.classList.contains('hidden')) {
        applyNotificationLayering(overlay, STATUS_OVERLAY_BASE_Z_INDEX);
    }
}

function clearStatusBarHideTimer() {
    if (statusBarHideTimer !== null) {
        window.clearTimeout(statusBarHideTimer);
        statusBarHideTimer = null;
    }
}

function hideStatusBar() {
    const bar = document.getElementById('status-bar');
    if (!bar) return;
    bar.classList.remove('active');
    bar.style.removeProperty('z-index');
}

function openModalOverlay(modalEl) {
    if (window.subtitleManagerModalManager) {
        window.subtitleManagerModalManager.open(modalEl);
        refreshNotificationLayering();
        return;
    }
    if (modalEl) {
        modalEl.classList.remove('hidden');
        modalEl.setAttribute('aria-hidden', 'false');
        modalEl.setAttribute('aria-modal', 'true');
        document.body.classList.add('modal-open');
    }
}

function closeModalOverlay(modalEl) {
    if (window.subtitleManagerModalManager) {
        window.subtitleManagerModalManager.close(modalEl);
        refreshNotificationLayering();
        return;
    }
    if (modalEl) {
        modalEl.classList.add('hidden');
        modalEl.setAttribute('aria-hidden', 'true');
        modalEl.removeAttribute('aria-modal');
        if (!document.querySelector('.modal-overlay:not(.hidden)')) {
            document.body.classList.remove('modal-open');
        }
    }
}

async function openLogHistoryModal() {
    const modal = document.getElementById('log-history-modal');
    if (!modal || logHistoryState.open) return;
    logsFeatureState?.resetHistoryForOpen?.(logFilterState.query || '');
    renderLogHistoryViewer();
    syncLogFilterControls();
    openModalOverlay(modal);
    try {
        await loadLogHistoryFilesManifest();
        const availableIds = (logHistoryState.availableFiles || []).map((file) => String(file.id || '')).filter(Boolean);
        if (!availableIds.includes('app.log') && availableIds.length) {
            logsFeatureState?.setHistoryLoadedFiles?.([availableIds[availableIds.length - 1]]);
        }
        await refreshLatestLogHistory();
    } catch (error) {
        console.error('Failed to open log history modal:', error);
        showStatus(error?.message || 'Failed to open expanded log history', 'error');
    }
}

function closeLogHistoryModal() {
    const modal = document.getElementById('log-history-modal');
    if (!modal) return;
    closeModalOverlay(modal);
    logsFeatureState?.setHistoryOpen?.(false);
}

async function loadLogs(options = {}) {
    if (!shouldPollLogs()) return;
    const force = options?.force === true;
    if (logRequestInFlight) {
        if (force) logRefreshPending = true;
        return;
    }
    const viewer = document.getElementById('log-viewer');
    const isReading = () => {
        const selection = window.getSelection?.();
        return viewer.matches?.(':hover') || (selection?.toString() && viewer.contains(selection.anchorNode));
    };
    if (!viewer || (!force && isReading())) return;
    logRequestInFlight = true;
    try {
        if (getActiveLogDomains().length === 0) {
            renderedLogSignature = null;
            renderLogEntries(viewer, [], 'No log sources selected.');
            return;
        }
        const params = logsFeatureState?.buildLatestQuery?.({
            selectedDomains: getActiveLogDomains(),
            allDomains: LOG_DOMAINS,
            limit: 200,
            includeRotated: false
        }) || new URLSearchParams('limit=200&include_rotated=false');

        const logs = await requestJson(`${API_BASE}/logs?${params.toString()}`, { cache: 'no-store' });
        if (!shouldPollLogs() || logRefreshPending || (!force && isReading())) return;
        const { filteredLogs, queryTokens } = applyClientSideLogFilters(logs);
        const signature = JSON.stringify([filteredLogs, queryTokens, getTimeDisplayFormat()]);
        if (signature === renderedLogSignature) return;
        renderedLogSignature = signature;

        // Check if user is at the bottom before updating
        const previousTop = viewer.scrollTop;
        const isAtBottom = viewer.scrollHeight - viewer.clientHeight <= previousTop + 50;
        renderLogEntries(viewer, filteredLogs, queryTokens.length ? 'No logs match current search.' : 'No logs available.');
        viewer.scrollTop = autoScrollEnabled || isAtBottom ? viewer.scrollHeight : previousTop;
    } catch (error) {
        if (shouldPollLogs()) showStatus(error?.message || 'Failed to load logs', 'error');
    } finally {
        logRequestInFlight = false;
        if (logRefreshPending) {
            logRefreshPending = false;
            loadLogs({ force: true });
        }
    }
}

function onLogFilterChange() {
    const levelEl = document.getElementById('log-level-filter');
    logsFeatureState?.setFilterLevel?.(levelEl ? String(levelEl.value || '') : '');
    saveLogFilterState();
    syncLogFilterControls();
    loadLogs({ force: true });
    if (logHistoryState.open) {
        refreshLatestLogHistory();
    }
}

function updateLogInterval(seconds) {
    const parsed = Number(seconds);
    configuredLogRefreshSeconds = Number.isFinite(parsed) ? Math.max(1, Math.floor(parsed)) : 3;
    syncLogPolling();
}

// Log Controls
function toggleAutoScroll() {
    autoScrollEnabled = !autoScrollEnabled;
    localStorage.setItem('logAutoScroll', autoScrollEnabled);
    const btn = document.getElementById('btn-log-autoscroll');
    btn.textContent = `Auto Scroll: ${autoScrollEnabled ? 'On' : 'Off'}`;
}

function toggleLogWrap() {
    logWrapEnabled = !logWrapEnabled;
    localStorage.setItem('logWrap', logWrapEnabled);
    const compactBtn = document.getElementById('btn-log-wrap');
    const historyBtn = document.getElementById('btn-log-history-wrap');
    if (compactBtn) compactBtn.textContent = `Wrap: ${logWrapEnabled ? 'On' : 'Off'}`;
    if (historyBtn) historyBtn.textContent = `Wrap: ${logWrapEnabled ? 'On' : 'Off'}`;
    const compactViewer = document.getElementById('log-viewer');
    const historyViewer = document.getElementById('log-history-viewer');
    if (compactViewer) compactViewer.classList.toggle('no-wrap', !logWrapEnabled);
    if (historyViewer) historyViewer.classList.toggle('no-wrap', !logWrapEnabled);
}

function isWindowsDrivePath(value) {
    return /^[a-zA-Z]:[\\/]/.test(String(value || ''));
}

function isUncPath(value) {
    const text = String(value || '');
    return text.startsWith('\\\\') || text.startsWith('//');
}

function normalizeContainerPath(value) {
    const normalized = String(value || '').trim().replace(/\\/g, '/').replace(/\/{2,}/g, '/');
    if (!normalized.startsWith('/')) return normalized;
    const parts = [];
    for (const part of normalized.split('/')) {
        if (part === '..') parts.pop();
        else if (part && part !== '.') parts.push(part);
    }
    return '/' + parts.join('/');
}

function folderKey(value) {
    if (effectivePathMode === 'container') return normalizeContainerPath(value);
    return normalizeContainerPath('/' + value.toLowerCase());
}

function updateFolderOverlap() {
    const paths = currentSettings.scan_paths.filter(entry => entry.enabled && entry.path.trim()).map(entry => folderKey(entry.path));
    const overlap = paths.some(parent => paths.some(child => child.startsWith(parent + '/')));
    document.getElementById('folder-overlap').textContent = overlap
        ? 'One folder contains another. You can remove the nested folder.' : '';
}

async function checkFolderAccess(index, button) {
    const path = currentSettings.scan_paths[index].path;
    const result = button.nextElementSibling;
    result.textContent = 'Checking…';
    button.disabled = true;
    try {
        const access = await requestJson(`${API_BASE}/fs/access?path=${encodeURIComponent(path)}`, { cache: 'no-store' });
        if (currentSettings.scan_paths[index]?.path !== path) return;
        result.textContent = access.readable
            ? (access.writable ? 'Readable · Can save subtitles' : 'Read-only · Cannot save subtitles')
            : 'Unavailable · ' + access.error;
    } catch (error) {
        result.textContent = 'Access unknown · ' + error.message;
    } finally {
        button.disabled = false;
    }
}

function validatePathForCurrentMode(pathValue, fieldName = 'Path') {
    const raw = String(pathValue || '').trim();
    if (!raw) return `${fieldName} cannot be empty`;

    if (effectivePathMode === 'container') {
        if (isWindowsDrivePath(raw) || isUncPath(raw)) return `${fieldName} must be a container path under ${mediaRoot}`;
        if (!raw.startsWith('/')) return `${fieldName} must be absolute and start with ${mediaRoot}`;
        const normalized = normalizeContainerPath(raw);
        if (!(normalized === mediaRoot || normalized.startsWith(`${mediaRoot}/`))) {
            return `${fieldName} must be under ${mediaRoot}`;
        }
        return '';
    }

    if (effectivePathMode === 'windows') {
        if (!isWindowsDrivePath(raw) && !isUncPath(raw)) {
            return `${fieldName} must be a Windows drive path or UNC share`;
        }
    }
    return '';
}

function updatePathModeUI() {
    const helpEl = document.getElementById('path-mode-help');
    const warningEl = document.getElementById('path-warning-banner');
    const browseScanBtn = document.getElementById('btn-browse-scan-path');
    const browseExcludedBtn = document.getElementById('btn-browse-excluded-path');
    const scanInput = document.getElementById('new-path');
    const excludedInput = document.getElementById('new-excluded-path');

    const containerMode = effectivePathMode === 'container';
    if (helpEl) {
        helpEl.textContent = containerMode
            ? `Docker mode detected. Use container paths under ${mediaRoot} (example: ${mediaRoot}/movies).`
            : 'Native Windows mode detected. Use drive paths (C:\\Media\\Movies) or UNC paths (\\\\server\\share).';
    }
    if (scanInput) {
        scanInput.placeholder = containerMode ? `${mediaRoot}/movies` : 'C:\\Media\\Movies';
    }
    if (excludedInput) {
        excludedInput.placeholder = containerMode ? `${mediaRoot}/movies/extras` : 'C:\\Media\\Movies\\Extras';
    }

    if (browseScanBtn) browseScanBtn.classList.toggle('hidden', !containerMode);
    if (browseExcludedBtn) browseExcludedBtn.classList.toggle('hidden', !containerMode);

    if (warningEl) {
        if (pathWarnings.length > 0) {
            warningEl.textContent = pathWarnings.join(' | ');
            warningEl.classList.remove('hidden');
        } else {
            warningEl.textContent = '';
            warningEl.classList.add('hidden');
        }
    }
}

async function loadBrowsePath(pathValue) {
    return requestJson(`${API_BASE}/fs/list?path=${encodeURIComponent(pathValue)}`, { cache: 'no-store' });
}

function renderPathBrowser(entries) {
    const list = document.getElementById('path-browser-list');
    if (!list) return;
    if (!entries || entries.length === 0) {
        list.innerHTML = '<div class="media-item"><p class="text-secondary">No folders found.</p></div>';
        return;
    }
    list.innerHTML = entries.map((entry, entryIndex) => `
        <button class="path-browser-item" data-action="open-path-browser-at" data-row-index="${entryIndex}">
            <span data-field="entry-name"></span>
            <span class="text-secondary">${entry.has_children ? '›' : ''}</span>
        </button>
    `).join('');
    list.querySelectorAll('[data-action="open-path-browser-at"][data-row-index]').forEach((element) => {
        const entry = entries[Number(element.dataset.rowIndex)];
        if (entry) {
            element.dataset.path = String(entry.path || '');
            const nameEl = element.querySelector('[data-field="entry-name"]');
            if (nameEl) nameEl.textContent = String(entry.name || '');
        }
    });
}

async function openPathBrowser(target) {
    if (effectivePathMode !== 'container') {
        showStatus('Folder browser is available only in Docker container mode', 'error');
        return;
    }
    pathBrowserState.target = target;
    document.getElementById('browser-add').textContent = target === 'scan' ? 'Add selected folder' : 'Select current folder';
    document.getElementById('browser-continue').classList.toggle('hidden', target !== 'scan');
    const modal = document.getElementById('path-browser-modal');
    openModalOverlay(modal);
    await openPathBrowserAt(mediaRoot);
}

async function openPathBrowserAt(pathValue) {
    for (const id of ['browser-add', 'browser-continue']) document.getElementById(id).disabled = true;
    try {
        const payload = await loadBrowsePath(pathValue || mediaRoot);
        pathBrowserState.currentPath = payload.path || mediaRoot;
        document.getElementById('path-browser-current').textContent = pathBrowserState.currentPath;
        renderPathBrowser(payload.entries || []);
        for (const id of ['browser-add', 'browser-continue']) document.getElementById(id).disabled = false;
    } catch (error) {
        console.error('Path browse failed:', error);
        showStatus(error?.message || 'Failed to browse folders', 'error');
    }
}

function pathBrowserUp() {
    const current = pathBrowserState.currentPath || mediaRoot;
    if (current === mediaRoot) return;
    const parts = current.split('/').filter(Boolean);
    parts.pop();
    const parent = '/' + parts.join('/');
    openPathBrowserAt(parent || mediaRoot);
}

function selectCurrentBrowserPath(keepBrowsing = false) {
    const selected = pathBrowserState.currentPath || mediaRoot;
    if (pathBrowserState.target === 'scan') {
        if (!addPath(selected)) return;
        if (keepBrowsing) {
            showStatus('Folder added to your draft', 'info');
            pathBrowserUp();
            return;
        }
    } else if (pathBrowserState.target === 'excluded') {
        document.getElementById('new-excluded-path').value = selected;
    }
    closePathBrowser();
}

function closePathBrowser() {
    const modal = document.getElementById('path-browser-modal');
    closeModalOverlay(modal);
}

function hasDesiredLanguageMatch(availableLangSet, desiredLang) {
    for (const available of availableLangSet) {
        if (available === desiredLang) return true;
        if (available.startsWith(`${desiredLang}-`) || desiredLang.startsWith(`${available}-`)) return true;
        if ((available.length === 2 || desiredLang.length === 2) && available.slice(0, 2) === desiredLang.slice(0, 2)) {
            return true;
        }
    }
    return false;
}

function getSubtitleCoverage(file) {
    if (file.coverage_status) {
        const status = file.coverage_status;
        const [label, badgeClass] = {
            has: ['Has Subtitles', 'badge-success'],
            partial: ['Partial', 'badge-partial'],
            missing: ['Missing', 'badge-warning']
        }[status];
        return { status, label, badgeClass, helpText: label + ' under Subtitle Handling rules. See Media Details for track information.' };
    }
    const desiredLanguages = normalizeStringList((currentSettings.languages || []).map(normalizeLanguageToken));
    const availableLanguagesSet = new Set(
        normalizeStringList((file.subtitle_languages || []).map(normalizeLanguageToken))
    );
    const hasUnresolvedSubtitle = Array.from(availableLanguagesSet).some(lang => isUnresolvedLanguage(lang));

    if (desiredLanguages.length === 0) {
        if (availableLanguagesSet.size > 0 || file.has_subtitle) {
            return {
                status: 'has',
                label: 'Has Subtitles',
                badgeClass: 'badge-success',
                helpText: 'Subtitles detected. No desired languages are configured.'
            };
        }
        return {
            status: 'missing',
            label: 'Missing',
            badgeClass: 'badge-warning',
            helpText: 'No subtitles detected. Configure desired languages in Settings.'
        };
    }

    let matched = 0;
    for (const desired of desiredLanguages) {
        if (hasDesiredLanguageMatch(availableLanguagesSet, desired)) {
            matched += 1;
        }
    }

    if (matched === 0) {
        const helpText = hasUnresolvedSubtitle
            ? `0/${desiredLanguages.length} desired subtitle languages found. Unknown subtitle language detected (UND).`
            : `0/${desiredLanguages.length} desired subtitle languages found.`;
        return {
            status: 'missing',
            label: 'Missing',
            badgeClass: 'badge-warning',
            helpText
        };
    }
    if (matched === desiredLanguages.length) {
        return {
            status: 'has',
            label: 'Has Subtitles',
            badgeClass: 'badge-success',
            helpText: `${matched}/${desiredLanguages.length} desired subtitle languages found.`
        };
    }
    return {
        status: 'partial',
        label: 'Partial',
        badgeClass: 'badge-partial',
        helpText: `${matched}/${desiredLanguages.length} desired subtitle languages found.`
    };
}

function shouldDisplaySubtitleLanguage(languageValue, desiredLanguageKeys) {
    const normalized = normalizeLanguageToken(languageValue);
    if (!normalized) return false;
    if (!desiredLanguageKeys || desiredLanguageKeys.length === 0) return true;
    if (isUnresolvedLanguage(normalized)) return true;

    const available = new Set([normalized]);
    return desiredLanguageKeys.some(desired => hasDesiredLanguageMatch(available, desired));
}

const subtitleBadgeCollator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

function getSubtitleTypeToken(subtitle) {
    const flags = new Set(
        (Array.isArray(subtitle?.normalized_flags) ? subtitle.normalized_flags : [])
            .map(flag => String(flag || '').trim().toLowerCase())
            .filter(Boolean)
    );
    if (flags.has('forced')) return 'forced';
    if (flags.has('hi')) return 'hi';
    return 'none';
}

function getSubtitleTypeRank(subtitle) {
    const typeToken = getSubtitleTypeToken(subtitle);
    if (typeToken === 'none') return 0;
    if (typeToken === 'forced') return 1;
    if (typeToken === 'hi') return 2;
    return 9;
}

function getSubtitlePathBasename(subtitlePath) {
    return String(subtitlePath || '').split(/[\\/]/).pop() || '';
}

function getSubtitleSortKey(subtitle) {
    const language = normalizeLanguageToken(subtitle?.language) || 'und';
    const typeRank = getSubtitleTypeRank(subtitle);
    const basename = getSubtitlePathBasename(subtitle?.path);
    const source = String(subtitle?.source || 'local').trim().toLowerCase();
    const sourceRank = source === 'subdir' ? 1 : 0;
    const fullPath = normalizeSubtitlePathForCompare(subtitle?.path);
    return { language, typeRank, basename, sourceRank, fullPath };
}

function compareDetailedSubtitles(a, b) {
    const aKey = getSubtitleSortKey(a);
    const bKey = getSubtitleSortKey(b);

    const languageCmp = subtitleBadgeCollator.compare(aKey.language, bKey.language);
    if (languageCmp !== 0) return languageCmp;
    if (aKey.typeRank !== bKey.typeRank) return aKey.typeRank - bKey.typeRank;

    const basenameCmp = subtitleBadgeCollator.compare(aKey.basename, bKey.basename);
    if (basenameCmp !== 0) return basenameCmp;
    if (aKey.sourceRank !== bKey.sourceRank) return aKey.sourceRank - bKey.sourceRank;

    return subtitleBadgeCollator.compare(aKey.fullPath, bKey.fullPath);
}

function getLocalSubtitlePathKeys(file) {
    return new Set(
        (file?.subtitles || [])
            .filter(sub => String(sub?.source || 'local').trim().toLowerCase() !== 'subdir')
            .map(sub => normalizeSubtitlePathForCompare(sub?.path))
            .filter(path => !!path)
    );
}

function normalizeSubtitlePathForCompare(path) {
    return String(path || '').trim().replace(/\\/g, '/');
}

function isSubtitleBadSync(value) {
    return value === true;
}

function renderSubtitleBadSyncBadge() {
    return '<span class="subtitle-bad-sync-badge" title="Marked as bad sync">Bad Sync</span>';
}

function buildExpectedSubdirCopyTargetPath(videoPath, subdirSubtitlePath, languageValue) {
    const videoRoot = String(videoPath || '').replace(/\.[^/.\\]+$/, '');
    const sourceName = String(subdirSubtitlePath || '').split(/[\\/]/).pop() || '';
    const sourceBase = sourceName.replace(/\.[^/.\\]+$/, '');
    const sourceExtMatch = sourceName.match(/(\.[^/.\\]+)$/);
    const sourceExt = sourceExtMatch ? sourceExtMatch[1] : '.srt';
    const lang = normalizeLanguageToken(languageValue);

    if (!videoRoot || !sourceBase || !lang) return null;
    return `${videoRoot}.${lang}.${sourceBase}${sourceExt}`;
}

function isSubdirSubtitleCopied(file, subtitle, localSubtitlePathKeys = null) {
    if (String(subtitle?.source || 'local').trim().toLowerCase() !== 'subdir') {
        return false;
    }
    const targetPath = buildExpectedSubdirCopyTargetPath(
        file?.path,
        subtitle?.path,
        subtitle?.normalized_lang || subtitle?.language
    );
    if (!targetPath) return false;
    const localKeys = localSubtitlePathKeys || getLocalSubtitlePathKeys(file);
    return localKeys.has(normalizeSubtitlePathForCompare(targetPath));
}

function getFilteredSubtitleLanguageData(file, desiredLanguageKeys) {
    const detailedSubtitleCandidates = (file.subtitles || []).filter(sub =>
        shouldDisplaySubtitleLanguage(sub.language, desiredLanguageKeys)
    );
    const localSubtitlePathKeys = getLocalSubtitlePathKeys(file);
    const copiedSubdirLanguageKeys = new Set();
    const detailedSubtitles = detailedSubtitleCandidates.filter(sub => {
        if (!isSubdirSubtitleCopied(file, sub, localSubtitlePathKeys)) return true;
        const languageKey = normalizeLanguageToken(sub.language);
        if (languageKey) {
            copiedSubdirLanguageKeys.add(languageKey);
        }
        return false;
    }).sort(compareDetailedSubtitles);
    const detailedExternalLanguageKeys = new Set(
        normalizeStringList(detailedSubtitles.map(s => normalizeLanguageToken(s.language)))
    );
    const simpleExternalLanguageKeys = normalizeStringList(
        (file.external_subtitle_languages || []).map(lang => normalizeLanguageToken(lang))
    ).filter(lang => shouldDisplaySubtitleLanguage(lang, desiredLanguageKeys));
    const externalLanguageKeys = new Set([...detailedExternalLanguageKeys, ...simpleExternalLanguageKeys]);
    const subdirLanguageKeys = new Set(
        normalizeStringList((file.subdir_subtitle_languages || []).map(lang => normalizeLanguageToken(lang)))
            .filter(lang => shouldDisplaySubtitleLanguage(lang, desiredLanguageKeys))
    );
    const visibleSubdirLanguageKeys = new Set(
        normalizeStringList(
            detailedSubtitles
                .filter(sub => String(sub?.source || 'local').trim().toLowerCase() === 'subdir')
                .map(sub => normalizeLanguageToken(sub.language))
        )
    );
    copiedSubdirLanguageKeys.forEach(lang => {
        if (!visibleSubdirLanguageKeys.has(lang)) {
            subdirLanguageKeys.delete(lang);
        }
    });
    const embeddedLanguageKeys = normalizeStringList(
        (file.embedded_subtitle_languages || []).map(lang => normalizeLanguageToken(lang))
    )
        .filter(lang => shouldDisplaySubtitleLanguage(lang, desiredLanguageKeys))
        .filter(lang => !externalLanguageKeys.has(lang));

    return {
        detailedSubtitles,
        detailedExternalLanguageKeys,
        externalLanguageKeys,
        subdirLanguageKeys,
        embeddedLanguageKeys,
        localSubtitlePathKeys,
    };
}

function isSourceBasedSubdirCopyName(videoPath, subtitlePath, languageValue) {
    const videoName = String(videoPath || '').split(/[\\/]/).pop() || '';
    const subtitleName = String(subtitlePath || '').split(/[\\/]/).pop() || '';
    const videoRoot = videoName.replace(/\.[^/.\\]+$/, '');
    const subtitleRoot = subtitleName.replace(/\.[^/.\\]+$/, '');
    if (!videoRoot || !subtitleRoot) return false;

    const lang = normalizeLanguageToken(languageValue);
    if (!lang) return false;

    const prefix = `${videoRoot}.${lang}.`.toLowerCase();
    const subtitleLower = subtitleRoot.toLowerCase();
    if (!subtitleLower.startsWith(prefix) || subtitleLower.length <= prefix.length) return false;
    const suffix = subtitleRoot.slice(prefix.length);
    return /^\d+_.+$/i.test(suffix);
}

function buildSubtitleActionButtons(videoPath, subtitle, options = {}) {
    if (!subtitle || !videoPath) return '';
    const source = String(subtitle.source || 'local').trim().toLowerCase();
    const isSubdirSource = source === 'subdir';
    const includeBadSyncToggle = options?.includeBadSyncToggle === true;
    const actionButtonBaseClass = String(options?.buttonClass || 'lang-tag-action').trim() || 'lang-tag-action';
    const iconSize = Number.isFinite(Number(options?.iconSize)) && Number(options.iconSize) > 0
        ? Math.round(Number(options.iconSize))
        : 10;
    const badSyncMarked = isSubtitleBadSync(subtitle?.bad_sync);
    const actionPayload = {
        videoPath: String(videoPath || ''),
        subtitlePath: String(subtitle.path || ''),
        language: String(subtitle.language || ''),
        normalizedLang: String(subtitle.normalized_lang || subtitle.language || ''),
        normalizedLanguageName: String(subtitle.normalized_language_name || ''),
        normalizedFlags: (subtitle.normalized_flags || []).join(','),
        previewPath: String(subtitle.rename_preview_path || ''),
        rawLanguage: String(subtitle.raw_language || subtitle.language || '')
    };
    const payloadOwner = options?.payloadOwner || 'general';
    const registerAction = (action, overrides = {}) => {
        const key = registerDelegatedActionPayload(payloadOwner, { ...actionPayload, ...overrides });
        return `data-action="${action}" data-action-key="${key}"`;
    };
    const keepSourceBasedCopyName = isSourceBasedSubdirCopyName(
        videoPath,
        subtitle.path,
        subtitle.normalized_lang || subtitle.language
    );
    const canCopySubdirNextToMedia = !!(
        isSubdirSource &&
        subtitle.path &&
        currentSettings.detect_subdir_external_subtitles &&
        !currentSettings.copy_subdir_subtitles_next_to_media
    );
    const canRename = !!(
        !isSubdirSource &&
        !keepSourceBasedCopyName &&
        currentSettings.show_subtitle_rename_button &&
        subtitle.detected_by_normalization &&
        subtitle.rename_preview_path &&
        subtitle.normalized_lang
    );
    const unresolvedSubtitleLanguage = isUnresolvedLanguage(subtitle.language) && isUnresolvedLanguage(subtitle.normalized_lang);
    const canManualAssign = !!(
        !isSubdirSource &&
        subtitle.path &&
        unresolvedSubtitleLanguage &&
        (
            subtitle.needs_manual_language_assignment === true
            || subtitle.needs_manual_language_assignment == null
        )
    );
    const canDelete = !!(currentSettings.enable_delete_feature && !isSubdirSource && subtitle.path);
    const canToggleBadSync = !!(
        includeBadSyncToggle
        && subtitle.path
        && (source === 'local' || source === 'subdir')
    );

    const actions = [];
    if (canToggleBadSync) {
        actions.push(
            `<button class="${actionButtonBaseClass} lang-tag-action-toggle${badSyncMarked ? ' is-active' : ''}" title="${badSyncMarked ? 'Clear bad sync tag' : 'Mark subtitle as bad sync'}" ${registerAction('toggle-subtitle-bad-sync', { badSync: String(badSyncMarked) })}>
                <svg width="${iconSize}" height="${iconSize}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path>
                    <line x1="12" y1="9" x2="12" y2="13"></line>
                    <line x1="12" y1="17" x2="12.01" y2="17"></line>
                </svg>
            </button>`
        );
    }
    if (canCopySubdirNextToMedia) {
        actions.push(
            `<button class="${actionButtonBaseClass}" title="Copy subtitle next to media item" ${registerAction('copy-subdir-subtitle')}>
                <svg width="${iconSize}" height="${iconSize}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                </svg>
            </button>`
        );
    }
    if (canDelete) {
        actions.push(
            `<button class="${actionButtonBaseClass} lang-tag-action-danger" title="Delete subtitle" ${registerAction('delete-subtitle')}>
                <svg width="${iconSize}" height="${iconSize}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <line x1="18" y1="6" x2="6" y2="18"></line>
                    <line x1="6" y1="6" x2="18" y2="18"></line>
                </svg>
            </button>`
        );
    }
    if (canManualAssign) {
        actions.push(
            `<button class="${actionButtonBaseClass}" title="Set language manually" ${registerAction('open-subtitle-language-modal')}>
                <svg width="${iconSize}" height="${iconSize}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M12 20h9"></path>
                    <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z"></path>
                </svg>
            </button>`
        );
    }
    if (canRename) {
        actions.push(
            `<button class="${actionButtonBaseClass}" title="Apply normalized filename" ${registerAction('rename-subtitle-normalized')}>
                <svg width="${iconSize}" height="${iconSize}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"></path>
                    <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"></path>
                </svg>
            </button>`
        );
    }
    return actions.join('');
}

function renderDetailedSubtitleTag(file, subtitle, localSubtitlePathKeys = null, payloadOwner = 'media-list') {
    const source = String(subtitle.source || 'local').trim().toLowerCase();
    const isSubdirSource = source === 'subdir';
    const isUnresolved = isUnresolvedLanguage(subtitle.language) || isUnresolvedLanguage(subtitle.normalized_lang);
    let tagClass = isSubdirSource ? 'lang-tag lang-tag-subdir' : 'lang-tag';
    if (isUnresolved) {
        tagClass += ' lang-tag-und';
    }
    const sourceTitle = isSubdirSource ? ' [subdirectory subtitle]' : '';
    const unresolvedTitle = isUnresolved ? ' [unknown language]' : '';
    const tag = document.createElement('span');
    tag.className = tagClass;
    tag.title = `${String(subtitle.path || '')}${sourceTitle}${unresolvedTitle}`;
    tag.textContent = String(subtitle.language || '??').toUpperCase();
    const badSyncBadge = isSubtitleBadSync(subtitle?.bad_sync) ? renderSubtitleBadSyncBadge() : '';
    const actionsHtml = buildSubtitleActionButtons(file.path, subtitle, { payloadOwner });
    const wrapper = document.createElement('span');
    wrapper.className = 'lang-tag-wrap';
    wrapper.appendChild(tag);
    if (badSyncBadge) {
        const badgeTemplate = document.createElement('template');
        badgeTemplate.innerHTML = badSyncBadge;
        wrapper.appendChild(badgeTemplate.content.cloneNode(true));
    }
    if (actionsHtml) {
        const actionsTemplate = document.createElement('template');
        actionsTemplate.innerHTML = actionsHtml;
        wrapper.appendChild(actionsTemplate.content.cloneNode(true));
    }
    return wrapper.outerHTML;
}

function renderExternalFallbackTags(
    externalLanguageKeys,
    detailedExternalLanguageKeys,
    subdirLanguageKeys,
    subdirOnly = null
) {
    return Array.from(externalLanguageKeys)
        .filter(lang => !detailedExternalLanguageKeys.has(lang))
        .filter(lang => {
            const isSubdir = subdirLanguageKeys && subdirLanguageKeys.has(lang);
            if (subdirOnly === true) return isSubdir;
            if (subdirOnly === false) return !isSubdir;
            return true;
        })
        .sort((a, b) => subtitleBadgeCollator.compare(String(a || ''), String(b || '')))
        .map(lang => {
            const isSubdir = subdirLanguageKeys && subdirLanguageKeys.has(lang);
            const isUnd = isUnresolvedLanguage(lang);
            let className = isSubdir ? 'lang-tag lang-tag-subdir' : 'lang-tag';
            if (isUnd) {
                className += ' lang-tag-und';
            }
            let title = '';
            if (isSubdir && isUnd) {
                title = 'Detected in subdirectory subtitle [unknown language]';
            } else if (isSubdir) {
                title = 'Detected in subdirectory subtitle';
            } else if (isUnd) {
                title = 'Unknown subtitle language';
            }
            const tag = document.createElement('span');
            tag.className = className;
            if (title) tag.title = title;
            tag.textContent = String(lang || '').toUpperCase();
            return tag.outerHTML;
        }).join('');
}

function renderEmbeddedTags(embeddedLanguageKeys) {
    return [...embeddedLanguageKeys]
        .sort((a, b) => subtitleBadgeCollator.compare(String(a || ''), String(b || '')))
        .map(lang => {
            const tag = document.createElement('span');
            tag.className = 'lang-tag lang-tag-embedded';
            tag.title = 'Embedded subtitle track';
            tag.textContent = String(lang || '').toUpperCase();
            return tag.outerHTML;
        }).join('');
}

// UI Rendering
function updateMediaControls() {
    const { stale, error, total, offset, limit } = mediaLoadState;
    document.getElementById('media-list').inert = stale;
    if (stale || !total) updateMediaSelection();
    if (mediaMode === 'library') updateMediaPager(total, offset, limit, currentMediaFiles.length, stale, error);
}

function updateMediaPager(total, offset, limit, count, stale = false, error = '') {
    const end = offset + count;
    const info = document.getElementById('media-page-info');
    info.textContent = error || (stale
        ? 'Loading media\u2026'
        : `Showing ${total ? offset + 1 : 0}-${end} of ${total}`);
    if (error) {
        const retry = document.createElement('button');
        retry.className = 'btn btn-secondary btn-sm';
        retry.textContent = 'Retry';
        retry.dataset.action = mediaMode === 'excluded' ? 'refresh-ignored' : 'media-page';
        retry.dataset.direction = '0';
        info.appendChild(retry);
    }
    document.getElementById('btn-media-prev').disabled = stale || offset === 0;
    document.getElementById('btn-media-next').disabled = stale || offset + limit >= total;
}

function renderMediaList(pageFiles) {
    if (!mediaLoadState.loaded || !canRenderDashboardDetails('media-section')) return false;
    clearDelegatedActionPayloadOwner('media-list');
    const list = document.getElementById('media-list');
    const { total, type_counts, status_counts } = mediaLoadState;
    applySelectOptionCounts('filter-type', type_counts);
    applySelectOptionCounts('filter-status', status_counts);
    updateMediaControls();

    if (total === 0) {
        list.className = 'media-list mt-md'; // Switch to list mode for empty message
        const { type, status, age, query } = libraryFilters;
        const filtered = type !== 'all' || age !== 'all' || query;
        const covered = !filtered && status === 'missing' && settingsBaseline?.languages?.length
            && status_counts.all > 0 && status_counts.has === status_counts.all;
        const message = covered ? 'All requested languages are covered.' : 'No matching media found.';
        list.innerHTML = `<p class="text-secondary">${message}</p>`;
        if (filtered || status !== 'all') list.appendChild(smallActionButton('Clear filters', 'clear-media-filters'));
        return true;
    }

    list.className = 'media-container grid gap-md';
    list.innerHTML = pageFiles.map((file, fileIndex) => {
        const pending = !!mediaFeatureState?.isPending(file.path);
        const maxPathChars = currentSettings.max_path_display_chars || 150;
        const hasAnySubtitle = (file.subtitles || []).length > 0
            || (file.subtitle_languages || []).length > 0
            || (file.embedded_subtitle_languages || []).length > 0
            || !!file.has_subtitle;
        const desiredLanguageKeys = normalizeStringList((currentSettings.languages || []).map(normalizeLanguageToken));
        const {
            detailedSubtitles,
            detailedExternalLanguageKeys,
            externalLanguageKeys,
            subdirLanguageKeys,
            embeddedLanguageKeys,
            localSubtitlePathKeys,
        } = getFilteredSubtitleLanguageData(file, desiredLanguageKeys);
        const detailedLocalSubtitles = detailedSubtitles.filter(
            subtitle => String(subtitle?.source || 'local').trim().toLowerCase() !== 'subdir'
        );
        const detailedSubdirSubtitles = detailedSubtitles.filter(
            subtitle => String(subtitle?.source || 'local').trim().toLowerCase() === 'subdir'
        );
        let metaHtml = '';
        if (file.type === 'episode') {
            metaHtml = `<span class="badge badge-info">TV Show</span>`;
        } else if (file.type === 'movie') {
            metaHtml = `<span class="badge badge-primary">Movie</span>`;
        } else {
            metaHtml = `<span class="badge badge-warning">Unknown</span>`;
        }

        return `
        <div class="media-item${pending ? ' is-pending' : ''}" id="${makeSafeId(file.path)}" data-row-index="${fileIndex}" aria-busy="${pending ? 'true' : 'false'}">
            <div class="media-info">
                <div class="media-header">
                    <div class="flex align-center gap-sm">
                        <input type="checkbox" data-action="media-select" data-row-index="${fileIndex}">
                        <p class="media-name"></p>
                        <button class="btn-icon btn-rescan" title="Rescan this file" data-action="rescan-item" data-row-index="${fileIndex}">
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <path d="M23 4v6h-6"></path>
                                <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path>
                            </svg>
                        </button>
                    </div>
                    ${metaHtml}
                </div>
                <div class="flex align-center gap-sm">
                        <p class="media-path" data-field="media-path"></p>
                    <button class="btn-icon" title="Copy parent folder path" data-action="copy-parent-path" data-row-index="${fileIndex}">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                        </svg>
                    </button>
                    <button class="btn-icon" title="Exclude this file" data-action="ignore-item" data-row-index="${fileIndex}">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <circle cx="12" cy="12" r="10"></circle>
                            <line x1="4.93" y1="4.93" x2="19.07" y2="19.07"></line>
                        </svg>
                    </button>
                </div>
                <div class="media-meta text-muted small">
                    ${file.resolution ? '<span data-field="resolution"></span>' : ''}
                    ${file.video_codec ? '<span data-field="video-codec"></span>' : ''}
                    ${file.audio_codec ? '<span data-field="audio-codec"></span>' : ''}
                    ${file.size ? '<span class="recency-tag" data-field="size"></span>' : ''}
                    <span class="recency-tag" data-field="recency"></span>
                    ${pending ? '<span class="recency-tag media-pending-indicator" data-field="pending">Updating...</span>' : ''}
                </div>
            </div>
            <div class="media-actions">
                ${hasAnySubtitle
                ? `<div class="media-badge-group">
                    <div class="media-status-row">
                        <button
                            class="btn btn-secondary media-action-icon-btn-muted media-status-info-btn"
                            title="Open details"
                            aria-label="Open details"
                            data-action="open-media-details" data-row-index="${fileIndex}">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                <circle cx="12" cy="12" r="10"></circle>
                                <line x1="12" y1="16" x2="12" y2="11"></line>
                                <circle cx="12" cy="8" r="1.2" fill="currentColor" stroke="none"></circle>
                            </svg>
                        </button>
                        <span class="subtitle-badge" data-field="subtitle-badge"></span>
                    </div>
                    <div class="subtitle-langs">
                        ${detailedLocalSubtitles.map(subtitle => renderDetailedSubtitleTag(file, subtitle, localSubtitlePathKeys, 'media-list')).join('')}
                        ${renderExternalFallbackTags(externalLanguageKeys, detailedExternalLanguageKeys, subdirLanguageKeys, false)}
                        ${renderEmbeddedTags(embeddedLanguageKeys)}
                        ${detailedSubdirSubtitles.map(subtitle => renderDetailedSubtitleTag(file, subtitle, localSubtitlePathKeys, 'media-list')).join('')}
                        ${renderExternalFallbackTags(externalLanguageKeys, detailedExternalLanguageKeys, subdirLanguageKeys, true)}
                    </div>
                </div>`
                : `<div class="media-status-row">
                    <button
                        class="btn btn-secondary media-action-icon-btn-muted media-status-info-btn"
                        title="Open details"
                        aria-label="Open details"
                        data-action="open-media-details" data-row-index="${fileIndex}">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                            <circle cx="12" cy="12" r="10"></circle>
                            <line x1="12" y1="16" x2="12" y2="11"></line>
                            <circle cx="12" cy="8" r="1.2" fill="currentColor" stroke="none"></circle>
                        </svg>
                    </button>
                    <span class="subtitle-badge" data-field="subtitle-badge"></span>
                </div>`}
                <button
                    class="btn btn-secondary media-action-icon-btn"
                    title="Download subtitles"
                    aria-label="Download subtitles"
                    data-action="download-single" data-row-index="${fileIndex}">
                    <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                        <polyline points="7 10 12 15 17 10"></polyline>
                        <line x1="12" y1="15" x2="12" y2="3"></line>
                    </svg>
                </button>
            </div>
        </div>
    `}).join('');
    list.querySelectorAll('[data-action][data-row-index]').forEach((element) => {
        const file = pageFiles[Number(element.dataset.rowIndex)];
        if (!file) return;
        const path = String(file.path || '');
        element.dataset.path = path;
        if (element.dataset.action === 'media-select') {
            element.disabled = !path.trim();
            element.setAttribute('aria-label', `Select ${file.display_name || file.name || path}`);
        }
    });
    updateMediaSelection();
    applySubtitleActionMetadata(list);
    const maxPathChars = Number(currentSettings.max_path_display_chars || 150);
    list.querySelectorAll('.media-item[data-row-index]').forEach((row) => {
        const file = pageFiles[Number(row.dataset.rowIndex)];
        if (!file) return;
        if (mediaFeatureState?.isPending(file.path)) {
            row.querySelectorAll('[data-action]').forEach((element) => {
                const action = String(element.dataset.action || '');
                if (['open-media-details', 'copy-parent-path', 'copy-media-details-path'].includes(action)) return;
                if (element instanceof HTMLButtonElement || element instanceof HTMLInputElement) {
                    element.disabled = true;
                    element.setAttribute('aria-disabled', 'true');
                }
            });
        }
        const mediaNameEl = row.querySelector('.media-name');
        const mediaPathEl = row.querySelector('[data-field="media-path"]');
        if (mediaNameEl) mediaNameEl.textContent = String(file.display_name || file.name || '');
        if (mediaPathEl) {
            mediaPathEl.textContent = shortenPathForDisplay(String(file.path || ''), maxPathChars);
            mediaPathEl.title = String(file.path || '');
        }
        const resolutionEl = row.querySelector('[data-field="resolution"]');
        const videoCodecEl = row.querySelector('[data-field="video-codec"]');
        const audioCodecEl = row.querySelector('[data-field="audio-codec"]');
        const subtitleBadgeEl = row.querySelector('[data-field="subtitle-badge"]');
        const sizeEl = row.querySelector('[data-field="size"]');
        const recencyEl = row.querySelector('[data-field="recency"]');
        if (resolutionEl) resolutionEl.textContent = String(file.resolution || '');
        if (videoCodecEl) videoCodecEl.textContent = String(file.video_codec || '');
        if (audioCodecEl) audioCodecEl.textContent = String(file.audio_codec || '');
        if (subtitleBadgeEl) {
            const coverage = getSubtitleCoverage(file);
            subtitleBadgeEl.className = `badge ${coverage.badgeClass}`;
            subtitleBadgeEl.title = String(coverage.helpText || '');
            subtitleBadgeEl.textContent = String(coverage.label || '');
        }
        if (sizeEl) sizeEl.textContent = formatBytes(file.size);
        if (recencyEl) recencyEl.textContent = getRecencyLabel(file.modified_time);
    });
    return true;
}

function ignoredMediaName(path) {
    const filename = getMediaDetailsFallbackTitle(path);
    const name = filename.replace(/\.[^.]+$/, '').replace(/[._]+/g, ' ').trim();
    // Strip common release tags only when followed by a resolution.
    return name.replace(/\s+(?:(?:remastered|multi audio|dts|limited edition|bluray|web-dl)\s+)*(?:480|576|720|1080|2160|4320)[pi]\b.*$/i, '') || filename;
}

// Keep the tracked library mounted so switching views preserves filters, selection and scroll.
function setMediaMode(mode) {
    if (mode === mediaMode || !['library', 'excluded'].includes(mode)) return;
    const size = document.getElementById('media-page-size');
    mediaPageSizes[mediaMode] = Number(size.value) || 50;
    size.value = String(mediaPageSizes[mode]);
    mediaMode = mode;
    document.getElementById('media-mode').value = mode;
    for (const part of document.querySelectorAll('#media-content [data-media-view]')) {
        part.hidden = part.dataset.mediaView !== mode;
    }
    if (mode === 'library') {
        updateMediaControls();
        return;
    }
    if (!ignoredMedia.busy && !ignoreViewerDirty()) return reloadIgnoreViewer();
    renderIgnoredList();
}

function ignoreViewerDirty() {
    const editor = document.getElementById('ignore-viewer-text');
    return editor.value !== (editor.defaultValue || '');
}

async function toggleExclusionEditor() {
    if (ignoredMedia.busy || !ignoredMedia.paths) return;
    const editor = document.getElementById('ignore-viewer-text');
    if (ignoreViewerDirty()) {
        if (!await confirmAction('Discard unsaved paths?', {
            body: 'Keep the saved exclusions and discard your edits?', confirmLabel: 'Discard edits'
        })) return;
        editor.value = editor.defaultValue;
    }
    ignoredMedia.editing = !ignoredMedia.editing;
    updateIgnoreEditor();
    if (ignoredMedia.editing) {
        editor.setSelectionRange(0, 0);
        editor.focus();
        findIgnoredPath(0);
    }
}

async function addExcludedFile() {
    const input = document.getElementById('new-excluded-file');
    const path = input.value.trim();
    if (!ignoredMedia.paths || ignoredMedia.busy || ignoreViewerDirty()) return;
    const error = validatePathForCurrentMode(path, 'File path');
    if (error || /[\\/]$/.test(path) || path === mediaRoot) {
        showStatus(error || 'Enter a full file path. Use Excluded folders for a folder.', 'warning');
        input.focus();
        return;
    }
    if (ignoredMedia.paths.some(item => isSameMediaPath(item.path, path))) {
        showStatus('This file is already excluded.', 'warning');
        return;
    }
    if (await ignoreItem(path)) input.value = '';
}

function updateIgnoreEditor() {
    const { paths, editing, busy, error } = ignoredMedia;
    const dirty = ignoreViewerDirty();
    const unavailable = busy || paths === null;
    const editor = document.getElementById('ignore-viewer-text');
    editor.readOnly = unavailable;
    editor.hidden = !editing;
    document.getElementById('excluded-file-rows').hidden = editing;
    document.getElementById('exclude-file-row').hidden = editing;
    document.getElementById('new-excluded-file').disabled = unavailable;
    document.getElementById('add-excluded-file').disabled = unavailable;
    document.getElementById('ignore-find-prev').hidden = !editing;
    document.getElementById('ignore-find-next').hidden = !editing;
    document.getElementById('reload-ignore-viewer').disabled = busy;
    const toggle = document.getElementById('edit-excluded-files');
    toggle.disabled = unavailable;
    toggle.textContent = dirty ? 'Discard edits' : editing ? 'Back to files' : 'Edit paths in bulk';
    toggle.setAttribute('aria-expanded', String(editing));
    const save = document.getElementById('save-ignore-viewer');
    save.hidden = !editing;
    save.disabled = unavailable || !dirty;
    document.getElementById('refresh-ignored').disabled = busy || dirty;
    const count = document.getElementById('ignore-path-count');
    count.textContent = paths === null ? (busy ? 'Loading\u2026' : 'Unavailable')
        : paths.length + (dirty ? ' \u00b7 Unsaved paths' : '');
    count.classList.toggle('text-warning', !!error || dirty);
    const hint = document.getElementById('ignore-viewer-hint');
    hint.textContent = error || (editing
        ? 'Enter one file path per line. Save the full list with Save paths, then scan to rediscover removed files.'
        : 'Excluding a file takes effect immediately. Restore rescans it. Files stay on disk.');
    hint.classList.toggle('text-warning', !!error);
    findIgnoredPath();
    if (activeTabId === 'dashboard' && mediaMode === 'excluded') renderIgnoredList();
}

function restoreFileButton(path, name) {
    const button = smallActionButton('Restore', 'remove-ignore-viewer-item', { path });
    button.disabled = ignoredMedia.busy || ignoreViewerDirty();
    button.setAttribute('aria-label', 'Restore ' + name);
    return button;
}

function renderExcludedFiles(term) {
    const { paths, busy } = ignoredMedia;
    const list = document.getElementById('excluded-file-rows');
    // Keep large file lists out of the collapsed Settings panel.
    if (list.closest('details')?.open === false) return;
    list.replaceChildren();
    const matches = term && paths ? paths.filter(item => item.search.includes(term)) : paths;
    document.getElementById('ignore-find-count').textContent = term && matches ? matches.length + ' of ' + paths.length : '';
    if (!matches) return;
    if (!matches.length) {
        if (!busy) docNode(list, 'p', term ? 'No matching excluded files.' : 'No excluded files.').className = 'text-secondary';
        return;
    }
    for (const { path, name } of matches) {
        const row = docNode(list, 'div');
        docNode(row, 'code', path);
        row.append(restoreFileButton(path, name));
    }
}

// Keep punctuation in displayed titles, but treat common filename separators as spaces in searches.
function ignoredSearchText(text) {
    return text.toLowerCase().replace(/[._\s-]+/g, ' ').trim();
}

// Find in the draft without ever filtering the text that Save paths sends.
function findIgnoredPath(step) {
    const editor = document.getElementById('ignore-viewer-text');
    const query = document.getElementById('ignore-find').value;
    const term = ignoredSearchText(query);
    document.getElementById('ignore-find-clear').disabled = !query;
    if (!ignoredMedia.editing) return renderExcludedFiles(term);
    const rows = [];
    if (term) {
        editor.value.split('\n').forEach((path, row) => {
            if (ignoredSearchText(path).includes(term)) rows.push(row);
        });
    }
    const count = rows.length;
    const index = count && step !== 0 ? (ignoredMedia.findIndex + (step || 0) + count) % count : 0;
    ignoredMedia.findIndex = index;
    document.getElementById('ignore-find-prev').disabled = count < 2;
    document.getElementById('ignore-find-next').disabled = count < 2;
    document.getElementById('ignore-find-count').textContent = !term ? '' : count ? (index + 1) + ' of ' + count : 'No matches';
    if (!count) {
        editor.style.removeProperty('--found-row');
        return;
    }
    const row = rows[index];
    editor.style.setProperty('--found-row', row);
    // Typing in the editor must never move the caret or scroll away from it.
    if (step !== undefined) {
        const height = parseFloat(getComputedStyle(editor).lineHeight);
        editor.scrollTop = (row + 0.5) * height - editor.clientHeight / 2;
    }
}

async function readIgnoredPaths() {
    try {
        const text = await requestJson(`${API_BASE}/ignored/view`, { cache: 'no-store', responseType: 'text' });
        if (typeof text !== 'string') throw new Error('Invalid ignored paths response');
        const editor = document.getElementById('ignore-viewer-text');
        editor.value = editor.defaultValue = text;
        ignoredMedia.paths = text.split(/\r?\n/).filter(Boolean).map(path => ({
            path, name: ignoredMediaName(path), search: ignoredSearchText(path)
        }));
        ignoredMedia.error = '';
        return true;
    } catch (error) {
        ignoredMedia.error = 'Could not load excluded files. Try again.';
        if (!ignoreViewerDirty()) ignoredMedia.paths = null;
        showStatus(error?.message || 'Failed to load ignored paths. Try Reload.', 'error');
        return false;
    }
}

async function reloadIgnoreViewer() {
    if (ignoredMedia.busy) return;
    if (ignoreViewerDirty() && !await confirmAction('Reload excluded files?', {
        body: 'Discard your unsaved changes and reload the saved list?', confirmLabel: 'Reload'
    })) return;
    ignoredMedia.busy = true;
    ignoredMedia.error = '';
    updateIgnoreEditor();
    try {
        await readIgnoredPaths();
    } finally {
        ignoredMedia.busy = false;
        updateIgnoreEditor();
    }
}

function saveIgnoreViewer() {
    if (!ignoreViewerDirty()) return;
    return writeIgnoredPaths('PUT', { text: document.getElementById('ignore-viewer-text').value });
}

function removeIgnoreViewerItem(path) {
    if (ignoreViewerDirty() || !path) return;
    return writeIgnoredPaths('DELETE', { path });
}

async function writeIgnoredPaths(method, body) {
    if (ignoredMedia.busy || !ignoredMedia.paths) return;
    const remove = method === 'DELETE';
    ignoredMedia.busy = true;
    updateIgnoreEditor();
    try {
        await requestJson(`${API_BASE}/ignored/view${remove ? '/item' : ''}`, {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        if (!remove) document.getElementById('ignore-viewer-text').defaultValue = body.text;
        // The server trims lines and coalesces equivalent paths.
        await loadMedia();
        if (await readIgnoredPaths()) {
            showStatus(remove ? 'File exclusion removed' : 'File exclusions saved', 'success');
        }
    } catch (error) {
        showStatus(error?.message || 'Failed to update file exclusions', 'error');
    } finally {
        ignoredMedia.busy = false;
        updateIgnoreEditor();
    }
}

function showIgnoredPage(page) {
    ignoredMedia.page = Math.max(0, page);
    resetPageScroll(document.getElementById('ignore-viewer-items'));
    renderIgnoredList();
}

function renderIgnoredList() {
    const { paths, busy, error } = ignoredMedia;
    const draft = ignoreViewerDirty();
    const list = document.getElementById('ignore-viewer-items');
    const query = document.getElementById('ignored-query').value;
    const term = ignoredSearchText(query);
    document.getElementById('ignored-clear').disabled = !query;
    const hint = document.getElementById('ignored-removal-hint');
    hint.textContent = draft ? 'Save or discard your bulk edits in Settings → Library → Exclusions before restoring a file.'
        : 'Restore rescans the file. Folder exclusions still apply.';
    hint.classList.toggle('text-warning', draft);
    const matches = (paths || []).filter(item => item.search.includes(term));
    const direction = document.getElementById('ignored-sort').value === 'name-desc' ? -1 : 1;
    const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
    matches.sort((a, b) => direction * collator.compare(a.name, b.name));
    const limit = Number(document.getElementById('media-page-size').value) || 50;
    ignoredMedia.page = Math.min(ignoredMedia.page, Math.max(0, Math.ceil(matches.length / limit) - 1));
    const offset = ignoredMedia.page * limit;
    const page = matches.slice(offset, offset + limit);
    updateMediaPager(matches.length, offset, limit, page.length, busy, error);

    list.replaceChildren();
    if (!page.length) {
        const row = docNode(list, 'div');
        row.className = 'media-item';
        const message = paths === null ? (busy ? 'Loading excluded files\u2026' : error)
            : term ? 'No matching excluded files.' : 'No excluded files.';
        docNode(row, 'p', message).className = 'text-secondary';
        return;
    }
    for (const { path, name } of page) {
        const row = docNode(list, 'div');
        row.className = 'media-item';
        const info = docNode(row, 'div');
        info.className = 'media-info';
        docNode(info, 'p', name).className = 'media-name';
        docNode(info, 'p', path).className = 'media-path';
        row.append(restoreFileButton(path, name));
    }
}

async function ignoreItem(path) {
    if (ignoreViewerDirty() || ignoredMedia.busy) {
        showStatus(ignoredMedia.busy ? 'File exclusions are busy. Try again shortly.'
            : 'Save or discard your bulk edits in Settings → Library → Exclusions first.', 'warning');
        return false;
    }
    const pendingToken = beginMediaItemPending(path, 'ignore');
    ignoredMedia.busy = true;
    updateIgnoreEditor();
    try {
        await requestJson(`${API_BASE}/ignored`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path })
        });
        await loadMedia({ silent: true });
        showStatus('File excluded', 'success');
        return true;
    } catch (error) {
        console.error('Ignore failed:', error);
        showStatus(error?.message || 'Failed to exclude file', 'error');
        return false;
    } finally {
        if (activeTabId === 'settings' || mediaMode === 'excluded' || ignoredMedia.paths !== null) await readIgnoredPaths();
        ignoredMedia.busy = false;
        updateIgnoreEditor();
        finishMediaItemPending(pendingToken);
    }
}

async function rescanItem(path) {
    const safeId = makeSafeId(path);
    const el = document.getElementById(safeId);
    if (el) el.classList.add('scanning');
    const pendingToken = beginMediaItemPending(path, 'rescan');
    const pendingEl = document.getElementById(safeId);
    if (pendingEl) pendingEl.classList.add('scanning');

    try {
        const success = await scanSpecificFiles([path]);

        if (success) {
            showStatus('Item rescanned', 'success');
        } else {
            showStatus('Rescan failed', 'error');
        }
    } finally {
        finishMediaItemPending(pendingToken);
    }
}

async function deleteSubtitle(videoPath, lang, subtitlePath) {
    const confirmed = await confirmAction(
        'Delete Subtitle',
        {
            body: `Are you sure you want to delete the ${lang.toUpperCase()} subtitle?`,
            fileLabel: 'File:',
            filePath: subtitlePath
        }
    );

    if (!confirmed) return;

    const pendingToken = beginMediaItemPending(videoPath, 'delete-subtitle');

    try {
        showStatus(`Deleting subtitle: ${subtitlePath}`, 'info');
        await requestJson(`${API_BASE}/subtitles`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: videoPath,
                language: lang,
                subtitle_path: subtitlePath
            })
        });
        showStatus(`Deleted path: ${subtitlePath}`, 'success');
        await refreshMediaAfterMutation(videoPath, 'delete-subtitle');
    } catch (error) {
        console.error('Delete failed:', error);
        showStatus(error?.message || 'Delete failed', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
    }
}

async function toggleSubtitleBadSync(videoPath, subtitlePath, currentBadSync) {
    const nextBadSync = !Boolean(currentBadSync);
    const pendingToken = beginMediaItemPending(videoPath, 'toggle-bad-sync');

    try {
        const payload = await requestJson(`${API_BASE}/subtitles/bad-sync`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: String(videoPath || ''),
                subtitle_path: String(subtitlePath || ''),
                bad_sync: nextBadSync
            })
        });

        const confirmedBadSync = payload?.bad_sync === true;
        showStatus(confirmedBadSync
            ? (payload.remembered ? 'Bad sync marked and content remembered' : 'Bad sync marked. Could not fingerprint this file.')
            : 'Bad sync mark cleared. Rejection history is unchanged.', 'success');
        await refreshMediaAfterMutation(videoPath, 'toggle-bad-sync');
    } catch (error) {
        showStatus(error?.message || 'Failed to update bad sync flag', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
    }
}

async function copySubdirSubtitle(videoPath, subtitlePath, lang) {
    const pendingToken = beginMediaItemPending(videoPath, 'copy-subdir-subtitle');

    try {
        showStatus(`Copying subtitle: ${subtitlePath}`, 'info');
        const result = await requestJson(`${API_BASE}/subtitles/copy-subdir`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: videoPath,
                subtitle_path: subtitlePath,
                language: lang || null
            })
        });

        showStatus(`Copied subtitle: ${result.target_path}`, 'success');
        await refreshMediaAfterMutation(videoPath, 'copy-subdir-subtitle');
    } catch (error) {
        console.error('Copy subdirectory subtitle failed:', error);
        showStatus(error?.message || 'Copy subtitle failed', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
    }
}

async function confirmSubtitleRenameAction({ subtitlePath, intentLabel, targetPath = '' }) {
    const subtitleText = String(subtitlePath || '').trim();
    if (!subtitleText) {
        return false;
    }
    const intentText = String(intentLabel || 'Apply subtitle rename?').trim();
    const targetText = String(targetPath || '').trim();
    const body = targetText
        ? `${intentText} Target: ${targetText}`
        : intentText;
    return confirmAction('Rename Subtitle', {
        body,
        fileLabel: 'Current file:',
        filePath: subtitleText,
        confirmLabel: 'Rename',
        confirmButtonClass: 'btn-primary'
    });
}

async function renameSubtitleNormalized(videoPath, subtitlePath, normalizedLang, normalizedLanguageName, normalizedFlagsCsv, previewPath = null) {
    const languageToken = String(normalizedLang || '').trim().toUpperCase();
    const renameIntent = languageToken
        ? `Apply normalized rename (${languageToken})?`
        : 'Apply normalized rename?';
    const confirmed = await confirmSubtitleRenameAction({
        subtitlePath,
        intentLabel: renameIntent,
        targetPath: previewPath
    });
    if (!confirmed) return;

    const normalizedFlags = (normalizedFlagsCsv || '')
        .split(',')
        .map(flag => flag.trim())
        .filter(Boolean);
    const pendingToken = beginMediaItemPending(videoPath, 'rename-subtitle');
    try {
        showStatus(`Renaming subtitle: ${subtitlePath}`, 'info');
        const result = await requestJson(`${API_BASE}/subtitles/rename-normalized`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: videoPath,
                subtitle_path: subtitlePath,
                normalized_lang: normalizedLang,
                normalized_language_name: normalizedLanguageName || null,
                normalized_flags: normalizedFlags
            })
        });

        showStatus(`Renamed subtitle: ${result.new_path}`, 'success');
        await refreshMediaAfterMutation(videoPath, 'rename-subtitle-normalized');
    } catch (error) {
        console.error('Rename subtitle failed:', error);
        showStatus(error?.message || 'Rename subtitle failed', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
    }
}

function normalizeLanguageToken(value) {
    return String(value || '').trim().toLowerCase();
}

function isUnresolvedLanguage(value) {
    const token = normalizeLanguageToken(value);
    return token === '' || ['und', 'unknown', 'none', 'null', '?', '??', '???', 'n/a', 'na'].includes(token);
}

async function ensureLanguageCatalog() {
    if (availableLanguages) {
        return availableLanguages;
    }
    const languages = await requestJson(`${API_BASE}/languages`, { cache: 'no-store' });
    availableLanguages = Array.isArray(languages) ? languages : [];
    return availableLanguages;
}

function getQuickLanguageCodes() {
    const preferred = Array.isArray(currentSettings.languages) ? currentSettings.languages : [];
    const fallback = ['en', 'es', 'fr', 'de', 'it'];
    const selected = [];
    const seen = new Set();

    const appendIfNew = (code) => {
        const normalized = normalizeLanguageToken(code);
        if (!normalized || seen.has(normalized)) return;
        seen.add(normalized);
        selected.push(normalized);
    };

    preferred.forEach(appendIfNew);
    fallback.forEach(appendIfNew);

    return selected.slice(0, 5);
}

function setSubtitleLanguageInput(value) {
    const input = document.getElementById('subtitle-language-input');
    if (!input) return;
    input.value = value || '';
}

function renderSubtitleLanguagePicker(languages) {
    const datalist = document.getElementById('subtitle-language-options');
    const quick = document.getElementById('subtitle-language-quick');
    if (!datalist || !quick) return;

    datalist.replaceChildren();
    (languages || []).forEach(lang => {
        const code = String(lang.code || '');
        const name = String(lang.name || '');
        const byCodeOption = document.createElement('option');
        byCodeOption.value = code;
        byCodeOption.textContent = name;
        datalist.appendChild(byCodeOption);
        const byNameOption = document.createElement('option');
        byNameOption.value = name;
        byNameOption.textContent = code.toUpperCase();
        datalist.appendChild(byNameOption);
    });

    const byCode = new Map((languages || []).map(lang => [normalizeLanguageToken(lang.code), lang]));
    quick.replaceChildren();
    getQuickLanguageCodes().forEach((code) => {
        const lang = byCode.get(code);
        const label = lang ? `${lang.code.toUpperCase()} - ${lang.name}` : code.toUpperCase();
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-secondary btn-sm subtitle-language-quick-btn';
        button.dataset.action = 'set-subtitle-language-input';
        button.dataset.language = code;
        button.textContent = label;
        quick.appendChild(button);
    });
}

async function openSubtitleLanguageModal(videoPath, subtitlePath, rawLanguage) {
    subtitleLanguageModalState = {
        videoPath,
        subtitlePath
    };
    const modal = document.getElementById('subtitle-language-modal');
    const pathEl = document.getElementById('subtitle-language-modal-path');
    const previewEl = document.getElementById('subtitle-language-preview');
    const inputEl = document.getElementById('subtitle-language-input');
    const confirmBtn = document.getElementById('subtitle-language-confirm-btn');

    if (!modal || !pathEl || !previewEl || !inputEl || !confirmBtn) return;

    pathEl.textContent = subtitlePath;
    previewEl.textContent = 'Loading preview...';
    inputEl.value = isUnresolvedLanguage(rawLanguage) ? '' : String(rawLanguage || '').trim();
    confirmBtn.disabled = false;
    openModalOverlay(modal);

    try {
        const [languages, previewData] = await Promise.all([
            ensureLanguageCatalog(),
            requestJson(`${API_BASE}/subtitles/preview`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ subtitle_path: subtitlePath, max_lines: 200 })
            })
        ]);

        renderSubtitleLanguagePicker(languages);

        const suffix = previewData.truncated ? '\n\n[Preview truncated]' : '';
        previewEl.textContent = `${previewData.text || ''}${suffix}`;
    } catch (error) {
        console.error('Failed to open language modal:', error);
        previewEl.textContent = 'Failed to load subtitle preview.';
        showStatus(error?.message || 'Failed to open subtitle language editor', 'error');
    }
}

function closeSubtitleLanguageModal() {
    subtitleLanguageModalState = null;
    const modal = document.getElementById('subtitle-language-modal');
    const inputEl = document.getElementById('subtitle-language-input');
    closeModalOverlay(modal);
    if (inputEl) inputEl.value = '';
}

async function confirmSubtitleLanguageRename() {
    if (!subtitleLanguageModalState) return;
    const videoPath = subtitleLanguageModalState.videoPath;
    const subtitlePath = subtitleLanguageModalState.subtitlePath;
    const inputEl = document.getElementById('subtitle-language-input');
    const confirmBtn = document.getElementById('subtitle-language-confirm-btn');
    const languageInput = String(inputEl?.value || '').trim();
    if (!languageInput) {
        showStatus('Please select or enter a subtitle language', 'error');
        return;
    }

    const confirmed = await confirmSubtitleRenameAction({
        subtitlePath,
        intentLabel: `Apply manual language rename (${languageInput})?`
    });
    if (!confirmed) return;

    const pendingToken = beginMediaItemPending(videoPath, 'rename-subtitle');
    try {
        if (confirmBtn) confirmBtn.disabled = true;
        showStatus(`Renaming subtitle: ${subtitlePath}`, 'info');
        const result = await requestJson(`${API_BASE}/subtitles/rename-language`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: videoPath,
                subtitle_path: subtitlePath,
                language_input: languageInput
            })
        });

        closeSubtitleLanguageModal();
        showStatus(`Renamed subtitle: ${result.new_path}`, 'success');
        await refreshMediaAfterMutation(videoPath, 'rename-subtitle-language');
    } catch (error) {
        console.error('Manual subtitle rename failed:', error);
        showStatus(error?.message || 'Manual subtitle rename failed', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
        if (confirmBtn) confirmBtn.disabled = false;
    }
}

function formatDurationSeconds(value) {
    const seconds = Number(value || 0);
    if (!Number.isFinite(seconds) || seconds <= 0) return '0s';
    if (seconds < 60) return `${seconds.toFixed(1)}s`;
    const minutes = Math.floor(seconds / 60);
    const rem = Math.round(seconds % 60);
    return `${minutes}m ${rem}s`;
}

function formatRelativeAgeDays(value) {
    const days = Number(value);
    if (!Number.isFinite(days) || days < 0) {
        return { label: 'n/a', exact: null };
    }
    const roundedDays = Math.round(days);
    if (roundedDays < 14) {
        return { label: `${roundedDays}d`, exact: days };
    }
    const weeks = Math.round(roundedDays / 7);
    if (roundedDays < 60) {
        return { label: `${weeks}w`, exact: days };
    }
    const months = Math.floor(roundedDays / 30);
    if (roundedDays < 365) {
        return { label: `${months}m`, exact: days };
    }
    const years = Math.floor(roundedDays / 365);
    const remMonths = Math.floor((roundedDays % 365) / 30);
    if (remMonths > 0) {
        return { label: `${years}y ${remMonths}m`, exact: days };
    }
    return { label: `${years}y`, exact: days };
}

function renderLanguageBadgeList(tokens) {
    if (!Array.isArray(tokens) || tokens.length === 0) {
        return '<span class="text-secondary">none</span>';
    }
    const container = document.createElement('span');
    tokens.forEach((token) => {
        const normalized = normalizeLanguageToken(token) || String(token || '').trim().toLowerCase();
        const isUnresolved = isUnresolvedLanguage(normalized);
        const className = isUnresolved ? 'lang-tag lang-tag-und' : 'lang-tag';
        const badge = document.createElement('span');
        badge.className = className;
        if (isUnresolved) badge.title = 'Unknown subtitle language';
        badge.textContent = String(normalized || 'und').toUpperCase();
        container.appendChild(badge);
    });
    return container.innerHTML;
}

function truncateWithEllipsis(value, maxLength = 80) {
    const text = String(value || '');
    if (text.length <= maxLength) return text;
    return `${text.slice(0, Math.max(0, maxLength - 3))}...`;
}

function isKnownScoreValue(value) {
    if (value === null || value === undefined || typeof value === 'boolean') return false;
    if (typeof value === 'string' && !value.trim()) return false;
    return Number.isFinite(Number(value));
}

function formatSubtitleScoreText(scoreRaw, scorePercent) {
    const hasRaw = isKnownScoreValue(scoreRaw);
    const hasPercent = isKnownScoreValue(scorePercent);
    if (!hasRaw && !hasPercent) return 'n/a';
    if (hasRaw && hasPercent) {
        return `${Number(scoreRaw)} (${Number(scorePercent).toFixed(1)}%)`;
    }
    if (hasRaw) return String(Number(scoreRaw));
    return `${Number(scorePercent).toFixed(1)}%`;
}

function normalizeManualConflictRow(raw) {
    const item = raw && typeof raw === 'object' ? raw : {};
    return {
        conflict_id: String(item.conflict_id || '').trim(),
        video_path: String(item.video_path || '').trim(),
        target_path: String(item.target_path || '').trim(),
        language: normalizeLanguageToken(item.language) || String(item.language || '').trim().toLowerCase() || 'und',
        provider: String(item.provider || '').trim().toLowerCase() || 'n/a',
        candidate_score_raw: isKnownScoreValue(item.candidate_score_raw) ? Number(item.candidate_score_raw) : null,
        candidate_score_percent: isKnownScoreValue(item.candidate_score_percent) ? Number(item.candidate_score_percent) : null,
        existing_score_raw: isKnownScoreValue(item.existing_score_raw) ? Number(item.existing_score_raw) : null,
        existing_score_percent: isKnownScoreValue(item.existing_score_percent) ? Number(item.existing_score_percent) : null,
        existing_provider: String(item.existing_provider || '').trim().toLowerCase() || 'n/a',
        reason: String(item.reason || 'overwrite_conflict').trim().toLowerCase(),
    };
}

function manualConflictGetDecision(conflictId) {
    const state = manualConflictModalState;
    if (!state || !state.decisions) return 'reject';
    return state.decisions[String(conflictId || '').trim()] === 'accept' ? 'accept' : 'reject';
}

function manualConflictSetDecision(conflictId, decision) {
    const state = manualConflictModalState;
    if (!state || !state.decisions) return;
    const id = String(conflictId || '').trim();
    if (!id || !state.decisions[id]) return;
    state.decisions[id] = decision === 'accept' ? 'accept' : 'reject';
    renderManualConflictModalRows();
}

function manualConflictAcceptAll() {
    const state = manualConflictModalState;
    if (!state || !state.decisions) return;
    Object.keys(state.decisions).forEach((conflictId) => {
        state.decisions[conflictId] = 'accept';
    });
    renderManualConflictModalRows();
}

function manualConflictRejectAll() {
    const state = manualConflictModalState;
    if (!state || !state.decisions) return;
    Object.keys(state.decisions).forEach((conflictId) => {
        state.decisions[conflictId] = 'reject';
    });
    renderManualConflictModalRows();
}

function manualConflictSelectionSummary() {
    const state = manualConflictModalState;
    if (!state || !state.decisions) {
        return { total: 0, accepted: 0, rejected: 0 };
    }
    const all = Object.values(state.decisions);
    const accepted = all.filter((value) => value === 'accept').length;
    return {
        total: all.length,
        accepted,
        rejected: all.length - accepted
    };
}

function closeConflictPreview(restoreFocus = false) {
    if (manualConflictModalState) manualConflictModalState.preview = null;
    document.getElementById('conflict-preview').classList.add('hidden');
    document.getElementById('conflict-preview-path').textContent = '';
    document.getElementById('conflict-preview-content').replaceChildren();
    const index = manualConflictModalState?.previewIndex;
    if (restoreFocus && Number.isInteger(index)) {
        document.querySelector(`[data-action="manual-conflict-preview"][data-row-index="${index}"]`)?.focus();
    }
}

async function previewManualConflict(index) {
    const state = manualConflictModalState;
    const conflict = state?.conflicts[index];
    if (!conflict || !state.sessionId) return;
    const content = document.getElementById('conflict-preview-content');
    document.getElementById('conflict-preview').classList.remove('hidden');
    document.getElementById('conflict-preview-path').textContent = conflict.target_path;
    content.textContent = 'Loading subtitle excerpts…';
    const request = Symbol();
    state.preview = request;
    state.previewIndex = index;
    if (window.matchMedia('(max-width: 700px)').matches) {
        const preview = document.getElementById('conflict-preview');
        preview.querySelector('[data-action="close-conflict-preview"]')?.focus({ preventScroll: true });
        preview.scrollIntoView({ block: 'start' });
    }
    try {
        const payload = await requestJson(`${API_BASE}/download/conflicts/preview`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: state.sessionId, conflict_id: conflict.conflict_id })
        });
        if (manualConflictModalState !== state || state.preview !== request) return;
        content.replaceChildren();
        for (const [label, snippet] of [['Current', payload.current], ['Candidate', payload.candidate]]) {
            const column = document.createElement('div');
            const title = document.createElement('strong');
            title.textContent = label;
            const text = document.createElement('pre');
            text.textContent = snippet.lines.join('\n') || 'No text available';
            if (snippet.truncated) text.textContent += '\n…';
            column.append(title, text);
            content.appendChild(column);
        }
    } catch (error) {
        if (manualConflictModalState !== state || state.preview !== request) return;
        content.textContent = [404, 409].includes(error?.status)
            ? 'Preview is no longer current. Download again to compare fresh subtitles.'
            : error?.message || 'Preview unavailable';
    }
}

function labelMediaTableCells(root) {
    if (!root) return;
    // Derive the narrow layout's labels from the same headings as the desktop table.
    const tables = root.tagName === 'TABLE' ? [root] : root.querySelectorAll('.media-details-table');
    for (const table of tables) {
        const headers = table.tHead.rows[0].cells;
        for (const row of table.tBodies[0].rows) {
            if (row.cells.length !== headers.length) continue;
            for (const cell of row.cells) cell.dataset.label = headers[cell.cellIndex].textContent;
        }
    }
}

function renderManualConflictModalRows() {
    const state = manualConflictModalState;
    const tbody = document.getElementById('manual-conflict-table-body');
    const summaryEl = document.getElementById('manual-conflict-summary');
    if (!state || !tbody) return;

    if (!Array.isArray(state.conflicts) || state.conflicts.length === 0) {
        tbody.innerHTML = '<tr><td colspan="8" class="text-secondary">No conflicts to resolve.</td></tr>';
    } else {
        tbody.innerHTML = state.conflicts.map((conflict, conflictIndex) => {
            const decision = manualConflictGetDecision(conflict.conflict_id);
            const acceptActive = decision === 'accept' ? 'btn-primary' : 'btn-secondary';
            const rejectActive = decision === 'reject' ? 'btn-danger' : 'btn-secondary';
            const rowClass = decision === 'accept' ? 'manual-conflict-row-accept' : 'manual-conflict-row-reject';
            return `
                <tr class="${rowClass}" data-row-index="${conflictIndex}">
                    <td data-field="language"></td>
                    <td data-field="provider"></td>
                    <td data-field="new-score"></td>
                    <td data-field="old-provider"></td>
                    <td data-field="old-score"></td>
                    <td data-field="target-path"></td>
                    <td data-field="reason"></td>
                    <td>
                        <div class="manual-conflict-actions">
                            <button class="btn btn-sm btn-secondary" data-action="manual-conflict-preview" data-row-index="${conflictIndex}" aria-controls="conflict-preview">Compare</button>
                            <button class="btn btn-sm ${acceptActive}" data-action="manual-conflict-set-decision" data-row-index="${conflictIndex}" data-decision="accept">Accept</button>
                            <button class="btn btn-sm ${rejectActive}" data-action="manual-conflict-set-decision" data-row-index="${conflictIndex}" data-decision="reject">Reject</button>
                        </div>
                    </td>
                </tr>
            `;
        }).join('');
        tbody.querySelectorAll('[data-action="manual-conflict-set-decision"][data-row-index]').forEach((element) => {
            const conflict = state.conflicts[Number(element.dataset.rowIndex)];
            if (conflict) element.dataset.id = String(conflict.conflict_id || '');
        });
        tbody.querySelectorAll('tr[data-row-index]').forEach((row) => {
            const conflict = state.conflicts[Number(row.dataset.rowIndex)];
            if (!conflict) return;
            const values = {
                language: String(conflict.language || 'und').toUpperCase(),
                provider: String(conflict.provider || 'n/a'),
                'new-score': formatSubtitleScoreText(conflict.candidate_score_raw, conflict.candidate_score_percent),
                'old-provider': String(conflict.existing_provider || 'n/a'),
                'old-score': formatSubtitleScoreText(conflict.existing_score_raw, conflict.existing_score_percent),
                'target-path': String(conflict.target_path || 'n/a'),
                reason: String(conflict.reason || 'overwrite_conflict')
            };
            Object.entries(values).forEach(([field, value]) => {
                const cell = row.querySelector(`[data-field="${field}"]`);
                if (cell) {
                    cell.textContent = value;
                    if (field === 'target-path') cell.title = value;
                }
            });
        });
    }

    labelMediaTableCells(tbody.closest('table'));
    if (summaryEl) {
        const summary = manualConflictSelectionSummary();
        summaryEl.textContent = `Conflicts: ${summary.total} | Accept: ${summary.accepted} | Reject: ${summary.rejected}`;
    }
}

function closeManualConflictModal() {
    const state = manualConflictModalState;
    const modal = document.getElementById('manual-conflict-modal');
    closeModalOverlay(modal);
    if (!state) return;
    const resolver = state.resolve;
    closeConflictPreview();
    manualConflictModalState = null;
    if (typeof resolver === 'function') {
        resolver([]);
    }
}

function applyManualConflictDecisions() {
    const state = manualConflictModalState;
    const modal = document.getElementById('manual-conflict-modal');
    if (!state) {
        closeModalOverlay(modal);
        return;
    }
    const acceptedConflictIds = Object.entries(state.decisions || {})
        .filter(([, decision]) => decision === 'accept')
        .map(([conflictId]) => conflictId);
    const resolver = state.resolve;
    closeConflictPreview();
    manualConflictModalState = null;
    closeModalOverlay(modal);
    if (typeof resolver === 'function') {
        resolver(acceptedConflictIds);
    }
}

async function openManualConflictResolutionModal(conflictResolution, pathCount) {
    const modal = document.getElementById('manual-conflict-modal');
    const titleEl = document.getElementById('manual-conflict-title');
    const messageEl = document.getElementById('manual-conflict-message');
    const applyBtn = document.getElementById('manual-conflict-apply-btn');
    const rows = Array.isArray(conflictResolution?.conflicts)
        ? conflictResolution.conflicts.map(normalizeManualConflictRow).filter(row => !!row.conflict_id)
        : [];
    if (!modal || !applyBtn || rows.length === 0) {
        return [];
    }

    const scopeLabel = Number(pathCount || 0) === 1 ? 'item' : `${Number(pathCount || 0)} items`;
    if (titleEl) titleEl.textContent = 'Resolve Subtitle Conflicts';
    if (messageEl) {
        messageEl.textContent = `${rows.length} conflict(s) detected for ${scopeLabel}. Choose Accept to overwrite with the new subtitle, or Reject to keep the existing file.`;
    }

    return await new Promise((resolve) => {
        const decisions = {};
        rows.forEach((row) => {
            decisions[row.conflict_id] = 'reject';
        });
        manualConflictModalState = {
            sessionId: String(conflictResolution?.session_id || '').trim(),
            conflicts: rows,
            decisions,
            resolve
        };
        applyBtn.disabled = false;
        renderManualConflictModalRows();
        openModalOverlay(modal);
    });
}

function buildDetailsSubtitleActionsCell(mediaPath, subtitleEntry, options = {}) {
    const subtitlePath = String(subtitleEntry?.path || '').trim();
    if (!subtitlePath) return '';
    const subtitleForActions = {
        language: subtitleEntry.language,
        raw_language: subtitleEntry.raw_language || subtitleEntry.language,
        source: subtitleEntry.source,
        path: subtitlePath,
        detected_by_normalization: !!subtitleEntry.detected_by_normalization,
        normalized_lang: subtitleEntry.normalized_lang,
        normalized_language_name: subtitleEntry.normalized_language_name,
        normalized_flags: Array.isArray(subtitleEntry.normalized_flags) ? subtitleEntry.normalized_flags : [],
        rename_preview_path: subtitleEntry.rename_preview_path,
        needs_manual_language_assignment: subtitleEntry.needs_manual_language_assignment,
        bad_sync: subtitleEntry.bad_sync === true,
    };
    return buildSubtitleActionButtons(mediaPath, subtitleForActions, {
        includeBadSyncToggle: true,
        payloadOwner: options?.payloadOwner || 'media-details'
    });
}

function buildMediaDetailsTableRows(rows, emptyText, rowRenderer, colSpan = 5) {
    if (!Array.isArray(rows) || rows.length === 0) {
        return `<tr><td colspan="${Math.max(1, Number(colSpan) || 1)}" class="text-secondary">${escapeHtml(emptyText)}</td></tr>`;
    }
    return rows.map(rowRenderer).join('');
}

const MEDIA_DETAILS_SUBTITLE_SOURCE_ORDER = Object.freeze({
    local: 0,
    subdir: 1,
    embedded: 2,
    detected: 3,
});

function compareMediaDetailsSubtitleInventoryRows(left, right) {
    const leftLang = normalizeLanguageToken(left?.language) || String(left?.language || 'und').trim().toLowerCase() || 'und';
    const rightLang = normalizeLanguageToken(right?.language) || String(right?.language || 'und').trim().toLowerCase() || 'und';
    const langCmp = subtitleBadgeCollator.compare(leftLang, rightLang);
    if (langCmp !== 0) return langCmp;

    const leftSource = String(left?.source || 'local').trim().toLowerCase();
    const rightSource = String(right?.source || 'local').trim().toLowerCase();
    const leftSourceRank = Object.prototype.hasOwnProperty.call(MEDIA_DETAILS_SUBTITLE_SOURCE_ORDER, leftSource)
        ? MEDIA_DETAILS_SUBTITLE_SOURCE_ORDER[leftSource]
        : 99;
    const rightSourceRank = Object.prototype.hasOwnProperty.call(MEDIA_DETAILS_SUBTITLE_SOURCE_ORDER, rightSource)
        ? MEDIA_DETAILS_SUBTITLE_SOURCE_ORDER[rightSource]
        : 99;
    if (leftSourceRank !== rightSourceRank) return leftSourceRank - rightSourceRank;

    const leftPath = normalizeSubtitlePathForCompare(left?.path);
    const rightPath = normalizeSubtitlePathForCompare(right?.path);
    return subtitleBadgeCollator.compare(leftPath, rightPath);
}

function compareMediaDetailsOtherAvailableRows(left, right) {
    const leftLang = normalizeLanguageToken(left?.language) || String(left?.language || 'und').trim().toLowerCase() || 'und';
    const rightLang = normalizeLanguageToken(right?.language) || String(right?.language || 'und').trim().toLowerCase() || 'und';
    const leftIsUnd = leftLang === 'und';
    const rightIsUnd = rightLang === 'und';
    if (leftIsUnd !== rightIsUnd) return leftIsUnd ? -1 : 1;

    const sourceRank = (value) => {
        const source = String(value?.source || '').trim().toLowerCase();
        if (source === 'local') return 0;
        if (source === 'embedded') return 1;
        if (source === 'subdir') return 2;
        if (source === 'detected') return 3;
        return 99;
    };

    const leftSourceRank = sourceRank(left);
    const rightSourceRank = sourceRank(right);
    if (leftSourceRank !== rightSourceRank) return leftSourceRank - rightSourceRank;

    return compareMediaDetailsSubtitleInventoryRows(left, right);
}

function getMediaVerificationPlayerState() {
    if (!mediaDetailsModalState) return null;
    if (!mediaDetailsModalState.player || typeof mediaDetailsModalState.player !== 'object') {
        mediaDetailsModalState.player = {
            open: false,
            selectedSubtitlePath: '',
            subtitleEntries: [],
            mediaPath: String(mediaDetailsModalState.path || ''),
            errorMessage: '',
            runtimeHint: '',
            compatibilityHint: '',
            videoCodec: '',
            audioCodec: '',
            containerExt: ''
        };
    }
    return mediaDetailsModalState.player;
}

function getSelectedMediaVerificationSubtitleEntry() {
    const playerState = getMediaVerificationPlayerState();
    return playerState?.selectedEntry?.() || null;
}

function syncMediaVerificationPlayerStateFromPayload(payload) {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return;

    const media = payload?.media && typeof payload.media === 'object' ? payload.media : {};
    const mediaPath = String(media.path || mediaDetailsModalState?.path || '').trim();
    const compatibility = window.subtitleManagerFeatureFactories?.buildVerificationCompatibilityHint?.(
        mediaPath,
        media.video_codec,
        media.audio_codec
    ) || {};
    playerState.reconcileInventory?.({
        mediaPath,
        subtitleInventory: payload?.subtitle_inventory,
        compatibility,
        compareEntries: compareMediaDetailsSubtitleInventoryRows
    });
}

function getMediaVerificationSubtitleOptionLabel(entry) {
    const pathToken = String(entry?.path || '').split(/[\\/]/).pop() || String(entry?.path || '');
    const langToken = String(entry?.language || 'und').toUpperCase();
    const sourceToken = String(entry?.source || 'local');
    const playbackToken = entry?.supported ? '' : ' (unsupported playback)';
    const missingToken = entry?.subtitleExists === false ? ' [missing]' : '';
    const badSyncToken = entry?.badSync ? ' [bad sync]' : '';
    return `${langToken} - ${sourceToken} - ${pathToken}${playbackToken}${missingToken}${badSyncToken}`;
}

function buildMediaVerificationPlayerSubtitleOptionsHtml() {
    const playerState = getMediaVerificationPlayerState();
    const entries = Array.isArray(playerState?.subtitleEntries) ? playerState.subtitleEntries : [];
    const options = ['<option data-player-option="none" value="">No subtitle</option>'];
    entries.forEach((entry, index) => {
        options.push(`<option data-player-option-index="${index}" value=""></option>`);
    });
    return options.join('');
}

function applyMediaVerificationPlayerSubtitleOptions(root) {
    const select = root.querySelector('#media-verification-subtitle-select');
    if (!(select instanceof HTMLSelectElement)) return;
    const playerState = getMediaVerificationPlayerState();
    const selectedEntry = playerState?.selectedEntry?.();
    const entries = Array.isArray(playerState?.subtitleEntries) ? playerState.subtitleEntries : [];
    const noneOption = select.querySelector('[data-player-option="none"]');
    if (noneOption) {
        noneOption.value = '';
        noneOption.textContent = 'No subtitle';
        noneOption.selected = !selectedEntry;
    }
    select.querySelectorAll('option[data-player-option-index]').forEach((option) => {
        const entry = entries[Number(option.dataset.playerOptionIndex)];
        if (!entry) return;
        option.value = String(entry.path || '');
        option.textContent = getMediaVerificationSubtitleOptionLabel(entry);
        option.selected = entry === selectedEntry;
    });
}

function buildMediaVerificationPlayerHintText() {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return 'Player unavailable.';
    const entries = Array.isArray(playerState.subtitleEntries) ? playerState.subtitleEntries : [];
    const hintParts = [];
    if (playerState.errorMessage) {
        hintParts.push(playerState.errorMessage);
    }

    if (!entries.length) {
        hintParts.push('No external subtitle files found for this media item.');
    } else {
        const selectedEntry = getSelectedMediaVerificationSubtitleEntry();
        if (!selectedEntry) {
            hintParts.push('Playing without subtitles.');
        } else if (!selectedEntry.subtitleExists) {
            hintParts.push('Selected subtitle file no longer exists on disk.');
        } else if (!selectedEntry.supported) {
            hintParts.push(`Selected subtitle uses ${selectedEntry.extension || 'an unsupported'} format for browser rendering.`);
        } else {
            hintParts.push(`Selected subtitle: ${String(selectedEntry.language || 'und').toUpperCase()} (${selectedEntry.source}).`);
        }
    }

    if (playerState.compatibilityHint) {
        hintParts.push(playerState.compatibilityHint);
    }
    if (playerState.runtimeHint) {
        hintParts.push(playerState.runtimeHint);
    }
    return hintParts.filter(Boolean).join(' ').trim() || 'Playback guidance unavailable.';
}

function buildMediaVerificationPlayerActionsHtml(mediaPath, selectedEntry) {
    if (!selectedEntry || !selectedEntry.subtitleEntry) return '';
    const subtitleEntry = selectedEntry.subtitleEntry;
    const payloadOwner = 'media-details-player';
    return buildDetailsSubtitleActionsCell(mediaPath, subtitleEntry, { payloadOwner });
}

function renderMediaVerificationPlayerSection(mediaPath) {
    const playerState = getMediaVerificationPlayerState();
    const isOpen = !!playerState?.open;
    const selectedEntry = getSelectedMediaVerificationSubtitleEntry();
    const entries = Array.isArray(playerState?.subtitleEntries) ? playerState.subtitleEntries : [];
    const optionsHtml = buildMediaVerificationPlayerSubtitleOptionsHtml();
    const hintText = buildMediaVerificationPlayerHintText();
    const actionsHtml = buildMediaVerificationPlayerActionsHtml(mediaPath, selectedEntry);
    const openLabel = isOpen ? 'Hide Player' : 'Open Player';
    const panelClass = isOpen ? 'media-verification-player-panel' : 'media-verification-player-panel hidden';
    const selectableCount = entries.length;
    const selectableLabel = selectableCount === 1 ? '1 subtitle file' : `${selectableCount} subtitle files`;

    return `
        <div class="media-details-section">
            <h4>Verification Player (Experimental)</h4>
            <div class="media-verification-player-wrap">
                <div class="media-verification-player-toolbar">
                    <button id="btn-media-verification-player-toggle" class="btn btn-secondary btn-sm" data-action="toggle-media-verification-player">${openLabel}</button>
                    <span class="text-secondary small" data-text-binding="${registerMediaDetailsText(`External tracks: ${selectableLabel}`)}"></span>
                </div>
                <div id="media-verification-player-panel" class="${panelClass}">
                    <video id="media-verification-player-video" controls preload="metadata" playsinline class="media-verification-player-video"></video>
                    <div class="media-verification-player-controls">
                        <label for="media-verification-subtitle-select">Subtitle</label>
                        <select id="media-verification-subtitle-select" data-action="media-verification-subtitle-change">
                            ${optionsHtml}
                        </select>
                        <div id="media-verification-player-actions" class="details-subtitle-actions media-verification-inline-actions">${actionsHtml}</div>
                    </div>
                    <fieldset class="timing-controls" hidden>
                        <legend>Subtitle timing</legend>
                        <div class="timing-line">
                            <button type="button" class="btn btn-secondary btn-sm" data-step="-1000">−1 s</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-step="-100">−100 ms</button>
                            <label>Offset (ms) <input data-timing="offset" type="number" step="1" min="-300000" max="300000" value="0"></label>
                            <button type="button" class="btn btn-secondary btn-sm" data-step="100">+100 ms</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-step="1000">+1 s</button>
                        </div>
                        <p class="small text-secondary">Negative shows dialogue earlier. Positive shows it later. Use [ and ] for 100 ms or hold Shift for 1 s.</p>
                        <div class="timing-line">
                            <button type="button" class="btn btn-secondary btn-sm" data-timing="analyze">Analyze audio</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-timing="original">Original</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-timing="corrected">Corrected</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-timing="reset">Reset</button>
                            <button type="button" class="btn btn-primary btn-sm" data-timing="apply" disabled>Apply</button>
                            <button type="button" class="btn btn-secondary btn-sm" data-timing="restore">Restore</button>
                            <span role="status" data-timing="note"></span>
                        </div>
                        <p role="status" class="small" data-timing="analysis"></p>
                    </fieldset>
                    <p id="media-verification-player-hint" class="text-secondary small" data-text-binding="${registerMediaDetailsText(hintText)}"></p>
                </div>
            </div>
        </div>
    `;
}

function setMediaVerificationPlayerError(message) {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return;
    if (playerState.setError) playerState.setError(message);
    else playerState.errorMessage = String(message || '').trim();
    const hintEl = document.getElementById('media-verification-player-hint');
    if (hintEl) {
        hintEl.textContent = buildMediaVerificationPlayerHintText();
    }
}

function setMediaVerificationPlayerRuntimeHint(message) {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return;
    if (playerState.setRuntimeHint) playerState.setRuntimeHint(message);
    else playerState.runtimeHint = String(message || '').trim();
    const hintEl = document.getElementById('media-verification-player-hint');
    if (hintEl) {
        hintEl.textContent = buildMediaVerificationPlayerHintText();
    }
}

function stopMediaVerificationPlayer(options = {}) {
    const reset = options?.reset !== false;
    const playerState = getMediaVerificationPlayerState();
    const videoEl = document.getElementById('media-verification-player-video');
    if (videoEl instanceof HTMLVideoElement && playerState?.stopVideo) {
        playerState.stopVideo(videoEl, { reset });
    }
    if (playerState && reset) {
        playerState.resetMessages?.();
    }
}

function updateMediaVerificationPlayerActionsAndHint() {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return;
    const hintEl = document.getElementById('media-verification-player-hint');
    if (hintEl) {
        hintEl.textContent = buildMediaVerificationPlayerHintText();
    }
    const actionsEl = document.getElementById('media-verification-player-actions');
    if (actionsEl) {
        clearDelegatedActionPayloadOwner('media-details-player');
        const selectedEntry = getSelectedMediaVerificationSubtitleEntry();
        actionsEl.innerHTML = buildMediaVerificationPlayerActionsHtml(playerState.mediaPath, selectedEntry);
        applySubtitleActionMetadata(actionsEl);
    }
}

function updateMediaVerificationPlayerSubtitleSelectionFeedback(selectedEntry) {
    if (selectedEntry && !selectedEntry.supported) {
        setMediaVerificationPlayerError(
            `Selected subtitle uses ${selectedEntry.extension || 'an unsupported'} format for browser rendering.`
        );
    } else if (selectedEntry && !selectedEntry.subtitleExists) {
        setMediaVerificationPlayerError('Selected subtitle file no longer exists on disk.');
    } else {
        setMediaVerificationPlayerError('');
        setMediaVerificationPlayerRuntimeHint('');
    }
}

function loadMediaVerificationPlayerSelection() {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState || !playerState.open) return;
    const videoEl = document.getElementById('media-verification-player-video');
    if (!(videoEl instanceof HTMLVideoElement)) return;
    const mediaPath = String(playerState.mediaPath || '').trim();
    if (!mediaPath) return;
    const selectedEntry = getSelectedMediaVerificationSubtitleEntry();
    const result = playerState.syncVideoSource?.(videoEl, {
        sourceUrl: (path) => `${API_BASE}/media/stream?path=${encodeURIComponent(path)}`,
        trackUrl: (videoPath, subtitlePath) => `${API_BASE}/media/subtitles/vtt?video_path=${encodeURIComponent(videoPath)}&subtitle_path=${encodeURIComponent(subtitlePath)}`,
        baseUrl: window.location.href
    });
    if (result?.changed) updateMediaVerificationPlayerSubtitleSelectionFeedback(result.selected || selectedEntry);
    const target = { video_path: mediaPath, subtitle_path: selectedEntry?.path };
    const timingRequest = (suffix, values = {}) => requestJson(API_BASE + '/subtitles/timing' + suffix, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...target, ...values })
    });
    const refreshTrack = async () => {
        if (videoEl.isConnected && videoEl.dataset.subtitlePath === target.subtitle_path) {
            delete videoEl.dataset.subtitlePath;
            await refreshOpenMediaDetailsIfMatching(mediaPath, 'timing');
            loadMediaVerificationPlayerSelection();
        }
        await loadMedia();
    };
    window.subtitleManagerFeatureFactories?.bindTimingControls?.(videoEl, selectedEntry, {
        prepare: () => timingRequest(''),
        analyze: () => timingRequest('/analyze'),
        apply: async (version, offset_ms, proposal) => {
            if (!await confirmAction('Apply subtitle timing?', {
                body: (proposal ? 'Apply ' + proposal.correction + ' (' + proposal.confidence +
                    ' confidence), × ' + proposal.ratio.toFixed(6) + ', ' + offset_ms + ' ms' :
                    'Move dialogue ' + Math.abs(offset_ms) + ' ms ' + (offset_ms < 0 ? 'earlier' : 'later')) +
                    '. The current file will be backed up first.',
                fileLabel: 'Subtitle', filePath: target.subtitle_path, confirmLabel: 'Apply'
            })) return;
            await timingRequest('/apply', {version, offset_ms, use_analysis: !!proposal});
            await refreshTrack();
            showStatus('Subtitle timing updated.');
        },
        restore: async () => {
            await loadSubtitleBackups();
            const backup = subtitleBackupList?.backups.find(item =>
                item.video_path === mediaPath && item.original_path === target.subtitle_path);
            if (!backup) throw new Error('No retained backup for this subtitle.');
            if (await restoreSubtitleBackup(backup.id)) await refreshTrack();
        }
    });
}

function hydrateMediaVerificationPlayerAfterRender() {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState || !playerState.open) return;
    const videoEl = document.getElementById('media-verification-player-video');
    if (!(videoEl instanceof HTMLVideoElement)) return;
    if (!videoEl.dataset.eventsBound) {
        videoEl.addEventListener('error', () => {
            setMediaVerificationPlayerRuntimeHint(
                'Playback error. Likely cause: unsupported browser codec/container in native playback mode.'
            );
        });
        videoEl.addEventListener('stalled', () => {
            setMediaVerificationPlayerRuntimeHint(
                'Playback stalled. Likely cause: codec decode limits, high bitrate, or stream/network throughput.'
            );
        });
        videoEl.addEventListener('waiting', () => {
            setMediaVerificationPlayerRuntimeHint(
                'Playback is buffering. If this repeats often, media complexity may exceed browser decode capacity.'
            );
        });
        videoEl.addEventListener('canplay', () => {
            setMediaVerificationPlayerRuntimeHint('');
        });
        videoEl.addEventListener('playing', () => {
            setMediaVerificationPlayerRuntimeHint('');
        });
        videoEl.dataset.eventsBound = 'true';
    }
    loadMediaVerificationPlayerSelection();
    updateMediaVerificationPlayerActionsAndHint();
    applyMediaDetailsPendingState(
        document.getElementById('media-details-content'),
        playerState.mediaPath
    );
}

function toggleMediaVerificationPlayer() {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return;
    if (playerState.toggleOpen) playerState.toggleOpen();
    else playerState.open = !playerState.open;
    const panelEl = document.getElementById('media-verification-player-panel');
    if (panelEl) {
        panelEl.classList.toggle('hidden', !playerState.open);
    }
    const buttonEl = document.getElementById('btn-media-verification-player-toggle');
    if (buttonEl) {
        buttonEl.textContent = playerState.open ? 'Hide Player' : 'Open Player';
    }
    if (playerState.open) {
        hydrateMediaVerificationPlayerAfterRender();
    } else {
        stopMediaVerificationPlayer({ reset: true });
        updateMediaVerificationPlayerActionsAndHint();
    }
}

function onMediaVerificationSubtitleChange(pathValue) {
    const playerState = getMediaVerificationPlayerState();
    if (!playerState) return;
    if (playerState.setSelectedSubtitle) playerState.setSelectedSubtitle(pathValue);
    else playerState.selectedSubtitlePath = String(pathValue || '').trim();
    if (playerState.setError) playerState.setError('');
    else playerState.errorMessage = '';
    updateMediaVerificationPlayerActionsAndHint();
    loadMediaVerificationPlayerSelection();
}

const SEARCH_METADATA_FIELDS = Object.freeze(['type', 'title', 'series', 'year', 'season', 'episode']);

function searchMetadataIdentity(source, fallback = {}) {
    const value = source && typeof source === 'object' ? source : {};
    const fallbackValue = fallback && typeof fallback === 'object' ? fallback : {};
    const type = String(value.type ?? fallbackValue.type ?? 'video').trim().toLowerCase();
    return {
        type: ['movie', 'episode'].includes(type) ? type : 'video',
        title: value.title ?? fallbackValue.title ?? null,
        series: value.series ?? fallbackValue.series ?? null,
        year: value.year ?? fallbackValue.year ?? null,
        season: value.season ?? fallbackValue.season ?? null,
        episode: value.episode ?? fallbackValue.episode ?? null
    };
}

function searchMetadataPayload(payload) {
    const media = payload?.media && typeof payload.media === 'object' ? payload.media : {};
    const metadata = payload?.search_metadata && typeof payload.search_metadata === 'object'
        ? payload.search_metadata
        : {};
    const detected = searchMetadataIdentity(metadata.detected, media);
    const effective = searchMetadataIdentity(metadata.effective, detected);
    return {
        revision: String(metadata.revision || '').trim(),
        has_override: metadata.has_override === true,
        updated_at: metadata.updated_at || null,
        detected,
        effective,
        overrides: metadata.overrides && typeof metadata.overrides === 'object' ? metadata.overrides : null,
        search_safety: metadata.search_safety && typeof metadata.search_safety === 'object'
            ? metadata.search_safety
            : { identity_changed: false, suppressed_external_ids: [], hash_lookup_suppressed: false }
    };
}

function searchMetadataTypeLabel(type) {
    const normalized = String(type || '').trim().toLowerCase();
    if (normalized === 'movie') return 'Movie';
    if (normalized === 'episode') return 'TV episode';
    return 'Unknown';
}

function searchMetadataIdentityValue(field, identity) {
    const value = identity?.[field];
    if (value === null || value === undefined || value === '') return '—';
    if (field === 'type') return searchMetadataTypeLabel(value);
    if (field === 'year' || field === 'season' || field === 'episode') return String(value);
    return String(value);
}

function searchMetadataDraftFromIdentity(identity) {
    const value = searchMetadataIdentity(identity);
    return {
        type: ['movie', 'episode'].includes(value.type) ? value.type : '',
        title: value.title == null ? '' : String(value.title),
        series: value.series == null ? '' : String(value.series),
        year: value.year == null ? '' : String(value.year),
        season: value.season == null ? '' : String(value.season),
        episode: value.episode == null ? '' : String(value.episode)
    };
}

function searchMetadataControlText(value) {
    return String(value ?? '').replace(/\r?\n/g, ' ');
}

function renderSearchMetadataSummary(label, identity, className = '') {
    const fields = [
        ['type', 'Type'],
        ['title', 'Title'],
        ['series', 'Series'],
        ['year', 'Year'],
        ['season', 'Season'],
        ['episode', 'Episode']
    ];
    return `<div class="search-metadata-summary ${className}">
        <h5>${escapeHtml(label)}</h5>
        <dl class="search-metadata-values">
            ${fields.map(([field, fieldLabel]) => `<div><dt>${fieldLabel}</dt><dd>${escapeHtml(searchMetadataIdentityValue(field, identity))}</dd></div>`).join('')}
        </dl>
    </div>`;
}

function searchMetadataDraftValue(draft, field) {
    return searchMetadataControlText(draft?.[field] ?? '');
}

function renderSearchMetadataForm(state, metadata) {
    const editor = state?.edit || {};
    const draft = editor.draft || searchMetadataDraftFromIdentity(metadata.effective);
    const isEpisode = draft.type === 'episode';
    const isMovie = draft.type === 'movie';
    const error = String(editor.error || '').trim();
    const errorId = 'media-search-metadata-error';
    const errorCode = String(editor.errorCode || '').trim();
    const resetStale = state?.searchMetadataResetErrorCode === 'search_metadata_stale';
    const invalidField = String(editor.errorField || '').trim();
    const invalid = (field) => invalidField === field ? ' aria-invalid="true"' : '';
    const busy = editor.pending === true;
    return `<div class="search-metadata-editor" data-search-editor="true" aria-busy="${busy ? 'true' : 'false'}">
        <div class="search-metadata-form-grid">
            <label for="media-search-type">Type</label>
            <select id="media-search-type" data-search-editor-control="type" data-action="media-search-type-change" aria-describedby="${errorId}"${invalid('type')} ${busy ? 'disabled' : ''}>
                <option value="" ${!isMovie && !isEpisode ? 'selected' : ''}>Choose type</option>
                <option value="movie" ${isMovie ? 'selected' : ''}>Movie</option>
                <option value="episode" ${isEpisode ? 'selected' : ''}>TV episode</option>
            </select>
            ${isEpisode ? `
                <label for="media-search-series">Series</label>
                <input id="media-search-series" data-search-editor-control="series" data-action="media-search-field-input" type="text" maxlength="300" value="${escapeHtml(searchMetadataDraftValue(draft, 'series'))}" aria-describedby="${errorId}"${invalid('series')} ${busy ? 'disabled' : ''}>
            ` : `
                <label for="media-search-title">Title</label>
                <input id="media-search-title" data-search-editor-control="title" data-action="media-search-field-input" type="text" maxlength="300" value="${escapeHtml(searchMetadataDraftValue(draft, 'title'))}" aria-describedby="${errorId}"${invalid('title')} ${busy ? 'disabled' : ''}>
            `}
            <label for="media-search-year">Year <span class="text-secondary">(optional)</span></label>
            <input id="media-search-year" data-search-editor-control="year" data-action="media-search-field-input" type="text" inputmode="numeric" maxlength="4" value="${escapeHtml(searchMetadataDraftValue(draft, 'year'))}" aria-describedby="${errorId}"${invalid('year')} ${busy ? 'disabled' : ''}>
            ${isEpisode ? `
                <label for="media-search-season">Season</label>
                <input id="media-search-season" data-search-editor-control="season" data-action="media-search-field-input" type="text" inputmode="numeric" maxlength="3" value="${escapeHtml(searchMetadataDraftValue(draft, 'season'))}" aria-describedby="${errorId}"${invalid('season')} ${busy ? 'disabled' : ''}>
                <label for="media-search-episode">Episode</label>
                <input id="media-search-episode" data-search-editor-control="episode" data-action="media-search-field-input" type="text" inputmode="numeric" maxlength="4" value="${escapeHtml(searchMetadataDraftValue(draft, 'episode'))}" aria-describedby="${errorId}"${invalid('episode')} ${busy ? 'disabled' : ''}>
            ` : ''}
        </div>
        <div id="${errorId}" class="search-metadata-form-message ${error ? 'search-metadata-form-error' : 'text-secondary'}" role="${error ? 'alert' : 'status'}" aria-live="polite">${escapeHtml(error || 'Use the complete identity that providers should search for.')}</div>
        <div class="search-metadata-editor-actions">
            <button class="btn btn-primary" data-action="save-media-details-search" ${busy ? 'disabled' : ''}>${busy ? 'Saving…' : 'Save search metadata'}</button>
            <button class="btn btn-secondary" data-action="cancel-media-details-search" ${busy ? 'disabled' : ''}>Cancel</button>
            ${errorCode === 'search_metadata_stale' || resetStale ? '<button class="btn btn-secondary" data-action="reload-media-details-search" type="button">Reload details</button>' : ''}
        </div>
    </div>`;
}

function renderSearchMetadataSection(payload) {
    const metadata = searchMetadataPayload(payload);
    const state = mediaDetailsModalState;
    const active = metadata.has_override;
    const resetError = String(state?.searchMetadataResetError || '').trim();
    const resetStale = state?.searchMetadataResetErrorCode === 'search_metadata_stale';
    const editedBadge = active ? '<span class="badge badge-info">Edited</span>' : '';
    const safety = metadata.search_safety || {};
    const suppressed = Array.isArray(safety.suppressed_external_ids) ? safety.suppressed_external_ids : [];
    const safetyText = safety.identity_changed
        ? `Identity changed for search; hash lookup is suppressed${suppressed.length ? ` and ${suppressed.join(', ')} are not reused` : ''}.`
        : 'Detected identity and provider lookup facts are unchanged.';
    const editor = state?.edit ? renderSearchMetadataForm(state, metadata) : '';
    return `<div class="media-details-section search-metadata-section" id="media-search-metadata-section">
        <div class="search-metadata-heading">
            <div><h4>Search metadata ${editedBadge}</h4><p class="text-secondary small">${escapeHtml(safetyText)}</p></div>
            <div class="search-metadata-heading-actions">
                ${active ? `<button class="btn btn-secondary btn-sm" data-action="reset-media-details-search" ${state?.searchMetadataResetPending || resetStale ? 'disabled' : ''}>${state?.searchMetadataResetPending ? 'Resetting…' : 'Reset to detected'}</button>` : ''}
                ${resetStale && !state?.edit ? '<button class="btn btn-secondary btn-sm" data-action="reload-media-details-search" type="button">Reload details</button>' : ''}
                ${state?.edit ? '' : '<button class="btn btn-secondary btn-sm" data-action="edit-media-details-search">Edit search metadata</button>'}
            </div>
        </div>
        <p class="text-secondary small search-metadata-explanation">Changes apply to this file in every subtitle language. Saving or resetting clears its retry limits. No download starts now.</p>
        ${resetError ? `<div class="search-metadata-form-message search-metadata-form-error" role="alert" aria-live="polite">${escapeHtml(resetError)}</div>` : ''}
        <div class="search-metadata-comparison">
            ${renderSearchMetadataSummary('Detected', metadata.detected, 'search-metadata-detected')}
            ${renderSearchMetadataSummary(`Effective${active ? ' · Edited' : ''}`, metadata.effective, 'search-metadata-effective')}
        </div>
        ${state?.edit ? editor : ''}
        <p class="text-tertiary small search-metadata-updated">${active && metadata.updated_at ? `Updated ${escapeHtml(formatDateMinutes(metadata.updated_at))}` : 'No saved correction'}</p>
    </div>`;
}

function getSearchMetadataEditState() {
    return mediaDetailsModalState?.edit || null;
}

function getSearchMetadataDraftFromDom() {
    const editor = getSearchMetadataEditState();
    const draft = { ...(editor?.draft || {}) };
    const read = (id, field) => {
        const element = document.getElementById(id);
        if (element && typeof element.value !== 'undefined') draft[field] = String(element.value ?? '');
    };
    read('media-search-type', 'type');
    if (draft.type === 'episode') read('media-search-series', 'series');
    else read('media-search-title', 'title');
    read('media-search-year', 'year');
    if (draft.type === 'episode') {
        read('media-search-season', 'season');
        read('media-search-episode', 'episode');
    }
    return draft;
}

function searchMetadataStrictInteger(value, label, minimum, maximum, allowNull = false) {
    const raw = String(value ?? '').trim();
    if (!raw && allowNull) return { value: null };
    if (!/^-?\d+$/.test(raw)) return { error: `${label} must be a whole number${allowNull ? ' or blank' : ''}.` };
    const parsed = Number(raw);
    if (!Number.isSafeInteger(parsed) || parsed < minimum || parsed > maximum) {
        return { error: `${label} must be between ${minimum} and ${maximum}.` };
    }
    return { value: parsed };
}

function searchMetadataStrictText(value, label) {
    const text = String(value ?? '').trim();
    if (!text) return { error: `${label} is required.` };
    if (text.length > 300) return { error: `${label} must be 300 characters or fewer.` };
    if (/[\u0000-\u001f\u007f]/u.test(text)) return { error: `${label} contains an invalid control character.` };
    return { value: text };
}

function validateSearchMetadataDraft(rawDraft) {
    const draft = rawDraft && typeof rawDraft === 'object' ? rawDraft : {};
    const type = String(draft.type || '').trim().toLowerCase();
    if (!['movie', 'episode'].includes(type)) return { error: 'Choose Movie or TV episode.' };
    const year = searchMetadataStrictInteger(draft.year, 'Year', 1800, 2199, true);
    if (year.error) return { error: year.error, field: 'year' };
    if (type === 'movie') {
        const title = searchMetadataStrictText(draft.title, 'Title');
        if (title.error) return { error: title.error, field: 'title' };
        return { values: { type, title: title.value, year: year.value } };
    }
    const series = searchMetadataStrictText(draft.series, 'Series');
    if (series.error) return { error: series.error, field: 'series' };
    const season = searchMetadataStrictInteger(draft.season, 'Season', 0, 999);
    if (season.error) return { error: season.error, field: 'season' };
    const episode = searchMetadataStrictInteger(draft.episode, 'Episode', 1, 9999);
    if (episode.error) return { error: episode.error, field: 'episode' };
    return { values: { type, series: series.value, year: year.value, season: season.value, episode: episode.value } };
}

function searchMetadataErrorCode(error) {
    return String(error?.payload?.code || error?.data?.code || '').trim();
}

function setSearchMetadataEditorError(message, code = '') {
    const editor = getSearchMetadataEditState();
    if (!editor) return;
    editor.error = String(message || '').trim();
    editor.errorCode = String(code || '').trim();
    const errorEl = document.getElementById('media-search-metadata-error');
    if (errorEl) {
        errorEl.textContent = editor.error || 'Use the complete identity that providers should search for.';
        errorEl.classList.toggle('search-metadata-form-error', !!editor.error);
        errorEl.classList.toggle('text-secondary', !editor.error);
        errorEl.setAttribute('role', editor.error ? 'alert' : 'status');
    }
}

function focusSearchMetadataField(field = null) {
    const id = field === 'series' ? 'media-search-series'
        : field === 'year' ? 'media-search-year'
            : field === 'season' ? 'media-search-season'
                : field === 'episode' ? 'media-search-episode' : 'media-search-title';
    const element = document.getElementById(id);
    if (element && typeof element.focus === 'function') element.focus();
}

function focusSearchMetadataAction(action) {
    const element = document.querySelector(`[data-action="${action}"]`);
    if (element && typeof element.focus === 'function') element.focus();
}

function remountMediaDetailsContent() {
    const contentEl = document.getElementById('media-details-content');
    if (!contentEl || !mediaDetailsModalState?.detailsPayload) return;
    mountMediaDetailsContent(contentEl, mediaDetailsModalState.detailsPayload);
}

function beginMediaSearchMetadataEdit() {
    const state = mediaDetailsModalState;
    if (!state?.detailsPayload || state.edit?.pending) return;
    const metadata = searchMetadataPayload(state.detailsPayload);
    state.edit = {
        draft: searchMetadataDraftFromIdentity(metadata.effective),
        expectedRevision: metadata.revision,
        dirty: false,
        pending: false,
        error: '',
        errorCode: '',
        errorField: '',
        requestSequence: 0
    };
    remountMediaDetailsContent();
    focusSearchMetadataField(metadata.effective.type === 'episode' ? 'series' : 'title');
}

function cancelMediaSearchMetadataEdit() {
    const state = mediaDetailsModalState;
    if (!state?.edit || state.edit.pending) return;
    state.edit = null;
    remountMediaDetailsContent();
    focusSearchMetadataAction('edit-media-details-search');
}

function onMediaSearchMetadataTypeChange(type) {
    const editor = getSearchMetadataEditState();
    if (!editor || editor.pending) return;
    const draft = getSearchMetadataDraftFromDom();
    const normalized = String(type || '').trim().toLowerCase();
    editor.draft = { ...draft, type: ['movie', 'episode'].includes(normalized) ? normalized : 'movie' };
    editor.dirty = true;
    editor.error = '';
    editor.errorCode = '';
    editor.errorField = '';
    remountMediaDetailsContent();
    focusSearchMetadataField(editor.draft.type === 'episode' ? 'series' : 'title');
}

function onMediaSearchMetadataFieldInput(element) {
    const editor = getSearchMetadataEditState();
    if (!editor || editor.pending) return;
    const field = String(element?.dataset?.searchEditorControl || '').trim();
    if (!SEARCH_METADATA_FIELDS.includes(field)) return;
    editor.draft = { ...editor.draft, [field]: String(element?.value ?? '') };
    editor.dirty = true;
    if (editor.error) {
        setSearchMetadataEditorError('');
        editor.errorField = '';
    }
}

async function refreshAfterSearchMetadataMutation(path) {
    const refreshed = await loadMedia({ silent: true });
    if (!refreshed) showStatus('Correction saved, but the media library could not be refreshed', 'warning');
    await refreshOpenMediaDetailsIfMatching(path, 'search-metadata');
}

async function saveMediaSearchMetadata() {
    const state = mediaDetailsModalState;
    const editor = state?.edit;
    const path = String(state?.path || '').trim();
    if (!state || !editor || editor.pending || !path) return;
    const draft = getSearchMetadataDraftFromDom();
    editor.draft = draft;
    const validation = validateSearchMetadataDraft(draft);
    if (validation.error) {
        editor.error = validation.error;
        editor.errorCode = 'validation';
        editor.errorField = validation.field || '';
        remountMediaDetailsContent();
        focusSearchMetadataField(validation.field);
        return;
    }
    const requestSequence = Number(editor.requestSequence || 0) + 1;
    editor.requestSequence = requestSequence;
    editor.pending = true;
    editor.error = '';
    editor.errorCode = '';
    remountMediaDetailsContent();
    try {
        await requestJson(`${API_BASE}/media/search-metadata`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path, expected_revision: editor.expectedRevision || '', overrides: validation.values })
        });
        if (mediaDetailsModalState !== state || !isSameMediaPath(mediaDetailsModalState?.path, path) || state.edit !== editor || editor.requestSequence !== requestSequence) return;
        state.searchMetadataResetError = '';
        state.searchMetadataResetErrorCode = '';
        state.edit = null;
        await refreshAfterSearchMetadataMutation(path);
        if (mediaDetailsModalState === state && isSameMediaPath(state.path, path)) {
            focusSearchMetadataAction('edit-media-details-search');
            showStatus('Search corrections saved. No download was started.', 'success');
        }
    } catch (error) {
        if (mediaDetailsModalState !== state || !isSameMediaPath(mediaDetailsModalState?.path, path) || state.edit !== editor || editor.requestSequence !== requestSequence) return;
        editor.pending = false;
        const code = searchMetadataErrorCode(error);
        editor.errorCode = code;
        editor.errorField = '';
        editor.error = code === 'search_metadata_stale'
            ? 'Media details changed; reload before saving.'
            : (error?.message || 'Search metadata could not be saved.');
        remountMediaDetailsContent();
    }
}

async function resetMediaSearchMetadata() {
    const state = mediaDetailsModalState;
    const path = String(state?.path || '').trim();
    const editor = state?.edit;
    if (!state || editor?.pending || state.searchMetadataResetPending || state.searchMetadataResetErrorCode === 'search_metadata_stale' || !path) return;
    const metadata = searchMetadataPayload(state.detailsPayload);
    const requestSequence = Number(state.searchMetadataResetSequence || 0) + 1;
    state.searchMetadataResetSequence = requestSequence;
    state.searchMetadataResetPending = true;
    state.searchMetadataResetError = '';
    state.searchMetadataResetErrorCode = '';
    if (editor) editor.pending = true;
    remountMediaDetailsContent();
    try {
        await requestJson(`${API_BASE}/media/search-metadata`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path, expected_revision: editor?.expectedRevision || metadata.revision || '' })
        });
        if (mediaDetailsModalState !== state || !isSameMediaPath(mediaDetailsModalState?.path, path) || state.searchMetadataResetSequence !== requestSequence) return;
        state.searchMetadataResetPending = false;
        state.searchMetadataResetError = '';
        state.searchMetadataResetErrorCode = '';
        state.edit = null;
        await refreshAfterSearchMetadataMutation(path);
        if (mediaDetailsModalState === state && isSameMediaPath(state.path, path)) {
            focusSearchMetadataAction('edit-media-details-search');
            showStatus('Search corrections reset to detected values. No download was started.', 'success');
        }
    } catch (error) {
        if (mediaDetailsModalState !== state || !isSameMediaPath(mediaDetailsModalState?.path, path) || state.searchMetadataResetSequence !== requestSequence) return;
        state.searchMetadataResetPending = false;
        const code = searchMetadataErrorCode(error);
        state.searchMetadataResetErrorCode = code;
        state.searchMetadataResetError = code === 'search_metadata_stale'
            ? 'Media details changed; reload before resetting. Reload details to get a fresh revision.'
            : (error?.message || 'Search metadata could not be reset.');
        if (state.edit) {
            state.edit.pending = false;
            state.edit.errorCode = code;
            state.edit.errorField = '';
            state.edit.error = state.searchMetadataResetError;
            remountMediaDetailsContent();
        } else {
            remountMediaDetailsContent();
        }
    }
}

async function reloadMediaSearchMetadata() {
    const state = mediaDetailsModalState;
    const path = String(state?.path || '').trim();
    if (!state || !path || state.edit?.pending) return;
    state.searchMetadataResetPending = false;
    state.searchMetadataResetError = '';
    state.searchMetadataResetErrorCode = '';
    state.edit = null;
    remountMediaDetailsContent();
    await fetchAndRenderMediaDetails(path, { showLoading: false, reason: 'reload-search-metadata' });
}

async function searchSubtitleCandidates(action, token = '') {
    const state = mediaDetailsModalState;
    const panel = document.getElementById('subtitle-candidates');
    if (!panel || !state?.path || panel.getAttribute('aria-busy') === 'true') return;
    if (action === 'download') {
        await downloadSingle(state.path, token);
        await refreshOpenMediaDetailsIfMatching(state.path, 'chosen-subtitle');
        return;
    }
    const message = panel.querySelector('[role="status"]');
    const list = panel.querySelector('.candidate-results');
    const sample = panel.querySelector('.candidate-sample');
    sample.replaceChildren();
    if (!token) list.replaceChildren();
    message.textContent = token ? 'Loading preview…' : 'Searching enabled providers…';
    panel.setAttribute('aria-busy', 'true');
    panel.querySelectorAll('button').forEach(button => { button.disabled = true; });
    try {
        const response = await requestJson(API_BASE + '/subtitles/candidates' + (token ? '/choose' : ''), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(token ? { path: state.path, token, action } : { path: state.path })
        });
        if (!panel.isConnected || state !== mediaDetailsModalState) return;
        if (token) {
            for (const [label, text] of [['Current subtitle', response.current], ['Candidate', response.candidate]]) {
                if (!text) continue;
                const cell = document.createElement('div');
                const lines = document.createElement('pre');
                cell.textContent = label;
                lines.textContent = text;
                cell.appendChild(lines);
                sample.appendChild(cell);
            }
            message.textContent = 'Preview only. Download checks the selected result again.';
            sample.scrollIntoView({ block: 'nearest' });
            return;
        }
        const totals = Object.entries(response.counts || {}).map(([lang, count]) =>
            lang + ' ' + (response.eligible?.[lang] || 0) + '/' + count).join(' · ');
        const facts = response.evidence || {};
        message.textContent = [
            'Eligible before download · ' + totals,
            facts.fps && Number(facts.fps).toFixed(3) + ' fps',
            facts.duration && Math.round(facts.duration / 60) + ' min',
            facts.hash_providers?.length && 'Hash available',
            response.candidates.length ? 'Top 30 per language · valid for 10 minutes' : 'No eligible candidates (' + response.outcome + ')'
        ].filter(Boolean).join(' · ');
        for (const row of response.candidates) {
            const item = document.createElement('div');
            item.className = 'candidate-row';
            const details = document.createElement('div');
            const title = document.createElement('strong');
            title.textContent = [row.language.toUpperCase(), row.provider, row.percent + '%', row.release].filter(Boolean).join(' · ');
            const evidence = document.createElement('div');
            evidence.className = 'text-secondary small';
            evidence.textContent = [row.matches.join(', '), row.fps && row.fps + ' fps',
                row.hearing_impaired && 'Hearing impaired', row.machine_translated && 'Machine translated'].filter(Boolean).join(' · ');
            details.append(title, evidence);
            item.appendChild(details);
            for (const label of ['Preview', 'Download']) {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'btn btn-secondary btn-sm';
                button.textContent = label;
                button.dataset.action = 'subtitle-candidate';
                button.dataset.intent = label.toLowerCase();
                button.dataset.token = row.token;
                item.appendChild(button);
            }
            list.appendChild(item);
        }
    } catch (error) {
        message.textContent = error.message || 'Provider request failed';
    } finally {
        panel.setAttribute('aria-busy', 'false');
        panel.querySelectorAll('button').forEach(button => { button.disabled = false; });
    }
}

async function clearRejectedSubtitles(language) {
    const path = mediaDetailsModalState?.path;
    if (!path || !await confirmAction('Clear history', 'Allow previously rejected ' + language + ' subtitles for this video again?')) return;
    try {
        await requestJson(API_BASE + '/subtitles/rejections/clear', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video_path: path, language })
        });
        await refreshOpenMediaDetailsIfMatching(path);
    } catch (error) {
        showStatus(error.message || 'Failed to clear rejection history', 'error');
    }
}

function subtitleInventoryLabel(entry) {
    const path = String(entry.path || '');
    if (path) return entry.subtitle_exists === false ? `[not found] ${path}` : path;
    const track = entry.track;
    if (!track) return '';
    return [
        Number.isInteger(track.stream_index) ? `Stream ${track.stream_index}` : '',
        Number.isInteger(track.track_number) ? `Track ${track.track_number}` : '',
        String(track.codec || '').toUpperCase(), track.kind,
        track.forced && 'Forced', track.hearing_impaired && 'Hearing impaired',
        track.default && 'Default', track.title
    ].filter(Boolean).join(' · ');
}

function renderMediaDetailsContent(payload) {
    clearDelegatedActionPayloadOwner('media-details');
    clearDelegatedActionPayloadOwner('media-details-player');
    clearMediaDetailsTextBindings();
    const media = payload?.media || {};
    const subtitleInventory = Array.isArray(payload?.subtitle_inventory) ? payload.subtitle_inventory : [];
    const lastDownload = payload?.last_download && typeof payload.last_download === 'object' ? payload.last_download : null;
    const automationBackoff = payload?.automation_backoff && typeof payload.automation_backoff === 'object'
        ? payload.automation_backoff
        : {};
    const nextAuto = payload?.next_auto_attempt && typeof payload.next_auto_attempt === 'object'
        ? payload.next_auto_attempt
        : {};
    const agePolicy = payload?.age_policy && typeof payload.age_policy === 'object' ? payload.age_policy : {};

    const mediaType = String(media.type || 'video').trim().toLowerCase();
    const typeLabel = mediaType === 'movie' ? 'Movie' : (mediaType === 'episode' ? 'TV Show' : 'Unknown');
    const fileAge = formatRelativeAgeDays(agePolicy.file_age_days);
    const fileAgeTitle = fileAge.exact != null ? `${Number(fileAge.exact).toFixed(1)} days` : '';
    const releaseAgeLabel = Number.isFinite(Number(agePolicy.release_age_years))
        ? `${Number(agePolicy.release_age_years)} years`
        : 'n/a';
    const nextAutoLabel = nextAuto.next_attempt_at ? formatDateMinutes(nextAuto.next_attempt_at) : 'n/a';
    const nextEligibleLabel = nextAuto.next_eligible_at ? formatDateMinutes(nextAuto.next_eligible_at) : 'n/a';
    const missingLanguages = Array.isArray(nextAuto.missing_languages) ? nextAuto.missing_languages : [];
    const retiredLanguages = Array.isArray(nextAuto.retired_languages) ? nextAuto.retired_languages : [];
    const missingDesiredBadges = renderLanguageBadgeList(missingLanguages);
    const retiredLanguageBadges = renderLanguageBadgeList(retiredLanguages);
    const desiredLanguageKeys = normalizeStringList((currentSettings.languages || []).map(normalizeLanguageToken));
    const lifecycleStates = Object.values(automationBackoff).filter(value => value && typeof value === 'object');
    const firstLifecycleState = lifecycleStates.find(value => value.first_seen_at || value.known_age_days != null) || null;
    const firstSeenLabel = firstLifecycleState?.first_seen_at ? formatDateMinutes(firstLifecycleState.first_seen_at) : 'n/a';
    const knownAge = formatRelativeAgeDays(firstLifecycleState?.known_age_days);
    const knownAgeTitle = knownAge.exact != null ? `${Number(knownAge.exact).toFixed(1)} days` : '';

    const renderSubtitleInventoryDataRow = (entry) => {
        const languageToken = normalizeLanguageToken(entry.language) || String(entry.language || 'und').trim().toLowerCase() || 'und';
        const sourceRaw = String(entry.source || 'local').trim().toLowerCase();
        const languageBadgeClass = sourceRaw === 'embedded' ? 'lang-tag lang-tag-embedded' : 'lang-tag';
        const languageBadge = `<span class="${languageBadgeClass}"${sourceRaw === 'embedded' ? ' title="Embedded subtitle track"' : ''} data-text-binding="${registerMediaDetailsText(languageToken.toUpperCase())}"></span>`;
        const badSyncBadge = isSubtitleBadSync(entry?.bad_sync) ? renderSubtitleBadSyncBadge() : '';
        const sourceBinding = registerMediaDetailsText(sourceRaw);
        const subtitlePath = String(entry.path || '');
        const subtitleMissing = Boolean(subtitlePath) && entry?.subtitle_exists === false;
        const reason = coverageReasonLabels[entry.coverage?.reason];
        const subtitlePathLabel = [subtitleInventoryLabel(entry), reason].filter(Boolean).join(' - ');
        const pathCellClass = subtitleMissing ? 'media-details-path-missing' : '';
        const providerRaw = String(entry.provider || '').trim();
        const providerBinding = registerMediaDetailsText(providerRaw);
        const hasScoreValue = (Number.isFinite(Number(entry.score_raw)) && Number(entry.score_raw) > 0)
            || (Number.isFinite(Number(entry.score_percent)) && Number(entry.score_percent) > 0);
        const scoreText = hasScoreValue ? formatSubtitleScoreText(entry.score_raw, entry.score_percent) : '';
        const scoreBinding = registerMediaDetailsText(scoreText);
        const matchesList = Array.isArray(entry.matches)
            ? entry.matches.map(token => String(token || '').trim()).filter(Boolean)
            : [];
        const matchesFull = matchesList.join(', ');
        const matchesDisplay = matchesFull ? truncateWithEllipsis(matchesFull, 80) : '';
        const matchesBinding = registerMediaDetailsText(matchesDisplay, matchesFull);
        const modifiedNumeric = Number(entry.modified_time);
        const modified = Number.isFinite(modifiedNumeric) && modifiedNumeric > 0
            ? formatDate(Number(entry.modified_time) * 1000)
            : '';
        const sizeNumeric = Number(entry.size);
        const sizeText = Number.isFinite(sizeNumeric) && sizeNumeric > 0 ? formatBytes(sizeNumeric) : '';
        const actions = buildDetailsSubtitleActionsCell(media.path || '', entry);
        return `
            <tr>
                <td><span class="media-details-lang-badges">${languageBadge}${badSyncBadge}</span></td>
                <td data-text-binding="${sourceBinding}"></td>
                <td class="${pathCellClass}" data-text-binding="${registerMediaDetailsText(subtitlePathLabel, subtitlePathLabel)}"></td>
                <td data-text-binding="${providerBinding}"></td>
                <td data-text-binding="${scoreBinding}"></td>
                <td data-text-binding="${matchesBinding}"></td>
                <td data-text-binding="${registerMediaDetailsText(modified)}"></td>
                <td data-text-binding="${registerMediaDetailsText(sizeText)}"></td>
                <td>
                    <span class="details-subtitle-actions">${actions}</span>
                </td>
            </tr>
        `;
    };

    const renderSubtitleInventorySectionRows = (title, rows, emptyText) => {
        const sectionLabel = escapeHtml(title);
        if (!Array.isArray(rows) || rows.length === 0) {
            return `
                <tr class="media-details-section-divider"><td colspan="9">${sectionLabel}</td></tr>
                <tr class="media-details-section-empty"><td colspan="9" class="text-secondary">${escapeHtml(emptyText)}</td></tr>
            `;
        }
        return `
            <tr class="media-details-section-divider"><td colspan="9">${sectionLabel}</td></tr>
            ${rows.map(renderSubtitleInventoryDataRow).join('')}
        `;
    };

    const sortedSubtitleInventory = subtitleInventory.slice().sort(compareMediaDetailsSubtitleInventoryRows);
    let subtitleRows = `<tr><td colspan="9" class="text-secondary">No subtitle entries available.</td></tr>`;
    if (sortedSubtitleInventory.length > 0) {
        if (desiredLanguageKeys.length === 0) {
            subtitleRows = renderSubtitleInventorySectionRows(
                'All available subtitles',
                sortedSubtitleInventory,
                'No subtitle entries available.'
            );
        } else {
            const desiredRows = [];
            const otherRows = [];
            for (const entry of sortedSubtitleInventory) {
                const languageToken = normalizeLanguageToken(entry?.language) || String(entry?.language || 'und').trim().toLowerCase() || 'und';
                const matchesDesired = desiredLanguageKeys.some(desired => hasDesiredLanguageMatch(new Set([languageToken]), desired));
                if (matchesDesired) {
                    desiredRows.push(entry);
                } else {
                    otherRows.push(entry);
                }
            }
            subtitleRows = (
                renderSubtitleInventorySectionRows('Desired languages', desiredRows, 'No desired-language subtitle entries.') +
                renderSubtitleInventorySectionRows(
                    'Other available',
                    otherRows.slice().sort(compareMediaDetailsOtherAvailableRows),
                    'No other available subtitle entries.'
                )
            );
        }
    }

    const backoffRows = buildMediaDetailsTableRows(
        Object.entries(automationBackoff).sort((a, b) => String(a[0]).localeCompare(String(b[0]))),
        'No retry state recorded yet.',
        ([language, state]) => {
            const row = state && typeof state === 'object' ? state : {};
            const attemptCount = Number(row.attempt_count || 0);
            const lastAttempt = row.last_attempt_at ? formatDateMinutes(row.last_attempt_at) : 'n/a';
            const nextEligible = row.next_eligible_at ? formatDateMinutes(row.next_eligible_at) : 'n/a';
            const retiredAt = row.retired_at ? formatDateMinutes(row.retired_at) : 'n/a';
            const retireReason = String(row.retire_reason || '').trim() || 'n/a';
            const resultLabel = String(row.last_result || '').trim() || 'n/a';
            return `
                <tr>
                    <td data-text-binding="${registerMediaDetailsText(String(language || '').toUpperCase())}"></td>
                    <td data-text-binding="${registerMediaDetailsText(attemptCount)}"></td>
                    <td data-text-binding="${registerMediaDetailsText(resultLabel)}"></td>
                    <td data-text-binding="${registerMediaDetailsText(lastAttempt)}"></td>
                    <td data-text-binding="${registerMediaDetailsText(nextEligible)}"></td>
                    <td data-text-binding="${registerMediaDetailsText(retiredAt)}"></td>
                    <td data-text-binding="${registerMediaDetailsText(retireReason)}"></td>
                </tr>
            `;
        },
        7
    );

    const providerSummary = lastDownload && typeof lastDownload.provider_summary === 'object'
        ? Object.entries(lastDownload.provider_summary).map(([provider, count]) => `${provider}:${count}`).join(', ')
        : '';
    const requestedLabel = lastDownload?.requested_languages?.length
        ? lastDownload.requested_languages.map(lang => String(lang || '').toUpperCase()).join(', ')
        : 'none';
    const downloadedLabel = lastDownload?.downloaded_languages?.length
        ? lastDownload.downloaded_languages.map(lang => String(lang || '').toUpperCase()).join(', ')
        : 'none';
    const missingLabel = lastDownload?.missing_languages?.length
        ? lastDownload.missing_languages.map(lang => String(lang || '').toUpperCase()).join(', ')
        : 'none';
    const scorePolicy = lastDownload && typeof lastDownload.score_policy === 'object'
        ? lastDownload.score_policy
        : null;
    const scorePolicyParts = [];
    if (scorePolicy) {
        if (Number.isFinite(Number(scorePolicy.min_score_percent))) {
            scorePolicyParts.push(`min ${Number(scorePolicy.min_score_percent)}%`);
        }
        if (Number.isFinite(Number(scorePolicy.min_score_raw)) && Number.isFinite(Number(scorePolicy.max_score_raw))) {
            scorePolicyParts.push(`raw ${Number(scorePolicy.min_score_raw)}/${Number(scorePolicy.max_score_raw)}`);
        }
        scorePolicyParts.push(`skip wrong fps: ${scorePolicy.skip_wrong_fps === false ? 'no' : 'yes'}`);
    }
    const scorePolicyLabel = scorePolicyParts.length ? scorePolicyParts.join(', ') : 'n/a';

    return `
        <div class="media-details-section">
            <h4>Item Summary</h4>
            <div class="media-details-grid">
                <div><span class="text-secondary">Type:</span> <span data-text-binding="${registerMediaDetailsText(typeLabel)}"></span></div>
                <div><span class="text-secondary">File Age:</span> <span data-text-binding="${registerMediaDetailsText(fileAge.label, fileAgeTitle)}"></span></div>
                <div><span class="text-secondary">Known Since:</span> <span data-text-binding="${registerMediaDetailsText(firstSeenLabel)}"></span></div>
                <div><span class="text-secondary">Known Age:</span> <span data-text-binding="${registerMediaDetailsText(knownAge.label, knownAgeTitle)}"></span></div>
                <div><span class="text-secondary">Release Year:</span> <span data-text-binding="${registerMediaDetailsText(String(agePolicy.release_year ?? 'n/a'))}"></span></div>
                <div><span class="text-secondary">Release Age:</span> <span data-text-binding="${registerMediaDetailsText(releaseAgeLabel)}"></span></div>
                <div>
                    <span class="text-secondary">Missing Desired:</span>
                    <span class="media-details-missing-badges">${missingDesiredBadges}</span>
                </div>
                <div>
                    <span class="text-secondary">Retired Missing:</span>
                    <span class="media-details-missing-badges">${retiredLanguageBadges}</span>
                </div>
                <div><span class="text-secondary">Next Auto Attempt:</span> <span data-text-binding="${registerMediaDetailsText(nextAutoLabel)}"></span></div>
                <div><span class="text-secondary">Next Eligible:</span> <span data-text-binding="${registerMediaDetailsText(nextEligibleLabel)}"></span></div>
                <div><span class="text-secondary">Reason:</span> <span data-text-binding="${registerMediaDetailsText(String(nextAuto.reason || 'n/a'))}"></span></div>
            </div>
        </div>
        ${renderSearchMetadataSection(payload)}
        <div class="media-details-section" id="subtitle-candidates">
            <div class="search-metadata-heading">
                <h4>Subtitle candidates</h4>
                <button type="button" class="btn btn-secondary btn-sm" data-action="subtitle-candidate" data-intent="search">Search providers</button>
            </div>
            <p class="text-secondary small">Search lists matches without downloading. Preview fetches subtitle content and can use quota. Download fetches it again.</p>
            <p role="status" class="small"></p>
            <div class="candidate-sample"></div>
            <div class="candidate-results"></div>
        </div>
        ${Object.entries(payload?.rejection_counts || {}).map(([language, count]) => `
            <div class="media-details-section search-metadata-heading">
                <span>Remembered bad sync · ${escapeHtml(language)} (${Number(count)}/20)</span>
                <button class="btn btn-secondary btn-sm" data-action="clear-rejected-subtitles" data-language="${escapeHtml(language)}">Clear history</button>
            </div>`).join('')}
        <div class="media-details-section">
            <h4>Last Download Attempt</h4>
            ${lastDownload ? `
                <div class="media-details-grid">
                    <div><span class="text-secondary">Mode:</span> <span data-text-binding="${registerMediaDetailsText(String(lastDownload.mode || 'n/a'))}"></span></div>
                    <div><span class="text-secondary">Status:</span> <span data-text-binding="${registerMediaDetailsText(String(lastDownload.status || 'n/a'))}"></span></div>
                    <div><span class="text-secondary">When:</span> <span data-text-binding="${registerMediaDetailsText(lastDownload.timestamp ? formatDateMinutes(lastDownload.timestamp) : 'n/a')}"></span></div>
                    <div><span class="text-secondary">Elapsed:</span> <span data-text-binding="${registerMediaDetailsText(formatDurationSeconds(lastDownload.elapsed_seconds))}"></span></div>
                    <div><span class="text-secondary">Requested:</span> <span data-text-binding="${registerMediaDetailsText(requestedLabel)}"></span></div>
                    <div><span class="text-secondary">Downloaded:</span> <span data-text-binding="${registerMediaDetailsText(downloadedLabel)}"></span></div>
                    <div><span class="text-secondary">Missing:</span> <span data-text-binding="${registerMediaDetailsText(missingLabel)}"></span></div>
                    <div><span class="text-secondary">Providers:</span> <span data-text-binding="${registerMediaDetailsText(providerSummary || 'n/a')}"></span></div>
                    <div><span class="text-secondary">Score Policy:</span> <span data-text-binding="${registerMediaDetailsText(scorePolicyLabel)}"></span></div>
                    <div class="media-details-grid-full"><span class="text-secondary">Error:</span> <span data-text-binding="${registerMediaDetailsText(String(lastDownload.error || 'none'))}"></span></div>
                </div>
            ` : '<p class="text-secondary">No download attempt recorded yet.</p>'}
        </div>
        <div class="media-details-section">
            <h4>Subtitle Inventory</h4>
            <div class="media-details-table-wrap">
                <table class="media-details-table">
                    <thead>
                        <tr>
                            <th>Lang</th>
                            <th>Source</th>
                            <th>Path / track</th>
                            <th>Provider</th>
                            <th>Score</th>
                            <th>Matches</th>
                            <th>Updated</th>
                            <th>Size</th>
                            <th>Actions</th>
                        </tr>
                    </thead>
                    <tbody>${subtitleRows}</tbody>
                </table>
            </div>
        </div>
        ${renderMediaVerificationPlayerSection(media.path || '')}
        <div class="media-details-section">
            <h4>Automation Retry Backoff</h4>
            <div class="media-details-table-wrap">
                <table class="media-details-table">
                    <thead>
                        <tr>
                            <th>Lang</th>
                            <th>Attempts</th>
                            <th>Last Result</th>
                            <th>Last Attempt</th>
                            <th>Next Eligible</th>
                            <th>Retired At</th>
                            <th>Retire Reason</th>
                        </tr>
                    </thead>
                    <tbody>${backoffRows}</tbody>
                </table>
            </div>
        </div>
    `;
}

function updateMediaDetailsPendingState(contentEl, mediaPath) {
    if (!contentEl) return;
    const pending = !!mediaFeatureState?.isPending(mediaPath);
    contentEl.setAttribute('aria-busy', pending ? 'true' : 'false');
    contentEl.querySelectorAll('[data-action]').forEach((element) => {
        const action = String(element.dataset.action || '');
        if (action === 'toggle-media-verification-player') return;
        if (element instanceof HTMLButtonElement || element instanceof HTMLInputElement || element instanceof HTMLSelectElement) {
            element.disabled = pending;
            if (pending) element.setAttribute('aria-disabled', 'true');
            else element.removeAttribute('aria-disabled');
        }
    });
    window.subtitleManagerModalManager?.repairFocus?.();
}

function applyMediaDetailsPendingState(contentEl, mediaPath) {
    updateMediaDetailsPendingState(contentEl, mediaPath);
}

function mountMediaDetailsContent(contentEl, payload) {
    const mediaPath = String(payload?.media?.path || mediaDetailsModalState?.path || '');
    const nextMarkup = renderMediaDetailsContent(payload);
    const mountMarkup = window.subtitleManagerFeatureFactories?.mountMediaDetailsMarkup;
    if (typeof mountMarkup === 'function') {
        mountMarkup(contentEl, nextMarkup, {
            hydrateTemplate: (template) => applyMediaDetailsTextBindings(template)
        });
    } else {
        contentEl.innerHTML = nextMarkup;
    }
    applyMediaDetailsTextBindings(contentEl);
    applyMediaVerificationPlayerSubtitleOptions(contentEl);
    labelMediaTableCells(contentEl);
    applySubtitleActionMetadata(contentEl);
    updateMediaDetailsPendingState(
        contentEl,
        mediaPath
    );
}

function isSameMediaPath(leftPath, rightPath) {
    return normalizeSubtitlePathForCompare(leftPath) === normalizeSubtitlePathForCompare(rightPath);
}

function getMediaDetailsFallbackTitle(path) {
    const rawPath = String(path || '').trim();
    if (!rawPath) return 'Media Item';
    const parts = rawPath.split(/[\\/]/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : rawPath;
}

function getMediaDetailsTypeBadgeMeta(mediaType) {
    const normalized = String(mediaType || 'video').trim().toLowerCase();
    if (normalized === 'movie') {
        return { label: 'Movie', badgeClass: 'badge-primary' };
    }
    if (normalized === 'episode') {
        return { label: 'TV Show', badgeClass: 'badge-info' };
    }
    return { label: 'Unknown', badgeClass: 'badge-warning' };
}

function renderMediaDetailsModalHeader() {
    const headingEl = document.getElementById('media-details-heading');
    const titleEl = document.getElementById('media-details-title');
    const typeBadgeEl = document.getElementById('media-details-type-badge');
    const rescanBtn = document.getElementById('btn-media-details-rescan');
    if (!headingEl || !titleEl || !typeBadgeEl || !rescanBtn) return;

    const state = mediaDetailsModalState;
    if (!state) {
        headingEl.textContent = 'Media Details';
        titleEl.textContent = 'Media Item';
        typeBadgeEl.textContent = 'Unknown';
        typeBadgeEl.className = 'badge badge-warning hidden';
        rescanBtn.disabled = true;
        rescanBtn.classList.remove('scanning');
        return;
    }

    const title = String(state.displayName || getMediaDetailsFallbackTitle(state.path)).trim() || 'Media Item';
    const typeMeta = getMediaDetailsTypeBadgeMeta(state.mediaType);
    headingEl.textContent = state.scanning ? 'Media Details - scanning...' : 'Media Details';
    titleEl.textContent = title;
    typeBadgeEl.textContent = typeMeta.label;
    typeBadgeEl.className = `badge ${typeMeta.badgeClass}`;
    rescanBtn.disabled = !state.path || state.scanning;
    rescanBtn.classList.toggle('scanning', !!state.scanning);
}

async function ignoreMediaDetailsItem() {
    const currentPath = String(mediaDetailsModalState?.path || '').trim();
    if (!currentPath) return;
    const ignored = await ignoreItem(currentPath);
    if (ignored && mediaDetailsModalState && isSameMediaPath(mediaDetailsModalState.path, currentPath)) {
        closeMediaDetailsModal();
    }
}

function copyMediaDetailsPath() {
    const currentPath = String(mediaDetailsModalState?.path || '').trim();
    if (!currentPath) {
        showStatus('No parent path found', 'error');
        return;
    }
    copyParentPath(currentPath);
}

async function fetchAndRenderMediaDetails(path, options = {}) {
    const showLoading = options?.showLoading === true;
    const contentEl = document.getElementById('media-details-content');
    if (!contentEl || !path) return;

    if (showLoading) {
        contentEl.textContent = '';
        const loading = document.createElement('p');
        loading.className = 'text-secondary';
        loading.textContent = 'Loading details...';
        contentEl.appendChild(loading);
    }

    const requestSeq = mediaDetailsRequestGuard?.next?.() || ++fetchAndRenderMediaDetails.fallbackRequestSeq;
    try {
        const payload = await requestJson(`${API_BASE}/media/details?path=${encodeURIComponent(path)}`, { cache: 'no-store' });
        if (mediaDetailsRequestGuard
            ? !mediaDetailsRequestGuard.isCurrent(requestSeq)
            : requestSeq !== fetchAndRenderMediaDetails.fallbackRequestSeq) return;
        if (!mediaDetailsModalState || !isSameMediaPath(mediaDetailsModalState.path, path)) return;
        const media = payload?.media && typeof payload.media === 'object' ? payload.media : {};
        const previousEdit = mediaDetailsModalState.edit;
        const nextMetadata = searchMetadataPayload(payload);
        if (previousEdit && !previousEdit.pending && !previousEdit.dirty) {
            previousEdit.draft = searchMetadataDraftFromIdentity(nextMetadata.effective);
            previousEdit.expectedRevision = nextMetadata.revision;
        }
        mediaDetailsModalState.detailsPayload = payload;
        mediaDetailsModalState.displayName = String(
            media.display_name || media.name || getMediaDetailsFallbackTitle(path)
        ).trim() || getMediaDetailsFallbackTitle(path);
        mediaDetailsModalState.mediaType = String(media.type || 'video').trim().toLowerCase() || 'video';
        syncMediaVerificationPlayerStateFromPayload(payload);
        renderMediaDetailsModalHeader();
        mountMediaDetailsContent(contentEl, payload);
        hydrateMediaVerificationPlayerAfterRender();
    } catch (error) {
        console.error('Failed to load media details:', error);
        if (mediaDetailsRequestGuard
            ? !mediaDetailsRequestGuard.isCurrent(requestSeq)
            : requestSeq !== fetchAndRenderMediaDetails.fallbackRequestSeq) return;
        if (!mediaDetailsModalState || !isSameMediaPath(mediaDetailsModalState.path, path)) return;
        if (mediaDetailsModalState.detailsPayload) {
            showStatus(`Media details refresh failed: ${error?.message || 'unknown error'}`, 'error');
            return;
        }
        contentEl.textContent = '';
        const failure = document.createElement('p');
        failure.className = 'text-secondary';
        failure.textContent = error?.message || 'Failed to load media details';
        contentEl.appendChild(failure);
    }
}

fetchAndRenderMediaDetails.fallbackRequestSeq = 0;

async function rescanMediaDetailsItem() {
    const state = mediaDetailsModalState;
    if (!state?.path || state.scanning) return;

    const targetPath = String(state.path || '').trim();
    if (!targetPath) return;

    const pendingToken = beginMediaItemPending(targetPath, 'rescan');
    mediaDetailsModalState.scanning = true;
    renderMediaDetailsModalHeader();

    try {
        const success = await scanSpecificFiles([targetPath]);
        if (success) {
            showStatus('Item rescanned', 'success');
            if (mediaDetailsModalState && isSameMediaPath(mediaDetailsModalState.path, targetPath)) {
                await fetchAndRenderMediaDetails(targetPath, { showLoading: false, reason: 'rescan-media-details' });
            }
        } else {
            showStatus('Rescan failed', 'error');
        }
    } catch (error) {
        console.error('Media details rescan failed:', error);
        showStatus(error?.message || 'Rescan failed', 'error');
    } finally {
        finishMediaItemPending(pendingToken);
        if (mediaDetailsModalState && isSameMediaPath(mediaDetailsModalState.path, targetPath)) {
            mediaDetailsModalState.scanning = false;
            renderMediaDetailsModalHeader();
        }
    }
}

function refreshOpenMediaDetailsIfMatching(videoPath, reason = 'action') {
    if (!mediaDetailsModalState?.path || !videoPath) return Promise.resolve(false);
    if (!isSameMediaPath(mediaDetailsModalState.path, videoPath)) return Promise.resolve(false);
    return fetchAndRenderMediaDetails(mediaDetailsModalState.path, { showLoading: false, reason })
        .then(() => true);
}

async function openMediaDetailsModal(path) {
    const modal = document.getElementById('media-details-modal');
    const pathEl = document.getElementById('media-details-item-path');
    const contentEl = document.getElementById('media-details-content');
    if (!modal || !pathEl || !contentEl) return;

    mediaDetailsModalState = {
        path,
        displayName: getMediaDetailsFallbackTitle(path),
        mediaType: 'video',
        scanning: false,
        detailsPayload: null,
        searchMetadataResetPending: false,
        searchMetadataResetSequence: 0,
        searchMetadataResetError: '',
        searchMetadataResetErrorCode: '',
        player: window.subtitleManagerFeatureFactories?.createVerificationPlayerState?.(path) || {
            open: false,
            selectedSubtitlePath: '',
            subtitleEntries: [],
            mediaPath: String(path || ''),
            errorMessage: '',
            runtimeHint: '',
            compatibilityHint: '',
            videoCodec: '',
            audioCodec: '',
            containerExt: ''
        }
    };
    renderMediaDetailsModalHeader();
    pathEl.textContent = path;
    pathEl.title = path;
    openModalOverlay(modal);
    return fetchAndRenderMediaDetails(path, { showLoading: true, reason: 'open' });
}

function closeMediaDetailsModal() {
    stopMediaVerificationPlayer({ reset: true });
    mediaDetailsModalState = null;
    renderMediaDetailsModalHeader();
    const modal = document.getElementById('media-details-modal');
    const pathEl = document.getElementById('media-details-item-path');
    const contentEl = document.getElementById('media-details-content');
    closeModalOverlay(modal);
    if (pathEl) {
        pathEl.textContent = '';
        pathEl.title = '';
    }
    if (contentEl) contentEl.innerHTML = '';
}

function renderPathList() {
    const list = document.getElementById('path-list');
    const paths = normalizePathEntries(currentSettings.scan_paths || []);
    currentSettings.scan_paths = paths;
    updateFolderOverlap();

    if (paths.length === 0) {
        list.innerHTML = '<p class="text-tertiary">No paths configured.</p>';
        return;
    }

    list.innerHTML = paths.map((entry, index) => `
        <div class="settings-path-row p-xs mb-sm copy-mapping-row">
            <label class="checkbox-container settings-path-enabled">
                <input type="checkbox" data-action="toggle-scan-path" data-index="${index}">
            </label>
            <input
                type="text"
                class="settings-path-inline-input"
                value=""
                data-action="update-scan-path" data-index="${index}"
            >
            <button class="btn btn-secondary btn-sm settings-path-btn" data-action="remove-path" data-index="${index}" title="Remove">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <line x1="18" y1="6" x2="6" y2="18"></line>
                    <line x1="6" y1="6" x2="18" y2="18"></line>
                </svg>
            </button>
            <div class="setup-actions folder-access">
                <strong class="small" data-folder-name></strong>
                <button class="btn btn-secondary btn-sm" data-action="check-folder" data-index="${index}">Check access</button>
                <span class="small text-secondary" role="status">Unchecked</span>
            </div>
        </div>
    `).join('');
    list.querySelectorAll('[data-index]').forEach((element) => {
        const entry = paths[Number(element.dataset.index)];
        if (!entry) return;
        const label = { 'toggle-scan-path': 'Enable', 'update-scan-path': 'Media folder', 'remove-path': 'Remove', 'check-folder': 'Check access to' };
        element.setAttribute('aria-label', label[element.dataset.action] + ' ' + entry.path);
        if (element.dataset.action === 'check-folder') {
            element.previousElementSibling.textContent = getSubtitlePathBasename(entry.path);
        }
        if (element.type === 'checkbox') element.checked = !!entry.enabled;
        if (element.dataset.action === 'update-scan-path') element.value = String(entry.path || '');
    });
}

function renderExcludedPathList() {
    const list = document.getElementById('excluded-path-list');
    const paths = normalizePathEntries(currentSettings.excluded_scan_paths || []);
    currentSettings.excluded_scan_paths = paths;

    if (paths.length === 0) {
        list.innerHTML = '<p class="text-tertiary">No excluded folders configured.</p>';
        return;
    }

    list.innerHTML = paths.map((entry, index) => `
        <div class="settings-path-row p-xs mb-sm copy-mapping-row">
            <label class="checkbox-container settings-path-enabled">
                <input type="checkbox" data-action="toggle-excluded-path" data-index="${index}">
            </label>
            <input
                type="text"
                class="settings-path-inline-input"
                value=""
                data-action="update-excluded-path" data-index="${index}"
            >
            <button class="btn btn-secondary btn-sm settings-path-btn" data-action="remove-excluded-path" data-index="${index}" title="Remove">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <line x1="18" y1="6" x2="6" y2="18"></line>
                    <line x1="6" y1="6" x2="18" y2="18"></line>
                </svg>
            </button>
        </div>
    `).join('');
    list.querySelectorAll('[data-index]').forEach((element) => {
        const entry = paths[Number(element.dataset.index)];
        if (!entry) return;
        const label = { 'toggle-excluded-path': 'Exclude folder', 'update-excluded-path': 'Excluded folder', 'remove-excluded-path': 'Remove folder exclusion for' };
        element.setAttribute('aria-label', label[element.dataset.action] + ' ' + entry.path);
        if (element.type === 'checkbox') element.checked = !!entry.enabled;
        if (element.dataset.action === 'update-excluded-path') element.value = String(entry.path || '');
    });
}

function renderCopyPathMappingList() {
    const list = document.getElementById('copy-path-mapping-list');
    const mappings = normalizeCopyPathMappings(currentSettings.copy_path_mappings || []);
    currentSettings.copy_path_mappings = mappings;

    if (mappings.length === 0) {
        list.innerHTML = '<p class="text-tertiary">No copy path mappings configured.</p>';
        return;
    }

    list.innerHTML = mappings.map((mapping, index) => `
        <div class="settings-path-row p-xs mb-sm copy-mapping-row">
            <label class="checkbox-container settings-path-enabled">
                <input
                    type="checkbox"
                    data-action="update-copy-path-mapping-change" data-index="${index}" data-key="enabled"
                >
            </label>
            <input
                type="text"
                id="copy-map-source-${index}"
                value=""
                placeholder="Source Prefix"
                    data-action="update-copy-path-mapping-input" data-index="${index}" data-key="source_prefix"
            >
            <input
                type="text"
                id="copy-map-target-${index}"
                value=""
                placeholder="Target Prefix"
                    data-action="update-copy-path-mapping-input" data-index="${index}" data-key="target_prefix"
            >
            <button class="btn btn-secondary btn-sm settings-path-btn" data-action="remove-copy-path-mapping" data-index="${index}" title="Remove mapping">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <line x1="18" y1="6" x2="6" y2="18"></line>
                    <line x1="6" y1="6" x2="18" y2="18"></line>
                </svg>
            </button>
        </div>
    `).join('');
    list.querySelectorAll('[data-index]').forEach((element) => {
        const mapping = mappings[Number(element.dataset.index)];
        if (!mapping) return;
        const key = element.dataset.key;
        if (key === 'enabled') element.checked = !!mapping.enabled;
        if (key === 'source_prefix' || key === 'target_prefix') element.value = String(mapping[key] || '');
    });
}

function addPath(selected) {
    const input = document.getElementById('new-path');
    const path = selected || input.value.trim();
    if (path) {
        const validationError = validatePathForCurrentMode(path, 'Scan path');
        if (validationError) {
            showStatus(validationError, 'error');
            return;
        }
        const key = folderKey(path);
        if (currentSettings.scan_paths.some(entry => folderKey(entry.path) === key)) {
            showStatus('Folder already added. Enable it if needed.', 'warning');
            return false;
        }
        currentSettings.scan_paths.push({
            path: effectivePathMode === 'container' ? normalizeContainerPath(path) : path,
            enabled: true
        });
        if (!selected) input.value = '';
        renderPathList();
        recomputeSettingsDirtyState();
        return true;
    }
}

function addExcludedPath() {
    const input = document.getElementById('new-excluded-path');
    const path = input.value.trim();
    if (path) {
        const validationError = validatePathForCurrentMode(path, 'Excluded path');
        if (validationError) {
            showStatus(validationError, 'error');
            return;
        }
        if (!currentSettings.excluded_scan_paths) currentSettings.excluded_scan_paths = [];
        currentSettings.excluded_scan_paths.push({
            path: effectivePathMode === 'container' ? normalizeContainerPath(path) : path,
            enabled: true
        });
        input.value = '';
        renderExcludedPathList();
        recomputeSettingsDirtyState();
    }
}

function removePath(index) {
    currentSettings.scan_paths.splice(index, 1);
    renderPathList();
    recomputeSettingsDirtyState();
}

function removeExcludedPath(index) {
    currentSettings.excluded_scan_paths.splice(index, 1);
    renderExcludedPathList();
    recomputeSettingsDirtyState();
}

function editPath(index) {
    const currentPath = currentSettings.scan_paths[index]?.path || '';
    const newPath = prompt('Edit path:', currentPath);
    if (newPath !== null && newPath.trim() !== '') {
        const trimmed = newPath.trim();
        const validationError = validatePathForCurrentMode(trimmed, 'Scan path');
        if (validationError) {
            showStatus(validationError, 'error');
            return;
        }
        currentSettings.scan_paths[index].path = effectivePathMode === 'container' ? normalizeContainerPath(trimmed) : trimmed;
        renderPathList();
        recomputeSettingsDirtyState();
    }
}

function editExcludedPath(index) {
    const currentPath = currentSettings.excluded_scan_paths[index]?.path || '';
    const newPath = prompt('Edit excluded folder:', currentPath);
    if (newPath !== null && newPath.trim() !== '') {
        const trimmed = newPath.trim();
        const validationError = validatePathForCurrentMode(trimmed, 'Excluded path');
        if (validationError) {
            showStatus(validationError, 'error');
            return;
        }
        currentSettings.excluded_scan_paths[index].path = effectivePathMode === 'container' ? normalizeContainerPath(trimmed) : trimmed;
        renderExcludedPathList();
        recomputeSettingsDirtyState();
    }
}

function toggleScanPathEnabled(index, enabled) {
    if (!currentSettings.scan_paths?.[index]) return;
    currentSettings.scan_paths[index].enabled = !!enabled;
    updateFolderOverlap();
    recomputeSettingsDirtyState();
}

function toggleExcludedPathEnabled(index, enabled) {
    if (!currentSettings.excluded_scan_paths?.[index]) return;
    currentSettings.excluded_scan_paths[index].enabled = !!enabled;
    recomputeSettingsDirtyState();
}

function updateScanPathValue(index, value) {
    if (!currentSettings.scan_paths?.[index]) return;
    currentSettings.scan_paths[index].path = String(value || '');
    const status = document.querySelector(`[data-action="check-folder"][data-index="${index}"] + span`);
    if (status) {
        status.textContent = 'Unchecked';
        status.parentNode.querySelector('[data-folder-name]').textContent = getSubtitlePathBasename(value);
    }
    updateFolderOverlap();
    recomputeSettingsDirtyState();
}

function updateExcludedPathValue(index, value) {
    if (!currentSettings.excluded_scan_paths?.[index]) return;
    currentSettings.excluded_scan_paths[index].path = String(value || '');
    recomputeSettingsDirtyState();
}

function addCopyPathMapping() {
    const sourceInput = document.getElementById('new-copy-source-prefix');
    const targetInput = document.getElementById('new-copy-target-prefix');
    const sourcePrefix = String(sourceInput?.value || '').trim();
    const targetPrefix = String(targetInput?.value || '').trim();

    if (!sourcePrefix || !targetPrefix) {
        showStatus('Source Prefix and Target Prefix are required', 'error');
        return;
    }

    if (!currentSettings.copy_path_mappings) currentSettings.copy_path_mappings = [];
    currentSettings.copy_path_mappings.push({
        source_prefix: sourcePrefix,
        target_prefix: targetPrefix,
        enabled: true
    });
    currentSettings.copy_path_mappings = normalizeCopyPathMappings(currentSettings.copy_path_mappings);
    sourceInput.value = '';
    targetInput.value = '';
    renderCopyPathMappingList();
    recomputeSettingsDirtyState();
}

function updateCopyPathMapping(index, key, value) {
    if (!currentSettings.copy_path_mappings || !currentSettings.copy_path_mappings[index]) {
        return;
    }
    if (key === 'enabled') {
        currentSettings.copy_path_mappings[index].enabled = !!value;
    } else if (key === 'source_prefix' || key === 'target_prefix') {
        currentSettings.copy_path_mappings[index][key] = String(value || '');
    }
    recomputeSettingsDirtyState();
}

function removeCopyPathMapping(index) {
    if (!currentSettings.copy_path_mappings) return;
    currentSettings.copy_path_mappings.splice(index, 1);
    renderCopyPathMappingList();
    recomputeSettingsDirtyState();
}

function updateStats() {
    const summary = dashboardSummaryState.payload?.library;
    const summaryEl = document.getElementById('stats-library-summary');
    const totalEl = document.getElementById('stats-total');
    const total = toNonNegativeInteger(summary?.total);
    if (totalEl) totalEl.textContent = summary ? `${total} ${total === 1 ? 'file' : 'files'} total` : '— files';
    if (!summaryEl) return;
    if (!summary) {
        const placeholder = document.createElement('p');
        placeholder.className = 'text-secondary';
        placeholder.textContent = 'Cached library counts unavailable.';
        summaryEl.replaceChildren(placeholder);
        return;
    }

    // Keep focused buttons mounted across background count refreshes.
    if (!summaryEl.children[0]?.dataset.type) {
        summaryEl.replaceChildren(...['movie', 'episode', 'video'].map(createLibrarySummaryRow));
    }
    const labels = { movie: 'Movies', episode: 'TV Shows', video: 'Unrecognized' };
    for (const row of summaryEl.children) {
        const type = row.dataset.type;
        const counts = summary[type];
        row.classList.toggle('hidden', type === 'video' && !counts.total && !row.contains(document.activeElement));
        const [label, badges] = row.children;
        for (const button of [label, ...badges.children]) {
            const count = button === label ? counts.total : counts[button.dataset.status];
            button.textContent = button === label ? `${labels[type]} (${count})` : String(count);
            button.setAttribute('aria-label', `Show ${labels[type]}, ${button.title} (${count})`);
        }
    }
}

// Utilities
function showOverlay(msg, subMsg) {
    const overlay = document.getElementById('status-overlay');
    document.getElementById('overlay-message').textContent = msg;
    document.getElementById('overlay-sub-message').textContent = subMsg;
    if (overlay) {
        overlay.classList.remove('hidden');
        applyNotificationLayering(overlay, STATUS_OVERLAY_BASE_Z_INDEX);
    }
    updateScrollFabOverlayOffset();
}

function hideOverlay() {
    const overlay = document.getElementById('status-overlay');
    if (overlay) {
        overlay.classList.add('hidden');
        overlay.style.removeProperty('z-index');
    }
    updateScrollFabOverlayOffset();
}

function showStatus(msg, type = 'success') {
    const bar = document.getElementById('status-bar');
    const msgEl = document.getElementById('status-bar-message');
    if (!bar || !msgEl) return;

    statusBarMessageSeq += 1;
    const messageSeq = statusBarMessageSeq;
    msgEl.textContent = msg;
    bar.className = `status-bar active ${type}`;
    applyNotificationLayering(bar, STATUS_BAR_BASE_Z_INDEX);

    clearStatusBarHideTimer();

    statusBarHideTimer = window.setTimeout(() => {
        if (messageSeq !== statusBarMessageSeq) {
            return;
        }
        hideStatusBar();
        clearStatusBarHideTimer();
    }, 4000);
}

function getTimeDisplayFormat() {
    const configured = String(currentSettings?.time_display_format || 'locale').toLowerCase();
    return ['locale', '24h', '12h'].includes(configured) ? configured : 'locale';
}

function buildDateTimeOptions() {
    const options = {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit'
    };
    const mode = getTimeDisplayFormat();
    if (mode === '24h') {
        options.hour12 = false;
    } else if (mode === '12h') {
        options.hour12 = true;
    }
    return options;
}

function buildDateTimeMinuteOptions() {
    const options = {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
    };
    const mode = getTimeDisplayFormat();
    if (mode === '24h') {
        options.hour12 = false;
    } else if (mode === '12h') {
        options.hour12 = true;
    }
    return options;
}

function parseLogTimestamp(value) {
    const raw = String(value || '').trim();
    if (!raw) return null;

    const logMatch = raw.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:,(\d{1,3}))?$/);
    if (logMatch) {
        const [, y, m, d, hh, mm, ss, ms] = logMatch;
        const milliseconds = ms ? Number(ms.padEnd(3, '0').slice(0, 3)) : 0;
        const parsed = new Date(Number(y), Number(m) - 1, Number(d), Number(hh), Number(mm), Number(ss), milliseconds);
        if (!Number.isNaN(parsed.getTime())) {
            return parsed;
        }
    }

    const parsed = new Date(raw);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function formatLogTimestamp(value) {
    const parsed = parseLogTimestamp(value);
    if (!parsed) return String(value || '');
    return parsed.toLocaleString(undefined, buildDateTimeOptions());
}

function formatDate(isoString) {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return 'n/a';
    return date.toLocaleString(undefined, buildDateTimeOptions());
}

function formatDateMinutes(isoString) {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return 'n/a';
    return date.toLocaleString(undefined, buildDateTimeMinuteOptions());
}

function formatDateOnly(isoString) {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return 'n/a';
    return date.toLocaleDateString();
}

function getRecencyLabel(timestamp) {
    if (!timestamp) return '';

    const now = Date.now();
    const diffMs = now - (timestamp * 1000);
    const diffHours = diffMs / (1000 * 60 * 60);
    const diffDays = Math.floor(diffHours / 24);

    if (diffHours < 24) return 'Today';
    if (diffHours < 48) return 'Yesterday';
    if (diffDays < 7) return `${diffDays} days ago`;

    const weeks = Math.floor(diffDays / 7);
    if (weeks < 4) return `${weeks} week${weeks > 1 ? 's' : ''} ago`;

    const months = Math.floor(diffDays / 30);
    return `${months} month${months > 1 ? 's' : ''} ago`;
}

function formatBytes(bytes) {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value <= 0) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let idx = 0;
    let size = value;
    while (size >= 1024 && idx < units.length - 1) {
        size /= 1024;
        idx += 1;
    }
    const precision = size >= 10 || idx === 0 ? 0 : 1;
    return `${size.toFixed(precision)} ${units[idx]}`;
}

function escapeHtml(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function getParentPath(path) {
    if (!path) return '';
    if (path.includes('\\')) {
        const normalized = path.replace(/\//g, '\\');
        const idx = normalized.lastIndexOf('\\');
        return idx > 0 ? normalized.slice(0, idx) : normalized;
    }
    const idx = path.lastIndexOf('/');
    return idx > 0 ? path.slice(0, idx) : path;
}

function normalizeMappingPath(value) {
    const raw = String(value || '').trim();
    if (!raw) return '';
    const replaced = raw.replace(/\\/g, '/');
    const unc = replaced.startsWith('//');
    let normalized = replaced.replace(/\/{2,}/g, '/');
    if (unc && !normalized.startsWith('//')) {
        normalized = `/${normalized}`;
    }
    if (normalized.length > 1) {
        normalized = normalized.replace(/\/+$/, '');
    }
    return normalized;
}

function applyCopyPathMapping(path) {
    const mappings = normalizeCopyPathMappings(currentSettings.copy_path_mappings || []).filter(item => item.enabled);
    if (!mappings.length) return null;

    const normalizedPath = normalizeMappingPath(path);
    const normalizedLower = normalizedPath.toLowerCase();
    let bestMatch = null;

    for (const mapping of mappings) {
        const source = normalizeMappingPath(mapping.source_prefix);
        if (!source) continue;
        const sourceLower = source.toLowerCase();
        const isDirectMatch = normalizedLower === sourceLower;
        const isChildMatch = normalizedLower.startsWith(`${sourceLower}/`);
        if (!isDirectMatch && !isChildMatch) continue;

        if (!bestMatch || source.length > bestMatch.source.length) {
            bestMatch = { mapping, source };
        }
    }

    if (!bestMatch) return null;

    const remainder = normalizedPath.slice(bestMatch.source.length).replace(/^[/\\]+/, '');
    const targetPrefixRaw = String(bestMatch.mapping.target_prefix || '').trim();
    if (!targetPrefixRaw) return null;
    const useWindowsSeparator = targetPrefixRaw.includes('\\');
    const separator = useWindowsSeparator ? '\\' : '/';
    const targetPrefix = targetPrefixRaw.replace(/[\\/]+$/, '');
    let mapped = targetPrefix;
    if (remainder) {
        const normalizedRemainder = useWindowsSeparator
            ? remainder.replace(/\//g, '\\')
            : remainder.replace(/\\/g, '/');
        mapped = `${targetPrefix}${separator}${normalizedRemainder}`;
    }
    return mapped;
}

function shortenPathForDisplay(path, maxChars) {
    const value = String(path || '');
    if (!value) return '';
    if (!Number.isFinite(maxChars) || maxChars < 20 || value.length <= maxChars) return value;

    if (value.includes('\\')) {
        const parts = value.split('\\').filter(Boolean);
        if (value.startsWith('\\\\') && parts.length >= 2) {
            const shortened = `\\\\${parts[0]}\\${parts[1]}\\...\\${parts[parts.length - 1]}`;
            if (shortened.length <= maxChars) return shortened;
        } else if (parts.length >= 2) {
            const shortened = `${parts[0]}\\${parts[1]}\\...\\${parts[parts.length - 1]}`;
            if (shortened.length <= maxChars) return shortened;
        }
    } else if (value.includes('/')) {
        const parts = value.split('/').filter(Boolean);
        if (value.startsWith('/') && parts.length >= 2) {
            const shortened = `/${parts[0]}/${parts[1]}/.../${parts[parts.length - 1]}`;
            if (shortened.length <= maxChars) return shortened;
        } else if (parts.length >= 2) {
            const shortened = `${parts[0]}/${parts[1]}/.../${parts[parts.length - 1]}`;
            if (shortened.length <= maxChars) return shortened;
        }
    }

    const head = Math.max(8, Math.floor((maxChars - 3) / 2));
    const tail = Math.max(8, maxChars - 3 - head);
    return `${value.slice(0, head)}...${value.slice(-tail)}`;
}

async function copyParentPath(path) {
    const parentPath = getParentPath(path);
    if (!parentPath) {
        showStatus('No parent path found', 'error');
        return;
    }
    const mappedPath = applyCopyPathMapping(parentPath);
    const pathToCopy = mappedPath || parentPath;
    try {
        await navigator.clipboard.writeText(pathToCopy);
        if (mappedPath) {
            showStatus('Parent folder path copied (mapped)', 'success');
        } else {
            showStatus('No mapping matched; copied original path', 'info');
        }
    } catch (error) {
        // Fallback for older browsers
        const input = document.createElement('input');
        input.value = pathToCopy;
        document.body.appendChild(input);
        input.select();
        document.execCommand('copy');
        document.body.removeChild(input);
        if (mappedPath) {
            showStatus('Parent folder path copied (mapped)', 'success');
        } else {
            showStatus('No mapping matched; copied original path', 'info');
        }
    }
}
// Utility Functions
function confirmAction(title, messageOrPayload) {
    return new Promise((resolve) => {
        const modal = document.getElementById('confirm-modal');
        const titleEl = document.getElementById('confirm-title');
        const messageEl = document.getElementById('confirm-message');
        const yesBtn = document.getElementById('confirm-yes-btn');
        let closeCallback = null;
        const defaultConfirmLabel = String(yesBtn?.dataset?.defaultLabel || yesBtn?.textContent || 'Delete');
        if (yesBtn && !yesBtn.dataset.defaultLabel) {
            yesBtn.dataset.defaultLabel = defaultConfirmLabel;
        }

        titleEl.textContent = title;
        if (messageOrPayload && typeof messageOrPayload === 'object' && !Array.isArray(messageOrPayload)) {
            const body = String(messageOrPayload.body || '').trim();
            const fileLabel = String(messageOrPayload.fileLabel || 'File:').trim() || 'File:';
            const filePath = String(messageOrPayload.filePath || '').trim();
            const confirmLabel = String(messageOrPayload.confirmLabel || '').trim();
            const confirmButtonClass = String(messageOrPayload.confirmButtonClass || '').trim();
            messageEl.replaceChildren();
            if (body) {
                const bodyEl = document.createElement('p');
                bodyEl.className = 'confirm-message-body';
                bodyEl.textContent = body;
                messageEl.appendChild(bodyEl);
            }
            if (filePath) {
                const labelEl = document.createElement('p');
                labelEl.className = 'confirm-message-file-label';
                labelEl.textContent = fileLabel;
                const pathEl = document.createElement('p');
                pathEl.className = 'confirm-message-file-path';
                pathEl.textContent = filePath;
                messageEl.append(labelEl, pathEl);
            }
            if (yesBtn) {
                yesBtn.textContent = confirmLabel || defaultConfirmLabel;
                yesBtn.className = confirmButtonClass ? `btn ${confirmButtonClass}` : 'btn btn-danger';
            }
        } else {
            messageEl.textContent = String(messageOrPayload || '');
            if (yesBtn) {
                yesBtn.textContent = defaultConfirmLabel;
                yesBtn.className = 'btn btn-danger';
            }
        }

        const handleClose = (result) => {
            closeModalOverlay(modal);
            if (yesBtn) {
                yesBtn.removeEventListener('click', handleYes);
            }
            messageEl.textContent = '';
            if (yesBtn) {
                yesBtn.textContent = defaultConfirmLabel;
                yesBtn.className = 'btn btn-danger';
            }
            if (window.closeConfirmModal === closeCallback) {
                window.closeConfirmModal = null;
            }
            resolve(result);
        };

        const handleYes = () => handleClose(true);
        closeCallback = (result) => handleClose(result);

        // Use global close function for Cancel/overlay
        window.closeConfirmModal = closeCallback;

        openModalOverlay(modal);
        if (yesBtn) {
            yesBtn.addEventListener('click', handleYes);
        }
    });
}
