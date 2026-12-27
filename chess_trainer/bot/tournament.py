"""Championships (code name "tournament"): a first-to-N-wins match against the bot.

User-facing name: "Championship #N". Internal names (module, routes, tournaments.json) stay "tournament".

Rules
  * First to WINS_NEEDED (3) wins; draws are recorded but don't count.
  * Time control TOURNAMENT_CLOCK (30+0); colours alternate each game
    (game 1 random).
  * The bot plays LEVEL_UP (default 50) above its normal rating; the rating keeps adjusting
    after every game against the level it actually played at.
  * Serious rules: no in-game coach, no --best / --help, no Drill mode.
  * Aborted games (and games ended before both sides moved) never count.
  * One active tournament at a time; it can be paused and resumed freely.

Styles (chosen at the start)
  standard    most-played master moves; a popular opening each game
  drilled     targets your weak openings / weak spots, one tested sideline a game
  fixed       always the opening you chose; normal play once you leave the book
  aggressive  gambits and sharp lines; swaps its normal move for a trap when, given how you're
              likely to reply, the trap does better (at most ~1.5 pawns worse, never much better)

Storage: data/tournaments.json  {"next_id", "active", "finished": [...]}
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from typing import Optional

from chess_trainer.config import data_path

STORE = data_path("tournaments.json", "TOURNAMENTS_FILE")
WINS_NEEDED = int(os.getenv("TOURNAMENT_WINS", "3"))
CLOCK_MINUTES = float(os.getenv("TOURNAMENT_CLOCK_MINUTES", "30"))
CLOCK_INCREMENT = int(os.getenv("TOURNAMENT_CLOCK_INCREMENT", "0"))
# Championship games: the bot plays this many points above its rating (both Stockfish and Maia).
# Its rating still updates fairly: the result is scored against the level it actually played at.
try:
    LEVEL_UP = int(os.getenv("TOURNAMENT_LEVEL_UP", "50"))
except ValueError:
    LEVEL_UP = 50

STYLES = {
    "standard": {"name": "Standard",
                 "blurb": "Plays the Most-Played Master Moves: a Mainstream Opening Each Game, by the Book."},
    "drilled": {"name": "Drilled",
                "blurb": "Has Studied You: Aims for the Openings and Positions You Handle Worst, and Tests You "
                         "With a Sound Sideline Each Game."},
    "fixed": {"name": "Fixed Openings",
              "blurb": "Plays the One Opening You Choose, Every Game, With Both Colours. Normal Play Once You "
                       "Leave the Book."},
    "aggressive": {"name": "Aggressive",
                   "blurb": "Loves Gambits and Sharp Lines, and Sets Traps: Sometimes Plays a Riskier Move That "
                            "Is More Likely to Make You Go Wrong. Same Strength as the Other Styles."},
}

_LOCK = threading.Lock()


# ---- storage ------------------------------------------------------------------------
def _load() -> dict:
    try:
        with open(STORE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("next_id", 1)
    data.setdefault("active", None)
    data.setdefault("finished", [])
    # style names come from STYLES, so renamed styles show the new name on old records too
    for t in ([data["active"]] if data["active"] else []) + data["finished"]:
        if t.get("style") in STYLES:
            t["style_name"] = STYLES[t["style"]]["name"]
    return data


def _save(data: dict) -> None:
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STORE)


def active() -> Optional[dict]:
    return _load()["active"]


def finished() -> list:
    return list(reversed(_load()["finished"]))


def trophies() -> list:
    return [t for t in finished() if t.get("winner") == "you"]


def get(tid: int) -> Optional[dict]:
    """A championship by number (running or finished)."""
    data = _load()
    for t in ([data["active"]] if data.get("active") else []) + data.get("finished", []):
        if t.get("id") == tid:
            return t
    return None


def opening_name(t: dict) -> Optional[str]:
    """The fixed opening's name for a Fixed Openings championship."""
    fl = t.get("fixed_line") or None
    return (fl.get("name") or "Custom Line") if fl else None


def label(t: dict) -> str:
    return f"Championship #{t['id']}"


# ---- lifecycle ----------------------------------------------------------------------
def start(style: str, fixed_line: Optional[dict] = None, opponent: str = "stockfish") -> dict:
    if style not in STYLES:
        raise ValueError("Unknown Style")
    if style == "fixed" and not (fixed_line and fixed_line.get("path")):
        raise ValueError("Choose the Opening for Fixed Openings First")
    with _LOCK:
        data = _load()
        if data["active"]:
            raise ValueError("A Championship Is Already Running - Finish or Abandon It First")
        t = {
            "id": data["next_id"], "style": style, "style_name": STYLES[style]["name"],
            "fixed_line": fixed_line if style == "fixed" else None,
            "started": time.strftime("%Y-%m-%d %H:%M"), "ended": None,
            "first_color": random.choice(["white", "black"]),
            "wins_needed": WINS_NEEDED, "clock": f"{int(CLOCK_MINUTES)}+{CLOCK_INCREMENT}",
            "you": 0, "bot": 0, "draws": 0, "games": [], "pending": None, "winner": None,
            "opponent": "maia" if opponent == "maia" else "stockfish",
        }
        data["next_id"] += 1
        data["active"] = t
        _save(data)
        return t


def abandon() -> Optional[dict]:
    with _LOCK:
        data = _load()
        t = data["active"]
        if not t:
            return None
        t["winner"], t["ended"], t["pending"] = "abandoned", time.strftime("%Y-%m-%d %H:%M"), None
        data["finished"].append(t)
        data["active"] = None
        _save(data)
        return t


def next_user_color(t: dict) -> str:
    """Colours alternate; aborted games don't count, so they don't flip it."""
    n = len(t["games"])
    first = t["first_color"]
    return first if n % 2 == 0 else ("black" if first == "white" else "white")


def set_pending(challenge_id: str, user_color: str) -> None:
    with _LOCK:
        data = _load()
        t = data["active"]
        if t:
            t["pending"] = {"id": challenge_id, "user_color": user_color, "number": len(t["games"]) + 1,
                            "sent": time.strftime("%Y-%m-%d %H:%M")}
            _save(data)


def wdl(t: dict) -> str:
    """The user's record as Wins-Draws-Losses, e.g. "2-1-0"."""
    return f"{t.get('you', 0)}-{t.get('draws', 0)}-{t.get('bot', 0)}"


def running_records(t: dict) -> dict:
    """{game number: "W-D-L" standing right after that game}."""
    w = d = l = 0
    out = {}
    for g in sorted(t.get("games", []), key=lambda g: g["number"]):
        if g["score"] == 1:
            w += 1
        elif g["score"] == 0:
            l += 1
        else:
            d += 1
        out[g["number"]] = f"{w}-{d}-{l}"
    return out


def record_after_game(game_id: str) -> Optional[str]:
    """The tournament standing (W-D-L) right after a given game, if it was a tournament game."""
    data = _load()
    for t in ([data["active"]] if data.get("active") else []) + data.get("finished", []):
        for g in t.get("games", []):
            if g.get("game_id") == game_id:
                return running_records(t).get(g["number"])
    return None


def game_info(game_id: str) -> Optional[dict]:
    """If ``game_id`` is the active tournament's current game: {tournament, number, user_color, style...}."""
    t = active()
    if not t or not t.get("pending") or t["pending"]["id"] != game_id:
        return None
    return {"id": t["id"], "label": label(t), "number": t["pending"]["number"],
            "user_color": t["pending"]["user_color"], "style": t["style"],
            "fixed_line": t.get("fixed_line"), "score": wdl(t), "opponent": t.get("opponent") or "stockfish"}


def record(game_id: str, score: Optional[float], opening: str = "") -> Optional[dict]:
    """Record a finished tournament game (score: 1 you won, 0.5 draw, 0 bot won,
    None = aborted / no result -> not counted). Returns the tournament."""
    with _LOCK:
        data = _load()
        t = data["active"]
        if not t or not t.get("pending") or t["pending"]["id"] != game_id:
            return None
        p = t["pending"]
        t["pending"] = None
        if score is None:
            _save(data)
            return t
        t["games"].append({"game_id": game_id, "number": p["number"], "user_color": p["user_color"],
                           "score": score, "opening": opening, "date": time.strftime("%Y-%m-%d %H:%M")})
        if score == 1:
            t["you"] += 1
        elif score == 0:
            t["bot"] += 1
        else:
            t["draws"] += 1
        if t["you"] >= t["wins_needed"] or t["bot"] >= t["wins_needed"]:
            t["winner"] = "you" if t["you"] >= t["wins_needed"] else "bot"
            t["ended"] = time.strftime("%Y-%m-%d %H:%M")
            data["finished"].append(t)
            data["active"] = None
        _save(data)
        return t


def is_rematch_of_tournament_game(challenge: dict) -> bool:
    """A Lichess 'Rematch' of the last tournament game."""
    t = active()
    prev = challenge.get("rematchOf")
    return bool(t and prev and t["games"] and t["games"][-1]["game_id"] == prev)
