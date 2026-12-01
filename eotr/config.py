"""Loads config.yaml and secrets from the environment (GitHub Secrets)."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: Path | None = None) -> dict:
    with open(path or ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def secret(name: str, default: str | None = None) -> str | None:
    """Read a secret from the environment. Empty strings count as missing."""
    value = os.environ.get(name, "").strip()
    return value or default


def have(*names: str) -> bool:
    return all(secret(n) for n in names)
