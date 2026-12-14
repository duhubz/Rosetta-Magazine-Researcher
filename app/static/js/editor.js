// ==========================================================================
// CONTENT RENDERING, INLINE EDITING, PARITY CHECK, TOAST-UI & METADATA
// ==========================================================================

/* global DOMPurify, marked, toastui */

import { apiSaveText } from './api.js';
import { closeDialog, openDialog } from './dialogs.js';
import {
    appState,
    CONTENT_EDITOR_FIELDS,
    countMarkdownBlocks,
    dom,
    escapeHtml,
    METADATA_FIELDS,
    METADATA_KEY_MAP,
    preprocessMarkdown,
    safeUrl,
} from './state.js';
import {
    attachTextHoverMagic,
    drawCoordinateBoxes,
    triggerSearchHighlight,
} from './zones.js';

export function toggleMarkdown() {
    appState.isMarkdown = !appState.isMarkdown;
    document.getElementById('md-toggle').classList.toggle('active', appState.isMarkdown);
    renderContent();
}

export function renderContent() {
    if (!appState.currentRawData) return;
    const boxes = {
        'jp-box': appState.currentRawData.jp,
        'en-box': appState.currentRawData.en,
        'synopsis-box': appState.currentRawData.sum,
    };

    for (const [id, text] of Object.entries(boxes)) {
        const el = document.getElementById(id);
        if (!el) continue;

        const content = text || '';

        if (appState.isMarkdown) {
            const safeText = preprocessMarkdown(
                content,
                id === 'jp-box' || id === 'en-box'
            );
            el.innerHTML = DOMPurify.sanitize(marked.parse(safeText));
            el.classList.add('markdown-mode');
        } else {
            el.innerText = content;
            el.classList.remove('markdown-mode');
        }
    }

    if (
        appState.isMarkdown &&
        appState.currentRawData.coordinates &&
        appState.currentRawData.coordinates.length > 0
    ) {
        attachTextHoverMagic();
        if (appState.activeSearchTerms) {
            setTimeout(() => triggerSearchHighlight(appState.activeSearchTerms), 100);
        }
    }
}

export function updateBlockParityWarning() {
    const badge = document.getElementById('edit-parity-warning');
    if (!badge) return;
    if (!appState.isEditing) {
        badge.style.display = 'none';
        badge.textContent = '';
        return;
    }
    const jpRaw = document.getElementById('jp-edit')?.value || '';
    const enRaw = document.getElementById('en-edit')?.value || '';
    const jpCount = countMarkdownBlocks(jpRaw);
    const enCount = countMarkdownBlocks(enRaw);
    if (jpCount > 0 && enCount > 0 && jpCount !== enCount) {
        badge.textContent = `⚠️ Block parity: ${jpCount} JP vs ${enCount} EN (hover highlights may misalign)`;
        badge.style.display = 'inline-block';
    } else {
        badge.style.display = 'none';
        badge.textContent = '';
    }
}

export function toggleEdit() {
    appState.isEditing = !appState.isEditing;
    const viewBoxes = ['jp-box', 'en-box', 'synopsis-box', 'meta-display'];
    const editBoxes = ['jp-edit', 'en-edit', 'sum-edit', 'meta-edit-container'];

    document.getElementById('edit-btn').classList.toggle('active', appState.isEditing);
    document.getElementById('save-btn').style.display = appState.isEditing
        ? 'inline-block'
        : 'none';
    document.body.classList.toggle('editing-active', appState.isEditing);

    appState.isZoneEditMode = appState.isEditing;
    document
        .getElementById('img-container')
        .classList.toggle('zone-edit-mode', appState.isZoneEditMode);
    document.getElementById('zone-editor-panel').style.display = appState.isZoneEditMode
        ? 'block'
        : 'none';

    if (appState.isEditing) {
        document.getElementById('jp-edit').value = appState.currentRawData?.jp || '';
        document.getElementById('en-edit').value = appState.currentRawData?.en || '';
        document.getElementById('sum-edit').value = appState.currentRawData?.sum || '';
        document.getElementById('meta-edit').value = appState.currentRawData?.raw_meta || '';
        updateMetadataSummary();
    } else {
        closeContentEditor();
        closeMetadataEditor();
        drawCoordinateBoxes(appState.currentRawData?.coordinates || []);
        renderContent();
    }

    viewBoxes.forEach(
        id => (document.getElementById(id).style.display = appState.isEditing ? 'none' : 'block')
    );
    editBoxes.forEach(
        id => (document.getElementById(id).style.display = appState.isEditing ? 'block' : 'none')
    );
    updateBlockParityWarning();

    if (!appState.isEditing && appState.isMarkdown) {
        setTimeout(() => attachTextHoverMagic(), 50);
    }
}

export async function saveCorrections() {
    // Collect Spatial Boxes
    const coordsGroup = {};
    let maxIndex = -1;
    const padding = 5;

    document.querySelectorAll('.spatial-box').forEach(box => {
        if (box.dataset.index) {
            const parsed = parseInt(box.dataset.index, 10);
            if (!isNaN(parsed)) maxIndex = Math.max(maxIndex, parsed);
        }
    });

    document.querySelectorAll('.spatial-box').forEach(box => {
        let idx = box.dataset.index;
        if (!idx) {
            maxIndex++;
            idx = maxIndex.toString();
            box.dataset.index = idx;
        }

        const text = (box.dataset.jpText || '').trim();
        const t = parseFloat(box.style.top);
        const l = parseFloat(box.style.left);
        const h = parseFloat(box.style.height);
        const w = parseFloat(box.style.width);

        const ymin = Math.max(0, Math.round(t * 10) + padding);
        const xmin = Math.max(0, Math.round(l * 10) + padding);
        const ymax = Math.min(1000, Math.round((t + h) * 10) - padding);
        const xmax = Math.min(1000, Math.round((l + w) * 10) - padding);

        if (!coordsGroup[idx]) coordsGroup[idx] = { text, boxes: [] };
        coordsGroup[idx].boxes.push([ymin, xmin, ymax, xmax]);
        if (text) coordsGroup[idx].text = text;
    });

    const newCoords = Object.values(coordsGroup);

    const payload = {
        mag: dom.magSelect.value,
        page: parseInt(dom.pageInput.value, 10),
        jp: document.getElementById('jp-edit').value,
        en: document.getElementById('en-edit').value,
        sum: document.getElementById('sum-edit').value,
        meta: document.getElementById('meta-edit').value,
        coords: newCoords,
    };
    const btn = document.getElementById('save-btn');
    btn.innerText = 'Saving...';

    try {
        const res = await apiSaveText(payload);
        if (res.ok) {
            btn.innerText = '✅ Saved!';
            setTimeout(() => (btn.innerText = '💾 Save'), 2000);

            if (appState.currentRawData) {
                appState.currentRawData.jp = payload.jp;
                appState.currentRawData.en = payload.en;
                appState.currentRawData.sum = payload.sum;
                appState.currentRawData.raw_meta = payload.meta;
                appState.currentRawData.coordinates = payload.coords;
                appState.currentRawData.metadata = parseMetadataText(payload.meta).fields;
                renderMetadata(appState.currentRawData.metadata, payload.page, payload.mag);
            }
        } else {
            btn.innerText = '❌ Error';
            setTimeout(() => (btn.innerText = '💾 Save'), 2000);
        }
    } catch (err) {
        btn.innerText = '❌ Error';
        setTimeout(() => (btn.innerText = '💾 Save'), 2000);
    }
}

// --- Advanced ToastUI Editors ---
export function ensureContentEditor() {
    if (appState.contentEditor) return;
    appState.contentEditor = new toastui.Editor({
        el: document.getElementById('editor-modal-host'),
        height: '400px',
        initialEditType: 'wysiwyg',
        hideModeSwitch: true,
        usageStatistics: false,
        customHTMLRenderer: {
            softbreak() {
                return { type: 'text', content: ' ' };
            },
        },
        previewStyle: 'vertical',
        toolbarItems: [
            ['heading', 'bold', 'italic', 'strike'],
            ['hr', 'quote'],
            ['ul', 'ol', 'task'],
            ['table', 'link'],
        ],
    });
    syncContentEditorTheme();
}

export function syncContentEditorHeight() {
    if (!appState.contentEditor) return;
    const host = document.getElementById('editor-modal-host');
    if (!host) return;
    const nextHeight = Math.max(260, Math.floor(host.clientHeight || 0));
    if (typeof appState.contentEditor.setHeight === 'function') {
        appState.contentEditor.setHeight(`${nextHeight}px`);
    }
}

export function setContentEditorMode(mode) {
    appState.contentEditorMode = mode;
    document.getElementById('editor-mode-rich').classList.toggle('active', mode === 'wysiwyg');
    document.getElementById('editor-mode-markdown').classList.toggle('active', mode === 'markdown');
    document.getElementById('editor-mode-split').classList.toggle('active', mode === 'split');

    if (!appState.contentEditor) return;

    if (mode === 'wysiwyg') {
        appState.contentEditor.changePreviewStyle('tab');
        appState.contentEditor.changeMode('wysiwyg', true);
    } else if (mode === 'markdown') {
        appState.contentEditor.changePreviewStyle('tab');
        appState.contentEditor.changeMode('markdown', true);
    } else if (mode === 'split') {
        appState.contentEditor.changePreviewStyle('vertical');
        appState.contentEditor.changeMode('markdown', true);
    }
    setTimeout(() => syncContentEditorHeight(), 0);
}

export function syncContentEditorTheme() {
    const editorRoot = document.querySelector('#editor-modal-host .toastui-editor-defaultUI');
    if (!editorRoot) return;
    editorRoot.classList.toggle(
        'toastui-editor-dark',
        !document.body.classList.contains('light-mode')
    );
}

export function openContentEditor(fieldKey) {
    if (!appState.isEditing || !CONTENT_EDITOR_FIELDS[fieldKey]) return;

    appState.activeContentEditorKey = fieldKey;
    openDialog('editor-modal-overlay', { onRequestClose: () => closeContentEditor() });
    ensureContentEditor();

    const field = CONTENT_EDITOR_FIELDS[fieldKey];
    document.getElementById('editor-modal-title').innerText = field.title;
    document.getElementById('editor-modal-subtitle').innerText = field.subtitle;
    appState.contentEditor.setMarkdown(
        document.getElementById(field.textareaId).value || '',
        false
    );

    syncContentEditorHeight();
    syncContentEditorTheme();
}

export function closeContentEditor(e) {
    if (e && e.target.id !== 'editor-modal-overlay' && !e.target.classList.contains('close-modal')) {
        return;
    }
    closeDialog('editor-modal-overlay');
    appState.activeContentEditorKey = null;
}

export function applyContentEditor() {
    if (!appState.contentEditor || !appState.activeContentEditorKey) return;
    const field = CONTENT_EDITOR_FIELDS[appState.activeContentEditorKey];
    document.getElementById(field.textareaId).value = appState.contentEditor
        .getMarkdown()
        .trimEnd();
    updateBlockParityWarning();
    closeContentEditor();
}

// --- Metadata Editor Logic ---
export function createEmptyMetadataFields() {
    return Object.fromEntries(METADATA_FIELDS.map(field => [field.key, '']));
}

export function parseMetadataText(rawText = '') {
    const fields = createEmptyMetadataFields();
    const extraLines = [];
    rawText
        .replace(/\r\n/g, '\n')
        .split('\n')
        .forEach(line => {
            if (!line) {
                extraLines.push(line);
                return;
            }
            const separatorIndex = line.indexOf(':');
            if (separatorIndex === -1) {
                extraLines.push(line);
                return;
            }
            const rawKey = line.slice(0, separatorIndex).trim().toLowerCase();
            const mappedKey = METADATA_KEY_MAP[rawKey];
            if (!mappedKey) {
                extraLines.push(line);
                return;
            }
            fields[mappedKey] = line.slice(separatorIndex + 1).trim();
        });
    return { fields, extraLines: extraLines.join('\n').trimEnd() };
}

export function serializeMetadataText(fields, extraLines = '') {
    const lines = [];
    METADATA_FIELDS.forEach(({ key, label }) => {
        const value = (fields[key] || '').trim();
        if (value) lines.push(`${label}: ${value}`);
    });
    const rawExtras = extraLines.replace(/\r\n/g, '\n').trimEnd();
    if (rawExtras) {
        if (lines.length) lines.push('');
        lines.push(rawExtras);
    }
    return lines.join('\n');
}

export function updateMetadataSummary() {
    const summaryEl = document.getElementById('meta-edit-summary');
    const previewEl = document.getElementById('meta-edit-preview');
    const rawText = document.getElementById('meta-edit').value || '';
    const { fields, extraLines } = parseMetadataText(rawText);

    const populatedCount = METADATA_FIELDS.filter(({ key }) => fields[key]).length;
    const extraCount = extraLines ? extraLines.split('\n').filter(line => line.trim()).length : 0;
    const headline = [fields.name, fields.date, fields.version ? `v${fields.version}` : '']
        .filter(Boolean)
        .join(' • ');

    if (!headline && populatedCount === 0 && extraCount === 0) {
        summaryEl.innerText = 'No metadata saved yet.';
        previewEl.className = 'meta-preview-empty';
        previewEl.innerText = 'No metadata saved yet.';
        return;
    }

    const stats = [
        `${populatedCount} field${populatedCount === 1 ? '' : 's'} set`,
        extraCount ? `${extraCount} extra line${extraCount === 1 ? '' : 's'} preserved` : '',
    ]
        .filter(Boolean)
        .join(' • ');

    summaryEl.innerText = [headline, stats].filter(Boolean).join(' — ');

    const rows = METADATA_FIELDS.filter(({ key }) => fields[key]).map(
        ({ label, key }) =>
            `<tr><th scope="row">${escapeHtml(label)}</th><td>${escapeHtml(fields[key])}</td></tr>`
    );
    if (extraCount) {
        rows.push(
            `<tr><th scope="row">Additional Raw Lines</th><td>${escapeHtml(extraLines)}</td></tr>`
        );
    }
    previewEl.className = '';
    previewEl.innerHTML = `<table class="meta-preview-table"><tbody>${rows.join('')}</tbody></table>`;
}

export function renderMetadata(meta, page, filename) {
    const titleEl = document.getElementById('page-title');
    const metaEl = document.getElementById('meta-display');

    let displayTitle = meta.name || filename.split('/').pop().replace('.pdf', '');
    if (meta.issue_name) displayTitle += ` — ${meta.issue_name}`;
    titleEl.innerText = displayTitle + ' — Page ' + page;

    const metaStr = [];
    if (meta.version) {
        metaStr.push(`<b>Version</b> - <font color="FFFFFF">${escapeHtml(meta.version)}</font>`);
    }
    if (meta.date) {
        metaStr.push(`<b>Date</b> - <font color="FFFFFF">${escapeHtml(meta.date)}</font>`);
    }
    if (meta.region) {
        metaStr.push(`<b>Region</b> - <font color="FFFFFF">${escapeHtml(meta.region)}</font>`);
    }
    if (meta.translation) {
        metaStr.push(
            `<b>Translation</b> - <font color="FFFFFF">${escapeHtml(meta.translation)}</font>`
        );
    }
    if (meta.publisher) {
        metaStr.push(
            `<b>Publisher</b> - <font color="FFFFFF">${escapeHtml(meta.publisher)}</font>`
        );
    }

    const credits = [];
    if (meta.scanner) {
        const scannerUrl = safeUrl(meta.scanner_url);
        const s = scannerUrl
            ? `<a href="${escapeHtml(scannerUrl)}" target="_blank" rel="noopener noreferrer" class="scanner-link">${escapeHtml(meta.scanner)}</a>`
            : escapeHtml(meta.scanner);
        credits.push(`<b>Scanned by</b> - ${s}`);
    }
    if (meta.editor) {
        const editorUrl = safeUrl(meta.editor_url);
        const e = editorUrl
            ? `<a href="${escapeHtml(editorUrl)}" target="_blank" rel="noopener noreferrer" class="scanner-link">${escapeHtml(meta.editor)}</a>`
            : escapeHtml(meta.editor);
        credits.push(`<b>Edited by</b> - ${e}`);
    }

    let finalHtml = metaStr.join(' • ');
    if (credits.length > 0) finalHtml += (finalHtml ? '<br>' : '') + credits.join(' | ');
    if (meta.tags) {
        finalHtml += `<br><span style="color:#8ab4f8; font-size:12px; font-weight:bold;">Tags - ${escapeHtml(meta.tags)}</span>`;
    }
    if (meta.notes) {
        finalHtml += `<br><span style="color:#fde68a; font-size:11px;">Notes - ${escapeHtml(meta.notes)}</span>`;
    }

    metaEl.innerHTML = finalHtml;
}

export function openMetadataEditor() {
    if (!appState.isEditing) return;
    const { fields, extraLines } = parseMetadataText(
        document.getElementById('meta-edit').value || ''
    );
    METADATA_FIELDS.forEach(
        ({ key }) => (document.getElementById(`meta-field-${key}`).value = fields[key] || '')
    );
    document.getElementById('meta-extra-lines').value = extraLines;
    openDialog('metadata-modal-overlay', { onRequestClose: () => closeMetadataEditor() });
}

export function closeMetadataEditor(e) {
    if (
        e &&
        e.target.id !== 'metadata-modal-overlay' &&
        !e.target.classList.contains('close-modal')
    ) {
        return;
    }
    closeDialog('metadata-modal-overlay');
}

export function applyMetadataEditor() {
    const fields = createEmptyMetadataFields();
    METADATA_FIELDS.forEach(
        ({ key }) => (fields[key] = document.getElementById(`meta-field-${key}`).value || '')
    );
    document.getElementById('meta-edit').value = serializeMetadataText(
        fields,
        document.getElementById('meta-extra-lines').value || ''
    );
    updateMetadataSummary();
    closeMetadataEditor();
}

export function initEditorListeners() {
    const jpEdit = document.getElementById('jp-edit');
    const enEdit = document.getElementById('en-edit');
    if (jpEdit) jpEdit.addEventListener('input', updateBlockParityWarning);
    if (enEdit) enEdit.addEventListener('input', updateBlockParityWarning);
}
