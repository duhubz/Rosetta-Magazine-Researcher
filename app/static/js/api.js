// ==========================================================================
// API CLIENT WRAPPERS
// ==========================================================================

import { TOKEN_HEADERS } from './state.js';

export async function apiGetList() {
    const res = await fetch('/api/list');
    return res.json();
}

export async function apiGetText(mag, page) {
    const res = await fetch(
        `/api/text?mag=${encodeURIComponent(mag)}&page=${page}&t=${Date.now()}`
    );
    if (!res.ok) throw new Error('Server error fetching text');
    return res.json();
}

export async function apiSaveText(payload) {
    return fetch('/api/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...TOKEN_HEADERS },
        body: JSON.stringify(payload),
    });
}

export async function apiSearch({
    q,
    scope,
    incJp,
    incEn,
    incSum,
    currentMag,
    magFilter,
    dateStart,
    dateEnd,
    tagFilter,
}) {
    const res = await fetch(
        `/api/search?q=${encodeURIComponent(q)}&scope=${scope}&incJp=${incJp}&incEn=${incEn}&incSum=${incSum}&currentMag=${encodeURIComponent(currentMag)}&magFilter=${encodeURIComponent(magFilter)}&dateStart=${encodeURIComponent(dateStart)}&dateEnd=${encodeURIComponent(dateEnd)}&tagFilter=${encodeURIComponent(tagFilter)}`
    );
    return res.json();
}

export async function apiGetBookmarks() {
    const res = await fetch('/api/bookmarks');
    return res.json();
}

export async function apiSaveBookmark(payload) {
    return fetch('/api/bookmarks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...TOKEN_HEADERS },
        body: JSON.stringify(payload),
    });
}

export async function apiDeleteBookmark(key) {
    return fetch(`/api/bookmarks?key=${encodeURIComponent(key)}`, {
        method: 'DELETE',
        headers: TOKEN_HEADERS,
    });
}

export async function apiGetCatalog() {
    const res = await fetch('/api/catalog');
    return res.json();
}

export async function apiGetDownloads() {
    const res = await fetch('/api/downloads');
    return res.json();
}

export async function apiStartDownload(id, mode = 'full') {
    return fetch('/api/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...TOKEN_HEADERS },
        body: JSON.stringify({ id, mode }),
    });
}

export async function apiStartBulkDownload(ids, mode = 'text') {
    return fetch('/api/download/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...TOKEN_HEADERS },
        body: JSON.stringify({ ids, mode }),
    });
}

export async function apiCancelDownloads(ids) {
    return fetch('/api/download/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...TOKEN_HEADERS },
        body: JSON.stringify({ ids }),
    });
}

export async function apiUninstall(pdfFilename) {
    return fetch('/api/uninstall', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...TOKEN_HEADERS },
        body: JSON.stringify({ pdf_filename: pdfFilename }),
    });
}

export async function apiGetUpdateStatus() {
    const res = await fetch('/api/update-status');
    if (!res.ok) throw new Error(`update status ${res.status}`);
    return res.json();
}
