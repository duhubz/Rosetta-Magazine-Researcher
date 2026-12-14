"""Browser E2E test verifying Update All routes through POST /api/download/bulk
and verified SHA-256/size integrity installs cleanly."""

from __future__ import annotations

import hashlib
import json
import time
import zipfile
from pathlib import Path

import pytest

from tests.e2e.conftest import make_pdf_bytes, make_zip_bytes

expect = pytest.importorskip("playwright.sync_api").expect


def test_update_all_routes_through_bulk_queue_with_progress(
    workspace, mock_mirror, live_server, page
):
    catalog_items = []
    expected_zips: list[Path] = []

    for idx in range(2):
        mag_dir = workspace / "Magazines" / f"UpdateMag {idx}" / f"1993-0{idx + 1} - Vol {idx}"
        mag_dir.mkdir(parents=True)
        pdf_name = f"Upd_{idx}.pdf"
        zip_name = f"Upd_{idx}_Data.zip"

        old_pdf = make_pdf_bytes(1)
        (mag_dir / pdf_name).write_bytes(old_pdf)
        (mag_dir / zip_name).write_bytes(
            make_zip_bytes(
                {
                    "metadata.txt": (
                        f"Magazine Name: UpdateMag {idx}\n"
                        f"Date: 1993-0{idx + 1}\n"
                        f"Issue Name: Vol {idx}\n"
                        "Version: 1.0\n"
                        f"Pdf Filename: {pdf_name}\n"
                    ),
                    f"Upd_{idx}_COMPLETE.txt": f"[[PAGE_001]]\n#GA-TRANSCRIPTION\nOld {idx}",
                }
            )
        )
        zip_path = mag_dir / zip_name
        expected_zips.append(zip_path)

        new_zip = make_zip_bytes(
            {
                "metadata.txt": (
                    f"Magazine Name: UpdateMag {idx}\n"
                    f"Date: 1993-0{idx + 1}\n"
                    f"Issue Name: Vol {idx}\n"
                    "Version: 2.0\n"
                    f"Pdf Filename: {pdf_name}\n"
                ),
                f"Upd_{idx}_COMPLETE.txt": f"[[PAGE_001]]\n#GA-TRANSCRIPTION\nUpdated {idx}",
            }
        )
        zip_mirror_path = f"/{zip_name}"
        mock_mirror.files[zip_mirror_path] = new_zip

        catalog_items.append(
            {
                "id": f"upd_{idx}",
                "magazine_name": f"UpdateMag {idx}",
                "date": f"1993-0{idx + 1}",
                "issue_name": f"Vol {idx}",
                "version": "2.0",
                "pdf_filename": pdf_name,
                "zip_filename": zip_name,
                "pdf_sources": [],
                "zip_sources": [mock_mirror.url(zip_mirror_path)],
                "zip_sha256": hashlib.sha256(new_zip).hexdigest(),
                "zip_size": len(new_zip),
            }
        )

    (workspace / "catalog.json").write_text(json.dumps(catalog_items), encoding="utf-8")

    page.goto(live_server)
    page.click("#lib-btn")
    expect(page.locator("#library-overlay")).to_be_visible()
    expect(page.locator("#lib-update-all-btn")).to_be_visible()

    page.click("#lib-update-all-btn")
    expect(page.locator("#confirm-modal-overlay")).to_be_visible()

    with page.expect_request("**/api/download/bulk") as req_info:
        page.click("#confirm-modal-confirm")

    payload = req_info.value.post_data_json
    assert payload["mode"] == "full"
    assert set(payload["ids"]) == {"upd_0", "upd_1"}

    expect(page.locator("#lib-bulk-progress")).to_be_visible()

    deadline = time.time() + 15.0
    while time.time() < deadline:
        all_updated = True
        for zp in expected_zips:
            with zipfile.ZipFile(zp, "r") as zf:
                meta = zf.read("metadata.txt").decode("utf-8")
                if "Version: 2.0" not in meta:
                    all_updated = False
                    break
        if all_updated:
            break
        time.sleep(0.1)

    for zp in expected_zips:
        with zipfile.ZipFile(zp, "r") as zf:
            assert "Version: 2.0" in zf.read("metadata.txt").decode("utf-8")

    expect(page.locator("#lib-update-all-btn")).to_be_hidden(timeout=5000)
