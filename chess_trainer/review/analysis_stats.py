"""Game statistics shared by the bot games and imported Lichess games.

Accuracy follows Lichess's published method (https://lichess.org/page/accuracy):
  * win%  = 50 + 50 * (2 / (1 + exp(-0.00368208 * cp)) - 1)
  * move accuracy = 103.1668 * exp(-0.04354 * (win% before - win% after)) - 3.1669
    (+1 uncertainty bonus, capped 0..100; 100 if the move didn't lose win%)
  * game accuracy = average of a volatility-weighted mean and a harmonic mean
    of the move accuracies (weights = std-dev of win% in a sliding window).
Phase accuracy applies the same formula to the moves of that phase only.

Phases use a simplified version of Lichess's game divider:
  * middlegame starts when 10 or fewer queens/rooks/bishops/knights remain,
    or a back rank is thinned out (fewer than 4 pieces), or at move 16;
  * endgame starts when 6 or fewer queens/rooks/bishops/knights remain.

Mistake / blunder = a drop in winning chances of >= 0.2 / >= 0.3 on Lichess's
-1..1 scale (same thresholds as Lichess and the in-game coach).
"""
from __future__ import annotations

import math
from statistics import pstdev
from typing import Dict, List, Optional, Sequence, Tuple

import chess

CP_CAP = 1000
OPENING, MIDDLEGAME, ENDGAME = "opening", "middlegame", "endgame"
PHASES = (OPENING, MIDDLEGAME, ENDGAME)
MIDDLEGAME_BY_PLY = 30  # move 16 at the latest


def clamp_cp(cp: float) -> float:
    return max(-CP_CAP, min(CP_CAP, cp))


def win_percent(cp: float) -> float:
    cp = clamp_cp(cp)
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def winning_chances(cp: float) -> float:
    return (win_percent(cp) - 50) / 50  # -1..1


def move_accuracy(win_before: float, win_after: float) -> float:
    """Both win% from the mover's point of view."""
    if win_after >= win_before:
        return 100.0
    raw = 103.1668100711649 * math.exp(-0.04354415386753951 * (win_before - win_after)) - 3.166924740191411
    return max(0.0, min(100.0, raw + 1))


def judgment(cp_before: float, cp_after: float) -> Optional[str]:
    """'blunder' / 'mistake' / 'inaccuracy' / None, from the mover's view."""
    drop = winning_chances(cp_before) - winning_chances(cp_after)
    if drop >= 0.3:
        return "blunder"
    if drop >= 0.2:
        return "mistake"
    if drop >= 0.1:
        return "inaccuracy"
    return None


def _weighted_and_harmonic(accs: Sequence[float], weights: Sequence[float]) -> Optional[float]:
    if not accs:
        return None
    wsum = sum(weights)
    weighted = sum(a * w for a, w in zip(accs, weights)) / wsum if wsum else sum(accs) / len(accs)
    harmonic = len(accs) / sum(1 / max(a, 1.0) for a in accs)
    return round((weighted + harmonic) / 2, 1)


def _volatility_weights(wins: List[float]) -> List[float]:
    """One weight per move (between position i and i+1), Lichess-style."""
    n = len(wins)
    if n < 2:
        return []
    size = max(2, min(8, n // 10))
    windows = []
    first = wins[:size]
    for _ in range(max(0, size - 2)):
        windows.append(first)
    for i in range(0, n - size + 1):
        windows.append(wins[i:i + size])
    weights = [max(0.5, min(12.0, pstdev(w))) for w in windows]
    moves = n - 1
    if len(weights) < moves:
        weights += [weights[-1] if weights else 1.0] * (moves - len(weights))
    return weights[:moves]


def game_accuracy(evals_white: List[float], color: bool, phases: List[str]) -> Dict[str, Optional[float]]:
    """Accuracy for one side.

    evals_white: centipawn evals (White's view) for the start position and
        after every half-move, so len = half-moves + 1.
    phases: phase of the position BEFORE each half-move (len = half-moves).
    Returns {'opening','middlegame','endgame','total'}.
    """
    wins = [win_percent(cp) for cp in evals_white]
    weights = _volatility_weights(wins)
    per: Dict[str, Tuple[List[float], List[float]]] = {p: ([], []) for p in PHASES}
    all_a, all_w = [], []
    for i in range(len(wins) - 1):
        mover = chess.WHITE if i % 2 == 0 else chess.BLACK
        if mover != color:
            continue
        before, after = wins[i], wins[i + 1]
        if color == chess.BLACK:
            before, after = 100 - before, 100 - after
        acc = move_accuracy(before, after)
        w = weights[i] if i < len(weights) else 1.0
        all_a.append(acc)
        all_w.append(w)
        ph = phases[i] if i < len(phases) else MIDDLEGAME
        per[ph][0].append(acc)
        per[ph][1].append(w)
    out = {p: _weighted_and_harmonic(*per[p]) for p in PHASES}
    out["total"] = _weighted_and_harmonic(all_a, all_w)
    return out


def accuracy_from_pairs(pairs: List[Tuple[str, float, float]]) -> Dict[str, Optional[float]]:
    """Accuracy for one side when only that side's moves were analysed (bot
    games). pairs = (phase, eval before = best move's eval, eval after your
    move), centipawns from your point of view. Volatility weights come from the
    sequence of your win% values."""
    if not pairs:
        return {p: None for p in PHASES + ("total",)}
    wins = [win_percent(b) for _, b, _ in pairs] + [win_percent(pairs[-1][2])]
    weights = _volatility_weights(wins)
    per: Dict[str, Tuple[List[float], List[float]]] = {p: ([], []) for p in PHASES}
    all_a, all_w = [], []
    for i, (ph, b, a) in enumerate(pairs):
        acc = move_accuracy(win_percent(b), win_percent(a))
        w = weights[i] if i < len(weights) else 1.0
        all_a.append(acc); all_w.append(w)
        per[ph][0].append(acc); per[ph][1].append(w)
    out = {p: _weighted_and_harmonic(*per[p]) for p in PHASES}
    out["total"] = _weighted_and_harmonic(all_a, all_w)
    return out


def errors_by_phase(evals_white: List[float], color: bool, phases: List[str]) -> Dict[str, int]:
    """Mistakes + blunders (combined) for one side, per phase and total."""
    out = {p: 0 for p in PHASES}
    for i in range(len(evals_white) - 1):
        mover = chess.WHITE if i % 2 == 0 else chess.BLACK
        if mover != color:
            continue
        sign = 1 if color == chess.WHITE else -1
        j = judgment(sign * evals_white[i], sign * evals_white[i + 1])
        if j in ("mistake", "blunder"):
            out[phases[i] if i < len(phases) else MIDDLEGAME] += 1
    out["total"] = sum(out[p] for p in PHASES)
    return out


# ---- phase divider ---------------------------------------------------------------
def _majors_minors(board: chess.Board) -> int:
    return sum(len(board.pieces(t, c)) for t in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
               for c in (chess.WHITE, chess.BLACK))


def _backrank_sparse(board: chess.Board) -> bool:
    white = sum(1 for sq in chess.SquareSet(chess.BB_RANK_1) if (p := board.piece_at(sq)) and p.color == chess.WHITE)
    black = sum(1 for sq in chess.SquareSet(chess.BB_RANK_8) if (p := board.piece_at(sq)) and p.color == chess.BLACK)
    return white < 4 or black < 4


def phases_for_moves(moves: List[chess.Move]) -> List[str]:
    """Phase of the position before each half-move."""
    board = chess.Board()
    out = []
    phase = OPENING
    for i, mv in enumerate(moves):
        mm = _majors_minors(board)
        if phase == OPENING and (mm <= 10 or _backrank_sparse(board) or i >= MIDDLEGAME_BY_PLY):
            phase = MIDDLEGAME
        if phase != ENDGAME and mm <= 6:
            phase = ENDGAME
        out.append(phase)
        board.push(mv)
    return out


def phase_of(board: chess.Board, previous: str = OPENING) -> str:
    """Phase of a single position, never going backwards from ``previous``."""
    mm = _majors_minors(board)
    phase = previous
    if phase == OPENING and (mm <= 10 or _backrank_sparse(board) or len(board.move_stack) >= MIDDLEGAME_BY_PLY):
        phase = MIDDLEGAME
    if phase != ENDGAME and mm <= 6:
        phase = ENDGAME
    return phase


def book_exit(moves: List[str], trie: Optional[dict], db, my_color: bool) -> Optional[dict]:
    """First half-move that left the opening book.

    Returns {'move': move number, 'ply': index, 'by': 'you'|'opponent'|'book end',
    'at_book_end': bool} or None if the game never left the book."""
    if trie is None or db is None:
        return None
    node = trie
    board = chess.Board()
    for i, u in enumerate(moves):
        kids = (node or {}).get("children") or {}
        mover_is_me = board.turn == my_color
        if not kids:
            return {"move": board.fullmove_number, "ply": i, "by": "book end", "at_book_end": True}
        if u not in kids:
            return {"move": board.fullmove_number, "ply": i, "by": "you" if mover_is_me else "opponent",
                    "at_book_end": False}
        node = kids[u]
        try:
            board.push_uci(u)
        except ValueError:
            return None
    return None


def performance_rating(opp_ratings: Sequence[float], scores: Sequence[float]) -> Optional[int]:
    """Performance rating: average opponent rating + the rating difference that
    your score implies (inverse Elo formula). Score clamped to 2%-98%, so a
    perfect or zero score shows as about +/-680 rather than infinity."""
    pairs = [(r, s) for r, s in zip(opp_ratings, scores) if r]
    if not pairs:
        return None
    avg = sum(r for r, _ in pairs) / len(pairs)
    p = min(0.98, max(0.02, sum(s for _, s in pairs) / len(pairs)))
    return round(avg - 400 * math.log10(1 / p - 1))


def expected_score(my_rating: float, opp_rating: float) -> float:
    return 1 / (1 + 10 ** ((opp_rating - my_rating) / 400))
