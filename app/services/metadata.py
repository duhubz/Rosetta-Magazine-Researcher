"""
Metadata Service
Handles parsing, caching, and retrieval of magazine metadata and transcription text.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

import app.config as cfg
from app.services import state, zip_cache
from app.services.text_utils import split_pages
from app.utils import has_hidden_component, safe_name

logger = logging.getLogger(__name__)


def parse_metadata(text: str) -> dict[str, str]:
    """
    Parses a key-value text file (metadata.txt) into a dictionary.

    Args:
        text: The raw content of a metadata file.

    Returns:
        dict: Mapped metadata fields (e.g., {'name': 'Game Mag', 'version': '1.0'})
    """
    meta: dict[str, str] = {}
    mapping = {
        "magazine name": "name",
        "publisher": "publisher",
        "date": "date",
        "issue name": "issue_name",
        "scanner": "scanner",
        "scanner url": "scanner_url",
        "editor": "editor",
        "editor url": "editor_url",
        "region": "region",
        "translation": "translation",
        "tags": "tags",
        "version": "version",
        "notes": "notes",
        "pdf filename": "pdf_filename",
    }
    for line in text.splitlines():
        if ":" in line:
            key, val = line.split(":", 1)
            clean_key = key.strip().lower()
            if clean_key in mapping:
                meta[mapping[clean_key]] = val.strip()
    return meta


def get_pages_from_master(file_text: str) -> dict[int, str]:
    """
    Splits a master transcription file (_COMPLETE.txt) into individual pages.

    Format expected: [[PAGE_001]] content... [[PAGE_002]] content...

    Args:
        file_text: The full text of a _COMPLETE.txt file.

    Returns:
        dict: A mapping of {page_number: content_string}
    """
    # Delegates to the shared page-splitting helper (single source of truth).
    return split_pages(file_text)


def get_partner_zip(pdf_rel_path: str) -> Path | None:
    """
    Locates the associated ZIP file containing data for a given PDF, including
    virtual PDF paths used by text-only installs. Resolution checks the exact
    stem ZIP, the downloader's ``_Data.zip`` name, then a single ZIP in a
    non-root parent folder.

    Args:
        pdf_rel_path: The relative path to the PDF from the Magazines folder.

    Returns:
        Path or None: The path to the ZIP file if found.
    """
    data_dir = cfg.data_dir()
    pdf_path = data_dir / pdf_rel_path
    # Priority 1: Exact match (MyMag.pdf -> MyMag.zip)
    direct_zip = pdf_path.with_suffix(".zip")
    if direct_zip.exists():
        return direct_zip

    # Priority 2: The default name used by the downloader.
    default_zip = pdf_path.with_name(pdf_path.stem + "_Data.zip")
    if default_zip.exists():
        return default_zip

    # Priority 3: Single ZIP in the same folder
    if pdf_path.parent != data_dir:
        zips_in_folder = list(pdf_path.parent.glob("*.zip"))
        if len(zips_in_folder) == 1:
            return zips_in_folder[0]

    return None


def _read_zip_metadata(partner_zip: Path | None) -> dict[str, str]:
    """Read metadata from a ZIP via lightweight cache, returning {} when unavailable."""
    if not partner_zip:
        return {}
    try:
        raw_meta = zip_cache.read_raw_meta(partner_zip)
        if raw_meta:
            return parse_metadata(raw_meta)
    except Exception as e:
        logger.warning("Could not read metadata from %s: %s", partner_zip, e)
    return {}


def _load_install_metadata(pdf_path: Path, partner_zip: Path | None) -> dict[str, str]:
    """Load ZIP metadata and apply the loose metadata precedence rules."""
    meta = _read_zip_metadata(partner_zip)
    loose_meta = pdf_path.with_name(pdf_path.stem + ".metadata.txt")
    generic_meta = pdf_path.parent / "metadata.txt"
    if loose_meta.exists():
        meta.update(parse_metadata(loose_meta.read_text(encoding="utf-8", errors="ignore")))
    elif generic_meta.exists() and pdf_path.parent != cfg.data_dir():
        meta.update(parse_metadata(generic_meta.read_text(encoding="utf-8", errors="ignore")))
    return meta


def read_raw_metadata(pdf_path: Path, partner_zip: Path | None) -> str:
    """
    Returns the raw metadata.txt content for a magazine ('' when absent).

    Reads from the partner ZIP when present, otherwise from the loose
    '<stem>.metadata.txt' file next to the PDF.
    """
    if partner_zip:
        try:
            return zip_cache.read_raw_meta(partner_zip)
        except Exception as e:
            logger.warning("Could not read metadata.txt from %s: %s", partner_zip, e)
        return ""

    loose_meta = pdf_path.with_name(pdf_path.stem + ".metadata.txt")
    if loose_meta.exists():
        return loose_meta.read_text(encoding="utf-8", errors="ignore")
    return ""


def _parse_article_page(val: Any) -> int | None:
    """Parses a positive 1-based page number from an article map field."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = int(str(val).strip())
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def normalize_article_map(raw: Any) -> dict[str, Any] | None:
    """
    Normalizes a v3 or v4 (magazine_ocr) _ARTICLE_MAP.json payload into:
      {"issue_overview": str, "articles": [{"title", "category", "start_page", "end_page", "summary"}]}
    Returns None when the payload is absent or contains neither overview nor articles.
    """
    if isinstance(raw, dict):
        overview = str(raw.get("issue_overview") or raw.get("overview") or "").strip()
        raw_articles = raw.get("articles") or raw.get("sections") or raw.get("toc") or []
    elif isinstance(raw, list):
        overview = ""
        raw_articles = raw
    else:
        return None

    if not isinstance(raw_articles, list):
        raw_articles = []

    articles: list[dict[str, Any]] = []
    for entry in raw_articles:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or entry.get("name") or entry.get("headline") or "").strip()
        category = str(
            entry.get("category") or entry.get("type") or entry.get("section") or ""
        ).strip()
        summary = str(entry.get("summary") or entry.get("description") or "").strip()

        pages_field = entry.get("pages")
        start_val = (
            entry.get("start_page")
            if entry.get("start_page") is not None
            else entry.get("page_start")
        )
        if start_val is None:
            start_val = entry.get("page")
        if start_val is None and isinstance(pages_field, (list, tuple)) and pages_field:
            start_val = pages_field[0]
        start_page = _parse_article_page(start_val)
        if start_page is None:
            continue

        end_val = (
            entry.get("end_page") if entry.get("end_page") is not None else entry.get("page_end")
        )
        if end_val is None and isinstance(pages_field, (list, tuple)) and pages_field:
            end_val = pages_field[-1]
        end_page = _parse_article_page(end_val)
        if end_page is None or end_page < start_page:
            end_page = start_page

        if not title and not summary:
            continue
        articles.append(
            {
                "title": title or f"Pages {start_page}-{end_page}",
                "category": category,
                "start_page": start_page,
                "end_page": end_page,
                "summary": summary,
            }
        )

    if not overview and not articles:
        return None
    return {"issue_overview": overview, "articles": articles}


def get_article_map(pdf_path: Path, partner_zip: Path | None) -> dict[str, Any] | None:
    """
    Loads and normalizes ``<stem>_ARTICLE_MAP.json`` from a loose sidecar
    (highest priority) or the partner ZIP (via zip_cache).
    """
    loose = pdf_path.parent / f"{pdf_path.stem}_ARTICLE_MAP.json"
    if loose.exists():
        try:
            return normalize_article_map(json.loads(loose.read_text(encoding="utf-8")))
        except Exception as e:
            logger.warning("Could not parse article map %s: %s", loose, e)
            return None

    if partner_zip:
        try:
            bundle = zip_cache.get_bundle(partner_zip)
            stem_key = pdf_path.stem.lower()
            raw = bundle.article_map_by_stem.get(stem_key)
            if raw is None and len(bundle.article_map_by_stem) == 1:
                raw = next(iter(bundle.article_map_by_stem.values()))
            if raw is not None:
                return normalize_article_map(raw)
        except Exception as e:
            logger.warning("Could not read article map from %s: %s", partner_zip, e)
    return None


def load_metadata_cache() -> None:
    """
    Scans the data directory and populates the global METADATA_CACHE.
    This runs at startup and after library updates.
    """
    temp_cache: dict[str, Any] = {}
    data_dir = cfg.data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    claimed_zips: set[Path] = set()

    for pdf in data_dir.rglob("*.pdf"):
        # Skip dot-directories/files: in-flight '.temp_*' downloads and any
        # other hidden data (e.g. the search index DB) must not enter the library.
        if has_hidden_component(pdf, data_dir):
            continue
        rel_path = pdf.relative_to(data_dir).as_posix()
        partner_zip = get_partner_zip(rel_path)
        if partner_zip:
            claimed_zips.add(partner_zip.resolve())
        meta = _load_install_metadata(pdf, partner_zip)

        temp_cache[rel_path] = meta

    # ZIPs without a PDF are text-only installs keyed by their virtual PDF path.
    for zf in data_dir.rglob("*.zip"):
        if has_hidden_component(zf, data_dir) or zf.resolve() in claimed_zips:
            continue
        fallback = zf.stem.removesuffix("_Data") + ".pdf"
        meta = _read_zip_metadata(zf)
        candidate = meta.get("pdf_filename")
        if candidate:
            try:
                if "/" in candidate or "\\" in candidate:
                    raise ValueError("PDF filename contains a path separator")
                virtual_name = safe_name(candidate, fallback)
            except ValueError:
                virtual_name = fallback
        else:
            virtual_name = fallback
        virtual_path = zf.parent / virtual_name
        if virtual_path.exists():
            continue
        rel_path = virtual_path.relative_to(data_dir).as_posix()
        if rel_path in temp_cache:
            continue
        meta = _load_install_metadata(virtual_path, zf)
        meta["text_only"] = "true"
        temp_cache[rel_path] = meta

    # Atomic swap: rebinding the global is safe for concurrent readers,
    # whereas clear()+update() would expose a momentarily-empty cache.
    state.METADATA_CACHE = temp_cache


def get_text_page_count(pdf_rel_path: str) -> int:
    """Highest page number found in transcription sources (0 when none).

    Used as the reader's total_pages fallback for text-only installs
    where no PDF exists to count pages from.
    """
    pdf_path = cfg.data_dir() / pdf_rel_path
    stem = pdf_path.stem
    highest = 0
    page_pattern = re.compile(rf"^{re.escape(stem)}_p(\d+)\.txt$", re.IGNORECASE)

    master_path = pdf_path.parent / f"{stem}_COMPLETE.txt"
    if master_path.exists():
        highest = max(
            get_pages_from_master(master_path.read_text(encoding="utf-8", errors="ignore")),
            default=0,
        )
    for loose in pdf_path.parent.glob(f"{stem}_p*.txt"):
        match = page_pattern.match(loose.name)
        if match:
            highest = max(highest, int(match.group(1)))

    partner_zip = get_partner_zip(pdf_rel_path)
    if partner_zip:
        try:
            bundle = zip_cache.get_bundle(partner_zip)
            stem_key = stem.lower()
            highest = max(
                highest,
                max(bundle.complete_pages_by_stem.get(stem_key, {}), default=0),
                max(bundle.page_members_by_stem.get(stem_key, {}), default=0),
            )
        except Exception as e:
            logger.warning("Could not read transcription page count from %s: %s", partner_zip, e)
    return highest


def collect_transcription_pages(
    pdf_rel_path: str,
    page_num: int | None = None,
    *,
    use_cache: bool = True,
) -> tuple[dict[int, str], float]:
    """
    Collects transcription pages for a magazine and the newest source mtime.

    Unified source precedence (shared by both the viewer and search indexer):
    1. Loose ``<stem>_COMPLETE.txt`` master file
    2. Loose ``<stem>_pNNN.txt`` per-page files
    3. Partner ZIP ``<stem>_COMPLETE.txt`` master member
    4. Partner ZIP ``<stem>_pNNN.txt`` per-page members

    When ``page_num`` is provided, only that page is loaded and returned
    (short-circuiting without opening lower-precedence sources once found).
    Pass ``use_cache=False`` during bulk indexing to avoid thrashing the
    viewer's full-bundle LRU cache.
    """
    data_dir = cfg.data_dir()
    pdf_path = data_dir / pdf_rel_path
    stem = pdf_path.stem
    pages: dict[int, str] = {}
    mtimes: list[float] = []

    # 1. Loose Master File
    master_file = pdf_path.parent / f"{stem}_COMPLETE.txt"
    if master_file.exists():
        mtime = master_file.stat().st_mtime
        parsed = get_pages_from_master(master_file.read_text(encoding="utf-8", errors="ignore"))
        if page_num is not None:
            return ({page_num: parsed[page_num]} if page_num in parsed else {}), mtime
        return parsed, mtime

    # 2. Loose individual page files
    page_pattern = re.compile(rf"^{re.escape(stem)}_p(\d+)\.txt$", re.IGNORECASE)
    for txt in pdf_path.parent.glob(f"{stem}_p*.txt"):
        m = page_pattern.match(txt.name)
        if not m:
            continue
        p = int(m.group(1))
        mtime = txt.stat().st_mtime
        mtimes.append(mtime)
        if page_num is not None:
            if p == page_num:
                return {page_num: txt.read_text(encoding="utf-8", errors="ignore")}, mtime
        else:
            pages[p] = txt.read_text(encoding="utf-8", errors="ignore")

    # 3 & 4. Partner ZIP (Master File, then individual page files via zip_cache)
    partner_zip = get_partner_zip(pdf_rel_path)
    if partner_zip:
        try:
            mtimes.append(partner_zip.stat().st_mtime)
            if not use_cache and page_num is None:
                zip_only_pages = zip_cache.read_transcription_pages(partner_zip, stem)
                for p_num, p_text in zip_only_pages.items():
                    pages.setdefault(p_num, p_text)
            else:
                bundle = zip_cache.get_bundle(partner_zip)
                stem_key = stem.lower()
                zip_pages = bundle.complete_pages_by_stem.get(stem_key)
                if zip_pages:
                    if page_num is not None:
                        if page_num in zip_pages:
                            return {page_num: zip_pages[page_num]}, max(mtimes, default=0.0)
                    else:
                        for p_num, p_text in zip_pages.items():
                            pages.setdefault(p_num, p_text)

                page_members = bundle.page_members_by_stem.get(stem_key, {})
                if page_num is not None:
                    member = page_members.get(page_num)
                    if member:
                        return (
                            {page_num: zip_cache.read_member_text(partner_zip, member)},
                            max(mtimes, default=0.0),
                        )
                else:
                    for p_num, member in page_members.items():
                        if p_num not in pages:
                            pages[p_num] = zip_cache.read_member_text(partner_zip, member)
        except Exception as e:
            # Fall through to any loose pages already collected, recording why the ZIP failed.
            logger.warning("Could not read transcription from %s: %s", partner_zip, e)

    return pages, max(mtimes, default=0.0)


def get_transcription_source_mtime(pdf_rel_path: str) -> float:
    """Computes the newest transcription source mtime without reading file contents."""
    pdf_path = cfg.data_dir() / pdf_rel_path
    stem = pdf_path.stem
    master_file = pdf_path.parent / f"{stem}_COMPLETE.txt"
    if master_file.exists():
        return master_file.stat().st_mtime

    mtimes: list[float] = []
    page_pattern = re.compile(rf"^{re.escape(stem)}_p(\d+)\.txt$", re.IGNORECASE)
    for txt in pdf_path.parent.glob(f"{stem}_p*.txt"):
        if page_pattern.match(txt.name):
            mtimes.append(txt.stat().st_mtime)

    partner_zip = get_partner_zip(pdf_rel_path)
    if partner_zip:
        mtimes.append(partner_zip.stat().st_mtime)

    return max(mtimes, default=0.0)


def get_transcription_text(pdf_rel_path: str, page_str: str) -> str | None:
    """
    Retrieves the transcription/translation text for a specific page using the
    unified source precedence (loose files override Partner ZIP).

    Args:
        pdf_rel_path: Path to the PDF.
        page_str: Page number (usually padded, e.g., '001').

    Returns:
        str or None: The raw transcription content.
    """
    p_num = int(page_str)
    pages, _ = collect_transcription_pages(pdf_rel_path, page_num=p_num)
    return pages.get(p_num)
