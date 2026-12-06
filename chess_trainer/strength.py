"""Self-calibrating bot strength.

The bot keeps ONE strength rating for you in ``bot_strength.json`` (project
root). It starts at the minimum and moves after every finished game against
you: you win -> the bot gets stronger, you lose -> it gets weaker, a draw
against an equal-strength bot changes nothing. Over time it settles where you
score about 50%, i.e. "your level".

The number is the bot's own scale, NOT your Lichess rating. Delete
``bot_strength.json`` to start again from the minimum.

How the number turns into engine behaviour:
  * 1320 and above: Stockfish ``UCI_LimitStrength`` with ``UCI_Elo`` = rating.
  * below 1320 (Stockfish's floor): Skill Level 0, short thinking time, plus a
    chance of playing a random legal move. That chance is 30% at the minimum
    (400) and shrinks to 0% at 1320, so strength keeps rising smoothly.
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from dataclasses import dataclass
from typing import Optional

MIN_RATING = 400
MAX_RATING = 3190
ENGINE_MIN_ELO = 1320          # Stockfish's lowest UCI_Elo
MAX_RANDOM_MOVE_PROB = 0.30    # at MIN_RATING
LOW_LEVEL_MOVE_TIME = 0.3      # seconds/move below ENGINE_MIN_ELO

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRENGTH_FILE = os.getenv(
    "BOT_STRENGTH_FILE", os.path.join(PROJECT_ROOT, "bot_strength.json")
)

# Statuses that are real results. Anything else (aborted, noStart, ...) is ignored.
DECISIVE_STATUSES = {"mate", "resign", "outoftime", "timeout", "variantEnd"}
DRAW_STATUSES = {"draw", "stalemate"}

_lock = threading.Lock()


def _clamp(value: float) -> int:
    return int(max(MIN_RATING, min(MAX_RATING, round(value))))


def _default_state() -> dict:
    return {"rating": MIN_RATING, "games": 0, "history": []}


def load_state() -> dict:
    try:
        with open(STRENGTH_FILE, encoding="utf-8") as f:
            state = json.load(f)
        state.setdefault("rating", MIN_RATING)
        state.setdefault("games", 0)
        state.setdefault("history", [])
        state["rating"] = _clamp(state["rating"])
        return state
    except (OSError, ValueError):
        return _default_state()


def _save_state(state: dict) -> None:
    tmp = STRENGTH_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STRENGTH_FILE)


def current_rating() -> int:
    return load_state()["rating"]


def k_factor(games_played: int) -> float:
    """Big steps while calibrating, small steps once settled.

    Game 1 moves the rating by up to 200 points; after ~10 games it is down to
    about +/-20 per game against an equal bot.
    """
    return max(40.0, 400.0 * (0.8 ** games_played))


def score_for_player(status: Optional[str], winner: Optional[str], player_color: str) -> Optional[float]:
    """1 = you won, 0.5 = draw, 0 = you lost, None = not a real result."""
    if status in DRAW_STATUSES:
        return 0.5
    if status in DECISIVE_STATUSES and winner in ("white", "black"):
        return 1.0 if winner == player_color else 0.0
    return None


def record_result(game_id: str, opponent: str, score: float, bot_played_at: int) -> tuple[int, int]:
    """Update the saved rating after a game. Returns (old_rating, new_rating).

    Elo-style: the saved rating is our estimate of your strength. If the bot
    played at a different strength (slider offset), the expected score accounts
    for that, so beating a deliberately weakened bot only moves it a little.
    """
    with _lock:
        state = load_state()
        if any(h.get("game") == game_id for h in state["history"]):
            return state["rating"], state["rating"]  # already counted
        old = state["rating"]
        expected = 1.0 / (1.0 + 10 ** ((bot_played_at - old) / 400.0))
        new = _clamp(old + k_factor(state["games"]) * (score - expected))
        state["rating"] = new
        state["games"] += 1
        state["history"].append({
            "game": game_id,
            "opponent": opponent,
            "your_score": score,
            "bot_played_at": bot_played_at,
            "rating_before": old,
            "rating_after": new,
            "date": time.strftime("%Y-%m-%d %H:%M"),
        })
        state["history"] = state["history"][-200:]
        _save_state(state)
        return old, new


@dataclass
class EngineSettings:
    rating: int
    limit_strength: bool
    move_time: float
    random_move_prob: float


def settings_for(rating: int, normal_move_time: float) -> EngineSettings:
    rating = _clamp(rating)
    if rating >= ENGINE_MIN_ELO:
        return EngineSettings(rating, True, normal_move_time, 0.0)
    frac = (rating - MIN_RATING) / (ENGINE_MIN_ELO - MIN_RATING)
    return EngineSettings(rating, False, LOW_LEVEL_MOVE_TIME,
                          round(MAX_RANDOM_MOVE_PROB * (1 - frac), 3))


def configure_engine(engine, s: EngineSettings) -> None:
    if s.limit_strength:
        engine.configure({"UCI_LimitStrength": True, "UCI_Elo": s.rating})
    else:
        engine.configure({"UCI_LimitStrength": False, "Skill Level": 0})


def choose_move(engine, board, s: EngineSettings) -> str:
    import chess.engine

    if s.random_move_prob and random.random() < s.random_move_prob:
        return random.choice(list(board.legal_moves)).uci()
    return engine.play(board, limit=chess.engine.Limit(time=s.move_time)).move.uci()
