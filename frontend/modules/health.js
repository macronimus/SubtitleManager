/* Dashboard health review. Selection is keyed by the exact finding and content. */
window.subtitleHealth = (() => {
    const labels = { all: 'All', healthy: 'Healthy', review: 'Needs review', confirmed: 'Confirmed',
        pending: 'Pending', accepted: 'Accepted', recovered: 'Recently recovered' };
    const el = key => document.getElementById('health-' + key);
    const selected = new Set();
    const url = '/api/subtitles/health';
    let page = 1, rows = [], sequence = 0, timer;
    function control(text, click) {
        const node = document.createElement('button');
        node.type = 'button';
        node.className = 'btn btn-secondary btn-sm';
        node.textContent = text;
        node.addEventListener('click', async () => {
            node.disabled = true;
            try { await click(); }
            catch (e) { showStatus(e.message, 'error'); }
            finally { node.disabled = false; }
        });
        return node;
    }
    const post = (action, tickets) => requestJson(url + '/' + action, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({tickets})
    });
    function updateSelection() {
        const count = selected.size;
        el('preview').disabled = el('clear').disabled = !count;
        el('selection-count').textContent = count + ' selected';
        const boxes = Array.from(el('rows').querySelectorAll('input'));
        for (const box of boxes) box.checked = selected.has(box.value);
        el('select').disabled = !boxes.length;
        el('select').title = boxes.length ? '' : 'No confirmed problems on this page';
        el('select').textContent = boxes.length && boxes.every(box => box.checked)
            ? 'Deselect page' : 'Select confirmed on page';
        el('output').replaceChildren();
    }
    function choose(ticket, add) {
        if (!add) selected.delete(ticket);
        else if (selected.size < 100) selected.add(ticket);
        else showStatus('Select up to 100 subtitles at a time.', 'info');
    }
    async function preview() {
        const tickets = [...selected];
        const data = await post('preview', tickets);
        if (tickets.length !== selected.size || tickets.some(t => !selected.has(t))) return;
        const output = el('output');
        output.textContent = 'Proposed actions · originals remain in place';
        for (const row of data.items) {
            const line = document.createElement('p');
            const action = row.reason === 'duplicate_bom' && row.action === 'repair'
                ? 'Remove extra UTF-8 BOMs' : row.action;
            line.textContent = action + ' · ' + row.language + ' · ' + row.path;
            output.append(line);
        }
        if (tickets.length > 10) {
            output.append('Choose up to 10 confirmed files per repair.');
            return;
        }
        output.append(control('Repair selected', async () => {
            if (!await confirmAction('Repair selected subtitles?', {
                body: 'Allow replacement or local repair of the ' + tickets.length +
                    ' listed files, including manually managed files? Searches may use provider quota. Each original is backed up first.',
                confirmLabel: 'Repair selected'
            })) return;
            if (tickets.length !== selected.size || tickets.some(t => !selected.has(t))) return;
            const stop = control('Stop repairs', () => post('stop', []));
            output.replaceChildren('Checking files and backing up originals… ', stop);
            try {
                const result = await post('repair', tickets);
                selected.clear();
                await loadMedia();
                await refresh();
                output.textContent = result.cancelled ? 'Stopped between files.' : 'Repair results';
                for (const item of result.results) {
                    const line = document.createElement('p');
                    line.textContent = item.message + ' · ' + item.path;
                    output.append(line);
                }
            } catch (e) {
                output.textContent = e.message;
            }
        }));
    }
    async function history(row) {
        await loadSubtitleBackups();
        if (!subtitleBackupList) throw new Error('Backup history unavailable.');
        const output = el('output');
        output.textContent = 'Backups for ' + row.path;
        const matches = subtitleBackupList.backups.filter(b => b.original_path === row.path);
        if (!matches.length) output.append(' · No retained backups');
        for (const backup of matches) {
            const line = document.createElement('p');
            line.append(formatDate(backup.created_at) + ' · ' + backup.operation + ' ',
                control('Restore', () => restoreSubtitleBackup(backup.id)));
            output.append(line);
        }
        output.scrollIntoView({block: 'nearest'});
    }
    async function openPlayer(row) {
        await openMediaDetailsModal(row.video);
        if (mediaDetailsModalState?.path !== row.video) return;
        const select = document.getElementById('media-verification-subtitle-select');
        if (!select) return;
        select.value = row.path;
        if (!select.value) throw new Error('Track unavailable for playback.');
        onMediaVerificationSubtitleChange(row.path);
        toggleMediaVerificationPlayer();
        select.scrollIntoView({block:'center'});
    }
    function drawRow(row) {
        const tr = document.createElement('tr');
        function cell(label, text = '') {
            const td = tr.insertCell();
            td.dataset.label = label;
            td.textContent = text;
            return td;
        }
        const check = cell('Select');
        check.className = 'worklist-select-column';
        if (row.status === 'confirmed') {
            const box = document.createElement('input');
            box.type = 'checkbox';
            box.value = row.ticket;
            box.setAttribute('aria-label', 'Select ' + row.path);
            box.addEventListener('change', () => { choose(row.ticket, box.checked); updateSelection(); });
            check.append(box);
        }
        const media = cell('Media', row.title);
        const path = document.createElement('small');
        path.textContent = row.path;
        media.append(path);
        cell('Lang', row.language.toUpperCase() || '—');
        cell('Finding', row.reason === 'duplicate_bom' ? 'Duplicate UTF-8 BOM' : row.reason.replaceAll('_', ' '));
        cell('Evidence', Object.entries(row.evidence).map(([k,v]) => k + ' ' + v).join(' · ') || '—');
        const state = cell('Status', labels[row.status]);
        if (row.outcome || !['none', 'review'].includes(row.action)) {
            state.append(document.createElement('br'), row.outcome?.message || row.action);
        }
        if (['review','accepted'].includes(row.status) && row.digest) {
            state.append(' ', control(row.status === 'review' ? 'Mark acceptable' : 'Reopen', async () => {
                await post(row.status === 'accepted' ? 'accept?reopen=true' : 'accept', [row.ticket]);
                await refresh();
            }));
        }
        const actions = document.createElement('div');
        actions.className = 'health-actions';
        for (const [label, title, action] of [
            ['Details', 'Media details', () => openMediaDetailsModal(row.video)],
            ['Player', 'Open player', () => openPlayer(row)],
            ['History', 'Backup history', () => history(row)]
        ]) {
            const button = control(label, action);
            button.title = title;
            button.setAttribute('aria-label', title + ' for ' + row.title);
            actions.append(button);
        }
        cell('Actions').append(actions);
        return tr;
    }
    async function refresh() {
        if (!el('list')) return;
        const seq = ++sequence;
        const query = el('query').value;
        const status = el('status').value;
        const size = Number(el('page-size').value);
        try {
            const data = await requestJson(url + '?' + new URLSearchParams({status, page, query, size}), {cache:'no-store'});
            if (seq !== sequence) return;
            page = data.page;
            rows = data.items;
            const total = Object.values(data.counts).reduce((a,b) => a+b, 0);
            for (const option of el('status').options) {
                const count = option.value === 'all' ? total : data.counts[option.value];
                option.textContent = labels[option.value] + ' (' + count + ')';
                el('count-' + option.value).textContent = option.value === 'all'
                    ? count + (count === 1 ? ' subtitle' : ' subtitles')
                    : labels[option.value] + ' ' + count;
            }
            el('range').textContent = data.total
                ? 'Showing ' + ((page-1)*size+1) + '-' + Math.min(page*size,data.total) + ' of ' + data.total
                : total || query ? 'No matching findings' : 'Run a scan or deep health check to see results.';
            el('prev').disabled = page <= 1;
            el('next').disabled = page*size >= data.total;
            el('rows').replaceChildren(...rows.map(drawRow));
            updateSelection();
        } catch (e) {
            if (seq === sequence) el('range').textContent = e.message;
        }
    }
    function showPage(number) {
        clearTimeout(timer);
        page = number;
        resetPageScroll(el('list').querySelector('.worklist-table-wrap'));
        return refresh();
    }
    function setExpanded(expanded) {
        el('section').classList.toggle('collapsed', !expanded);
        el('toggle').setAttribute('aria-expanded', String(expanded));
        if (expanded) scrollToDashboardSection(el('section'));
    }
    function init() {
        el('toggle').addEventListener('click', () => setExpanded(el('section').classList.contains('collapsed')));
        for (const [key, label] of Object.entries(labels)) el('status').add(new Option(label, key));
        el('status').addEventListener('change', () => showPage(1));
        el('page-size').addEventListener('change', () => showPage(1));
        el('select').addEventListener('click', () => {
            const confirmed = rows.filter(row => row.status === 'confirmed');
            const add = confirmed.some(row => !selected.has(row.ticket));
            for (const row of confirmed) choose(row.ticket, add);
            updateSelection();
        });
        el('clear').addEventListener('click', () => { selected.clear(); updateSelection(); });
        el('preview').addEventListener('click', () => preview().catch(e => { el('output').textContent = e.message; }));
        el('prev').addEventListener('click', () => showPage(page - 1));
        el('next').addEventListener('click', () => showPage(page + 1));
        el('refresh').addEventListener('click', refresh);
        el('query-clear').addEventListener('click', () => {
            el('query').value = '';
            el('query-clear').disabled = true;
            showPage(1);
        });
        el('query').addEventListener('input', () => {
            el('query-clear').disabled = !el('query').value;
            clearTimeout(timer);
            timer = setTimeout(() => showPage(1), 250);
        });
        refresh();
    }
    return {init, refresh};
})();
