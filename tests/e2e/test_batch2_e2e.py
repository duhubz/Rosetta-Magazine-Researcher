"""Browser E2E tests for Batch 2: CJK substring search, section-filtered snippets,
and _ARTICLE_MAP.json collapsible Articles / TOC navigation."""

from __future__ import annotations

import json

import pytest

from app.services import metadata, search_index
from tests.e2e.conftest import make_pdf_bytes, make_zip_bytes

expect = pytest.importorskip("playwright.sync_api").expect


def test_cjk_search_and_section_filtered_snippets(workspace, live_server, page):
    mag_dir = workspace / "Magazines" / "SearchMag"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(make_pdf_bytes(2))
    (mag_dir / "Issue_Data.zip").write_bytes(
        make_zip_bytes(
            {
                "Issue/metadata.txt": "Magazine Name: Search Mag\nDate: 1994-03",
                "Issue/Issue_COMPLETE.txt": (
                    "[[PAGE_001]]\n"
                    "#GA-TRANSCRIPTION\n"
                    "イントロダクション\n\n"
                    "#GA-TRANSLATION\n"
                    "Intro page\n\n"
                    "[[PAGE_002]]\n"
                    "#GA-TRANSCRIPTION\n"
                    "攻略大全XX餓狼伝説SPECIAL\n\n"
                    "#GA-TRANSLATION\n"
                    "Fatal Fury Special Guide\n\n"
                    "#GA-SUMMARY\n"
                    "Overview of Fatal Fury\n"
                ),
            }
        )
    )
    metadata.load_metadata_cache()
    search_index.init_index()

    page.goto(live_server)
    page.click("#sidebar-toggle")
    expect(page.locator("#panel-search")).to_be_visible()

    # Unspaced Japanese substring search matches page 2 and navigates on click
    page.fill("#search-in", "餓狼伝説")
    page.locator("#search-in").press("Enter")
    expect(page.locator("#search-results .result-item")).to_have_count(1, timeout=5000)
    expect(page.locator("#search-results")).to_contain_text("餓狼伝説")

    page.locator("#search-results .result-item-main").first.click()
    expect(page.locator("#page-num")).to_have_value("2")

    # Section toggle: uncheck Transcription & Summary -> snippet only shows Translation
    page.uncheck("#search-inc-jp")
    page.uncheck("#search-inc-sum")
    page.fill("#search-in", "Fatal")
    page.locator("#search-in").press("Enter")

    expect(page.locator("#search-results .result-item-main small")).to_contain_text(
        "Fatal", timeout=5000
    )
    expect(page.locator("#search-results .result-item")).to_have_count(1)
    snippet_text = page.locator("#search-results .result-item-main small").inner_text()
    assert "Fatal" in snippet_text
    assert "攻略大全" not in snippet_text


def test_article_map_toc_sidebar_and_page_picker(workspace, live_server, page):
    mag_dir = workspace / "Magazines" / "TocMag"
    mag_dir.mkdir(parents=True)
    (mag_dir / "Issue.pdf").write_bytes(make_pdf_bytes(3))
    (mag_dir / "Issue_Data.zip").write_bytes(
        make_zip_bytes(
            {
                "Issue/metadata.txt": "Magazine Name: TOC Mag\nDate: 1995-07",
                "Issue/Issue_COMPLETE.txt": (
                    "[[PAGE_001]]\n#GA-TRANSCRIPTION\nPage One Content\n\n"
                    "[[PAGE_002]]\n#GA-TRANSCRIPTION\nPage Two Content\n\n"
                    "[[PAGE_003]]\n#GA-TRANSCRIPTION\nPage Three Boss Rush\n"
                ),
                "Issue/Issue_ARTICLE_MAP.json": json.dumps(
                    {
                        "issue_overview": "Summer 1995 special issue.",
                        "articles": [
                            {
                                "title": "Intro Feature",
                                "category": "Feature",
                                "start_page": 1,
                                "end_page": 2,
                            },
                            {
                                "title": "Boss Rush",
                                "category": "Strategy",
                                "start_page": 3,
                                "end_page": 3,
                            },
                        ],
                    }
                ),
            }
        )
    )
    metadata.load_metadata_cache()
    search_index.init_index()

    page.goto(live_server)
    expect(page.locator("#jp-box")).to_contain_text("Page One Content")

    # Open sidebar -> expand Articles / TOC -> jump to page 3
    page.click("#sidebar-toggle")
    expect(page.locator("#sidebar-toc")).to_be_visible()
    page.locator("#sidebar-toc summary").click()
    expect(page.locator("#sidebar-toc-body")).to_contain_text("Summer 1995 special issue.")
    expect(page.locator("#sidebar-toc-body .toc-item")).to_have_count(2)

    page.locator("#sidebar-toc-body .toc-item", has_text="P3 · Boss Rush [Strategy]").click()
    expect(page.locator("#page-num")).to_have_value("3")
    expect(page.locator("#jp-box")).to_contain_text("Page Three Boss Rush")

    # Open Page Picker modal -> click Intro Feature -> jumps back to page 1 & closes modal
    page.click("#thumb-btn")
    expect(page.locator("#thumb-overlay")).to_be_visible()
    expect(page.locator("#thumb-toc")).to_be_visible()
    page.locator("#thumb-toc-body .toc-item", has_text="P1–P2 · Intro Feature [Feature]").click()

    expect(page.locator("#thumb-overlay")).to_be_hidden()
    expect(page.locator("#page-num")).to_have_value("1")
    expect(page.locator("#jp-box")).to_contain_text("Page One Content")
