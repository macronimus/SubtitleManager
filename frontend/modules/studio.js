// Studio borrows the live controls. Moving them preserves form state and listeners,
// including the folder and language editors shared with Dashboard.
const tabs = {
    paths: 'Library', providers: 'Providers', handling: 'Subtitles',
    automation: 'Automation', health: 'Health & Sync', interface: 'System'
};

const icons = {
    tune: 'M3 6h4m4 0h10M3 18h10m4 0h4M7 3v6h4V3zM13 15v6h4v-6z',
    cc: 'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2zM10 10a3 3 0 1 0 0 4m8-4a3 3 0 1 0 0 4',
    lang: 'M3 5h12M9 2v3M5 8c2 4 5 7 8 8M13 5Q11 14 3 17m10 4 4-11 5 11m-7-4h5',
    folder: 'M2 7V5q0-1 2-1h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2zM2 10h20',
    exclude: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M5 5l14 14',
    shield: 'M12 2l9 4v6q0 6-9 10-9-4-9-10V6zM8 12l3 3 5-6',
    server: 'M3 3h18v7H3zM3 14h18v7H3zM6 6.5h1M6 17.5h1',
    file: 'M14 2H6a2 2 0 0 0-2 2v16q0 2 2 2h12q2 0 2-2V8zM14 2v6h6M8 13h8M8 17h5',
    clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    pulse: 'M2 12h5l3-9 4 18 3-9 5 0',
    reset: 'M3 10a9 9 0 1 1 1 7M3 4v6h6',
    filter: 'M3 5h18l-7 8v5l-4 2v-7z',
    search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6'
};

const byId = id => document.getElementById(id);
const panel = key => byId('settings-panel-' + key);
const body = key => panel(key).querySelector('.settings-section-body');
const group = id => byId(id).closest('.input-group');
const row = id => byId(id).closest('label');

function add(parent, tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text) node.textContent = text;
    parent.append(node);
    return node;
}

function icon(parent, name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', icons[name]);
    svg.append(path);
    parent.prepend(svg);
}

export function initStudioIcons() {
    for (const heading of document.querySelectorAll('.studio-box h3[data-icon]')) {
        icon(heading, heading.dataset.icon);
    }
}

function coverageStatus(language, type, providers, catalog) {
    if (!catalog) return 'unknown';
    let status = 'missing';
    for (const provider of providers) {
        if (catalog.enabled_unavailable?.includes(provider)) continue;
        const supported = catalog.supported_languages?.[provider];
        const media = catalog.supports?.[provider]?.[type];
        if (media === false || (Array.isArray(supported) && !supported.includes(language))) continue;
        if (media && Array.isArray(supported)) return 'covered';
        status = 'unknown';
    }
    return status;
}

// Unknown support is not evidence that a provider cannot serve a language.
export function coverageGaps(languages, providers, catalog) {
    const gaps = [];
    for (const language of languages) {
        for (const type of ['movie', 'episode']) {
            if (coverageStatus(language, type, providers, catalog) === 'missing') {
                gaps.push(language.toUpperCase() + (type === 'movie' ? ' movies' : ' episodes'));
            }
        }
    }
    return gaps;
}

// Most form IDs are the saved key with hyphens. Keep exceptions and compound
// controls here so indicators use the same normalized comparison as Save.
const settingIds = {
    automation_download_max_items_per_run: 'automation-download-max-items',
    download_item_timeout_seconds: 'download-item-timeout',
    delay_between_downloads: 'automation-download-delay',
    min_video_size_mb: 'min-video-size',
    max_path_display_chars: 'max-path-display',
    log_refresh_interval_seconds: 'log-refresh',
    log_flush_interval_seconds: 'log-flush-interval',
    subtitle_encoding: 'encoding',
    enable_delete_feature: 'enable-delete'
};
const pathLists = {
    scan_paths: ['path-list', 'Media folders', 'new-path'],
    excluded_scan_paths: ['excluded-path-list', 'Excluded folders', 'new-excluded-path'],
    copy_path_mappings: ['copy-path-mapping-list', 'Copy path mappings', 'new-copy-source-prefix']
};
const policyFields = {
    min_score_percent: ['min', null], upgrade_until_score_percent: ['upgrade', null],
    provider_strategy: ['strategy', null], provider_priority: ['priority', []],
    hearing_impaired: ['hi', 'any'], allow_machine_translated: ['machine', true]
};

export function pendingFields({ saved, draft, keys = [], invalid = [] } = {}) {
    const fields = new Map();
    const compare = (id, before, after) => {
        if (JSON.stringify(before) !== JSON.stringify(after)) fields.set(id, { before, after });
    };
    const token = value => value.replace(/[^a-z0-9_-]/g, '-');
    for (const key of keys) {
        const before = saved[key], after = draft[key];
        if (key === 'subtitle_coverage') {
            for (const name of Object.keys(after)) compare('coverage-' + name, before[name], after[name]);
        } else if (key === 'language_policies') {
            // An omitted language has all the global defaults.
            for (const code of Object.keys({ ...before, ...after })) {
                for (const [name, [suffix, fallback]] of Object.entries(policyFields)) {
                    compare(code + '-' + suffix, before[code]?.[name] ?? fallback, after[code]?.[name] ?? fallback);
                }
            }
        } else if (key === 'providers') {
            const names = new Set([...before, ...after]);
            for (const name of names) compare('provider-enabled-' + token(name), before.includes(name), after.includes(name));
            if (names.size === before.length && names.size === after.length) {
                fields.set('provider-catalog-list', { label: 'Provider order', before, after });
            }
        } else if (key === 'provider_credentials') {
            // Only keep the provider and field names, never the entered credentials.
            for (const [provider, credentials] of Object.entries(after)) {
                for (const name of Object.keys(credentials)) {
                    if (credentials[name] === before[provider]?.[name]) continue;
                    fields.set('provider-cred-' + token(provider) + '-' + token(name),
                        { label: provider + ' · ' + name.replaceAll('_', ' '), note: 'Credential updated' });
                }
            }
        } else if (key === 'clear_provider_credentials') {
            for (const provider of after) {
                fields.set('provider-clear-' + token(provider), { label: provider + ' credentials', note: 'Clear on save' });
            }
        } else if (pathLists[key]) {
            const [id, label, addId] = pathLists[key];
            const original = new Set(before.map(item => JSON.stringify(item)));
            const rows = after.flatMap((item, index) => original.has(JSON.stringify(item)) ? [] : [index]);
            const index = rows[0];
            const toggled = rows.length === 1 && before.length === after.length && before[index].enabled !== after[index].enabled;
            const note = toggled ? 'Row ' + (index + 1) + ' · ' + (after[index].enabled ? 'Off → On' : 'On → Off')
                : rows.length ? 'Edited ' + (rows.length === 1 ? 'row ' : 'rows ') + rows.map(i => i + 1).join(', ')
                : before.length === after.length ? 'Order changed' : (before.length - after.length) + ' removed';
            fields.set(id, { label, note, rows, addId, toggled });
        } else {
            fields.set(settingIds[key] || key.replaceAll('_', '-'), { before, after });
        }
    }
    // A clamped numeric draft can equal the saved value while still being invalid.
    for (const field of invalid) fields.set(field.id, { note: 'Check this value' });
    return fields;
}

const titleText = el => el && [...el.childNodes].filter(n => n.nodeType === Node.TEXT_NODE)
    .map(n => n.textContent).join(' ').trim();

function changeLabel(label) {
    return titleText(label) || label?.querySelector('span')?.textContent.trim();
}

function changeValue(field, value) {
    if (typeof value === 'boolean') return value ? 'On' : 'Off';
    if (Array.isArray(value)) return value.join(', ') || 'None';
    if (field.options) return [...field.options].find(option => option.value === (value ?? ''))?.textContent || value;
    return value == null ? 'Use global' : String(value) || 'Empty';
}

function initChangeReview(reveal, checks) {
    const menu = byId('settings-changes');
    const list = byId('settings-changes-list');
    const markers = new Set();
    function mark(node) {
        node.dataset.unsaved = '';
        markers.add(node);
    }
    menu.onkeydown = event => {
        if (event.key !== 'Escape' || !menu.open) return;
        menu.open = false;
        menu.querySelector('summary').focus();
    };
    document.addEventListener('click', event => {
        if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    menu.onfocusout = event => {
        if (event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open = false;
    };

    return changes => {
        for (const node of markers) delete node.dataset.unsaved;
        markers.clear();
        list.replaceChildren();
        const pending = pendingFields(changes);
        if (!pending.size) menu.open = false;
        for (const [id, change] of pending) {
            const field = byId(id);
            if (!field) continue;
            const card = field.closest('.studio-box');
            const heading = card?.querySelector('h3');
            const label = field.labels?.[0];
            const name = change.label || changeLabel(label) || id;
            const context = [heading?.querySelector('.studio-crumb')?.textContent.replace(' ›', ''), titleText(heading),
                titleText(field.closest('details')?.querySelector('summary')),
                changeLabel(field.closest('.automation-workflow')?.querySelector('label'))];
            let target = field;
            if (change.rows) {
                const rows = field.querySelectorAll('.settings-path-row');
                for (const index of change.rows) if (rows[index]) mark(rows[index]);
                mark(field.closest('details')?.querySelector('summary') || heading || field);
                target = rows[change.rows[0]]?.querySelector(change.toggled ? 'input[type=checkbox]' : 'input[type=text]') || byId(change.addId);
            } else if (id === 'provider-catalog-list') {
                mark(heading);
                target = field.querySelector('.provider-item-checkbox');
            } else {
                mark(label || field);
                if (id === 'languages') {
                    for (const [code, check] of checks) {
                        if (change.before.includes(code) !== change.after.includes(code)) mark(check.closest('label'));
                    }
                }
            }
            const button = add(list, 'button', 'studio-change');
            button.type = 'button';
            add(button, 'small', '', [...new Set(context.filter(text => text && text !== name))].join(' › '));
            add(button, 'strong', '', name);
            add(button, 'span', '', change.note || changeValue(field, change.before) + ' → ' + changeValue(field, change.after));
            button.onclick = () => {
                menu.open = false;
                if (field.disabled && id === 'copy-subdir-subtitles-next-to-media') target = byId('detect-subdir-external-subtitles');
                reveal(target);
            };
        }
    };
}

// Search labels, configuration keys and static help. Never index entered values.
const searchAliases = {
    'new-path': 'media folders scan paths add folder',
    'new-excluded-path': 'Excluded scan paths · Ignore folders',
    'ignore-find': 'Ignored media · Ignored items · Ignore list · Restore excluded files · Edit video paths in bulk',
    'new-copy-source-prefix': 'copy path mappings source target prefix',
    languages: 'subtitle languages',
    encoding: 'subtitle encoding',
    'automation-download-delay': 'delay between downloads',
    'automation-download-max-items': 'automation download max items per run',
    'download-item-timeout': 'download item timeout seconds',
    'automation-retire-min-age-days': 'Retirement rule',
    'automation-retire-min-attempts': 'Retirement rule',
    'enable-delete': 'enable delete feature',
    'theme-select': 'appearance',
    'log-refresh': 'log refresh interval seconds',
    'log-flush-interval': 'log flush interval seconds'
};

function words(text) {
    return text.toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
}

export function matchSettings(entries, query) {
    const modified = /(?:^|\s)@modified(?=\s|$)/i.test(query);
    const terms = words(query.replace(/(?:^|\s)@modified(?=\s|$)/gi, ' '));
    if (!terms.length && !modified) return { modified, terms, hits: [] };
    const phrase = [...terms].sort().join(' ');
    const exact = [], direct = [], related = [];
    const matches = tokens => terms.every(term => tokens.some(token => token.includes(term)));
    for (const entry of entries) {
        if (modified && !entry.modified) continue;
        const keys = words(entry.name + ' ' + (entry.alias || ''));
        const category = [entry.alias, entry.section, entry.card].some(text => text && words(text).sort().join(' ') === phrase);
        if (phrase && category) exact.push(entry);
        else if (matches(keys)) direct.push(entry);
        else if (matches(keys.concat(words(entry.context)))) related.push(entry);
    }
    // A heading like "Performance and timeouts" shouldn't outrank actual timeout fields.
    return { modified, terms, hits: exact.length ? exact : direct.length ? direct : related };
}

// Paint text ranges without rewriting the controls, labels or their event listeners.
function highlightSearch(terms, labels) {
    if (!window.CSS?.highlights || !window.Highlight) return;
    CSS.highlights.delete('studio-match');
    if (!terms.length || !labels.size) return;
    // words() only returns letters and digits. Match longer overlapping terms first.
    const pattern = new RegExp([...terms].sort((a, b) => b.length - a.length).join('|'), 'giu');
    const highlight = new Highlight();
    for (const label of labels) {
        const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            for (const match of node.data.matchAll(pattern)) {
                const range = new Range();
                range.setStart(node, match.index);
                range.setEnd(node, match.index + match[0].length);
                highlight.add(range);
            }
        }
    }
    CSS.highlights.set('studio-match', highlight);
}

function searchEntries(resets) {
    const changed = new Set(resets.filter(item => !item.button.hidden).map(item => item.field));
    const entries = [];
    for (const tab of document.querySelectorAll('#settings-tab .settings-section:has(> .studio-layout)')) {
        const key = tab.id.slice('settings-panel-'.length);
        const section = tabs[key];
        const fields = tab.querySelectorAll('.studio-box :is(input[id], select, textarea, #load-subtitle-backups, #preview-next-run)');
        for (const field of fields) {
            if (field.closest('#file-exclusions') && field.id !== 'ignore-find') continue;
            if (field.closest('[data-studio-hidden], .hidden, #path-list, #excluded-path-list, #copy-path-mapping-list, .statistics-filters, .provider-item-credentials') ||
                field.dataset.providerCredential || field.disabled || field.type === 'password' || field.type === 'range' ||
                field.id === 'new-copy-target-prefix') continue;
            const box = field.closest('.studio-box');
            const row = field.closest('.provider-item, .studio-check, .input-group, .automation-rule-requirement, .settings-excluded-paths-block, #file-exclusions, .settings-copy-mappings-block, #subtitle-backups, .studio-test')
                || field.closest('.settings-path-add-row')
                || field.closest('label') || field.parentElement;
            const label = field.labels?.[0];
            const name = label?.textContent || field.getAttribute('aria-label') || (field.tagName === 'BUTTON' ? field.textContent : '');
            const flow = field.closest('.automation-workflow')?.querySelector('label');
            const rule = field.closest('div.automation-rule-panel')?.querySelector('.automation-rule-title');
            const topic = rule || field.closest('fieldset')?.querySelector('legend');
            const summary = field.closest('details')?.querySelector('summary');
            const heading = box.querySelector('h3');
            const card = titleText(heading);
            const choices = field.id === 'languages' && box.querySelector('.settings-toggle-grid');
            const languages = choices ? 'ISO ' + [...choices.querySelectorAll('label')].map(el => el.textContent).join(' ') : '';
            const options = field.id && field.options ? [...field.options].map(o => o.textContent) : [];
            const setting = row.dataset.provider ? 'provider ' + row.dataset.provider : field.id;
            entries.push({
                key, field, row, choices, section, card, rule, modified: changed.has(field),
                labels: [heading, summary, flow, topic, label, choices, field.tagName === 'BUTTON' && field].filter(Boolean),
                name: [name, setting, ...options, languages].join(' '), alias: searchAliases[field.id],
                context: [section, card, titleText(summary), flow?.textContent, topic?.textContent, label?.title].join(' '),
                options
            });
        }
    }
    return entries;
}

function addSearch(nav, resets, ensureProviders) {
    const tools = document.createElement('div');
    tools.className = 'studio-tools';
    nav.before(tools);
    tools.append(nav);
    const page = tools.parentElement;
    const scopes = add(tools, 'div', 'settings-subtabs studio-scopes');
    scopes.setAttribute('role', 'group');
    scopes.setAttribute('aria-label', 'Filter search results by section');
    scopes.hidden = true;
    const search = add(tools, 'div', 'studio-search');
    icon(search, 'search');
    const input = add(search, 'input', '');
    input.type = 'search';
    input.id = 'studio-search';
    input.maxLength = 200;
    input.placeholder = 'Search settings';
    input.setAttribute('aria-label', input.placeholder);
    input.autocomplete = 'off';
    const modifier = add(search, 'button', 'studio-filter');
    icon(modifier, 'filter');
    modifier.title = 'Show settings changed from their defaults (@modified)';
    modifier.setAttribute('aria-label', modifier.title);
    modifier.setAttribute('aria-pressed', 'false');
    const status = document.createElement('p');
    status.className = 'sr-only';
    status.setAttribute('role', 'status');
    tools.after(status);
    const buttons = new Map();
    let scope = 'all';
    let first;
    const opened = new Set();
    for (const [key, name] of Object.entries({ all: 'All', ...tabs })) {
        const button = add(scopes, 'button', '', name);
        button.onclick = () => { scope = key; render(); };
        buttons.set(key, button);
    }

    function clear() {
        input.value = '';
        render();
    }

    function render() {
        const query = input.value.trim();
        if (!query && scopes.hidden) return;
        for (const note of page.querySelectorAll('.studio-match-note')) note.remove();
        if (query) ensureProviders();
        const { modified, terms, hits } = matchSettings(query ? searchEntries(resets) : [], query);
        const counts = { all: hits.length };
        for (const hit of hits) counts[hit.key] = (counts[hit.key] || 0) + 1;
        if (!counts[scope]) scope = 'all';
        nav.hidden = !!query;
        scopes.hidden = !query;
        modifier.setAttribute('aria-pressed', String(modified));
        page.classList.toggle('studio-searching', !!query);
        for (const [key, button] of buttons) {
            button.hidden = key !== 'all' && !counts[key];
            button.textContent = (tabs[key] || 'All') + ' (' + (counts[key] || 0) + ')';
            button.setAttribute('aria-pressed', String(key === scope));
        }
        for (const key of Object.keys(tabs)) {
            panel(key).hidden = query ? !counts[key] || (scope !== 'all' && scope !== key)
                : byId('settings-nav-' + key).getAttribute('aria-selected') !== 'true';
        }

        // Keep the original controls, listeners and draft in their native panels.
        for (const node of page.querySelectorAll('[data-search-part]')) node.removeAttribute('data-search-part');
        first = null;
        const labels = new Set();
        const mentions = text => text && terms.some(term => text.toLowerCase().includes(term));
        for (const hit of hits) {
            const { key, field, row, choices } = hit;
            if (panel(key).hidden) continue;
            first ||= field;
            for (const label of hit.labels) labels.add(label);
            // Explain a hit like "backup" on the setting labelled "Log File Count".
            const label = field.labels?.[0];
            if (terms.length && label && !hit.labels.some(node => mentions(node.textContent))) {
                const aliases = (hit.alias || '').split(' · ');
                const reason = aliases.find(alias => terms.every(term => alias.toLowerCase().includes(term)))
                    || [field.id.replaceAll('-', '_'), ...aliases, ...hit.options, label.title].find(mentions);
                if (reason) add(hit.rule || label, 'small', 'studio-match-note', reason);
            }
            if (choices) choices.dataset.searchPart = 'result';
            row.dataset.searchPart = 'result';
            for (let node = row.parentElement; node && node !== panel(key); node = node.parentElement) {
                if (node.dataset.searchPart) break;
                node.dataset.searchPart = 'group';
                if (node.tagName === 'DETAILS' && !node.open) {
                    node.open = true;
                    opened.add(node);
                }
            }
        }
        for (const details of opened) {
            if (details.dataset.searchPart) continue;
            details.open = false;
            opened.delete(details);
        }
        highlightSearch(terms, labels);
        const empty = query && !hits.length;
        status.className = empty ? 'studio-empty card text-secondary' : 'sr-only';
        status.textContent = !query ? '' : empty ? 'No matching settings. Try fewer words or clear the search.'
            : counts[scope] + (counts[scope] === 1 ? ' matching setting' : ' matching settings');
    }
    modifier.onclick = () => {
        input.value = modifier.getAttribute('aria-pressed') === 'true'
            ? input.value.replace(/(?:^|\s)@modified(?=\s|$)/gi, '').trim() : '@modified ' + input.value;
        input.focus();
        scope = 'all';
        render();
    };
    input.oninput = () => { scope = 'all'; render(); };
    input.onkeydown = event => {
        if (event.isComposing || !first || !['Enter', 'ArrowDown'].includes(event.key)) return;
        event.preventDefault();
        first.focus();
    };
    page.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || scopes.hidden) return;
        event.preventDefault();
        clear();
        input.focus();
    });
    return { clear, render };
}

export function mountStudioSettings({ nav, reveal, select, scan, ensureProviders }) {
    function columns(key) {
        const layout = add(panel(key), 'div', 'studio-layout');
        return [add(layout, 'div', 'studio-column'), add(layout, 'div', 'studio-column')];
    }
    function card(column, symbol, title, ...nodes) {
        const box = add(column, 'section', 'studio-box card');
        const heading = add(box, 'h3', '', title);
        const key = column.closest('.settings-section').id.slice('settings-panel-'.length);
        heading.prepend(add(heading, 'span', 'studio-crumb', tabs[key] + ' ›'));
        icon(heading, symbol);
        box.append(...nodes);
        return box;
    }
    function link(parent, text, handler) {
        const button = add(parent, 'button', 'studio-link', text);
        button.onclick = handler;
    }
    function disclosure(parent, title, ...nodes) {
        const details = add(parent, 'details', '');
        add(details, 'summary', '', title);
        details.append(...nodes);
        return details;
    }

    const [library, scanning] = columns('paths');
    const folders = card(library, 'folder', 'Media folders', byId('path-warning-banner'), byId('settings-folders'));
    const addRow = byId('new-path').parentElement;
    const browse = disclosure(folders, 'Add a folder', byId('path-mode-help'), addRow);
    const run = add(folders, 'button', 'btn btn-secondary', 'Scan');
    run.onclick = scan;

    const exclusions = card(library.parentElement, 'exclude', 'Exclusions');
    exclusions.id = 'settings-exclusions';
    add(exclusions.querySelector('h3'), 'button', 'studio-link', 'View excluded files →').dataset.action = 'review-ignored';
    const excluded = disclosure(exclusions, 'Excluded folders', document.querySelector('.settings-excluded-paths-block'));
    const excludedCount = add(excluded.querySelector('summary'), 'small', '');
    const excludedFiles = disclosure(exclusions, 'Excluded files', byId('file-exclusions'));
    add(excludedFiles.querySelector('summary'), 'small', '').id = 'ignore-path-count';
    const languages = card(library, 'lang', 'Preferred languages');
    link(languages.querySelector('h3'), 'Preferences →', () => select('handling', true));
    const names = new Map([['en', 'English'], ['sl', 'Slovenian'], ['de', 'German'], ['fr', 'French'], ['hr', 'Croatian']]);
    const choices = add(languages, 'div', 'settings-toggle-grid');
    const codes = byId('languages');
    const checks = new Map();
    for (const [code, name] of names) {
        const label = add(choices, 'label', 'settings-toggle-row');
        const check = add(label, 'input', '');
        check.type = 'checkbox';
        add(label, 'span', '', name);
        checks.set(code, check);
        check.onchange = () => {
            const values = codes.value.split(',').map(value => value.trim()).filter(Boolean);
            codes.value = (check.checked ? [...values, code] : values.filter(value => value.toLowerCase() !== code)).join(',');
            codes.dispatchEvent(new Event('input', { bubbles: true }));
        };
    }
    disclosure(languages, 'Edit language codes', byId('settings-languages'));
    const scanBox = card(scanning, 'tune', 'Scanning', group('min-video-size'), row('embedded-subtitle-detection-enabled'));
    const scanExample = add(scanBox, 'p', 'studio-example');
    disclosure(scanBox, 'Performance and timeouts', group('scan-batch-size'), group('embedded-subtitle-parser-mode'),
        group('scan-timeout-normal-seconds'), group('scan-timeout-deep-seconds'), group('scan-stall-timeout-seconds'));
    disclosure(scanBox, 'Metadata cache', row('scan-metadata-cache-enabled'), group('scan-cache-ttl-days'));
    const sourceHealth = byId('scan-source-health');
    const history = disclosure(scanBox, 'Last scan by folder', sourceHealth);
    function setSetupMode(setup) {
        // The dashboard's first-run editor needs both controls outside Settings.
        const editor = byId('folder-editor');
        const destination = setup ? editor : browse;
        if (addRow.parentElement !== destination) {
            destination.append(addRow);
            (setup ? editor : history).append(sourceHealth);
        }
    }
    const support = card(scanning, 'shield', 'Provider coverage');
    link(support.querySelector('h3'), 'Providers →', () => select('providers', true));
    const message = add(support, 'div', 'studio-coverage');
    const [sources, tests] = columns('providers');
    const providersBox = card(sources, 'server', 'Subtitle providers', byId('provider-catalog-list'));
    const providerCount = add(providersBox.querySelector('h3'), 'small', '');
    const more = document.createElement('details');
    const moreTitle = add(more, 'summary', '');
    const options = card(sources, 'tune', 'Provider options', byId('provider-statistics'));
    byId('provider-statistics').append(byId('provider-catalog-note'));
    const timing = disclosure(options, 'Search strategy and timing');
    link(timing, 'Provider strategy →', () => reveal(byId('provider-strategy')));
    link(timing, 'Download timing and retries →', () => reveal(byId('download-item-timeout')));

    const languageBox = card(tests, 'shield', 'Language coverage');
    link(languageBox.querySelector('h3'), 'Edit languages →', () => select('paths', true));
    const providerCoverage = add(languageBox, 'div', 'studio-coverage');
    const providerWarning = add(languageBox, 'p', 'studio-warning');
    providerWarning.setAttribute('role', 'status');
    const testBox = card(tests, 'cc', 'Test a search');
    const testControls = add(testBox, 'div', 'studio-test');
    const testProvider = add(testControls, 'select', '');
    testProvider.setAttribute('aria-label', 'Provider to test');
    const test = add(testControls, 'button', 'btn btn-secondary', 'Choose media →');
    test.disabled = true;
    test.dataset.action = 'open-provider-test';
    testProvider.onchange = () => { test.dataset.provider = testProvider.value; };
    add(testBox, 'p', 'studio-example', 'Choose a library title and languages to search with saved credentials. No subtitles will be downloaded.');

    function providerRow(header, support, account, badge, token, requirement) {
        const label = header.querySelector('label');
        const titles = {
            addic7ed: 'Addic7ed', opensubtitles: 'OpenSubtitles', opensubtitlescom: 'OpenSubtitles.com',
            opensubtitlesvip: 'OpenSubtitles VIP', opensubtitlescomvip: 'OpenSubtitles.com VIP',
            slopodnapisi: 'Slo-Podnapisi', podnapisi: 'Podnapisi', tvsubtitles: 'TVsubtitles',
            bsplayer: 'BSPlayer', napiprojekt: 'NapiProjekt', subdl: 'SubDL', subf2m: 'Subf2m'
        };
        label.textContent = titles[token] || token[0].toUpperCase() + token.slice(1);
        const name = add(header, 'span', 'studio-provider-name');
        name.append(header.querySelector('input'), label, badge);
        const info = add(header, 'span', 'studio-provider-info');
        support.textContent = support.textContent.replace('Movies + episodes', 'Movies and TV').replace('Episodes only', 'TV only');
        if (requirement === 'optional') {
            account.title = account.textContent;
            account.textContent = 'Optional account';
        }
        info.append(support, ' · ', account);
    }

    function groupProviders(list) {
        const previous = testProvider.value;
        testProvider.replaceChildren();
        more.replaceChildren(moreTitle);
        for (const item of [...list.children]) {
            const button = item.querySelector('.provider-test-button');
            if (button) {
                const option = add(testProvider, 'option', '', item.querySelector('.provider-name-label').textContent);
                option.value = item.dataset.provider;
                option.selected = option.value === previous;
            }
            if (!item.classList.contains('provider-item-enabled')) more.append(item);
        }
        const count = more.childElementCount - 1;
        if (count) {
            moreTitle.textContent = 'More providers (' + count + ')';
            if (!list.childElementCount) more.open = true;
            list.append(more);
        }
        test.disabled = testProvider.disabled = !testProvider.options.length;
        test.dataset.provider = testProvider.value;
    }

    const [quality, handling] = columns('handling');
    const download = card(quality, 'tune', 'Download quality');
    add(download.querySelector('h3'), 'small', '', 'Manual & automatic');
    const scores = add(download, 'div', 'studio-pair');
    const sliders = ['download-min-score-percent', 'automation-upgrade-until-score-percent'].map(id => {
        const input = byId(id);
        const block = group(id);
        scores.append(block);
        const slider = add(block, 'input', 'studio-slider');
        slider.type = 'range';
        slider.setAttribute('aria-label', input.labels[0].textContent);
        slider.oninput = () => {
            input.value = slider.value;
            input.dispatchEvent(new Event('input', { bubbles: true }));
        };
        return { input, slider };
    });
    download.append(group('provider-strategy'), row('download-skip-wrong-fps'), row('automation-replace-if-better-score'));
    const explanation = add(download, 'p', 'studio-example');
    const preferences = card(quality, 'lang', 'Language preferences');
    link(preferences.querySelector('h3'), 'Edit languages →', () => reveal(byId('languages')));
    const policies = ['en', 'sl'].map(code => {
        const details = byId(code + '-min').closest('details');
        preferences.append(details);
        details.querySelector('summary').remove();
        const summary = add(details, 'summary', '');
        add(summary, 'span', 'studio-code', code.toUpperCase());
        summary.append(names.get(code));
        details.prepend(summary);
        const info = add(summary, 'small', '');
        return { code, details, info };
    });
    const fallback = add(preferences, 'p', 'text-secondary small');
    const coverage = card(handling, 'cc', 'Subtitle coverage', byId('coverage-options'));
    const examples = add(coverage, 'div', 'studio-example');
    const files = card(handling, 'file', 'File handling', group('encoding'), row('detect-subdir-external-subtitles'),
        byId('copy-subdir-subtitles-wrap'));
    disclosure(files, 'Rename and delete controls', row('enable-delete'), row('show-subtitle-rename-button'));
    files.append(byId('subtitle-backups'));

    const [schedules, limits] = columns('automation');
    card(schedules, 'clock', 'Schedules', document.querySelector('.automation-workflows'),
        byId('automation-health-enabled').closest('.automation-workflow'),
        byId('automation-sync-enabled').closest('.automation-workflow'));
    card(limits, 'tune', 'Download limits', group('automation-download-max-items'),
        group('automation-download-release-max-age-years'), row('automation-download-dry-run'),
        byId('download-item-timeout').closest('details'));
    card(limits, 'cc', 'Next run', byId('preview-next-run').parentElement);

    const [health, sync] = columns('health');
    const healthNodes = [...body('health').children];
    const headings = healthNodes.filter(node => node.tagName === 'H4');
    const sections = [health, sync, sync, health];
    headings.forEach((heading, i) => {
        const content = healthNodes.slice(healthNodes.indexOf(heading) + 1,
            headings[i + 1] ? healthNodes.indexOf(headings[i + 1]) : healthNodes.length);
        const box = card(sections[i], ['pulse', 'clock', 'cc', 'file'][i], heading.textContent, ...content);
        if (i === 1) box.append(byId('sync-timeout-seconds').closest('details'));
    });
    const [appearance, logging] = columns('interface');
    card(appearance, 'tune', 'Interface', ...body('interface').children);
    const mappings = card(appearance, 'folder', 'Copy path mappings', document.querySelector('.settings-copy-mappings-block'));
    add(mappings, 'p', 'text-secondary small',
        'Map a Docker path like /media/movies to Z:\\Movies so you can paste copied folder paths into File Explorer. Only the clipboard path changes.');
    card(logging, 'file', 'Logging', ...body('logging').children);

    const resets = [];
    // Only static settings have markup defaults. Exclude credentials, transient
    // editors and provider filters, which have separate reset semantics.
    const fields = document.querySelectorAll('.studio-layout :is(input[id],select[id],textarea[id])');
    for (const field of fields) {
        if (field.closest('#provider-catalog-list, .statistics-filters')) continue;
        if (field.closest('#folder-editor, #settings-exclusions, .settings-copy-mappings-block') ||
            ['theme-select', 'languages'].includes(field.id)) continue;
        const checkbox = field.type === 'checkbox';
        const initial = checkbox ? field.defaultChecked :
            field.options ? [...field.options].find(option => option.defaultSelected)?.value ?? field.options[0].value :
            field.defaultValue;
        const name = field.labels[0]?.textContent.trim() || field.id;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'studio-reset';
        button.title = 'Reset ' + name + ' to ' + (initial === '' ? 'global' : initial);
        button.setAttribute('aria-label', button.title);
        icon(button, 'reset');
        const anchor = checkbox ? field.closest('label') : field.labels[0] || field;
        if (checkbox) {
            const wrap = document.createElement('div');
            wrap.className = 'studio-check';
            anchor.before(wrap);
            wrap.append(anchor, button);
        } else anchor.after(button);
        button.onclick = () => {
            if (checkbox) field.checked = initial;
            else field.value = initial;
            field.dispatchEvent(new Event('change', { bubbles: true }));
            field.focus();
        };
        resets.push({ button, field, initial, checkbox });
    }

    const search = addSearch(nav, resets, ensureProviders);
    const showChanges = initChangeReview(reveal, checks);
    function update({ languages, providers, catalog, dirty, canScan }) {
        for (const { button, field, initial, checkbox } of resets) {
            button.hidden = (checkbox ? field.checked : field.value) === initial;
        }
        run.disabled = !canScan;
        run.textContent = dirty ? 'Save and scan' : 'Scan';
        excludedCount.textContent = byId('excluded-path-list').querySelectorAll('.settings-path-row').length;
        const size = byId('min-video-size');
        scanExample.textContent = !size.validity.valid ? 'Enter a minimum size of 0 MB or more.' :
            size.valueAsNumber === 0 ? 'All video sizes are included.' :
            'Videos below ' + size.value + ' MB are skipped. Set the minimum to 0 to include all sizes.';
        const selected = languages.map(code => code.toLowerCase());
        for (const [code, check] of checks) check.checked = selected.includes(code);
        const gaps = coverageGaps(languages, providers, catalog);
        providerCount.textContent = providers.length + ' selected';
        providerWarning.hidden = !gaps.length;
        providerWarning.textContent = gaps.length ? 'No enabled provider covers ' + gaps.join(', ') + '.' : '';
        message.textContent = languages.length ? '' : 'Choose preferred languages to check coverage.';
        for (const code of languages) {
            const line = add(message, 'div', '', names.get(code.toLowerCase()) || code.toUpperCase());
            for (const [type, label] of [['movie', 'Movies'], ['episode', 'TV']]) {
                const status = coverageStatus(code, type, providers, catalog);
                const marker = { covered: '✓ ', missing: '× ', unknown: '? ' }[status];
                const item = add(line, 'span', status, marker + label);
                item.title = { covered: 'Supported by an enabled provider', missing: 'No enabled provider', unknown: 'Support unknown' }[status];
            }
        }
        providerCoverage.replaceChildren(...[...message.childNodes].map(node => node.cloneNode(true)));
        for (const { input, slider } of sliders) slider.value = input.value;
        const minimum = sliders[0].input.value;
        explanation.textContent = sliders.some(({ input }) => !input.validity.valid) ? 'Enter scores between 0 and 100.' :
            'Accept matches from ' + minimum + '%. ' + (byId('automation-replace-if-better-score').checked
                ? 'Stop automatic upgrades at ' + sliders[1].input.value + '%.' : 'Automatic upgrades are off.');
        for (const { code, details, info } of policies) {
            const custom = !!details.querySelector('.studio-reset:not([hidden])');
            details.toggleAttribute('data-studio-hidden', !languages.includes(code) && !details.querySelector(':invalid, [data-unsaved]'));
            info.textContent = (custom ? 'Custom' : 'Global') + ' · ' + (byId(code + '-min').value || minimum) + '% min';
        }
        fallback.hidden = policies.some(({ details }) => !details.hasAttribute('data-studio-hidden'));
        fallback.textContent = languages.length ? 'Global settings apply to these languages.' : 'Choose preferred languages in Library.';
        const counts = key => byId('coverage-' + key).checked;
        examples.replaceChildren();
        for (const [text, covered] of [
            ['Embedded PGS', counts('pgs')],
            ['Forced-only SRT', counts('external_text') && counts('forced')],
            ['Hearing-impaired SRT', counts('external_text') && counts('hearing_impaired')]
        ]) {
            const line = add(examples, 'div', '', text);
            add(line, 'span', covered ? 'text-success' : 'text-secondary', covered ? '✓ Covered' : 'Keep looking');
        }
        if (!counts('external_text')) add(examples, 'p', 'studio-warning', 'Automatic downloads and subfolder copies are paused.');
        search.render();
    }

    return { tabs, update, showChanges, setSetupMode, providerRow, groupProviders, clearSearch: search.clear };
}
