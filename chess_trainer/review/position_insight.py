"""Position insight for Game Review: what kind of position it is, the textbook plan
for that kind of position, and the plan hidden in Stockfish's best line.

Everything here is rule-based and checkable (python-chess only, no engine calls):
the AI coach receives these labels as facts and explains them; it never decides them.

    diagnose(board, me)          -> {"phase", "types": [...], "imbalances": [...], "plans": [...]}
    plan_from_line(board, ucis)  -> {"steps": [...], "wing": "queenside"|"kingside"|"centre"|None}
    move_wing(board, uci)        -> the wing a single move plays on
    find_drifts(wps, mover_is_me) -> stretches where your chances slid without one big mistake

A label is only given when its pattern clearly matches; many positions get no
structure label at all, and that's fine (the coach then works from the imbalances).
"""
from __future__ import annotations

from typing import Dict, List, Optional

import chess

from chess_trainer.review import analysis_stats as stats

VAL = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook",
        chess.QUEEN: "queen", chess.KING: "king"}


# ---- small helpers ---------------------------------------------------------------
def _pawns(board, color):
    return board.pieces(chess.PAWN, color)


def _has_pawn_on_file(board, color, f) -> bool:
    return 0 <= f < 8 and bool(_pawns(board, color) & chess.BB_FILES[f])


def _who(color, me) -> str:
    return "you" if color == me else "your opponent"


def _whose(color, me) -> str:
    return "your" if color == me else "your opponent's"


def _rel_rank(sq, color) -> int:
    """Rank from that side's point of view (0 = its back rank)."""
    r = chess.square_rank(sq)
    return r if color == chess.WHITE else 7 - r


def _pawn_attackable(board, sq, by) -> bool:
    """Can a pawn of colour ``by`` ever attack ``sq`` (a pawn on an adjacent file behind it)?"""
    f, r = chess.square_file(sq), chess.square_rank(sq)
    for af in (f - 1, f + 1):
        if not 0 <= af < 8:
            continue
        for p in _pawns(board, by) & chess.BB_FILES[af]:
            pr = chess.square_rank(p)
            if (by == chess.WHITE and pr < r) or (by == chess.BLACK and pr > r):
                return True
    return False


def outposts(board, color) -> List[str]:
    """Squares in the opponent's half, supported by your pawn, that no enemy pawn can attack."""
    out = []
    for sq in chess.SQUARES:
        if not 3 <= _rel_rank(sq, color) <= 5 or not 1 <= chess.square_file(sq) <= 6:
            continue
        p = board.piece_at(sq)
        if p and p.color == color and p.piece_type == chess.PAWN:
            continue
        supported = any(board.piece_at(a) == chess.Piece(chess.PAWN, color) for a in board.attackers(color, sq))
        if supported and not _pawn_attackable(board, sq, not color):
            out.append(chess.square_name(sq))
    # most central first, at most 3
    out.sort(key=lambda s: abs(3.5 - chess.FILE_NAMES.index(s[0])))
    return out[:3]


def _passed(board, color) -> List[int]:
    res = []
    for sq in _pawns(board, color):
        f, r = chess.square_file(sq), chess.square_rank(sq)
        ahead = chess.BB_EMPTY
        for x in (f - 1, f, f + 1):
            if not 0 <= x < 8:
                continue
            for rr in (range(r + 1, 8) if color == chess.WHITE else range(0, r)):
                ahead |= chess.BB_SQUARES[chess.square(x, rr)]
        if not (_pawns(board, not color) & ahead):
            res.append(sq)
    return res


def _wing_of_file(f: float) -> str:
    return "queenside" if f < 2.8 else "kingside" if f > 4.2 else "centre"


def _king_wing(board, color) -> Optional[str]:
    k = board.king(color)
    if k is None:
        return None
    f = chess.square_file(k)
    return "queenside" if f <= 2 else "kingside" if f >= 5 else "centre"


# ---- structure labels --------------------------------------------------------------
STRUCTURE_PLANS = {
    "iqp_owner": ("Keep pieces on the board and play actively: aim at the opponent's king, use the outposts next to "
                  "the isolated pawn for your knights, and look for the pawn break that frees it."),
    "iqp_against": ("Blockade the square in front of the isolated pawn (a knight is ideal there), trade pieces - "
                    "especially minor pieces - and attack the pawn later; it gets weaker as the board empties."),
    "hanging_owner": ("Keep the two pawns side by side and use the space they give; push one only when it wins "
                      "something concrete, otherwise you leave a hole and a backward pawn."),
    "hanging_against": ("Put pressure on the pair with rooks and minor pieces to force one forward, then "
                        "blockade the square in front of it and attack the one left behind."),
    "carlsbad_minority": ("Minority attack: push the b- and a-pawns against the opponent's queenside majority "
                          "to leave them a weak c-pawn, or prepare the central break with f3 and e4."),
    "carlsbad_defender": ("Counterplay on the kingside or in the centre (a knight on e4 is a key square), and "
                          "meet the minority attack actively rather than waiting."),
    "closed_centre": ("With the centre locked, play happens on the wings: attack on the side where your pawns "
                      "point (where you have more space), usually with a pawn break against the base of the "
                      "opponent's chain. Move pieces to that wing first."),
    "open_centre": ("With the centre open, piece activity matters most: develop, put rooks on the open files, "
                    "keep your king safe and look for tactics. Pawn moves matter less than piece moves."),
    "opposite_castling": ("Kings on opposite wings: it's a race. Push the pawns in front of the opponent's king to "
                          "open files, and treat speed as more important than a pawn."),
}

ENDGAME_PLANS = {
    "pawn": ("Pawn endgame: every tempo counts. Activate the king first, count moves before races, use the "
             "opposition, and an outside passed pawn usually wins."),
    "rook": ("Rook endgame: rook activity is worth about a pawn. Put rooks behind passed pawns (yours or "
             "theirs), cut off the enemy king, and bring your king up."),
    "opposite_bishops": ("Opposite-coloured bishops: often drawn even a pawn or two down. The defender sets up a "
                         "blockade on the squares of their bishop's colour; the attacker needs two passed pawns "
                         "far apart."),
    "minor": ("Minor-piece endgame: a bishop is better with pawns on both wings and an open board; a knight is "
              "better with all pawns on one wing. Centralise the king and create a passed pawn."),
    "queen": ("Queen endgame: a passed pawn is the main asset - push it with the queen's support while keeping "
              "your king safe from perpetual check."),
    "general": ("Endgame: the king becomes a fighting piece - bring it to the centre or towards the pawns, "
                "create passed pawns, and trade pieces (not pawns) when you're ahead."),
}


def _structure(board, me) -> List[dict]:
    """[{"key", "label", "plan"}] - only clear, recognisable patterns."""
    out = []
    for color in (chess.WHITE, chess.BLACK):
        d = chess.FILE_NAMES.index("d")
        # isolated queen's pawn
        dp = _pawns(board, color) & chess.BB_FILES[d]
        if len(dp) == 1 and not _has_pawn_on_file(board, color, 2) and not _has_pawn_on_file(board, color, 4):
            sq = next(iter(dp))
            if 2 <= _rel_rank(sq, color) <= 4:
                out.append({"key": "iqp", "owner": color,
                            "label": f"Isolated queen's pawn ({_whose(color, me)} {chess.square_name(sq)})",
                            "plan_you": STRUCTURE_PLANS["iqp_owner" if color == me else "iqp_against"]})
        # hanging pawns (c + d side by side, no b / e pawns)
        cp, dpp = _pawns(board, color) & chess.BB_FILES[2], _pawns(board, color) & chess.BB_FILES[3]
        if len(cp) == 1 and len(dpp) == 1 and not _has_pawn_on_file(board, color, 1) \
                and not _has_pawn_on_file(board, color, 4):
            c_sq, d_sq = next(iter(cp)), next(iter(dpp))
            if chess.square_rank(c_sq) == chess.square_rank(d_sq) and 2 <= _rel_rank(c_sq, color) <= 4:
                out.append({"key": "hanging", "owner": color,
                            "label": f"Hanging pawns ({_whose(color, me)} c- and d-pawns)",
                            "plan_you": STRUCTURE_PLANS["hanging_owner" if color == me else "hanging_against"]})
    # Carlsbad: White d4 without c-pawn vs Black d5 + c6 without e-pawn (or the colour-reversed version)
    for w, b in ((chess.WHITE, chess.BLACK), (chess.BLACK, chess.WHITE)):
        d_own = chess.D4 if w == chess.WHITE else chess.D5
        d_opp = chess.D5 if w == chess.WHITE else chess.D4
        c_opp = chess.C6 if w == chess.WHITE else chess.C3
        if (board.piece_at(d_own) == chess.Piece(chess.PAWN, w) and board.piece_at(d_opp) == chess.Piece(chess.PAWN, b)
                and board.piece_at(c_opp) == chess.Piece(chess.PAWN, b)
                and not _has_pawn_on_file(board, w, 2) and not _has_pawn_on_file(board, b, 4)):
            out.append({"key": "carlsbad", "owner": w,
                        "label": "Carlsbad structure (the Queen's Gambit Exchange pawn structure)",
                        "plan_you": STRUCTURE_PLANS["carlsbad_minority" if w == me else "carlsbad_defender"]})
    # centre: locked / open
    locked = 0
    for f in (2, 3, 4, 5):
        for sq in _pawns(board, chess.WHITE) & chess.BB_FILES[f]:
            ahead = sq + 8
            if ahead < 64 and board.piece_at(ahead) == chess.Piece(chess.PAWN, chess.BLACK):
                locked += 1
    central = sum(len(_pawns(board, c) & (chess.BB_FILES[3] | chess.BB_FILES[4])) for c in (chess.WHITE, chess.BLACK))
    if locked >= 2 and not any(s["key"] == "carlsbad" for s in out):
        out.append({"key": "closed", "owner": None, "label": "Closed centre (locked pawn chains)",
                    "plan_you": STRUCTURE_PLANS["closed_centre"] + _space_note(board, me)})
    elif central <= 1:
        out.append({"key": "open", "owner": None, "label": "Open centre", "plan_you": STRUCTURE_PLANS["open_centre"]})
    # opposite-side castling with queens on
    kw_me, kw_opp = _king_wing(board, me), _king_wing(board, not me)
    if (board.pieces(chess.QUEEN, chess.WHITE) and board.pieces(chess.QUEEN, chess.BLACK)
            and {kw_me, kw_opp} == {"queenside", "kingside"}):
        out.append({"key": "opposite_castling", "owner": None, "label": "Kings castled on opposite wings",
                    "plan_you": STRUCTURE_PLANS["opposite_castling"]})
    return out


def _space_note(board, color) -> str:
    w = _space_wing(board, color)
    return f" Your extra space is on the {w}." if w else ""


def _space_wing(board, color) -> Optional[str]:
    """The wing where ``color`` has advanced pawns (more space)."""
    score = {"queenside": 0, "kingside": 0}
    for sq in _pawns(board, color):
        rr = _rel_rank(sq, color)
        if rr >= 4:
            f = chess.square_file(sq)
            if f <= 3:
                score["queenside"] += rr - 3
            if f >= 4:
                score["kingside"] += rr - 3
    if score["queenside"] == score["kingside"]:
        return None
    return max(score, key=score.get)


def _endgame_type(board) -> Optional[str]:
    pieces = {c: {t: len(board.pieces(t, c)) for t in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)}
              for c in (chess.WHITE, chess.BLACK)}
    total = {c: sum(pieces[c].values()) for c in pieces}
    if total[chess.WHITE] == 0 and total[chess.BLACK] == 0:
        return "pawn"
    if pieces[chess.WHITE][chess.QUEEN] or pieces[chess.BLACK][chess.QUEEN]:
        only_q = all(pieces[c][chess.QUEEN] == total[c] for c in pieces)
        return "queen" if only_q else "general"
    if all(pieces[c][chess.ROOK] == total[c] for c in pieces):
        return "rook"
    wb, bb = board.pieces(chess.BISHOP, chess.WHITE), board.pieces(chess.BISHOP, chess.BLACK)
    if (total[chess.WHITE] == pieces[chess.WHITE][chess.BISHOP] == 1 and
            total[chess.BLACK] == pieces[chess.BLACK][chess.BISHOP] == 1):
        sw, sb = next(iter(wb)), next(iter(bb))
        if (chess.square_file(sw) + chess.square_rank(sw)) % 2 != (chess.square_file(sb) + chess.square_rank(sb)) % 2:
            return "opposite_bishops"
    if all(pieces[c][chess.ROOK] == 0 for c in pieces):
        return "minor"
    return "general"


def _imbalances(board, me) -> List[str]:
    out = []
    opening = max(len(board.move_stack), 2 * (board.fullmove_number - 1)) < 20
    mat = {c: sum(VAL[p.piece_type] for p in board.piece_map().values() if p.color == c) for c in (chess.WHITE, chess.BLACK)}
    diff = mat[me] - mat[not me]
    if diff:
        out.append(f"Material: {'you' if diff > 0 else 'your opponent'} {'is' if diff < 0 else 'are'} up "
                   f"{abs(diff)} point{'s' if abs(diff) != 1 else ''}")
    for c in (me, not me):
        minors = {t: len(board.pieces(t, c)) for t in (chess.KNIGHT, chess.BISHOP)}
        o = {t: len(board.pieces(t, not c)) for t in (chess.KNIGHT, chess.BISHOP, chess.ROOK)}
        if len(board.pieces(chess.BISHOP, c)) >= 2 and len(board.pieces(chess.BISHOP, not c)) < 2:
            out.append(f"{_whose(c, me).capitalize()} bishop pair (strong on an open board)")
        if len(board.pieces(chess.ROOK, c)) > o[chess.ROOK] and minors[chess.KNIGHT] + minors[chess.BISHOP] < o[chess.KNIGHT] + o[chess.BISHOP]:
            out.append(f"{_who(c, me).capitalize()} {'have' if c == me else 'has'} the exchange (rook for a minor piece)")
        # bad bishop: 3+ own pawns on the bishop's colour, 2+ of them fixed (blocked) in the centre
        for bsq in board.pieces(chess.BISHOP, c):
            col = (chess.square_file(bsq) + chess.square_rank(bsq)) % 2
            same = [p for p in _pawns(board, c) if (chess.square_file(p) + chess.square_rank(p)) % 2 == col]
            step = 8 if c == chess.WHITE else -8
            fixed = [p for p in same if 0 <= p + step < 64
                     and board.piece_at(p + step) == chess.Piece(chess.PAWN, not c)
                     and 2 <= chess.square_file(p) <= 5]
            if not opening and len(same) >= 3 and len(fixed) >= 2:
                out.append(f"{_whose(c, me).capitalize()} bishop on {chess.square_name(bsq)} is hemmed in by its "
                           f"own pawns on the same colour (a 'bad' bishop)")
        posts = outposts(board, c)
        if posts:
            out.append(f"Outpost squares for {_whose(c, me)} pieces: {', '.join(posts)} "
                       f"(supported by a pawn, can't be chased by enemy pawns)")
        passed = [chess.square_name(s) for s in _passed(board, c)]
        if passed:
            out.append(f"{_whose(c, me).capitalize()} passed pawn{'s' if len(passed) > 1 else ''}: {', '.join(passed)}")
    # open files and who controls them (middlegame only: in endgames most files are open)
    endgame = stats.phase_of(board, stats.MIDDLEGAME) == stats.ENDGAME
    for f in ([] if endgame else range(8)):
        if not (_pawns(board, chess.WHITE) | _pawns(board, chess.BLACK)) & chess.BB_FILES[f]:
            on = [c for c in (me, not me) if (board.pieces(chess.ROOK, c) | board.pieces(chess.QUEEN, c)) & chess.BB_FILES[f]]
            who = (" (" + " and ".join(_who(c, me) for c in on) + " on it)") if on else " (nobody on it yet)"
            out.append(f"Open {chess.FILE_NAMES[f]}-file{who}")
    if board.pieces(chess.QUEEN, not me):
        k = board.king(me)
        if k is not None:
            shield = sum(1 for sq in chess.SquareSet(chess.BB_KING_ATTACKS[k])
                         if board.piece_at(sq) == chess.Piece(chess.PAWN, me))
            if shield <= 1 and _rel_rank(k, me) <= 1:
                out.append("Your king has few pawns in front of it (watch for attacks)")
    return out


def diagnose(board: chess.Board, me: bool) -> dict:
    """What kind of position this is, from your point of view."""
    played_plies = max(len(board.move_stack), 2 * (board.fullmove_number - 1))  # works from a FEN too
    phase = stats.phase_of(board, stats.MIDDLEGAME if played_plies >= 20 else stats.OPENING)
    types, plans = [], []
    if phase == stats.ENDGAME:
        et = _endgame_type(board)
        label = {"pawn": "Pawn endgame", "rook": "Rook endgame", "opposite_bishops": "Opposite-coloured bishop endgame",
                 "minor": "Minor-piece endgame", "queen": "Queen endgame", "general": "Endgame"}[et]
        types.append(label)
        plans.append(ENDGAME_PLANS[et])
    else:
        for s in _structure(board, me):
            types.append(s["label"])
            plans.append(s["plan_you"])
    return {"phase": phase, "types": types, "imbalances": _imbalances(board, me), "plans": plans}


# ---- the plan inside an engine line -----------------------------------------------------
def move_wing(board: chess.Board, uci: str) -> Optional[str]:
    try:
        mv = chess.Move.from_uci(uci)
    except ValueError:
        return None
    return _wing_of_file((chess.square_file(mv.from_square) + 2 * chess.square_file(mv.to_square)) / 3)


def plan_from_line(board: chess.Board, ucis: List[str], plies: int = 10) -> dict:
    """Turn the mover's moves in an engine line into plan steps (in the line's own notation)."""
    b = board.copy()
    mover = b.turn
    steps, files, moved = [], [], {}
    posts = set(outposts(board, mover))
    for k, u in enumerate(ucis[:plies]):
        try:
            mv = chess.Move.from_uci(u)
        except ValueError:
            break
        if mv not in b.legal_moves:
            break
        num = b.fullmove_number
        san = b.san(mv)
        label = f"{num}.{san}" if b.turn == chess.WHITE else f"{num}...{san}"
        if b.turn == mover:
            p = b.piece_at(mv.from_square)
            to = chess.square_name(mv.to_square)
            files.append(chess.square_file(mv.to_square))
            moved.setdefault(mv.from_square, []).append((label, mv))
            captured = b.piece_at(mv.to_square)
            after = b.copy()
            after.push(mv)
            # what the moved piece now attacks: an undefended piece, or a more valuable one
            targets = [t for t in after.attacks(mv.to_square)
                       if after.piece_at(t) and after.piece_at(t).color != mover
                       and after.piece_at(t).piece_type != chess.KING
                       and (VAL[after.piece_at(t).piece_type] > VAL[p.piece_type]
                            or not after.is_attacked_by(not mover, t))]
            if b.is_castling(mv):
                steps.append(("castle", label))
            elif captured is not None and (VAL[captured.piece_type] > VAL[p.piece_type]
                                           or not b.is_attacked_by(not mover, mv.to_square)):
                steps.append((f"win the {NAME[captured.piece_type]} on {to}", label))
            elif targets and not after.is_check():
                t = max(targets, key=lambda t: VAL[after.piece_at(t).piece_type])
                steps.append((f"attack the {NAME[after.piece_at(t).piece_type]} on {chess.square_name(t)}", label))
            elif (p.piece_type in (chess.KNIGHT, chess.BISHOP) and _rel_rank(mv.from_square, mover) == 0
                  and stats.phase_of(b) == stats.OPENING):
                steps.append(("develop", label))
            elif p.piece_type == chess.PAWN:
                after = b.copy()
                after.push(mv)
                hits = any(after.piece_at(a) == chess.Piece(chess.PAWN, not mover)
                           for a in after.attacks(mv.to_square))
                if mv.from_square in _passed(b, mover):
                    steps.append(("push the passed pawn", label))
                elif (captured is not None and captured.piece_type == chess.PAWN) or (captured is None and hits):
                    steps.append(("pawn break", label))
                elif _rel_rank(mv.to_square, mover) >= 4:
                    steps.append(("gain space with", label))
            elif p.piece_type == chess.KING and stats.phase_of(b, stats.MIDDLEGAME) == stats.ENDGAME:
                steps.append(("bring the king up", label))
            elif captured is not None and VAL[captured.piece_type] == VAL[p.piece_type] and p.piece_type != chess.PAWN:
                steps.append((f"trade {NAME[p.piece_type]}s", label))
            elif p.piece_type in (chess.KNIGHT, chess.BISHOP) and to in posts:
                steps.append((f"put the {NAME[p.piece_type]} on the {to} outpost", label))
            elif (p.piece_type == chess.ROOK and chess.square_file(mv.to_square) != chess.square_file(mv.from_square)
                  and not ((_pawns(b, chess.WHITE) | _pawns(b, chess.BLACK)) & chess.BB_FILES[chess.square_file(mv.to_square)])):
                steps.append((f"rook to the open {chess.FILE_NAMES[chess.square_file(mv.to_square)]}-file", label))
            elif p.piece_type == chess.ROOK and _rel_rank(mv.to_square, mover) == 6:
                steps.append(("rook to the 7th rank", label))
            elif b.gives_check(mv):
                steps.append(("check", label))
        b.push(mv)
    # merge repeats of the same idea: "pawn break 12.b4, 13.axb4"
    merged: Dict[str, List[str]] = {}
    for kind, label in steps:
        merged.setdefault(kind, []).append(label)
    uniq = [f"{kind} ({', '.join(labels[:3])})" for kind, labels in merged.items()][:4]
    wing = _wing_of_file(sum(files) / len(files)) if files else None
    return {"steps": uniq, "wing": wing}


def plan_sentence(plan: dict) -> Optional[str]:
    if not plan or not plan.get("steps"):
        return None
    s = plan["steps"]
    return (s[0][0].upper() + s[0][1:] + ("" if len(s) == 1 else ", then " + ", then ".join(s[1:])) + ".")


# ---- drift: slow slides without one big mistake ------------------------------------------
def find_drifts(wps: List[float], mover_is_me: List[bool], window: int = 6,
                min_slide: float = 12.0, big_mistake: float = 20.0, max_found: int = 2) -> List[dict]:
    """Stretches of ``window`` of your moves where your winning chances (your view, per
    position) slid by ``min_slide``+ points in total from your own moves, with none of them a
    mistake by itself. Returns [{"start", "end", "wp_start", "wp_end", "lost"}] (plies)."""
    mine = [i for i, m in enumerate(mover_is_me) if m]
    found = []
    for a in range(0, max(0, len(mine) - window + 1)):
        seg = mine[a:a + window]
        losses = [max(0.0, wps[i] - wps[i + 1]) for i in seg if i + 1 < len(wps)]
        if not losses or max(losses) >= big_mistake:
            continue
        lost = sum(losses)
        net = wps[seg[0]] - wps[seg[-1] + 1]
        if lost >= min_slide and net >= min_slide * 0.8 and wps[seg[0]] >= 25:
            found.append({"start": seg[0], "end": seg[-1], "wp_start": wps[seg[0]], "wp_end": wps[seg[-1] + 1],
                          "lost": round(lost, 1)})
    found.sort(key=lambda d: -d["lost"])
    out = []
    for d in found:
        if all(d["end"] < o["start"] or d["start"] > o["end"] for o in out):
            out.append(d)
        if len(out) >= max_found:
            break
    return sorted(out, key=lambda d: d["start"])
