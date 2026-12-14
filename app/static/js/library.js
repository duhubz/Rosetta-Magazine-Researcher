// ==========================================================================
// COMMUNITY LIBRARY, MODALS & DOWNLOAD POLLER
// ==========================================================================

import {
    apiCancelDownloads,
    apiGetCatalog,
    apiGetDownloads,
    apiStartBulkDownload,
    apiStartDownload,
    apiUninstall,
} from './api.js';
import { closeDialog, openConfirmModal, openDialog, setRovingTabStops } from './dialogs.js';
import {
    appState,
    compareVersions,
    dom,
    escapeHtml,
    getFlagEmoji,
    isCatalogItemAdult,
    normalizeCatDate,
    safeUrl,
} from './state.js';
import { init, registerOnInit, renderImgFallback, update } from './viewer.js';

export async function fetchCatalog() {
    appState.catalogData = await apiGetCatalog();
    populateLibraryFilters();
    renderLibrary();
    const fallback = document.getElementById('img-fallback');
    if (fallback && fallback.style.display === 'block') {
        renderImgFallback();
    }
}

export function toggleLibrary(forceOpen = false) {
    const overlay = document.getElementById('library-overlay');
    const isOpen = overlay.style.display === 'flex';
    if (forceOpen || !isOpen) {
        openDialog('library-overlay', { onRequestClose: () => toggleLibrary() });
    } else {
        closeDialog('library-overlay');
    }
}

export function populateLibraryFilters() {
    const sets = {
        'lib-mag-datalist': new Set(),
        'lib-pub-datalist': new Set(),
        'lib-orig-datalist': new Set(),
        'lib-trans-datalist': new Set(),
        'lib-media-datalist': new Set(),
        'lib-tags-datalist': new Set(),
    };

    appState.catalogData.forEach(item => {
        if (item.magazine_name) sets['lib-mag-datalist'].add(item.magazine_name);
        if (item.publisher) sets['lib-pub-datalist'].add(item.publisher);
        if (item.original_language) sets['lib-orig-datalist'].add(item.original_language);
        if (item.translated_language) sets['lib-trans-datalist'].add(item.translated_language);
        if (item.media_type) sets['lib-media-datalist'].add(item.media_type);
        if (item.tags) {
            const tList = Array.isArray(item.tags) ? item.tags : item.tags.split(',');
            tList.forEach(t => sets['lib-tags-datalist'].add(t.trim()));
        }
    });

    Object.entries(sets).forEach(([id, uniqueSet]) => {
        const dl = document.getElementById(id);
        dl.innerHTML = '';
        Array.from(uniqueSet)
            .sort()
            .forEach(val => {
                if (!val) return;
                const opt = document.createElement('option');
                opt.value = val;
                dl.appendChild(opt);
            });
    });
}

export function syncLibraryMagazineFilterUi() {
    const input = document.getElementById('lib-filter-mag');
    const clearBtn = document.getElementById('lib-filter-mag-clear');
    if (clearBtn) clearBtn.style.display = input.value ? 'block' : 'none';
}

export function clearLibraryMagazineFilter() {
    const input = document.getElementById('lib-filter-mag');
    input.value = '';
    syncLibraryMagazineFilterUi();
    filterLibrary();
    input.focus();
}

export function filterLibrary() {
    renderLibrary();
}

export function clearAllLibraryFilters() {
    [
        'lib-filter-mag',
        'lib-filter-pub',
        'lib-filter-media',
        'lib-filter-tags',
        'lib-filter-orig',
        'lib-filter-trans',
        'lib-date-start',
        'lib-date-end',
    ].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.value = '';
    });
    const inst = document.getElementById('lib-filter-installed');
    if (inst) inst.checked = false;
    syncLibraryMagazineFilterUi();
    filterLibrary();
}

export function renderLibrary() {
    const grid = document.getElementById('lib-grid');
    const magListContainer = document.getElementById('lib-mag-list');
    grid.innerHTML = '';
    magListContainer.innerHTML = '';

    const filterMag = document.getElementById('lib-filter-mag').value.trim().toLowerCase();
    const filterPub = document.getElementById('lib-filter-pub').value.trim().toLowerCase();
    const filterOrig = document.getElementById('lib-filter-orig').value.trim().toLowerCase();
    const filterTrans = document.getElementById('lib-filter-trans').value.trim().toLowerCase();
    const filterMedia = document.getElementById('lib-filter-media').value.trim().toLowerCase();
    const filterTags = document.getElementById('lib-filter-tags').value.trim().toLowerCase();
    syncLibraryMagazineFilterUi();

    const dateStart = document.getElementById('lib-date-start').value.trim();
    const dateEnd = document.getElementById('lib-date-end').value.trim();
    const adultOnly = document.getElementById('lib-filter-adult').checked;
    const hideInstalled = document.getElementById('lib-filter-installed').checked;

    const hasOtherFilters = Boolean(
        filterPub ||
            filterOrig ||
            filterTrans ||
            filterMedia ||
            filterTags ||
            dateStart ||
            dateEnd ||
            hideInstalled
    );
    const hasAnyFilter = Boolean(filterMag || hasOtherFilters);

    const clearFiltersBtn = document.getElementById('lib-clear-filters-btn');
    if (clearFiltersBtn) clearFiltersBtn.style.display = hasAnyFilter ? 'inline-block' : 'none';

    function itemMatchesFilters(item) {
        if (isCatalogItemAdult(item) && !adultOnly) return false;

        const prettyName = item.magazine_name || 'Unknown Magazine';
        const pub = item.publisher || '';
        const orig = item.original_language || '';
        const trans = item.translated_language || '';
        const media = item.media_type || '';
        const itemTags = item.tags
            ? Array.isArray(item.tags)
                ? item.tags.join(', ')
                : item.tags
            : '';

        if (filterMag && !prettyName.toLowerCase().includes(filterMag)) return false;
        if (filterPub && !pub.toLowerCase().includes(filterPub)) return false;
        if (filterOrig && !orig.toLowerCase().includes(filterOrig)) return false;
        if (filterTrans && !trans.toLowerCase().includes(filterTrans)) return false;
        if (filterMedia && !media.toLowerCase().includes(filterMedia)) return false;
        if (filterTags && !itemTags.toLowerCase().includes(filterTags)) return false;

        if (dateStart || dateEnd) {
            const normCatDate = normalizeCatDate(item.date);
            if (!normCatDate) return false;
            if (dateStart && normCatDate < dateStart) return false;
            if (dateEnd && normCatDate > dateEnd) return false;
        }
        return true;
    }

    appState.itemsWithUpdates = [];
    appState.eligibleBulkTextIds = [];
    const localStateById = new Map();

    appState.catalogData.forEach(item => {
        const localRelPath = appState.localFiles.find(
            f => f.split('/').pop() === item.pdf_filename
        );
        const isDownloaded = !!localRelPath;
        const localMeta = localRelPath ? appState.metadataCache[localRelPath] || {} : {};
        const isTextOnly = isDownloaded && localMeta.text_only === 'true';

        let updateAvailable = false;
        if (isDownloaded && compareVersions(item.version, localMeta.version) > 0) {
            updateAvailable = true;
            appState.itemsWithUpdates.push(item.id);
        }
        localStateById.set(item.id, { isDownloaded, isTextOnly, updateAvailable });

        const hasZipSources = Array.isArray(item.zip_sources) && item.zip_sources.length > 0;
        if (!isDownloaded && hasZipSources) {
            const passesAdult = !isCatalogItemAdult(item) || adultOnly;
            const passesScope = hasAnyFilter ? itemMatchesFilters(item) : passesAdult;
            if (passesScope) {
                appState.eligibleBulkTextIds.push(item.id);
            }
        }
    });

    const updateAllBtn = document.getElementById('lib-update-all-btn');
    if (updateAllBtn) {
        updateAllBtn.style.display =
            appState.itemsWithUpdates.length > 0 && appState.activeBulkIds.size === 0
                ? 'block'
                : 'none';
        updateAllBtn.disabled = false;
    }
    const bulkBtn = document.getElementById('lib-bulk-text-btn');
    if (bulkBtn) {
        if (appState.eligibleBulkTextIds.length > 0 && appState.activeBulkIds.size === 0) {
            bulkBtn.textContent = hasAnyFilter
                ? `📄 Download Filtered Text (${appState.eligibleBulkTextIds.length})`
                : `📄 Download All Text (${appState.eligibleBulkTextIds.length})`;
            bulkBtn.style.display = 'inline-block';
            bulkBtn.disabled = false;
        } else {
            bulkBtn.style.display = 'none';
        }
    }

    if (!filterMag && !hasOtherFilters) {
        grid.style.display = 'none';
        magListContainer.style.display = 'flex';

        const uniqueMags = new Set();
        appState.catalogData.forEach(item => {
            if (isCatalogItemAdult(item) && !adultOnly) return;
            if (item.magazine_name) uniqueMags.add(item.magazine_name);
        });

        Array.from(uniqueMags)
            .sort()
            .forEach(magName => {
                const pill = document.createElement('button');
                pill.type = 'button';
                pill.className = 'mag-list-item';
                pill.innerText = magName;
                pill.onclick = () => {
                    document.getElementById('lib-filter-mag').value = magName;
                    syncLibraryMagazineFilterUi();
                    filterLibrary();
                };
                magListContainer.appendChild(pill);
            });
        setRovingTabStops(magListContainer, '.mag-list-item');
        return;
    }

    grid.style.display = 'grid';
    magListContainer.style.display = 'none';
    let matchedCount = 0;

    appState.catalogData.forEach(item => {
        const { isDownloaded, isTextOnly, updateAvailable } = localStateById.get(item.id) || {
            isDownloaded: false,
            isTextOnly: false,
            updateAvailable: false,
        };
        if (hideInstalled && isDownloaded) return;
        if (!itemMatchesFilters(item)) return;

        matchedCount++;
        const prettyName = item.magazine_name || 'Unknown Magazine';

        let issueLabel = '';
        if (item.date) issueLabel += `${item.date} `;
        if (item.issue_name) issueLabel += `- ${item.issue_name}`;

        let badgeHtml = '';
        if (updateAvailable) {
            badgeHtml = `<div class="badge" style="background:#ff9800; color:#000;">🔄 Update Available</div>`;
        } else if (isDownloaded) {
            badgeHtml = `<div class="badge badge-installed">${isTextOnly ? '📄 Text Only' : '✅ Installed'}</div>`;
        } else {
            badgeHtml = '<div class="badge badge-cloud">☁️ Cloud</div>';
        }

        const origFlag = getFlagEmoji(item.original_language);
        const transFlag = getFlagEmoji(item.translated_language);
        let langDisplay = '';
        if (origFlag && transFlag) {
            langDisplay = `<span class="flag-box">${escapeHtml(origFlag)} ➔ ${escapeHtml(transFlag)}</span>`;
        } else if (origFlag) {
            langDisplay = `<span class="flag-box">${escapeHtml(origFlag)}</span>`;
        }

        const coverImg = item.cover_url
            ? `/api/cover/${encodeURIComponent(item.id)}?v=${encodeURIComponent(item.version || '1.0')}`
            : 'data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300"><rect width="200" height="300" fill="%23222"/><text x="50%" y="50%" fill="%23666" font-family="sans-serif" font-size="14" text-anchor="middle">No Cover Art</text></svg>';

        const card = document.createElement('div');
        card.className = 'lib-card';
        card.setAttribute('role', 'button');
        card.onclick = () => openModal(item.id, isDownloaded, isTextOnly);
        card.innerHTML = `
            ${badgeHtml}
            <img class="lib-cover" src="${escapeHtml(coverImg)}" alt="" loading="lazy">
            <div class="lib-info">
                <div class="lib-title"><span style="overflow:hidden; text-overflow:ellipsis;">${escapeHtml(prettyName)}</span> ${langDisplay}</div>
                <div class="lib-desc">${escapeHtml(issueLabel) || 'Unknown Issue'}</div>
            </div>
        `;
        grid.appendChild(card);
    });

    if (matchedCount === 0) {
        const empty = document.createElement('div');
        empty.style.cssText =
            'grid-column: 1 / -1; text-align: center; padding: 60px 20px; color: #9aa0a6;';
        const emptyMsg = document.createElement('div');
        emptyMsg.style.cssText = 'font-size: 16px; margin-bottom: 14px;';
        emptyMsg.textContent = 'No issues match the current filters.';
        const clearBtn = document.createElement('button');
        clearBtn.type = 'button';
        clearBtn.className = 'ctrl-btn';
        clearBtn.style.cssText = 'background: var(--accent); color: #111;';
        clearBtn.textContent = '✕ Clear Filters';
        clearBtn.onclick = clearAllLibraryFilters;
        empty.appendChild(emptyMsg);
        empty.appendChild(clearBtn);
        grid.appendChild(empty);
    }

    setRovingTabStops(grid, '.lib-card');
}

export function openModal(id, isDownloaded, isTextOnly) {
    appState.currentModalItemId = id;
    const item = appState.catalogData.find(i => i.id === id);
    if (!item) return;

    document.getElementById('modal-cover').src = item.cover_url
        ? `/api/cover/${encodeURIComponent(item.id)}?v=${encodeURIComponent(item.version || '1.0')}`
        : 'data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300"><rect width="200" height="300" fill="%23222"/></svg>';
    const prettyName = item.magazine_name || 'Unknown Magazine';
    document.getElementById('modal-title').innerText = prettyName;

    let metaHtml = '';
    const origFlag = getFlagEmoji(item.original_language);
    const transFlag = getFlagEmoji(item.translated_language);

    if (item.issue_name) metaHtml += `<b>Issue:</b> ${escapeHtml(item.issue_name)}`;
    if (item.date) metaHtml += `<br><b>Date:</b> ${escapeHtml(item.date)} &nbsp;|&nbsp; `;
    if (item.version) metaHtml += `<b>Version:</b> ${escapeHtml(item.version)} &nbsp;|&nbsp; `;
    if (origFlag && transFlag) {
        metaHtml += `<b>Language:</b> ${escapeHtml(origFlag)} ➔ ${escapeHtml(transFlag)} &nbsp;|&nbsp; `;
    } else if (origFlag) {
        metaHtml += `<b>Language:</b> ${escapeHtml(origFlag)} &nbsp;|&nbsp; `;
    }

    const credits = [];
    if (item.scanner) {
        const scannerUrl = safeUrl(item.scanner_url);
        const s = scannerUrl
            ? `<a href="${escapeHtml(scannerUrl)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent); text-decoration:none;">${escapeHtml(item.scanner)}</a>`
            : escapeHtml(item.scanner);
        credits.push(`<b>Scanned by:</b> ${s}`);
    }
    if (item.editor) {
        const editorUrl = safeUrl(item.editor_url);
        const e = editorUrl
            ? `<a href="${escapeHtml(editorUrl)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent); text-decoration:none;">${escapeHtml(item.editor)}</a>`
            : escapeHtml(item.editor);
        credits.push(`<b>Edited by:</b> ${e}`);
    }
    if (credits.length > 0) metaHtml += `<br>` + credits.join(' &nbsp;|&nbsp; ');

    document.getElementById('modal-meta').innerHTML = metaHtml;

    let descHtml = escapeHtml(item.description || 'No description provided.');
    if (item.notes) {
        descHtml += `<br><br><span style="color:#fde68a; font-size:13px;"><b>Notes:</b> ${escapeHtml(item.notes)}</span>`;
    }

    if (item.adult_content === true) {
        descHtml =
            `<div style="color: #ff4d4d; font-weight: bold; margin-bottom: 12px; border: 1px solid #ff4d4d; padding: 6px 10px; border-radius: 4px; display: inline-block; background: rgba(255, 77, 77, 0.1);">⚠️ Adult Content 18+ ONLY!!</div><br>` +
            descHtml;
    }

    document.getElementById('modal-desc').innerHTML = descHtml;

    const actionArea = document.getElementById('modal-action-area');

    apiGetDownloads().then(states => {
        const state = states[id];
        if (state && !state.done && !state.error) {
            actionArea.innerHTML = `
                <div style="font-size:12px; color:var(--accent); margin-bottom:5px;" id="dl-stat-mod">Downloading...</div>
                <div class="progress-container" role="progressbar" aria-label="Download progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${state.progress}">
                    <div class="progress-bar" id="dl-bar-mod" style="width:${state.progress}%"></div>
                    <div class="progress-text" id="dl-txt-mod">${state.progress}%</div>
                </div>
            `;
        } else if (appState.itemsWithUpdates.includes(item.id)) {
            actionArea.innerHTML = `
                <div style="display:flex; gap:10px;">
                    <button class="btn-read" style="flex:1;" data-action="read" data-pdf="${escapeHtml(item.pdf_filename || '')}">📖 Read Old</button>
                    <button class="btn-dl" style="background:#ff9800; color:#000; flex:1;" data-action="download" data-id="${escapeHtml(item.id)}">🔄 Update Now</button>
                    <button class="btn-dl" style="background:#dc3545; flex:none; width:auto; padding:10px 15px;" data-action="uninstall" data-pdf="${escapeHtml(item.pdf_filename || '')}">🗑️ Uninstall</button>
                </div>
            `;
            bindActionButtons(actionArea);
        } else if (isDownloaded) {
            actionArea.innerHTML = isTextOnly
                ? `
                <div style="display:flex; gap:10px;">
                    <button class="btn-read" style="flex:1; margin-top:0;" data-action="read" data-pdf="${escapeHtml(item.pdf_filename || '')}">📖 Read Now</button>
                    <button class="btn-dl" style="flex:1; margin-top:0;" data-action="download" data-id="${escapeHtml(item.id)}">⬇️ Get Full Version</button>
                    <button class="btn-dl" style="background:#dc3545; flex:none; width:auto; padding:10px 15px; margin-top:0;" data-action="uninstall" data-pdf="${escapeHtml(item.pdf_filename || '')}">🗑️ Uninstall</button>
                </div>
            `
                : `
                <div style="display:flex; gap:10px;">
                    <button class="btn-read" style="flex:1;" data-action="read" data-pdf="${escapeHtml(item.pdf_filename || '')}">📖 Read Now</button>
                    <button class="btn-dl" style="background:#dc3545; flex:none; width:auto; padding:10px 15px;" data-action="uninstall" data-pdf="${escapeHtml(item.pdf_filename || '')}">🗑️ Uninstall</button>
                </div>
            `;
            bindActionButtons(actionArea);
        } else {
            actionArea.innerHTML = `<div style="display:flex; gap:10px;"><button class="btn-dl" style="flex:1; margin-top:0;" data-action="download" data-id="${escapeHtml(item.id)}">☁️ Download to Library</button><button class="btn-dl" style="flex:1; margin-top:0;" data-action="download-text" data-id="${escapeHtml(item.id)}">📄 Text Only</button></div>`;
            bindActionButtons(actionArea);
        }
        openDialog('modal-overlay', { onRequestClose: () => closeModal() });
    });
}

export function bindActionButtons(container) {
    container.querySelectorAll('[data-action]').forEach(btn => {
        btn.addEventListener('click', () => {
            const action = btn.dataset.action;
            if (action === 'read') readIssue(btn.dataset.pdf);
            else if (action === 'download') startDownload(btn.dataset.id, btn.parentElement);
            else if (action === 'download-text') {
                startDownload(btn.dataset.id, btn.parentElement, 'text');
            } else if (action === 'uninstall') uninstallIssue(btn.dataset.pdf);
        });
    });
}

export function closeModal(e) {
    if (e && e.target.id !== 'modal-overlay' && !e.target.classList.contains('close-modal')) {
        return;
    }
    closeDialog('modal-overlay');
}

export async function uninstallIssue(pdfFilename) {
    openConfirmModal({
        title: 'Uninstall Issue',
        message: 'Are you sure you want to permanently delete this issue from your computer?',
        confirmLabel: 'Uninstall',
        tone: 'danger',
        onConfirm: async () => {
            document.getElementById('modal-action-area').innerHTML =
                '<div style="color:#ff4d4d; font-weight:bold; text-align:center;">🗑️ Uninstalling...</div>';
            await apiUninstall(pdfFilename);
            closeModal();
            init();
        },
    });
}

export async function queueBulkDownloads(idsToQueue, mode = 'full') {
    if (!Array.isArray(idsToQueue) || idsToQueue.length === 0) return;
    if (appState.bulkHideTimer) {
        clearTimeout(appState.bulkHideTimer);
        appState.bulkHideTimer = null;
    }
    const res = await apiStartBulkDownload(idsToQueue, mode);
    if (!res.ok) return;
    const data = await res.json();
    const queued = Array.isArray(data.queued) ? data.queued : [];
    if (!queued.length) return;

    queued.forEach(id => appState.completedDownloads.delete(id));
    appState.activeBulkIds = new Set(queued);
    appState.lastBulkRefreshCount = 0;

    const progEl = document.getElementById('lib-bulk-progress');
    const statusEl = document.getElementById('lib-bulk-status');
    const barEl = document.getElementById('lib-bulk-bar');
    const txtEl = document.getElementById('lib-bulk-txt');
    const cancelBtn = document.getElementById('lib-bulk-cancel-btn');
    const bulkBtn = document.getElementById('lib-bulk-text-btn');
    const updateAllBtn = document.getElementById('lib-update-all-btn');

    if (bulkBtn) bulkBtn.style.display = 'none';
    if (updateAllBtn) updateAllBtn.style.display = 'none';
    if (progEl) progEl.style.display = 'flex';
    if (statusEl) statusEl.textContent = `Completed 0 / ${queued.length}`;
    if (barEl) {
        barEl.style.width = '0%';
        barEl.parentElement.setAttribute('aria-valuenow', '0');
    }
    if (txtEl) txtEl.textContent = `0 / ${queued.length}`;
    if (cancelBtn) cancelBtn.disabled = false;
}

export async function updateAllIssues() {
    if (!appState.itemsWithUpdates.length) return;
    const idsToQueue = [...appState.itemsWithUpdates];
    openConfirmModal({
        title: 'Update All Issues',
        message: `Update ${idsToQueue.length} issue(s)? Downloads run with bounded concurrency and remaining queued items can be cancelled anytime.`,
        confirmLabel: `Start ${idsToQueue.length} Update(s)`,
        onConfirm: async () => {
            await queueBulkDownloads(idsToQueue, 'full');
        },
    });
}

export async function startDownload(id, actionAreaElement, mode = 'full') {
    appState.completedDownloads.delete(id);
    actionAreaElement.innerHTML = `
        <div style="font-size:12px; color:var(--accent); margin-bottom:5px;" id="dl-stat-mod">Connecting to Archive...</div>
        <div class="progress-container" role="progressbar" aria-label="Download progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
            <div class="progress-bar" id="dl-bar-mod"></div>
            <div class="progress-text" id="dl-txt-mod">0%</div>
        </div>
    `;
    const dlLive = document.getElementById('dl-live');
    if (dlLive) dlLive.textContent = 'Download started';
    await apiStartDownload(id, mode);
    renderLibrary();
}

export async function startBulkTextDownload() {
    if (!appState.eligibleBulkTextIds.length) return;
    const idsToQueue = [...appState.eligibleBulkTextIds];
    openConfirmModal({
        title: 'Bulk Text-Only Download',
        message: `Download transcription text ZIPs for ${idsToQueue.length} issue(s)? Downloads run with bounded concurrency and you can cancel remaining queued items anytime.`,
        confirmLabel: `Download ${idsToQueue.length} Text ZIPs`,
        onConfirm: async () => {
            await queueBulkDownloads(idsToQueue, 'text');
        },
    });
}

export async function cancelBulkDownload() {
    if (appState.activeBulkIds.size === 0) return;
    const cancelBtn = document.getElementById('lib-bulk-cancel-btn');
    const statusEl = document.getElementById('lib-bulk-status');
    if (cancelBtn) cancelBtn.disabled = true;
    if (statusEl) statusEl.textContent = 'Cancelling remaining queued downloads...';
    await apiCancelDownloads(Array.from(appState.activeBulkIds));
}

export async function readIssue(filename) {
    const actionArea = document.getElementById('modal-action-area');
    actionArea.innerHTML =
        '<div style="text-align:center; color:var(--accent); font-weight:bold;">🔄 Opening Issue...</div>';
    await init();
    const match = appState.localFiles.find(f => f.split('/').pop() === filename);

    if (match) {
        dom.magSelect.value = match;
        dom.pageInput.value = 1;
        document.getElementById('mag-input').value = appState.pathToLabel[match] || filename;
        update();
        closeModal();
        toggleLibrary(false);
        if (document.body.clientWidth < 1000) {
            document.getElementById('sidebar').classList.add('collapsed');
        }
    } else {
        actionArea.innerHTML =
            '<div style="color:#ff4d4d; font-weight:bold;">Error: Could not find file path. Try refreshing.</div>';
    }
}

export function startDownloadPoller() {
    setInterval(async () => {
        const overlay = document.getElementById('modal-overlay');
        const libOverlay = document.getElementById('library-overlay');
        if (
            overlay.style.display !== 'flex' &&
            libOverlay.style.display !== 'flex' &&
            appState.activeReaderDownload === null &&
            appState.activeBulkIds.size === 0
        ) {
            return;
        }

        const states = await apiGetDownloads();
        let needsRefresh = false;

        for (const [id, state] of Object.entries(states)) {
            if (state.done && state.progress === 100) {
                if (!appState.completedDownloads.has(id)) {
                    appState.completedDownloads.add(id);
                    needsRefresh = true;
                }
            }

            if (id === appState.currentModalItemId && overlay.style.display === 'flex') {
                const statEl = document.getElementById('dl-stat-mod');
                const barEl = document.getElementById('dl-bar-mod');
                const txtEl = document.getElementById('dl-txt-mod');

                if (statEl && barEl) {
                    if (state.error) {
                        const dlLive = document.getElementById('dl-live');
                        const errMsg = 'Download error: ' + state.error;
                        if (dlLive && dlLive.textContent !== errMsg) dlLive.textContent = errMsg;
                        statEl.innerText = 'Error: ' + state.error;
                        statEl.style.color = '#ff4d4d';
                        barEl.style.background = '#ff4d4d';
                    } else {
                        statEl.innerText = state.status;
                        barEl.style.width = state.progress + '%';
                        barEl.parentElement.setAttribute('aria-valuenow', state.progress);
                        txtEl.innerText = state.progress + '%';

                        if (state.done && state.progress === 100) {
                            const actionArea = document.getElementById('modal-action-area');
                            const item = appState.catalogData.find(i => i.id === id);
                            if (
                                actionArea &&
                                item &&
                                actionArea.innerHTML.includes('dl-bar-mod')
                            ) {
                                const dlLive = document.getElementById('dl-live');
                                if (dlLive) dlLive.textContent = 'Download complete';
                                actionArea.innerHTML = `
                                    <div style="display:flex; gap:10px;">
                                        <button class="btn-read" style="flex:1;" data-action="read" data-pdf="${escapeHtml(item.pdf_filename || '')}">📖 Download Complete - Read Now</button>
                                        <button class="btn-dl" style="background:#dc3545; flex:none; width:auto; padding:10px 15px;" data-action="uninstall" data-pdf="${escapeHtml(item.pdf_filename || '')}">🗑️ Uninstall</button>
                                    </div>
                                `;
                                bindActionButtons(actionArea);
                            }
                        }
                    }
                }
            }
        }

        if (appState.activeReaderDownload !== null) {
            const readerId = appState.activeReaderDownload.id;
            const rState = states[readerId];
            if (rState) {
                const statEl = document.getElementById('dl-stat-reader');
                const barEl = document.getElementById('dl-bar-reader');
                const txtEl = document.getElementById('dl-txt-reader');
                if (rState.error) {
                    appState.activeReaderDownload = null;
                    if (statEl) {
                        statEl.textContent = 'Error: ' + rState.error;
                        statEl.style.color = '#ff4d4d';
                    }
                    if (barEl) barEl.style.background = '#ff4d4d';
                    const dlBtn = document.getElementById('reader-dl-full-btn');
                    if (dlBtn) dlBtn.style.display = 'inline-block';
                } else {
                    if (statEl) statEl.textContent = rState.status || 'Downloading...';
                    if (barEl) {
                        barEl.style.width = (rState.progress || 0) + '%';
                        barEl.parentElement.setAttribute(
                            'aria-valuenow',
                            String(rState.progress || 0)
                        );
                    }
                    if (txtEl) txtEl.textContent = (rState.progress || 0) + '%';

                    if (rState.done && rState.progress === 100) {
                        const targetPage = parseInt(dom.pageInput.value, 10) || 1;
                        const targetMag = appState.activeReaderDownload.mag;
                        const targetBasename = targetMag.split('/').pop();
                        appState.activeReaderDownload = null;
                        appState.completedDownloads.add(readerId);
                        await init();
                        const stillViewingSame =
                            dom.magSelect.value === targetMag ||
                            dom.magSelect.value.split('/').pop() === targetBasename;
                        if (stillViewingSame) {
                            const fullMatch = appState.localFiles.find(
                                f =>
                                    f.split('/').pop() === targetBasename &&
                                    appState.metadataCache[f]?.text_only !== 'true'
                            );
                            const restored =
                                fullMatch ||
                                (appState.localFiles.includes(targetMag)
                                    ? targetMag
                                    : appState.localFiles.find(
                                          f => f.split('/').pop() === targetBasename
                                      ));
                            if (restored) {
                                dom.magSelect.value = restored;
                            }
                            await update(targetPage);
                        }
                        needsRefresh = false;
                    }
                }
            }
        }

        if (appState.activeBulkIds.size > 0) {
            const total = appState.activeBulkIds.size;
            let doneCount = 0;
            let errCount = 0;
            let cancelledCount = 0;
            for (const id of appState.activeBulkIds) {
                const st = states[id];
                if (st && st.done) {
                    doneCount++;
                    if (st.cancelled) cancelledCount++;
                    else if (st.error) errCount++;
                }
            }
            const pct = total > 0 ? Math.round((doneCount / total) * 100) : 0;
            const statusEl = document.getElementById('lib-bulk-status');
            const barEl = document.getElementById('lib-bulk-bar');
            const txtEl = document.getElementById('lib-bulk-txt');
            if (barEl) {
                barEl.style.width = pct + '%';
                barEl.parentElement.setAttribute('aria-valuenow', String(pct));
            }
            if (txtEl) txtEl.textContent = `${doneCount} / ${total}`;
            if (statusEl) statusEl.textContent = `Completed ${doneCount} / ${total}`;

            if (doneCount < total && doneCount >= appState.lastBulkRefreshCount + 3) {
                appState.lastBulkRefreshCount = doneCount;
                needsRefresh = true;
            }

            if (doneCount === total) {
                appState.activeBulkIds.clear();
                const parts = [`Completed ${total - errCount - cancelledCount} / ${total}`];
                if (cancelledCount > 0) parts.push(`${cancelledCount} cancelled`);
                if (errCount > 0) parts.push(`${errCount} failed`);
                if (statusEl) statusEl.textContent = parts.join(' • ');
                const cancelBtn = document.getElementById('lib-bulk-cancel-btn');
                if (cancelBtn) cancelBtn.disabled = true;

                await init();
                if (libOverlay.style.display === 'flex') filterLibrary();
                needsRefresh = false;

                appState.bulkHideTimer = setTimeout(() => {
                    if (appState.activeBulkIds.size === 0) {
                        const progEl = document.getElementById('lib-bulk-progress');
                        if (progEl) progEl.style.display = 'none';
                    }
                }, 3000);
            }
        }

        if (needsRefresh) {
            await init();
            if (libOverlay.style.display === 'flex') filterLibrary();
        }
    }, 1500);
}

export function initLibraryListeners() {
    registerOnInit(fetchCatalog);
    appState.onFirstRunEmpty = () => toggleLibrary(true);
}
