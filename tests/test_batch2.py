"""Unit tests for Batch 2: ZIP LRU cache, multi-column + CJK FTS5 search,
legacy index auto-migration, and _ARTICLE_MAP.json exposure."""

import json
import os
import sqlite3
import zipfile
from pathlib import Path

from app.services import download, metadata, rendering, search, search_index, zip_cache


def _make_zip(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return path


# --- 1. mtime-Keyed ZIP Content LRU Cache ------------------------------------


def test_zip_cache_hit_avoids_reopen_across_page_turns(client, workspace, monkeypatch):
    mag_dir = workspace / "Magazines" / "CacheMag"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    _make_zip(
        mag_dir / "Issue_Data.zip",
        {
            "Issue/metadata.txt": "Magazine Name: Cache Mag\nVersion: 1.0",
            "Issue/Issue_COMPLETE.txt": (
                "[[PAGE_001]]\n#GA-TRANSCRIPTION\nPage one\n\n"
                "[[PAGE_002]]\n#GA-TRANSCRIPTION\nPage two"
            ),
            "Issue/Issue_COORDINATES.json": json.dumps(
                [{"page": 1, "data": [{"text": "Page one", "box": [10, 10, 50, 50]}]}]
            ),
            "Issue/Issue_ARTICLE_MAP.json": json.dumps(
                {
                    "issue_overview": "Cached overview",
                    "articles": [
                        {"title": "Intro", "category": "Feature", "start_page": 1, "end_page": 2}
                    ],
                }
            ),
        },
    )
    metadata.load_metadata_cache()
    zip_cache.clear()

    loads = 0
    real_load = zip_cache._load_bundle

    def counting_load(zip_path, mtime_ns):
        nonlocal loads
        loads += 1
        return real_load(zip_path, mtime_ns)

    monkeypatch.setattr(zip_cache, "_load_bundle", counting_load)

    r1 = client.get("/api/text?mag=CacheMag/Issue.pdf&page=1")
    r2 = client.get("/api/text?mag=CacheMag/Issue.pdf&page=2")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.get_json()["jp"] == "Page one"
    assert r2.get_json()["jp"] == "Page two"
    assert loads == 1


def test_zip_cache_lru_capacity_and_mtime_invalidation(tmp_path):
    zip_cache.clear()
    zips = []
    for i in range(zip_cache.MAX_CACHED_ZIPS + 2):
        zp = _make_zip(tmp_path / f"m{i}.zip", {"metadata.txt": f"Magazine Name: Mag {i}"})
        zips.append(zp)
        zip_cache.get_bundle(zp)

    assert len(zip_cache._CACHE) == zip_cache.MAX_CACHED_ZIPS
    assert str(zips[0].resolve()) not in zip_cache._CACHE
    assert str(zips[1].resolve()) not in zip_cache._CACHE
    assert str(zips[-1].resolve()) in zip_cache._CACHE

    # mtime change invalidates and reloads updated content
    target = zips[-1]
    old_mtime = target.stat().st_mtime_ns
    _make_zip(target, {"metadata.txt": "Magazine Name: Updated Mag"})
    os.utime(target, ns=(target.stat().st_atime_ns, old_mtime + 2_000_000))
    bundle = zip_cache.get_bundle(target)
    assert "Updated Mag" in bundle.raw_meta


def test_zip_cache_eviction_on_save_uninstall_and_download(
    client, token_headers, workspace, monkeypatch
):
    mag_dir = workspace / "Magazines" / "EvictMag"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    zp = _make_zip(
        mag_dir / "Issue_Data.zip",
        {
            "Issue/metadata.txt": "Magazine Name: Evict Mag",
            "Issue/Issue_COMPLETE.txt": "[[PAGE_001]]\n#GA-TRANSCRIPTION\nBefore save",
            "Issue/Issue_COORDINATES.json": json.dumps(
                [{"page": 1, "data": [{"box": [1, 2, 3, 4]}]}]
            ),
        },
    )
    metadata.load_metadata_cache()
    # Populate cache and verify mutating returned coordinates doesn't poison cache
    coords = rendering.load_all_coordinates(mag_dir / "Issue.pdf", zp)
    coords.append({"page": 99, "data": []})
    assert len(rendering.load_all_coordinates(mag_dir / "Issue.pdf", zp)) == 1
    assert str(zp.resolve()) in zip_cache._CACHE

    # Save triggers eviction and refreshed content
    res = client.post(
        "/api/save",
        json={"mag": "EvictMag/Issue.pdf", "page": 1, "jp": "After save", "en": "", "sum": ""},
        headers=token_headers,
    )
    assert res.status_code == 200
    text_res = client.get("/api/text?mag=EvictMag/Issue.pdf&page=1").get_json()
    assert text_res["jp"] == "After save"

    # Download update evicts cache for destination ZIP
    item = {
        "id": "evict_dl",
        "magazine_name": "EvictMag",
        "date": "",
        "issue_name": "",
        "pdf_filename": "Issue.pdf",
        "zip_filename": "Issue_Data.zip",
        "pdf_sources": [],
        "zip_sources": ["zip"],
    }

    def fake_waterfall(task_id, out_path, sources, file_type):
        if file_type == "Data ZIP":
            _make_zip(
                out_path,
                {
                    "metadata.txt": "Magazine Name: EvictMag",
                    "Issue_COMPLETE.txt": "[[PAGE_001]]\n#GA-TRANSCRIPTION\nFrom download",
                },
            )
        else:
            out_path.write_bytes(b"%PDF-1.4")
        return True

    monkeypatch.setattr(download, "download_waterfall", fake_waterfall)
    download.download_worker("evict_dl", item, mode="full")
    dl_zip = workspace / "Magazines" / "EvictMag" / "Issue_Data.zip"
    assert "From download" in zip_cache.get_bundle(dl_zip).complete_pages_by_stem["issue"][1]

    # Uninstall evicts ZIP from cache
    assert str(dl_zip.resolve()) in zip_cache._CACHE
    un_res = client.post(
        "/api/uninstall", json={"pdf_filename": "Issue.pdf"}, headers=token_headers
    )
    assert un_res.status_code == 200
    assert str(dl_zip.resolve()) not in zip_cache._CACHE


# --- 2. Multi-Column FTS5 + Japanese/CJK Substring Search --------------------


def test_legacy_v1_index_auto_migrates_to_v2(workspace):
    data_dir = workspace / "Magazines"
    mag_dir = data_dir / "LegacyMag"
    mag_dir.mkdir()
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    (mag_dir / "Issue_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n#GA-TRANSCRIPTION\n攻略大全XX餓狼伝説SPECIAL\n#GA-TRANSLATION\nFatal Fury",
        encoding="utf-8",
    )

    # Create a legacy v1 single-column DB with user_version = 0
    db_path = search_index.index_db_path()
    legacy = sqlite3.connect(db_path)
    legacy.executescript(
        """
        CREATE VIRTUAL TABLE pages USING fts5(pdf_path UNINDEXED, page UNINDEXED, text);
        CREATE TABLE index_meta (pdf_path TEXT PRIMARY KEY, mtime REAL NOT NULL, indexed_at REAL NOT NULL);
        INSERT INTO pages VALUES ('LegacyMag/Issue.pdf', 1, 'stale');
        INSERT INTO index_meta VALUES ('LegacyMag/Issue.pdf', 1.0, 1.0);
        PRAGMA user_version = 0;
        """
    )
    legacy.close()

    metadata.load_metadata_cache()
    search_index.init_index()
    conn = search_index.get_index()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == search_index.SCHEMA_VERSION

    hits, _ = search.search(
        query="餓狼伝説",
        scope="global",
        inc_jp=True,
        inc_en=True,
        inc_sum=True,
        current_mag="",
        mag_filter="",
        date_start="",
        date_end="",
        tag_filter="",
    )
    assert len(hits) == 1
    assert "<mark>餓狼伝説</mark>" in hits[0]["snippet"]


def test_multicolumn_section_filtering_no_snippet_leak_and_diacritics(workspace):
    data_dir = workspace / "Magazines"
    mag_dir = data_dir / "MultiCol"
    mag_dir.mkdir()
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    (mag_dir / "Issue_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n"
        "#GA-TRANSCRIPTION\n"
        "jpsecret café résumé\n\n"
        "#GA-TRANSLATION\n"
        "ensecret mario english\n\n"
        "#GA-SUMMARY\n"
        "sumsecret overview\n",
        encoding="utf-8",
    )
    metadata.load_metadata_cache()
    search_index.init_index()

    def _run(q, jp=True, en=True, s=True):
        return search.search(
            query=q,
            scope="global",
            inc_jp=jp,
            inc_en=en,
            inc_sum=s,
            current_mag="",
            mag_filter="",
            date_start="",
            date_end="",
            tag_filter="",
        )

    # Unchecked sections never match and never leak into snippets
    assert _run("jpsecret", jp=False, en=True, s=True)[0] == []
    en_hits, _ = _run("ensecret", jp=False, en=True, s=False)
    assert len(en_hits) == 1
    assert "<mark>ensecret</mark>" in en_hits[0]["snippet"]
    assert "jpsecret" not in en_hits[0]["snippet"]
    assert "sumsecret" not in en_hits[0]["snippet"]

    sum_hits, _ = _run("sumsecret", jp=False, en=False, s=True)
    assert len(sum_hits) == 1
    assert "<mark>sumsecret</mark>" in sum_hits[0]["snippet"]
    assert "ensecret" not in sum_hits[0]["snippet"]

    # Diacritics folding still works when restricted to JP only
    dia_hits, _ = _run("cafe resume", jp=True, en=False, s=False)
    assert len(dia_hits) == 1

    # #GA-* headers themselves are stripped and not searchable
    assert _run("TRANSCRIPTION")[0] == []
    assert _run("TRANSLATION")[0] == []
    assert _run("SUMMARY")[0] == []


def test_cjk_trigram_and_short_like_fallback(workspace):
    data_dir = workspace / "Magazines"
    mag_dir = data_dir / "CjkMag"
    mag_dir.mkdir()
    (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
    (mag_dir / "Issue_COMPLETE.txt").write_text(
        "[[PAGE_001]]\n"
        "#GA-TRANSCRIPTION\n"
        "攻略大全XX餓狼伝説SPECIALと龍の拳\n\n"
        "#GA-TRANSLATION\n"
        "Fatal Fury Special\n\n"
        "#GA-SUMMARY\n"
        "特別編サマリー\n",
        encoding="utf-8",
    )
    metadata.load_metadata_cache()
    search_index.init_index()

    def _run(q, jp=True, en=True, s=True):
        return search.search(
            query=q,
            scope="global",
            inc_jp=jp,
            inc_en=en,
            inc_sum=s,
            current_mag="",
            mag_filter="",
            date_start="",
            date_end="",
            tag_filter="",
        )

    # >=3 char unspaced CJK via trigram
    hits4, _ = _run("餓狼伝説")
    assert len(hits4) == 1
    assert "<mark>餓狼伝説</mark>" in hits4[0]["snippet"]

    # 2-char and 1-char CJK via LIKE fallback
    hits2, _ = _run("餓狼")
    assert len(hits2) == 1
    assert "<mark>餓狼</mark>" in hits2[0]["snippet"]

    hits1, _ = _run("龍")
    assert len(hits1) == 1
    assert "<mark>龍</mark>" in hits1[0]["snippet"]

    # Section toggles on CJK queries
    assert _run("特別編", jp=True, en=True, s=False)[0] == []
    sum_hits, _ = _run("特別編", jp=False, en=False, s=True)
    assert len(sum_hits) == 1
    assert "<mark>特別編</mark>" in sum_hits[0]["snippet"]

    # Negation works for both trigram and LIKE fallback
    assert _run("餓狼伝説 -SPECIAL")[0] == []
    assert _run("餓狼 -SPECIAL")[0] == []


# --- 3. _ARTICLE_MAP.json Exposure -------------------------------------------


def test_article_map_exposed_v3_v4_and_loose_override(client, workspace):
    for label, member in (
        ("V3Toc", "Issue_ARTICLE_MAP.json"),
        ("V4Toc", "Issue/Issue_ARTICLE_MAP.json"),
    ):
        mag_dir = workspace / "Magazines" / label
        mag_dir.mkdir(parents=True)
        (mag_dir / "Issue.pdf").write_bytes(b"%PDF-1.4")
        _make_zip(
            mag_dir / "Issue_Data.zip",
            {
                "metadata.txt": f"Magazine Name: {label}",
                "Issue_COMPLETE.txt": "[[PAGE_001]]\n#GA-TRANSCRIPTION\nHello",
                member: json.dumps(
                    {
                        "issue_overview": f"{label} overview",
                        "articles": [
                            {
                                "title": "Feature Story",
                                "category": "Interview",
                                "start_page": 1,
                                "end_page": 4,
                                "summary": "Deep dive",
                            }
                        ],
                    }
                ),
            },
        )

    metadata.load_metadata_cache()
    for label in ("V3Toc", "V4Toc"):
        res = client.get(f"/api/text?mag={label}/Issue.pdf&page=1")
        assert res.status_code == 200
        amap = res.get_json()["article_map"]
        assert amap["issue_overview"] == f"{label} overview"
        assert amap["articles"] == [
            {
                "title": "Feature Story",
                "category": "Interview",
                "start_page": 1,
                "end_page": 4,
                "summary": "Deep dive",
            }
        ]

    # Loose sidecar overrides ZIP article map
    v4_dir = workspace / "Magazines" / "V4Toc"
    (v4_dir / "Issue_ARTICLE_MAP.json").write_text(
        json.dumps(
            {
                "issue_overview": "Loose override",
                "articles": [{"title": "Updated Section", "start_page": 2}],
            }
        ),
        encoding="utf-8",
    )
    res_loose = client.get("/api/text?mag=V4Toc/Issue.pdf&page=1").get_json()
    assert res_loose["article_map"]["issue_overview"] == "Loose override"
    assert res_loose["article_map"]["articles"][0]["end_page"] == 2

    # Malformed article map returns None cleanly without 500
    (v4_dir / "Issue_ARTICLE_MAP.json").write_text("{broken json", encoding="utf-8")
    res_bad = client.get("/api/text?mag=V4Toc/Issue.pdf&page=1")
    assert res_bad.status_code == 200
    assert res_bad.get_json()["article_map"] is None
