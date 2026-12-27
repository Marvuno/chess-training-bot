"""How each tournament AI style sets up a game and picks moves.

``apply_style(profile, info)`` narrows a game's BotProfile copy before the
opening is chosen; ``trap_move`` lets the Aggressive style swap its normal move
for a sharper practical try.
"""
from __future__ import annotations

import os
import random
from typing import List, Optional

import chess
import chess.engine

GAMBIT_WORDS = ("gambit", "countergambit")
NOT_REALLY_GAMBITS = ("queens gambit", "queens gambit declined", "queens gambit accepted")


def _options_to_profile(profile, options: List[dict]) -> None:
    """Offer the game-line chooser a short list of lines (it picks one that fits
    the moves already played)."""
    names = [o["name"] for o in options if o.get("name")]
    paths = [",".join(o["path"]) for o in options if not o.get("name") and o.get("path")]
    profile.chosen_white = list(names)
    profile.chosen_black = list(names)
    profile.chosen_white_paths = list(paths)
    profile.chosen_black_paths = list(paths)


def _weighted_sample(items: List[dict], weight_key: str, k: int) -> List[dict]:
    pool = list(items)
    out = []
    while pool and len(out) < k:
        w = [max(1e-9, x[weight_key]) for x in pool]
        pick = random.choices(range(len(pool)), weights=w, k=1)[0]
        out.append(pool.pop(pick))
    return out


def drilled_options(user_color: str) -> List[dict]:
    """Lines aimed at you: positions you keep getting wrong (weak spots) and the
    openings you score worst in (your imported Lichess games)."""
    out = []
    try:
        from chess_trainer.training import training_log
        spots = training_log.due_spots(user_color)
        ranked = sorted(spots.items(), key=lambda kv: -kv[1].get("misses", 1))
        for key, spot in ranked[:6]:
            path = key.split()
            if len(path) >= 2:
                out.append({"name": None, "path": path, "why": "weak spot"})
    except Exception as e:
        print(f"[tournament] weak spots unavailable: {e}")
    try:
        from chess_trainer.review import lichess_import
        from chess_trainer.training import opening_index
        rows = [r for r in lichess_import.build_report()["rows"]
                if r["color"] == user_color and r["games"] >= 5 and r.get("score_diff") is not None]
        rows.sort(key=lambda r: r["score_diff"] / max(1, r["games"]))
        by_name = {e["name"]: e for e in opening_index._index()["entries"]}
        for r in rows[:4]:
            if r["score_diff"] >= 0:
                break
            e = by_name.get(r["family"])
            if e:
                out.append({"name": e["name"], "path": e["path"], "why": "weak opening"})
    except Exception as e:
        print(f"[tournament] weak openings unavailable: {e}")
    random.shuffle(out)
    return out[:6]


def aggressive_options(bot_color: str) -> List[dict]:
    """Popular gambits / attacking lines decided by the bot's own side."""
    try:
        from chess_trainer.training import opening_index
        entries = opening_index._index()["entries"]
    except Exception as e:
        print(f"[tournament] opening index unavailable: {e}")
        return []
    want_odd = bot_color == "white"  # White decides lines with an odd number of half-moves
    pool = [e for e in entries
            if any(w in e["key"] for w in GAMBIT_WORDS)
            and not e["key"].startswith(NOT_REALLY_GAMBITS)
            and (len(e["path"]) % 2 == 1) == want_odd and e["prob"] >= 0.0002]
    picks = _weighted_sample(pool, "prob", 6)
    return [{"name": e["name"], "path": e["path"], "why": "gambit"} for e in picks]


def apply_style(profile, info: dict) -> str:
    """Set up this game's profile for the tournament style. Returns a short note."""
    style = info["style"]
    bot_color = "black" if info["user_color"] == "white" else "white"
    # serious rules
    profile.coach = False
    profile.drill = False
    profile.serious = True
    profile.sideline = False
    profile.main_line_only = False
    profile.sideline_chance = None
    profile.weak_steer = None
    profile.aggressive = False
    _options_to_profile(profile, [])

    if style == "standard":
        profile.main_line_only = True          # most-played master moves; a popular opening is picked
        return "Standard"
    if style == "fixed":
        line = info.get("fixed_line") or {}
        _options_to_profile(profile, [{"name": line.get("name"), "path": line.get("path") or []}]
                            if line.get("name") else [{"name": None, "path": line.get("path") or []}])
        profile.main_line_only = True
        return f"Fixed Openings: {line.get('name') or 'your line'}"
    if style == "drilled":
        opts = drilled_options(info["user_color"])
        _options_to_profile(profile, opts)
        profile.weak_steer = 1.0               # always head for your weak spots when one is reachable
        profile.sideline = True
        profile.sideline_chance = 0.35         # per book move, once per game -> nearly every game
        return "Drilled" + (f" ({len(opts)} target lines)" if opts else " (no weak spots yet: popular lines)")
    if style == "aggressive":
        opts = aggressive_options(bot_color)
        _options_to_profile(profile, opts)
        profile.aggressive = True
        profile.sideline = True
        profile.sideline_chance = 0.15
        return "Aggressive"
    return style


def _forcing_score(board: chess.Board, move: chess.Move) -> int:
    score = 0
    if board.gives_check(move):
        score += 3
    if board.is_capture(move):
        score += 2
    them = not board.turn
    king = board.king(them)
    if king is not None:
        b = board.copy(stack=False)
        b.push(move)
        zone = chess.SquareSet(chess.BB_KING_ATTACKS[king]) | chess.SquareSet(chess.BB_SQUARES[king])
        before = sum(len(board.attackers(board.turn, sq)) for sq in zone)
        after = sum(len(b.attackers(not b.turn, sq)) for sq in zone)
        if after > before:
            score += 1
    piece = board.piece_at(move.from_square)
    if piece and piece.piece_type == chess.PAWN and king is not None:
        if abs(chess.square_file(move.to_square) - chess.square_file(king)) <= 1:
            score += 1  # pawn storm toward the king
    return score


# ---- Aggressive: practical "trap" moves at the bot's normal strength -----------------------------
# The bot first picks its normal move (Elo-limited Stockfish, or Maia). Then it looks at sharp
# alternatives and plays one when, given how YOU are likely to answer, it does better on average -
# even if it is objectively a bit worse. Limits keep it at its normal strength:
TRAP_RISK = int(os.getenv("AGGRESSIVE_RISK") or 150)        # may be up to this many cp worse than its normal move
TRAP_UPCAP = 40                                            # never more than this many cp better (no strength boost)
TRAP_FLOOR = -250                                          # never steer into a clearly lost position
TRAP_EDGE = 15                                             # a trap must beat the normal move by this much
TRAP_THINK = float(os.getenv("AGGRESSIVE_THINK") or 1.5)    # seconds per move for all the checking
FORCING_BONUS = 8                                          # cp per forcing point (check, capture, king attack)
MAX_SHARP = 6
# Maia lists likely human moves best-first without probabilities: weights by rank
RANK_WEIGHTS = (0.45, 0.2, 0.12, 0.08, 0.05)
# Without Maia: chance a human at club level goes wrong when only N replies hold the position
ONLY_MOVE_ERROR = {1: 0.45, 2: 0.30, 3: 0.18}


def _cp(score, turn) -> int:
    return max(-1500, min(1500, score.pov(turn).score(mate_score=10000)))


def sharp_moves(board: chess.Board, limit: int = MAX_SHARP) -> List[chess.Move]:
    """The most forcing legal moves: checks, captures (sacrifices included), king attacks, pawn storms."""
    scored = [(m, _forcing_score(board, m)) for m in board.legal_moves]
    scored = [(m, f) for m, f in scored if f >= 2]
    scored.sort(key=lambda mf: -mf[1])
    return [m for m, _ in scored[:limit]]


def _replies_value(analyser, board_after: chess.Board, bot: chess.Color, per: float,
                   predict=None) -> Optional[tuple]:
    """(objective cp, practical cp) for the bot after one of its candidate moves.
    objective = against your best reply; practical = averaged over how you're likely to reply."""
    if board_after.is_game_over():
        res = board_after.result()
        v = 10000 if res == ("1-0" if bot == chess.WHITE else "0-1") else 0 if res == "1/2-1/2" else -10000
        return v, v
    try:
        best = analyser.analyse(board_after, chess.engine.Limit(time=per), multipv=4)
    except Exception as e:
        print(f"[aggressive] analysis failed: {e}")
        return None
    best = best if isinstance(best, list) else [best]
    lines = [(i["pv"][0], -_cp(i["score"], board_after.turn)) for i in best if i.get("pv")]   # bot's view
    if not lines:
        return None
    objective = lines[0][1]
    if predict is not None:
        likely = predict(board_after) or []
        known = dict((m.uci(), v) for m, v in lines)
        todo = [chess.Move.from_uci(u) for u in likely if u not in known]
        if todo:
            try:
                more = analyser.analyse(board_after, chess.engine.Limit(time=per), multipv=len(todo), root_moves=todo)
                more = more if isinstance(more, list) else [more]
                for i in more:
                    if i.get("pv"):
                        known[i["pv"][0].uci()] = -_cp(i["score"], board_after.turn)
            except Exception as e:
                print(f"[aggressive] reply check failed: {e}")
        weights = list(zip(likely, RANK_WEIGHTS))
        mass = sum(w for u, w in weights if u in known)
        practical = sum(w * known[u] for u, w in weights if u in known) + (1 - mass) * objective
        return objective, practical
    # no Maia: how many of your replies hold (within 60 cp of your best)?
    holding = sum(1 for _, v in lines if v <= objective + 60)
    p_err = ONLY_MOVE_ERROR.get(holding, 0.08) if len(lines) >= 3 else 0.0
    worse = [v for _, v in lines if v > objective + 60]
    gain = min(300, (min(worse) - objective)) if worse else 0
    return objective, objective + p_err * gain


def trap_move(board: chess.Board, normal: str, analyser, predict=None,
              extra: Optional[List[str]] = None) -> Optional[str]:
    """Aggressive style. ``normal`` = the move the bot would play anyway (at its set strength).
    Returns a sharper move when it's the better practical try within the limits, else None.
    ``predict(board) -> [uci, ...]``: your likely replies (Maia at your rating), best guess first."""
    if analyser is None:
        return None
    bot = board.turn
    cands = [chess.Move.from_uci(normal)]
    for m in sharp_moves(board) + [chess.Move.from_uci(u) for u in (extra or [])]:
        if m not in cands and m in board.legal_moves:
            cands.append(m)
    if len(cands) == 1:
        return None
    per = max(0.03, TRAP_THINK / (2 * len(cands)))
    scored = []
    for m in cands:
        b = board.copy(stack=False)
        b.push(m)
        v = _replies_value(analyser, b, bot, per, predict)
        if v is None:
            if m.uci() == normal:
                return None
            continue
        scored.append((m, v[0], v[1] + FORCING_BONUS * _forcing_score(board, m)))
    base = next((x for x in scored if x[0].uci() == normal), None)
    if base is None:
        return None
    _, obj0, score0 = base
    ok = [(m, obj, sc) for m, obj, sc in scored
          if m.uci() != normal and obj >= obj0 - TRAP_RISK and obj <= obj0 + TRAP_UPCAP
          and (obj >= TRAP_FLOOR or obj >= obj0)]
    if not ok:
        return None
    m, obj, sc = max(ok, key=lambda x: x[2])
    if sc < score0 + TRAP_EDGE:
        return None
    print(f"[aggressive] trap {board.san(m)} (objective {obj:+d}, practical {sc:+.0f}) "
          f"instead of {board.san(chess.Move.from_uci(normal))} ({obj0:+d}, {score0:+.0f})")
    return m.uci()
