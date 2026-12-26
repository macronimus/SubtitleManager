const DEFAULT_PROVIDER_CATALOG = Object.freeze({
    available: [],
    enabled: [],
    enabled_unavailable: [],
    requires_credentials: {},
    credential_requirements: {},
    supports: {},
    supported_languages: {}
});

const DEFAULT_PROVIDER_STATUS = Object.freeze({
    window_started_at: null,
    strategy_used: 'balanced',
    diagnostics_version: 1,
    legacy: null,
    providers: {}
});

function normalizeProviderToken(value) {
    return String(value || '').trim().toLowerCase();
}

function normalizeProviderList(values) {
    const normalized = [];
    for (const value of Array.isArray(values) ? values : []) {
        const token = normalizeProviderToken(value);
        if (token && !normalized.includes(token)) normalized.push(token);
    }
    return normalized;
}

function normalizeProviderLanguageList(values) {
    const normalized = [];
    for (const value of Array.isArray(values) ? values : []) {
        const raw = String(value || '').trim();
        if (!raw) continue;
        const duplicate = normalized.some((item) => item.toLowerCase() === raw.toLowerCase());
        if (!duplicate) normalized.push(raw);
    }
    return normalized;
}

function normalizeProviderCredentials(value) {
    if (!value || typeof value !== 'object') return {};
    const normalized = {};
    Object.entries(value).forEach(([provider, credentials]) => {
        const providerToken = normalizeProviderToken(provider);
        if (!providerToken || !credentials || typeof credentials !== 'object') return;
        const clean = {};
        Object.entries(credentials).forEach(([key, raw]) => {
            const keyToken = normalizeProviderToken(key);
            const text = String(raw || '').trim();
            if (keyToken && text) clean[keyToken] = text;
        });
        if (Object.keys(clean).length) normalized[providerToken] = clean;
    });
    return normalized;
}

function normalizeProviderCatalog(payload) {
    const catalog = payload && typeof payload === 'object' ? payload : {};
    const requiresCredentials = {};
    Object.entries(catalog.requires_credentials || {}).forEach(([provider, fields]) => {
        const token = normalizeProviderToken(provider);
        if (token) requiresCredentials[token] = normalizeProviderList(fields);
    });
    const supports = {};
    Object.entries(catalog.supports || {}).forEach(([provider, capability]) => {
        const token = normalizeProviderToken(provider);
        if (!token) return;
        supports[token] = {
            movie: capability?.movie !== false,
            episode: capability?.episode !== false
        };
    });
    const supportedLanguages = {};
    const languagePayload = catalog.supported_languages || {};
    Object.entries(languagePayload).forEach(([provider, values]) => {
        const token = normalizeProviderToken(provider);
        if (!token) return;
        if (values === null || values === undefined) {
            supportedLanguages[token] = null;
            return;
        }
        const candidates = Array.isArray(values)
            ? values
            : (values && typeof values === 'object'
                ? (values.codes || values.supported || values.languages || [])
                : []);
        supportedLanguages[token] = normalizeProviderLanguageList(candidates);
    });
    return {
        available: normalizeProviderList(catalog.available),
        enabled: normalizeProviderList(catalog.enabled),
        enabled_unavailable: normalizeProviderList(catalog.enabled_unavailable),
        requires_credentials: requiresCredentials,
        credential_requirements: catalog.credential_requirements || {},
        supports,
        supported_languages: supportedLanguages
    };
}

function normalizeProviderError(value) {
    if (!value) return null;
    if (typeof value === 'string') {
        const text = value.trim();
        return text ? { error: text, kind: 'provider_error', stage: '' } : null;
    }
    if (typeof value !== 'object') return null;
    const text = String(value.error || value.message || '').trim();
    if (!text) return null;
    return {
        error: text,
        kind: normalizeProviderToken(value.kind || value.category || 'provider_error') || 'provider_error',
        stage: normalizeProviderToken(value.stage || '')
    };
}

function normalizeProviderDiagnostics(raw) {
    const source = raw && typeof raw === 'object' ? raw : {};
    const numberOrZero = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
    const listOrEmpty = (value) => Array.isArray(value)
        ? value.map(normalizeProviderError).filter(Boolean)
        : [];
    const stageDurations = {};
    Object.entries(source.stage_durations || source.durations || {}).forEach(([stage, value]) => {
        const token = normalizeProviderToken(stage);
        if (token) stageDurations[token] = numberOrZero(value);
    });
    [['initialize', source.initialize_seconds], ['search', source.search_seconds], ['download', source.download_seconds]]
        .forEach(([stage, value]) => {
            if (value !== undefined && value !== null) stageDurations[stage] = numberOrZero(value);
        });
    const errors = listOrEmpty(source.errors || source.error_details);
    const lastError = normalizeProviderError(source.last_error || errors[errors.length - 1]);
    const explicitLastErrorKind = normalizeProviderToken(source.last_error_kind || '');
    const explicitLastErrorStage = normalizeProviderToken(source.last_error_stage || '');
    return {
        initialize_attempts: numberOrZero(source.initialize_attempts || source.initialize),
        initialize_failures: numberOrZero(source.initialize_failures),
        initialize_seconds: numberOrZero(source.initialize_seconds),
        search_attempts: numberOrZero(source.search_attempts || source.searches || source.attempted),
        search_successes: numberOrZero(source.search_successes || source.search_successful || source.successful),
        search_no_matches: numberOrZero(source.search_no_matches || source.no_matches || source.no_result),
        search_failures: numberOrZero(source.search_failures || source.failed),
        search_seconds: numberOrZero(source.search_seconds),
        download_attempts: numberOrZero(source.download_attempts),
        content_downloads: numberOrZero(source.content_downloads || source.downloaded_content),
        download_failures: numberOrZero(source.download_failures),
        download_seconds: numberOrZero(source.download_seconds),
        invalid_content: numberOrZero(source.invalid_content),
        candidate_count: numberOrZero(source.candidate_count || source.candidates),
        rejected_score: numberOrZero(source.rejected_score || source.rejected || source.score_rejected),
        rejected_fps: numberOrZero(source.rejected_fps || source.fps_rejected),
        rejection_reasons: Object.fromEntries(Object.entries(source.rejection_reasons || {})
            .filter(([key, count]) => /^[a-z_]+$/.test(key) && Number.isInteger(count) && count > 0)),
        unsupported_media: numberOrZero(source.unsupported_media),
        unsupported_languages: numberOrZero(source.unsupported_languages),
        skipped_cooldown: numberOrZero(source.skipped_cooldown),
        saved_count: numberOrZero(source.saved_count || source.saved || source.downloaded_subtitles),
        downloaded_subtitles_total: numberOrZero(source.downloaded_subtitles_total),
        avg_seconds: numberOrZero(source.avg_seconds || source.average_seconds),
        timing_sample_count: numberOrZero(source.timing_sample_count || source.sample_count),
        total_seconds: numberOrZero(source.total_seconds),
        stage_durations: stageDurations,
        errors,
        last_error: lastError?.error || null,
        last_error_kind: explicitLastErrorKind || lastError?.kind || null,
        last_error_stage: explicitLastErrorStage || lastError?.stage || null,
        cooldown_until: source.cooldown_until || null
    };
}

function normalizeProviderStatusPayload(payload) {
    const root = payload && typeof payload === 'object' ? payload : {};
    const numberOrZero = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
    const providers = {};
    Object.entries(root.providers || {}).forEach(([provider, raw]) => {
        const token = normalizeProviderToken(provider);
        if (!token || !raw || typeof raw !== 'object') return;
        const diagnostics = normalizeProviderDiagnostics(raw.diagnostics || raw);
        const errors = Array.isArray(raw.errors)
            ? raw.errors.map(normalizeProviderError).filter(Boolean)
            : diagnostics.errors;
        const rawLastError = normalizeProviderError(raw.last_error);
        const diagnosticsLastError = normalizeProviderError(diagnostics.last_error);
        const explicitLastErrorKind = normalizeProviderToken(raw.last_error_kind || '');
        const explicitLastErrorStage = normalizeProviderToken(raw.last_error_stage || '');
        providers[token] = {
            enabled: raw.enabled !== false,
            status: normalizeProviderToken(raw.status || 'idle') || 'idle',
            attempted: numberOrZero(raw.attempted),
            successful: numberOrZero(raw.successful),
            no_result: numberOrZero(raw.no_result),
            failed: numberOrZero(raw.failed),
            timed_out: numberOrZero(raw.timed_out),
            skipped_cooldown: numberOrZero(raw.skipped_cooldown),
            avg_seconds: numberOrZero(raw.avg_seconds),
            timing_sample_count: numberOrZero(raw.timing_sample_count),
            downloaded_subtitles_total: numberOrZero(raw.downloaded_subtitles_total),
            last_result_at: raw.last_result_at || null,
            last_error: rawLastError?.error || diagnosticsLastError?.error || diagnostics.last_error || '',
            last_error_kind: explicitLastErrorKind || diagnostics.last_error_kind || rawLastError?.kind || diagnosticsLastError?.kind || '',
            last_error_stage: explicitLastErrorStage || diagnostics.last_error_stage || rawLastError?.stage || diagnosticsLastError?.stage || '',
            cooldown_remaining_seconds: numberOrZero(raw.cooldown_remaining_seconds),
            cooldown_until: raw.cooldown_until || diagnostics.cooldown_until || null,
            diagnostics,
            errors
        };
    });
    return {
        window_started_at: root.window_started_at || null,
        strategy_used: normalizeProviderToken(root.strategy_used || 'balanced') === 'fast_first'
            ? 'fast_first'
            : 'balanced',
        diagnostics_version: numberOrZero(root.diagnostics_version || 1),
        legacy: root.legacy || root.legacy_statistics || null,
        providers
    };
}

function replaceObject(target, value) {
    if (target === value) return target;
    const replacement = value && typeof value === 'object' ? { ...value } : {};
    Object.keys(target).forEach((key) => delete target[key]);
    Object.entries(replacement).forEach(([key, nextValue]) => {
        target[key] = nextValue;
    });
    return target;
}

// Provider tests hold the backend's manual-operation guard until the request
// has actually completed. The UI uses this small coordinator so a closed
// dialog cannot release one run while a newer dialog starts another.
export function createProviderTestRunCoordinator() {
    let active = null;
    let nextToken = 0;
    return {
        begin(metadata = {}) {
            if (active) return null;
            active = { token: ++nextToken, ...metadata, stopping: false };
            return active;
        },
        current() {
            return active;
        },
        requestStop(run) {
            if (active !== run) return false;
            run.stopping = true;
            return true;
        },
        release(run) {
            if (active !== run) return false;
            active = null;
            return true;
        }
    };
}

function readOnlyState(state) {
    return new Proxy(state, {
        set() { return false; },
        deleteProperty() { return false; },
        defineProperty() { return false; }
    });
}

/**
 * Owns settings and provider catalog/status reconciliation. The DOM layer
 * receives stable state views while loading and normalization stay here.
 */
export function createSettingsFeatureState() {
    const settings = {};
    const providerCatalog = normalizeProviderCatalog(DEFAULT_PROVIDER_CATALOG);
    const providerStatus = normalizeProviderStatusPayload(DEFAULT_PROVIDER_STATUS);
    const providerCatalogView = readOnlyState(providerCatalog);
    const providerStatusView = readOnlyState(providerStatus);
    const normalizeSettings = (value) => {
        const next = value && typeof value === 'object' ? { ...value } : {};
        next.providers = normalizeProviderList(next.providers);
        next.provider_credentials = normalizeProviderCredentials(next.provider_credentials);
        return next;
    };
    const setProviderCatalog = (value) => {
        replaceObject(providerCatalog, normalizeProviderCatalog(value));
        return providerCatalogView;
    };
    const setProviderStatus = (value) => {
        replaceObject(providerStatus, normalizeProviderStatusPayload(value));
        return providerStatusView;
    };

    return {
        settings,
        providerCatalog: providerCatalogView,
        providerStatus: providerStatusView,
        normalizeProviderToken,
        normalizeProviderList,
        normalizeProviderLanguageList,
        normalizeProviderCredentials,
        replaceSettings(value) {
            return replaceObject(settings, normalizeSettings(value));
        },
        setProviderCatalog,
        setProviderStatus,
        fallbackProviderCatalog(providers = []) {
            return normalizeProviderCatalog({ available: providers, enabled: providers });
        },
        selectedProviders() {
            return normalizeProviderList(settings.providers || providerCatalog.enabled);
        },
        providerCredentials() {
            return normalizeProviderCredentials(settings.provider_credentials);
        },
        statusForProvider(provider, selected = false) {
            const token = normalizeProviderToken(provider);
            const current = providerStatus.providers?.[token];
            if (current) return { ...current };
            const fallback = normalizeProviderStatusPayload({
                providers: {
                    [token]: {
                        enabled: !!selected,
                        status: selected ? 'idle' : 'disabled'
                    }
                }
            }).providers[token];
            return fallback ? { ...fallback } : null;
        },
        setSelectedProviders(values) {
            settings.providers = normalizeProviderList(values);
            return [...settings.providers];
        },
        setProviderCredentials(value) {
            settings.provider_credentials = normalizeProviderCredentials(value);
            return settings.provider_credentials;
        },
        async loadProviderCatalog(load) {
            const payload = await load();
            setProviderCatalog(payload);
            return providerCatalogView;
        },
        async loadProviderStatus(load) {
            const payload = await load();
            setProviderStatus(payload);
            return providerStatusView;
        },
        resetProviderCatalog() {
            return setProviderCatalog(DEFAULT_PROVIDER_CATALOG);
        },
        resetProviderStatus() {
            return setProviderStatus(DEFAULT_PROVIDER_STATUS);
        }
    };
}
