"""
Download Service
Handles background downloading of PDFs and Data ZIPs from community catalogs.
Features a "waterfall" download system to try multiple mirror URLs.
"""

import concurrent.futures
import hashlib
import logging
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import app.config as cfg
from app.services import mega_download, metadata, pdf_cache, state, zip_cache, zip_utils
from app.utils import (
    URLBlockedError,
    atomic_write_text,
    is_allowed_fetch_url,
    safe_name,
    safe_urlopen,
)

logger = logging.getLogger(__name__)

# Streaming chunk size for downloads (64 KiB); PDFs are never buffered whole.
_CHUNK_SIZE = 65536

MAX_CONCURRENT_DOWNLOADS = 3
_executor_lock = threading.Lock()
_download_executor: concurrent.futures.ThreadPoolExecutor | None = None
_cancel_lock = threading.Lock()
_cancelled_ids: set[str] = set()
_running_ids: set[str] = set()


def _max_workers() -> int:
    return max(1, cfg.download_max_concurrent())


def _get_executor() -> concurrent.futures.ThreadPoolExecutor:
    """Returns the shared bounded ThreadPoolExecutor for bulk downloads."""
    global _download_executor
    with _executor_lock:
        if _download_executor is None:
            _download_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=_max_workers(),
                thread_name_prefix="rosetta-dl",
            )
        return _download_executor


def reset_bulk_state() -> None:
    """Clears bulk cancellation/running tracking sets and resets executor (used between tests)."""
    global _download_executor
    with _cancel_lock:
        _cancelled_ids.clear()
        _running_ids.clear()
    with _executor_lock:
        if _download_executor is not None:
            _download_executor.shutdown(wait=False)
            _download_executor = None


def _bulk_task_runner(task_id: str, item: dict[str, Any], mode: str) -> None:
    """Executor task wrapper honoring cooperative cancellation before start."""
    with _cancel_lock:
        if task_id in _cancelled_ids or state.SHUTDOWN_EVENT.is_set():
            state.DOWNLOAD_STATE[task_id] = {
                "status": "Cancelled",
                "progress": 0,
                "error": None,
                "done": True,
                "cancelled": True,
            }
            return
        _running_ids.add(task_id)
    try:
        download_worker(task_id, item, mode)
    finally:
        with _cancel_lock:
            _running_ids.discard(task_id)


def submit_bulk_downloads(items: list[dict[str, Any]], mode: str = "full") -> list[str]:
    """Queues bulk download tasks on the bounded executor and returns queued IDs."""
    queued: list[str] = []
    executor = _get_executor()
    for item in items:
        task_id = item["id"]
        with _cancel_lock:
            _cancelled_ids.discard(task_id)
            state.DOWNLOAD_STATE[task_id] = {
                "status": "Queued...",
                "progress": 0,
                "error": None,
                "done": False,
                "cancelled": False,
            }
        executor.submit(_bulk_task_runner, task_id, item, mode)
        queued.append(task_id)
    return queued


def cancel_downloads(task_ids: list[str] | None = None) -> list[str]:
    """Cooperatively cancels queued downloads (in-flight atomic writes finish cleanly)."""
    cancelled: list[str] = []
    with _cancel_lock:
        targets = (
            list(state.DOWNLOAD_STATE.keys()) if task_ids is None else list(dict.fromkeys(task_ids))
        )
        for tid in targets:
            st = state.DOWNLOAD_STATE.get(tid)
            if not st or st.get("done"):
                continue
            _cancelled_ids.add(tid)
            cancelled.append(tid)
            if tid not in _running_ids:
                st["status"] = "Cancelled"
                st["cancelled"] = True
                st["done"] = True
    return cancelled


def download_waterfall(task_id: str, out_path: Path, sources: list[str], file_type: str) -> bool:
    """
    Attempts to download a file by trying a list of mirror URLs in order.

    Updates the global DOWNLOAD_STATE with progress for the UI.
    """
    if not sources:
        return True

    timeout = cfg.download_timeout()
    for entry in sources:
        # Sources are normally plain URL strings, but tolerate per-source
        # dict shapes like {"url": ...} from community catalogs.
        url = entry.get("url") if isinstance(entry, dict) else entry
        if not url or not isinstance(url, str):
            logging.warning("Skipping malformed %s source entry: %r", file_type, entry)
            continue

        state.DOWNLOAD_STATE[task_id]["status"] = f"Downloading {file_type}..."
        state.DOWNLOAD_STATE[task_id]["progress"] = 0

        if mega_download.is_public_share_url(url):
            state.DOWNLOAD_STATE[task_id]["status"] = f"Downloading {file_type} via Mega..."
            if not cfg.allow_downloads_from_any_host() and not is_allowed_fetch_url(url):
                logger.warning(
                    "Blocked %s download URL (host not in allowlist): %s",
                    file_type,
                    mega_download.mask_key(url),
                )
                continue
            try:
                mega_download.download_public_file(
                    url,
                    out_path,
                    progress_cb=lambda done, total: state.DOWNLOAD_STATE[task_id].__setitem__(
                        "progress", int(done * 100 / total) if total else 0
                    ),
                    should_abort=state.SHUTDOWN_EVENT.is_set,
                    allow_any_host=cfg.allow_downloads_from_any_host(),
                )
                return True
            except URLBlockedError as e:
                logger.warning("Blocked %s download URL (%s): %s", file_type, e.reason, e.url)
                continue
            except Exception as e:
                logger.debug(
                    "%s download failed from %s: %s", file_type, mega_download.mask_key(url), e
                )
                if state.SHUTDOWN_EVENT.is_set():
                    break
                continue

        # Cache-busting parameter to prevent stale downloads from CDNs
        cb_param = f"nocache={int(time.time() * 1000)}"
        busted_url = f"{url}&{cb_param}" if "?" in url else f"{url}?{cb_param}"

        try:
            # safe_urlopen validates the initial URL and EVERY redirect hop
            # (scheme + host allowlist), so an allowlisted mirror can't
            # redirect us to file:// or an internal host.
            with safe_urlopen(
                busted_url,
                timeout=timeout,
                allow_any_host=cfg.allow_downloads_from_any_host(),
                headers={"Cache-Control": "no-cache"},
            ) as response:
                total_size = int(response.headers.get("Content-Length", 0))
                with open(out_path, "wb") as f:
                    downloaded = 0
                    while True:
                        if state.SHUTDOWN_EVENT.is_set():
                            raise RuntimeError("Server is shutting down")
                        chunk = response.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size:
                            state.DOWNLOAD_STATE[task_id]["progress"] = int(
                                (downloaded / total_size) * 100
                            )
            return True
        except URLBlockedError as e:
            # Blocked initial URL or redirect hop: skip this mirror, try next.
            logging.warning("Blocked %s download URL (%s): %s", file_type, e.reason, e.url)
            if out_path.exists():
                out_path.unlink()
            continue
        except Exception as e:
            # A failing mirror is expected: log it and fall through to the
            # next source in the waterfall.
            logger.debug("%s download failed from %s: %s", file_type, url, e)
            if out_path.exists():
                out_path.unlink()
            if state.SHUTDOWN_EVENT.is_set():
                break
            continue

    state.DOWNLOAD_STATE[task_id]["error"] = (
        f"All {file_type} download sources were blocked or failed."
    )
    return False


def _cleanup_temp_dir(temp_dir: Path) -> None:
    """Best-effort removal of the in-flight '.temp_*' download folder.

    Leftovers are dot-prefixed and therefore excluded from library scans,
    so a failed cleanup is only worth a debug note.
    """
    try:
        shutil.rmtree(temp_dir)
    except Exception as e:
        logger.debug("Could not remove temp dir %s: %s", temp_dir, e)


def _verify_download_integrity(
    path: Path, expected_sha256: Any, expected_size: Any, file_type: str
) -> str | None:
    """Verifies optional byte size and SHA-256 checksum for a downloaded file.

    Returns an error message string on mismatch, or ``None`` when valid or when
    neither expected attribute is specified.
    """
    if expected_size is not None and str(expected_size).strip() != "":
        try:
            size_int = int(expected_size)
        except (TypeError, ValueError):
            logger.warning("Ignoring invalid expected size for %s: %r", file_type, expected_size)
            size_int = None
        if size_int is not None:
            if size_int < 0:
                logger.warning("Ignoring negative expected size for %s: %r", file_type, size_int)
            else:
                actual_size = path.stat().st_size
                if actual_size != size_int:
                    return (
                        f"{file_type} integrity check failed: "
                        f"expected size {size_int} bytes, got {actual_size} bytes."
                    )

    if isinstance(expected_sha256, str) and expected_sha256.strip():
        want = expected_sha256.strip().lower()
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(_CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
        actual = digest.hexdigest().lower()
        if actual != want:
            return (
                f"{file_type} integrity check failed: "
                f"SHA-256 mismatch (expected {want[:12]}..., got {actual[:12]}...)."
            )

    return None


def download_worker(task_id: str, item: dict[str, Any], mode: str = "full") -> None:
    """Entry point for the background download thread.

    Marks the whole install as a write-in-progress section so the idle
    shutdown monitor won't kill the process mid-install.
    """
    with state.write_in_progress():
        _download_worker_impl(task_id, item, mode)


def _download_worker_impl(task_id: str, item: dict[str, Any], mode: str = "full") -> None:
    """
    Background worker thread for downloading and installing a magazine.

    Workflow:
    1. Check if PDF is already local.
    2. Download PDF (if needed) and Data ZIP to a temp folder.
    3. Parse ZIP for metadata to determine correct folder name.
    4. Move files to 'Magazines/MagName/Date - Issue' directory.
    5. Cleanup temp files and refresh cache.
    """
    data_dir = cfg.data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    state.DOWNLOAD_STATE[task_id] = {
        "status": "Initializing...",
        "progress": 0,
        "error": None,
        "done": False,
    }

    temp_dir = data_dir / f".temp_{task_id}"
    temp_dir.mkdir(parents=True, exist_ok=True)

    # Sanitize catalog-derived filenames: basename only, no dot/hidden names.
    try:
        pdf_filename = safe_name(item.get("pdf_filename"), "mag.pdf")
        zip_filename = safe_name(
            item.get("zip_filename") or "", f"{Path(pdf_filename).stem}_Data.zip"
        )
    except ValueError:
        state.DOWNLOAD_STATE[task_id]["error"] = "Catalog entry has an unsafe filename."
        state.DOWNLOAD_STATE[task_id]["done"] = True
        _cleanup_temp_dir(temp_dir)
        return

    pdf_temp = temp_dir / pdf_filename
    zip_temp = temp_dir / zip_filename

    # Step 1: Check Local PDF availability
    pdf_downloaded = False
    if mode == "text":
        if not item.get("zip_sources"):
            state.DOWNLOAD_STATE[task_id]["error"] = (
                "This catalog entry has no transcription data ZIP."
            )
            state.DOWNLOAD_STATE[task_id]["done"] = True
            _cleanup_temp_dir(temp_dir)
            return
        success_pdf = True
    else:
        cache = state.METADATA_CACHE
        existing_rel_path = next(
            (f for f in list(cache.keys()) if Path(f).name == pdf_filename), None
        )
        existing_pdf_path = (data_dir / existing_rel_path) if existing_rel_path else None

        if existing_pdf_path and existing_pdf_path.exists():
            state.DOWNLOAD_STATE[task_id]["status"] = "PDF found locally. Skipping download..."
            shutil.copy2(existing_pdf_path, pdf_temp)
            success_pdf = True
        else:
            pdf_sources = item.get("pdf_sources", [])
            success_pdf = download_waterfall(task_id, pdf_temp, pdf_sources, "PDF")
            pdf_downloaded = bool(success_pdf and pdf_sources and pdf_temp.exists())

    if not success_pdf:
        state.DOWNLOAD_STATE[task_id]["done"] = True
        _cleanup_temp_dir(temp_dir)
        return

    if pdf_downloaded and (item.get("pdf_sha256") or item.get("pdf_size") is not None):
        state.DOWNLOAD_STATE[task_id]["status"] = "Verifying PDF..."
        err = _verify_download_integrity(
            pdf_temp, item.get("pdf_sha256"), item.get("pdf_size"), "PDF"
        )
        if err:
            logger.warning("Download aborted for %s: %s", task_id, err)
            state.DOWNLOAD_STATE[task_id]["error"] = err
            state.DOWNLOAD_STATE[task_id]["done"] = True
            _cleanup_temp_dir(temp_dir)
            return

    # Step 2: Download Data ZIP
    zip_sources = item.get("zip_sources", [])
    success_zip = download_waterfall(task_id, zip_temp, zip_sources, "Data ZIP")

    if not success_zip:
        state.DOWNLOAD_STATE[task_id]["done"] = True
        _cleanup_temp_dir(temp_dir)
        return

    zip_downloaded = bool(zip_sources and zip_temp.exists())
    if zip_downloaded and (item.get("zip_sha256") or item.get("zip_size") is not None):
        state.DOWNLOAD_STATE[task_id]["status"] = "Verifying Data ZIP..."
        err = _verify_download_integrity(
            zip_temp, item.get("zip_sha256"), item.get("zip_size"), "Data ZIP"
        )
        if err:
            logger.warning("Download aborted for %s: %s", task_id, err)
            state.DOWNLOAD_STATE[task_id]["error"] = err
            state.DOWNLOAD_STATE[task_id]["done"] = True
            _cleanup_temp_dir(temp_dir)
            return

    # Step 3: Organize Folder Structure
    state.DOWNLOAD_STATE[task_id]["status"] = "Organizing..."
    meta = {}
    if success_zip and zip_temp.exists():
        try:
            with zipfile.ZipFile(zip_temp, "r") as z:
                meta_file = zip_utils.find_member_by_basename(z, "metadata.txt")
                if meta_file:
                    meta = metadata.parse_metadata(
                        z.read(meta_file).decode("utf-8", errors="ignore")
                    )
        except Exception as e:
            # Corrupt Data ZIP: install continues with catalog-derived names
            # only, which the user should know about.
            logger.warning("Could not read metadata from downloaded ZIP %s: %s", zip_temp.name, e)

    # Build Folder: Magazines/MagName/Date - IssueName (sanitized components)
    try:
        mag_name = safe_name(
            meta.get("name", item.get("magazine_name", "")).replace("/", "_").replace("\\", "_"),
            "Unsorted",
        )
        date_str = meta.get("date", item.get("date", "")).replace("/", "-").replace("\\", "-")
        if date_str:
            date_str = safe_name(date_str)
        issue_name = (
            meta.get("issue_name", item.get("issue_name", "")).replace("/", "_").replace("\\", "_")
        )
        if issue_name:
            issue_name = safe_name(issue_name)
    except ValueError:
        state.DOWNLOAD_STATE[task_id]["error"] = "Catalog entry has an unsafe folder name."
        state.DOWNLOAD_STATE[task_id]["done"] = True
        _cleanup_temp_dir(temp_dir)
        return

    folder_name = ""
    if date_str and issue_name:
        folder_name = f"{date_str} - {issue_name}"
    elif issue_name:
        folder_name = issue_name
    elif date_str:
        folder_name = date_str

    final_dir = data_dir / mag_name
    if folder_name:
        final_dir = final_dir / folder_name

    # Defense in depth: verify the destination stays inside data_dir.
    if not final_dir.resolve().is_relative_to(data_dir.resolve()):
        state.DOWNLOAD_STATE[task_id]["error"] = "Unsafe destination path rejected."
        state.DOWNLOAD_STATE[task_id]["done"] = True
        _cleanup_temp_dir(temp_dir)
        return

    final_dir.mkdir(parents=True, exist_ok=True)

    # Move files from temp to final
    if success_pdf and pdf_temp.exists():
        dest_pdf = final_dir / pdf_filename
        if dest_pdf.exists():
            pdf_cache.evict(dest_pdf)
        os.replace(pdf_temp, dest_pdf)
    if success_zip and zip_temp.exists():
        dest_zip = final_dir / zip_temp.name
        zip_cache.evict(dest_zip)
        os.replace(zip_temp, dest_zip)

    # Step 4: Write Local Metadata
    # We consolidate all catalog info into a local metadata.txt for portability
    ml = []
    for k in [
        "magazine_name",
        "pdf_filename",
        "publisher",
        "date",
        "issue_name",
        "original_language",
        "translated_language",
        "version",
        "tags",
        "scanner",
        "scanner_url",
        "editor",
        "editor_url",
        "notes",
    ]:
        if item.get(k):
            ml.append(f"{k.replace('_', ' ').title()}: {item[k]}")

    meta_content = "\n".join(ml)
    zip_path = final_dir / zip_temp.name
    loose_meta = final_dir / f"{Path(pdf_filename).stem}.metadata.txt"

    if zip_path.exists():
        try:
            zip_utils.update_zip_contents(zip_path, {"metadata.txt": meta_content})
            zip_cache.evict(zip_path)
            if loose_meta.exists():
                os.remove(loose_meta)
        except Exception as e:
            # The install succeeded but the consolidated metadata could not
            # be written into the ZIP — the library entry may show stale or
            # missing metadata, so surface it.
            logger.warning("Could not write metadata into %s: %s", zip_path.name, e)
    else:
        atomic_write_text(loose_meta, meta_content)

    _cleanup_temp_dir(temp_dir)

    state.DOWNLOAD_STATE[task_id]["progress"] = 100
    state.DOWNLOAD_STATE[task_id]["status"] = "Complete!"
    state.DOWNLOAD_STATE[task_id]["done"] = True
    metadata.load_metadata_cache()

    # Index the newly installed magazine so it is searchable immediately.
    from app.services import search_index  # local import: avoids cycle at module load

    new_rel_path = (final_dir / pdf_filename).relative_to(data_dir).as_posix()
    search_index.index_magazine_path(new_rel_path)
