"""repertoire.json: your picked lines, recently drilled lines and Setup choices,
kept between launches.

  lines     the lines ticked on the Setup page ({name, path})
  recent    lines recently trained in the Opening Trainer (newest first, max 8)
  settings  colour, Drill / Sideline / Main Line Only
"""
from __future__ import annotations

import json
import os
import threading
from typing import List, Optional

from chess_trainer.config import data_path
STORE_FILE = data_path("repertoire.json", "REPERTOIRE_FILE")
MAX_RECENT = 8
_LOCK = threading.Lock()


def load() -> dict:
    try:
        with open(STORE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("lines", [])
    data.setdefault("recent", [])
    data.setdefault("settings", {})
    return data


def _save(data: dict) -> None:
    tmp = STORE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STORE_FILE)


def _clean(line: dict) -> Optional[dict]:
    path = [str(m) for m in (line.get("path") or []) if m]
    if not path:
        return None
    return {"name": line.get("name") or None, "path": path}


def save_setup(lines: List[dict], settings: dict) -> None:
    with _LOCK:
        data = load()
        data["lines"] = [c for c in (_clean(l) for l in lines) if c]
        data["settings"].update({k: settings[k] for k in ("color", "drill", "sideline", "main_line_only", "coach", "opponent")
                                 if k in settings})
        _save(data)



def remove(path: List[str]) -> None:
    """Take a line out of My Repertoire (saved picks and recently drilled)."""
    path = [str(m) for m in (path or [])]
    with _LOCK:
        data = load()
        data["lines"] = [l for l in data["lines"] if l.get("path") != path]
        data["recent"] = [l for l in data["recent"] if l.get("path") != path]
        _save(data)


def add_recent(name: Optional[str], path: List[str]) -> None:
    line = _clean({"name": name, "path": path})
    if not line:
        return
    with _LOCK:
        data = load()
        rest = [r for r in data["recent"] if r.get("path") != line["path"]]
        data["recent"] = [line] + rest[:MAX_RECENT - 1]
        _save(data)
