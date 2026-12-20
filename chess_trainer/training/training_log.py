"""Training history: every game's opening record, and your weak spots.

Stored in ``training_log.json`` (project root). Delete it to start fresh.

Weak spots
----------
A weak spot is a position where it was YOUR move and you left your line, left
the book, or made a mistake while still in the book. Each one keeps:
  misses  - times you got it wrong
  streak  - correct answers in a row since the last miss
It counts as *mastered* after ``MASTERED_STREAK`` correct answers in a row.
Until then it is *due*, and the bot steers games back to it (see
``lichess_openings_explorer.get_book_move``).
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Dict, List, Optional

from chess_trainer.config import data_path
LOG_FILE = data_path("training_log.json", "TRAINING_LOG_FILE")
MASTERED_STREAK = int(os.getenv("WEAK_SPOT_MASTERED", "3"))
MAX_GAMES = 500

_lock = threading.Lock()


def _empty() -> dict:
    return {"games": [], "weak_spots": {}}


def load() -> dict:
    try:
        with open(LOG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("games", [])
        data.setdefault("weak_spots", {})
        return data
    except (OSError, ValueError):
        return _empty()


def _save(data: dict) -> None:
    tmp = LOG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, LOG_FILE)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


# ---- weak spots ------------------------------------------------------------------
def spot_key(seq: List[str]) -> str:
    return " ".join(seq)


def record_miss(seq: List[str], user_color: str, expected: List[str], played: str,
                label: str, kind: str, opening: Optional[str],
                expected_san: Optional[List[str]] = None) -> None:
    """You went wrong in the position after ``seq``."""
    with _lock:
        data = load()
        spot = data["weak_spots"].setdefault(spot_key(seq), {
            "side": user_color, "misses": 0, "streak": 0, "expected": [],
            "label": label, "opening": opening, "first_seen": _now(),
        })
        spot["misses"] += 1
        spot["streak"] = 0
        spot["expected"] = expected[:3]
        spot["last_played"] = played
        spot["last_played_san"] = label
        if expected_san:
            spot["expected_san"] = expected_san[:3]
        spot["kind"] = kind
        spot["last_seen"] = _now()
        if opening:
            spot["opening"] = opening
        _save(data)


def record_visit(seq: List[str], played: str) -> Optional[str]:
    """You reached a known weak spot. Returns 'correct', 'mastered', 'wrong' or None."""
    with _lock:
        data = load()
        spot = data["weak_spots"].get(spot_key(seq))
        if spot is None or spot.get("streak", 0) >= MASTERED_STREAK:
            return None  # unknown or already mastered: nothing to report
        spot["last_seen"] = _now()
        if played in spot.get("expected", []):
            spot["streak"] += 1
            outcome = "mastered" if spot["streak"] == MASTERED_STREAK else "correct"
        else:
            outcome = "wrong"  # the miss itself is recorded by record_miss
        _save(data)
        return outcome


def due_spots(user_color: str) -> Dict[str, dict]:
    """Weak spots for this side that are not yet mastered."""
    return {k: v for k, v in load()["weak_spots"].items()
            if v.get("side") == user_color and v.get("streak", 0) < MASTERED_STREAK}


def get_spot(seq: List[str]) -> Optional[dict]:
    return load()["weak_spots"].get(spot_key(seq))


# ---- games -----------------------------------------------------------------------
def delete_game(game_id: str) -> bool:
    """Remove a bot game from the log and its entry from the rating history.
    The current bot rating is left unchanged."""
    removed = False
    with _lock:
        data = load()
        before = len(data["games"])
        data["games"] = [g for g in data["games"] if g.get("id") != game_id]
        removed = len(data["games"]) < before
        if removed:
            _save(data)
    try:
        from chess_trainer.bot import strength
        with strength._lock:
            st = strength.load_state()
            hist = [h for h in st["history"] if h.get("game") != game_id]
            if len(hist) != len(st["history"]):
                st["history"] = hist
                strength._save_state(st)
    except Exception as e:
        print(f"[log] couldn't update rating history: {e}")
    return removed


def record_game(game: dict) -> None:
    with _lock:
        data = load()
        data["games"] = [g for g in data["games"] if g.get("id") != game.get("id")]
        data["games"].append(game)
        data["games"] = data["games"][-MAX_GAMES:]
        _save(data)


# ---- report ------------------------------------------------------------------------
def engine_of(g: dict) -> str:
    """Which engine Castle used after the opening ("stockfish" for games before Maia existed)."""
    return "maia" if g.get("engine") == "maia" else "stockfish"


def build_report(engine: str = "", all_recent: bool = False) -> dict:
    """Aggregate the log into what the report card page shows.
    engine: "" = all games, or "stockfish" / "maia" only. Ratings of the two engines are on
    different scales (engine vs Lichess), so performance ratings are always per engine."""
    data = load()
    all_games = data["games"]
    games = [g for g in all_games if not engine or engine_of(g) == engine]
    by_opening: Dict[str, dict] = {}
    for g in games:
        name = g.get("opening") or "Unnamed / left book early"
        row = by_opening.setdefault(name, {
            "opening": name, "games": 0, "drills": 0, "w": 0, "d": 0, "l": 0,
            "line_moves": 0, "line_hits": 0, "left_at": [], "deviations": {}, "bot": [],
            "acpl": [], "acpl_opening": [], "acc": {k: [] for k in ("opening", "middlegame", "endgame", "total")},
            "sc": [], "exp": [], "eval12": [], "exits": [], "err": {k: [] for k in ("opening", "middlegame", "endgame", "total")},
        })
        if g.get("expected") is not None and g.get("your_score") is not None:
            row["sc"].append(g["your_score"])
            row["exp"].append(g["expected"])
        if g.get("eval12") is not None:
            row["eval12"].append(g["eval12"])
        if g.get("book_exit"):
            row["exits"].append(g["book_exit"])
        for k, v in (g.get("errors") or {}).items():
            if v is not None and k in row["err"]:
                row["err"][k].append(v)
        for k, v in (g.get("accuracy") or {}).items():
            if v is not None and k in row["acc"]:
                row["acc"][k].append(v)
        if g.get("acpl") is not None:
            row["acpl"].append(g["acpl"])
        if g.get("acpl_opening") is not None:
            row["acpl_opening"].append(g["acpl_opening"])
        row.setdefault("engines", set()).add(engine_of(g))
        if g.get("bot_played_at"):
            row["bot"].append(g["bot_played_at"])
            if g.get("your_score") is not None:
                row.setdefault("perf_opp", []).append(g["bot_played_at"])
                row.setdefault("perf_sc", []).append(g["your_score"])
        row.setdefault("perf_opp", [])
        row.setdefault("perf_sc", [])
        row["games"] += 1
        row["drills"] += 1 if g.get("drill") else 0
        res = g.get("your_score")
        if res == 1:
            row["w"] += 1
        elif res == 0.5:
            row["d"] += 1
        elif res == 0:
            row["l"] += 1
        row["line_moves"] += g.get("line_moves", 0)
        row["line_hits"] += g.get("line_hits", 0)
        if g.get("left_line_move"):
            row["left_at"].append(g["left_line_move"])
        for ev in g.get("events", []):
            if ev.get("kind") in ("off_line", "out_of_book"):
                key = ev.get("label", "?")
                dev = row["deviations"].setdefault(key, {"label": key, "count": 0,
                                                         "expected": ev.get("expected_san", [])})
                dev["count"] += 1

    rows = []
    for row in by_opening.values():
        row["accuracy"] = (round(100 * row["line_hits"] / row["line_moves"])
                           if row["line_moves"] else None)
        mixed = len(row["engines"]) > 1   # two rating scales: no single average / performance
        row["engine_label"] = " + ".join(sorted("Maia" if e == "maia" else "Stockfish" for e in row["engines"]))
        row["engines"] = sorted(row["engines"])
        row["avg_bot"] = round(sum(row["bot"]) / len(row["bot"])) if row["bot"] and not mixed else None
        from chess_trainer.review.analysis_stats import performance_rating
        row["perf"] = None if mixed else performance_rating(row["perf_opp"], row["perf_sc"])
        row["avg_acc"] = {k: (round(sum(v) / len(v), 1) if v else None) for k, v in row["acc"].items()}
        row["avg_err"] = {k: (round(sum(v) / len(v), 1) if v else None) for k, v in row["err"].items()}
        row["score_pct"] = round(100 * sum(row["sc"]) / len(row["sc"])) if row["sc"] else None
        row["expected_pct"] = round(100 * sum(row["exp"]) / len(row["exp"])) if row["exp"] else None
        row["score_diff"] = round(sum(row["sc"]) - sum(row["exp"]), 1) if row["exp"] else None
        row["avg_eval12"] = round(sum(row["eval12"]) / len(row["eval12"]), 1) if row["eval12"] else None
        ex = row["exits"]
        real = [e for e in ex if not e.get("at_book_end")]
        row["exit_move"] = round(sum(e["move"] for e in ex) / len(ex), 1) if ex else None
        row["exit_by_you"] = round(100 * sum(1 for e in real if e["by"] == "you") / len(real)) if real else None
        evs = [e["eval"] for e in real if e.get("eval") is not None]
        row["exit_eval"] = round(sum(evs) / len(evs), 1) if evs else None
        row["avg_acpl"] = round(sum(row["acpl"]) / len(row["acpl"])) if row["acpl"] else None
        row["avg_acpl_opening"] = (round(sum(row["acpl_opening"]) / len(row["acpl_opening"]))
                                   if row["acpl_opening"] else None)
        if row["left_at"]:
            avg = round(sum(row["left_at"]) / len(row["left_at"]), 1)
            row["avg_left_at"] = int(avg) if avg == int(avg) else avg
        else:
            row["avg_left_at"] = None
        row["top_deviations"] = sorted(row["deviations"].values(),
                                       key=lambda d: -d["count"])[:3]
        rows.append(row)
    rows.sort(key=lambda r: -r["games"])

    spots = []
    for key, s in data["weak_spots"].items():
        spots.append({**s, "key": key,
                      "mastered": s.get("streak", 0) >= MASTERED_STREAK})
    spots.sort(key=lambda s: (s["mastered"], -s.get("misses", 0)))

    total = len(games)
    from chess_trainer.review.analysis_stats import performance_rating
    rated = [g for g in games if g.get("bot_played_at") and g.get("your_score") is not None]
    perf_by = {}
    for e in ("stockfish", "maia"):
        rs = [g for g in rated if engine_of(g) == e]
        if rs:
            perf_by[e] = {"perf": performance_rating([g["bot_played_at"] for g in rs], [g["your_score"] for g in rs]),
                          "games": len(rs)}
    return {
        "engine": engine,
        "perf_by": perf_by,
        "engine_counts": {e: sum(1 for g in all_games if engine_of(g) == e) for e in ("stockfish", "maia")},
        "openings": rows,
        "weak_spots": spots,
        "due_count": sum(1 for s in spots if not s["mastered"]),
        "mastered_count": sum(1 for s in spots if s["mastered"]),
        "recent": list(reversed(games if all_recent else games[-15:])),
        "recent_total": len(games),
        "total_games": total,
        "mastered_streak": MASTERED_STREAK,
    }
