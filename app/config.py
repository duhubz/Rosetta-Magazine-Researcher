"""
Configuration Loader
Handles portable path resolution and deep-merging of yaml configurations.
"""

import sys
from pathlib import Path
from typing import Any  # Added Optional here to fix the NameError

# --- PORTABLE PATH LOGIC ---
if getattr(sys, "frozen", False):
    # If running as a bundled executable
    exe_path = Path(sys.executable).resolve()

    # MAC BUNDLE FIX:
    # If we are inside a Mac .app (Rosetta.app/Contents/MacOS/Rosetta)
    # we need to step up 3 levels to get to the folder containing the .app
    ROOT_DIR = exe_path.parents[3] if "Contents/MacOS" in str(exe_path) else exe_path.parent
else:
    # If running in a dev environment
    ROOT_DIR = Path(__file__).resolve().parent.parent

_config: dict[str, Any] | None = None

# Hosts the backend is allowed to fetch from (catalogs, covers, and
# magazine/data-ZIP download sources). Overridable via config.yaml:
# security.allowed_fetch_hosts
DEFAULT_ALLOWED_FETCH_HOSTS = [
    "gamingalexandria.com",
    "www.gamingalexandria.com",
    "archive.org",
    "*.archive.org",
    "mega.nz",
    "mega.io",
    "mega.co.nz",
    "*.mega.co.nz",
    "api.github.com",
]


def _default_config() -> dict[str, Any]:
    """Provides fallback values if config.yaml is missing."""
    return {
        "server": {"port": 18028, "dev_mode": False},
        "paths": {
            "data_dir": "Magazines",
            "bookmarks_file": "bookmarks.json",
            "catalog_file": "catalog.json",
            "catalogs_dir": "Catalogs",
            "covers_dir": "Covers",
        },
        "catalog": {
            "urls": [
                "https://www.gamingalexandria.com/ga-researcher/catalog.json",
                "https://archive.org/download/ga-researcher-files/catalog.json",
            ]
        },
        "download": {
            "timeout_seconds": 60,
            "catalog_fetch_timeout": 10,
            "cover_fetch_timeout": 5,
            "max_concurrent": 3,
        },
        "heartbeat": {
            "shutdown_after_idle_seconds": 180,
            "check_interval_seconds": 5,
            "close_grace_seconds": 20,
        },
        "search": {
            "index_file": ".rosetta_index.db",
            "rebuild_on_startup": False,
        },
        "pdf_cache": {
            "max_open_documents": 2,
        },
        "zip_cache": {
            "max_entries": 8,
        },
        "security": {
            "allowed_fetch_hosts": list(DEFAULT_ALLOWED_FETCH_HOSTS),
            "allow_downloads_from_any_host": False,
            "update_check_enabled": True,
            "update_check_url": "https://api.github.com/repos/duhubz/Rosetta-Magazine-Researcher/releases/latest",
            "max_redirects": 5,
        },
    }


def get_config() -> dict[str, Any]:
    """Return the loaded configuration (cached)."""
    global _config
    if _config is None:
        try:
            import yaml

            config = _default_config()
            for filename in ("config.yaml", "config.local.yaml"):
                p = ROOT_DIR / filename
                if p.exists():
                    with open(p, encoding="utf-8") as f:
                        loaded = yaml.safe_load(f) or {}
                        # Recursive update
                        for k, v in loaded.items():
                            if isinstance(v, dict) and k in config:
                                config[k].update(v)
                            else:
                                config[k] = v
            _config = config
        except ImportError:
            # Fallback if PyYAML is not installed
            _config = _default_config()
    return _config


def get_path(key: str) -> Path:
    """Resolve a path key (e.g. data_dir) to an absolute Path relative to ROOT_DIR."""
    paths = get_config().get("paths", {})
    value = paths.get(key, "")
    return (ROOT_DIR / value).resolve()


# --- CONVENIENCE ACCESSORS ---
def data_dir() -> Path:
    return get_path("data_dir")


def bookmarks_file() -> Path:
    return get_path("bookmarks_file")


def catalog_file() -> Path:
    return get_path("catalog_file")


def catalogs_dir() -> Path:
    return get_path("catalogs_dir")


def covers_dir() -> Path:
    return get_path("covers_dir")


def catalog_urls() -> list[str]:
    return get_config().get("catalog", {}).get("urls", [])


def server_port() -> int:
    return int(get_config().get("server", {}).get("port", 18028))


def server_dev_mode() -> bool:
    return bool(get_config().get("server", {}).get("dev_mode", False))


def download_timeout() -> int:
    return int(get_config().get("download", {}).get("timeout_seconds", 60))


def catalog_fetch_timeout() -> int:
    return int(get_config().get("download", {}).get("catalog_fetch_timeout", 10))


def cover_fetch_timeout() -> int:
    return int(get_config().get("download", {}).get("cover_fetch_timeout", 5))


def download_max_concurrent() -> int:
    return max(1, int(get_config().get("download", {}).get("max_concurrent", 3)))


def heartbeat_shutdown_seconds() -> int:
    return int(get_config().get("heartbeat", {}).get("shutdown_after_idle_seconds", 180))


def heartbeat_check_interval() -> int:
    return int(get_config().get("heartbeat", {}).get("check_interval_seconds", 5))


def heartbeat_close_grace_seconds() -> int:
    return int(get_config().get("heartbeat", {}).get("close_grace_seconds", 20))


def search_index_file() -> str:
    return str(get_config().get("search", {}).get("index_file", ".rosetta_index.db"))


def search_rebuild_on_startup() -> bool:
    return bool(get_config().get("search", {}).get("rebuild_on_startup", False))


def pdf_cache_max_open_documents() -> int:
    return int(get_config().get("pdf_cache", {}).get("max_open_documents", 2))


def zip_cache_max_entries() -> int:
    return max(1, int(get_config().get("zip_cache", {}).get("max_entries", 8)))


def allowed_fetch_hosts() -> list[str]:
    hosts = get_config().get("security", {}).get("allowed_fetch_hosts")
    return list(hosts) if hosts else list(DEFAULT_ALLOWED_FETCH_HOSTS)


def allow_downloads_from_any_host() -> bool:
    """Advanced opt-out: skip the host allowlist for magazine/ZIP downloads.

    Only affects pdf_sources/zip_sources fetches; schemes other than
    http/https are always rejected regardless of this flag.
    """
    return bool(get_config().get("security", {}).get("allow_downloads_from_any_host", False))


def update_check_enabled() -> bool:
    """Return whether the startup update check is enabled."""
    return bool(get_config().get("security", {}).get("update_check_enabled", True))


def update_check_url() -> str:
    """Return the URL used for checking the latest release."""
    return str(
        get_config()
        .get("security", {})
        .get(
            "update_check_url",
            "https://api.github.com/repos/duhubz/Rosetta-Magazine-Researcher/releases/latest",
        )
    )


def max_redirects() -> int:
    """Maximum HTTP redirects followed per fetch (utils.safe_urlopen).

    Every redirect hop is re-validated against the fetch allowlist before
    it is followed.
    """
    return int(get_config().get("security", {}).get("max_redirects", 5))
