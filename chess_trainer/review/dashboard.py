"""Report Card data: ONE set of games (Lichess, Chess.com and your games vs Castle)
with one set of filters, feeding every section of the page.

Ranking uses SCORE VS EXPECTED, not win rate: what you scored minus what the
rating gaps predicted (Elo formula), so beating weaker players doesn't inflate an
opening. Because each game is compared with its own rating gap, games from both
sites (different rating scales) and games vs Castle can be pooled.
"Points lost" = (expected - score) summed over the games, so an opening you play
often and slightly under-perform in can outrank a rare disaster.

Filters:
  source  all (default) | real (Lichess + Chess.com) | lichess | chesscom | castle
  color   "" | white | black
  period  "" | 90 | 30   (days)
  speed   "" | bullet | blitz | rapid | classical   (games vs Castle have no speed; shown only with "")
An opening = family (the part before ":") x your colour; each has its variations (full names).
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, List, Optional

import chess

MIN_GAMES = 10       # an opening needs this many games to be ranked
VAR_MIN = 3          # a variation needs this many games to get its own row
RECENT_DAYS = 30
PHASES = ("opening", "middlegame", "endgame")
SOURCES = {"all": "All Games", "real": "Real Games", "lichess": "Lichess", "chesscom": "Chess.com", "castle": "Vs Castle"}
SPEEDS = ("bullet", "blitz", "rapid", "classical")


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


def games(source: str = "all", color: str = "", period: str = "", speed: str = "") -> List[dict]:
    """Every game, normalised to one shape, after the filters."""
    source = "real" if source == "online" else source
    source = source if source in SOURCES else "all"
    out = []
    if source in ("all", "real", "lichess", "chesscom"):
        from chess_trainer.review import lichess_import as li
        for g in li.load_store().get("games", {}).values():
            if g.get("score") is None:
                continue
            site = li.site_of(g)
            if source in ("lichess", "chesscom") and site != source:
                continue
            out.append({"id": g.get("id"), "src": site, "family": g.get("family") or _family(g.get("opening")),
                        "opening": g.get("opening") or "Unknown", "color": g.get("color"),
                        "score": g["score"], "expected": g.get("expected"), "accuracy": g.get("accuracy") or {},
                        "errors": g.get("errors") or {}, "book_exit": g.get("book_exit"), "eval12": g.get("eval12"),
                        "ts": _ts(g), "date": g.get("date"), "speed": g.get("speed"), "url": g.get("url"),
                        "opponent": g.get("opponent"), "my_rating": g.get("my_rating"), "opp_rating": g.get("opp_rating"),
                        "plies": g.get("plies"),
                        "moves": g.get("moves"),
                        "d": {k: g.get(k) for k in ("ev", "ph", "clk", "tc", "status", "oacc", "oerr", "eg", "mk", "egm")} if g.get("ev") else None})
    if source in ("all", "castle"):
        from chess_trainer.training import training_log
        for g in training_log.load().get("games", []):
            if g.get("your_score") is None:
                continue
            out.append({"id": g.get("id"), "src": "castle", "family": _family(g.get("opening")),
                        "opening": g.get("opening") or "Unknown", "color": g.get("your_color"),
                        "score": g["your_score"], "expected": g.get("expected"), "accuracy": g.get("accuracy") or {},
                        "errors": g.get("errors") or {}, "book_exit": g.get("book_exit"), "eval12": g.get("eval12"),
                        "ts": _ts(g), "date": g.get("date"), "speed": None, "url": g.get("url"),
                        "opponent": g.get("opponent"), "plies": g.get("plies"), "engine": training_log.engine_of(g),
                        "raw": g})
    out = [g for g in out if g["color"] in ("white", "black")]
    if color in ("white", "black"):
        out = [g for g in out if g["color"] == color]
    if str(period).isdigit():
        cut = time.time() - int(period) * 86400
        out = [g for g in out if g["ts"] >= cut]
    if speed in SPEEDS:
        out = [g for g in out if g.get("speed") == speed]
    return out


def typical_position(xs: List[dict], share: float = 0.35, max_plies: int = 16) -> Optional[dict]:
    """The deepest position that at least `share` of these games reach by the same moves
    (from the first 30 moves stored per game). For the small board on a leak."""
    import chess
    seqs = [g["moves"] for g in xs if g.get("moves")]
    if len(seqs) < 3:
        return None
    best = None
    for k in range(2, max_plies + 1):
        top = Counter(tuple(s[:k]) for s in seqs if len(s) >= k).most_common(1)
        if not top or top[0][1] < 3 or top[0][1] / len(seqs) < share:
            break
        best = (top[0][0], top[0][1])
    if not best:
        return None
    line, n = best
    b = chess.Board()
    sans = []
    try:
        for u in line:
            mv = chess.Move.from_uci(u)
            sans.append((f"{b.fullmove_number}." if b.turn == chess.WHITE else "") + b.san(mv))
            b.push(mv)
    except ValueError:
        return None
    return {"fen": b.board_fen(), "line": " ".join(sans), "share": round(100 * n / len(seqs)),
            "last": line[-1], "games": len(seqs)}


def _avg(xs) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _pp(xs: List[dict]) -> Optional[float]:
    xs = [g for g in xs if g.get("expected") is not None]
    return round(100 * (sum(g["score"] for g in xs) - sum(g["expected"] for g in xs)) / len(xs)) if xs else None


def _row(family: str, color: str, gs: List[dict], now: float, name: Optional[str] = None) -> dict:
    with_exp = [g for g in gs if g.get("expected") is not None]
    score = sum(g["score"] for g in with_exp)
    exp = sum(g["expected"] for g in with_exp)
    n = len(with_exp)
    recent = [g for g in with_exp if g["ts"] >= now - RECENT_DAYS * 86400]
    older = [g for g in with_exp if g["ts"] < now - RECENT_DAYS * 86400]
    exits = [g["book_exit"] for g in gs if g.get("book_exit") and not g["book_exit"].get("at_book_end")]
    from chess_trainer.review import analysis_stats as stats
    perf = {}
    for s in ("lichess", "chesscom"):
        xs = [g for g in gs if g["src"] == s and g.get("opp_rating")]
        if xs:
            perf[s] = {"perf": stats.performance_rating([g["opp_rating"] for g in xs], [g["score"] for g in xs]),
                       "games": len(xs)}
    return {
        "family": family, "name": name or family, "color": color, "games": len(gs), "n_exp": n,
        "score_pct": round(100 * score / n) if n else None,
        "expected_pct": round(100 * exp / n) if n else None,
        "pp": _pp(with_exp), "points": round(score - exp, 1),
        "w": sum(1 for g in gs if g["score"] == 1), "d": sum(1 for g in gs if g["score"] == 0.5),
        "l": sum(1 for g in gs if g["score"] == 0),
        "acc": {p: _avg([(g["accuracy"] or {}).get(p) for g in gs]) for p in PHASES},
        "acc_total": _avg([(g["accuracy"] or {}).get("total") for g in gs]),
        "err_game": _avg([(g["errors"] or {}).get("total") for g in gs]),
        "eval12": _avg([g.get("eval12") for g in gs]),
        "exit_move": _avg([e.get("move") for e in exits]),
        "exit_by_you": round(100 * sum(1 for e in exits if e.get("by") == "you") / len(exits)) if exits else None,
        "exit_eval": _avg([e.get("eval") for e in exits]),
        "pp_recent": _pp(recent), "n_recent": len(recent), "pp_older": _pp(older), "n_older": len(older),
        "src": dict(Counter(g["src"] for g in gs)), "perf_site": perf,
        "ranked": n >= MIN_GAMES,
        **_conversion(gs),
    }


def _practical(gs: List[dict]) -> dict:
    """Clock left at move 15 (share of the starting clock) and blunders per 100 moves,
    from games with full details."""
    from chess_trainer.review import analysis_stats as stats
    c15, moves, blunders = [], 0, 0
    for g in gs:
        d = g.get("d")
        if not d:
            continue
        ev = d["ev"]
        first = 0 if g["color"] == "white" else 1
        clk, tc = d.get("clk") or [], d.get("tc") or [None, 0]
        k = first + 28
        if clk and tc[0] and len(clk) > k:
            c15.append(clk[k] / (tc[0] * 10))
        for i in range(first, len(ev) - 1, 2):
            moves += 1
            blunders += stats.judgment(ev[i], ev[i + 1]) == "blunder"
    return {"clock15": round(100 * sum(c15) / len(c15)) if c15 else None,
            "blunders": round(100 * blunders / moves, 1) if moves else None}


LEAK_METRICS = [   # (key, label, higher is better, threshold for colouring, format)
    ("exit_move", "Book Exit (Move)", True, 1, "{:.1f}"),
    ("exit_by_you", "You Leave the Book First", False, 10, "{:.0f}%"),
    ("exit_eval", "Eval at Book Exit", True, 0.2, "{:+.1f}"),
    ("eval12", "Eval After Move 12", True, 0.2, "{:+.1f}"),
    ("clock15", "Clock Left at Move 15", True, 3, "{:.0f}%"),
    ("blunders", "Blunders per 100 Moves", False, 0.3, "{:.1f}"),
    ("err_game", "Mistakes per Game", False, 0.2, "{:.1f}"),
    ("conv", "Won From +2", True, 5, "{:.0f}%"),
    ("save", "Held From −2", True, 5, "{:.0f}%"),
]


def leak_table(r: dict, base: dict) -> List[dict]:
    """This opening vs your average with the same colour, metric by metric."""
    rows = []
    for key, label, up, tol, fmt in LEAK_METRICS:
        v, b = r.get(key), base.get(key)
        cls = ""
        if v is not None and b is not None and abs(v - b) >= tol:
            cls = "is-pos" if (v > b) == up else "is-neg"
        rows.append({"label": label, "group": "Opening" if key in ("exit_move", "exit_by_you", "exit_eval", "eval12", "clock15") else "Rest of the Game",
                     "v": fmt.format(v) if v is not None else "—",
                     "b": fmt.format(b) if b is not None else "—", "cls": cls})
    return rows


def _conversion(gs: List[dict]) -> dict:
    """Conversion (clearly winning after your move -> won) and save rate (clearly losing -> not lost),
    from games with a full eval line."""
    conv = save = conv_n = save_n = 0
    for g in gs:
        d = g.get("d")
        if not d:
            continue
        ev = d["ev"]
        first = 0 if g["color"] == "white" else 1
        if any(ev[i + 1] >= 200 for i in range(first, len(ev) - 1, 2)):
            conv_n += 1
            conv += g["score"] == 1
        if any(ev[i] <= -200 for i in range(first, len(ev) - 1, 2)):
            save_n += 1
            save += g["score"] > 0
    return {"conv": round(100 * conv / conv_n) if conv_n >= 5 else None, "conv_n": conv_n,
            "save": round(100 * save / save_n) if save_n >= 5 else None, "save_n": save_n}


def _month_keys(first: str, last: str) -> List[str]:
    y, m = map(int, first.split("-"))
    ly, lm = map(int, last.split("-"))
    out = []
    while (y, m) <= (ly, lm):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _progress(gs: List[dict], window: int = 12) -> dict:
    """Every month since your first game: accuracy and mistakes per game averaged over the
    trailing `window` months (rolling, so one odd month can't swing the line), and your rating at
    the end of each month per site. Score vs expected isn't used: as you improve, your rating
    rises and so does what's expected."""
    buckets: Dict[str, List[dict]] = defaultdict(list)
    for g in gs:
        if g["ts"]:
            buckets[time.strftime("%Y-%m", time.localtime(g["ts"]))].append(g)
    if not buckets:
        return {"months": [], "acc": [], "err": [], "rating": {}, "window": window}
    keys = _month_keys(min(buckets), max(buckets))

    def rolling(fn, digits=1):
        out = []
        for i, k in enumerate(keys):
            span = keys[max(0, i - window + 1):i + 1]
            vals = [v for m in span for v in (fn(g) for g in buckets.get(m, [])) if v is not None]
            out.append({"month": k, "v": round(sum(vals) / len(vals), digits) if vals else None, "n": len(vals),
                        "full": len(span) == window})
        return out

    def rating(site):
        out = []
        for k in keys:
            xs = sorted((g for g in buckets.get(k, []) if g["src"] == site and g.get("my_rating")), key=lambda g: g["ts"])
            out.append({"month": k, "v": xs[-1]["my_rating"] if xs else None, "n": len(xs), "full": True})
        return out
    ratings = {s: rating(s) for s in ("lichess", "chesscom")}
    return {"months": keys, "window": window,
            "acc": rolling(lambda g: (g.get("accuracy") or {}).get("total")),
            "err": rolling(lambda g: (g.get("errors") or {}).get("total"), 2),
            "rating": {s: r for s, r in ratings.items() if any(p["v"] for p in r)}}


def _trend(gs: List[dict], months: int = 12) -> List[dict]:
    """Monthly score vs expected (percentage points) and game count, oldest first."""
    buckets: Dict[str, List[dict]] = defaultdict(list)
    for g in gs:
        if g.get("expected") is None or not g["ts"]:
            continue
        buckets[time.strftime("%Y-%m", time.localtime(g["ts"]))].append(g)
    out = []
    for k in sorted(buckets)[-months:]:
        xs = buckets[k]
        out.append({"month": k, "games": len(xs),
                    "pp": round(100 * (sum(g["score"] for g in xs) - sum(g["expected"] for g in xs)) / len(xs), 1)})
    return out


def loss_phase(g: dict) -> str:
    """Where a lost game first went wrong, from what every game stores:
    opening = already clearly worse after move 12 (eval <= -1.5); otherwise the first phase with a
    mistake or blunder (an opening mistake that left you fine by move 12 doesn't count);
    none = no clear mistake (a slow slide, or lost on the clock)."""
    e12 = g.get("eval12")
    if e12 is not None and e12 <= -1.5:
        return "opening"
    err = g.get("errors") or {}
    for ph in ("middlegame", "endgame"):
        if (err.get(ph) or 0) > 0:
            return ph
    if (err.get("opening") or 0) > 0 and (e12 is None or e12 < -0.5):
        return "opening"
    return "none"


def _losses(gs: List[dict]) -> dict:
    """Games with a full eval line use the eval rule (insights.decisive_phase); without any, the older rule."""
    from chess_trainer.review import insights
    full = [g for g in gs if g["score"] == 0 and g.get("d")]
    if full:
        lost = full
        c = Counter(insights.decisive_phase(g, False) for g in full)
    else:
        lost = [g for g in gs if g["score"] == 0 and (g.get("errors") or g.get("eval12") is not None)]
        c = Counter(loss_phase(g) for g in lost)
    total = len(lost)
    parts = [{"phase": p, "games": c.get(p, 0), "pct": round(100 * c.get(p, 0) / total) if total else 0}
             for p in ("opening", "middlegame", "endgame", "none")]
    return {"total": total, "parts": parts, "rule": "eval" if full else "errors"}


def _thumb(path: List[str]) -> Optional[dict]:
    """The position of a weak spot (for a small board picture)."""
    b = chess.Board()
    try:
        for u in path:
            b.push(chess.Move.from_uci(u))
    except (ValueError, AssertionError):
        return None
    return {"fen": b.board_fen()}


def weak_spots(color: str = "") -> dict:
    """The diagnosis: your weak spots grouped by opening and colour, most urgent first."""
    from chess_trainer.training import training_log
    spots = training_log.load().get("weak_spots", {})
    groups: Dict[tuple, dict] = {}
    now = time.time()
    for key, s in spots.items():
        side = s.get("side")
        if color in ("white", "black") and side != color:
            continue
        mastered = s.get("streak", 0) >= training_log.MASTERED_STREAK
        g = groups.setdefault((s.get("opening") or "Unknown", side),
                              {"opening": s.get("opening") or "Unknown", "family": _family(s.get("opening")),
                               "side": side, "due": 0, "mastered": 0, "misses": 0, "spots": []})
        g["mastered" if mastered else "due"] += 1
        g["misses"] += s.get("misses", 0)
        if not mastered:
            path = key.split()
            b = chess.Board()
            ok = True
            for u in path:
                try:
                    b.push(chess.Move.from_uci(u))
                except (ValueError, AssertionError):
                    ok = False
                    break
            g["spots"].append({"label": s.get("label"), "played": s.get("last_played_san"),
                               "expected": s.get("expected_san") or [], "misses": s.get("misses", 0),
                               "streak": s.get("streak", 0), "last_seen": s.get("last_seen"), "kind": s.get("kind"),
                               "board": _thumb(path) if ok else None, "flip": side == "black"})
    out = sorted(groups.values(), key=lambda g: (-g["due"], -g["misses"]))
    for g in out:
        g["spots"].sort(key=lambda x: (-x["misses"], x.get("last_seen") or ""))
    week_ago = time.strftime("%Y-%m-%d", time.localtime(now - 7 * 86400))
    fixed_week = sum(1 for s in spots.values() if s.get("streak", 0) >= training_log.MASTERED_STREAK
                     and (s.get("last_seen") or "") >= week_ago)
    return {"groups": out, "due": sum(g["due"] for g in out), "mastered": sum(g["mastered"] for g in out),
            "fixed_week": fixed_week}


def build(source: str = "all", color: str = "", period: str = "", speed: str = "") -> dict:
    source = "real" if source == "online" else (source if source in SOURCES else "all")
    gs = games(source, color, period, speed)
    now = time.time()
    groups: Dict[tuple, List[dict]] = defaultdict(list)
    for g in gs:
        groups[(g["family"], g["color"])].append(g)
    rows = []
    for (f, c), xs in groups.items():
        r = _row(f, c, xs, now)
        vars_: Dict[str, List[dict]] = defaultdict(list)
        for g in xs:
            vars_[g["opening"]].append(g)
        # variations: the full opening names inside this opening (small ones folded into "Other Lines")
        big = [(name, v) for name, v in vars_.items() if len(v) >= VAR_MIN and name != f]
        small = [g for name, v in vars_.items() if not (len(v) >= VAR_MIN and name != f) for g in v]
        r["variations"] = sorted([_row(f, c, v, now, name=name) for name, v in big], key=lambda v: v["points"])
        if r["variations"] and small:
            r["variations"].append(_row(f, c, small, now, name="Other Lines"))
        rows.append(r)
    ranked = [r for r in rows if r["ranked"] and r["pp"] is not None]
    due = defaultdict(int)
    ws = weak_spots(color)
    for g in ws["groups"]:
        due[(g["family"], g["side"])] += g["due"]
    for r in rows:
        r["due_spots"] = due.get((r["family"], r["color"]), 0)

    overall_acc = {p: _avg([(g["accuracy"] or {}).get(p) for g in gs]) for p in PHASES}
    overall_pp = _pp(gs)

    def side(col, best):
        xs = [r for r in ranked if r["color"] == col]
        xs.sort(key=lambda r: (-r["pp"] if best else r["pp"]))
        return [r for r in xs if (r["pp"] > 0 if best else r["pp"] < 0)][:3]

    leaks = sorted([r for r in ranked if r["points"] < 0], key=lambda r: r["points"])[:5]
    base = {}
    for col in {r["color"] for r in leaks}:
        same = [g for g in gs if g["color"] == col]
        base[col] = {**_row("All", col, same, now), **_practical(same)}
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
        bad = [v for v in r["variations"] if v["name"] != "Other Lines" and v["points"] < 0]
        r["worst_var"] = min(bad, key=lambda v: v["points"]) if bad else None
        mine = [g for g in gs if g["family"] == r["family"] and g["color"] == r["color"]]
        r["table"] = leak_table({**r, **_practical(mine)}, base[r["color"]])
        in_var = [g for g in mine if r["worst_var"] and g["opening"] == r["worst_var"]["name"]]
        r["board"] = typical_position(in_var if len(in_var) >= 5 else mine)
        if r["board"]:
            r["board"]["of_var"] = len(in_var) >= 5

    recent30 = [g for g in gs if g["ts"] >= now - RECENT_DAYS * 86400]
    older = [g for g in gs if g["ts"] < now - RECENT_DAYS * 86400]
    return {
        "source": source, "color": color, "period": str(period or ""), "speed": speed or "",
        "games": len(gs), "min_games": MIN_GAMES, "var_min": VAR_MIN,
        "overall_pp": overall_pp, "overall_acc": overall_acc,
        "pp_30": _pp(recent30), "n_30": len(recent30), "pp_before": _pp(older),
        "strongest": {"white": side("white", True), "black": side("black", True)},
        "weakest": {"white": side("white", False), "black": side("black", False)},
        "ranked": sorted(ranked, key=lambda r: -r["pp"]),
        "rows": sorted(rows, key=lambda r: -r["games"]),
        "leaks": leaks,
        "trend": _trend(gs),
        # since your first game, whatever the Period filter (the other filters still apply)
        "progress": _progress(games(source, color, "", speed) if period else gs),
        "losses": _losses(gs),
        "weak": ws, "due_total": ws["due"],
        "unranked": sum(1 for r in rows if not r["ranked"]),
        "by_src": {s: sum(1 for g in gs if g["src"] == s) for s in ("lichess", "chesscom", "castle")},
        "recent": sorted(gs, key=lambda g: -g["ts"]),
    }


def practice_plan(minutes: int = 15) -> dict:
    """Today's session for Opening Practice: weak spots due, your biggest leak, puzzles due."""
    d = build("all")
    ws = d["weak"]
    steps = []
    top = next((g for g in ws["groups"] if g["due"]), None)
    if top:
        steps.append({"kind": "weak", "title": f"Clear Your Weak Spots in the {top['opening']}",
                      "detail": f"{top['due']} Due as {top['side'].title()} ({ws['due']} Due in Total). "
                                f"The drill steers you into the positions you got wrong.",
                      "line": top["opening"], "side": top["side"], "minutes": min(5, max(2, top["due"]))})
    leak = d["leaks"][0] if d["leaks"] else None
    if leak:
        var = leak.get("worst_var")
        name = var["name"] if var else leak["family"]
        steps.append({"kind": "leak", "title": f"Drill Your Biggest Leak: {name}",
                      "detail": f"As {leak['color'].title()}: {leak['pp']:+.0f}% vs Expected Over {leak['games']} Games "
                                f"({leak['points']:+.1f} Points).",
                      "line": name, "side": leak["color"], "minutes": 5})
    try:
        from chess_trainer.training import puzzles
        pz = puzzles.summary()
        if pz.get("due") or pz.get("new"):
            n = min(8, pz.get("due") or pz.get("new", 0))
            steps.append({"kind": "puzzles", "title": f"Solve {n} Puzzle{'' if n == 1 else 's'} From Your Own Mistakes",
                          "detail": f"{pz.get('due', 0)} Due for Review, {pz.get('new', 0)} Not Tried Yet.",
                          "href": "/puzzles", "minutes": 5})
    except Exception:
        pass
    # fit the time budget: shrink the steps proportionally
    total = sum(s["minutes"] for s in steps)
    if total > minutes and total:
        for s in steps:
            s["minutes"] = max(2, round(s["minutes"] * minutes / total))
    extras = []
    if leak:
        extras.append({"title": f"Play a Game vs Castle in the {leak['family']}", "href": "/"})
    loss = next((g for g in d["recent"] if g["score"] == 0 and g["src"] != "castle"), None)
    if loss:
        extras.append({"title": f"Review Your Latest Loss ({loss['opening']}, {loss.get('date') or ''})",
                       "href": f"/review/{loss['id']}"})
    return {"minutes": minutes, "steps": steps, "extras": extras, "due": ws["due"],
            "fixed_week": ws["fixed_week"], "mastered": ws["mastered"]}
