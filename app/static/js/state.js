// ==========================================================================
// SHARED STATE, CONSTANTS, DOM REFS & PURE HELPERS
// ==========================================================================

/* global DOMPurify, marked */

// Tell the Markdown parser to respect single line breaks natively
marked.use({ breaks: true });

// Per-launch session token (see app/__init__.py). Sent on all non-GET
// requests via the X-Rosetta-Token header (CSRF defense).
export const ROSETTA_TOKEN = document.querySelector('meta[name="csrf-token"]')?.content || '';
export const TOKEN_HEADERS = { 'X-Rosetta-Token': ROSETTA_TOKEN };

export const LENS_ZOOM_FACTOR = 4;
export const BLOCK_SELECTORS = 'p, h1, h2, h3, h4, h5, h6, ul, ol, table';

export const CONTENT_EDITOR_FIELDS = {
    jp: {
        textareaId: 'jp-edit',
        title: 'Transcription',
        subtitle: 'Visual editing for page transcription. Markdown is saved under the hood.',
    },
    en: {
        textareaId: 'en-edit',
        title: 'Translation',
        subtitle: 'Visual editing for page translation. Markdown is saved under the hood.',
    },
    sum: {
        textareaId: 'sum-edit',
        title: 'Page Summary',
        subtitle: 'Visual editing for page summary text. Markdown is saved under the hood.',
    },
};

export const METADATA_FIELDS = [
    { key: 'name', label: 'Magazine Name' },
    { key: 'publisher', label: 'Publisher' },
    { key: 'date', label: 'Date' },
    { key: 'issue_name', label: 'Issue Name' },
    { key: 'region', label: 'Region' },
    { key: 'translation', label: 'Translation' },
    { key: 'version', label: 'Version' },
    { key: 'tags', label: 'Tags' },
    { key: 'scanner', label: 'Scanner' },
    { key: 'scanner_url', label: 'Scanner URL' },
    { key: 'editor', label: 'Editor' },
    { key: 'editor_url', label: 'Editor URL' },
    { key: 'notes', label: 'Notes' },
];

export const METADATA_KEY_MAP = Object.fromEntries(
    METADATA_FIELDS.map(field => [field.label.toLowerCase(), field.key])
);

export const dom = {
    magSelect: document.getElementById('mag-select'),
    pageInput: document.getElementById('page-num'),
    img: document.getElementById('page-img'),
    container: document.getElementById('img-container'),
};

export const appState = {
    isEditing: false,
    isMarkdown: true,
    currentRawData: null,
    bookmarksData: {},
    metadataCache: {},
    localFiles: [],
    catalogData: [],
    maxPage: 1,
    labelToPath: {},
    pathToLabel: {},
    itemsWithUpdates: [],
    completedDownloads: new Set(),
    thumbObserver: null,
    activeReaderDownload: null,
    eligibleBulkTextIds: [],
    activeBulkIds: new Set(),
    lastBulkRefreshCount: 0,
    bulkHideTimer: null,
    currentModalItemId: null,
    contentEditor: null,
    activeContentEditorKey: null,
    contentEditorMode: 'wysiwyg',
    pendingConfirmAction: null,
    isMangaMode: false,
    isZoneEditMode: false,
    selectedZone: null,
    currentImgZoom: 100,
    currentRenderZoom: 1.5,
    currentRenderToken: 0,
    hiResTimer: null,
    dialogStack: [],
    disclaimerDisplayed: false,
    activeSearchTerms: null,
    currentBoxAssignments: null,
    currentJpElements: [],
    currentEnElements: [],
    onFirstRunEmpty: null,
};

export function escapeHtml(value = '') {
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

/**
 * Validates an untrusted URL for use in href attributes.
 * Returns the normalized URL if it uses http(s), otherwise an empty string.
 */
export function safeUrl(value) {
    try {
        const parsed = new URL(String(value || ''), window.location.origin);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.href;
    } catch (err) {
        /* invalid URL */
    }
    return '';
}

export function getFlagEmoji(langCode) {
    if (!langCode) return '';
    const flags = {
        JP: '🇯🇵',
        EN: '🇺🇸',
        UK: '🇬🇧',
        FR: '🇫🇷',
        DE: '🇩🇪',
        ES: '🇪🇸',
        IT: '🇮🇹',
        KR: '🇰🇷',
        CN: '🇨🇳',
    };
    return flags[langCode.toUpperCase()] || langCode.toUpperCase();
}

/**
 * Segment-wise version comparison ("1.10" > "1.9", which parseFloat gets
 * wrong). Missing/non-numeric segments compare as 0. Returns >0, 0, or <0.
 */
export function compareVersions(a, b) {
    const pa = String(a ?? '0').split('.').map(s => parseInt(s, 10) || 0);
    const pb = String(b ?? '0').split('.').map(s => parseInt(s, 10) || 0);
    const len = Math.max(pa.length, pb.length);
    for (let i = 0; i < len; i++) {
        const d = (pa[i] || 0) - (pb[i] || 0);
        if (d !== 0) return d;
    }
    return 0;
}

export function isCatalogItemAdult(item) {
    return (
        item.adult_content === true ||
        String(item.adult_content).toLowerCase() === 'true' ||
        item.adult === true ||
        String(item.adult).toLowerCase() === 'true' ||
        item.nsfw === true ||
        String(item.nsfw).toLowerCase() === 'true' ||
        item.mature === true ||
        String(item.mature).toLowerCase() === 'true'
    );
}

export function normalizeCatDate(dStr) {
    if (!dStr) return '';
    const clean = dStr.split('/').join('-').replace(/[^\d\-]/g, '');
    const parts = clean.split('-');
    if (parts.length === 3) {
        if (parts[0].length === 4) {
            return `${parts[0]}-${parts[1].padStart(2, '0')}-${parts[2].padStart(2, '0')}`;
        }
        if (parts[2].length === 4) {
            return `${parts[2]}-${parts[0].padStart(2, '0')}-${parts[1].padStart(2, '0')}`;
        }
    } else if (parts.length === 2 && parts[0].length === 4) {
        return `${parts[0]}-${parts[1].padStart(2, '0')}-01`;
    } else if (parts.length === 1 && parts[0].length === 4) {
        return `${parts[0]}-01-01`;
    }
    return clean;
}

export function preprocessMarkdown(content, normalizeLists = false) {
    let safeText = String(content || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/&lt;br\s*\/?&gt;/gi, '<br>');

    if (normalizeLists) {
        safeText = safeText.replace(/^\s*・/gm, '- ');
        safeText = safeText.replace(/^\s*([0-9]+\.)([^\s])/gm, '$1 $2');
    }
    return safeText;
}

export function countMarkdownBlocks(rawText) {
    const trimmed = String(rawText || '').trim();
    if (!trimmed) return 0;
    const probe = document.createElement('div');
    probe.innerHTML = DOMPurify.sanitize(marked.parse(preprocessMarkdown(trimmed, true)));
    return probe.querySelectorAll(BLOCK_SELECTORS).length;
}
