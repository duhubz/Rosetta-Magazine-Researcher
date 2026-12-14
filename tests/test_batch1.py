"""Unit tests for Batch 1: #GA-TRANSCRIPTION saves, unified source precedence,
bounded bulk downloads & cancellation, and frontend filter/action wiring."""

import threading
import time
import zipfile
from pathlib import Path

from app.services import download, metadata, search_index, state, zip_utils

# --- 1. #GA-TRANSCRIPTION preservation on /api/save -------------------------


def _make_zip(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return path


def test_save_loose_complete_preserves_ga_transcription(client, token_headers, workspace):
    mag_dir = workspace / "Magazines" / "SaveLoose"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    master = mag_dir / "Issue_COMPLETE.txt"
    master.write_text("[[PAGE_001]]\n#GA-TRANSCRIPTION\nOld JP", encoding="utf-8")
    metadata.load_metadata_cache()

    res = client.post(
        "/api/save",
        json={
            "mag": "SaveLoose/Issue.pdf",
            "page": 1,
            "jp": "Edited JP text",
            "en": "Edited EN text",
            "sum": "Edited summary",
        },
        headers=token_headers,
    )
    assert res.status_code == 200
    saved = master.read_text(encoding="utf-8")
    assert saved.startswith("[[PAGE_001]]\n#GA-TRANSCRIPTION\nEdited JP text")
    assert "#GA-TRANSLATION\nEdited EN text" in saved
    assert "#GA-SUMMARY\nEdited summary" in saved
    assert saved.count("#GA-TRANSCRIPTION") == 1

    text_res = client.get("/api/text?mag=SaveLoose/Issue.pdf&page=1")
    assert text_res.status_code == 200
    payload = text_res.get_json()
    assert payload["jp"] == "Edited JP text"
    assert payload["en"] == "Edited EN text"
    assert payload["sum"] == "Edited summary"


def test_save_zip_complete_preserves_ga_transcription_v3_and_v4(client, token_headers, workspace):
    for label, member_name in (
        ("V3Mag", "Issue_COMPLETE.txt"),
        ("V4Mag", "Issue/Issue_COMPLETE.txt"),
    ):
        mag_dir = workspace / "Magazines" / label
        mag_dir.mkdir(parents=True)
        (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
        zip_path = _make_zip(
            mag_dir / "Issue_Data.zip",
            {member_name: "[[PAGE_001]]\n#GA-TRANSCRIPTION\nOld"},
        )
        metadata.load_metadata_cache()

        res = client.post(
            "/api/save",
            json={
                "mag": f"{label}/Issue.pdf",
                "page": 1,
                "jp": f"New {label} JP",
                "en": f"New {label} EN",
                "sum": f"New {label} Sum",
            },
            headers=token_headers,
        )
        assert res.status_code == 200

        with zipfile.ZipFile(zip_path, "r") as zf:
            actual_member = zip_utils.find_member_by_basename(zf, "Issue_COMPLETE.txt")
            assert actual_member == member_name
            saved = zf.read(actual_member).decode("utf-8")

        assert saved.startswith(f"[[PAGE_001]]\n#GA-TRANSCRIPTION\nNew {label} JP")
        assert saved.count("#GA-TRANSCRIPTION") == 1

        text_res = client.get(f"/api/text?mag={label}/Issue.pdf&page=1")
        assert text_res.status_code == 200
        assert text_res.get_json()["jp"] == f"New {label} JP"


def test_save_already_prefixed_and_single_page_no_duplicate_header(
    client, token_headers, workspace
):
    mag_dir = workspace / "Magazines" / "SinglePage"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    metadata.load_metadata_cache()

    res = client.post(
        "/api/save",
        json={
            "mag": "SinglePage/Issue.pdf",
            "page": 2,
            "jp": "#GA-TRANSCRIPTION\nAlready prefixed JP",
            "en": "Translated",
            "sum": "Summary",
        },
        headers=token_headers,
    )
    assert res.status_code == 200
    page_file = mag_dir / "Issue_p002.txt"
    content = page_file.read_text(encoding="utf-8")
    assert content.count("#GA-TRANSCRIPTION") == 1
    assert content.startswith("#GA-TRANSCRIPTION\nAlready prefixed JP")


# --- 2. Unified Viewer & Search Source Precedence ---------------------------


def test_viewer_and_search_prefer_loose_complete_over_zip(client, workspace):
    mag_dir = workspace / "Magazines" / "PrecedenceMaster"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    _make_zip(
        mag_dir / "Issue_Data.zip",
        {
            "Issue/Issue_COMPLETE.txt": "[[PAGE_001]]\n#GA-TRANSCRIPTION\nziponlytoken",
        },
    )
    (mag_dir / "Issue_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n#GA-TRANSCRIPTION\nloosemastertoken", encoding="utf-8"
    )

    metadata.load_metadata_cache()
    search_index.init_index()

    viewer_text = metadata.get_transcription_text("PrecedenceMaster/Issue.pdf", "001")
    assert "loosemastertoken" in viewer_text
    assert "ziponlytoken" not in viewer_text

    # Search must match loosemastertoken and NOT ziponlytoken
    hit_res = client.get("/api/search?q=loosemastertoken&incJp=true").get_json()
    assert len(hit_res["results"]) == 1
    assert "loosemastertoken" in hit_res["results"][0]["snippet"]

    miss_res = client.get("/api/search?q=ziponlytoken&incJp=true").get_json()
    assert miss_res["results"] == []


def test_viewer_and_search_prefer_loose_page_over_zip_with_zip_fallback(client, workspace):
    mag_dir = workspace / "Magazines" / "PrecedencePage"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    _make_zip(
        mag_dir / "Issue_Data.zip",
        {
            "Issue/Issue_COMPLETE.txt": (
                "[[PAGE_001]]\n#GA-TRANSCRIPTION\nzippageone\n\n"
                "[[PAGE_002]]\n#GA-TRANSCRIPTION\nzippagetwo"
            ),
        },
    )
    (mag_dir / "Issue_p001.txt").write_text("#GA-TRANSCRIPTION\nloosepageone", encoding="utf-8")

    metadata.load_metadata_cache()
    search_index.init_index()

    p1 = metadata.get_transcription_text("PrecedencePage/Issue.pdf", "001")
    p2 = metadata.get_transcription_text("PrecedencePage/Issue.pdf", "002")
    assert "loosepageone" in p1
    assert "zippageone" not in p1
    assert "zippagetwo" in p2

    assert len(client.get("/api/search?q=loosepageone&incJp=true").get_json()["results"]) == 1
    assert client.get("/api/search?q=zippageone&incJp=true").get_json()["results"] == []
    assert len(client.get("/api/search?q=zippagetwo&incJp=true").get_json()["results"]) == 1


# --- 3. Bulk Download & Cancellation Endpoints -------------------------------


def test_bulk_download_validation_and_not_found(client, token_headers, monkeypatch):
    # Missing token -> 403
    assert client.post("/api/download/bulk", json={"ids": ["a"]}).status_code == 403

    # Bad ids / mode -> 400
    assert client.post("/api/download/bulk", json={}, headers=token_headers).status_code == 400
    assert (
        client.post("/api/download/bulk", json={"ids": []}, headers=token_headers).status_code
        == 400
    )
    assert (
        client.post(
            "/api/download/bulk",
            json={"ids": ["a"], "mode": "invalid"},
            headers=token_headers,
        ).status_code
        == 400
    )

    monkeypatch.setattr(
        "app.routes.api_write.catalog.get_all_catalogs",
        lambda force_refresh=False: [{"id": "known_1"}],
    )
    res = client.post(
        "/api/download/bulk",
        json={"ids": ["missing_1"], "mode": "text"},
        headers=token_headers,
    )
    assert res.status_code == 404
    assert res.get_json()["not_found"] == ["missing_1"]


def test_bulk_download_bounded_concurrency(client, token_headers, monkeypatch):
    items = [{"id": f"item_{i}"} for i in range(6)]
    monkeypatch.setattr(
        "app.routes.api_write.catalog.get_all_catalogs",
        lambda force_refresh=False: items,
    )

    lock = threading.Lock()
    active = 0
    max_active = 0
    finished = threading.Event()
    done_count = 0

    def fake_worker(task_id, item, mode="full"):
        nonlocal active, max_active, done_count
        with lock:
            active += 1
            if active > max_active:
                max_active = active
        time.sleep(0.05)
        with lock:
            active -= 1
            done_count += 1
            state.DOWNLOAD_STATE[task_id] = {
                "status": "Complete!",
                "progress": 100,
                "error": None,
                "done": True,
            }
            if done_count == len(items):
                finished.set()

    monkeypatch.setattr(download, "download_worker", fake_worker)

    res = client.post(
        "/api/download/bulk",
        json={"ids": [i["id"] for i in items] + ["ghost"], "mode": "text"},
        headers=token_headers,
    )
    assert res.status_code == 200
    body = res.get_json()
    assert body["queued"] == [f"item_{i}" for i in range(6)]
    assert body["not_found"] == ["ghost"]

    assert finished.wait(timeout=5.0), "Bulk downloads did not finish in time"
    assert 1 <= max_active <= download.MAX_CONCURRENT_DOWNLOADS


def test_bulk_download_cooperative_cancel(client, token_headers, monkeypatch):
    items = [{"id": f"c_{i}"} for i in range(6)]
    monkeypatch.setattr(
        "app.routes.api_write.catalog.get_all_catalogs",
        lambda force_refresh=False: items,
    )

    started_lock = threading.Lock()
    started_ids: list[str] = []
    three_running = threading.Event()
    release_gate = threading.Event()
    all_finished = threading.Event()

    def gated_worker(task_id, item, mode="full"):
        with started_lock:
            started_ids.append(task_id)
            if len(started_ids) == download.MAX_CONCURRENT_DOWNLOADS:
                three_running.set()
        release_gate.wait(timeout=5.0)
        state.DOWNLOAD_STATE[task_id] = {
            "status": "Complete!",
            "progress": 100,
            "error": None,
            "done": True,
        }
        with started_lock:
            if len(started_ids) >= download.MAX_CONCURRENT_DOWNLOADS:
                all_finished.set()

    monkeypatch.setattr(download, "download_worker", gated_worker)

    res = client.post(
        "/api/download/bulk",
        json={"ids": [i["id"] for i in items], "mode": "text"},
        headers=token_headers,
    )
    assert res.status_code == 200
    assert three_running.wait(timeout=5.0)

    cancel_res = client.post("/api/download/cancel", json={}, headers=token_headers)
    assert cancel_res.status_code == 200

    # Release the 3 running workers so they finish cleanly and queued tasks drain.
    release_gate.set()
    assert all_finished.wait(timeout=5.0)

    # Wait briefly for executor to process the cancelled queued runnables.
    deadline = time.time() + 3.0
    while time.time() < deadline:
        if all(state.DOWNLOAD_STATE[f"c_{i}"].get("done") for i in range(6)):
            break
        time.sleep(0.02)

    for i in range(6):
        tid = f"c_{i}"
        st = state.DOWNLOAD_STATE[tid]
        assert st["done"] is True
        if tid in started_ids:
            assert st["progress"] == 100
        else:
            assert st.get("cancelled") is True
            assert st["status"] == "Cancelled"

    assert len(started_ids) == download.MAX_CONCURRENT_DOWNLOADS


# --- 4. Frontend Regression Checks -------------------------------------------


def test_frontend_batch1_controls_and_events():
    repo_root = Path(__file__).resolve().parents[1]
    html = (repo_root / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    js = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((repo_root / "app" / "static" / "js").glob("*.js"))
    )

    for input_id in (
        "lib-filter-pub",
        "lib-filter-media",
        "lib-filter-tags",
        "lib-filter-orig",
        "lib-filter-trans",
    ):
        assert f'id="{input_id}"' in html
        line = next(ln for ln in html.splitlines() if f'id="{input_id}"' in ln)
        assert 'oninput="filterLibrary()"' in line
        assert "onkeyup=" not in line

    for element_id in (
        "lib-clear-filters-btn",
        "lib-bulk-text-btn",
        "lib-bulk-progress",
        "lib-bulk-cancel-btn",
    ):
        assert f'id="{element_id}"' in html

    for symbol in (
        "hasOtherFilters",
        "clearAllLibraryFilters",
        "findCatalogItemForMag",
        "startReaderFullDownload",
        "activeReaderDownload",
        "startBulkTextDownload",
        "cancelBulkDownload",
    ):
        assert symbol in js
