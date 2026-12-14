"""
ZIP Content Cache
Thread-safe, mtime-keyed LRU cache of parsed partner ZIP contents
(metadata, _COMPLETE.txt pages, _pNNN.txt member names/texts,
_COORDINATES.json lookup, and _ARTICLE_MAP.json).

Eliminates repeated ZIP opens and full-issue text/JSON parsing on every
/api/text page turn while immediately invalidating on file mtime changes
or explicit eviction (/api/save, /api/uninstall, completed downloads).
"""

import collections
import json
import logging
import re
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import app.config as cfg
from app.services import zip_utils
from app.services.text_utils import split_pages

logger = logging.getLogger(__name__)

MAX_CACHED_ZIPS = 8


def _max_size() -> int:
    return max(1, cfg.zip_cache_max_entries())


_PAGE_MEMBER_RE = re.compile(r"^(.+)_p(\d+)\.txt$", re.IGNORECASE)


@dataclass
class ZipBundle:
    """Parsed contents of one partner ZIP at a specific ``st_mtime_ns``."""

    mtime_ns: int
    namelist: tuple[str, ...]
    raw_meta: str = ""
    complete_pages_by_stem: dict[str, dict[int, str]] = field(default_factory=dict)
    page_members_by_stem: dict[str, dict[int, str]] = field(default_factory=dict)
    page_text_cache: dict[str, str] = field(default_factory=dict)
    coords_raw_by_stem: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    coords_by_stem: dict[str, dict[str, list[Any]]] = field(default_factory=dict)
    article_map_by_stem: dict[str, Any] = field(default_factory=dict)


_CACHE_LOCK = threading.Lock()
_CACHE: collections.OrderedDict[str, ZipBundle] = collections.OrderedDict()
_RAW_META_CACHE: dict[str, tuple[int, str]] = {}


def _load_bundle(zip_path: Path, mtime_ns: int) -> ZipBundle:
    """Opens ``zip_path`` once and parses its known metadata/text/JSON members."""
    raw_meta = ""
    complete_pages_by_stem: dict[str, dict[int, str]] = {}
    page_members_by_stem: dict[str, dict[int, str]] = {}
    coords_raw_by_stem: dict[str, list[dict[str, Any]]] = {}
    coords_by_stem: dict[str, dict[str, list[Any]]] = {}
    article_map_by_stem: dict[str, Any] = {}

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = tuple(zf.namelist())
        for zname in names:
            base = zname.rsplit("/", 1)[-1]
            base_lower = base.lower()
            if base_lower == "metadata.txt" and not raw_meta:
                raw_meta = zf.read(zname).decode("utf-8", errors="ignore")
            elif base_lower.endswith("_complete.txt"):
                stem_key = base[: -len("_complete.txt")].lower()
                if stem_key not in complete_pages_by_stem:
                    complete_pages_by_stem[stem_key] = split_pages(
                        zf.read(zname).decode("utf-8", errors="ignore")
                    )
            elif base_lower.endswith("_coordinates.json"):
                stem_key = base[: -len("_coordinates.json")].lower()
                if stem_key not in coords_raw_by_stem:
                    try:
                        parsed = json.loads(zf.read(zname).decode("utf-8"))
                        if isinstance(parsed, list):
                            coords_raw_by_stem[stem_key] = parsed
                            coords_by_stem[stem_key] = {
                                str(entry["page"]): entry.get("data", [])
                                for entry in parsed
                                if isinstance(entry, dict) and entry.get("page") is not None
                            }
                    except Exception as e:
                        logger.warning(
                            "Could not parse coordinates %s from %s: %s", zname, zip_path, e
                        )
            elif base_lower.endswith("_article_map.json"):
                stem_key = base[: -len("_article_map.json")].lower()
                if stem_key not in article_map_by_stem:
                    try:
                        article_map_by_stem[stem_key] = json.loads(zf.read(zname).decode("utf-8"))
                    except Exception as e:
                        logger.warning(
                            "Could not parse article map %s from %s: %s", zname, zip_path, e
                        )
            else:
                match = _PAGE_MEMBER_RE.match(base)
                if match:
                    stem_key = match.group(1).lower()
                    p_num = int(match.group(2))
                    page_members_by_stem.setdefault(stem_key, {}).setdefault(p_num, zname)

    return ZipBundle(
        mtime_ns=mtime_ns,
        namelist=names,
        raw_meta=raw_meta,
        complete_pages_by_stem=complete_pages_by_stem,
        page_members_by_stem=page_members_by_stem,
        coords_raw_by_stem=coords_raw_by_stem,
        coords_by_stem=coords_by_stem,
        article_map_by_stem=article_map_by_stem,
    )


def get_bundle(zip_path: Path) -> ZipBundle:
    """
    Returns the cached ``ZipBundle`` for ``zip_path``, parsing it on cache miss
    or when ``st_mtime_ns`` has changed.
    """
    resolved = Path(zip_path).resolve()
    key = str(resolved)
    mtime_ns = resolved.stat().st_mtime_ns

    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and cached.mtime_ns == mtime_ns:
            _CACHE.move_to_end(key)
            return cached

    bundle = _load_bundle(resolved, mtime_ns)

    with _CACHE_LOCK:
        _CACHE[key] = bundle
        _CACHE.move_to_end(key)
        while len(_CACHE) > _max_size():
            _CACHE.popitem(last=False)

    return bundle


def read_member_text(zip_path: Path, member_name: str) -> str:
    """Reads and caches decoded UTF-8 text for an individual ZIP member."""
    bundle = get_bundle(zip_path)
    with _CACHE_LOCK:
        cached = bundle.page_text_cache.get(member_name)
        if cached is not None:
            return cached

    with zipfile.ZipFile(zip_path, "r") as zf:
        text = zf.read(member_name).decode("utf-8", errors="ignore")

    with _CACHE_LOCK:
        bundle.page_text_cache[member_name] = text
    return text


def read_raw_meta(zip_path: Path) -> str:
    """
    Returns ``metadata.txt`` from ``zip_path`` without parsing text/JSON members
    or displacing full bundles from the main ZIP LRU cache.
    """
    resolved = Path(zip_path).resolve()
    key = str(resolved)
    mtime_ns = resolved.stat().st_mtime_ns

    with _CACHE_LOCK:
        cached_meta = _RAW_META_CACHE.get(key)
        if cached_meta is not None and cached_meta[0] == mtime_ns:
            return cached_meta[1]
        cached_bundle = _CACHE.get(key)
        if cached_bundle is not None and cached_bundle.mtime_ns == mtime_ns:
            _RAW_META_CACHE[key] = (mtime_ns, cached_bundle.raw_meta)
            return cached_bundle.raw_meta

    raw_meta = ""
    with zipfile.ZipFile(resolved, "r") as zf:
        meta_member = zip_utils.find_member_by_basename(zf, "metadata.txt")
        if meta_member:
            raw_meta = zf.read(meta_member).decode("utf-8", errors="ignore")

    with _CACHE_LOCK:
        _RAW_META_CACHE[key] = (mtime_ns, raw_meta)
    return raw_meta


def read_transcription_pages(zip_path: Path, stem: str) -> dict[int, str]:
    """
    Reads all transcription pages for ``stem`` from ``zip_path`` without parsing
    coordinates/article maps or thrashing the viewer's full-bundle LRU cache.
    """
    resolved = Path(zip_path).resolve()
    key = str(resolved)
    mtime_ns = resolved.stat().st_mtime_ns
    stem_key = stem.lower()

    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and cached.mtime_ns == mtime_ns:
            pages = dict(cached.complete_pages_by_stem.get(stem_key, {}))
            missing_members = [
                (p_num, member)
                for p_num, member in cached.page_members_by_stem.get(stem_key, {}).items()
                if p_num not in pages
            ]
        else:
            cached = None
            missing_members = []

    if cached is not None:
        for p_num, member in missing_members:
            pages[p_num] = read_member_text(resolved, member)
        return pages

    pages: dict[int, str] = {}
    complete_target = f"{stem_key}_complete.txt"
    page_members: dict[int, str] = {}

    with zipfile.ZipFile(resolved, "r") as zf:
        for zname in zf.namelist():
            base = zname.rsplit("/", 1)[-1]
            base_lower = base.lower()
            if base_lower == complete_target and not pages:
                pages = split_pages(zf.read(zname).decode("utf-8", errors="ignore"))
            else:
                match = _PAGE_MEMBER_RE.match(base)
                if match and match.group(1).lower() == stem_key:
                    page_members.setdefault(int(match.group(2)), zname)

        for p_num, zname in page_members.items():
            if p_num not in pages:
                pages[p_num] = zf.read(zname).decode("utf-8", errors="ignore")

    return pages


def evict(zip_path: Path | None) -> None:
    """Removes a specific ZIP path from the cache (after save/download/uninstall)."""
    if not zip_path:
        return
    key = str(Path(zip_path).resolve())
    with _CACHE_LOCK:
        _CACHE.pop(key, None)
        _RAW_META_CACHE.pop(key, None)


def clear() -> None:
    """Clears all cached ZIP bundles (shutdown / tests)."""
    with _CACHE_LOCK:
        _CACHE.clear()
        _RAW_META_CACHE.clear()
