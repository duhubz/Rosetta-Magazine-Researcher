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


def evict(zip_path: Path | None) -> None:
    """Removes a specific ZIP path from the cache (after save/download/uninstall)."""
    if not zip_path:
        return
    key = str(Path(zip_path).resolve())
    with _CACHE_LOCK:
        _CACHE.pop(key, None)


def clear() -> None:
    """Clears all cached ZIP bundles (shutdown / tests)."""
    with _CACHE_LOCK:
        _CACHE.clear()
