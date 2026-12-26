function normalizePath(value) {
    return String(value || '').trim().replace(/\\/g, '/');
}

function extractExtension(path) {
    const match = String(path || '').toLowerCase().match(/(\.[^/.\\]+)$/);
    return match ? match[1] : '';
}

function normalizeSubtitlePath(value) {
    return normalizePath(value).toLowerCase();
}

function normalizeCodecToken(value) {
    return String(value || '')
        .trim()
        .toLowerCase()
        .replace(/[\s_.-]+/g, '')
        .replace(/[()]/g, '');
}

export function buildVerificationCompatibilityHint(mediaPath, videoCodecValue, audioCodecValue) {
    const mediaExtMatch = String(mediaPath || '').trim().toLowerCase().match(/(\.[^/.\\]+)$/);
    const mediaExt = mediaExtMatch ? mediaExtMatch[1] : '';
    const videoCodec = normalizeCodecToken(videoCodecValue);
    const audioCodec = normalizeCodecToken(audioCodecValue);
    const warningParts = [];
    const audioRiskSet = new Set(['dts', 'dtshd', 'truehd', 'eac3', 'ac3', 'pcmbluray']);
    const videoRiskSet = new Set(['hevc', 'h265', 'vc1', 'mpeg2video', 'mpeg2', 'divx', 'xvid', 'wmv3', 'av1']);
    const containerRiskSet = new Set(['.mkv', '.avi', '.wmv', '.ts', '.m2ts', '.flv']);

    if (audioCodec && audioRiskSet.has(audioCodec)) {
        warningParts.push(`Likely cause: audio codec ${String(audioCodecValue || '').trim() || audioCodec} has limited browser support, so audio may be unavailable.`);
    }
    if (videoCodec && videoRiskSet.has(videoCodec)) {
        warningParts.push(`Likely cause: video codec ${String(videoCodecValue || '').trim() || videoCodec} may decode poorly in-browser; playback may fail or be jerky.`);
    }
    if (mediaExt && containerRiskSet.has(mediaExt)) {
        warningParts.push(`Container ${mediaExt} has mixed browser support and may fail to start or stutter.`);
    }

    return {
        hint: warningParts.join(' '),
        containerExt: mediaExt,
        videoCodec: String(videoCodecValue || '').trim(),
        audioCodec: String(audioCodecValue || '').trim()
    };
}

export function normalizeVerificationSubtitleEntries(subtitleInventory, supportedExtensions = ['.srt', '.vtt', '.ass', '.ssa']) {
    const supported = new Set(supportedExtensions);
    const seen = new Set();
    const entries = [];
    (Array.isArray(subtitleInventory) ? subtitleInventory : []).forEach((entry) => {
        const source = String(entry?.source || 'local').trim().toLowerCase();
        const path = String(entry?.path || '').trim();
        if (!['local', 'subdir'].includes(source) || !path) return;
        const pathNormalized = normalizeSubtitlePath(path);
        if (!pathNormalized || seen.has(pathNormalized)) return;
        seen.add(pathNormalized);
        const extension = extractExtension(path);
        entries.push({
            path,
            pathNormalized,
            source,
            language: String(entry?.language || 'und').trim().toLowerCase() || 'und',
            extension,
            supported: supported.has(extension),
            subtitleEntry: entry,
            subtitleExists: entry?.subtitle_exists !== false,
            badSync: entry?.bad_sync === true
        });
    });
    return entries;
}

function setSubtitleTrack(videoEl, mediaPath, selectedEntry, trackUrl) {
    const tracks = Array.from(videoEl.querySelectorAll('track'));
    tracks.forEach((track) => track.remove?.());
    const playable = !!(selectedEntry?.supported && selectedEntry?.subtitleExists);
    if (!playable) return '';

    const doc = videoEl.ownerDocument || document;
    const track = doc.createElement('track');
    track.kind = 'subtitles';
    track.default = true;
    track.srclang = String(selectedEntry.language || 'und');
    track.label = `${String(selectedEntry.language || 'und').toUpperCase()} (${selectedEntry.source})`;
    track.src = trackUrl(mediaPath, selectedEntry.path);
    videoEl.appendChild(track);
    const showNewestTrack = () => {
        try {
            Array.from(videoEl.textTracks || []).forEach((textTrack) => { textTrack.mode = 'disabled'; });
            const tracksForText = videoEl.textTracks || [];
            if (tracksForText.length) tracksForText[tracksForText.length - 1].mode = 'showing';
        } catch (_) {}
    };
    track.addEventListener?.('load', showNewestTrack, { once: true });
    setTimeout(showNewestTrack, 0);
    return String(selectedEntry.path || '');
}

function normalizeUrl(value, baseUrl = '') {
    try {
        return new URL(String(value || ''), baseUrl || undefined).href;
    } catch (_) {
        return String(value || '').trim();
    }
}

function readOnlyState(state) {
    return new Proxy(state, {
        set() { return false; },
        deleteProperty() { return false; },
        defineProperty() { return false; }
    });
}

/**
 * Owns verification player metadata, selection, source/track lifecycle, and
 * playback restoration. DOM rendering calls these operations through the
 * player state interface.
 */
export function createVerificationPlayerState(mediaPath = '') {
    const state = {
        open: false,
        selectedSubtitlePath: '',
        subtitleEntries: [],
        mediaPath: String(mediaPath || ''),
        errorMessage: '',
        runtimeHint: '',
        compatibilityHint: '',
        videoCodec: '',
        audioCodec: '',
        containerExt: ''
    };
    let publicState = state;

    const selectedEntry = () => {
        const selected = normalizeSubtitlePath(state.selectedSubtitlePath);
        if (!selected) return null;
        return state.subtitleEntries.find((entry) => entry.pathNormalized === selected) || null;
    };

    state.toggleOpen = () => {
        state.open = !state.open;
        return state.open;
    };
    state.setSelectedSubtitle = (path) => {
        state.selectedSubtitlePath = String(path || '').trim();
        return state.selectedSubtitlePath;
    };
    state.selectedEntry = selectedEntry;
    state.setError = (message) => {
        state.errorMessage = String(message || '').trim();
        return state.errorMessage;
    };
    state.setRuntimeHint = (message) => {
        state.runtimeHint = String(message || '').trim();
        return state.runtimeHint;
    };
    state.reconcileMetadata = ({ mediaPath: nextPath, subtitleEntries = [], compatibility = {} } = {}) => {
        const previousSelection = normalizeSubtitlePath(state.selectedSubtitlePath);
        state.mediaPath = String(nextPath || state.mediaPath || '').trim();
        state.subtitleEntries = Array.isArray(subtitleEntries) ? subtitleEntries : [];
        state.errorMessage = '';
        state.runtimeHint = '';
        state.compatibilityHint = String(compatibility.hint || '');
        state.videoCodec = String(compatibility.videoCodec || '').trim();
        state.audioCodec = String(compatibility.audioCodec || '').trim();
        state.containerExt = String(compatibility.containerExt || '').trim();
        const retained = state.subtitleEntries.find((entry) => entry.pathNormalized === previousSelection);
        const fallback = state.subtitleEntries.find((entry) => entry.supported && entry.subtitleExists)
            || state.subtitleEntries[0]
            || null;
        state.selectedSubtitlePath = retained?.path || fallback?.path || '';
        return publicState;
    };
    state.reconcileInventory = ({
            mediaPath: nextPath,
            subtitleInventory,
            compatibility = {},
            supportedExtensions = ['.srt', '.vtt', '.ass', '.ssa'],
            compareEntries = null
        } = {}) => {
            const entries = normalizeVerificationSubtitleEntries(subtitleInventory, supportedExtensions);
            if (typeof compareEntries === 'function') {
                entries.sort((left, right) => compareEntries(left.subtitleEntry, right.subtitleEntry));
            }
            return state.reconcileMetadata({ mediaPath: nextPath, subtitleEntries: entries, compatibility });
    };
    state.syncVideoSource = (videoEl, { sourceUrl, trackUrl, baseUrl = '' } = {}) => {
            if (!videoEl || typeof videoEl.querySelector !== 'function') return { changed: false, reason: 'unavailable' };
            const media = String(state.mediaPath || '').trim();
            if (!media || typeof sourceUrl !== 'function' || typeof trackUrl !== 'function') {
                return { changed: false, reason: 'missing-media' };
            }
            const selected = selectedEntry();
            const nextSubtitlePath = selected?.supported && selected?.subtitleExists ? String(selected.path || '') : '';
            const oldMediaPath = String(videoEl.dataset?.mediaPath || '');
            const oldSubtitlePath = String(videoEl.dataset?.subtitlePath || '');
            const expectedSourceUrl = normalizeUrl(sourceUrl(media), baseUrl);
            const currentSourceUrl = normalizeUrl(
                videoEl.currentSrc || videoEl.querySelector('source')?.src || '',
                baseUrl
            );
            const sameMediaSource = oldMediaPath === media && currentSourceUrl === expectedSourceUrl;
            const subtitleOnlyChange = sameMediaSource && oldSubtitlePath !== nextSubtitlePath;
            if (subtitleOnlyChange) {
                videoEl.dataset.subtitlePath = setSubtitleTrack(videoEl, media, selected, trackUrl);
                return { changed: true, sourceChanged: false, subtitleChanged: true, selected };
            }
            if (sameMediaSource && oldSubtitlePath === nextSubtitlePath) {
                return { changed: false, sourceChanged: false, subtitleChanged: false, selected };
            }

            const previousTime = Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : 0;
            const existingSource = videoEl.currentSrc
                || videoEl.src
                || videoEl.querySelector('source')?.src
                || '';
            const shouldResume = !!(existingSource && !videoEl.paused && !videoEl.ended);
            videoEl.replaceChildren?.();
            const doc = videoEl.ownerDocument || document;
            const source = doc.createElement('source');
            source.src = sourceUrl(media);
            videoEl.appendChild(source);
            videoEl.dataset.mediaPath = media;
            videoEl.dataset.subtitlePath = setSubtitleTrack(videoEl, media, selected, trackUrl);
            videoEl.load?.();
            if (typeof videoEl.addEventListener === 'function') {
                videoEl.addEventListener('loadedmetadata', () => {
                    if (previousTime > 0) {
                        const duration = Number.isFinite(videoEl.duration) ? videoEl.duration : previousTime;
                        videoEl.currentTime = Math.min(previousTime, Math.max(0, duration || previousTime));
                    }
                    if (shouldResume) videoEl.play?.().catch?.(() => {});
                }, { once: true });
            }
            return { changed: true, sourceChanged: true, subtitleChanged: true, selected };
    };
    state.stopVideo = (videoEl, { reset = true } = {}) => {
            if (!videoEl) return;
            videoEl.pause?.();
            if (!reset) return;
            videoEl.removeAttribute?.('src');
            videoEl.replaceChildren?.();
            if (videoEl.dataset) {
                delete videoEl.dataset.mediaPath;
                delete videoEl.dataset.subtitlePath;
            }
            videoEl.load?.();
            state.errorMessage = '';
            state.runtimeHint = '';
    };
    state.resetMessages = () => {
            state.errorMessage = '';
            state.runtimeHint = '';
            return publicState;
    };
    publicState = readOnlyState(state);
    return publicState;
}

const timingSessions = new WeakMap();

export function previewTiming(cues, originals, offset, ratio = 1) {
    const changes = Array.from(cues || []).map(cue => {
        if (!originals.has(cue)) originals.set(cue, [cue.startTime, cue.endTime]);
        const [start, end] = originals.get(cue);
        return [cue, start * ratio + offset / 1000, end * ratio + offset / 1000];
    });
    if (changes.some(([, start, end]) => !Number.isFinite(start) || start < 0 || end <= start)) return false;
    for (const [cue, start, end] of changes) {
        cue.startTime = start;
        cue.endTime = end;
    }
    return true;
}

export function bindTimingControls(video, selected, api) {
    const root = video.closest('#media-verification-player-panel')?.querySelector('.timing-controls');
    if (!root) return;
    const track = video.querySelector('track');
    const previous = timingSessions.get(root);
    if (previous?.track === track && previous?.path === selected?.path) return;
    previous?.dispose();
    const events = new AbortController();
    const {signal} = events;
    const on = (el, event, fn) => el.addEventListener(event, fn, {signal});
    const originals = new WeakMap();
    timingSessions.set(root, {track, path: selected?.path, dispose: () => events.abort()});
    root.hidden = !track || !selected?.supported || selected.source !== 'local';
    if (root.hidden) return;
    const get = name => root.querySelector('[data-timing="' + name + '"]');
    const input = get('offset');
    const note = get('note');
    let proposal = null;
    get('analysis').textContent = '';
    let original = false;
    let version = '';
    let busy = false;
    input.value = '0';
    root.disabled = false;
    const update = () => {
        const value = input.valueAsNumber;
        const valid = Number.isInteger(value) && Math.abs(value) <= 300000;
        const cues = track.track?.cues;
        const ratio = original ? 1 : proposal?.ratio ?? 1;
        const ok = valid && previewTiming(cues, originals, original ? 0 : value, ratio);
        if (!ok) previewTiming(cues, originals, 0);
        get('original').setAttribute('aria-pressed', String(original));
        get('corrected').setAttribute('aria-pressed', String(!original));
        get('apply').disabled = original || !ok || (!value && ratio === 1) || !version || !cues?.length;
        get('analyze').disabled = !version;
        note.textContent = !ok ? 'Invalid time. Showing original.' : ratio !== 1 ? 'Corrected timing' : original || !value
            ? 'Original timing' : Math.abs(value) + ' ms ' + (value < 0 ? 'earlier' : 'later');
    };
    const clearAnalysis = () => {
        proposal = null;
        get('analysis').textContent = '';
    };
    const set = value => {
        clearAnalysis();
        original = false;
        input.value = String(value);
        update();
    };
    for (const button of root.querySelectorAll('[data-step]')) {
        on(button, 'click', () => set((input.valueAsNumber || 0) + Number(button.dataset.step)));
    }
    on(input, 'input', () => { clearAnalysis(); original = false; update(); });
    on(get('reset'), 'click', () => set(0));
    on(get('original'), 'click', () => { original = true; update(); });
    on(get('corrected'), 'click', () => { original = false; update(); });
    on(video.parentElement, 'keydown', e => {
        if (busy || e.ctrlKey || e.metaKey || e.altKey || !['BracketLeft','BracketRight'].includes(e.code)) return;
        e.preventDefault();
        set((input.valueAsNumber || 0) + (e.code === 'BracketLeft' ? -1 : 1) * (e.shiftKey ? 1000 : 100));
    });
    on(track, 'load', update);
    const run = async action => {
        busy = root.disabled = true;
        try {
            await action();
        } catch (e) {
            if (!signal.aborted) note.textContent = e.message;
        } finally {
            if (!signal.aborted) busy = root.disabled = false;
        }
    };
    on(get('analyze'), 'click', () => run(async () => {
        set(0);
        const info = get('analysis');
        info.textContent = 'Analyzing audio…';
        let data;
        try {
            data = await api.analyze();
        } finally {
            info.textContent = '';
        }
        if (signal.aborted) return;
        if (data.version !== version) throw new Error('File changed. Reopen the player.');
        const evidence = [data.reference, data.confidence + ' confidence'];
        if (data.correction !== 'none') evidence.push(data.correction);
        if (data.can_preview) {
            proposal = data;
            input.value = String(data.offset_ms);
            evidence.push(data.offset_ms + ' ms');
            if (data.ratio !== 1) evidence.push('× ' + data.ratio.toFixed(6));
        }
        if (data.cached) evidence.push('cached');
        info.textContent = evidence.join(' · ') + ' · ' + data.reason;
        update();
    }));
    on(get('apply'), 'click', () => run(() => api.apply(version, input.valueAsNumber, proposal)));
    on(get('restore'), 'click', () => run(api.restore));
    update();
    api.prepare().then(data => {
        if (signal.aborted) return;
        version = data.version;
        update();
    }).catch(e => { if (!signal.aborted) note.textContent = e.message; });
}

export function createRequestSequenceGuard() {
    let sequence = 0;
    return {
        next() {
            sequence += 1;
            return sequence;
        },
        isCurrent(candidate) {
            return candidate === sequence;
        }
    };
}

/** Update the player section while leaving its mounted video element intact. */
export function updateMountedVerificationPlayerSection(existingSection, nextSection) {
    const existingVideo = existingSection?.querySelector?.('#media-verification-player-video');
    const nextVideo = nextSection?.querySelector?.('#media-verification-player-video');
    if (!existingVideo || !nextVideo || existingVideo === nextVideo) return false;
    const copyText = (selector) => {
        const current = existingSection.querySelector(selector);
        const next = nextSection.querySelector(selector);
        if (current && next) current.textContent = next.textContent;
    };
    copyText('h4');
    copyText('.media-verification-player-toolbar [data-text-binding]');
    const currentToggle = existingSection.querySelector('#btn-media-verification-player-toggle');
    const nextToggle = nextSection.querySelector('#btn-media-verification-player-toggle');
    if (currentToggle && nextToggle) currentToggle.textContent = nextToggle.textContent;
    const currentPanel = existingSection.querySelector('#media-verification-player-panel');
    const nextPanel = nextSection.querySelector('#media-verification-player-panel');
    if (currentPanel && nextPanel) currentPanel.className = nextPanel.className;
    const currentSelect = existingSection.querySelector('#media-verification-subtitle-select');
    const nextSelect = nextSection.querySelector('#media-verification-subtitle-select');
    if (currentSelect && nextSelect) currentSelect.replaceWith(nextSelect);
    const currentActions = existingSection.querySelector('#media-verification-player-actions');
    const nextActions = nextSection.querySelector('#media-verification-player-actions');
    if (currentActions && nextActions) currentActions.replaceChildren(...Array.from(nextActions.childNodes));
    const currentHint = existingSection.querySelector('#media-verification-player-hint');
    const nextHint = nextSection.querySelector('#media-verification-player-hint');
    if (currentHint && nextHint) currentHint.textContent = nextHint.textContent;
    return true;
}

/**
 * Mount details markup while preserving the connected player section. The
 * caller hydrates detached text bindings before this function copies controls
 * into the existing section.
 */
export function mountMediaDetailsMarkup(contentEl, nextMarkup, { hydrateTemplate = () => {} } = {}) {
    if (!contentEl || typeof contentEl.querySelector !== 'function') return false;
    const existingVideo = contentEl.querySelector('#media-verification-player-video');
    if (!existingVideo) {
        contentEl.innerHTML = String(nextMarkup || '');
        return true;
    }

    const doc = contentEl.ownerDocument || document;
    const template = doc.createElement('div');
    template.innerHTML = String(nextMarkup || '');
    hydrateTemplate(template);

    const existingChildren = Array.from(contentEl.children || []);
    const nextChildren = Array.from(template.children || []);
    const existingPlayerSection = existingChildren.find((child) => child.querySelector?.('#media-verification-player-video'));
    const nextPlayerSection = nextChildren.find((child) => child.querySelector?.('#media-verification-player-video'));
    const existingPlayerIndex = existingChildren.indexOf(existingPlayerSection);
    const nextPlayerIndex = nextChildren.indexOf(nextPlayerSection);
    if (!existingPlayerSection || !nextPlayerSection || existingChildren.length !== nextChildren.length
        || existingPlayerIndex !== nextPlayerIndex
        || !updateMountedVerificationPlayerSection(existingPlayerSection, nextPlayerSection)) {
        return false;
    }
    nextChildren.forEach((nextChild, index) => {
        if (index !== nextPlayerIndex) existingChildren[index].replaceWith(nextChild);
    });
    return true;
}
