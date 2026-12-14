"""Browser E2E tests for Batch 1 UX fixes & data integrity."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from tests.e2e.conftest import make_pdf_bytes, make_zip_bytes

expect = pytest.importorskip("playwright.sync_api").expect


def _write_catalog(workspace: Path, items: list[dict]) -> None:
    (workspace / "catalog.json").write_text(json.dumps(items), encoding="utf-8")


def test_library_filters_without_mag_name_and_clear_filters(workspace, live_server, page):
    # Pre-install one issue at v1.0 so the catalog's v2.0 entry triggers Update Available.
    installed_dir = workspace / "Magazines" / "RetroMag"
    installed_dir.mkdir(parents=True)
    (installed_dir / "Retro_1975.pdf").write_bytes(make_pdf_bytes(1))
    (installed_dir / "Retro_1975.metadata.txt").write_text(
        "Magazine Name: Retro Mag\nPublisher: ASCII\nDate: 1975-06-01\nVersion: 1.0\n",
        encoding="utf-8",
    )

    _write_catalog(
        workspace,
        [
            {
                "id": "retro_75",
                "magazine_name": "Retro Mag",
                "publisher": "ASCII",
                "date": "1975-06-01",
                "issue_name": "Issue 1",
                "version": "2.0",
                "media_type": "Magazine",
                "tags": ["arcade"],
                "original_language": "Japanese",
                "translated_language": "English",
                "pdf_filename": "Retro_1975.pdf",
                "zip_filename": "Retro_1975_Data.zip",
                "pdf_sources": [],
                "zip_sources": [],
            },
            {
                "id": "famitsu_94",
                "magazine_name": "Famitsu",
                "publisher": "Shogakukan",
                "date": "1994-11-15",
                "issue_name": "Nov 94",
                "version": "1.0",
                "media_type": "Weekly",
                "tags": ["snes"],
                "original_language": "Japanese",
                "translated_language": "English",
                "pdf_filename": "Famitsu_94.pdf",
                "zip_filename": "Famitsu_94_Data.zip",
                "pdf_sources": [],
                "zip_sources": ["https://archive.org/download/dummy/f94.zip"],
            },
            {
                "id": "adult_99",
                "magazine_name": "Adult Secret Mag",
                "publisher": "OtherPub",
                "date": "1999-01-01",
                "issue_name": "Special",
                "version": "1.0",
                "adult_content": True,
                "pdf_filename": "Adult_99.pdf",
                "zip_filename": "Adult_99_Data.zip",
                "pdf_sources": [],
                "zip_sources": [],
            },
        ],
    )

    page.goto(live_server)
    page.click("#lib-btn")
    expect(page.locator("#library-overlay")).to_be_visible()

    # Default Library view: pills visible (18+ hidden), Update All button already visible.
    expect(page.locator("#lib-mag-list")).to_be_visible()
    expect(page.locator("#lib-grid")).to_be_hidden()
    expect(page.locator("#lib-update-all-btn")).to_be_visible()
    pills_text = page.locator("#lib-mag-list").inner_text()
    assert "Retro Mag" in pills_text
    assert "Famitsu" in pills_text
    assert "Adult Secret Mag" not in pills_text

    # Checking 18+ reveals Adult Secret Mag pill.
    page.check("#lib-filter-adult")
    expect(page.locator("#lib-mag-list")).to_contain_text("Adult Secret Mag")
    page.uncheck("#lib-filter-adult")

    # Date-range filter with Magazine Name empty -> grid renders matching 1970s issue.
    page.fill("#lib-date-start", "1970-01-01")
    page.fill("#lib-date-end", "1979-12-31")
    page.locator("#lib-date-end").press("Enter")

    expect(page.locator("#lib-grid")).to_be_visible()
    expect(page.locator("#lib-mag-list")).to_be_hidden()
    expect(page.locator("#lib-clear-filters-btn")).to_be_visible()
    expect(page.locator("#lib-grid .lib-card")).to_have_count(1)
    expect(page.locator("#lib-grid")).to_contain_text("Retro Mag")

    # Clear Filters button restores pill index and clears inputs.
    page.click("#lib-clear-filters-btn")
    expect(page.locator("#lib-mag-list")).to_be_visible()
    expect(page.locator("#lib-grid")).to_be_hidden()
    expect(page.locator("#lib-date-start")).to_have_value("")
    expect(page.locator("#lib-date-end")).to_have_value("")

    # Publisher input triggers via `input` (datalist click simulation without keyup).
    page.locator("#lib-filter-pub").evaluate(
        "el => { el.value = 'Shogakukan'; el.dispatchEvent(new Event('input', { bubbles: true })); }"
    )
    expect(page.locator("#lib-grid")).to_be_visible()
    expect(page.locator("#lib-grid .lib-card")).to_have_count(1)
    expect(page.locator("#lib-grid")).to_contain_text("Famitsu")

    # Unmatched filter shows empty state with Clear Filters button.
    page.fill("#lib-filter-tags", "no-such-tag-xyz")
    expect(page.locator("#lib-grid")).to_contain_text("No issues match the current filters.")
    page.locator("#lib-grid button", has_text="Clear Filters").click()
    expect(page.locator("#lib-mag-list")).to_be_visible()


def test_reader_inline_download_full_pdf_replaces_text_only_in_place(
    workspace, mock_mirror, live_server, page
):
    mag_dir = workspace / "Magazines" / "Text Mag" / "1992-05 - Vol 1"
    mag_dir.mkdir(parents=True)

    coords = [
        {
            "page": 1,
            "data": [{"text": "Sample headline", "box": [100, 100, 300, 400]}],
        }
    ]
    zip_bytes = make_zip_bytes(
        {
            "metadata.txt": (
                "Magazine Name: Text Mag\nDate: 1992-05\nIssue Name: Vol 1\n"
                "Pdf Filename: Issue.pdf\n"
            ),
            "Issue_COMPLETE.txt": (
                "[[PAGE_001]]\n#GA-TRANSCRIPTION\nSample headline\n\n"
                "#GA-TRANSLATION\nTranslated headline\n\n#GA-SUMMARY\nSummary line"
            ),
            "Issue_COORDINATES.json": json.dumps(coords),
        }
    )
    (mag_dir / "Issue_Data.zip").write_bytes(zip_bytes)

    mock_mirror.files["/Issue.pdf"] = make_pdf_bytes(1)
    mock_mirror.files["/Issue_Data.zip"] = zip_bytes

    _write_catalog(
        workspace,
        [
            {
                "id": "text_mag_01",
                "magazine_name": "Text Mag",
                "date": "1992-05",
                "issue_name": "Vol 1",
                "version": "1.0",
                "pdf_filename": "Issue.pdf",
                "zip_filename": "Issue_Data.zip",
                "pdf_sources": [mock_mirror.url("/Issue.pdf")],
                "zip_sources": [mock_mirror.url("/Issue_Data.zip")],
            }
        ],
    )

    page.goto(live_server)

    # Text-only placeholder + inline Download Full Version (PDF) button appear in reader.
    expect(page.locator("#img-fallback")).to_be_visible()
    expect(page.locator("#reader-dl-full-btn")).to_be_visible()
    expect(page.locator("#jp-box")).to_contain_text("Sample headline")

    page.click("#reader-dl-full-btn")

    # Wait for in-place completion: page image loads, fallback hides, spatial box renders.
    expect(page.locator("#img-fallback")).to_be_hidden(timeout=10000)
    expect(page.locator("#page-img")).to_be_visible(timeout=10000)
    page.wait_for_function(
        "() => { const img = document.getElementById('page-img'); return img && img.complete && img.naturalWidth > 0; }"
    )
    expect(page.locator("#img-container .spatial-box")).to_have_count(1, timeout=10000)


def test_library_bulk_text_download_and_cancel(workspace, mock_mirror, live_server, page):
    gate = threading.Event()
    three_started = threading.Event()
    started_count = 0
    count_lock = threading.Lock()

    def before_serve(path: str) -> None:
        nonlocal started_count
        with count_lock:
            started_count += 1
            if started_count >= 3:
                three_started.set()
        gate.wait(timeout=10.0)

    mock_mirror.before_serve = before_serve

    catalog_items = []
    for idx in range(5):
        pub = "Alpha" if idx < 3 else "Beta"
        zip_path = f"/Item_{idx}_Data.zip"
        mock_mirror.files[zip_path] = make_zip_bytes(
            {
                "metadata.txt": (
                    f"Magazine Name: Bulk Mag {idx}\nPublisher: {pub}\n"
                    f"Pdf Filename: Item_{idx}.pdf\n"
                ),
                f"Item_{idx}_COMPLETE.txt": f"[[PAGE_001]]\n#GA-TRANSCRIPTION\nText {idx}",
            }
        )
        catalog_items.append(
            {
                "id": f"bulk_{idx}",
                "magazine_name": f"Bulk Mag {idx}",
                "publisher": pub,
                "date": "1995-01-01",
                "issue_name": f"Issue {idx}",
                "version": "1.0",
                "pdf_filename": f"Item_{idx}.pdf",
                "zip_filename": f"Item_{idx}_Data.zip",
                "pdf_sources": [],
                "zip_sources": [mock_mirror.url(zip_path)],
            }
        )

    _write_catalog(workspace, catalog_items)

    page.goto(live_server)
    expect(page.locator("#library-overlay")).to_be_visible(timeout=5000)

    # Unfiltered label shows all 5 eligible items; filtering updates label to 3.
    expect(page.locator("#lib-bulk-text-btn")).to_have_text("📄 Download All Text (5)")
    page.fill("#lib-filter-pub", "Alpha")
    expect(page.locator("#lib-bulk-text-btn")).to_have_text("📄 Download Filtered Text (3)")
    page.click("#lib-clear-filters-btn")
    expect(page.locator("#lib-bulk-text-btn")).to_have_text("📄 Download All Text (5)")

    # Start bulk download -> confirm modal -> progress bar appears.
    page.click("#lib-bulk-text-btn")
    expect(page.locator("#confirm-modal-overlay")).to_be_visible()
    page.click("#confirm-modal-confirm")
    expect(page.locator("#lib-bulk-progress")).to_be_visible()

    # Wait until the bounded pool (3 workers) hits the mock mirror, then cancel queued items.
    assert three_started.wait(timeout=8.0), "Bounded pool did not start 3 concurrent downloads"
    with page.expect_response("**/api/download/cancel"):
        page.click("#lib-bulk-cancel-btn")

    # Release the 3 active workers; remaining 2 queued items were cancelled cleanly.
    gate.set()

    deadline = time.time() + 10.0
    while time.time() < deadline:
        text = page.locator("#lib-bulk-status").inner_text()
        if "3 / 5" in text and "cancelled" in text.lower():
            break
        time.sleep(0.1)

    status_text = page.locator("#lib-bulk-status").inner_text()
    assert "3 / 5" in status_text
    assert "2 cancelled" in status_text

    installed_zips = list((workspace / "Magazines").rglob("*_Data.zip"))
    assert len(installed_zips) == 3
