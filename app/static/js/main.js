// ==========================================================================
// ROSETTA MAGAZINE RESEARCHER - ES MODULE ENTRY POINT
// ==========================================================================

import { apiGetUpdateStatus } from './api.js';
import {
    applyConfirmModal,
    closeConfirmModal,
    closeHelp,
    initDialogListeners,
    initRovingContainer,
    showAIDisclaimer,
    toggleHelp,
} from './dialogs.js';
import {
    applyContentEditor,
    applyMetadataEditor,
    closeContentEditor,
    closeMetadataEditor,
    initEditorListeners,
    openContentEditor,
    openMetadataEditor,
    saveCorrections,
    setContentEditorMode,
    toggleEdit,
    toggleMarkdown,
} from './editor.js';
import {
    cancelBulkDownload,
    clearAllLibraryFilters,
    clearLibraryMagazineFilter,
    closeModal,
    filterLibrary,
    initLibraryListeners,
    startBulkTextDownload,
    startDownloadPoller,
    syncLibraryMagazineFilterUi,
    toggleLibrary,
    updateAllIssues,
} from './library.js';
import {
    applyBookmarkModal,
    closeBookmarkModal,
    formatSearchDate,
    handleBookmarkModalKeydown,
    initSearchListeners,
    renderBookmarks,
    showTab,
    toggleBookmark,
    toggleSidebar,
} from './search.js';
import { appState } from './state.js';
import {
    adjustImgZoom,
    changePage,
    closeThumbGrid,
    init,
    initToolbarDragAndDrop,
    initViewerListeners,
    openThumbGrid,
    restorePreferences,
    toggleSec,
    toggleTheme,
    updateFont,
} from './viewer.js';
import {
    addNewZone,
    deleteSelectedZone,
    initZoneListeners,
    splitSelectedZone,
    toggleMangaMode,
    toggleZones,
    updateSelectedZoneText,
} from './zones.js';

// Expose functions referenced by HTML inline event handlers onto window.
Object.assign(window, {
    addNewZone,
    adjustImgZoom,
    applyBookmarkModal,
    applyConfirmModal,
    applyContentEditor,
    applyMetadataEditor,
    cancelBulkDownload,
    changePage,
    clearAllLibraryFilters,
    clearLibraryMagazineFilter,
    closeBookmarkModal,
    closeConfirmModal,
    closeContentEditor,
    closeHelp,
    closeMetadataEditor,
    closeModal,
    closeThumbGrid,
    deleteSelectedZone,
    filterLibrary,
    formatSearchDate,
    handleBookmarkModalKeydown,
    openContentEditor,
    openMetadataEditor,
    openThumbGrid,
    renderBookmarks,
    saveCorrections,
    setContentEditorMode,
    showTab,
    splitSelectedZone,
    startBulkTextDownload,
    syncLibraryMagazineFilterUi,
    toggleBookmark,
    toggleEdit,
    toggleHelp,
    toggleLibrary,
    toggleMangaMode,
    toggleMarkdown,
    toggleSec,
    toggleSidebar,
    toggleTheme,
    toggleZones,
    updateAllIssues,
    updateFont,
    updateSelectedZoneText,
});

// Keyboard Shortcuts Listener
document.addEventListener('keydown', e => {
    const activeEl = document.activeElement;
    const activeTag = activeEl ? activeEl.tagName.toLowerCase() : '';
    if (
        activeTag === 'input' ||
        activeTag === 'textarea' ||
        activeTag === 'select' ||
        (activeEl && activeEl.isContentEditable) ||
        (activeEl && activeEl.closest && activeEl.closest('.toastui-editor-defaultUI'))
    ) {
        return;
    }

    if (appState.dialogStack.length > 0) return;

    if (e.key === '?' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        toggleHelp(false, true);
        return;
    }

    if (e.ctrlKey || e.metaKey) {
        if (e.key === '=' || e.key === '+') {
            e.preventDefault();
            adjustImgZoom(15);
            return;
        }
        if (e.key === '-') {
            e.preventDefault();
            adjustImgZoom(-15);
            return;
        }
        if (e.key === '0') {
            e.preventDefault();
            appState.currentImgZoom = 100;
            adjustImgZoom(0);
            return;
        }
    }

    if (e.key === 'ArrowLeft') {
        e.preventDefault();
        changePage(-1);
    } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        changePage(1);
    } else if (e.key === 'PageUp') {
        e.preventDefault();
        const mid = document.getElementById('middle');
        mid.scrollBy({ top: -(mid.clientHeight * 0.8), behavior: 'smooth' });
    } else if (e.key === 'PageDown') {
        e.preventDefault();
        const mid = document.getElementById('middle');
        mid.scrollBy({ top: mid.clientHeight * 0.8, behavior: 'smooth' });
    }
});

// --- Server Ping (heartbeat) ---
let pingFailureCount = 0;

const TAB_ID =
    window.crypto && crypto.randomUUID
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2)}`;

function showServerDownBanner() {
    if (document.getElementById('server-down-banner')) return;
    const banner = document.createElement('div');
    banner.id = 'server-down-banner';
    banner.setAttribute('role', 'alert');
    banner.style.cssText =
        'position:fixed; top:0; left:0; right:0; z-index:99999; background:#dc3545; color:#fff; text-align:center; padding:10px 16px; font-weight:bold; font-family:sans-serif;';
    banner.textContent = '⚠️ The server has shut down. Please relaunch the app to continue.';
    document.body.prepend(banner);
}

async function sendPing() {
    try {
        const res = await fetch(`/api/ping?tab=${TAB_ID}`);
        if (!res.ok) throw new Error(`ping status ${res.status}`);
        pingFailureCount = 0;
        const banner = document.getElementById('server-down-banner');
        if (banner) banner.remove();
    } catch (err) {
        pingFailureCount++;
        if (pingFailureCount >= 3) showServerDownBanner();
    }
}

setInterval(sendPing, 5000);

document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') sendPing();
});

window.addEventListener('pagehide', () => {
    if (navigator.sendBeacon) navigator.sendBeacon(`/api/ping?tab=${TAB_ID}&closing=1`);
});

window.addEventListener('pageshow', () => sendPing());

// --- Update Banner ---
function showUpdateBanner(data) {
    if (document.getElementById('update-banner')) return;
    const banner = document.createElement('div');
    banner.id = 'update-banner';
    banner.setAttribute('role', 'status');
    banner.style.cssText =
        'position:fixed; top:0; left:0; right:0; z-index:99998; background:#163b63; color:#fff; text-align:center; padding:10px 16px; font-family:sans-serif;';

    const message = document.createElement('span');
    message.textContent = `Update available: ${data.latest_version} (you have ${data.current_version})`;
    banner.appendChild(message);

    const download = document.createElement('button');
    download.textContent = 'Download';
    download.style.marginLeft = '16px';
    download.addEventListener('click', () => window.open(data.download_url, '_blank', 'noopener'));
    banner.appendChild(download);

    const remind = document.createElement('button');
    remind.textContent = 'Remind me later';
    remind.style.marginLeft = '8px';
    remind.addEventListener('click', () => {
        localStorage.setItem('updateRemindAfter', String(Date.now() + 24 * 60 * 60 * 1000));
        banner.remove();
    });
    banner.appendChild(remind);

    const skip = document.createElement('button');
    skip.textContent = 'Skip this version';
    skip.style.marginLeft = '8px';
    skip.addEventListener('click', () => {
        localStorage.setItem('updateSkipVersion', data.latest_version);
        banner.remove();
    });
    banner.appendChild(skip);
    document.body.prepend(banner);
}

async function checkForUpdateBanner() {
    try {
        const data = await apiGetUpdateStatus();
        if (!data.update_available) return;
        if (localStorage.getItem('updateSkipVersion') === data.latest_version) return;
        const remindAfter = parseInt(localStorage.getItem('updateRemindAfter') || '0', 10);
        if (Date.now() < remindAfter) return;
        showUpdateBanner(data);
    } catch (err) {
        console.debug('Could not check for updates:', err);
    }
}

// ==========================================
// --- RUN AT STARTUP ---
// ==========================================
initRovingContainer('lib-grid', '.lib-card', { grid: true });
initRovingContainer('lib-mag-list', '.mag-list-item');
initRovingContainer('search-results', '.result-item-main');
initRovingContainer('thumb-grid', '.thumb-tile', { grid: true });

initDialogListeners();
initZoneListeners();
initEditorListeners();
initSearchListeners();
initViewerListeners();
initLibraryListeners();

initToolbarDragAndDrop();
restorePreferences();
init(true);
showAIDisclaimer();
startDownloadPoller();
setTimeout(checkForUpdateBanner, 3000);
