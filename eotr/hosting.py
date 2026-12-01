"""Publishes each day's media to an orphan `media` branch of this (public) repo,
so Instagram can fetch images by URL and later runs can reuse the files.
Only the last few days are kept, and the branch is rewritten each time, so
the repository does not grow.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)
BRANCH = "media"
KEEP_DAYS = 4


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def repo() -> str | None:
    return os.environ.get("GITHUB_REPOSITORY")


def raw_url(day: str, name: str) -> str:
    return f"https://raw.githubusercontent.com/{repo()}/{BRANCH}/{day}/{name}"


def _remote() -> str:
    token = os.environ.get("GITHUB_TOKEN", "")
    return f"https://x-access-token:{token}@github.com/{repo()}.git"


def fetch_day(day: str, dest: Path) -> Path | None:
    """Downloads a day's media folder from the media branch (for later posting runs)."""
    if not repo():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        try:
            _git("clone", "--depth", "1", "--branch", BRANCH, "--filter=blob:none", "--sparse", _remote(), "m", cwd=t)
            _git("sparse-checkout", "set", day, cwd=t / "m")
        except subprocess.CalledProcessError as e:
            log.warning("Could not fetch media branch: %s", e.stderr[:300])
            return None
        src = t / "m" / day
        if not src.exists():
            return None
        dest.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            shutil.copy2(f, dest / f.name)
    return dest


def publish_day(day: str, files: list[Path]) -> bool:
    if not repo():
        log.info("Not on GitHub Actions; skipping media hosting")
        return False
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / "m"
        t.mkdir()
        _git("init", "-q", cwd=t)
        _git("config", "user.name", "eotr-autopilot", cwd=t)
        _git("config", "user.email", "actions@users.noreply.github.com", cwd=t)
        _git("remote", "add", "origin", _remote(), cwd=t)
        old = Path(tmp) / "old"
        try:
            subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", BRANCH, _remote(), str(old)],
                           check=True, capture_output=True)
            days = sorted(p.name for p in old.iterdir() if p.is_dir() and not p.name.startswith("."))
            for d in days[-(KEEP_DAYS - 1):]:
                if d != day:
                    shutil.copytree(old / d, t / d)
        except subprocess.CalledProcessError:
            pass  # first run: branch does not exist yet
        (t / day).mkdir(exist_ok=True)
        for f in files:
            shutil.copy2(f, t / day / f.name)
        (t / "README.md").write_text("Media for the last few days of posts. Rewritten automatically.\n")
        _git("checkout", "-q", "--orphan", BRANCH, cwd=t)
        _git("add", "-A", cwd=t)
        _git("commit", "-q", "-m", f"media for {day}", cwd=t)
        _git("push", "-q", "--force", "origin", BRANCH, cwd=t)
    log.info("Published %d media files to branch %s", len(files), BRANCH)
    return True
