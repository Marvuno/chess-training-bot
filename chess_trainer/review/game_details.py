"""Compact per-game details kept for the Report Card's deeper sections.

Stored on each imported game (``my_games.json``):
  ev      eval in centipawns from YOUR side, start position + after every half-move
  ph      [first middlegame ply, first endgame ply] (None if never reached)
  clk     clock left after each half-move, tenths of a second ([] if the site gave none)
  tc      [initial seconds, increment seconds]
  status  how the game ended (mate, resign, outoftime, draw, stalemate, timeout, ...)
  oacc    your opponent's accuracy by phase (Lichess method)
  oerr    your opponent's mistakes + blunders by phase
  eg      endgame type when the endgame starts (Pawn, Rook, Minor Piece, Queen, Rook + Minor, Mixed)
  mv      every move (UCI), so later analysis never needs a download again
  mk      facts about each mistake / blunder, both sides: {"p": ply, "me": bool, "h": moves that held
          (Stockfish, 3 lines; None if not checked), "hang": a piece left en prise after the move,
          "thr": that piece was already en prise before it (a threat not dealt with)}
"""
from __future__ import annotations

from typing import List, Optional

import chess
import chess.engine

from chess_trainer.review import analysis_stats as stats

VERSION = 1
MK_VERSION = 2          # 2: adds egm (material when the endgame starts)
HOLD_CP = 60          # a reply "holds" when it is within this many cp of the best
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}


def en_prise(board: chess.Board, color: bool) -> set:
    """Squares of `color`'s pieces (not pawns or king) that the side to move could take for profit:
    undefended and attacked, or attacked by something cheaper."""
    out = set()
    for sq, piece in board.piece_map().items():
        if piece.color != color or piece.piece_type in (chess.PAWN, chess.KING):
            continue
        attackers = board.attackers(not color, sq)
        if not attackers:
            continue
        cheapest = min(VALUES[board.piece_type_at(a)] for a in attackers)
        if not board.attackers(color, sq) or cheapest < VALUES[piece.piece_type]:
            out.add(sq)
    return out


def endgame_material(board: chess.Board, my_color: bool) -> dict:
    """Pieces (not kings or pawns) and pawns for each side when the endgame starts, from your side.
    Bishops carry their square colour (l / d) so same- and opposite-coloured bishops can be told apart."""
    def side(color):
        letters = "".join(sorted(chess.piece_symbol(p.piece_type).upper()
                                 for p in board.piece_map().values()
                                 if p.color == color and p.piece_type not in (chess.KING, chess.PAWN)))
        bish = ["l" if (chess.square_file(sq) + chess.square_rank(sq)) % 2 else "d"
                for sq in board.pieces(chess.BISHOP, color)]
        return letters, len(board.pieces(chess.PAWN, color)), bish
    m, mp, mb = side(my_color)
    o, op, ob = side(not my_color)
    return {"me": m, "opp": o, "mp": mp, "op": op, "mb": mb, "ob": ob}


def endgame_material_from_moves(moves: List[chess.Move], end_ply: Optional[int], my_color: bool) -> Optional[dict]:
    if end_ply is None:
        return None
    b = chess.Board()
    for mv in moves[:end_ply]:
        b.push(mv)
    return endgame_material(b, my_color)


def holding_moves(board: chess.Board, engine, think: float) -> Optional[int]:
    """How many moves keep the position (within HOLD_CP of the best), checking the top 3."""
    legal = board.legal_moves.count()
    if legal <= 1:
        return legal
    try:
        infos = engine.analyse(board, chess.engine.Limit(time=think), multipv=min(3, legal))
    except Exception:
        return None
    infos = infos if isinstance(infos, list) else [infos]
    vals = [i["score"].pov(board.turn).score(mate_score=10000) for i in infos if i.get("pv")]
    if not vals:
        return None
    return sum(1 for v in vals if v >= vals[0] - HOLD_CP)


def mistake_facts(moves: List[chess.Move], ev_mine: List[int], my_color: bool,
                  engine=None, think: float = 0.1) -> List[dict]:
    """Facts for every mistake or blunder in the game, yours and your opponent's."""
    out = []
    board = chess.Board()
    for i, mv in enumerate(moves):
        if i + 1 >= len(ev_mine):
            break
        me = board.turn == my_color
        sign = 1 if me else -1
        if stats.judgment(sign * ev_mine[i], sign * ev_mine[i + 1]) in ("mistake", "blunder"):
            mover = board.turn
            before = en_prise(board, mover)
            h = holding_moves(board, engine, think) if engine is not None else None
            after_board = board.copy(stack=False)
            after_board.push(mv)
            after = en_prise(after_board, mover)
            out.append({"p": i, "me": me, "h": h, "hang": bool(after),
                        # a piece that was already hanging is still hanging: the threat wasn't dealt with
                        "thr": bool(after & before)})
        board.push(mv)
    return out


def endgame_type(board: chess.Board) -> str:
    """Kind of endgame from the pieces left (kings and pawns aside)."""
    kinds = set()
    for pt, name in ((chess.QUEEN, "Q"), (chess.ROOK, "R"), (chess.BISHOP, "M"), (chess.KNIGHT, "M")):
        if board.pieces(pt, chess.WHITE) or board.pieces(pt, chess.BLACK):
            kinds.add(name)
    if not kinds:
        return "Pawn"
    if kinds == {"R"}:
        return "Rook"
    if kinds == {"M"}:
        return "Minor Piece"
    if kinds == {"Q"}:
        return "Queen"
    if kinds == {"R", "M"}:
        return "Rook + Minor"
    return "Mixed"


def build(raw: dict, moves: List[chess.Move], evals_white: List[float], phases: List[str], my_color: bool,
          engine=None, think: float = 0.1) -> dict:
    sign = 1 if my_color == chess.WHITE else -1
    ph: List[Optional[int]] = [None, None]
    for i, p in enumerate(phases):
        if p != stats.OPENING and ph[0] is None:
            ph[0] = i
        if p == stats.ENDGAME and ph[1] is None:
            ph[1] = i
            break
    if ph[1] is not None and ph[0] is None:
        ph[0] = ph[1]
    eg = egm = None
    if ph[1] is not None:
        b = chess.Board()
        for mv in moves[:ph[1]]:
            b.push(mv)
        eg = endgame_type(b)
        egm = endgame_material(b, my_color)
    clocks = raw.get("clocks") or []          # centiseconds after each half-move
    clock = raw.get("clock") or {}
    initial = clock.get("initial")
    return {
        "ev": [int(round(sign * e)) for e in evals_white],
        "ph": ph,
        "clk": [int(c) // 10 for c in clocks[:len(moves)]],
        "tc": [initial, clock.get("increment") or 0] if initial else None,
        "status": raw.get("status"),
        "oacc": stats.game_accuracy(evals_white, not my_color, phases),
        "oerr": stats.errors_by_phase(evals_white, not my_color, phases),
        "eg": eg,
        "dv": VERSION,
        "mv": [m.uci() for m in moves],
        "mk": mistake_facts(moves, [int(round(sign * e)) for e in evals_white], my_color, engine, think),
        "mkv": MK_VERSION,
        "egm": egm,
    }
