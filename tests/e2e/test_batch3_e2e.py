"""Browser E2E tests for Batch 3: native ES module boot and Edit Mode parity badge."""

from __future__ import annotations

import pytest

from app.services import metadata
from tests.e2e.conftest import make_pdf_bytes, make_zip_bytes

expect = pytest.importorskip("playwright.sync_api").expect


def test_es_modules_boot_and_edit_parity_warning_badge(workspace, live_server, page):
    mag_dir = workspace / "Magazines" / "ParityMag"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(make_pdf_bytes(1))
    (mag_dir / "Issue_Data.zip").write_bytes(
        make_zip_bytes(
            {
                "Issue/metadata.txt": "Magazine Name: Parity Mag\nDate: 1996-01",
                "Issue/Issue_COMPLETE.txt": (
                    "[[PAGE_001]]\n"
                    "#GA-TRANSCRIPTION\n"
                    "最初の段落\n\n"
                    "二番目の段落\n\n"
                    "#GA-TRANSLATION\n"
                    "First paragraph\n\n"
                    "Second paragraph\n\n"
                    "#GA-SUMMARY\n"
                    "Page summary\n"
                ),
            }
        )
    )
    metadata.load_metadata_cache()

    page.goto(live_server)
    expect(page.locator("#jp-box")).to_contain_text("最初の段落")
    expect(page.locator("#en-box")).to_contain_text("First paragraph")
    expect(page.locator("#edit-parity-warning")).to_be_hidden()

    # Enter Edit Mode: 2 JP blocks vs 2 EN blocks -> parity badge stays hidden
    page.click("#edit-btn")
    expect(page.locator("#en-edit")).to_be_visible()
    expect(page.locator("#edit-parity-warning")).to_be_hidden()

    # Add a 3rd paragraph in EN -> parity mismatch badge appears immediately
    page.fill("#en-edit", "First paragraph\n\nSecond paragraph\n\nThird extra paragraph")
    expect(page.locator("#edit-parity-warning")).to_be_visible()
    expect(page.locator("#edit-parity-warning")).to_contain_text("2 JP vs 3 EN")

    # Restore parity to 2 paragraphs -> parity badge disappears
    page.fill("#en-edit", "First paragraph\n\nSecond paragraph")
    expect(page.locator("#edit-parity-warning")).to_be_hidden()

    # Save still works cleanly through ES modules
    page.click("#save-btn")
    expect(page.locator("#save-btn")).to_contain_text("Saved!", timeout=5000)
