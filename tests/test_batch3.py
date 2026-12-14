"""Unit tests for Batch 3: bookmarks locking/no-GET-rewrite, thorough uninstall
sidecar & thumbnail cleanup, and ES module + parity badge wiring."""

import json
import re
import threading
from pathlib import Path

import pymupdf

from app.services import metadata, rendering, state


def _make_pdf(path: Path, pages: int = 1) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=120, height=160)
        page.insert_text((15, 40), f"Page {i + 1}")
    doc.save(str(path))
    doc.close()
    return path


def test_bookmarks_get_does_not_create_or_rewrite_file(client, token_headers, workspace):
    bookmarks_file = workspace / "bookmarks.json"
    assert not bookmarks_file.exists()

    # GET on missing file returns {} without creating bookmarks.json
    res = client.get("/api/bookmarks")
    assert res.status_code == 200
    assert res.get_json() == {}
    assert not bookmarks_file.exists()

    # POST creates bookmarks.json
    post_res = client.post(
        "/api/bookmarks",
        json={"mag": "Mag/a.pdf", "page": "2", "tags": "boss"},
        headers=token_headers,
    )
    assert post_res.status_code == 200
    assert bookmarks_file.exists()
    mtime_after_post = bookmarks_file.stat().st_mtime_ns
    raw_after_post = bookmarks_file.read_text(encoding="utf-8")

    # Subsequent GETs must not rewrite bookmarks.json
    get_res = client.get("/api/bookmarks")
    assert get_res.status_code == 200
    assert "Mag/a.pdf_2" in get_res.get_json()
    assert bookmarks_file.stat().st_mtime_ns == mtime_after_post
    assert bookmarks_file.read_text(encoding="utf-8") == raw_after_post


def test_bookmarks_concurrent_posts_preserve_all_entries(flask_app, token_headers, workspace):
    errors: list[Exception] = []
    barrier = threading.Barrier(8)

    def worker(idx: int) -> None:
        try:
            with flask_app.test_client() as c:
                barrier.wait(timeout=5.0)
                resp = c.post(
                    "/api/bookmarks",
                    json={"mag": "Mag/a.pdf", "page": str(idx), "tags": f"t{idx}"},
                    headers=token_headers,
                )
                assert resp.status_code == 200
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(1, 9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert errors == []
    saved = json.loads((workspace / "bookmarks.json").read_text(encoding="utf-8"))
    assert len(saved) == 8
    for i in range(1, 9):
        assert f"Mag/a.pdf_{i}" in saved


def test_uninstall_removes_loose_sidecars_and_thumbnails(client, token_headers, workspace):
    data_dir = workspace / "Magazines"
    mag_a = data_dir / "TargetMag"
    mag_b = data_dir / "KeepMag"
    mag_a.mkdir()
    mag_b.mkdir()

    pdf_a = _make_pdf(mag_a / "IssueA.pdf")
    _make_pdf(mag_b / "IssueB.pdf")

    # Create all loose sidecars for IssueA
    sidecars = [
        mag_a / "IssueA_COMPLETE.txt",
        mag_a / "IssueA_COORDINATES.json",
        mag_a / "IssueA.metadata.txt",
        mag_a / "IssueA_ARTICLE_MAP.json",
        mag_a / "IssueA_p001.txt",
    ]
    for sc in sidecars:
        sc.write_text("{}", encoding="utf-8")

    metadata.load_metadata_cache()

    # Generate thumbnails for both magazines
    assert client.get("/api/thumb?mag=TargetMag/IssueA.pdf&page=0").status_code == 200
    assert client.get("/api/thumb?mag=KeepMag/IssueB.pdf&page=0").status_code == 200
    thumbs_root = data_dir / rendering.THUMBS_DIRNAME
    assert len(list(thumbs_root.iterdir())) == 2

    res = client.post("/api/uninstall", json={"pdf_filename": "IssueA.pdf"}, headers=token_headers)
    assert res.status_code == 200

    assert not pdf_a.exists()
    for sc in sidecars:
        assert not sc.exists(), f"Sidecar survived uninstall: {sc}"
    assert not mag_a.exists()
    assert "TargetMag/IssueA.pdf" not in state.METADATA_CACHE

    # KeepMag PDF and thumbnails remain intact
    assert (mag_b / "IssueB.pdf").exists()
    assert len(list(thumbs_root.iterdir())) == 1


def test_index_html_loads_es_module_parity_badge_and_window_bindings():
    repo_root = Path(__file__).resolve().parents[1]
    html = (repo_root / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    main_js = (repo_root / "app" / "static" / "js" / "main.js").read_text(encoding="utf-8")

    assert '<script type="module"' in html
    assert 'id="edit-parity-warning"' in html

    handlers = re.findall(r'\bon[a-z]+\s*=\s*"([^"]+)"', html)
    inline_fns = sorted(
        {
            fn
            for h in handlers
            for fn in re.findall(r"\b([a-zA-Z_$][\w$]*)\s*\(", h)
            if fn not in {"if", "select", "stopPropagation"}
        }
    )
    for fn in inline_fns:
        assert re.search(rf"\b{re.escape(fn)}\b", main_js), (
            f"Inline handler {fn}() is missing from main.js window bindings"
        )
