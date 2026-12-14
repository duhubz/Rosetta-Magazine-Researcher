// ==========================================================================
// ACCESSIBLE DIALOGS, ROVING TABINDEX, CONFIRM & HELP MODAL
// ==========================================================================

/* global DOMPurify, marked */

import { appState } from './state.js';

export function dialogFocusables(overlay) {
    return Array.from(
        overlay.querySelectorAll(
            'a[href], button, textarea, input, select, [tabindex]:not([tabindex="-1"])'
        )
    ).filter(el => !el.disabled && el.getClientRects().length > 0);
}

export function openDialog(
    overlayId,
    { initialFocus = null, allowEscape = true, onRequestClose = null } = {}
) {
    const overlay = document.getElementById(overlayId);
    if (!overlay) return;
    if (appState.dialogStack.some(d => d.overlay === overlay)) {
        overlay.style.display = 'flex';
        return;
    }
    appState.dialogStack.push({
        overlay,
        previousFocus: document.activeElement,
        allowEscape,
        onRequestClose: onRequestClose || (() => closeDialog(overlayId)),
    });
    overlay.style.display = 'flex';
    // Focus after paint so display:flex has taken effect.
    setTimeout(() => {
        const target =
            (initialFocus && document.getElementById(initialFocus)) ||
            dialogFocusables(overlay)[0];
        if (target) target.focus();
    }, 0);
}

export function closeDialog(overlayId) {
    const overlay = document.getElementById(overlayId);
    if (!overlay) return;
    overlay.style.display = 'none';
    const idx = appState.dialogStack.findIndex(d => d.overlay === overlay);
    if (idx === -1) return;
    const [entry] = appState.dialogStack.splice(idx, 1);
    // Restore focus only if this was the topmost dialog and the opener still exists.
    if (
        idx === appState.dialogStack.length &&
        entry.previousFocus &&
        entry.previousFocus.isConnected
    ) {
        try {
            entry.previousFocus.focus();
        } catch (err) {
            console.debug('focus restore failed:', err);
        }
    }
}

export function initDialogListeners() {
    // One permanent listener handles Escape + Tab trapping for the top dialog.
    // Attached at document level so the trap still works if focus was lost to
    // <body> (e.g. after innerHTML replaced the focused button).
    document.addEventListener('keydown', e => {
        if (appState.dialogStack.length === 0) return;
        const top = appState.dialogStack[appState.dialogStack.length - 1];
        if (e.key === 'Escape') {
            if (!top.allowEscape) return;
            e.preventDefault();
            e.stopPropagation();
            top.onRequestClose();
            return;
        }
        if (e.key !== 'Tab') return;
        const focusables = dialogFocusables(top.overlay);
        if (focusables.length === 0) {
            e.preventDefault();
            return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (!top.overlay.contains(active)) {
            e.preventDefault();
            first.focus();
            return;
        }
        if (e.shiftKey && active === first) {
            e.preventDefault();
            last.focus();
        } else if (!e.shiftKey && active === last) {
            e.preventDefault();
            first.focus();
        }
    });
}

// --- Roving Tabindex (keyboard-navigable lists/grids) ---
export function setRovingTabStops(container, selector) {
    const items = Array.from(container.querySelectorAll(selector));
    items.forEach((el, i) => {
        el.tabIndex = i === 0 ? 0 : -1;
    });
}

export function gridColumnCount(container) {
    const cols = getComputedStyle(container).gridTemplateColumns;
    return cols && cols !== 'none' ? cols.split(' ').length : 1;
}

export function initRovingContainer(containerId, selector, { grid = false } = {}) {
    const container = document.getElementById(containerId);
    if (!container) return;

    // Clicking/focusing an item makes it the container's Tab stop.
    container.addEventListener('focusin', e => {
        const item = e.target.closest(selector);
        if (!item || !container.contains(item)) return;
        container.querySelectorAll(selector).forEach(el => {
            el.tabIndex = el === item ? 0 : -1;
        });
    });

    container.addEventListener('keydown', e => {
        const item = e.target.closest(selector);
        if (!item) return;
        const items = Array.from(container.querySelectorAll(selector));
        const idx = items.indexOf(item);
        if (idx === -1) return;

        let next = null;
        const cols = grid ? gridColumnCount(container) : 1;
        switch (e.key) {
            case 'ArrowRight':
                next = idx + 1;
                break;
            case 'ArrowLeft':
                next = idx - 1;
                break;
            case 'ArrowDown':
                next = grid ? idx + cols : idx + 1;
                break;
            case 'ArrowUp':
                next = grid ? idx - cols : idx - 1;
                break;
            case 'Home':
                next = 0;
                break;
            case 'End':
                next = items.length - 1;
                break;
            case 'Enter':
            case ' ':
                // Activate non-native buttons (role="button" divs).
                if (item.tagName !== 'BUTTON') {
                    e.preventDefault();
                    item.click();
                }
                return;
            default:
                return;
        }
        // Handled key: don't let it bubble to the global shortcuts listener.
        e.preventDefault();
        e.stopPropagation();
        if (next === null || next < 0 || next >= items.length) return;
        items[next].focus();
    });
}

// --- Confirm Modal ---
export function openConfirmModal({
    title,
    message,
    confirmLabel = 'Confirm',
    tone = 'primary',
    onConfirm,
    showCancel = true,
}) {
    appState.pendingConfirmAction = onConfirm || null;
    document.getElementById('confirm-modal-title').innerText = title || 'Confirm Action';
    document.getElementById('confirm-modal-message').innerText = message || '';

    const confirmBtn = document.getElementById('confirm-modal-confirm');
    confirmBtn.innerText = confirmLabel;
    confirmBtn.className = `modal-btn ${tone === 'danger' ? 'danger' : 'primary'}`;

    const cancelButton = document.querySelector('#confirm-modal-overlay .modal-btn.secondary');
    const xButton = document.querySelector('#confirm-modal-overlay .close-modal');

    if (showCancel) {
        cancelButton.style.display = 'inline-block';
        xButton.style.display = 'block';
        document.getElementById('confirm-modal-overlay').onclick = closeConfirmModal;
    } else {
        cancelButton.style.display = 'none';
        xButton.style.display = 'none';
        document.getElementById('confirm-modal-overlay').onclick = null;
    }
    openDialog('confirm-modal-overlay', {
        initialFocus: 'confirm-modal-confirm',
        allowEscape: showCancel,
        onRequestClose: () => closeConfirmModal(),
    });
}

export function closeConfirmModal(e) {
    if (e && e.target.id !== 'confirm-modal-overlay' && !e.target.classList.contains('close-modal')) {
        return;
    }
    closeDialog('confirm-modal-overlay');
    appState.pendingConfirmAction = null;
}

export async function applyConfirmModal() {
    const action = appState.pendingConfirmAction;
    closeDialog('confirm-modal-overlay');
    appState.pendingConfirmAction = null;
    if (typeof action === 'function') await action();
}

// --- Help Modal & AI Disclaimer ---
export const HELP_MARKDOWN = `
## Rosetta Magazine Researcher
**Author:** Dustin Hubbard (Hubz) <https://www.gamingalexandria.com>

## 🍺 Support the Project

If this tool saved you some time and you'd like to support the project, feel free to buy me a beer! Translations and transcriptions cost money to generate so any support is greatly appreciated.

[![Buy me a beer](https://img.shields.io/badge/Buy_Me_A_Beer-f39c12?style=for-the-badge&logo=unapp&logoColor=white)](https://paypal.me/dustinhubbard1)

**Other ways to support:**
* **Venmo:** [@Dustin-Hubbard-26](https://venmo.com/Dustin-Hubbard-26)
* **PayPal:** [Donate via PayPal](https://paypal.me/dustinhubbard1)

Welcome to the Rosetta Magazine Researcher! A fully offline-capable archive viewer with smart search, text formatting, and community catalogs to download magazines along with translations and transcriptions. Designed to seamlessly read scanned PDFs alongside transcribed text, translations, and rich metadata. 

## Notice on AI Translations
Transcriptions & translations in this program are generated by various Artificial Intelligence models. AIs can and do "hallucinate," miss cultural nuances, mistranslate, or transcribe incorrectly. Please do not rely on this for 100% academic or historical accuracy. Its main goal is to provide assistance in the research process, with the intent that specific excerpts should be validated by professional translators.
- **Contribute:** If you spot errors, use the **✏️ Edit** button. If you fix an entire issue, consider sharing your corrections with the Discord community.

---

## 🚀 Getting Started
Use the **Library** to download new issues, or the **Search** tab to find specific content inside your downloaded magazines.

**To safely close the application**, simply close your browser tab! The background server notices and shuts itself down about 20 seconds later. As long as the app is open in any tab — even one in the background — the server keeps running.

**Automatic Update Check:** Once a day, the app checks GitHub for a newer release. If one exists, a banner appears with **Download**, **Remind me later** (snoozes it for 24 hours), and **Skip this version** buttons. You can disable the check entirely by setting \`security.update_check_enabled: false\` in \`config.yaml\`.

---

## 🎮 Viewer Controls & Interactive Reading
Rosetta features a fully interactive spatial mapping engine. If an issue includes a coordinates JSON file, the text in the sidebar is linked directly to the scan.

- **Interactive Hovering:** Move your mouse over a translation in the sidebar to see the exact transcribed text light up in cyan on the scan. 
- **Reverse Lookup (Click-to-Scroll):** Click any cyan box on the magazine image to automatically scroll the sidebar to the translation. Clicking again toggles between the translation and transcription.
- **💬 Manga Mode:** Paints over the original transcribed text and injects translations directly onto the page for a professional "scanlation" experience.
- **👁️ Zones Toggle:** See a "heat map" of exactly where the AI detected text on the page.
- **Native Zoom & Pan:** Use the **🔍+** and **🔍-** buttons, or hold **Ctrl + Mouse Wheel** to zoom toward your cursor. You can also type an exact percentage (30–500%) into the zoom box in the toolbar and press **Enter**, or press **Ctrl + 0** to reset to 100%. The scan automatically re-renders at higher zoom levels so it stays sharp instead of getting blurry.
- **⊞ Page Grid:** Click the **⊞** button next to the page arrows to open a thumbnail grid of every page — click any thumbnail to jump straight to that page. Fully keyboard navigable (arrow keys + Enter).
- **📑 Articles / TOC:** When an issue includes an \`_ARTICLE_MAP.json\` table of contents, a collapsible **Articles / TOC** panel appears in the text sidebar and the Page Grid so you can jump directly to any article's start page.
- **Formatting:** Click the **MD** button to toggle between formatted markdown and raw text.
- **Font Size & Theme:** Use the slider at the bottom to adjust text size, and the ☀️ button to switch between Dark and Light mode.
- **Bookmarks:** Click the ⭐ button to save your current page. You can add custom tags to your bookmarks to easily filter them in the Bookmarks sidebar tab!
- **Customizable Toolbar:** Grab the dotted handle (**⋮⋮**) on any section of the bottom toolbar to drag and reorder the controls to your liking. Your custom layout is saved automatically!
- **Everything Remembers:** Your theme, font size, zoom level, toolbar layout, and last-read page are all saved automatically — the app reopens right where you left off.

---

### 🔍 Search & Library Tips
- **Advanced Search:** Use quotes for exact phrases (\`"action packed"\`), a minus sign to exclude words (\`-boring\`), or asterisks for wildcards (\`translat*\`). Japanese / CJK queries automatically support substring matching across multi-character terms and short 1–2 character tokens.
- **Filter by Section:** Use the checkboxes in the sidebar to search *only* the checked sections (e.g., summaries or translations) — matching snippets are strictly scoped to the selected sections.
- **Spatial Highlights:** When you click a search result, the app auto-scrolls the PDF to the exact location of the word and flashes a **red box** over the text.
- **Library Filters & Management:** Filter directly by publisher, media type, tags, languages, or date range even without entering a magazine name, or click **✕ Clear Filters** to reset. You can **Uninstall** downloaded issues to save hard drive space, or use **🔄 Update All** to queue updates with bounded concurrency, live progress, and Cancel support.
- **📄 Text Only Downloads:** Save disk space by downloading just the transcriptions & translations without the large PDF scan — individually or in bulk via **📄 Download All Text** / **Download Filtered Text** (with Cancel). Text-only issues show a **📄 Text Only** badge in your library, and the reader lets you click **⬇️ Download Full Version (PDF)** in place to fetch scanned pages without leaving the page.
- **Adult Content:** In the library, magazines tagged as 18+/NSFW are hidden by default. Check the "18+ Content" box to include mature content in your library view.

### Advanced Date Searching
The Search tab has a very smart date filter. You don't need exact days!
- Type \`1999\` to search the entire year.
- Type \`1999/10\` or \`10-1999\` to search a specific month.
- Type \`10-31-99\` or \`1999-10-31\` for a specific day.

---

### ⌨️ Keyboard Shortcuts
| Group | Shortcut | Action |
| --- | --- | --- |
| Reading | \`← / →\` | Previous / next page |
| Reading | \`Page Up / Page Down\` | Scroll the text panel |
| Reading | \`Ctrl/Cmd + + / -\` | Zoom the scan in / out |
| Reading | \`Ctrl/Cmd + 0\` | Reset zoom to 100% |
| Reading | \`Ctrl/Cmd + Mouse Wheel\` | Zoom toward the cursor |
| Reading | \`Enter / Space\` (on a highlighted zone) | Jump to that zone's text |
| Lists & grids | \`← → ↑ ↓\` | Move between items |
| Lists & grids | \`Home / End\` | First / last item |
| Lists & grids | \`Enter / Space\` | Open the selected item |
| Dialogs | \`Escape\` | Close the top dialog |
| Dialogs | \`Tab / Shift+Tab\` | Cycle focus inside the dialog |
| General | \`?\` | Open this help window |

### ♿ Accessibility
The entire app can be driven from the keyboard: the library grid, search results, and page-thumbnail grid all support arrow-key navigation, every dialog traps focus and closes with **Escape**, and screen readers receive live announcements for search results and download progress.

---

## 🛠️ Editing
Click the **✏️ Edit** button in the toolbar to begin improving a page. If you prefer to edit files manually on your computer (instead of using the Editor), navigate to the **Magazines** subfolder and edit the txt file of the magazine with your text editor of choice.

### 📝 Content Editing
- **Sections & Parity Check:** Each page has **Transcription** (Original), **Translation**, and **Summary** you can quickly edit. Edit Mode also displays a live **JP/EN block-count parity warning** badge whenever your original and translation paragraph counts differ so you can catch misaligned edits before saving.
- **Visual Editor:** Click the **Open Editor** button on any section for a full-screen Markdown experience with a live preview side-by-side of that section.
- **Markdown:** Supports tables, bolding, and lists. Ensure the **MD** button is enabled (Default behavior) to see the final formatted result.
- **Magazine Metadata:** Click **Edit Metadata** at the bottom of the content area to update searchable fields (Publisher, Date, Tags) or add Scanner/Editor credits and URLs.

---

### ⚙️ Magazine Metadata
Metadata applies to the *entire* magazine. It's main use case is to improve searchability as things in it such as publisher, date, and subject tags are used by the search engine. The file is optional, if it doesn't exist, the app will simply use the magazine's folder name as its title and leave all other metadata fields blank.

Schema (metadata.txt)
This file sits on your local hard drive next to the PDF (or inside its \`.zip\`). All the fields are optional.
\`\`\`text
Magazine Name: Game Magazine
Publisher: Nintendo
Date: 1992-10-01
Issue Name: Volume 1
Region: Japan
Translation: English
Version: 1.1
Tags: action, nes, mario
Scanner: John Doe
Scanner URL: www.whatever.com
Editor: Billy Bob
Editor URL: www.whatever.com
Notes: Missing pages 12-14.
\`\`\`

---

### 🎨 Spatial Box Manipulation
Transcriptions/Translations downloaded from the Library often come with a coordinates JSON file that maps the exact location of each line of text on the original magazine scan. If you find any misalignments, you can edit these boxes directly in the app!

- **Resize/Move:** Click a box to select it, then drag the edges to resize or move it.
- **Split Box:** Creates a new box directly below the current one. This is useful when a text string or block is spread across multiple areas on the page. Simply draw the new box over the next area of text and both boxes will highlight when clicked or hovered over in the viewer.
- **Delete Box:** Click an existing box and then click the delete button.
- **Add Box:** Click the Add New Box button and copy/paste the proper transcription text into it in order to link it.

---

### 📁 Adding Local Magazines
You do not have to use the Cloud Library! You can easily add your own personal PDFs to the viewer.
The app reads magazines from its **\`Magazines\`** subfolder.

1. Open the **Magazines** subfolder located in the application folder.
2. Create a new folder for your magazine (e.g., My Custom Mag).
3. Drop your .pdf file inside that new folder.
4. Drop the .txt or .zip file containing the transcription and/or a metadata.txt into that same folder! (As long as it's the only ZIP in the folder, or shares the exact same name as the PDF, the app will automatically link them).
5. Restart the app (or just refresh the page), and it will automatically appear in your Search dropdown!

---

### 📚 The Library Catalog (catalog.json)
While \`metadata.txt\` handles your local files, the Library tab populates its list of downloadable magazines using a master \`catalog.json\` file. 

**Official Automatic Updates:**
When you open the Library, the app automatically fetches the latest official catalog from the web. If an official magazine receives a new translation or fix, the app compares the cloud version to your local file and displays an **🔄 Update Available** badge! If you are offline, it safely falls back to reading your local \`catalog.json\` file.

**Adding Custom Catalogs:**
You can also add third-party magazine lists created by the community! 
1. Create a folder named **\`Catalogs\`** in the same folder as this application.
2. Place any community \`.json\` catalog files inside it. 
3. The app will automatically merge them into your Library!

---

## ⚙️ Configuration (config.yaml)
You can customize the app by placing a config.yaml file next to the application (or executable). If the file is missing, sensible defaults are used. All paths are relative to the app root.

---

### License (AGPLv3)
Copyright (c) 2026 Gaming Alexandria LLC.
This program is free software: you can redistribute it and/or modify it under the terms of the **GNU Affero General Public License** as published by the Free Software Foundation.
`;

export function toggleHelp(forceOpen = false, scrollToShortcuts = false) {
    const overlay = document.getElementById('help-overlay');
    if (overlay.style.display === 'flex' && !forceOpen) {
        closeHelp();
    } else {
        document.getElementById('help-content').innerHTML = DOMPurify.sanitize(
            marked.parse(HELP_MARKDOWN)
        );
        openDialog('help-overlay', { onRequestClose: () => closeHelp() });
        if (scrollToShortcuts) {
            const shortcutsHeading = Array.from(document.querySelectorAll('#help-content h3')).find(
                heading => heading.textContent.includes('Keyboard Shortcuts')
            );
            if (shortcutsHeading) shortcutsHeading.scrollIntoView();
        }
    }
}

export function closeHelp(e) {
    if (e && e.target.id !== 'help-overlay' && !e.target.classList.contains('close-modal')) return;
    closeDialog('help-overlay');
}

export function showAIDisclaimer() {
    if (localStorage.getItem('seenAIDisclaimer') || appState.disclaimerDisplayed) return;

    appState.disclaimerDisplayed = true;
    openConfirmModal({
        title: 'AI Notice',
        message:
            'Transcriptions & translations in this program are generated by various Artificial Intelligence models. AIs can and do "hallucinate," miss cultural nuances, mistranslate, or transcribe incorrectly. Please do not rely on this for 100% academic or historical accuracy. Its main goal is to provide assistance in the research process, with the intent that specific excerpts should be validated by professional translators.',
        confirmLabel: 'I Understand',
        showCancel: false,
        onConfirm: () => {
            localStorage.setItem('seenAIDisclaimer', 'true');
        },
    });
}
