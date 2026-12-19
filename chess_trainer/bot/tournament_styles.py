"""How each tournament AI style sets up a game and picks moves.

``apply_style(profile, info)`` narrows a game's BotProfile copy before the
opening is chosen; ``aggressive_move`` replaces the engine's move choice for
the Aggressive style.
"""
from __future__ import annotations

import random
from typing import List, Optional

import chess
import chess.engine

GAMBIT_WORDS = ("gambit", "countergambit")
NOT_REALLY_GAMBITS = ("queens gambit", "queens gambit declined", "queens gambit accepted")
AGGRESSIVE_MARGIN = 30   # cp: a forcing move may cost at most this much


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


def aggressive_move(engine, board: chess.Board, move_time: float) -> Optional[str]:
    """Among moves within AGGRESSIVE_MARGIN of the engine's best, the most forcing."""
    try:
        infos = engine.analyse(board, chess.engine.Limit(time=move_time), multipv=4)
    except Exception as e:
        print(f"[aggressive] analysis failed: {e}")
        return None
    if isinstance(infos, dict):
        infos = [infos]
    cands = []
    for inf in infos:
        pv = inf.get("pv") or []
        if not pv:
            continue
        cp = inf["score"].pov(board.turn).score(mate_score=10000)
        cands.append((pv[0], cp))
    if not cands:
        return None
    best_cp = cands[0][1]
    ok = [(m, cp) for m, cp in cands if best_cp - cp <= AGGRESSIVE_MARGIN]
    ok.sort(key=lambda mc: (-_forcing_score(board, mc[0]), -mc[1]))
    return ok[0][0].uci()


def aggressive_maia_move(candidates, stockfish, board: chess.Board) -> Optional[str]:
    """Maia + Aggressive: among Maia's likely human moves, the most forcing one that
    Stockfish says loses at most AGGRESSIVE_MARGIN versus the best of them."""
    if not candidates or stockfish is None:
        return None
    try:
        roots = [chess.Move.from_uci(u) for u in candidates]
        infos = stockfish.analyse(board, chess.engine.Limit(time=0.3), multipv=len(roots), root_moves=roots)
    except Exception as e:
        print(f"[aggressive] maia check failed: {e}")
        return None
    infos = infos if isinstance(infos, list) else [infos]
    cands = [(i["pv"][0], i["score"].pov(board.turn).score(mate_score=10000)) for i in infos if i.get("pv")]
    if not cands:
        return None
    best_cp = max(cp for _, cp in cands)
    ok = [(m, cp) for m, cp in cands if best_cp - cp <= AGGRESSIVE_MARGIN]
    ok.sort(key=lambda mc: (-_forcing_score(board, mc[0]), -mc[1]))
    return ok[0][0].uci()
