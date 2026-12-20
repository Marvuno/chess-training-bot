"""Shared paths and settings helpers.

Everything personal lives in the ``data/`` folder at the project root (or in
``DATA_DIR`` if set). Files from older versions that sit in the project root
are moved into ``data/`` automatically the first time they are needed.
"""
from __future__ import annotations

import os
import shutil
from typing import Optional

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:  # read .env once, for every module that imports this one
    from dotenv import load_dotenv
    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
except ImportError:
    pass

DATA_DIR = os.getenv("DATA_DIR") or os.path.join(PROJECT_ROOT, "data")


def data_path(name: str, env: Optional[str] = None) -> str:
    """Path of a personal data file, e.g. data_path("training_log.json").

    ``env`` names an optional variable that overrides the path. A file still in
    the project root from an older version is moved into data/.
    """
    if env and os.getenv(env):
        return os.getenv(env)
    path = os.path.join(DATA_DIR, name)
    if not os.path.exists(path):
        old = os.path.join(PROJECT_ROOT, name)
        if os.path.exists(old):
            os.makedirs(DATA_DIR, exist_ok=True)
            try:
                shutil.move(old, path)
                print(f"[data] moved {name} into data/")
            except OSError as e:
                print(f"[data] could not move {name} into data/ ({e}); using the old location")
                return old
    os.makedirs(DATA_DIR, exist_ok=True)
    return path


DATA_FILES = ("opening_book.json", "opening_book_deepened.json", "bot_strength.json", "training_log.json",
              "my_games.json", "lichess_db_cache.json", "repertoire.json", "game_reviews.json", "tournaments.json")


def migrate_data() -> None:
    """Move every personal file an older version left in the project root into data/
    at start-up (not only when a feature first needs it)."""
    for name in DATA_FILES:
        if os.path.exists(os.path.join(PROJECT_ROOT, name)):
            data_path(name)


migrate_data()


# Engines live in engines/ (older installs: stockfish/ and maia3-env/ in the project root still work)
ENGINES_DIR = os.path.join(PROJECT_ROOT, "engines")
_SF_EXE = "stockfish-windows-x86-64-universal.exe"
BUNDLED_STOCKFISH = next((p for p in (os.path.join(ENGINES_DIR, "stockfish", _SF_EXE),
                                      os.path.join(PROJECT_ROOT, "stockfish", _SF_EXE)) if os.path.isfile(p)),
                         os.path.join(ENGINES_DIR, "stockfish", _SF_EXE))


def stockfish_path() -> Optional[str]:
    """STOCKFISH_PATH if set, else the Stockfish shipped in engines/stockfish/ (Windows),
    else one installed on the system."""
    env_path = os.getenv("STOCKFISH_PATH")
    if env_path:
        if not os.path.isabs(env_path):
            env_path = os.path.join(PROJECT_ROOT, env_path)
        if os.path.isfile(env_path):
            return env_path
        moved = os.path.join(ENGINES_DIR, os.path.relpath(env_path, PROJECT_ROOT))  # path from before engines/
        if os.path.isfile(moved):
            return moved
    if os.name == "nt" and os.path.isfile(BUNDLED_STOCKFISH):
        return BUNDLED_STOCKFISH
    for p in ("/usr/games/stockfish", "/usr/local/bin/stockfish", "/opt/homebrew/bin/stockfish"):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which("stockfish")


BACKUP_DIR = os.path.join(PROJECT_ROOT, "backups")
BACKUP_KEEP = 7             # days of backups kept
BACKUP_SKIP = {"opening_book.json"}   # shipped with the app, no need to back up


def backup_data() -> Optional[str]:
    """Zip data/ to backups/data-YYYY-MM-DD.zip once per day (the first launch of the
    day, so a later bad save can't overwrite it). Keeps the last BACKUP_KEEP days."""
    import zipfile
    from datetime import date
    if not env_on("BACKUP"):
        return None
    if not os.path.isdir(DATA_DIR):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    target = os.path.join(BACKUP_DIR, f"data-{date.today().isoformat()}.zip")
    if not os.path.exists(target):
        tmp = target + ".tmp"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(os.listdir(DATA_DIR)):
                full = os.path.join(DATA_DIR, name)
                if os.path.isfile(full) and name not in BACKUP_SKIP and not name.endswith(".tmp"):
                    z.write(full, arcname=name)
        os.replace(tmp, target)
    old = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("data-") and f.endswith(".zip"))
    for f in old[:-BACKUP_KEEP]:
        try:
            os.remove(os.path.join(BACKUP_DIR, f))
        except OSError:
            pass
    return target


def maia_uci_path() -> Optional[str]:
    """Maia-3 (optional add-on): MAIA_UCI_PATH if set, else engines/maia3-env (or maia3-env in the
    project root, where earlier versions installed it)."""
    override = (os.getenv("MAIA_UCI_PATH") or "").strip().strip('"')
    if override:
        return override if os.path.exists(override) else None
    for base in (ENGINES_DIR, PROJECT_ROOT):
        for rel in (("maia3-env", "Scripts", "maia3-uci.exe"), ("maia3-env", "bin", "maia3-uci")):
            path = os.path.join(base, *rel)
            if os.path.exists(path):
                return path
    return None


# The bot's display name in the app, chat messages and game records.
# (Its Lichess account name is separate - see LICHESS_BOT_NAME.)
BOT_NAME = (os.getenv("BOT_DISPLAY_NAME") or "Castle").strip() or "Castle"


def env_on(name: str, default: str = "on") -> bool:
    return (os.getenv(name) or default).strip().lower() not in ("off", "0", "false", "no")
