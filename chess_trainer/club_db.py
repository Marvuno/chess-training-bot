"""Lichess player database ("club level") lookups, for realistic unusual moves.

Asks Lichess's opening explorer (lichess games, not masters) about ONE position
at a time and caches answers in ``lichess_db_cache.json``, so it's small and
only grows with the positions you actually drill. Needs internet + a Lichess
token (LICHESS_BOT_TOKEN); if either is missing it quietly returns nothing.

.env (optional):
  LICHESS_DB_RATINGS  rating bands (default "1800,2000,2200" = players rated 1800-2499;
                      each band is a lower bound: 2200 covers 2200-2499, add 2500 for 2500+)
  LICHESS_DB_SPEEDS   default "blitz,rapid"
"""
from __future__ import annotations

import json
import os
import threading
from typing import List, Optional

import chess
import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_FILE = os.getenv("LICHESS_DB_CACHE", os.path.join(PROJECT_ROOT, "lichess_db_cache.json"))
URL = "https://explorer.lichess.ovh/lichess"
BANDS = [400, 1000, 1200, 1400, 1600, 1800, 2000, 2200, 2500]

_lock = threading.Lock()
_cache: Optional[dict] = None
_failed_once = False
_cooldown_until = 0.0
COOLDOWN = 10 * 60  # after a failed lookup, pause club lookups for 10 minutes


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                _cache = json.load(f)
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save() -> None:
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_cache, f)
    os.replace(tmp, CACHE_FILE)


DEFAULT_BANDS = "1800,2000,2200"


def rating_bands() -> str:
    """Rating bands of club games to draw unusual moves from (LICHESS_DB_RATINGS
    in .env, default 1800,2000,2200)."""
    return (os.getenv("LICHESS_DB_RATINGS") or "").strip() or DEFAULT_BANDS


def moves(seq: List[str]) -> Optional[List[dict]]:
    """[{'uci', 'games'}...] for the position after ``seq`` at club level, or None."""
    global _failed_once, _cooldown_until
    speeds = os.getenv("LICHESS_DB_SPEEDS", "blitz,rapid")
    bands = rating_bands()
    key = f"{bands}|{speeds}|{' '.join(seq)}"
    with _lock:
        cache = _load()
        if key in cache:
            return cache[key]
    token = os.getenv("EXPLORER_TOKEN") or os.getenv("LICHESS_BOT_TOKEN")
    import time as _t
    if not token or _failed_once or _t.time() < _cooldown_until:
        return None
    try:
        resp = requests.get(URL, params={"variant": "standard", "speeds": speeds, "ratings": bands,
                                         "play": ",".join(seq), "moves": 12, "topGames": 0, "recentGames": 0},
                            headers={"Authorization": f"Bearer {token}"}, timeout=5)
        if resp.status_code != 200:
            if resp.status_code in (401, 403):
                _failed_once = True  # don't keep retrying with a bad token
            else:
                _cooldown_until = _t.time() + COOLDOWN
                print(f"[club-db] Lichess answered {resp.status_code}; pausing club lookups for 10 minutes")
            return None
        data = resp.json()
    except Exception as e:
        _cooldown_until = _t.time() + COOLDOWN
        print(f"[club-db] lookup failed ({e}); pausing club lookups for 10 minutes")
        return None
    from opening_book.query_db import standard_uci
    board = chess.Board()
    try:
        for u in seq:
            board.push_uci(u)
    except ValueError:
        return None
    out = []
    for m in data.get("moves", []):
        games = m.get("white", 0) + m.get("draws", 0) + m.get("black", 0)
        out.append({"uci": standard_uci(board, m["uci"]), "games": games})
    with _lock:
        _load()[key] = out
        _save()
    return out
