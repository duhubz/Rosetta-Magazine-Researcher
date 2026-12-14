"""Unit tests for follow-up improvements: Windows .js MIME fix, cache/download config knobs,
download SHA-256/size integrity verification, and version bump."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import zipfile
from pathlib import Path

import app.config as cfg
import app.version
from app import create_app, run_app
from app.services import download, metadata, search, search_index, state, zip_cache


def _make_zip_bytes(members: dict[str, str]) -> bytes:
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _make_zip(path: Path, members: dict[str, str]) -> Path:
    path.write_bytes(_make_zip_bytes(members))
    return path


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- 1. Windows .js MIME type fix ---------------------------------------------


def test_js_static_serves_javascript_mimetype_even_if_registry_poisoned(workspace, monkeypatch):
    monkeypatch.setitem(mimetypes.types_map, ".js", "text/plain")
    application = create_app()
    application.config.update(TESTING=True)
    test_client = application.test_client()

    res = test_client.get("/static/js/main.js")
    assert res.status_code == 200
    assert "javascript" in res.mimetype.lower()


# --- 2. Configurable cache and bulk concurrency knobs -------------------------


def test_config_knobs_defaults_and_clamping(monkeypatch):
    monkeypatch.setattr(cfg, "get_config", dict)
    assert cfg.zip_cache_max_entries() == 8
    assert cfg.download_max_concurrent() == 3

    monkeypatch.setattr(
        cfg,
        "get_config",
        lambda: {"zip_cache": {"max_entries": 0}, "download": {"max_concurrent": -2}},
    )
    assert cfg.zip_cache_max_entries() == 1
    assert cfg.download_max_concurrent() == 1


def test_zip_cache_respects_configured_max_entries(tmp_path, monkeypatch):
    zip_cache.clear()
    monkeypatch.setattr(cfg, "zip_cache_max_entries", lambda: 2)

    zips = []
    for i in range(3):
        zp = _make_zip(tmp_path / f"cfg_{i}.zip", {"metadata.txt": f"Magazine Name: Mag {i}"})
        zips.append(zp)
        zip_cache.get_bundle(zp)

    assert len(zip_cache._CACHE) == 2
    assert str(zips[0].resolve()) not in zip_cache._CACHE
    assert str(zips[1].resolve()) in zip_cache._CACHE
    assert str(zips[2].resolve()) in zip_cache._CACHE


def test_download_executor_respects_configured_max_concurrent(monkeypatch):
    download.reset_bulk_state()
    monkeypatch.setattr(cfg, "download_max_concurrent", lambda: 2)
    executor = download._get_executor()
    assert executor._max_workers == 2


# --- 3. Download SHA-256 and byte-size integrity verification -----------------


def test_download_integrity_valid_sha256_and_size_installs(
    workspace, sample_catalog_item, monkeypatch
):
    pdf_bytes = b"%PDF-1.4 valid payload"
    zip_bytes = _make_zip_bytes(
        {"metadata.txt": "Magazine Name: Super Mario Magazine\nDate: 1992-10\nIssue Name: Vol 1"}
    )

    def fake_waterfall(task_id, out_path, sources, file_type):
        out_path.write_bytes(pdf_bytes if file_type == "PDF" else zip_bytes)
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)

    item = dict(
        sample_catalog_item,
        pdf_sources=["https://archive.org/download/smm/smm.pdf"],
        zip_sources=["https://archive.org/download/smm/smm_data.zip"],
        pdf_sha256=_sha256_hex(pdf_bytes).upper(),
        pdf_size=len(pdf_bytes),
        zip_sha256=_sha256_hex(zip_bytes),
        zip_size=len(zip_bytes),
    )

    download.download_worker("task_integrity_ok", item, mode="full")

    st = state.DOWNLOAD_STATE["task_integrity_ok"]
    assert st["done"] is True
    assert st["error"] is None
    assert st["progress"] == 100
    dest_dir = workspace / "Magazines" / "Super Mario Magazine" / "1992-10 - Vol 1"
    assert (dest_dir / "SMM_1992_10.pdf").read_bytes() == pdf_bytes
    assert (dest_dir / "SMM_1992_10_Data.zip").exists()


def test_download_integrity_pdf_sha256_mismatch_aborts_without_deleting_existing(
    workspace, sample_catalog_item, monkeypatch
):
    dest_dir = workspace / "Magazines" / "Super Mario Magazine" / "1992-10 - Vol 1"
    dest_dir.mkdir(parents=True)
    # Keep a pre-existing Data ZIP installed (no local PDF so PDF download runs).
    old_zip = _make_zip(
        dest_dir / "SMM_1992_10_Data.zip",
        {
            "metadata.txt": (
                "Magazine Name: Super Mario Magazine\nDate: 1992-10\n"
                "Issue Name: Vol 1\nPdf Filename: SMM_1992_10.pdf\n"
            )
        },
    )
    old_zip_bytes = old_zip.read_bytes()
    metadata.load_metadata_cache()

    corrupt_pdf = b"%PDF-corrupt"

    def fake_waterfall(task_id, out_path, sources, file_type):
        out_path.write_bytes(corrupt_pdf if file_type == "PDF" else b"unused")
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)

    item = dict(
        sample_catalog_item,
        pdf_sources=["https://archive.org/download/smm/smm.pdf"],
        zip_sources=["https://archive.org/download/smm/smm_data.zip"],
        pdf_sha256="0" * 64,
        pdf_size=len(corrupt_pdf),
    )

    download.download_worker("task_pdf_bad_sha", item, mode="full")

    st = state.DOWNLOAD_STATE["task_pdf_bad_sha"]
    assert st["done"] is True
    assert "sha-256" in (st["error"] or "").lower()
    assert not (dest_dir / "SMM_1992_10.pdf").exists()
    assert old_zip.read_bytes() == old_zip_bytes
    assert not list((workspace / "Magazines").glob(".temp_*"))


def test_download_integrity_pdf_size_mismatch_aborts(workspace, sample_catalog_item, monkeypatch):
    def fake_waterfall(task_id, out_path, sources, file_type):
        out_path.write_bytes(b"%PDF-1.4 short")
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)

    item = dict(
        sample_catalog_item,
        pdf_sources=["https://archive.org/download/smm/smm.pdf"],
        pdf_size=999999,
    )

    download.download_worker("task_pdf_bad_size", item, mode="full")

    st = state.DOWNLOAD_STATE["task_pdf_bad_size"]
    assert st["done"] is True
    assert "size" in (st["error"] or "").lower()
    assert not list((workspace / "Magazines").rglob("SMM_1992_10.pdf"))


def test_download_integrity_zip_sha256_mismatch_aborts_in_full_and_text_mode(
    workspace, sample_catalog_item, monkeypatch
):
    pdf_bytes = b"%PDF-1.4 valid"
    bad_zip_bytes = _make_zip_bytes({"metadata.txt": "Magazine Name: Super Mario Magazine"})

    def fake_waterfall(task_id, out_path, sources, file_type):
        out_path.write_bytes(pdf_bytes if file_type == "PDF" else bad_zip_bytes)
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)

    for mode in ("full", "text"):
        item = dict(
            sample_catalog_item,
            pdf_sources=["https://archive.org/download/smm/smm.pdf"],
            zip_sources=["https://archive.org/download/smm/smm_data.zip"],
            pdf_sha256=_sha256_hex(pdf_bytes),
            pdf_size=len(pdf_bytes),
            zip_sha256="f" * 64,
        )
        tid = f"task_zip_bad_{mode}"
        download.download_worker(tid, item, mode=mode)
        st = state.DOWNLOAD_STATE[tid]
        assert st["done"] is True
        assert "sha-256" in (st["error"] or "").lower()
        assert not list((workspace / "Magazines").rglob("SMM_1992_10_Data.zip"))


def test_download_integrity_text_mode_ignores_pdf_hash_and_size(
    workspace, sample_catalog_item, monkeypatch
):
    zip_bytes = _make_zip_bytes(
        {"metadata.txt": "Magazine Name: Super Mario Magazine\nDate: 1992-10\nIssue Name: Vol 1"}
    )

    def fake_waterfall(task_id, out_path, sources, file_type):
        out_path.write_bytes(zip_bytes)
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)

    item = dict(
        sample_catalog_item,
        zip_sources=["https://archive.org/download/smm/smm_data.zip"],
        pdf_sha256="deadbeef" * 8,
        pdf_size=123456,
        zip_sha256=_sha256_hex(zip_bytes),
        zip_size=len(zip_bytes),
    )
    download.download_worker("task_text_mode_ok", item, mode="text")

    st = state.DOWNLOAD_STATE["task_text_mode_ok"]
    assert st["done"] is True
    assert st["error"] is None
    dest_dir = workspace / "Magazines" / "Super Mario Magazine" / "1992-10 - Vol 1"
    assert (dest_dir / "SMM_1992_10_Data.zip").exists()
    assert not (dest_dir / "SMM_1992_10.pdf").exists()


def test_download_integrity_local_pdf_skips_pdf_hash_check(
    workspace, sample_catalog_item, monkeypatch
):
    existing_dir = workspace / "Magazines" / "Super Mario Magazine" / "1992-10 - Vol 1"
    existing_dir.mkdir(parents=True)
    local_pdf = existing_dir / "SMM_1992_10.pdf"
    local_pdf.write_bytes(b"%PDF-1.4 edited local pdf")
    metadata.load_metadata_cache()

    zip_bytes = _make_zip_bytes(
        {"metadata.txt": "Magazine Name: Super Mario Magazine\nDate: 1992-10\nIssue Name: Vol 1"}
    )

    def fake_waterfall(task_id, out_path, sources, file_type):
        assert file_type == "Data ZIP"
        out_path.write_bytes(zip_bytes)
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)

    item = dict(
        sample_catalog_item,
        pdf_sources=["https://archive.org/download/smm/smm.pdf"],
        zip_sources=["https://archive.org/download/smm/smm_data.zip"],
        pdf_sha256="0" * 64,
        pdf_size=1,
        zip_sha256=_sha256_hex(zip_bytes),
        zip_size=len(zip_bytes),
    )
    download.download_worker("task_local_pdf", item, mode="full")

    st = state.DOWNLOAD_STATE["task_local_pdf"]
    assert st["done"] is True
    assert st["error"] is None
    assert local_pdf.read_bytes() == b"%PDF-1.4 edited local pdf"


# --- 4. Version bump ----------------------------------------------------------


def test_version_bumped_to_2_1_0():
    assert app.version.__version__ == "2.1.0"


# --- 5. Fast startup indexing & ZIP metadata scan optimizations --------------


def test_zip_read_raw_meta_avoids_full_bundle_load_and_cache_thrash(workspace, monkeypatch):
    mag_root = workspace / "Magazines"
    for idx in range(10):
        mag_dir = mag_root / f"FastMag_{idx}"
        mag_dir.mkdir(parents=True)
        (mag_dir / f"Issue_{idx}.pdf").write_bytes(b"%PDF-1.4")
        _make_zip(
            mag_dir / f"Issue_{idx}_Data.zip",
            {
                "metadata.txt": f"Magazine Name: Fast Mag {idx}\nVersion: 1.0\n",
                f"Issue_{idx}_COMPLETE.txt": f"[[PAGE_001]]\n#GA-TRANSCRIPTION\nPage {idx}",
                f"Issue_{idx}_COORDINATES.json": json.dumps([{"page": 1, "data": []}]),
            },
        )

    zip_cache.clear()
    bundle_loads = 0
    real_load = zip_cache._load_bundle

    def counting_load(zip_path, mtime_ns):
        nonlocal bundle_loads
        bundle_loads += 1
        return real_load(zip_path, mtime_ns)

    monkeypatch.setattr(zip_cache, "_load_bundle", counting_load)

    metadata.load_metadata_cache()
    metadata.load_metadata_cache()

    assert bundle_loads == 0
    assert len(zip_cache._CACHE) == 0
    assert len(state.METADATA_CACHE) == 10
    assert state.METADATA_CACHE["FastMag_0/Issue_0.pdf"]["name"] == "Fast Mag 0"


def test_cjk_trigram_index_skips_pure_english_columns(workspace):
    mag_root = workspace / "Magazines"

    en_dir = mag_root / "EnglishOnly"
    en_dir.mkdir(parents=True)
    (en_dir / "Eng.pdf").write_bytes(b"%PDF-1.4")
    (en_dir / "Eng_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n#GA-TRANSCRIPTION\nSonic the Hedgehog\n#GA-TRANSLATION\nEnglish text\n#GA-SUMMARY\nRetro review\n",
        encoding="utf-8",
    )

    jp_dir = mag_root / "JapaneseMix"
    jp_dir.mkdir(parents=True)
    (jp_dir / "Jap.pdf").write_bytes(b"%PDF-1.4")
    (jp_dir / "Jap_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n#GA-TRANSCRIPTION\n攻略大全餓狼伝説SPECIAL\n#GA-TRANSLATION\nFatal Fury Special guide\n#GA-SUMMARY\nFighting game summary\n",
        encoding="utf-8",
    )

    metadata.load_metadata_cache()
    search_index.init_index()
    conn = search_index.get_index()

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert (
        conn.execute(
            "SELECT count(*) FROM pages_cjk WHERE pdf_path = ?", ("EnglishOnly/Eng.pdf",)
        ).fetchone()[0]
        == 0
    )
    cjk_row = conn.execute(
        "SELECT jp, en, summary FROM pages_cjk WHERE pdf_path = ?", ("JapaneseMix/Jap.pdf",)
    ).fetchone()
    assert "餓狼伝説" in cjk_row[0]
    assert cjk_row[1] == ""
    assert cjk_row[2] == ""

    en_hits, _ = search.search("Sonic", "global", True, True, True, "", "", "", "", "")
    assert [h["mag"] for h in en_hits] == ["EnglishOnly/Eng.pdf"]

    jp_hits, _ = search.search("餓狼伝説", "global", True, True, True, "", "", "", "", "")
    assert [h["mag"] for h in jp_hits] == ["JapaneseMix/Jap.pdf"]


def test_search_endpoint_includes_indexing_flag_only_when_indexing(client, workspace):
    mag_dir = workspace / "Magazines" / "IdxMag"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    (mag_dir / "Issue_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n#GA-TRANSCRIPTION\nSearchable token\n", encoding="utf-8"
    )
    metadata.load_metadata_cache()
    search_index.init_index()

    idle_res = client.get("/api/search?q=Searchable&incJp=true&incEn=true&incSum=true")
    assert idle_res.status_code == 200
    assert set(idle_res.get_json()) == {"results", "terms_to_highlight"}

    search_index._set_index_status(True, 3, 10)
    try:
        active_res = client.get("/api/search?q=Searchable&incJp=true&incEn=true&incSum=true")
        assert active_res.status_code == 200
        body = active_res.get_json()
        assert body["indexing"] is True
        assert body["index_progress"] == {"done": 3, "total": 10}
    finally:
        search_index._set_index_status(False, 0, 0)


def test_run_app_uses_background_index_thread_and_browser_timer(monkeypatch):
    import threading

    from flask import Flask

    calls: list[str] = []

    class FakeTimer:
        def __init__(self, interval, fn, args=None, kwargs=None):
            self.interval = interval
            self.fn = fn
            self.args = args or []
            self.kwargs = kwargs or {}
            self.daemon = False

        def start(self):
            calls.append(f"timer:{self.interval}:{self.args[0]}")

    monkeypatch.setattr(cfg, "server_dev_mode", lambda: False)
    monkeypatch.setattr(cfg, "server_port", lambda: 18028)
    monkeypatch.setattr(metadata, "load_metadata_cache", lambda: calls.append("meta") or {})
    monkeypatch.setattr(
        search_index, "start_init_index_thread", lambda: calls.append("index_thread")
    )
    monkeypatch.setattr(state, "start_heartbeat_monitor", lambda: calls.append("heartbeat"))
    monkeypatch.setattr(
        "app.services.update_check.start_update_check_thread",
        lambda: calls.append("update_check"),
    )
    monkeypatch.setattr(threading, "Timer", FakeTimer)
    monkeypatch.setattr(Flask, "run", lambda self, **kw: calls.append("flask_run"))

    run_app()

    assert calls == [
        "meta",
        "index_thread",
        "heartbeat",
        "update_check",
        "timer:1.0:http://127.0.0.1:18028",
        "flask_run",
    ]
