// ==========================================================================
// VIEWER CORE, ZOOM/PAN, TOC, THUMBNAILS, TOOLBAR & PREFERENCES
// ==========================================================================

import { apiGetList, apiGetText, apiStartDownload } from './api.js';
import { closeDialog, openDialog, setRovingTabStops } from './dialogs.js';
import {
    closeContentEditor,
    closeMetadataEditor,
    renderContent,
    renderMetadata,
    syncContentEditorHeight,
    syncContentEditorTheme,
    toggleEdit,
} from './editor.js';
import { appState, dom } from './state.js';
import { drawCoordinateBoxes } from './zones.js';

const _onInitCallbacks = [];

export function registerOnInit(fn) {
    if (typeof fn === 'function') _onInitCallbacks.push(fn);
}

export function findCatalogItemForMag(magRelPath) {
    if (!magRelPath || !Array.isArray(appState.catalogData)) return null;
    const targetBasename = magRelPath.split('/').pop();
    return appState.catalogData.find(item => item.pdf_filename === targetBasename) || null;
}

export function renderImgFallback() {
    let fallback = document.getElementById('img-fallback');
    if (!fallback) {
        fallback = document.createElement('div');
        fallback.id = 'img-fallback';
        fallback.style.cssText =
            'display:none; margin:auto; padding:60px 30px; text-align:center; color:var(--text); font-size:15px; max-width:440px;';
        dom.container.appendChild(fallback);
    }

    const currentMag = dom.magSelect.value;
    const isTextOnly = appState.metadataCache[currentMag]?.text_only === 'true';
    fallback.innerHTML = '';

    const msg = document.createElement('div');
    msg.style.cssText = 'opacity:0.75; line-height:1.5; margin-bottom:16px;';

    if (isTextOnly) {
        const catItem = findCatalogItemForMag(currentMag);
        const hasPdfSources = Boolean(
            catItem && Array.isArray(catItem.pdf_sources) && catItem.pdf_sources.length > 0
        );
        if (hasPdfSources) {
            msg.textContent = '📄 Text-only install — no page images downloaded yet.';
            fallback.appendChild(msg);

            const dlBtn = document.createElement('button');
            dlBtn.id = 'reader-dl-full-btn';
            dlBtn.type = 'button';
            dlBtn.className = 'btn-dl';
            dlBtn.style.cssText = 'width:auto; padding:10px 20px; margin:0 auto;';
            dlBtn.textContent = '⬇️ Download Full Version (PDF)';
            dlBtn.onclick = () => startReaderFullDownload(catItem.id, currentMag);
            fallback.appendChild(dlBtn);

            const progWrap = document.createElement('div');
            progWrap.id = 'dl-reader-wrap';
            progWrap.style.cssText = 'display:none; margin-top:14px; text-align:left;';
            progWrap.innerHTML = `
                <div style="font-size:12px; color:var(--accent); margin-bottom:5px;" id="dl-stat-reader">Connecting to Archive...</div>
                <div class="progress-container" role="progressbar" aria-label="Full PDF download progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
                    <div class="progress-bar" id="dl-bar-reader"></div>
                    <div class="progress-text" id="dl-txt-reader">0%</div>
                </div>
            `;
            fallback.appendChild(progWrap);

            if (
                appState.activeReaderDownload &&
                appState.activeReaderDownload.id === catItem.id &&
                appState.activeReaderDownload.mag === currentMag
            ) {
                dlBtn.style.display = 'none';
                progWrap.style.display = 'block';
            }
        } else {
            msg.textContent =
                '📄 Text-only install — no page images. Use "Get Full Version" in the Library to download the PDF.';
            fallback.appendChild(msg);
        }
    } else {
        msg.textContent = '⚠️ Failed to load page image.';
        fallback.appendChild(msg);
    }

    dom.img.style.display = 'none';
    fallback.style.display = 'block';
}

export async function startReaderFullDownload(itemId, magPath) {
    appState.activeReaderDownload = { id: itemId, mag: magPath };
    appState.completedDownloads.delete(itemId);
    const dlBtn = document.getElementById('reader-dl-full-btn');
    const progWrap = document.getElementById('dl-reader-wrap');
    if (dlBtn) dlBtn.style.display = 'none';
    if (progWrap) progWrap.style.display = 'block';

    const statEl = document.getElementById('dl-stat-reader');
    const barEl = document.getElementById('dl-bar-reader');
    const txtEl = document.getElementById('dl-txt-reader');
    if (statEl) {
        statEl.textContent = 'Connecting to Archive...';
        statEl.style.color = 'var(--accent)';
    }
    if (barEl) {
        barEl.style.width = '0%';
        barEl.style.background = '';
        barEl.parentElement.setAttribute('aria-valuenow', '0');
    }
    if (txtEl) txtEl.textContent = '0%';

    try {
        const res = await apiStartDownload(itemId, 'full');
        if (!res.ok) throw new Error('Download request failed');
    } catch (err) {
        appState.activeReaderDownload = null;
        if (statEl) {
            statEl.textContent = 'Error starting download.';
            statEl.style.color = '#ff4d4d';
        }
        if (dlBtn) dlBtn.style.display = 'inline-block';
    }
}

export async function init(forceUpdate = false) {
    const data = await apiGetList();
    appState.metadataCache = data.metadata || {};
    appState.localFiles = data.files || [];

    const oldVal = dom.magSelect.value;
    dom.magSelect.innerHTML = '';
    const dl = document.getElementById('mag-select-list');
    dl.innerHTML = '';

    appState.labelToPath = {};
    appState.pathToLabel = {};

    if (appState.localFiles.length > 0) {
        appState.localFiles.forEach(m => {
            const meta = appState.metadataCache[m] || {};
            let label = meta.name ? meta.name : m.split('/').pop().replace('.pdf', '');
            if (meta.date) label += ` (${meta.date})`;
            if (meta.issue_name) label += ` - ${meta.issue_name}`;

            appState.labelToPath[label] = m;
            appState.pathToLabel[m] = label;

            const opt = document.createElement('option');
            opt.value = m;
            dom.magSelect.appendChild(opt);

            const dlOpt = document.createElement('option');
            dlOpt.value = label;
            dl.appendChild(dlOpt);
        });

        if (appState.localFiles.includes(oldVal)) {
            dom.magSelect.value = oldVal;
        } else {
            dom.magSelect.value = appState.localFiles[0];
        }

        document.getElementById('mag-input').value =
            appState.pathToLabel[dom.magSelect.value] || '';
        if (!oldVal) {
            let savedLastRead = null;
            try {
                savedLastRead = JSON.parse(localStorage.getItem('lastRead'));
            } catch (err) {
                console.warn('Ignoring corrupted lastRead in localStorage:', err);
                localStorage.removeItem('lastRead');
            }
            if (savedLastRead && appState.localFiles.includes(savedLastRead.mag)) {
                dom.magSelect.value = savedLastRead.mag;
                document.getElementById('mag-input').value =
                    appState.pathToLabel[savedLastRead.mag] || '';
                dom.pageInput.value =
                    Number.isInteger(savedLastRead.page) && savedLastRead.page >= 1
                        ? savedLastRead.page
                        : 1;
            }
        }
        if (forceUpdate) update();
    } else {
        document.getElementById('page-title').innerText =
            'Welcome! Open the Library to download your first magazine.';
        document.getElementById('mag-input').value = '';

        if (forceUpdate && typeof appState.onFirstRunEmpty === 'function') {
            setTimeout(() => appState.onFirstRunEmpty(), 500);
        }
    }

    // Sync Search tab datalists
    const magSet = new Set();
    Object.values(appState.metadataCache).forEach(meta => {
        if (meta.name) magSet.add(meta.name);
    });
    const dlSearch = document.getElementById('mag-datalist');
    dlSearch.innerHTML = '';
    Array.from(magSet)
        .sort()
        .forEach(m => {
            const opt = document.createElement('option');
            opt.value = m;
            dlSearch.appendChild(opt);
        });

    _onInitCallbacks.forEach(fn => fn());
}

export async function update(targetPage = null, searchTerms = null) {
    if (searchTerms) appState.activeSearchTerms = searchTerms;
    else appState.activeSearchTerms = null;

    const mag = dom.magSelect.value;
    if (!mag) return;

    if (targetPage) dom.pageInput.value = targetPage;
    const page = dom.pageInput.value;

    document.getElementById('mag-input').value =
        appState.pathToLabel[mag] || mag.split('/').pop();
    dom.img.src = '';
    document.getElementById('page-title').innerText = 'Loading Issue...';

    // Request Image
    appState.currentRenderZoom = 1.5;
    appState.currentRenderToken = Date.now();
    dom.img.src = `/api/render?mag=${encodeURIComponent(mag)}&page=${page - 1}&zoom=1.5&t=${appState.currentRenderToken}`;
    adjustImgZoom(0);

    // Request Text & Metadata
    let textFetchSucceeded = false;
    try {
        appState.currentRawData = await apiGetText(mag, page);
        textFetchSucceeded = true;
    } catch (err) {
        console.warn('Could not fetch page text, showing empty state:', err);
        appState.currentRawData = {
            jp: 'No transcription found for this page.',
            en: '',
            sum: '',
            total_pages: 1,
            metadata: appState.metadataCache[mag] || {},
            raw_meta: '',
            article_map: null,
        };
    }

    appState.maxPage = appState.currentRawData.total_pages || 1;
    const currentPage = parseInt(dom.pageInput.value, 10);
    if (textFetchSucceeded && appState.maxPage >= 1 && currentPage > appState.maxPage && currentPage !== 1) {
        dom.pageInput.value = 1;
        await update();
        return;
    }
    if (textFetchSucceeded) {
        const displayedPage = parseInt(dom.pageInput.value, 10);
        localStorage.setItem(
            'lastRead',
            JSON.stringify({
                mag: dom.magSelect.value,
                page: Number.isInteger(displayedPage) && displayedPage >= 1 ? displayedPage : 1,
            })
        );
    }
    drawCoordinateBoxes(appState.currentRawData.coordinates || []);
    renderContent();
    renderMetadata(appState.currentRawData.metadata || {}, page, mag);
    renderArticleToc(appState.currentRawData.article_map || null, parseInt(page, 10) || 1);

    closeContentEditor();
    closeMetadataEditor();
    if (typeof appState.closeBookmarkModalHook === 'function') {
        appState.closeBookmarkModalHook();
    }
    if (appState.isEditing) {
        appState.isEditing = false;
        toggleEdit();
    }
}

export function changePage(d) {
    const next = parseInt(dom.pageInput.value, 10) + d;
    if (next >= 1 && next <= appState.maxPage) {
        dom.pageInput.value = next;
        update();
    }
}

// --- Zoom & Panning ---
export function adjustImgZoom(delta, anchor = null) {
    setImgZoom(appState.currentImgZoom + delta, anchor);
}

export function setImgZoom(val, anchor = null) {
    let num = parseInt(String(val).replace('%', ''), 10);
    if (isNaN(num)) num = 100;

    appState.currentImgZoom = Math.max(30, Math.min(num, 500));
    localStorage.setItem('prefZoom', String(appState.currentImgZoom));

    const leftPanel = document.getElementById('left');
    const safeHeight = leftPanel.clientHeight - 40;

    const panelRect = leftPanel.getBoundingClientRect();
    if (!anchor) {
        anchor = {
            x: panelRect.left + leftPanel.clientWidth / 2,
            y: panelRect.top + leftPanel.clientHeight / 2,
        };
    }

    const r1 = dom.img.getBoundingClientRect();
    const hasLayout = r1.width > 0 && r1.height > 0;
    const fx = hasLayout ? Math.min(Math.max((anchor.x - r1.left) / r1.width, 0), 1) : 0.5;
    const fy = hasLayout ? Math.min(Math.max((anchor.y - r1.top) / r1.height, 0), 1) : 0.5;

    dom.img.style.height = `${safeHeight * (appState.currentImgZoom / 100)}px`;

    if (hasLayout) {
        const r2 = dom.img.getBoundingClientRect();
        leftPanel.scrollLeft += r2.left + fx * r2.width - anchor.x;
        leftPanel.scrollTop += r2.top + fy * r2.height - anchor.y;
    }

    document.getElementById('zoom-input').value = `${appState.currentImgZoom}%`;
    scheduleHiResRender();
}

export function scheduleHiResRender() {
    clearTimeout(appState.hiResTimer);
    appState.hiResTimer = setTimeout(refreshRenderZoom, 350);
}

export function refreshRenderZoom() {
    const mag = dom.magSelect.value;
    if (!mag || !dom.img.src || !dom.img.naturalHeight) return;

    const baseHeight = dom.img.naturalHeight / appState.currentRenderZoom;
    const displayedHeight = dom.img.clientHeight;
    if (!displayedHeight || !baseHeight) return;

    const dpr = window.devicePixelRatio || 1;
    let desired = Math.ceil(((displayedHeight * dpr) / baseHeight) * 2) / 2;
    desired = Math.max(1.5, Math.min(desired, 4.0));
    if (desired === appState.currentRenderZoom) return;

    const page = dom.pageInput.value;
    const token = appState.currentRenderToken;
    const url = `/api/render?mag=${encodeURIComponent(mag)}&page=${page - 1}&zoom=${desired}&t=${token}`;
    const pre = new Image();
    pre.onload = () => {
        if (token !== appState.currentRenderToken) return;
        dom.img.src = url;
        appState.currentRenderZoom = desired;
    };
    pre.src = url;
}

// --- Articles / TOC & Thumbnails ---
export function populateTocPanel(detailsId, bodyId, articleMap, currentPage, onJump) {
    const details = document.getElementById(detailsId);
    const body = document.getElementById(bodyId);
    if (!details || !body) return;

    const articles = Array.isArray(articleMap?.articles) ? articleMap.articles : [];
    const overview =
        typeof articleMap?.issue_overview === 'string' ? articleMap.issue_overview.trim() : '';

    if (!articleMap || (!overview && articles.length === 0)) {
        details.style.display = 'none';
        body.textContent = '';
        return;
    }

    const summaryEl = details.querySelector('summary');
    if (summaryEl) {
        summaryEl.textContent =
            articles.length > 0 ? `📑 Articles / TOC (${articles.length})` : '📑 Articles / TOC';
    }

    body.textContent = '';

    if (overview) {
        const ov = document.createElement('div');
        ov.className = 'toc-overview';
        ov.textContent = overview;
        body.appendChild(ov);
    }

    if (articles.length > 0) {
        const list = document.createElement('div');
        list.className = 'toc-list';

        articles.forEach(art => {
            const startPage = parseInt(art.start_page, 10) || 1;
            const endPage = parseInt(art.end_page, 10) || startPage;
            const pageLabel = endPage > startPage ? `P${startPage}–P${endPage}` : `P${startPage}`;

            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'toc-item';
            if (currentPage >= startPage && currentPage <= endPage) {
                btn.classList.add('current');
                btn.setAttribute('aria-current', 'location');
            }
            if (art.summary) btn.title = art.summary;

            const pagesSpan = document.createElement('span');
            pagesSpan.className = 'toc-pages';
            pagesSpan.textContent = pageLabel;

            const titleSpan = document.createElement('span');
            titleSpan.className = 'toc-title';
            titleSpan.textContent = ` · ${art.title || 'Untitled'}`;

            btn.appendChild(pagesSpan);
            btn.appendChild(titleSpan);

            if (art.category) {
                const catSpan = document.createElement('span');
                catSpan.className = 'toc-cat';
                catSpan.textContent = ` [${art.category}]`;
                btn.appendChild(catSpan);
            }

            btn.addEventListener('click', () => onJump(startPage));
            list.appendChild(btn);
        });

        body.appendChild(list);
    }

    details.style.display = 'block';
}

export function renderArticleToc(articleMap, currentPage) {
    populateTocPanel('sidebar-toc', 'sidebar-toc-body', articleMap, currentPage, startPage => {
        dom.pageInput.value = startPage;
        update();
    });
}

export function openThumbGrid() {
    const mag = dom.magSelect.value;
    if (!mag) return;
    const total = appState.maxPage || 1;
    const currentPg = parseInt(dom.pageInput.value, 10) || 1;
    populateTocPanel(
        'thumb-toc',
        'thumb-toc-body',
        appState.currentRawData?.article_map || null,
        currentPg,
        startPage => {
            dom.pageInput.value = startPage;
            update();
            closeThumbGrid();
        }
    );
    const textOnly = appState.metadataCache[mag] && appState.metadataCache[mag].text_only === 'true';
    const grid = document.getElementById('thumb-grid');
    grid.textContent = '';
    if (appState.thumbObserver) appState.thumbObserver.disconnect();
    appState.thumbObserver = null;
    let currentTile = null;

    for (let n = 1; n <= total; n++) {
        const tile = document.createElement('button');
        tile.type = 'button';
        tile.className = 'thumb-tile';
        tile.id = `thumb-tile-${n}`;
        tile.dataset.page = n;
        tile.setAttribute('aria-label', `Page ${n}`);
        if (n === parseInt(dom.pageInput.value, 10)) {
            tile.classList.add('current');
            tile.setAttribute('aria-current', 'page');
            currentTile = tile;
        }
        if (!textOnly) {
            const thumbnail = document.createElement('img');
            thumbnail.alt = '';
            thumbnail.draggable = false;
            thumbnail.onerror = () => {
                thumbnail.style.display = 'none';
            };
            tile.appendChild(thumbnail);
        }
        const number = document.createElement('span');
        number.className = 'thumb-num';
        number.textContent = n;
        tile.appendChild(number);
        tile.addEventListener('click', () => {
            dom.pageInput.value = n;
            update();
            closeThumbGrid();
        });
        grid.appendChild(tile);
    }

    if (!textOnly) {
        appState.thumbObserver = new IntersectionObserver(
            entries => {
                entries.forEach(entry => {
                    if (!entry.isIntersecting) return;
                    const tile = entry.target;
                    const n = Number(tile.dataset.page);
                    const thumbnail = tile.querySelector('img');
                    thumbnail.src = `/api/thumb?mag=${encodeURIComponent(mag)}&page=${n - 1}`;
                    appState.thumbObserver.unobserve(tile);
                });
            },
            { root: grid, rootMargin: '300px' }
        );
        grid.querySelectorAll('.thumb-tile').forEach(tile => appState.thumbObserver.observe(tile));
    }
    setRovingTabStops(grid, '.thumb-tile');
    openDialog('thumb-overlay', {
        initialFocus: (currentTile || grid.querySelector('.thumb-tile')).id,
        onRequestClose: () => closeThumbGrid(),
    });
}

export function closeThumbGrid(e) {
    if (e && e.target.id !== 'thumb-overlay' && !e.target.classList.contains('close-modal')) {
        return;
    }
    if (appState.thumbObserver) appState.thumbObserver.disconnect();
    appState.thumbObserver = null;
    closeDialog('thumb-overlay');
}

// --- Drag & Drop Toolbar ---
export function reorderDividers() {
    const controls = document.querySelector('.controls');
    const oldDividers = controls.querySelectorAll(':scope > .divider');
    oldDividers.forEach(d => d.remove());

    const groups = [...controls.querySelectorAll('.controls-group')];
    groups.forEach((group, index) => {
        if (index < groups.length - 1) {
            const divider = document.createElement('div');
            divider.className = 'divider';
            controls.insertBefore(divider, group.nextSibling);
        }
    });
}

export function saveToolbarOrder() {
    const order = [...document.querySelectorAll('.controls-group')].map(g => g.dataset.id);
    localStorage.setItem('toolbarOrder', JSON.stringify(order));
}

export function initToolbarDragAndDrop() {
    const controls = document.querySelector('.controls');

    let savedOrder = null;
    try {
        savedOrder = JSON.parse(localStorage.getItem('toolbarOrder'));
    } catch (err) {
        console.warn('Ignoring corrupted toolbarOrder in localStorage:', err);
        localStorage.removeItem('toolbarOrder');
    }
    if (savedOrder) {
        savedOrder.forEach(id => {
            const group = document.querySelector(`.controls-group[data-id="${id}"]`);
            if (group) controls.appendChild(group);
        });
        reorderDividers();
    }

    const groups = document.querySelectorAll('.controls-group');
    groups.forEach(group => {
        const handle = group.querySelector('.drag-handle');
        if (handle) {
            handle.addEventListener('mousedown', () => group.setAttribute('draggable', 'true'));
            handle.addEventListener('mouseup', () => group.removeAttribute('draggable'));
            handle.addEventListener('mouseleave', () => group.removeAttribute('draggable'));
        }

        group.addEventListener('dragstart', e => {
            group.classList.add('dragging');
            e.dataTransfer.setData('text/plain', '');
            e.dataTransfer.effectAllowed = 'move';
        });

        group.addEventListener('dragend', () => {
            group.classList.remove('dragging');
            group.removeAttribute('draggable');
            saveToolbarOrder();
        });
    });

    controls.addEventListener('dragover', e => {
        e.preventDefault();
        const dragging = document.querySelector('.dragging');
        if (!dragging) return;

        const elements = [...controls.querySelectorAll('.controls-group:not(.dragging)')];
        const hoveredElement = elements.find(child => {
            const box = child.getBoundingClientRect();
            return (
                e.clientX >= box.left &&
                e.clientX <= box.right &&
                e.clientY >= box.top &&
                e.clientY <= box.bottom
            );
        });

        if (hoveredElement) {
            const box = hoveredElement.getBoundingClientRect();
            const isLeftHalf = e.clientX < box.left + box.width / 2;
            if (isLeftHalf) controls.insertBefore(dragging, hoveredElement);
            else controls.insertBefore(dragging, hoveredElement.nextSibling);
            reorderDividers();
        }
    });
}

// --- Theme, Font, Section Toggles, & Preferences ---
export function toggleTheme() {
    document.body.classList.toggle('light-mode');
    localStorage.setItem(
        'prefTheme',
        document.body.classList.contains('light-mode') ? 'light' : 'dark'
    );
    syncContentEditorTheme();
}

export function toggleSec(id, show) {
    document.getElementById(id).style.display = show ? 'block' : 'none';
}

export function updateFont(v) {
    document.documentElement.style.setProperty('--font-size', v + 'px');
    localStorage.setItem('prefFontSize', String(v));
}

export function restorePreferences() {
    const fontRaw = localStorage.getItem('prefFontSize');
    const fontSize = parseInt(fontRaw, 10);
    if (Number.isNaN(fontSize)) {
        if (fontRaw !== null) localStorage.removeItem('prefFontSize');
    } else {
        const clampedFontSize = Math.max(12, Math.min(fontSize, 40));
        document.documentElement.style.setProperty('--font-size', `${clampedFontSize}px`);
        document.getElementById('font-slider').value = clampedFontSize;
    }

    const zoomRaw = localStorage.getItem('prefZoom');
    const zoom = parseInt(zoomRaw, 10);
    if (Number.isNaN(zoom)) {
        if (zoomRaw !== null) localStorage.removeItem('prefZoom');
    } else {
        appState.currentImgZoom = Math.max(30, Math.min(zoom, 500));
        document.getElementById('zoom-input').value = `${appState.currentImgZoom}%`;
    }
}

export function initViewerListeners() {
    dom.img.onerror = () => {
        if (!dom.img.getAttribute('src')) return;
        renderImgFallback();
    };
    dom.img.onload = () => {
        dom.img.style.display = '';
        const fallback = document.getElementById('img-fallback');
        if (fallback) fallback.style.display = 'none';
    };

    window.addEventListener('resize', () => {
        adjustImgZoom(0);
        syncContentEditorHeight();
    });

    document.getElementById('left').addEventListener(
        'wheel',
        e => {
            if (e.ctrlKey || e.metaKey) {
                e.preventDefault();
                adjustImgZoom(e.deltaY < 0 ? 10 : -10, { x: e.clientX, y: e.clientY });
            }
        },
        { passive: false }
    );

    const zoomInput = document.getElementById('zoom-input');
    zoomInput.addEventListener('change', () => setImgZoom(zoomInput.value));
    zoomInput.addEventListener('keydown', e => {
        if (e.key === 'Enter') {
            e.preventDefault();
            setImgZoom(zoomInput.value);
            zoomInput.blur();
        }
    });

    document.getElementById('mag-input').addEventListener('input', e => {
        const path = appState.labelToPath[e.target.value];
        if (path && path !== dom.magSelect.value) {
            dom.magSelect.value = path;
            dom.pageInput.value = 1;
            update();
            e.target.blur();
        }
    });

    document.getElementById('mag-input').addEventListener('change', e => {
        const path = appState.labelToPath[e.target.value];
        if (path) {
            if (path !== dom.magSelect.value) {
                dom.magSelect.value = path;
                dom.pageInput.value = 1;
                update();
            }
        } else {
            e.target.value = appState.pathToLabel[dom.magSelect.value] || '';
        }
    });

    dom.pageInput.onchange = () => {
        update();
        dom.pageInput.blur();
    };
}
