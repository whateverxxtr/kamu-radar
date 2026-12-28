"""XDG-compliant filesystem paths for KamuRadar on Linux."""

from __future__ import annotations

import os
from pathlib import Path


def get_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    path = root / "kamuradar"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    path = root / "kamuradar"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_app_home() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "kamuradar-app"


def get_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base) if base else Path.home() / ".cache"
    path = root / "kamuradar"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_default_db_path() -> Path:
    override = os.environ.get("KAMURADAR_DB_PATH")
    if override:
        p = Path(override)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return get_data_dir() / "kamuradar.db"
