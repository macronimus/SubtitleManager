function normalizeDomains(values, allowed) {
    const allowedSet = new Set(allowed);
    return Array.from(new Set((Array.isArray(values) ? values : [])
        .map((value) => String(value || '').trim().toLowerCase())
        .filter((value) => allowedSet.has(value))));
}

function normalizeDomainList(values) {
    return Array.from(new Set((Array.isArray(values) ? values : [])
        .map((value) => String(value || '').trim().toLowerCase())
        .filter(Boolean)));
}

function readOnlyState(state) {
    return new Proxy(state, {
        set() { return false; },
        deleteProperty() { return false; },
        defineProperty() { return false; }
    });
}

function createHistoryDefaults(pageSize) {
    return {
        open: false,
        entries: [],
        nextCursor: null,
        hasMore: true,
        loadingOlder: false,
        refreshingLatest: false,
        loadedFileIds: ['app.log'],
        availableFiles: [],
        reachedTopExhausted: false,
        backendSearchActive: false,
        activeBackendQuery: '',
        pendingQuery: '',
        searchInFlight: false,
        searchScopeFileCount: 0,
        totalMatchCount: null,
        pageSize
    };
}

/**
 * Owns log filters, history pagination, search transitions, and page merging.
 * The returned views are read-only; callers change state through named log
 * operations so pagination invariants stay in this module.
 */
export function createLogFeatureState(domains, pageSize = 300) {
    const normalizedDomains = normalizeDomainList(domains);
    const filterState = {
        level: '',
        domains: [...normalizedDomains],
        query: ''
    };
    const historyState = createHistoryDefaults(pageSize);
    const filter = readOnlyState(filterState);
    const history = readOnlyState(historyState);

    const resetHistoryPage = () => {
        historyState.entries = [];
        historyState.nextCursor = null;
        historyState.hasMore = true;
        historyState.reachedTopExhausted = false;
        historyState.totalMatchCount = null;
    };
    const setLoadedFiles = (fileIds) => {
        const normalized = Array.from(new Set((Array.isArray(fileIds) ? fileIds : [])
            .map((value) => String(value || '').trim()).filter(Boolean)));
        historyState.loadedFileIds = normalized.length ? normalized : ['app.log'];
        return [...historyState.loadedFileIds];
    };

    return {
        get filter() { return filter; },
        get history() { return history; },

        restoreFilter(value = {}) {
            filterState.level = String(value.level || '');
            const selected = normalizeDomains(value.domains, normalizedDomains);
            filterState.domains = selected.length ? selected : [...normalizedDomains];
            filterState.query = String(value.query || '');
            return filter;
        },

        selectedDomains() {
            return [...filterState.domains];
        },

        queryForRendering() {
            return historyState.backendSearchActive
                ? historyState.activeBackendQuery || ''
                : filterState.query || '';
        },

        setFilterLevel(value) {
            filterState.level = String(value || '');
            return filterState.level;
        },

        setFilterQuery(value) {
            filterState.query = String(value || '');
            return filterState.query;
        },

        setFilterDomains(values) {
            filterState.domains = normalizeDomains(values, normalizedDomains);
            return [...filterState.domains];
        },

        setPendingHistoryQuery(value) {
            historyState.pendingQuery = String(value || '');
            return historyState.pendingQuery;
        },

        resetFilter() {
            filterState.level = '';
            filterState.domains = [...normalizedDomains];
            filterState.query = '';
            return filter;
        },

        setAvailableFiles(files) {
            historyState.availableFiles = Array.isArray(files) ? files : [];
            return historyState.availableFiles;
        },

        resetHistoryForOpen(query = '') {
            historyState.open = true;
            historyState.loadedFileIds = ['app.log'];
            historyState.backendSearchActive = false;
            historyState.activeBackendQuery = '';
            historyState.pendingQuery = String(query || '');
            historyState.searchInFlight = false;
            historyState.refreshingLatest = false;
            historyState.loadingOlder = false;
            historyState.searchScopeFileCount = 0;
            historyState.totalMatchCount = null;
            resetHistoryPage();
            return history;
        },

        setHistoryOpen(value) {
            historyState.open = !!value;
            return historyState.open;
        },

        setHistoryLoadedFiles(fileIds) {
            return setLoadedFiles(fileIds);
        },

        includeHistoryFile(fileId) {
            const token = String(fileId || '').trim();
            if (!token) return [...historyState.loadedFileIds];
            if (!historyState.loadedFileIds.includes(token)) historyState.loadedFileIds = [...historyState.loadedFileIds, token];
            return [...historyState.loadedFileIds];
        },

        selectedHistoryFileIds() {
            return historyState.loadedFileIds.length ? [...new Set(historyState.loadedFileIds)] : ['app.log'];
        },

        beginHistoryPage({ reset = false } = {}) {
            if (historyState.loadingOlder || (!reset && !historyState.hasMore)) return false;
            if (reset) resetHistoryPage();
            historyState.loadingOlder = true;
            historyState.refreshingLatest = !!reset;
            if (reset) historyState.searchInFlight = !!historyState.backendSearchActive;
            return true;
        },

        clearHistoryForNoDomains() {
            historyState.entries = [];
            historyState.nextCursor = null;
            historyState.hasMore = false;
            historyState.loadingOlder = false;
            historyState.refreshingLatest = false;
            historyState.searchInFlight = false;
            return history;
        },

        buildHistoryQuery({ selectedDomains = [], allDomains = [], loadedFileIds = [], reset = false } = {}) {
            const params = new URLSearchParams();
            params.set('limit', String(pageSize));
            if (filterState.level) params.set('level', filterState.level);
            if (selectedDomains.length && selectedDomains.length < allDomains.length) {
                params.set('domains', selectedDomains.join(','));
            }
            if (loadedFileIds.length) params.set('loaded_files', loadedFileIds.join(','));
            if (historyState.backendSearchActive && historyState.activeBackendQuery.trim()) {
                params.set('query', historyState.activeBackendQuery);
                params.set('search_mode', 'query');
            }
            if (!reset && historyState.nextCursor) params.set('cursor', historyState.nextCursor);
            return params;
        },

        buildLatestQuery({ selectedDomains = [], allDomains = [], limit = 200, includeRotated = false } = {}) {
            const params = new URLSearchParams();
            params.set('limit', String(Math.max(1, Number(limit) || 200)));
            params.set('include_rotated', includeRotated ? 'true' : 'false');
            if (filterState.level) params.set('level', filterState.level);
            if (selectedDomains.length && selectedDomains.length < allDomains.length) {
                params.set('domains', selectedDomains.join(','));
                if (selectedDomains.length === 1) params.set('domain', selectedDomains[0]);
            }
            return params;
        },

        mergeHistoryPage(payload, { reset = false, loadedFileIds = [] } = {}) {
            const result = payload && typeof payload === 'object' ? payload : {};
            const entries = Array.isArray(result.entries) ? result.entries : [];
            historyState.entries = reset ? entries : [...entries, ...(historyState.entries || [])];
            historyState.nextCursor = result.next_cursor || null;
            historyState.hasMore = !!result.has_more;
            historyState.reachedTopExhausted = !result.has_more;
            historyState.searchScopeFileCount = Number(result.search_scope_file_count || loadedFileIds.length || 0);
            historyState.totalMatchCount = historyState.backendSearchActive
                ? Number(result.total_match_count ?? 0)
                : null;
            if (Array.isArray(result.loaded_file_ids) && result.loaded_file_ids.length) {
                setLoadedFiles(result.loaded_file_ids);
            }
            return [...historyState.entries];
        },

        finishHistoryPage() {
            historyState.loadingOlder = false;
            historyState.refreshingLatest = false;
            historyState.searchInFlight = false;
            return history;
        },

        beginBackendSearch(query, fileCount) {
            historyState.pendingQuery = String(query || '');
            historyState.activeBackendQuery = historyState.pendingQuery.trim();
            historyState.backendSearchActive = !!historyState.activeBackendQuery;
            historyState.nextCursor = null;
            historyState.hasMore = true;
            historyState.entries = [];
            historyState.searchScopeFileCount = Number(fileCount || 0);
            historyState.totalMatchCount = null;
            return history;
        },

        clearBackendSearch() {
            historyState.backendSearchActive = false;
            historyState.activeBackendQuery = '';
            historyState.pendingQuery = '';
            historyState.searchInFlight = false;
            historyState.searchScopeFileCount = 0;
            historyState.totalMatchCount = null;
            return history;
        }
    };
}
