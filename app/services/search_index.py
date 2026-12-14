"""
Search Index Service
Maintains a persistent SQLite FTS5 full-text index of all transcription /
translation text, so search runs in milliseconds instead of re-reading and
regex-scanning every file in the library on each query.

Storage: <data_dir>/.rosetta_index.db (dot-prefixed so it is excluded from
the library's rglob("*.pdf") scans, which skip all hidden components).

Schema:
    pages       — FTS5 virtual table, one row per (magazine, page).
    index_meta  — per-magazine source mtime, enabling incremental rebuilds.

Thread safety: SQLite connections are not safe for unsynchronized cross-thread
use. This module keeps one shared connection (check_same_thread=False) and
serializes ALL access through a module-level RLock. Measured on a synthetic
20-magazine/2000-page library, holding the lock for a full query costs well
under a millisecond, so a single guarded connection beats per-request opens.
"""

import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import app.config as cfg
from app.services import metadata, state
from app.services.text_utils import split_sections

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3
REBUILD_BATCH_SIZE = 10

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
    pdf_path UNINDEXED,
    page UNINDEXED,
    jp,
    en,
    summary,
    tokenize='unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE IF NOT EXISTS pages_cjk USING fts5(
    pdf_path UNINDEXED,
    page UNINDEXED,
    jp,
    en,
    summary,
    tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS index_meta (
    pdf_path TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    indexed_at REAL NOT NULL
);
"""

# Module-level singleton connection, guarded by _LOCK for every operation.
_LOCK = threading.RLock()
_conn: sqlite3.Connection | None = None
_conn_db_path: Path | None = None

_INDEX_STATUS_LOCK = threading.Lock()
_INDEX_STATUS: dict[str, Any] = {"indexing": False, "done": 0, "total": 0}


def _set_index_status(indexing: bool, done: int = 0, total: int = 0) -> None:
    with _INDEX_STATUS_LOCK:
        _INDEX_STATUS["indexing"] = indexing
        _INDEX_STATUS["done"] = done
        _INDEX_STATUS["total"] = total


def get_index_status() -> dict[str, Any]:
    """Returns a snapshot of background index build progress for /api/search."""
    with _INDEX_STATUS_LOCK:
        return dict(_INDEX_STATUS)


def _cjk_only(text: str) -> str:
    """Returns text if it contains CJK characters, else '' (avoids trigram bloat on English)."""
    return text if text and _CJK_RE.search(text) else ""


class IndexUnavailableError(RuntimeError):
    """Raised when the search index database cannot be opened."""


def index_db_path() -> Path:
    """Absolute path of the index database inside the data directory."""
    return cfg.data_dir() / cfg.search_index_file()


def open_index() -> sqlite3.Connection:
    """
    Opens (creating if needed) the FTS5 index database.

    Applies the schema when missing and sets WAL journaling for concurrent
    reader friendliness. The returned connection is created with
    check_same_thread=False; callers must serialize access (this module's
    public helpers do so via _LOCK).
    """
    db_path = index_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    ver = conn.execute("PRAGMA user_version").fetchone()[0]
    if ver != SCHEMA_VERSION:
        # Schema upgraded (e.g. v2 -> CJK-only trigram v3): drop tables,
        # VACUUM to reclaim space from old bloated indexes, then rebuild cleanly.
        conn.execute("DROP TABLE IF EXISTS pages")
        conn.execute("DROP TABLE IF EXISTS pages_cjk")
        conn.execute("DROP TABLE IF EXISTS index_meta")
        conn.execute("VACUUM")
        conn.executescript(_SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    else:
        conn.executescript(_SCHEMA)
    return conn


def get_index() -> sqlite3.Connection:
    """
    Returns the shared index connection, opening it lazily.

    Reopens automatically if the configured data_dir changed (tests, config
    reload). Raises IndexUnavailableError when the DB cannot be opened.
    """
    global _conn, _conn_db_path
    with _LOCK:
        db_path = index_db_path()
        if _conn is not None and _conn_db_path == db_path:
            return _conn
        if _conn is not None:
            try:
                _conn.close()
            except Exception as e:
                # Best-effort close before reopening against the new path.
                logger.debug("Error closing stale index connection: %s", e)
            _conn = None
        try:
            _conn = open_index()
            _conn_db_path = db_path
        except Exception as e:
            logger.warning(f"Search index unavailable ({db_path}): {e}", exc_info=True)
            raise IndexUnavailableError(str(e)) from e
        return _conn


def close_index() -> None:
    """Closes the shared connection (cooperative shutdown / tests)."""
    global _conn, _conn_db_path
    with _LOCK:
        if _conn is not None:
            try:
                _conn.close()
            except Exception as e:
                # Best-effort shutdown cleanup; the process is exiting anyway.
                logger.debug("Error closing index connection: %s", e)
        _conn = None
        _conn_db_path = None
    _set_index_status(False, 0, 0)


# --- Source collection -------------------------------------------------------


def _collect_pages(pdf_rel_path: str) -> tuple[dict[int, str], float]:
    """
    Reads all transcription text for one magazine and the newest source mtime
    using the shared source-precedence helper in metadata.py.
    """
    return metadata.collect_transcription_pages(pdf_rel_path, use_cache=False)


# --- Index maintenance -------------------------------------------------------


def _write_magazine_rows(
    conn: sqlite3.Connection, pdf_rel_path: str, pages: dict[int, str], src_mtime: float
) -> None:
    """Replaces FTS5 rows and index_meta stamp for one magazine (caller holds _LOCK + txn)."""
    rows = [(pdf_rel_path, p_num, *split_sections(text)) for p_num, text in sorted(pages.items())]
    cjk_rows = [
        (pdf_rel_path, p_num, _cjk_only(jp), _cjk_only(en), _cjk_only(summary))
        for (_, p_num, jp, en, summary) in rows
        if _CJK_RE.search(jp) or _CJK_RE.search(en) or _CJK_RE.search(summary)
    ]
    conn.execute("DELETE FROM pages WHERE pdf_path = ?", (pdf_rel_path,))
    conn.execute("DELETE FROM pages_cjk WHERE pdf_path = ?", (pdf_rel_path,))
    if rows:
        conn.executemany(
            "INSERT INTO pages (pdf_path, page, jp, en, summary) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
    if cjk_rows:
        conn.executemany(
            "INSERT INTO pages_cjk (pdf_path, page, jp, en, summary) VALUES (?, ?, ?, ?, ?)",
            cjk_rows,
        )
    conn.execute(
        "INSERT INTO index_meta (pdf_path, mtime, indexed_at) VALUES (?, ?, ?) "
        "ON CONFLICT(pdf_path) DO UPDATE SET mtime = excluded.mtime, indexed_at = excluded.indexed_at",
        (pdf_rel_path, src_mtime, time.time()),
    )


def index_magazine(conn: sqlite3.Connection, pdf_rel_path: str) -> None:
    """
    (Re)indexes a single magazine: replaces all of its page rows and updates
    its index_meta stamp. Collects ZIP/file text before acquiring _LOCK so
    disk reads don't block concurrent /api/search queries.
    """
    pages, src_mtime = _collect_pages(pdf_rel_path)
    with _LOCK:
        own_txn = not conn.in_transaction
        if own_txn:
            conn.execute("BEGIN IMMEDIATE")
        try:
            _write_magazine_rows(conn, pdf_rel_path, pages, src_mtime)
            if own_txn:
                conn.execute("COMMIT")
        except Exception:
            if own_txn and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def remove_magazine(conn: sqlite3.Connection, pdf_rel_path: str) -> None:
    """Removes all index rows for a magazine (called from /api/uninstall)."""
    with _LOCK, state.write_in_progress():
        own_txn = not conn.in_transaction
        if own_txn:
            conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM pages WHERE pdf_path = ?", (pdf_rel_path,))
            conn.execute("DELETE FROM pages_cjk WHERE pdf_path = ?", (pdf_rel_path,))
            conn.execute("DELETE FROM index_meta WHERE pdf_path = ?", (pdf_rel_path,))
            if own_txn:
                conn.execute("COMMIT")
        except Exception:
            if own_txn and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def rebuild_all(conn: sqlite3.Connection) -> None:
    """
    Full rebuild in small batches: drops existing rows, collects ZIP/file pages
    outside the SQLite lock, commits batches of REBUILD_BATCH_SIZE magazines,
    and checkpoints the WAL periodically so large libraries stay responsive.
    """
    started = time.time()
    mags = list(state.METADATA_CACHE.keys())
    with _LOCK, state.write_in_progress():
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM pages")
            conn.execute("DELETE FROM pages_cjk")
            conn.execute("DELETE FROM index_meta")
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    total = len(mags)
    done = 0
    _set_index_status(True, 0, total)
    try:
        for start in range(0, total, REBUILD_BATCH_SIZE):
            if state.SHUTDOWN_EVENT.is_set():
                break
            batch_paths = mags[start : start + REBUILD_BATCH_SIZE]
            collected = [(rel_path, *_collect_pages(rel_path)) for rel_path in batch_paths]
            with _LOCK, state.write_in_progress():
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for rel_path, pages, src_mtime in collected:
                        _write_magazine_rows(conn, rel_path, pages, src_mtime)
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                done += len(collected)
                _set_index_status(True, done, total)
                if done % 50 == 0 or done == total:
                    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    finally:
        _set_index_status(False, done, total)

    elapsed = time.time() - started
    if elapsed > 1.0:
        logger.info(f"Search index full rebuild: {done}/{total} magazines in {elapsed:.1f}s")


def refresh_stale(conn: sqlite3.Connection) -> None:
    """
    Incremental refresh: reindexes magazines whose source-file mtime differs
    from the stamp in index_meta, indexes new magazines, and drops entries
    for magazines that no longer exist. Falls back to a full rebuild when
    the index is empty.
    """
    with _LOCK:
        mags = list(state.METADATA_CACHE.keys())
        stamps = dict(conn.execute("SELECT pdf_path, mtime FROM index_meta").fetchall())

    if not stamps and mags:
        rebuild_all(conn)
        return

    stale_reindexes: list[str] = []
    for rel_path in mags:
        if state.SHUTDOWN_EVENT.is_set():
            return
        _, src_mtime = _collect_pages_mtime_only(rel_path)
        if rel_path not in stamps or stamps[rel_path] != src_mtime:
            stale_reindexes.append(rel_path)
    stale_removals = list(set(stamps) - set(mags))
    total = len(stale_reindexes) + len(stale_removals)
    if total == 0:
        return

    started = time.time()
    done = 0
    _set_index_status(True, 0, total)
    try:
        for rel_path in stale_reindexes:
            if state.SHUTDOWN_EVENT.is_set():
                break
            with state.write_in_progress():
                index_magazine(conn, rel_path)
            done += 1
            _set_index_status(True, done, total)
        for stale_path in stale_removals:
            if state.SHUTDOWN_EVENT.is_set():
                break
            remove_magazine(conn, stale_path)
            done += 1
            _set_index_status(True, done, total)
    finally:
        _set_index_status(False, done, total)

    elapsed = time.time() - started
    if elapsed > 1.0:
        logger.info(f"Search index refresh: {done} magazine(s) reindexed in {elapsed:.1f}s")


def _collect_pages_mtime_only(pdf_rel_path: str) -> tuple[None, float]:
    """Computes the newest source mtime without reading file contents."""
    return None, metadata.get_transcription_source_mtime(pdf_rel_path)


# --- Convenience wrappers (used by routes / workers) --------------------------


def init_index() -> None:
    """
    Startup initialization: opens the index and brings it up to date.

    Honors search.rebuild_on_startup (full rebuild) and otherwise performs an
    incremental refresh — which itself full-rebuilds an empty index, covering
    first launch on an existing library. Never raises: on failure the index
    is left unavailable and /api/search returns 503.
    """
    try:
        conn = get_index()
        started = time.time()
        if cfg.search_rebuild_on_startup():
            rebuild_all(conn)
        else:
            refresh_stale(conn)
        elapsed = time.time() - started
        if elapsed > 1.0:
            logger.info(f"Search index ready in {elapsed:.1f}s ({index_db_path()})")
    except Exception as e:
        logger.warning(f"Search index initialization failed: {e}", exc_info=True)


def start_init_index_thread() -> threading.Thread:
    """Starts search index initialization in a background daemon thread."""
    t = threading.Thread(target=init_index, daemon=True, name="rosetta-index-init")
    t.start()
    return t


def index_magazine_path(pdf_rel_path: str) -> None:
    """Best-effort single-magazine reindex after a save or download."""
    try:
        with state.write_in_progress():
            index_magazine(get_index(), pdf_rel_path)
    except Exception as e:
        logger.warning(f"Could not reindex {pdf_rel_path}: {e}")


def remove_magazine_path(pdf_rel_path: str) -> None:
    """Best-effort index removal after an uninstall."""
    try:
        remove_magazine(get_index(), pdf_rel_path)
    except Exception as e:
        logger.warning(f"Could not remove {pdf_rel_path} from search index: {e}")
