import { coverageGaps } from './studio.js?v=studio-4';
import { requestJson } from './api.js';

const steps = ['Welcome', 'Library', 'Languages', 'Providers', 'Automation', 'Review'];
const modes = [
    ['Manual', 'Start scans and downloads yourself.'],
    ['Scan automatically', 'Keep the library up to date. Choose when to download subtitles.'],
    ['Fully automatic', 'Scan the library and download missing subtitles on a schedule.']
];
const names = { opensubtitles: 'OpenSubtitles', opensubtitlescom: 'OpenSubtitles.com',
    opensubtitlescomvip: 'OpenSubtitles.com VIP', opensubtitlesvip: 'OpenSubtitles VIP',
    addic7ed: 'Addic7ed', slopodnapisi: 'Slo-Podnapisi', podnapisi: 'Podnapisi', subdl: 'SubDL',
    titlovi: 'Titlovi', bsplayer: 'BSPlayer', gestdown: 'Gestdown', napiprojekt: 'NapiProjekt',
    subf2m: 'Subf2m', subtitulamos: 'Subtitulamos', tvsubtitles: 'TVsubtitles' };
const paths = {
    back: 'M20 12H4m7-7-7 7 7 7', next: 'M4 12h16m-7-7 7 7-7 7',
    check: 'm4 12 5 5L20 6', close: 'M6 6l12 12M6 18 18 6',
    folder: 'M2 7V5q0-1 2-1h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2zM2 10h20',
    database: 'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
    server: 'M3 3h18v7H3zM3 14h18v7H3zM6 6.5h1M6 17.5h1',
    file: 'M14 2H6a2 2 0 0 0-2 2v16q0 2 2 2h12q2 0 2-2V8zM14 2v6h6M8 13h8M8 17h5',
    pulse: 'M2 12h5l3-9 4 18 3-9 5 0',
    clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    lang: 'M3 5h12M9 2v3M5 8c2 4 5 7 8 8M13 5Q11 14 3 17m10 4 4-11 5 11m-7-4h5',
    tune: 'M3 6h4m4 0h10M3 18h10m4 0h4M7 3v6h4V3zM13 15v6h4v-6z',
    refresh: 'M3 10a9 9 0 1 1 1 7M3 4v6h6',
    info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 8v.1M12 11v5'
};
const icon = key => `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[key]}"/></svg>`;
const escape = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const checked = value => value ? 'checked' : '';
const button = (action, label, style = 'btn btn-secondary') =>
    `<button type="button" class="${style}" data-wiz="${action}">${label}</button>`;
const link = (action, label) => button(action, label, 'wiz-link');
const root = document.createElement('main');
root.id = 'setup-wizard';
document.querySelector('#dashboard-tab').before(root);
const find = selector => root.querySelector(selector);
let step = 0, draft, catalog, languages, folders, status, busy = false, expandedProviders = false;
let original, savedCredentials, firstRun = false;
const credentials = {};
const exitLink = () => link('skip', firstRun ? 'Skip setup' : 'Cancel');
const enabled = () => draft.scan_paths.filter(row => row.enabled);
const mode = () => draft.automation_download_enabled ? 2 : draft.automation_scan_enabled ? 1 : 0;
const isoNames = new Intl.DisplayNames('en', {type: 'language', fallback: 'none'});
const quickLanguage = code => languages.find(l => l.code === code);
const languageNames = () => draft.languages.map(code => quickLanguage(code)?.name
    || (/^[a-z]{2,3}$/.test(code) && isoNames.of(code)) || code).join(', ');
const needsAccount = p => catalog.credential_requirements[p] === 'required'
    && catalog.requires_credentials[p].some(key => !savedCredentials[p]?.[key] && !credentials[p]?.[key]);
const access = new Map();

async function api(path, method = 'GET', body) {
    return requestJson('/api/' + path, { method, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body) });
}

function welcome() {
    const checks = [
        ['server', 'Application', 'Running', !!status.version],
        ['database', 'Configuration storage', 'Available', status.storage.available],
        ['folder', 'Media folder browser', 'Connected', !!folders.path],
        ['lang', 'Subtitle providers', catalog.available.length + ' available', !!catalog.available.length]
    ];
    return `<div class="wiz-intro">
        <div><h2>Welcome to SubtitleManager</h2>
        <p>Find and download subtitles for your movies and TV shows. Let’s set up your library, languages and download preferences.</p></div>
        <span class="app-icon wiz-art" aria-hidden="true"></span></div>
        <h3 class="wiz-section">${icon('pulse')} System checks</h3>
        ${checks.map(([i, label, value, ok]) => `<div class="wiz-row"><span>${icon(i)}${label}</span>
            <span class="${ok ? 'wiz-good' : 'wiz-warn'}">${icon(ok ? 'check' : 'info')}${ok ? value : 'Unavailable'}</span></div>`).join('')}`;
}

function library() {
    return `<h2>Media library</h2><p>Choose the folders to scan. SubtitleManager also checks their subfolders.</p>
        <h3 class="wiz-section">${icon('folder')} Media folders</h3>
        ${draft.scan_paths.map(({path, enabled}, i) => {
            const rights = access.get(path);
            const writable = rights?.readable && rights.writable;
            return `<div class="wiz-row"><label><input type="checkbox" data-folder="${i}" ${checked(enabled)}>
                <code>${escape(path)}</code></label>
                <span class="wiz-actions"><span class="${!enabled ? '' : writable ? 'wiz-good' : 'wiz-warn'}">
                ${!enabled ? 'Disabled' : writable ? icon('check') + 'Can read and save' : rights?.readable ? 'Read only' : 'Unavailable'}</span>
                <button class="wiz-link" type="button" data-wiz="remove" data-index="${i}" aria-label="Remove ${escape(path)}">${icon('close')}</button></span></div>`;
        }).join('')}
        <div class="wiz-picker">
        <label for="wiz-folder">Folder inside Docker</label>
        <div class="wiz-inline"><select id="wiz-folder">
        ${folders.entries.filter(e => !draft.scan_paths.some(r => r.path === e.path)).map(e =>
            `<option value="${escape(e.path)}">${escape(e.path)}</option>`).join('')}
        </select>${button('browse', icon('folder') + ' Browse')}${button('add', 'Add folder')}</div></div>
        <details><summary>Where are my folders?</summary>
        <p>Choose the path Docker sees. For example, if you mounted <code>D:\\Movies</code> as <code>/media/movies</code>, choose <code>/media/movies</code>. Use Browse to select the media root or a subfolder.</p></details>
        <details><summary>Advanced scanning options</summary>
        <label class="wiz-row">Minimum video size (MB)<input type="number" min="0" max="99999" required data-field="min_video_size_mb" value="${draft.min_video_size_mb}"></label>
        <p>Smaller files are skipped. Set this to 0 to include short clips.</p>
        ${toggle('embedded_subtitle_detection_enabled', 'Detect embedded subtitle tracks during scans')}</details>`;
}

function toggle(field, label) {
    const value = field === 'embedded_text' ? draft.subtitle_coverage.embedded_text : draft[field];
    return `<label class="wiz-choice"><input type="checkbox" data-field="${field}" ${checked(value)}>${label}</label>`;
}

function preferences() {
    const other = draft.languages.filter(code => !quickLanguage(code));
    return `<h2>Subtitle languages</h2><p>Select one or more languages. The library checks each title for every language you choose.</p>
        <div class="wiz-languages">${languages.map(({code, name}) =>
            `<label class="wiz-choice"><input type="checkbox" data-list="languages" value="${escape(code)}" ${checked(draft.languages.includes(code))}>${escape(name)}</label>`).join('')}</div>
        <div class="wiz-other">
            <label for="wiz-codes">Other languages</label>
            <input id="wiz-codes" type="text" value="${escape(other.join(', '))}" placeholder="ISO codes, e.g. pl, ja, sv"
                autocomplete="off" spellcheck="false" aria-describedby="wiz-codes-error">
            <p id="wiz-codes-error" role="alert"></p>
        </div>
        <h3 class="wiz-section">${icon('tune')} Subtitle preferences</h3>
        ${toggle('embedded_text', 'Count embedded text subtitles as available')}
        ${toggle('automation_replace_if_better_score', 'Upgrade existing subtitles when a better match is available')}
        <p>Upgrades apply only when automatic downloads are enabled.</p>
        <details><summary>Download quality</summary>
        <label class="wiz-row">Minimum match score (%)<input type="number" data-field="download_min_score_percent" min="0" max="100" required value="${draft.download_min_score_percent}"></label>
        <p>A higher score requires a closer match and may return fewer subtitles.</p></details>`;
}
function providerRow(p) {
    const support = catalog.supports[p];
    const types = [support.movie && 'Movies', support.episode && 'TV shows'].filter(Boolean).join(' and ');
    const requirements = {none: 'No account needed', optional: 'Optional account', required: 'Account required', unknown: 'Account requirements unknown'};
    const account = catalog.credential_requirements[p];
    const label = `<label class="wiz-choice"><input type="checkbox" data-list="providers" value="${p}" ${checked(draft.providers.includes(p))}>
        <span><strong>${escape(names[p] || p)}</strong><small>${types} · ${requirements[account]}</small></span></label>`;
    const fields = catalog.requires_credentials[p];
    if (!fields?.length) return label;
    const saved = fields.every(key => savedCredentials[p]?.[key]);
    return `<div class="wiz-provider">${label}<details><summary>${saved ? 'Account saved' : 'Account'}</summary>
        <div class="wiz-account">${fields.map(key => `<label>${escape({username:'Username', password:'Password', apikey:'API key', api_key:'API key'}[key] || key)}
            <input type="${providerCredentialInputType(key)}" data-provider="${escape(p)}" data-credential="${escape(key)}"
                placeholder="${savedCredentials[p]?.[key] ? 'Saved' : ''}" autocomplete="off"></label>`).join('')}</div>
        <p>${status.preview ? 'Use fictional credentials only.' : 'Leave fields blank to keep saved credentials.'}</p>
        </details></div>`;
}

function providers() {
    const primary = new Set([...draft.providers, 'opensubtitles', 'addic7ed', 'slopodnapisi', 'podnapisi']);
    const more = catalog.available.filter(p => !primary.has(p));
    return `<h2>Subtitle providers</h2><p>Choose the services to search for subtitles. You can enable more than one.</p>
        <div class="wiz-providers">${Array.from(primary).filter(p => catalog.available.includes(p)).map(providerRow).join('')}</div>
        <details id="wiz-more" ${expandedProviders ? 'open' : ''}><summary>More providers (${more.length})</summary>
            <div class="wiz-providers">${more.map(providerRow).join('')}</div></details>
        <div id="wiz-coverage" role="status"></div>`;
}

function automation() {
    return `<h2>Automation</h2><p>Choose what runs on a schedule after the first scan. You can change this anytime in Settings.</p>
        <div class="wiz-modes">${modes.map(([label, hint], i) =>
            `<label class="wiz-choice"><input type="radio" name="wiz-mode" value="${i}" ${checked(i === mode())}>
             <span><strong>${label}</strong><small>${hint}</small></span></label>`).join('')}</div>
        <div id="wiz-schedule" ${mode() === 0 ? 'hidden' : ''}>
        ${['scan','download'].map((type, i) => {
            const field = 'automation_' + type + '_schedule';
            const options = new Map([['every:1h','Every hour'],['every:4h','Every 4 hours'],['every:6h','Every 6 hours'],['every:12h','Every 12 hours'],['every:24h','Every 24 hours']]);
            if (!options.has(draft[field])) options.set(draft[field], draft[field]);
            return `<label class="wiz-row" ${mode() <= i ? 'hidden' : ''}>${i ? 'Download subtitles' : 'Scan library'}
                <select data-field="${field}">${Array.from(options, ([value, label]) =>
                    `<option value="${escape(value)}" ${draft[field] === value ? 'selected' : ''}>${escape(label)}</option>`).join('')}</select></label>`;
        }).join('')}</div>`;
}

function review() {
    const row = (n, i, title, value) => `<div class="wiz-row"><span>${icon(i)}${title}</span>
        <div class="wiz-actions"><span>${escape(value)}</span><button type="button" class="wiz-link" data-wiz="edit" data-index="${n}" aria-label="Edit ${title}">Edit</button></div></div>`;
    const schedule = type => draft['automation_' + type + '_schedule'].replace(/^every:(\d+)h$/, 'every $1 h');
    return `<h2>Review your setup</h2><p>Both options save your settings and open the Dashboard. Choose Save and Scan to start scanning right away.</p>
        <div class="wiz-summary">
        ${row(1, 'folder', 'Media folders', enabled().map(r => r.path).join(', '))}
        ${row(2, 'lang', 'Languages', languageNames())}
        ${row(2, 'tune', 'Minimum score', draft.download_min_score_percent + '%')}
        ${row(2, 'file', 'Embedded text', draft.subtitle_coverage.embedded_text ? 'Counts as available' : 'Keep searching')}
        ${row(3, 'server', 'Providers', draft.providers.map(p => names[p] || p).join(', '))}
        ${row(4, 'clock', 'Automation', [modes[mode()][0], mode() > 0 && 'Scan ' + schedule('scan'), mode() > 1 && 'Download ' + schedule('download')].filter(Boolean).join(' · '))}
        ${mode() === 2 ? row(2, 'refresh', 'Automatic upgrades', draft.automation_replace_if_better_score ? 'Enabled' : 'Disabled') : ''}
        </div><p>${mode() === 2 ? 'Saving enables scheduled scans and downloads.' : 'The first scan does not download any subtitles.'}</p>`;
}

function draw(scroll = true) {
    const body = [welcome, library, preferences, providers, automation, review][step]();
    const next = step === 0 ? 'Get started' : step === 5 ? 'Save and Scan' : 'Next · ' + steps[step + 1];
    root.innerHTML = `<nav aria-label="Setup progress"><ol>${steps.map((name,i) =>
        `<li class="${i < step ? 'done' : ''}" ${step === i ? 'aria-current="step"' : ''}>
        <button type="button" data-wiz="edit" data-index="${i}" ${i >= step ? 'disabled' : ''}>
        <span>${i < step ? icon('check') : i + 1}</span>${name}</button></li>`).join('')}</ol></nav>
        <form class="card" novalidate>
            <section>${body}</section><p id="wiz-error" role="alert"></p>
            <footer class="${step === 5 ? 'wiz-finish' : ''}">${exitLink()}
                ${step ? button('back', icon('back') + ' Back') : ''}
                ${step === 5 ? button('continue', 'Save and Close') : ''}
                <button class="btn btn-primary" type="submit">${next} ${icon('next')}</button>
            </footer>
        </form>${status.preview ? '<p class="wiz-caption">Preview only · Sample media and simulated accounts</p>' : ''}`;
    if (step === 1) find('[data-wiz="add"]').disabled = !find('#wiz-folder').value;
    if (step === 3) {
        find('#wiz-more').ontoggle = event => expandedProviders = event.target.open;
        for (const input of root.querySelectorAll('[data-credential]')) {
            input.value = credentials[input.dataset.provider]?.[input.dataset.credential] || '';
        }
    }
    validate();
    if (scroll) {
        const heading = find('h2');
        heading.tabIndex = -1;
        heading.focus({preventScroll:true});
        window.scrollTo(0,0);
    }
}

// Rechecking a saved provider or language must preserve its priority.
function savedOrder(saved, selected) {
    return saved.filter(code => selected.includes(code)).concat(selected.filter(code => !saved.includes(code)));
}

function updateLanguageCodes() {
    const input = find('#wiz-codes');
    const saved = original.languages;
    const codes = new Set();
    for (const token of input.value.toLowerCase().split(/[,\s]+/).filter(Boolean)) {
        // Keep existing codes even if the browser lacks a display name for them.
        if (saved.includes(token) && !quickLanguage(token)) {
            codes.add(token);
            continue;
        }
        if (!/^[a-z]{2,3}$/.test(token) || token === 'und' || !isoNames.of(token)) {
            return 'Enter valid ISO language codes separated by commas, such as pl, ja, sv.';
        }
        const code = new Intl.Locale(token).language;
        const quick = quickLanguage(code);
        if (quick) {
            if (!draft.languages.includes(code)) return 'Select ' + quick.name + ' above.';
            continue;
        }
        codes.add(code);
    }
    draft.languages = savedOrder(saved, [...draft.languages.filter(quickLanguage), ...codes]);
    return draft.languages.length ? '' : 'Choose at least one language.';
}

root.addEventListener('input', event => {
    const {provider, credential} = event.target.dataset;
    if (credential) {
        const fields = credentials[provider] ??= {};
        if (event.target.value.trim()) fields[credential] = event.target.value;
        else delete fields[credential];
        validate();
    }
    if (event.target.id === 'wiz-codes') validate();
});

function validate() {
    let message = '';
    if (step === 0 && !status.storage.available) message = 'Configuration storage is unavailable. Check the storage mount and reload.';
    if (step === 1) {
        if (!enabled().length) message = 'Add or enable at least one folder to continue.';
        else if (enabled().some(r => !access.get(r.path)?.readable))
            message = 'Cannot read this folder. Check the Docker mount, or disable the unavailable folder.';
        else if (enabled().some(r => !access.get(r.path)?.writable))
            message = 'Cannot save subtitles in a read-only folder. Allow write access or disable the folder.';
    }
    const languageError = step === 2 ? updateLanguageCodes() : '';
    if (step === 2) find('#wiz-codes-error').textContent = languageError;
    if (step === 3) {
        if (!draft.providers.some(p => catalog.available.includes(p))) message = 'Choose at least one available provider.';
        else if (draft.providers.some(needsAccount)) message = 'Enter credentials for ' + draft.providers.filter(needsAccount).map(p => names[p] || p).join(', ') + ' or disable the provider.';
        const missing = coverageGaps(status.preview ? draft.languages.filter(quickLanguage) : draft.languages,
            draft.providers.filter(p => !needsAccount(p)), catalog);
        const extra = status.preview ? draft.languages.filter(code => !quickLanguage(code)) : [];
        const coverage = find('#wiz-coverage');
        const notes = [];
        if (missing.length) notes.push('No coverage for ' + missing.join(', '));
        if (extra.length) notes.push('Preview coverage unknown for ' + extra.join(', ').toUpperCase());
        coverage.className = notes.length ? 'wiz-warn' : 'wiz-good';
        coverage.textContent = notes.join(' · ') || '✓ Movies and TV shows covered for ' + languageNames();
    }
    if (step === 2 && draft.subtitle_coverage.embedded_text && !draft.embedded_subtitle_detection_enabled) {
        message = 'Enable embedded detection in Library or turn off counting embedded text subtitles.';
    }
    find('#wiz-error').textContent = message;
    find('button[type="submit"]').disabled = !!(message || languageError);
    return !message && !languageError;
}

root.addEventListener('change', event => {
    const item = event.target;
    const {folder, field, list} = item.dataset;
    if (folder !== undefined) {
        draft.scan_paths[folder].enabled = item.checked;
        draw(false);
        return;
    }
    if (list) {
        draft[list] = item.checked ? savedOrder(original[list], [...draft[list], item.value])
            : draft[list].filter(v => v !== item.value);
    }
    if (field === 'embedded_text') draft.subtitle_coverage.embedded_text = item.checked;
    else if (field) draft[field] = item.type === 'checkbox' ? item.checked : item.type === 'number' ? item.valueAsNumber : item.value;
    if (item.name === 'wiz-mode') {
        draft.automation_scan_enabled = item.value !== '0';
        draft.automation_download_enabled = item.value === '2';
        find('#wiz-schedule').hidden = !mode();
        find('#wiz-schedule').querySelectorAll('label').forEach((row,i) => row.hidden = mode() <= i);
    }
    validate();
});
function fail(error) {
    busy = false;
    root.innerHTML = `<section class="card"><h2>Setup interrupted</h2><p role="alert">${escape(error.message)}</p>
        <footer>${exitLink()}${button('retry', 'Try again')}</footer></section>`;
}

async function openWizard() {
    document.body.classList.add('setting-up');
    if (draft) return draw();
    root.innerHTML = '<p role="status">Loading setup…</p>';
    const [settings, info, choices, services] = await Promise.all([
        api('settings'), api('status'), api('languages'), api('providers/catalog')
    ]);
    firstRun = settings.setup_required ?? !settings.scan_paths.length;
    status = info;
    catalog = services;
    languages = ['en','sl','de','fr','es','it','hr','sr','pt','nl']
        .map(code => choices.find(item => item.code === code) || {code, name: isoNames.of(code)});
    folders = await api('fs/list');
    const fields = ['scan_paths', 'min_video_size_mb', 'embedded_subtitle_detection_enabled', 'languages',
        'download_min_score_percent', 'automation_replace_if_better_score', 'providers',
        'automation_scan_enabled', 'automation_download_enabled', 'automation_scan_schedule', 'automation_download_schedule'];
    original = Object.fromEntries(fields.map(field => [field, settings[field]]));
    original.subtitle_coverage = {embedded_text: settings.subtitle_coverage.embedded_text};
    savedCredentials = settings.provider_credentials_configured;
    await Promise.all(settings.scan_paths.map(async ({path}) => {
        access.set(path, await api('fs/access?path=' + encodeURIComponent(path)).catch(() => null));
    }));
    draft = structuredClone(original);
    if (firstRun) {
        if (catalog.available.includes('opensubtitles')) draft.providers = ['opensubtitles'];
        draft.automation_replace_if_better_score = false;
        draft.automation_scan_enabled = true;
        draft.automation_download_enabled = true;
    }
    draw();
}

async function finishSetup(scan) {
    busy = true;
    const changes = Object.fromEntries(Object.entries(draft).filter(([field, value]) =>
        JSON.stringify(value) !== JSON.stringify(original[field])));
    for (const provider of draft.providers) {
        if (Object.keys(credentials[provider] || {}).length) {
            changes.provider_credentials ??= {};
            changes.provider_credentials[provider] = credentials[provider];
        }
    }
    const changed = Object.keys(changes).length > 0;
    if (changed) await api('settings', 'PUT', changes);
    if (scan) {
        try {
            const job = await api('scan/start', 'POST', {});
            location.replace('/?setup=scanning&job=' + encodeURIComponent(job.job_id));
        } catch (error) {
            location.replace(error.status === 409 ? '/?setup=scanning' : '/?setup=scan-failed');
        }
        return;
    }
    location.replace(changed ? '/?setup=saved' : '/');
}

async function followScan() {
    resume.disabled = true;
    try {
        const jobId = new URLSearchParams(location.search).get('job');
        const result = await pollScanStatus({status: jobId ? 200 : 409, data: {job_id: jobId}});
        activityState.scan.lastSummary = buildScanSummary(result);
        await Promise.all([loadDashboardSummary(), loadMedia(), loadScanSourceHealth()]);
        if (result.stage === 'cancelled') showStatus('Scan stopped', 'info');
        else if (result.stage === 'error') showStatus(result.error || 'Scan failed', 'error');
        else if (!result.found_count) showStatus('No videos found. Check your folders and minimum video size in Help → Setup wizard.', 'info');
        else showGuide('complete');
    } catch (error) {
        showStatus(error.message, 'error');
    } finally {
        activityState.scan.running = false;
        updateActivity();
        renderLibrarySetup();
        document.body.classList.remove('wiz-scanning');
        resume.disabled = false;
        history.replaceState(null, '', '/');
    }
}

root.addEventListener('submit', event => {
    event.preventDefault();
    if (busy || !validate()) return;
    const invalid = find('input:invalid');
    if (invalid) {
        const panel = invalid.closest('details');
        if (panel) panel.open = true;
        invalid.reportValidity();
        return;
    }
    if (step === 5) finishSetup(true).catch(fail);
    else { step++; draw(); }
});

async function addFolder(path) {
    if (!path) return;
    if (draft.scan_paths.some(row => row.path === path)) {
        showStatus('This folder is already in your list.', 'info');
        return;
    }
    if (!access.has(path)) access.set(path, await api('fs/access?path=' + encodeURIComponent(path)));
    draft.scan_paths.push({path, enabled:true});
    draw(false);
    find('[data-folder="' + (draft.scan_paths.length - 1) + '"]').focus();
}

// Use Studio's folder dialog while keeping the selection in the wizard draft.
document.getElementById('browser-add').addEventListener('click', () => {
    if (pathBrowserState.target !== 'wizard') return;
    addFolder(pathBrowserState.currentPath).catch(fail);
});

root.addEventListener('click', event => {
    const target = event.target.closest('[data-wiz]');
    if (!target || busy) return;
    const {wiz, index} = target.dataset;
    if (wiz === 'continue') return finishSetup(false).catch(fail);
    if (wiz === 'skip') return location.replace(firstRun ? '/?setup=skip' : '/?setup=cancel');
    if (wiz === 'retry') return openWizard().catch(fail);
    if (wiz === 'back') step--;
    if (wiz === 'edit') step = Number(index);
    if (wiz === 'add') return addFolder(find('#wiz-folder').value).catch(fail);
    if (wiz === 'browse') {
        openPathBrowser('wizard');
        document.getElementById('browser-add').textContent = 'Add selected folder';
        return;
    }
    if (wiz === 'remove') draft.scan_paths.splice(Number(index), 1);
    draw(wiz === 'edit' || wiz === 'back');
});

const help = document.querySelector('#help-tab');
const resume = document.createElement('button');
resume.className = 'btn btn-secondary mb-md';
resume.textContent = 'Setup wizard';
help.prepend(resume);
resume.onclick = () => {
    showTab('dashboard');
    openWizard().catch(fail);
};
document.querySelector('#nav-help').addEventListener('click', () => {
    if (!document.body.classList.contains('setting-up')) return;
    document.body.classList.remove('setting-up');
    resume.textContent = '← Return to setup';
    window.scrollTo(0,0);
});

function showGuide(scenario) {
    document.body.classList.remove('setting-up');
    const cancelled = scenario === 'cancel';
    const guide = document.createElement('aside');
    guide.className = 'card wiz-guide mb-lg';
    guide.innerHTML = scenario === 'complete'
        ? `<div><strong>Library scanned</strong><p>Open a title in Media Files and choose Subtitle candidates to search for your first subtitle.</p></div>
        ${button('missing','View missing subtitles')}`
        : `<div><strong>${cancelled ? 'Setup cancelled' : 'Setup skipped'}</strong><p>You can reopen the wizard from Help at any time.</p></div>
        ${button('resume', cancelled ? 'Reopen wizard' : 'Resume setup')}`;
    guide.innerHTML += '<button class="wiz-link" aria-label="Dismiss setup guidance" data-wiz="dismiss">' + icon('close') + '</button>';
    document.querySelector('#dashboard-tab').prepend(guide);
    guide.onclick = event => {
        const action = event.target.closest('button')?.dataset.wiz;
        if (!action) return;
        guide.remove();
        if (action === 'missing') openLibraryCount('all', 'missing');
        if (action === 'resume') openWizard().catch(fail);
    };
}

const scenario = new URLSearchParams(location.search).get('setup');
if (scenario === 'skip' || scenario === 'cancel') {
    showGuide(scenario);
    if (scenario === 'cancel') history.replaceState(null, '', '/');
} else if (location.pathname === '/setup' || document.body.classList.contains('setting-up')) {
    openWizard().catch(fail);
} else if (['scanning', 'saved', 'scan-failed'].includes(scenario)) {
    document.body.classList.add('wiz-configured');
    window.addEventListener('DOMContentLoaded', () => {
        if (scenario === 'scan-failed') {
            history.replaceState(null, '', '/');
            showStatus('Settings saved. Scan could not start. Retry from Media Library.', 'error');
        } else if (scenario === 'saved') {
            history.replaceState(null, '', '/');
            showStatus('Settings saved. Start a scan from Media Library whenever you’re ready.', 'success');
        } else {
            document.body.classList.add('wiz-scanning');
            followScan();
        }
    }, {once:true});
}
