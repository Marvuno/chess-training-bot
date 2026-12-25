"""Report Card dashboard: your strongest and weakest openings, the biggest leaks
(what to improve), where each leak breaks down, and the trend over time.

Ranking uses SCORE VS EXPECTED, not win rate: what you scored minus what the
rating gaps predicted (Elo formula), so beating weaker players doesn't inflate an
opening. "Points lost" = (expected - score) summed over the games, so an opening
you play often and slightly under-perform in can outrank a rare disaster.

Sources (``source``): "online" (default) = your imported Lichess + Chess.com games
vs humans; "lichess"; "chesscom"; "castle" = your games vs Castle (training_log);
"all" = everything. Score vs expected compares each game with its own rating gap,
so games from both sites (different rating scales) can be pooled here.
An opening = family (the part before ":") x your colour.
"""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional

MIN_GAMES = 10       # an opening needs this many games to be ranked
RECENT_DAYS = 30
PHASES = ("opening", "middlegame", "endgame")


def _family(name: Optional[str]) -> str:
    return (name or "Unknown").split(":")[0].strip() or "Unknown"


def _ts(g: dict) -> float:
    if g.get("created"):
        return g["created"] / 1000
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(g.get("date", ""), fmt).timestamp()
        except (TypeError, ValueError):
            continue
    return 0.0


def _games(source: str) -> List[dict]:
    """Normalised games: family, color, score, expected, accuracy{phase}, book_exit, ts, source."""
    out = []
    if source in ("online", "lichess", "chesscom", "all"):
        from chess_trainer.review import lichess_import as li
        for g in li.load_store().get("games", {}).values():
            if g.get("score") is None:
                continue
            site = li.site_of(g)
            if source in ("lichess", "chesscom") and site != source:
                continue
            out.append({"family": g.get("family") or _family(g.get("opening")), "color": g.get("color"),
                        "score": g["score"], "expected": g.get("expected"), "accuracy": g.get("accuracy") or {},
                        "book_exit": g.get("book_exit"), "ts": _ts(g), "src": site})
    if source in ("castle", "all"):
        from chess_trainer.training import training_log
        for g in training_log.load().get("games", []):
            if g.get("your_score") is None:
                continue
            out.append({"family": _family(g.get("opening")), "color": g.get("your_color"),
                        "score": g["your_score"], "expected": g.get("expected"), "accuracy": g.get("accuracy") or {},
                        "book_exit": g.get("book_exit"), "ts": _ts(g), "src": "castle"})
    return [g for g in out if g["color"] in ("white", "black")]


def _avg(xs) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _row(family: str, color: str, gs: List[dict], now: float) -> dict:
    with_exp = [g for g in gs if g.get("expected") is not None]
    score = sum(g["score"] for g in with_exp)
    exp = sum(g["expected"] for g in with_exp)
    n = len(with_exp)
    recent = [g for g in with_exp if g["ts"] >= now - RECENT_DAYS * 86400]
    older = [g for g in with_exp if g["ts"] < now - RECENT_DAYS * 86400]

    def pp(xs):
        return round(100 * (sum(g["score"] for g in xs) - sum(g["expected"] for g in xs)) / len(xs)) if xs else None

    exits = [g["book_exit"] for g in gs if g.get("book_exit") and not g["book_exit"].get("at_book_end")]
    return {
        "family": family, "color": color, "games": len(gs), "n_exp": n,
        "score_pct": round(100 * score / n) if n else None,
        "expected_pct": round(100 * exp / n) if n else None,
        "pp": pp(with_exp), "points": round(score - exp, 1),
        "w": sum(1 for g in gs if g["score"] == 1), "d": sum(1 for g in gs if g["score"] == 0.5),
        "l": sum(1 for g in gs if g["score"] == 0),
        "acc": {p: _avg([(g["accuracy"] or {}).get(p) for g in gs]) for p in PHASES},
        "exit_move": _avg([e.get("move") for e in exits]),
        "exit_by_you": round(100 * sum(1 for e in exits if e.get("by") == "you") / len(exits)) if exits else None,
        "exit_eval": _avg([e.get("eval") for e in exits]),
        "pp_recent": pp(recent), "n_recent": len(recent), "pp_older": pp(older), "n_older": len(older),
        "ranked": n >= MIN_GAMES,
    }


def _due_spots() -> Dict[tuple, int]:
    from chess_trainer.training import training_log
    out: Dict[tuple, int] = defaultdict(int)
    for s in training_log.load().get("weak_spots", {}).values():
        if s.get("streak", 0) < training_log.MASTERED_STREAK:
            out[(_family(s.get("opening")), s.get("side"))] += 1
    return out


def _trend(games: List[dict], months: int = 12) -> List[dict]:
    """Monthly score vs expected (percentage points) and game count, oldest first."""
    buckets: Dict[str, List[dict]] = defaultdict(list)
    for g in games:
        if g.get("expected") is None or not g["ts"]:
            continue
        buckets[time.strftime("%Y-%m", time.localtime(g["ts"]))].append(g)
    keys = sorted(buckets)[-months:]
    out = []
    for k in keys:
        xs = buckets[k]
        out.append({"month": k, "games": len(xs),
                    "pp": round(100 * (sum(g["score"] for g in xs) - sum(g["expected"] for g in xs)) / len(xs), 1)})
    return out


SOURCES = ("online", "lichess", "chesscom", "castle", "all")


def build(source: str = "online") -> dict:
    source = source if source in SOURCES else "online"
    games = _games(source)
    now = time.time()
    groups: Dict[tuple, List[dict]] = defaultdict(list)
    for g in games:
        groups[(g["family"], g["color"])].append(g)
    rows = [_row(f, c, gs, now) for (f, c), gs in groups.items()]
    ranked = [r for r in rows if r["ranked"] and r["pp"] is not None]
    due = _due_spots()
    for r in rows:
        r["due_spots"] = due.get((r["family"], r["color"]), 0)

    # your overall phase accuracy, to compare each opening against
    overall_acc = {p: _avg([(g["accuracy"] or {}).get(p) for g in games]) for p in PHASES}
    with_exp = [g for g in games if g.get("expected") is not None]
    overall_pp = (round(100 * (sum(g["score"] for g in with_exp) - sum(g["expected"] for g in with_exp)) / len(with_exp))
                  if with_exp else None)

    def side(color, best):
        xs = [r for r in ranked if r["color"] == color]
        xs.sort(key=lambda r: (-r["pp"] if best else r["pp"]))
        xs = [r for r in xs if (r["pp"] > 0 if best else r["pp"] < 0)]
        return xs[:3]

    leaks = sorted([r for r in ranked if r["points"] < 0], key=lambda r: r["points"])[:5]
    for r in leaks:
        gaps = {p: (round(r["acc"][p] - overall_acc[p], 1) if r["acc"][p] is not None and overall_acc[p] is not None
                    else None) for p in PHASES}
        r["phase_gap"] = gaps
        worst = min(((p, v) for p, v in gaps.items() if v is not None), key=lambda pv: pv[1], default=None)
        if r["exit_by_you"] is not None and r["exit_by_you"] >= 60 and (r["exit_eval"] or 0) <= -0.3:
            r["diagnosis"] = "opening_prep"
        elif worst and worst[1] <= -3:
            r["diagnosis"] = worst[0]
        else:
            r["diagnosis"] = "results"
    return {
        "source": source, "games": len(games), "min_games": MIN_GAMES,
        "overall_pp": overall_pp, "overall_acc": overall_acc,
        "strongest": {"white": side("white", True), "black": side("black", True)},
        "weakest": {"white": side("white", False), "black": side("black", False)},
        "ranked": sorted(ranked, key=lambda r: -r["pp"]),
        "leaks": leaks,
        "trend": _trend(games),
        "due_total": sum(due.values()),
        "unranked": sum(1 for r in rows if not r["ranked"]),
        "by_src": {s: sum(1 for g in games if g["src"] == s) for s in ("lichess", "chesscom", "castle")},
    }
