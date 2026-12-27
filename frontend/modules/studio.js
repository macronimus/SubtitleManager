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
    shield: 'M12 2l9 4v6q0 6-9 10-9-4-9-10V6zM8 12l3 3 5-6',
    server: 'M3 3h18v7H3zM3 14h18v7H3zM6 6.5h1M6 17.5h1',
    file: 'M14 2H6a2 2 0 0 0-2 2v16q0 2 2 2h12q2 0 2-2V8zM14 2v6h6M8 13h8M8 17h5',
    clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    pulse: 'M2 12h5l3-9 4 18 3-9 5 0',
    reset: 'M3 10a9 9 0 1 1 1 7M3 4v6h6',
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

function addSearch(nav, reveal) {
    const tools = document.createElement('div');
    tools.className = 'studio-tools';
    nav.before(tools);
    tools.append(nav);
    const label = add(tools, 'label', 'studio-search');
    icon(label, 'search');
    const input = add(label, 'input', '');
    input.type = 'search';
    input.id = 'studio-search';
    input.placeholder = 'Search settings';
    input.setAttribute('aria-label', input.placeholder);
    const results = document.createElement('div');
    results.className = 'studio-results card';
    results.hidden = true;
    tools.after(results);
    const clear = () => {
        input.value = '';
        results.hidden = true;
        results.replaceChildren();
    };
    input.oninput = () => {
        const query = input.value.trim().toLowerCase();
        if (!query) return clear();
        results.hidden = false;
        results.replaceChildren();
        for (const [key, name] of Object.entries(tabs)) {
            const fields = panel(key).querySelectorAll('input[id],select[id],textarea[id],#load-subtitle-backups,#preview-next-run');
            for (const field of fields) {
                if (field.closest('[data-studio-hidden], #path-list, #excluded-path-list, #copy-path-mapping-list') ||
                    field.dataset.providerCredential || field.disabled || field.type === 'password') continue;
                const text = (field.labels?.[0]?.textContent || field.placeholder || field.textContent).trim();
                const heading = field.closest('details')?.querySelector('summary') ||
                    field.closest('.studio-box')?.querySelector('h3');
                const context = heading ? [...heading.childNodes].filter(node => node.nodeType === Node.TEXT_NODE)
                    .map(node => node.textContent).join('').trim() : '';
                const words = [name, context, text, field.id.replaceAll('-', ' ')].join(' ').toLowerCase();
                if (!text || !words.includes(query)) continue;
                const result = add(results, 'button', 'studio-hit', text);
                add(result, 'small', '', name + (context ? ' › ' + context : ''));
                result.onclick = () => reveal(field);
            }
        }
        if (!results.childElementCount) add(results, 'p', 'text-secondary', 'No matching settings.');
    };
    input.onkeydown = event => {
        if (event.key === 'Escape') clear();
        if (event.key === 'Enter') results.querySelector('button')?.click();
    };
    return clear;
}

export function mountStudioSettings({ nav, reveal, select, scan }) {
    function columns(key) {
        const layout = add(panel(key), 'div', 'studio-layout');
        return [add(layout, 'div', 'studio-column'), add(layout, 'div', 'studio-column')];
    }
    function card(column, symbol, title, ...nodes) {
        const box = add(column, 'section', 'studio-box card');
        const heading = add(box, 'h3', '', title);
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
    const ignored = add(folders.querySelector('h3'), 'button', 'studio-link', 'Ignored media →');
    ignored.dataset.action = 'review-ignored';
    ignored.dataset.mode = 'edit';
    const addRow = byId('new-path').parentElement;
    const browse = disclosure(folders, 'Add a folder', byId('path-mode-help'), addRow);
    const excluded = disclosure(folders, 'Excluded folders', document.querySelector('.settings-excluded-paths-block'));
    const excludedCount = add(excluded.querySelector('summary'), 'small', '');
    const run = add(folders, 'button', 'btn btn-secondary', 'Scan');
    run.onclick = scan;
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

    const clearSearch = addSearch(nav, reveal);
    const resets = [];
    // Only static settings have markup defaults. Exclude credentials, transient
    // editors and provider filters, which have separate reset semantics.
    const fields = document.querySelectorAll('.studio-layout :is(input[id],select[id],textarea[id])');
    for (const field of fields) {
        if (field.closest('#provider-catalog-list, .statistics-filters')) continue;
        if (field.closest('#folder-editor, .settings-excluded-paths-block, .settings-copy-mappings-block') ||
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
            details.toggleAttribute('data-studio-hidden', !languages.includes(code) && !details.querySelector(':invalid'));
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
    }

    return { tabs, update, setSetupMode, providerRow, groupProviders, clearSearch };
}
