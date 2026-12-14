// ==========================================================================
// SEARCH, BOOKMARKS & SIDEBAR PANEL SWITCHING
// ==========================================================================

import { apiDeleteBookmark, apiGetBookmarks, apiSaveBookmark, apiSearch } from './api.js';
import { closeDialog, openDialog, setRovingTabStops } from './dialogs.js';
import { appState, dom, escapeHtml } from './state.js';
import { registerOnInit, update } from './viewer.js';

export function showTab(tab) {
    document.getElementById('tab-search').classList.toggle('active', tab === 'search');
    document.getElementById('tab-bookmarks').classList.toggle('active', tab === 'bookmarks');
    document
        .getElementById('tab-search')
        .setAttribute('aria-selected', tab === 'search' ? 'true' : 'false');
    document
        .getElementById('tab-bookmarks')
        .setAttribute('aria-selected', tab === 'bookmarks' ? 'true' : 'false');
    document.getElementById('panel-search').style.display = tab === 'search' ? 'block' : 'none';
    document.getElementById('panel-bookmarks').style.display =
        tab === 'bookmarks' ? 'block' : 'none';
}

export function toggleSidebar() {
    document.getElementById('sidebar').classList.toggle('collapsed');
}

export async function executeSearch() {
    const q = document.getElementById('search-in').value;
    const scope = document.querySelector('input[name="scope"]:checked').value;
    const incJp = document.getElementById('search-inc-jp').checked;
    const incEn = document.getElementById('search-inc-en').checked;
    const incSum = document.getElementById('search-inc-sum').checked;

    const magFilter = document.getElementById('search-mag').value;
    const dateStart = document.getElementById('search-date-start').value;
    const dateEnd = document.getElementById('search-date-end').value;
    const tagFilter = document.getElementById('search-tags').value;

    const data = await apiSearch({
        q,
        scope,
        incJp,
        incEn,
        incSum,
        currentMag: dom.magSelect.value,
        magFilter,
        dateStart,
        dateEnd,
        tagFilter,
    });
    const container = document.getElementById('search-results');
    container.innerHTML = '';

    if (!data || !Array.isArray(data.results)) {
        const msg = (data && (data.detail || data.error)) || 'Search temporarily unavailable.';
        document.getElementById('search-status').textContent = msg;
        const errDiv = document.createElement('div');
        errDiv.style.cssText = 'padding:14px; color:#f87171;';
        errDiv.textContent = msg;
        container.appendChild(errDiv);
        return;
    }

    if (data.indexing) {
        const prog = data.index_progress || {};
        const notice = document.createElement('div');
        notice.style.cssText =
            'font-size:11px; color:#fde68a; background:rgba(245, 158, 11, 0.14); border:1px solid rgba(245, 158, 11, 0.4); border-radius:4px; padding:6px 8px; margin-bottom:10px;';
        notice.textContent = `⏳ Updating search index (${prog.done || 0} / ${prog.total || 0} magazines)... results may be incomplete until finished.`;
        container.appendChild(notice);
    }

    document.getElementById('search-status').textContent =
        data.results.length === 0
            ? 'No matches.'
            : `${data.results.length}${data.results.length >= 200 ? '+' : ''} results found`;

    if (data.results.length === 0) {
        const empty = document.createElement('div');
        empty.style.cssText = 'padding:20px; color:#888;';
        empty.textContent = 'No matches.';
        container.appendChild(empty);
    } else {
        const countLabel = document.createElement('div');
        countLabel.style.fontSize = '11px';
        countLabel.style.color = 'var(--accent)';
        countLabel.style.marginBottom = '10px';
        countLabel.style.fontWeight = 'bold';
        countLabel.innerText = `${data.results.length}${data.results.length >= 200 ? '+' : ''} results found`;
        container.appendChild(countLabel);
    }

    data.results.forEach(r => {
        const div = document.createElement('div');
        div.className = 'result-item';
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'result-item-main';
        let snip;
        if (r.snippet && r.snippet.includes('<mark>')) {
            snip = escapeHtml(r.snippet)
                .split(escapeHtml('<mark>'))
                .join('<mark>')
                .split(escapeHtml('</mark>'))
                .join('</mark>');
        } else {
            snip = escapeHtml(r.snippet);
            data.terms_to_highlight.forEach(t => {
                const escapedTerm = escapeHtml(t).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                const reHighlight = new RegExp(`(${escapedTerm})`, 'gi');
                snip = snip.replace(reHighlight, '<mark>$1</mark>');
            });
        }
        const meta = appState.metadataCache[r.mag] || {};
        let resultTitle = meta.name ? meta.name : r.mag.split('/').pop().replace('.pdf', '');
        if (meta.issue_name) resultTitle += ` - ${meta.date} - ${meta.issue_name}`;

        btn.innerHTML = `<span style="color:var(--accent); font-weight:bold; font-size:11px;">${escapeHtml(resultTitle)} — P${escapeHtml(r.page)}</span><br><small>...${snip}...</small>`;
        btn.onclick = () => {
            dom.magSelect.value = r.mag;
            update(r.page, data.terms_to_highlight);
        };
        div.appendChild(btn);
        container.appendChild(div);
    });
    setRovingTabStops(document.getElementById('search-results'), '.result-item-main');
}

export function formatSearchDate(input, type) {
    let val = input.value.trim().split('/').join('-').split('\\').join('-');
    if (!val) return;

    if (/^\d{8}$/.test(val)) {
        val = `${val.substring(0, 4)}-${val.substring(4, 6)}-${val.substring(6, 8)}`;
    } else if (/^\d{6}$/.test(val)) {
        val = `${val.substring(0, 4)}-${val.substring(4, 6)}`;
    } else if (/^\d{1,2}-\d{1,2}-\d{4}$/.test(val)) {
        const parts = val.split('-');
        val = `${parts[2]}-${parts[0].padStart(2, '0')}-${parts[1].padStart(2, '0')}`;
    } else if (/^\d{1,2}-\d{1,2}-\d{2}$/.test(val)) {
        const parts = val.split('-');
        const yy = parseInt(parts[2], 10);
        const yyyy = yy < 50 ? 2000 + yy : 1900 + yy;
        val = `${yyyy}-${parts[0].padStart(2, '0')}-${parts[1].padStart(2, '0')}`;
    } else if (/^\d{1,2}-\d{4}$/.test(val)) {
        const parts = val.split('-');
        val = `${parts[1]}-${parts[0].padStart(2, '0')}`;
    } else if (/^\d{4}-\d{1,2}-\d{1,2}$/.test(val) || /^\d{4}-\d{1,2}$/.test(val)) {
        const parts = val.split('-');
        val =
            `${parts[0]}` +
            (parts[1] ? `-${parts[1].padStart(2, '0')}` : '') +
            (parts[2] ? `-${parts[2].padStart(2, '0')}` : '');
    }

    if (/^\d{4}$/.test(val)) {
        val = type === 'start' ? `${val}-01-01` : `${val}-12-31`;
    } else if (/^\d{4}-\d{2}$/.test(val)) {
        if (type === 'start') {
            val = `${val}-01`;
        } else {
            const lastDay = new Date(
                parseInt(val.split('-')[0], 10),
                parseInt(val.split('-')[1], 10),
                0
            ).getDate();
            val = `${val}-${lastDay}`;
        }
    }
    input.value = val;
}

export async function fetchBookmarks() {
    appState.bookmarksData = await apiGetBookmarks();
    renderBookmarks();
}

export function renderBookmarks() {
    const list = document.getElementById('bookmark-list');
    const filter = document.getElementById('bk-filter').value.toLowerCase();
    list.innerHTML = '';
    Object.entries(appState.bookmarksData).forEach(([key, b]) => {
        const prettyName = b.mag.split('/').pop().replace('.pdf', '');
        const tags = b.tags || '';
        if (
            filter &&
            !tags.toLowerCase().includes(filter) &&
            !prettyName.toLowerCase().includes(filter)
        ) {
            return;
        }
        const div = document.createElement('div');
        div.className = 'result-item';
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'result-item-main';
        btn.innerHTML = `<b>${escapeHtml(prettyName)} - P${escapeHtml(b.page)}</b><br><small style="color:var(--accent)">${escapeHtml(tags)}</small>`;
        btn.onclick = () => {
            dom.magSelect.value = b.mag;
            update(b.page);
        };
        div.appendChild(btn);
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'del-bk';
        delBtn.setAttribute('aria-label', 'Delete bookmark');
        delBtn.textContent = '🗑️';
        delBtn.addEventListener('click', e => deleteBookmark(key, e));
        div.appendChild(delBtn);
        list.appendChild(div);
    });
}

export async function deleteBookmark(key, e) {
    e.stopPropagation();
    await apiDeleteBookmark(key);
    fetchBookmarks();
}

export function getCurrentBookmarkKey() {
    if (!dom.magSelect.value || !dom.pageInput.value) return '';
    return `${dom.magSelect.value}_${dom.pageInput.value}`;
}

export function openBookmarkModal() {
    if (!dom.magSelect.value) return;
    const currentKey = getCurrentBookmarkKey();
    const existing = appState.bookmarksData[currentKey];
    const prettyName =
        appState.pathToLabel[dom.magSelect.value] || dom.magSelect.value.split('/').pop();

    document.getElementById('bookmark-modal-target').innerText =
        `${prettyName} • Page ${dom.pageInput.value}`;
    document.getElementById('bookmark-tags-input').value = existing?.tags || '';
    openDialog('bookmark-modal-overlay', {
        initialFocus: 'bookmark-tags-input',
        onRequestClose: () => closeBookmarkModal(),
    });
}

export function closeBookmarkModal(e) {
    if (
        e &&
        e.target.id !== 'bookmark-modal-overlay' &&
        !e.target.classList.contains('close-modal')
    ) {
        return;
    }
    closeDialog('bookmark-modal-overlay');
}

export function handleBookmarkModalKeydown(event) {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    applyBookmarkModal();
}

export async function applyBookmarkModal() {
    if (!dom.magSelect.value) return;
    const tags = document.getElementById('bookmark-tags-input').value;
    await apiSaveBookmark({
        mag: dom.magSelect.value,
        page: dom.pageInput.value,
        tags,
    });
    closeBookmarkModal();
    fetchBookmarks();
}

export function toggleBookmark() {
    openBookmarkModal();
}

export function initSearchListeners() {
    registerOnInit(fetchBookmarks);
    appState.closeBookmarkModalHook = () => closeBookmarkModal();

    ['search-in', 'search-mag', 'search-tags', 'search-date-start', 'search-date-end'].forEach(
        id => {
            const el = document.getElementById(id);
            if (el) {
                el.addEventListener('keypress', e => {
                    if (e.key === 'Enter') {
                        if (id.startsWith('search-date')) {
                            formatSearchDate(e.target, id.includes('start') ? 'start' : 'end');
                        }
                        executeSearch();
                    }
                });
            }
        }
    );
}
