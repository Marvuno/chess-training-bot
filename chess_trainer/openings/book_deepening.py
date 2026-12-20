"""Background deepening of the opening book (shared by the web UI and games).

Each opening is deepened once (tracked in opening_book_deepened.json). When a
run finishes, the live book is swapped so the bot - including a game already in
progress - uses the deeper book straight away. Requests that arrive while a run
is going are queued, not dropped. Set AUTO_DEEPEN=off in .env to disable.
"""
from __future__ import annotations

import os
import threading
import time
from typing import List, Optional

STATE = {"running": False, "last": None, "last_ok": None, "current": [], "failed_at": 0.0}
# Automatic runs (game start, drills, Start Challenge) are capped per opening;
# DEEPEN.bat can still go further. After a failure (e.g. Lichess rate-limiting)
# automatic runs pause for a while instead of retrying at every game.
AUTO_MAX_REQUESTS = int(os.getenv("AUTO_DEEPEN_MAX_REQUESTS", "300"))
FAIL_COOLDOWN = 30 * 60
_lock = threading.Lock()
_queue: List[str] = []


def enabled() -> bool:
    return os.getenv("AUTO_DEEPEN", "on").strip().lower() not in {"off", "0", "false", "no"}


def pending(targets: List[str]) -> List[str]:
    from chess_trainer.openings import deepen as deepen_mod
    return deepen_mod.pending_targets([t for t in targets if t])


def _worker() -> None:
    from chess_trainer.openings import deepen as deepen_mod
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    while True:
        with _lock:
            targets = list(dict.fromkeys(_queue))
            _queue.clear()
            if not targets:
                STATE["running"] = False
                STATE["current"] = []
                return
            STATE["current"] = targets
        try:
            print(f"[deepen] starting for: {', '.join(targets)}")
            book = deepen_mod.run(targets, log=lambda m: print(f"[deepen] {m}"), skip_done=True,
                                  max_requests=AUTO_MAX_REQUESTS)
            book_mod._LOCAL_BOOK = book  # the bot uses the deeper book right away
            STATE["last"] = f"Book Deepened for {len(targets)} Opening(s)."
            STATE["last_ok"] = True
            print("[deepen] finished; the bot is now using the deeper book.")
        except Exception as e:
            STATE["last"] = f"Book Deepening Failed: {e} (Paused for 30 Minutes)"
            STATE["last_ok"] = False
            STATE["failed_at"] = time.time()
            with _lock:
                _queue.clear()
            print(f"[deepen] FAILED: {e}")


def start(targets: List[str]) -> Optional[str]:
    """Queue openings for deepening. Returns a short status line, or None if
    there's nothing to do (disabled, nothing given, or all already deepened)."""
    if not enabled():
        return None
    if time.time() - STATE.get("failed_at", 0) < FAIL_COOLDOWN:
        return None  # recently failed: don't hammer Lichess
    try:
        todo = pending(targets)
    except Exception as e:
        print(f"[deepen] couldn't check status: {e}")
        return None
    if not todo:
        return None
    with _lock:
        _queue.extend(t for t in todo if t not in _queue)
        if STATE["running"]:
            return f"Queued {len(todo)} Opening(s) for Book Deepening."
        STATE["running"] = True
    threading.Thread(target=_worker, name="book-deepen", daemon=True).start()
    return f"Deepening the Book for {len(todo)} Opening(s) in the Background."


def book_reach(path: List[str]) -> Optional[int]:
    """How many half-moves deep the live book goes along ``path``'s opening."""
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    from chess_trainer.openings.deepen import depth_below
    trie = book_mod._LOCAL_BOOK
    if trie is None or book_mod.local_db is None or not path:
        return None
    node = book_mod.local_db.get_node_by_path(trie, path)
    if not node:
        return None
    return len(path) + depth_below(node)
