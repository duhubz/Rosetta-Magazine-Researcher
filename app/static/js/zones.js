// ==========================================================================
// SPATIAL MAPPING (ZONES, MANGA MODE, HOVER MAGIC & ZONE EDITOR)
// ==========================================================================

import { appState, BLOCK_SELECTORS, dom } from './state.js';

export function toggleMangaMode() {
    appState.isMangaMode = !appState.isMangaMode;
    document.getElementById('img-container').classList.toggle('manga-mode', appState.isMangaMode);
    document.getElementById('manga-btn').classList.toggle('active', appState.isMangaMode);
}

export function toggleZones() {
    document.getElementById('img-container').classList.toggle('show-all-zones');
    document.getElementById('zones-btn').classList.toggle('active');
}

export function addResizeHandles(box) {
    ['nw', 'ne', 'sw', 'se'].forEach(dir => {
        const h = document.createElement('div');
        h.className = `resize-handle ${dir}`;
        h.dataset.dir = dir;
        box.appendChild(h);
    });
}

export function drawCoordinateBoxes(coordinatesArray) {
    const container = document.getElementById('img-container');
    if (!container) return;

    container.querySelectorAll('.spatial-box').forEach(box => box.remove());

    // Text-only installs have no page image, so spatial overlays are meaningless.
    if (appState.metadataCache[dom.magSelect.value]?.text_only === 'true') return;

    if (!coordinatesArray || !Array.isArray(coordinatesArray) || coordinatesArray.length === 0) {
        return;
    }

    const padding = 5;

    coordinatesArray.forEach((item, index) => {
        const boxesList = item.boxes || (item.box ? [item.box] : []);

        boxesList.forEach((boxCoords, partIndex) => {
            if (!Array.isArray(boxCoords) || boxCoords.length < 4) return;
            if (
                boxCoords[0] === 0 &&
                boxCoords[1] === 0 &&
                boxCoords[2] === 0 &&
                boxCoords[3] === 0
            ) {
                return;
            }

            const ymin = Math.max(0, boxCoords[0] - padding) / 10;
            const xmin = Math.max(0, boxCoords[1] - padding) / 10;
            const ymax = Math.min(1000, boxCoords[2] + padding) / 10;
            const xmax = Math.min(1000, boxCoords[3] + padding) / 10;

            const boxDiv = document.createElement('div');
            boxDiv.className = 'spatial-box';

            const heightPct = ymax - ymin;
            const widthPct = xmax - xmin;
            boxDiv.style.zIndex = Math.floor(45 - (heightPct * widthPct) / 280);

            addResizeHandles(boxDiv);

            boxDiv.style.top = `${ymin}%`;
            boxDiv.style.left = `${xmin}%`;
            boxDiv.style.height = `${ymax - ymin}%`;
            boxDiv.style.width = `${xmax - xmin}%`;

            boxDiv.dataset.jpText = (item.text || '').trim();
            boxDiv.dataset.index = index;
            boxDiv.dataset.part = partIndex;

            container.appendChild(boxDiv);
        });
    });
}

export function attachTextHoverMagic() {
    const allSpatialBoxes = Array.from(document.querySelectorAll('.spatial-box'));
    if (allSpatialBoxes.length === 0) return;

    const jpElements = Array.from(document.getElementById('jp-box').querySelectorAll(BLOCK_SELECTORS));
    const enElements = Array.from(document.getElementById('en-box').querySelectorAll(BLOCK_SELECTORS));

    function cleanString(str) {
        if (!str) return '';
        return str
            .normalize('NFKC')
            .toLowerCase()
            .replace(/[^a-z0-9\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g, '');
    }

    const jpTexts = jpElements.map(el => cleanString(el.textContent));

    function getSimilarity(s1, s2) {
        if (!s1 || !s2) return 0;
        if (s1 === s2) return 1.0;
        if (s1.includes(s2) || s2.includes(s1)) {
            const min = Math.min(s1.length, s2.length);
            const max = Math.max(s1.length, s2.length);
            return (min / max) * 0.6 + 0.4;
        }
        if (s1.length < 2 || s2.length < 2) return 0;

        const getBigrams = str => {
            const bg = [];
            for (let i = 0; i < str.length - 1; i++) bg.push(str.substring(i, i + 2));
            return bg;
        };

        const bg1 = getBigrams(s1);
        const bg2 = getBigrams(s2);

        let intersection = 0;
        const tempBg2 = [...bg2];
        for (const b of bg1) {
            const idx = tempBg2.indexOf(b);
            if (idx > -1) {
                intersection++;
                tempBg2.splice(idx, 1);
            }
        }
        return (2.0 * intersection) / (bg1.length + bg2.length);
    }

    const elementToLogicalIdx = new Array(jpTexts.length).fill(null);
    const logicalIdxToElements = new Map();

    const logicalGroups = new Map();
    allSpatialBoxes.forEach(box => {
        const idx = box.dataset.index;
        if (!logicalGroups.has(idx)) logicalGroups.set(idx, []);
        logicalGroups.get(idx).push(box);
    });

    jpTexts.forEach((jpText, elIdx) => {
        if (!jpText) return;

        let bestLogicalIdx = null;
        let bestSim = 0;
        let bestLenDiff = Infinity;
        let bestIdxDiff = Infinity;

        logicalGroups.forEach((boxes, logicalIdx) => {
            const boxText = cleanString(boxes[0].dataset.jpText);
            if (!boxText) return;

            const sim = getSimilarity(jpText, boxText);
            const lenDiff = Math.abs(jpText.length - boxText.length);
            const idxDiff = Math.abs(
                elIdx / jpTexts.length - parseInt(logicalIdx, 10) / logicalGroups.size
            );

            let isBetter = false;
            if (sim > bestSim) {
                isBetter = true;
            } else if (sim === bestSim) {
                if (lenDiff < bestLenDiff) {
                    isBetter = true;
                } else if (lenDiff === bestLenDiff && idxDiff < bestIdxDiff) {
                    isBetter = true;
                }
            }

            if (isBetter) {
                bestSim = sim;
                bestLenDiff = lenDiff;
                bestIdxDiff = idxDiff;
                bestLogicalIdx = logicalIdx;
            }
        });

        if (bestLogicalIdx !== null && bestSim > 0.15) {
            elementToLogicalIdx[elIdx] = bestLogicalIdx;
            if (!logicalIdxToElements.has(bestLogicalIdx)) {
                logicalIdxToElements.set(bestLogicalIdx, []);
            }
            logicalIdxToElements.get(bestLogicalIdx).push(elIdx);
        }
    });

    const toggleBoxHighlight = (logicalIdx, forceState) => {
        const boxes = logicalGroups.get(logicalIdx);
        if (boxes) {
            boxes.forEach(b =>
                forceState
                    ? b.classList.add('active-highlight')
                    : b.classList.remove('active-highlight')
            );
        }
    };

    jpElements.forEach((el, index) => {
        el.addEventListener('mouseenter', () =>
            toggleBoxHighlight(elementToLogicalIdx[index], true)
        );
        el.addEventListener('mouseleave', () =>
            toggleBoxHighlight(elementToLogicalIdx[index], false)
        );
    });

    enElements.forEach((el, index) => {
        el.addEventListener('mouseenter', () => {
            if (jpElements[index]) {
                jpElements[index].style.backgroundColor = 'rgba(138, 180, 248, 0.15)';
            }
            toggleBoxHighlight(elementToLogicalIdx[index], true);
        });
        el.addEventListener('mouseleave', () => {
            if (jpElements[index]) jpElements[index].style.backgroundColor = '';
            toggleBoxHighlight(elementToLogicalIdx[index], false);
        });
    });

    logicalGroups.forEach((boxes, logicalIdx) => {
        const mappedElements = logicalIdxToElements.get(logicalIdx) || [];
        if (mappedElements.length === 0) return;

        boxes.forEach(box => {
            box.tabIndex = 0;
            box.setAttribute('role', 'button');
            box.setAttribute('aria-label', 'Text region — show matching transcription');
            box.addEventListener('keydown', e => {
                if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    box.click();
                }
            });
            box.addEventListener('focus', () => toggleBoxHighlight(logicalIdx, true));
            box.addEventListener('blur', () => toggleBoxHighlight(logicalIdx, false));
            box.addEventListener('mouseenter', () => {
                toggleBoxHighlight(logicalIdx, true);
                mappedElements.forEach(elIdx => {
                    if (jpElements[elIdx]) {
                        jpElements[elIdx].style.backgroundColor = 'rgba(0, 212, 255, 0.2)';
                    }
                    if (enElements[elIdx]) {
                        enElements[elIdx].style.backgroundColor = 'rgba(0, 212, 255, 0.2)';
                    }
                });
            });

            box.addEventListener('mouseleave', () => {
                toggleBoxHighlight(logicalIdx, false);
                mappedElements.forEach(elIdx => {
                    if (jpElements[elIdx]) jpElements[elIdx].style.backgroundColor = '';
                    if (enElements[elIdx]) enElements[elIdx].style.backgroundColor = '';
                });
            });

            box.addEventListener('click', e => {
                e.preventDefault();
                if (mappedElements.length === 0) return;

                const nextLang = box.dataset.scrollTarget === 'en' ? 'jp' : 'en';
                boxes.forEach(b => (b.dataset.scrollTarget = nextLang));

                let targetEl =
                    nextLang === 'en'
                        ? enElements[mappedElements[0]]
                        : jpElements[mappedElements[0]];
                if (!targetEl) {
                    targetEl = enElements[mappedElements[0]] || jpElements[mappedElements[0]];
                }

                if (targetEl) {
                    targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    mappedElements.forEach(elIdx => {
                        if (jpElements[elIdx]) {
                            jpElements[elIdx].style.transition = 'background-color 0.3s';
                            jpElements[elIdx].style.backgroundColor =
                                nextLang === 'jp'
                                    ? 'rgba(0, 212, 255, 0.6)'
                                    : 'rgba(0, 212, 255, 0.2)';
                            setTimeout(() => (jpElements[elIdx].style.backgroundColor = ''), 1200);
                        }
                        if (enElements[elIdx]) {
                            enElements[elIdx].style.transition = 'background-color 0.3s';
                            enElements[elIdx].style.backgroundColor =
                                nextLang === 'en'
                                    ? 'rgba(0, 212, 255, 0.6)'
                                    : 'rgba(0, 212, 255, 0.2)';
                            setTimeout(() => (enElements[elIdx].style.backgroundColor = ''), 1200);
                        }
                    });
                }
            });
        });
    });

    appState.currentBoxAssignments = new Map();
    allSpatialBoxes.forEach(box => {
        const mappedElements = logicalIdxToElements.get(box.dataset.index) || [];
        if (mappedElements.length > 0) {
            appState.currentBoxAssignments.set(box, mappedElements[0]);
        }
    });
    appState.currentJpElements = jpElements;
    appState.currentEnElements = enElements;

    // Inject text for Manga Mode
    logicalGroups.forEach((boxes, logicalIdx) => {
        const mappedElements = logicalIdxToElements.get(logicalIdx) || [];
        if (mappedElements.length > 0) {
            const span = document.createElement('span');
            span.className = 'manga-text';
            span.innerText = mappedElements
                .map(idx => (enElements[idx] ? enElements[idx].innerText : ''))
                .filter(Boolean)
                .join('\n\n');

            const primaryBox = boxes.find(b => b.dataset.part === '0') || boxes[0];
            primaryBox.appendChild(span);
        }
    });
}

export function triggerSearchHighlight(termsArray) {
    if (!termsArray || termsArray.length === 0 || !appState.currentBoxAssignments) return;

    let foundBox = null;
    let foundEl = null;
    const allBoxes = document.querySelectorAll('.spatial-box');

    allBoxes.forEach(box => {
        box.classList.remove('search-pulse');
        const idx = appState.currentBoxAssignments.get(box);
        if (idx === undefined) return;

        const jpText = appState.currentJpElements[idx]?.innerText.toLowerCase() || '';
        const enText = appState.currentEnElements[idx]?.innerText.toLowerCase() || '';

        const matches = termsArray.some(term => {
            const cleanTerm = term.toLowerCase();
            return jpText.includes(cleanTerm) || enText.includes(cleanTerm);
        });

        if (matches) {
            box.classList.add('search-pulse');
            if (!foundBox) {
                foundBox = box;
                foundEl = appState.currentEnElements[idx] || appState.currentJpElements[idx];
            }
        }
    });

    if (foundBox) {
        foundBox.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
        if (foundEl) {
            foundEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
            foundEl.style.transition = 'background-color 0.3s';
            foundEl.style.backgroundColor = 'rgba(255, 82, 82, 0.3)';
            setTimeout(() => (foundEl.style.backgroundColor = ''), 2000);
        }
    }
}

export function selectZone(box) {
    if (appState.selectedZone) appState.selectedZone.classList.remove('selected-zone');
    appState.selectedZone = box;
    if (appState.selectedZone) {
        appState.selectedZone.classList.add('selected-zone');
        document.getElementById('zone-selected-tools').style.display = 'block';
        document.getElementById('zone-unselected').style.display = 'none';
        document.getElementById('zone-text-input').value =
            appState.selectedZone.dataset.jpText || '';
    } else {
        document.getElementById('zone-selected-tools').style.display = 'none';
        document.getElementById('zone-unselected').style.display = 'block';
    }
}

export function updateSelectedZoneText() {
    if (appState.selectedZone) {
        appState.selectedZone.dataset.jpText = document.getElementById('zone-text-input').value;
    }
}

export function deleteSelectedZone() {
    if (appState.selectedZone) {
        appState.selectedZone.remove();
        selectZone(null);
    }
}

export function addNewZone() {
    const boxDiv = document.createElement('div');
    boxDiv.className = 'spatial-box selected-zone';
    boxDiv.style.top = '40%';
    boxDiv.style.left = '40%';
    boxDiv.style.height = '10%';
    boxDiv.style.width = '20%';
    boxDiv.dataset.jpText = '';
    addResizeHandles(boxDiv);
    document.getElementById('img-container').appendChild(boxDiv);
    selectZone(boxDiv);
}

export function splitSelectedZone() {
    if (!appState.selectedZone) return;
    const boxDiv = document.createElement('div');
    boxDiv.className = 'spatial-box selected-zone';
    const currentTop = parseFloat(appState.selectedZone.style.top);
    const currentLeft = parseFloat(appState.selectedZone.style.left);
    boxDiv.style.top = currentTop + 5 + '%';
    boxDiv.style.left = currentLeft + 5 + '%';
    boxDiv.style.height = appState.selectedZone.style.height;
    boxDiv.style.width = appState.selectedZone.style.width;
    boxDiv.dataset.jpText = appState.selectedZone.dataset.jpText;
    if (appState.selectedZone.dataset.index) {
        boxDiv.dataset.index = appState.selectedZone.dataset.index;
    }
    addResizeHandles(boxDiv);
    document.getElementById('img-container').appendChild(boxDiv);
    selectZone(boxDiv);
}

export function initZoneListeners() {
    const zonePanel = document.getElementById('zone-editor-panel');
    const zoneHandle = document.getElementById('zone-editor-handle');
    const imgCont = document.getElementById('img-container');

    let isResizing = false;
    let isDragging = false;
    let startX = 0;
    let startY = 0;
    let startW = 0;
    let startH = 0;
    let startT = 0;
    let startL = 0;
    let resizeDir = '';
    let isDraggingPanel = false;
    let panelStartX = 0;
    let panelStartY = 0;
    let panelStartLeft = 0;
    let panelStartTop = 0;

    if (zoneHandle) {
        zoneHandle.addEventListener('mousedown', e => {
            isDraggingPanel = true;
            panelStartX = e.clientX;
            panelStartY = e.clientY;
            panelStartLeft = zonePanel.offsetLeft;
            panelStartTop = zonePanel.offsetTop;
            e.preventDefault();
        });
    }

    imgCont.addEventListener('mousedown', e => {
        if (!appState.isZoneEditMode) return;
        if (e.target.closest('#zone-editor-panel')) return;

        if (e.target.classList.contains('resize-handle')) {
            isResizing = true;
            resizeDir = e.target.dataset.dir;
            selectZone(e.target.parentElement);
            startW = parseFloat(appState.selectedZone.style.width);
            startH = parseFloat(appState.selectedZone.style.height);
            startT = parseFloat(appState.selectedZone.style.top);
            startL = parseFloat(appState.selectedZone.style.left);
            startX = e.clientX;
            startY = e.clientY;
            e.stopPropagation();
        } else if (e.target.classList.contains('spatial-box')) {
            isDragging = true;
            selectZone(e.target);
            startT = parseFloat(appState.selectedZone.style.top);
            startL = parseFloat(appState.selectedZone.style.left);
            startX = e.clientX;
            startY = e.clientY;
            e.stopPropagation();
        } else {
            selectZone(null);
        }
    });

    window.addEventListener('mousemove', e => {
        if (isDraggingPanel) {
            zonePanel.style.left = panelStartLeft + e.clientX - panelStartX + 'px';
            zonePanel.style.top = panelStartTop + e.clientY - panelStartY + 'px';
            return;
        }
        if (!appState.isZoneEditMode || !appState.selectedZone || (!isResizing && !isDragging)) {
            return;
        }

        const rect = imgCont.getBoundingClientRect();
        const dx = ((e.clientX - startX) / rect.width) * 100;
        const dy = ((e.clientY - startY) / rect.height) * 100;

        if (isResizing) {
            let newW = startW;
            let newH = startH;
            let newL = startL;
            let newT = startT;
            if (resizeDir.includes('e')) newW = startW + dx;
            if (resizeDir.includes('s')) newH = startH + dy;
            if (resizeDir.includes('w')) {
                newL = startL + dx;
                newW = startW - dx;
            }
            if (resizeDir.includes('n')) {
                newT = startT + dy;
                newH = startH - dy;
            }
            if (newW > 1) {
                appState.selectedZone.style.width = newW + '%';
                if (resizeDir.includes('w')) appState.selectedZone.style.left = newL + '%';
            }
            if (newH > 1) {
                appState.selectedZone.style.height = newH + '%';
                if (resizeDir.includes('n')) appState.selectedZone.style.top = newT + '%';
            }
        } else if (isDragging) {
            appState.selectedZone.style.left = startL + dx + '%';
            appState.selectedZone.style.top = startT + dy + '%';
        }
    });

    window.addEventListener('mouseup', () => {
        isDraggingPanel = false;
        isResizing = false;
        isDragging = false;
        resizeDir = '';
        if (zoneHandle) zoneHandle.style.cursor = 'grab';
    });
}
