"""Deeper Report Card sections, from games that carry full details (review/game_details.py).

PEERS = your opponents in the same games, when rated within PEER_GAP of you. Both sides of
each board are measured the same way, so "you vs peers" is a fair comparison.

A bar (1-7) says how far your rate sits from your peers' rate, measured in "margins"
(the standard error of the difference: how much the gap could move by luck alone):
  within 0.5 margins = 4 (About the Same); 0.5-1.5 = 5/3; 1.5-2.5 = 6/2; 2.5+ = 7/1.
Fewer than MIN_CASES cases on either side = no bar ("Not Enough Games").

Everything here uses only real games (Lichess + Chess.com) with details; Castle games have no
eval line and no peers.
"""
from __future__ import annotations

import math
import os
from collections import Counter, defaultdict
from typing import Dict, List, Optional

WIN_CP = 200            # clearly winning / losing
THROW_CP = 300          # "thrown game": you reached this and didn't win
MIN_CASES = 30
FAST_SECONDS = 2.0
BOOK_PLIES = 8          # skip the first moves when timing (premoves, book)
SESSION_GAP = 30 * 60   # games further apart start a new sitting
PHASES = ("opening", "middlegame", "endgame")
SPEED_ORDER = ("bullet", "blitz", "rapid", "classical")


def peer_gap() -> int:
    try:
        return int(os.getenv("PEER_GAP") or 100)
    except ValueError:
        return 100


# ---- per-game helpers ----------------------------------------------------------------------
def _my_first(g: dict) -> int:
    """Index of your first move in the ply list (0 = you're White)."""
    return 0 if g["color"] == "white" else 1


def phase_at(d: dict, ply: int) -> str:
    mid, end = (list(d.get("ph") or []) + [None, None])[:2]
    if end is not None and ply >= end:
        return "endgame"
    if mid is not None and ply >= mid:
        return "middlegame"
    return "opening"


def decisive_phase(g: dict, won: bool) -> str:
    """Where a decided game was decided: the phase of the LAST time your eval crossed into
    clearly winning (+2, for a win) or clearly losing (-2, for a loss) for good.
    'none' = never clearly ahead / behind (decided on the clock, or by resignation in an even spot)."""
    ev = g["d"]["ev"]
    sign = 1 if won else -1
    last = None
    for i in range(1, len(ev)):
        if sign * ev[i] >= WIN_CP and sign * ev[i - 1] < WIN_CP:
            last = i - 1          # the move that made it happen was played from position i-1
    return phase_at(g["d"], last) if last is not None else "none"


def _side(g: dict, me: bool):
    """(evals from that side's view, index of that side's first move, result for that side)."""
    ev = g["d"]["ev"]
    if me:
        return ev, _my_first(g), g["score"]
    return [-e for e in ev], 1 - _my_first(g), 1 - g["score"]


def _judge(before: float, after: float) -> Optional[str]:
    from chess_trainer.review import analysis_stats as stats
    return stats.judgment(before, after)


def _move_times(g: dict, first: int) -> List[tuple]:
    """(ply, seconds used) for one side's moves, from the clocks (+ increment)."""
    d = g["d"]
    clk = d.get("clk") or []
    tc = d.get("tc") or [None, 0]
    if not clk or not tc[0]:
        return []
    inc = tc[1] or 0
    out = []
    prev = tc[0] * 10
    for i in range(first, len(clk), 2):
        used = (prev - clk[i]) / 10 + inc
        prev = clk[i]
        if i >= BOOK_PLIES:
            out.append((i, max(0.0, used)))
    return out


def side_stats(g: dict, me: bool) -> dict:
    """Counts for one side of one game, used by every peer measure."""
    ev, first, result = _side(g, me)
    d = g["d"]
    s = {"result": result}
    # conversion / resourcefulness
    s["winning"] = any(ev[i + 1] >= WIN_CP for i in range(first, len(ev) - 1, 2))
    s["losing"] = any(ev[i] <= -WIN_CP for i in range(first, len(ev) - 1, 2))
    # tactical awareness: after the other side's mistake, did this side keep the gain?
    chances = punished = 0
    for i in range(first, len(ev) - 1, 2):
        if i >= 1 and _judge(-ev[i - 1], -ev[i]) in ("mistake", "blunder"):
            chances += 1
            if _judge(ev[i], ev[i + 1]) not in ("mistake", "blunder"):
                punished += 1
    s["chances"], s["punished"] = chances, punished
    # accuracy
    acc = (g.get("accuracy") or {}) if me else (d.get("oacc") or {})
    s["acc"] = acc.get("total")
    s["acc_ph"] = {p: acc.get(p) for p in PHASES}
    err = (g.get("errors") or {}) if me else (d.get("oerr") or {})
    s["err_ph"] = {p: err.get(p) or 0 for p in PHASES}
    # clock
    times = _move_times(g, first)
    s["avg_time"] = sum(t for _, t in times) / len(times) if times else None
    clk = d.get("clk") or []
    tc = d.get("tc") or [None, 0]
    s["has_clock"] = bool(clk and tc[0])
    trouble = False
    if s["has_clock"]:
        low = tc[0] * 10 * 0.10
        for i in range(first, min(len(clk), len(ev) - 1), 2):
            if clk[i] < low and ev[i + 1] >= -50:
                trouble = True
                break
    s["trouble"] = trouble
    status = d.get("status")
    s["flag_win"] = status == "outoftime" and result == 1
    s["flag_loss"] = status == "outoftime" and result == 0
    # clock left at move 15 (share of the starting clock)
    k = first + 28
    s["clock15"] = round(clk[k] / (tc[0] * 10), 3) if s["has_clock"] and len(clk) > k else None
    # mistakes split
    missed = allowed = 0
    for i in range(first, len(ev) - 1, 2):
        if _judge(ev[i], ev[i + 1]) in ("mistake", "blunder"):
            if i >= 1 and _judge(-ev[i - 1], -ev[i]) in ("mistake", "blunder"):
                missed += 1
            else:
                allowed += 1
    s["missed"], s["allowed"] = missed, allowed
    # fast-move blunders
    fast = fast_err = slow = slow_err = 0
    for ply, t in times:
        if ply >= len(ev) - 1:
            continue
        bad = _judge(ev[ply], ev[ply + 1]) in ("mistake", "blunder")
        if t < FAST_SECONDS:
            fast += 1
            fast_err += bad
        else:
            slow += 1
            slow_err += bad
    s["fast"], s["fast_err"], s["slow"], s["slow_err"] = fast, fast_err, slow, slow_err
    # gameplay measures
    s["eval12"] = max(-5.0, min(5.0, ev[24] / 100)) if len(ev) > 24 else None   # after move 12, this side's view
    moves = blunders = 0
    for i in range(first, len(ev) - 1, 2):
        moves += 1
        blunders += _judge(ev[i], ev[i + 1]) == "blunder"
    s["moves"], s["blunders"] = moves, blunders
    mk = d.get("mk")
    s["hard_known"] = mk is not None
    s["hard_mistakes"] = sum(1 for f in (mk or []) if f.get("me") == me and f.get("h") is not None and f["h"] <= 2)
    return s


# ---- comparing you with peers ------------------------------------------------------------------
def _bucket(z: float) -> int:
    a = abs(z)
    step = 0 if a < 0.5 else 1 if a < 1.5 else 2 if a < 2.5 else 3
    return 4 + step if z > 0 else 4 - step


def compare_rates(yk: int, yn: int, pk: int, pn: int, higher_is_better: bool = True, digits: int = 0,
                  unit: str = "%") -> dict:
    def pct(k, n):
        if not n:
            return None
        v = round(100 * k / n, digits)
        return int(v) if digits == 0 else v
    out = {"you": pct(yk, yn), "peers": pct(pk, pn), "you_n": yn, "peers_n": pn, "bar": None, "unit": unit}
    if yn < MIN_CASES or pn < MIN_CASES:
        return out
    p1, p2 = yk / yn, pk / pn
    se = math.sqrt(max(p1 * (1 - p1), 1e-4) / yn + max(p2 * (1 - p2), 1e-4) / pn)
    z = (p1 - p2) / se
    out["bar"] = _bucket(z if higher_is_better else -z)
    return out


def compare_means(you: List[float], peers: List[float], higher_is_better: Optional[bool] = True,
                  digits: int = 1, unit: str = "") -> dict:
    def mean_var(xs):
        m = sum(xs) / len(xs)
        return m, sum((x - m) ** 2 for x in xs) / max(1, len(xs) - 1)
    out = {"you": None, "peers": None, "you_n": len(you), "peers_n": len(peers), "bar": None, "unit": unit}
    if you:
        out["you"] = round(mean_var(you)[0], digits)
    if peers:
        out["peers"] = round(mean_var(peers)[0], digits)
    if len(you) < MIN_CASES or len(peers) < MIN_CASES:
        return out
    (m1, v1), (m2, v2) = mean_var(you), mean_var(peers)
    se = math.sqrt(v1 / len(you) + v2 / len(peers)) or 1e-9
    z = (m1 - m2) / se
    out["bar"] = _bucket(z if higher_is_better in (True, None) else -z)
    out["neutral"] = higher_is_better is None
    return out


def skills(gs: List[dict]) -> dict:
    """Tutor-style measures for one speed: you vs your opponents (peers) in the same games."""
    gap = peer_gap()
    peer_games = [g for g in gs if g.get("my_rating") and g.get("opp_rating")
                  and abs(g["opp_rating"] - g["my_rating"]) <= gap]
    you = [side_stats(g, True) for g in peer_games]
    them = [side_stats(g, False) for g in peer_games]

    def rate(key, cond, data):
        sel = [s for s in data if s[cond]]
        return sum(1 for s in sel if key(s)), len(sel)

    conv_y = rate(lambda s: s["result"] == 1, "winning", you)
    conv_p = rate(lambda s: s["result"] == 1, "winning", them)
    res_y = rate(lambda s: s["result"] > 0, "losing", you)
    res_p = rate(lambda s: s["result"] > 0, "losing", them)
    clocked_y = [s for s in you if s["has_clock"]]
    clocked_p = [s for s in them if s["has_clock"]]
    my_r = sorted(g["my_rating"] for g in peer_games)
    opp_r = sorted(g["opp_rating"] for g in peer_games)

    def pct(xs, q):
        return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None

    fy = sum(s["flag_win"] for s in you), sum(s["flag_win"] + s["flag_loss"] for s in you)
    fp = sum(s["flag_win"] for s in them), sum(s["flag_win"] + s["flag_loss"] for s in them)
    hard_y = [s["hard_mistakes"] for s in you if s["hard_known"]]
    hard_p = [s["hard_mistakes"] for s in them if s["hard_known"]]
    measures = [
        {"key": "accuracy", "label": "Accuracy", "group": "Gameplay",
         "help": "How accurate your moves are, measured the Lichess way.",
         **compare_means([s["acc"] for s in you if s["acc"] is not None],
                         [s["acc"] for s in them if s["acc"] is not None], True, 1, "%")},
        {"key": "opening", "label": "Opening Preparation", "group": "Gameplay",
         "help": "Your eval after move 12. Higher means you come out of the opening better.",
         **compare_means([s["eval12"] for s in you if s["eval12"] is not None],
                         [s["eval12"] for s in them if s["eval12"] is not None], True, 2, "")},
        {"key": "tactics", "label": "Tactical Awareness", "group": "Gameplay",
         "help": "How often you punish your opponent's mistakes.",
         **compare_rates(sum(s["punished"] for s in you), sum(s["chances"] for s in you),
                         sum(s["punished"] for s in them), sum(s["chances"] for s in them))},
        {"key": "blunders", "label": "Blunder Rate", "group": "Gameplay",
         "help": "How many blunders you make every 100 moves. Lower is better.",
         **compare_rates(sum(s["blunders"] for s in you), sum(s["moves"] for s in you),
                         sum(s["blunders"] for s in them), sum(s["moves"] for s in them), False, 1, "")},
        {"key": "hard", "label": "Hard Positions", "group": "Gameplay",
         "help": "How often you go wrong when only one or two moves hold. Lower is better.",
         **compare_means(hard_y, hard_p, False, 2, "")},
        {"key": "conversion", "label": "Conversion", "group": "Gameplay",
         "help": "How often you win when you're clearly winning (+2).",
         **compare_rates(*conv_y, *conv_p)},
        {"key": "resource", "label": "Resourcefulness", "group": "Gameplay",
         "help": "How often you save the game when you're clearly losing (−2).",
         **compare_rates(*res_y, *res_p)},
        {"key": "speed", "label": "Speed", "group": "Time",
         "help": "How many seconds you take per move. Faster isn't better or worse by itself.",
         **compare_means([s["avg_time"] for s in clocked_y if s["avg_time"] is not None],
                         [s["avg_time"] for s in clocked_p if s["avg_time"] is not None], None, 1, "s")},
        {"key": "flagging", "label": "Flagging Skills", "group": "Time",
         "help": "How often you win the games decided on time.",
         **compare_rates(*fy, *fp)},
        {"key": "clock", "label": "Clock Time Usage", "group": "Time",
         "help": "How often you run low on time in a position that's still fine. Lower is better.",
         **compare_rates(sum(s["trouble"] for s in clocked_y), len(clocked_y),
                         sum(s["trouble"] for s in clocked_p), len(clocked_p), False)},
    ]
    for m in measures:   # speed: the bar shows faster (right) / slower (left); lower seconds = faster
        if m["key"] == "speed" and m["bar"]:
            m["bar"] = 8 - m["bar"]
    return {"games": len(peer_games), "all_games": len(gs),
            "rating": round(sum(my_r) / len(my_r)) if my_r else None,
            "peer_lo": pct(opp_r, 0.1), "peer_hi": pct(opp_r, 0.9), "measures": measures}


# ---- why mistakes happen -----------------------------------------------------------------------------
CAUSES = [   # (key, name, what it means, tip)
    ("time", "Time Trouble", "You were short on time when you played it.", ""),
    ("missed", "Missed Their Mistake", "You missed the chance to punish their mistake.", ""),
    ("hard", "Hard Position", "Only one or two moves held, and you didn't find them.", ""),
    ("rushed", "Rushed", "You moved too fast in a position that needed a proper look.", ""),
    ("long", "Long Think, Still Wrong", "You thought for a long time and still got it wrong.", ""),
    ("relaxed", "Relaxed When Winning", "You were already winning and let it slip.", ""),
    ("worse", "Already Worse", "You were already worse, and the position got harder.", ""),
    ("normal", "Normal Situation", "Nothing special was going on. You simply misjudged it.", ""),
]
CAUSE_NAMES = {k: n for k, n, _, _ in CAUSES}


def mistake_cause(g: dict, f: dict, avg_time: Optional[float]) -> str:
    """The main cause of one mistake, checked in CAUSES order."""
    d = g["d"]
    i = f["p"]
    ev = d["ev"] if f["me"] else [-e for e in d["ev"]]
    clk = d.get("clk") or []
    tc = d.get("tc") or [None, 0]
    used = None
    if clk and tc[0] and i < len(clk):
        before = clk[i - 2] if i >= 2 else tc[0] * 10
        if before < max(tc[0] * 10 * 0.10, 200):
            return "time"
        used = (before - clk[i]) / 10 + (tc[1] or 0)
    if i >= 1 and _judge(-ev[i - 1], -ev[i]) in ("mistake", "blunder"):
        return "missed"
    if f.get("h") is not None and f["h"] <= 2:
        return "hard"
    if used is not None and i >= BOOK_PLIES and avg_time:
        if used < FAST_SECONDS or used < 0.3 * avg_time:
            return "rushed"
        if used >= max(10.0, 3 * avg_time):
            return "long"
    if ev[i] >= WIN_CP:
        return "relaxed"
    if ev[i] <= -100:
        return "worse"
    return "normal"


def mistake_causes(full: List[dict], avgs: Optional[Dict[str, tuple]] = None) -> Optional[dict]:
    games = [g for g in full if g["d"].get("mk") is not None]
    if not games:
        return None
    mine = {k: [] for k in CAUSE_NAMES}
    theirs = {k: [] for k in CAUSE_NAMES}
    examples = {k: [] for k in CAUSE_NAMES}
    hung = thr = total = hard_known = 0
    for g in games:
        a = (avgs or {}).get(g["id"]) or (side_stats(g, True)["avg_time"], side_stats(g, False)["avg_time"])
        avg = {True: a[0], False: a[1]}
        c_me, c_them = Counter(), Counter()
        for f in g["d"]["mk"]:
            cause = mistake_cause(g, f, avg[f["me"]])
            if f["me"]:
                c_me[cause] += 1
                total += 1
                hung += bool(f.get("hang"))
                thr += bool(f.get("thr"))
                hard_known += f.get("h") is not None
                examples[cause].append({"id": g["id"], "date": g.get("date"), "opening": g["opening"],
                                        "ply": f["p"] + 1, "ts": g["ts"]})
            else:
                c_them[cause] += 1
        for k in CAUSE_NAMES:
            mine[k].append(c_me[k])
            theirs[k].append(c_them[k])
    rows = []
    for key, name, means, tip in CAUSES:
        n = sum(mine[key])
        cmp = compare_means(mine[key], theirs[key], False, 2)
        ex = sorted(examples[key], key=lambda e: -e["ts"])[:3]
        rows.append({"key": key, "name": name, "means": means, "tip": tip, "count": n,
                     "pct": round(100 * n / total) if total else 0,
                     "you": round(n / len(games), 2), "them": round(sum(theirs[key]) / len(games), 2),
                     "bar": cmp["bar"], "examples": ex})
    top = max(rows, key=lambda r: r["count"]) if total else None
    # the cause that stands out most against your opponents (worst bar), if it's clearly worse
    worst = min((r for r in rows if r["bar"]), key=lambda r: r["bar"], default=None)
    return {"games": len(games), "total": total, "per_game": round(total / len(games), 2), "rows": rows,
            "top": top, "worst": worst if worst and worst["bar"] <= 2 and worst is not top else None,
            "hung": hung, "hung_pct": round(100 * hung / total) if total else None,
            "thr": thr, "thr_pct": round(100 * thr / hung) if hung else None,
            "hard_checked": hard_known > 0.5 * total if total else False}


# ---- endgames -------------------------------------------------------------------------------------------
PIECE_VALUE = {"N": 3, "B": 3, "R": 5, "Q": 9}
OLD_EG = {"Rook": "Rook vs Rook", "Pawn": "King and Pawns", "Queen": "Queen vs Queen"}   # before material was kept
BALANCE_ORDER = ["Up a Piece or the Exchange", "Two Pawns Up or More", "One Pawn Up", "Level Material", "One Pawn Down",
                 "Two Pawns Down or More", "Down a Piece or the Exchange"]


def _value(letters: str) -> int:
    return sum(PIECE_VALUE[c] for c in letters)


def endgame_kind(m: dict) -> str:
    """Name for the pieces on the board when the endgame starts, from your side."""
    me, opp = m["me"], m["opp"]
    if me == opp:
        if not me:
            return "King and Pawns"
        if me == "R":
            return "Rook vs Rook"
        if me == "RR":
            return "Two Rooks Each"
        if me == "N":
            return "Knight vs Knight"
        if me == "B":
            return "Same-Coloured Bishops" if m.get("mb") == m.get("ob") else "Opposite-Coloured Bishops"
        if me == "Q":
            return "Queen vs Queen"
        if "Q" in me:
            return "Queens and Other Pieces"
        if "R" in me:
            return "Rooks and Minor Pieces"
        return "Two Minor Pieces Each"
    if me == "N" and opp == "B":
        return "Your Knight vs Their Bishop"
    if me == "B" and opp == "N":
        return "Your Bishop vs Their Knight"
    if "R" in me and "R" in opp and me.replace("R", "") in ("B", "N") and opp.replace("R", "") in ("B", "N") \
            and _value(me) == _value(opp):
        return "Rook + Knight vs Rook + Bishop" if "N" in me and "B" in opp else "Rook + Bishop vs Rook + Knight"
    d = _value(me) - _value(opp)
    if d > 0:
        return "Unequal Pieces, You're Ahead"
    if d < 0:
        return "Unequal Pieces, You're Behind"
    return "Unequal Pieces, Equal Value"


def material_balance(m: dict) -> str:
    pieces = _value(m["me"]) - _value(m["opp"])
    if pieces >= 2:
        return "Up a Piece or the Exchange"
    if pieces <= -2:
        return "Down a Piece or the Exchange"
    pawns = pieces + m["mp"] - m["op"]
    if pawns >= 2:
        return "Two Pawns Up or More"
    if pawns == 1:
        return "One Pawn Up"
    if pawns == 0:
        return "Level Material"
    if pawns == -1:
        return "One Pawn Down"
    return "Two Pawns Down or More"


EG_HELP = {
    "King and Pawns": "Just kings and pawns.",
    "Rook vs Rook": "One rook each.",
    "Two Rooks Each": "Two rooks each.",
    "Knight vs Knight": "One knight each.",
    "Same-Coloured Bishops": "One bishop each, on the same colour squares.",
    "Opposite-Coloured Bishops": "One bishop each, on different colour squares. Often a draw, even a pawn or two down.",
    "Queen vs Queen": "One queen each.",
    "Queens and Other Pieces": "Queens still on, with matching pieces on both sides.",
    "Rooks and Minor Pieces": "Rooks and minor pieces, the same on both sides.",
    "Two Minor Pieces Each": "Two minor pieces each, the same on both sides.",
    "Your Knight vs Their Bishop": "Your knight against their bishop.",
    "Your Bishop vs Their Knight": "Your bishop against their knight.",
    "Rook + Knight vs Rook + Bishop": "A rook each, plus your knight against their bishop.",
    "Rook + Bishop vs Rook + Knight": "A rook each, plus your bishop against their knight.",
    "Unequal Pieces, You're Ahead": "Different pieces, and yours are worth more. For example, a rook against a bishop.",
    "Unequal Pieces, You're Behind": "Different pieces, and theirs are worth more. For example, a bishop against a rook.",
    "Unequal Pieces, Equal Value": "Different pieces of the same value. For example, two bishops against bishop and knight.",
    "Up a Piece or the Exchange": "You're up a whole piece, or a rook for a bishop or knight.",
    "Two Pawns Up or More": "You have two or more extra pawns.",
    "One Pawn Up": "You have one extra pawn.",
    "Level Material": "Material is level.",
    "One Pawn Down": "They have one extra pawn.",
    "Two Pawns Down or More": "They have two or more extra pawns.",
    "Down a Piece or the Exchange": "They're up a whole piece, or a rook for a bishop or knight.",
}


def win_chance(cp: float) -> float:
    """Expected score (0-1) from an eval in centipawns, Lichess's formula."""
    return 1 / (1 + math.exp(-0.00368208 * cp))


def _eg_row(kind: str, xs: List[dict]) -> dict:
    start = lambda g: g["d"]["ev"][min(g["d"]["ph"][1], len(g["d"]["ev"]) - 1)]
    conv = [g for g in xs if start(g) >= WIN_CP]
    save = [g for g in xs if start(g) <= -WIN_CP]
    score = sum(g["score"] for g in xs) / len(xs) if xs else None
    pos = sum(win_chance(start(g)) for g in xs) / len(xs) if xs else None
    return {"kind": kind, "games": len(xs), "pp": _pp(xs), "enough": len(xs) >= 10,
            "help": EG_HELP.get(kind, ""),
            "pos": round(100 * pos) if pos is not None else None,
            "vs_pos": round(100 * (score - pos)) if xs else None,
            "score": round(100 * score) if xs else None,
            "conv": round(100 * sum(g["score"] == 1 for g in conv) / len(conv)) if len(conv) >= 5 else None,
            "conv_n": len(conv),
            "save": round(100 * sum(g["score"] > 0 for g in save) / len(save)) if len(save) >= 5 else None,
            "save_n": len(save)}


# ---- other sections ---------------------------------------------------------------------------------
def _pp(xs: List[dict]) -> Optional[int]:
    xs = [g for g in xs if g.get("expected") is not None]
    return round(100 * (sum(g["score"] for g in xs) - sum(g["expected"] for g in xs)) / len(xs)) if xs else None


def _band(label: str, xs: List[dict]) -> dict:
    return {"label": label, "games": len(xs), "pp": _pp(xs), "enough": len(xs) >= MIN_CASES}


def habits(gs: List[dict]) -> dict:
    """After a win/draw/loss, by game number in a sitting, vs stronger/weaker players (no eval needed)."""
    seq = sorted(gs, key=lambda g: g["ts"])
    after = defaultdict(list)
    sitting = defaultdict(list)
    n_in = 0
    for i, g in enumerate(seq):
        if i and g["ts"] - seq[i - 1]["ts"] <= SESSION_GAP:
            n_in += 1
            prev = seq[i - 1]["score"]
            after["Win" if prev == 1 else "Loss" if prev == 0 else "Draw"].append(g)
        else:
            n_in = 1
        sitting["1st to 3rd Game" if n_in <= 3 else "4th to 6th Game" if n_in <= 6 else "7th Game or Later"].append(g)
    gap = 100
    rated = [g for g in gs if g.get("my_rating") and g.get("opp_rating")]
    vs = {"Stronger (100+ Above You)": [g for g in rated if g["opp_rating"] - g["my_rating"] >= gap],
          "About the Same": [g for g in rated if abs(g["opp_rating"] - g["my_rating"]) < gap],
          "Weaker (100+ Below You)": [g for g in rated if g["my_rating"] - g["opp_rating"] >= gap]}
    out = {"after": [_band(f"After a {k}", after[k]) for k in ("Win", "Draw", "Loss")],
           "sitting": [_band(k, sitting[k]) for k in ("1st to 3rd Game", "4th to 6th Game", "7th Game or Later")],
           "vs": [_band(k, v) for k, v in vs.items()]}
    out["lines"] = _habit_lines(out)
    return out


def _clear_gap(a: dict, b: dict) -> Optional[int]:
    """How many points worse b is than a, when that's more than luck (score vs expected per game
    has a spread of about 50 points, so the margin is ~50 / sqrt(n))."""
    if not (a["enough"] and b["enough"]) or a["pp"] is None or b["pp"] is None:
        return None
    gap = a["pp"] - b["pp"]
    margin = 50 * math.sqrt(1 / a["games"] + 1 / b["games"])
    return gap if gap >= 3 and gap >= 1.5 * margin else None


def _habit_lines(h: dict) -> List[str]:
    lines = []
    g = _clear_gap(h["after"][0], h["after"][2])
    if g:
        lines.append(f"You do {g} points worse in the game after a loss than after a win, so a short break after a loss might help.")
    g7 = _clear_gap(h["sitting"][0], h["sitting"][2])
    g4 = _clear_gap(h["sitting"][0], h["sitting"][1])
    if g7:
        lines.append(f"Once you get past six games in a sitting, you score {g7} points worse. Stopping a little earlier could save you rating.")
    elif g4:
        lines.append(f"From the fourth game in a sitting you score {g4} points worse, so shorter sittings may suit you better.")
    wk = h["vs"][2]
    if wk["enough"] and wk["pp"] is not None and wk["pp"] <= -3 and -wk["pp"] >= 1.5 * 50 / math.sqrt(wk["games"]):
        lines.append(f"Against weaker players you score {-wk['pp']}% below what's expected, which means they're quietly costing you rating.")
    return lines


def _family_label(g: dict) -> str:
    return f"{g['family']} ({'W' if g['color'] == 'white' else 'B'})"


def build(gs: List[dict]) -> dict:
    """Every deeper section for the filtered games."""
    real = [g for g in gs if g["src"] in ("lichess", "chesscom")]
    full = [g for g in real if g.get("d")]
    out = {"real": len(real), "full": len(full), "missing": len(real) - len(full), "habits": habits(real)}
    if not full:
        return out
    # skills per speed (speeds with enough games)
    by_speed = defaultdict(list)
    for g in full:
        by_speed[g.get("speed") or "other"].append(g)
    cards = []
    for sp in SPEED_ORDER:
        xs = by_speed.get(sp) or []
        if len(xs) >= MIN_CASES:
            cards.append({"speed": sp, "share": round(100 * len(xs) / len(full)), **skills(xs)})
    out["skills"] = cards

    # where wins go right / losses go wrong
    def split(games, won):
        c = Counter(decisive_phase(g, won) for g in games)
        total = len(games)
        return {"total": total, "parts": [{"phase": p, "games": c.get(p, 0),
                                            "pct": round(100 * c.get(p, 0) / total) if total else 0}
                                           for p in ("opening", "middlegame", "endgame", "none")]}
    out["wins"] = split([g for g in full if g["score"] == 1], True)

    # you vs your opponents by phase (all games with details, any rating gap)
    ys = [side_stats(g, True) for g in full]
    os_ = [side_stats(g, False) for g in full]
    rows = []
    for p in PHASES:
        ya = [s["acc_ph"][p] for s in ys if s["acc_ph"][p] is not None]
        oa = [s["acc_ph"][p] for s in os_ if s["acc_ph"][p] is not None]
        reached = [i for i, s in enumerate(ys) if s["acc_ph"][p] is not None] or range(len(ys))
        rows.append({"phase": p,
                     "acc": compare_means(ya, oa, True, 1, "%"),
                     "err_you": round(sum(ys[i]["err_ph"][p] for i in reached) / len(reached), 2),
                     "err_them": round(sum(os_[i]["err_ph"][p] for i in reached) / len(reached), 2)})
    out["phases"] = rows

    # quick vs slow moves: mistakes per 100 moves, yours and your opponents' (the fair comparison:
    # quick moves are mostly easy ones, so they always go wrong less than slow, hard ones)
    def rates(side):
        f, fe = sum(x["fast"] for x in side), sum(x["fast_err"] for x in side)
        sl, se_ = sum(x["slow"] for x in side), sum(x["slow_err"] for x in side)
        return f, fe, sl, se_
    f, fe, sl, se_ = rates(ys)
    of, ofe, osl, ose = rates(os_)
    out["fast"] = {"fast_moves": f, "fast_rate": round(100 * fe / f, 1) if f else None,
                   "slow_moves": sl, "slow_rate": round(100 * se_ / sl, 1) if sl else None,
                   "fast_share": round(100 * f / (f + sl)) if f + sl else None,
                   "opp_fast_rate": round(100 * ofe / of, 1) if of else None,
                   "opp_slow_rate": round(100 * ose / osl, 1) if osl else None,
                   "opp_fast_share": round(100 * of / (of + osl)) if of + osl else None,
                   "fast_vs": compare_rates(fe, f, ofe, of, False, 1, "")["bar"],
                   "slow_vs": compare_rates(se_, sl, ose, osl, False, 1, "")["bar"],
                   "enough": f >= 200 and sl >= 200}

    # clock left at move 15, per opening (yours vs your opponents')
    per = defaultdict(lambda: ([], []))
    for g, y, o in zip(full, ys, os_):
        if y["clock15"] is not None and o["clock15"] is not None:
            per[_family_label(g)][0].append(y["clock15"])
            per[_family_label(g)][1].append(o["clock15"])
    c15 = []
    for name, (a, b) in per.items():
        if len(a) >= 10:
            ya, ob = sum(a) / len(a), sum(b) / len(b)
            c15.append({"opening": name, "games": len(a), "you": round(100 * ya), "them": round(100 * ob),
                        "gap": round(100 * (ya - ob))})
    c15.sort(key=lambda r: r["gap"])
    allc = [(y["clock15"], o["clock15"]) for y, o in zip(ys, os_) if y["clock15"] is not None and o["clock15"] is not None]
    out["clock15"] = {"rows": c15[:6], "you": round(100 * sum(a for a, _ in allc) / len(allc)) if allc else None,
                      "them": round(100 * sum(b for _, b in allc) / len(allc)) if allc else None, "games": len(allc)}

    out["causes"] = mistake_causes(full, {g["id"]: (y["avg_time"], o["avg_time"]) for g, y, o in zip(full, ys, os_)})

    # kinds of mistakes
    m, a = sum(s["missed"] for s in ys), sum(s["allowed"] for s in ys)
    out["mistakes"] = {"missed": m, "allowed": a, "per_game_missed": round(m / len(ys), 2),
                       "per_game_allowed": round(a / len(ys), 2),
                       "missed_pct": round(100 * m / (m + a)) if m + a else None}

    # thrown games: you reached +3 after your move and didn't win
    thrown = []
    reached = 0
    for g in full:
        ev = g["d"]["ev"]
        first = _my_first(g)
        peak_i = None
        for i in range(first, len(ev) - 1, 2):
            if ev[i + 1] >= THROW_CP:
                peak_i = i + 1
                break
        if peak_i is None:
            continue
        reached += 1
        if g["score"] == 1:
            continue
        turn = None       # your costliest move after reaching it
        worst = 0
        for i in range(peak_i + 1, len(ev) - 1, 2):   # your moves after reaching it
            drop = ev[i] - ev[i + 1]
            if drop > worst:
                worst, turn = drop, i
        thrown.append({"id": g["id"], "date": g.get("date"), "opening": g["opening"], "color": g["color"],
                       "best": round(max(ev) / 100, 1), "result": "Draw" if g["score"] == 0.5 else "Loss",
                       "ply": (turn + 1) if turn is not None else None, "src": g["src"], "ts": g["ts"],
                       "speed": g.get("speed"), "opponent": g.get("opponent")})
    thrown.sort(key=lambda t: -t["ts"])
    out["thrown"] = {"count": len(thrown), "reached": reached, "rows": thrown[:8],
                     "pct": round(100 * len(thrown) / reached) if reached else None}

    # endgame types (by the pieces left) and material balance (pawns and pieces), from your side
    by_kind, by_bal = defaultdict(list), defaultdict(list)
    for g in full:
        m = g["d"].get("egm")
        if m:
            by_kind[endgame_kind(m)].append(g)
            by_bal[material_balance(m)].append(g)
        elif g["d"].get("eg"):
            by_kind[OLD_EG.get(g["d"]["eg"], g["d"]["eg"])].append(g)
    out["endgames"] = sorted((_eg_row(k, xs) for k, xs in by_kind.items()), key=lambda r: -r["games"])
    out["balance"] = [_eg_row(k, by_bal[k]) for k in BALANCE_ORDER if by_bal.get(k)]
    return out
