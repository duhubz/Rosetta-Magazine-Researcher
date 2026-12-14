"""Shared Playwright E2E fixtures: headless Chromium, local live server, and mock mirror."""

from __future__ import annotations

import http.server
import io
import socket
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field

import pymupdf
import pytest
from werkzeug.serving import make_server

import app.config as cfg
from app import create_app


def make_pdf_bytes(pages: int = 1) -> bytes:
    """Create a minimal valid PDF in memory."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=200, height=300)
        page.insert_text((20, 50), f"Page {i + 1}")
    data = doc.tobytes()
    doc.close()
    return data


def make_zip_bytes(members: dict[str, str | bytes]) -> bytes:
    """Create a ZIP archive in memory from {member_name: content}."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


@dataclass
class MockMirror:
    """Local HTTP mirror serving in-memory artifacts with optional request gating."""

    port: int
    files: dict[str, bytes] = field(default_factory=dict)
    started_paths: list[str] = field(default_factory=list)
    before_serve: Callable[[str], None] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def url(self, path: str) -> str:
        if not path.startswith("/"):
            path = "/" + path
        return f"http://127.0.0.1:{self.port}{path}"

    def started_count(self) -> int:
        with self._lock:
            return len(self.started_paths)


@pytest.fixture
def mock_mirror():
    """Starts a local threaded HTTP mirror on an ephemeral localhost port."""
    holder: dict[str, MockMirror] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            mirror = holder["instance"]
            with mirror._lock:
                mirror.started_paths.append(path)
            if mirror.before_serve is not None:
                mirror.before_serve(path)
            payload = mirror.files.get(path)
            if payload is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args) -> None:
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    mirror = MockMirror(port=server.server_address[1])
    holder["instance"] = mirror

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield mirror
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def live_server(workspace, monkeypatch):
    """Runs the real Flask app on a free localhost port backed by the temp workspace."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    monkeypatch.setattr(cfg, "server_port", lambda: port)
    monkeypatch.setattr(cfg, "catalog_urls", lambda: [])
    monkeypatch.setattr(cfg, "allow_downloads_from_any_host", lambda: True)
    monkeypatch.setattr(cfg, "update_check_enabled", lambda: False)

    application = create_app()
    application.config.update(TESTING=True)
    server = make_server("127.0.0.1", port, application, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.fixture(scope="session")
def browser():
    """Session-scoped headless Chromium browser for E2E tests."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip(f"Playwright Chromium browser unavailable: {exc}")
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def page(browser):
    """Fresh page per test; fails if any uncaught JS pageerror occurs."""
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    context.add_init_script("localStorage.setItem('seenAIDisclaimer', 'true');")
    pg = context.new_page()
    page_errors: list[str] = []
    pg.on("pageerror", lambda exc: page_errors.append(str(exc)))
    try:
        yield pg
    finally:
        context.close()
        assert page_errors == [], f"Uncaught browser JS errors: {page_errors}"
