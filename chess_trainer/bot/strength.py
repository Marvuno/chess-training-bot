"""Self-calibrating bot strength.

The bot keeps ONE strength rating for you in ``bot_strength.json`` (project
root). It starts at the minimum and moves after every finished game against
you: you win -> the bot gets stronger, you lose -> it gets weaker, a draw
against an equal-strength bot changes nothing. Over time it settles where you
score about 50%, i.e. "your level".

The Stockfish number is the engine's own scale, NOT your Lichess rating. Delete
``bot_strength.json`` to start again from the minimum.

How it moves: Glicko-2, like Lichess (same parameters: tau 0.75, volatility
0.09 max 0.1, RD floor 45, 0.21436 rating periods per day, White advantage
7.786). Alongside the rating we keep a rating deviation (RD = how unsure we are)
and a volatility (how erratic your results are). Big RD -> big steps; steps
shrink as results stay consistent (about +/-6 per game near the floor). Surprising
results (e.g. a winning streak after you improve) raise volatility, so it catches
up faster. Time away grows RD again. Wins with Black count a little more than
with White.

How the number turns into engine behaviour:
  * 1320 and above: Stockfish ``UCI_LimitStrength`` with ``UCI_Elo`` = rating.
  * below 1320 (Stockfish's floor): Skill Level 0, short thinking time, plus a
    chance of playing a random legal move. That chance is 30% at the minimum
    (400) and shrinks to 0% at 1320, so strength keeps rising smoothly.
"""
from __future__ import annotations

import json
import math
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

from chess_trainer.config import data_path
STRENGTH_FILE = data_path("bot_strength.json", "BOT_STRENGTH_FILE")
MAIA_STRENGTH_FILE = data_path("maia_strength.json", "MAIA_STRENGTH_FILE")

# Two separate ratings, one per opponent engine ("kind"):
#   "stockfish": engine scale (UCI_Elo)
#   "maia":      Maia-3 already plays on the Lichess (blitz) scale; starts from your Lichess rating
MAIA_MIN, MAIA_MAX = 600, 2600     # Maia-3's supported range
MAIA_RD_START = 200.0              # starts from your Lichess rating, so less unsure than a blank start


def _file(kind: str) -> str:
    return MAIA_STRENGTH_FILE if kind == "maia" else STRENGTH_FILE


def _maia_start_rating() -> int:
    """Your latest Lichess rating at the speed you play most (imported games), else 1500."""
    try:
        from collections import Counter
        from chess_trainer.review import lichess_import as li
        games = [g for g in li.load_store().get("games", {}).values()
                 if g.get("my_rating") and li.site_of(g) == "lichess"]  # Maia uses the Lichess scale
        if games:
            perf = Counter(g.get("speed") for g in games).most_common(1)[0][0]
            latest = max((g for g in games if g.get("speed") == perf), key=lambda g: g.get("created") or 0)
            return int(latest["my_rating"])
    except Exception as e:
        print(f"[strength] couldn't read your Lichess rating: {e}")
    return 1500

# Statuses that are real results. Anything else (aborted, noStart, ...) is ignored.
DECISIVE_STATUSES = {"mate", "resign", "outoftime", "timeout", "variantEnd"}
DRAW_STATUSES = {"draw", "stalemate"}

_lock = threading.Lock()


def _clamp(value: float, kind: str = "stockfish") -> int:
    lo, hi = (MAIA_MIN, MAIA_MAX) if kind == "maia" else (MIN_RATING, MAX_RATING)
    return int(max(lo, min(hi, round(value))))


def _default_state(kind: str = "stockfish") -> dict:
    if kind == "maia":
        return {"rating": _clamp(_maia_start_rating(), "maia"), "games": 0, "history": [],
                "rd": MAIA_RD_START, "vol": VOL_START, "last_ts": None}
    return {"rating": MIN_RATING, "games": 0, "history": [], "rd": RD_START, "vol": VOL_START, "last_ts": None}


def load_state(kind: str = "stockfish") -> dict:
    try:
        with open(_file(kind), encoding="utf-8") as f:
            state = json.load(f)
        state.setdefault("rating", MIN_RATING)
        state.setdefault("games", 0)
        state.setdefault("history", [])
        state["rating"] = _clamp(state["rating"], kind)
        if "rd" not in state or "vol" not in state:  # saved before Glicko-2
            state["rd"], state["vol"] = _replay(state["history"]) if state["history"] else (RD_START, VOL_START)
            last = state["history"][-1].get("date") if state["history"] else None
            try:
                state["last_ts"] = time.mktime(time.strptime(last, "%Y-%m-%d %H:%M")) if last else None
            except ValueError:
                state["last_ts"] = None
        return state
    except (OSError, ValueError):
        return _default_state(kind)


def _save_state(state: dict, kind: str = "stockfish") -> None:
    path = _file(kind)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


def current_rating(kind: str = "stockfish") -> int:
    return load_state(kind)["rating"]


# ---- Glicko-2 (the system Lichess uses), one game at a time ----
# Castle's played level is treated as exact (opponent RD 0).
RD_START = 350.0      # a brand-new rating: very unsure
RD_MIN = 45.0         # never more sure than this (Lichess's floor)
VOL_START = 0.09      # volatility: how erratic your results are (Lichess default)
VOL_MAX = 0.1
TAU = 0.75            # how fast volatility may change (Lichess value)
PERIODS_PER_DAY = 0.21436   # rating periods per day of inactivity (Lichess value)
WHITE_ADVANTAGE = 7.786     # Lichess colour advantage: White is expected to score a bit more
_S = 173.7178         # Glicko-2 scale factor


def _rd_now(rd: float, last_ts: Optional[float], now: Optional[float] = None, vol: float = VOL_START) -> float:
    """RD grows with time away from the board (by volatility per rating period)."""
    if not last_ts:
        return min(RD_START, max(RD_MIN, rd))
    periods = max(0.0, ((now or time.time()) - last_ts) / 86400) * PERIODS_PER_DAY
    phi = math.sqrt((rd / _S) ** 2 + vol * vol * periods)
    return min(RD_START, max(RD_MIN, phi * _S))


def _new_vol(phi: float, vol: float, delta: float, v: float) -> float:
    """Glickman's volatility update (Illinois algorithm)."""
    a = math.log(vol * vol)
    eps = 1e-6

    def f(x):
        ex = math.exp(x)
        return ex * (delta * delta - phi * phi - v - ex) / (2 * (phi * phi + v + ex) ** 2) - (x - a) / (TAU * TAU)

    A = a
    if delta * delta > phi * phi + v:
        B = math.log(delta * delta - phi * phi - v)
    else:
        k = 1
        while f(a - k * TAU) < 0 and k < 100:
            k += 1
        B = a - k * TAU
    fa, fb = f(A), f(B)
    for _ in range(100):
        if abs(B - A) <= eps:
            break
        C = A + (A - B) * fa / (fb - fa)
        fc = f(C)
        if fc * fb <= 0:
            A, fa = B, fb
        else:
            fa = fa / 2
        B, fb = C, fc
    return min(VOL_MAX, math.exp(A / 2))


def glicko_step(rating: float, rd: float, opp: float, score: float,
                vol: float = VOL_START, color: Optional[str] = None) -> tuple:
    """One game (Glicko-2). color = your colour ("white"/"black") for the colour advantage.
    Returns (new_rating, new_rd, new_vol)."""
    adv = WHITE_ADVANTAGE if color == "white" else -WHITE_ADVANTAGE if color == "black" else 0.0
    mu, phi = (rating - 1500) / _S, rd / _S
    mu_j = (opp - 1500 - adv) / _S
    e = 1.0 / (1.0 + math.exp(-(mu - mu_j)))
    v = 1.0 / (e * (1 - e))
    delta = v * (score - e)
    vol2 = _new_vol(phi, vol, delta, v)
    # Like Lichess, the RD growth from volatility is applied for the time that has passed
    # (``_rd_now``, before the game), not a full rating period per game.
    phi_star = phi
    phi_new = 1.0 / math.sqrt(1.0 / (phi_star * phi_star) + 1.0 / v)
    mu_new = mu + phi_new * phi_new * (score - e)
    return mu_new * _S + 1500, min(RD_START, max(RD_MIN, phi_new * _S)), vol2


def _replay(history: list) -> tuple:
    """For ratings saved before Glicko-2: rebuild RD and volatility from the game
    history (the rating itself is kept as it was). Returns (rd, vol)."""
    rd, vol, last = RD_START, VOL_START, None
    for h in history:
        try:
            ts = time.mktime(time.strptime(h.get("date", ""), "%Y-%m-%d %H:%M"))
        except (ValueError, OverflowError):
            ts = last
        rd = _rd_now(rd, last, ts, vol)
        if h.get("your_score") is not None:
            _, rd, vol = glicko_step(h.get("rating_before", 0), rd, h.get("bot_played_at", 0),
                                     h["your_score"], vol, h.get("color"))
        last = ts
    return rd, vol


def current_rd(kind: str = "stockfish") -> int:
    """How sure the rating is right now (+/- points), including time away."""
    st = load_state(kind)
    return round(_rd_now(st["rd"], st.get("last_ts"), vol=st.get("vol", VOL_START)))


def score_for_player(status: Optional[str], winner: Optional[str], player_color: str) -> Optional[float]:
    """1 = you won, 0.5 = draw, 0 = you lost, None = not a real result."""
    if status in DRAW_STATUSES:
        return 0.5
    if status in DECISIVE_STATUSES and winner in ("white", "black"):
        return 1.0 if winner == player_color else 0.0
    return None


def record_result(game_id: str, opponent: str, score: float, bot_played_at: int,
                  color: Optional[str] = None, kind: str = "stockfish") -> tuple[int, int]:
    """Update the saved rating after a game. Returns (old_rating, new_rating).

    Glicko style: the saved rating is our estimate of your strength, RD how sure
    we are. If the bot played at a different strength, the expected score
    accounts for that.
    """
    with _lock:
        state = load_state(kind)
        if any(h.get("game") == game_id for h in state["history"]):
            return state["rating"], state["rating"]  # already counted
        old = state["rating"]
        vol = state.get("vol", VOL_START)
        rd_before = _rd_now(state["rd"], state.get("last_ts"), vol=vol)
        raw, rd_after, vol_after = glicko_step(old, rd_before, bot_played_at, score, vol, color)
        new = _clamp(raw, kind)
        state["rating"] = new
        state["rd"] = rd_after
        state["vol"] = vol_after
        state["last_ts"] = time.time()
        state["games"] += 1
        state["history"].append({
            "game": game_id,
            "opponent": opponent,
            "your_score": score,
            "bot_played_at": bot_played_at,
            "rating_before": old,
            "rating_after": new,
            "rd_after": round(rd_after),
            "color": color,
            "date": time.strftime("%Y-%m-%d %H:%M"),
        })
        state["history"] = state["history"][-200:]
        _save_state(state, kind)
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
