"""Opening Practice: drill an opening move by move, without playing a full game.

You play your side; every move is checked against the line:
  * before the opening is reached: its main move order;
  * after that: the most-played master move in each position (your main line).
The opponent replies with common master moves (10%+ of games), favouring your
due weak spots. A wrong move is recorded as a weak spot (so bot games bring
it back too) and you must find the right move before continuing.
Stateless: the page sends the move list each time.
"""
from __future__ import annotations

import random
import threading
from typing import List, Optional, Tuple

import os

import chess
import chess.engine

from chess_trainer.bot import game_line

from chess_trainer.training import training_log

OPP_MIN_SHARE = 0.10        # what counts as a "rare" (offbeat) master reply
OPP_REPLY_MIN_SHARE = 0.05  # master replies the opponent picks from normally
WEAK_STEER_DRILL = float(os.getenv("DRILL_WEAK_SPOT_STEER", "0.30"))  # chance per opponent move of heading for a due weak spot
ENGINE_DEPTH = 14          # out-of-book judging/replies (fixed depth = repeatable answers)
GOOD_ENOUGH_CP = 30        # out of book, any move within 0.3 pawns of the best counts as correct
OFFBEAT_RARE_MIN = 0.005   # rare master moves: 0.5% - 10% of games
OFFBEAT_LOSS = (70, 300)   # engine "offbeat" moves: 0.7 - 3 pawns worse than best
# Sideline mode: chance per opponent move (once per rep, only after the opening is reached)
SIDELINE_CHANCE_DRILL = float(os.getenv("DRILL_SIDELINE_CHANCE", "0.25"))

_engine_obj = None
_engine_lock = threading.Lock()


def _engine():
    global _engine_obj
    if _engine_obj is None:
        from chess_trainer.bot.trainer import STOCKFISH_PATH
        if not STOCKFISH_PATH:
            return None
        _engine_obj = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
        _engine_obj.configure({"Threads": 1, "Hash": 64})
    return _engine_obj


def _analyse(board: chess.Board, multipv: int = 1, depth: int = ENGINE_DEPTH, root_moves=None) -> list:
    """Full-strength analysis; a fresh 'game' each time so answers are repeatable."""
    with _engine_lock:
        eng = _engine()
        if eng is None:
            return []
        infos = eng.analyse(board, chess.engine.Limit(depth=depth), multipv=multipv,
                            root_moves=root_moves, game=object())
    return infos if isinstance(infos, list) else [infos]


def _cp(info, color) -> int:
    return info["score"].pov(color).score(mate_score=10000)


def _board(seq: List[str]) -> chess.Board:
    b = chess.Board()
    for m in seq:
        b.push_uci(m)
    return b


def off_book(seq: List[str]) -> bool:
    """True if a move in ``seq`` left the master book (not just reached its end)."""
    trie, db = _book()
    node = trie
    for u in seq:
        kids = (node or {}).get("children") or {}
        if not kids:
            return False
        if u not in kids:
            return True
        node = kids[u]
    return False


def had_offbeat(seq: List[str], user_side: str) -> bool:
    """Has the opponent already played a rare or non-book move this rep?"""
    trie, db = _book()
    node = trie
    board = chess.Board()
    user = chess.WHITE if user_side == "white" else chess.BLACK
    for u in seq:
        kids = (node or {}).get("children") or {}
        if not kids:
            return False
        total = sum(_games(c) for c in kids.values()) or 1
        if board.turn != user and (u not in kids or _games(kids[u]) / total < OPP_MIN_SHARE):
            return True
        if u not in kids:
            return False
        node = kids[u]
        board.push_uci(u)
    return False


def _engine_mode(seq: List[str]) -> bool:
    return not _kids(seq) and off_book(seq)


def _book():
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    return book_mod._LOCAL_BOOK, book_mod.local_db


def resolve(target: str):
    """(label, path) for an opening name or a move list ('e4 e5 Nf3' / 'e2e4,e7e5')."""
    trie, db = _book()
    if trie is None:
        return None, None
    target = (target or "").strip()
    if not target:
        return None, None
    from chess_trainer.openings.deepen import parse_move_list
    moves = parse_move_list(target)
    if moves:
        return "Custom Line", moves
    path = game_line.resolve_name(trie, db, target)
    if path:
        return target, path
    return None, None


def _kids(seq: List[str]) -> dict:
    trie, db = _book()
    node = db.get_node_by_path(trie, seq) if trie is not None else {}
    return (node or {}).get("children") or {}


def _games(child: dict) -> int:
    return sum((child or {}).get("stats") or [0])


def _share(seq: List[str], uci: str) -> Optional[int]:
    kids = _kids(seq)
    total = sum(_games(c) for c in kids.values())
    if not total or uci not in kids:
        return None
    return round(100 * _games(kids[uci]) / total)


def expected_move(path: List[str], seq: List[str]) -> Optional[str]:
    """Your correct move in the position after ``seq``, or None if the line ends."""
    if len(seq) < len(path) and path[:len(seq)] == seq:
        return path[len(seq)]
    kids = _kids(seq)
    if not kids:
        if off_book(seq):  # an offbeat move took us out of the book: Stockfish decides
            infos = _analyse(_board(seq))
            pv = infos[0].get("pv") if infos else None
            return pv[0].uci() if pv else None
        return None
    return max(kids, key=lambda u: _games(kids[u]))


TOP_N_ACCEPTED = 3
TOP_MIN_SHARE = 0.05


def accepted_moves(path: List[str], seq: List[str], top3: bool) -> List[str]:
    """Moves that count as correct in a book position: your main-line move, plus
    (with top3) the other most-played master moves (5%+ of games), up to 3."""
    exp = expected_move(path, seq)
    if exp is None:
        return []
    if not top3:
        return [exp]
    kids = _kids(seq)
    total = sum(_games(c) for c in kids.values()) or 1
    ranked = [u for u in sorted(kids, key=lambda u: -_games(kids[u])) if _games(kids[u]) / total >= TOP_MIN_SHARE]
    out = [exp] + [u for u in ranked if u != exp]
    return out[:TOP_N_ACCEPTED]


def _rank_word(i: int) -> str:
    return {1: "2nd", 2: "3rd"}.get(i, f"{i + 1}th")


def offbeat_move(seq: List[str]) -> Tuple[Optional[str], str]:
    """A rare master move or a plausible-but-dubious engine move for the opponent."""
    kids = _kids(seq)
    total = sum(_games(c) for c in kids.values())
    rare = [u for u, c in kids.items() if total and OFFBEAT_RARE_MIN <= _games(c) / total < OPP_MIN_SHARE]
    board = _board(seq)
    dubious = []
    infos = _analyse(board, multipv=10, depth=10)
    if infos:
        best = _cp(infos[0], board.turn)
        for inf in infos[1:]:
            pv = inf.get("pv")
            if pv and OFFBEAT_LOSS[0] <= best - _cp(inf, board.turn) <= OFFBEAT_LOSS[1]:
                dubious.append(pv[0].uci())
    club = []
    try:
        from chess_trainer.openings import club_db
        cmoves = club_db.moves(seq) or []
        ctotal = sum(m["games"] for m in cmoves)
        legal = {m.uci() for m in board.legal_moves}
        for m in cmoves:
            u = m["uci"]
            cshare = m["games"] / ctotal if ctotal else 0
            mshare = (_games(kids[u]) / total) if (total and u in kids) else 0
            if u in legal and cshare >= 0.05 and mshare < OPP_MIN_SHARE:
                club.append((u, cshare, mshare))
    except Exception:
        club = []
    pool = []
    if rare:
        pool.append("rare")
    if dubious:
        pool.append("dubious")
    if club:
        pool += ["club", "club"]  # favour real club-level moves when available
    if not pool:
        return None, ""
    kind = random.choice(pool)
    if kind == "club":
        u, cshare, mshare = random.choices(club, weights=[c[1] for c in club])[0]
        mtxt = f"{round(100 * mshare)}%" if mshare >= 0.01 else "Under 1%"
        return u, f"Offbeat - {round(100 * cshare)}% at Club Level, {mtxt} of Masters"
    if kind == "rare":
        u = random.choice(rare)
        return u, f"Offbeat ({max(1, round(100 * _games(kids[u]) / total))}% of Master Games)"
    u = random.choice(dubious)
    note = "Offbeat - Rare in Master Games" if u in kids else "Offbeat - Not a Master Move"
    return u, note


def sideline_move(seq: List[str]) -> Tuple[Optional[str], str]:
    """Sideline mode, same rules as in bot games: a club-level move (5%+ of
    1800-2500 Lichess games but under 10% of master games, within 1.5 pawns of
    best) or a rare master move (1%+, not the top two, within 0.4 pawns).
    Club-level moves are preferred."""
    kids = _kids(seq)
    total = sum(_games(c) for c in kids.values())
    board = _board(seq)
    legal = {m.uci() for m in board.legal_moves}
    if not total or not kids:
        return None, ""
    ranked = sorted(kids, key=lambda u: -_games(kids[u]))
    main = ranked[0]
    rare = [u for u in ranked[2:] if 0.01 <= _games(kids[u]) / total < OPP_MIN_SHARE and u in legal]
    club = {}
    try:
        from chess_trainer.openings import club_db
        cmoves = club_db.moves(seq) or []
        ctotal = sum(m["games"] for m in cmoves)
        for m in cmoves:
            u = m["uci"]
            cshare = m["games"] / ctotal if ctotal else 0
            mshare = (_games(kids[u]) / total) if u in kids else 0
            if u in legal and u != main and cshare >= 0.05 and mshare < OPP_MIN_SHARE:
                club[u] = (cshare, mshare)
    except Exception:
        pass
    candidates = list(dict.fromkeys(list(club) + rare))
    if not candidates:
        return None, ""
    roots = [chess.Move.from_uci(u) for u in candidates + [main]]
    infos = _analyse(board, multipv=len(roots), depth=12, root_moves=roots)
    scores = {}
    for inf in infos:
        pv = inf.get("pv")
        if pv:
            scores[pv[0].uci()] = _cp(inf, board.turn)
    if not scores:
        return None, ""
    best = max(scores.values())
    ok_club = [u for u in club if u in scores and best - scores[u] <= 150 and scores[u] >= -120]
    ok_rare = [u for u in rare if u in scores and best - scores[u] <= 40 and scores[u] >= -50]
    if ok_club:
        u = random.choices(ok_club, weights=[club[x][0] for x in ok_club])[0]
        cshare, mshare = club[u]
        mtxt = f"{round(100 * mshare)}%" if mshare >= 0.01 else "Under 1%"
        return u, f"Sideline - {round(100 * cshare)}% at Club Level, {mtxt} of Masters"
    if ok_rare:
        u = random.choice(ok_rare)
        return u, f"Sideline - {max(1, round(100 * _games(kids[u]) / total))}% of Master Games"
    return None, ""


CLUB_MIN_SHARE = 0.03


WEAK_FOCUS_STEER = 0.9   # "+weak" sources (Opening Practice's weak-spot step): nearly always head for them


def _steer_to_weak_spot(seq: List[str], user_side: str, chance: Optional[float] = None) -> Optional[str]:
    """Now and then (WEAK_STEER_DRILL) head for one of your due weak spots that
    lies down this line - one check per move, so lines still vary."""
    if random.random() >= (WEAK_STEER_DRILL if chance is None else chance):
        return None
    k = len(seq)
    board = _board(seq)
    steer = {}
    for key, spot in training_log.due_spots(user_side).items():
        p_ = key.split()
        if len(p_) > k and p_[:k] == seq:
            try:
                if chess.Move.from_uci(p_[k]) in board.legal_moves:
                    steer[p_[k]] = steer.get(p_[k], 0) + spot.get("misses", 1)
            except ValueError:
                pass
    if not steer:
        return None
    moves = list(steer)
    return random.choices(moves, weights=[steer[m] for m in moves])[0]


def club_reply(seq: List[str]) -> Tuple[Optional[str], str]:
    """A reply weighted by how often 1800-2500 Lichess players choose it."""
    try:
        from chess_trainer.openings import club_db
        cmoves = club_db.moves(seq)
    except Exception:
        cmoves = None
    if not cmoves:
        return None, ""
    board = _board(seq)
    legal = {m.uci() for m in board.legal_moves}
    total = sum(m["games"] for m in cmoves) or 1
    pool = [m for m in cmoves if m["uci"] in legal and m["games"] / total >= CLUB_MIN_SHARE]
    if not pool:
        return None, ""
    m = random.choices(pool, weights=[x["games"] for x in pool])[0]
    return m["uci"], f"{round(100 * m['games'] / total)}% at Club Level"


def opponent_move(path: List[str], seq: List[str], user_side: str, offbeat: float = 0.0,
                  source: str = "master") -> Tuple[Optional[str], str]:
    """(move, note). source='club': once the opening is reached, replies follow
    1800-2500 Lichess games. With ``offbeat`` > 0 (legacy), once per rep the
    opponent may play an unusual move you then have to punish.
    A source ending in "+weak" (e.g. "master+weak") steers for your due weak spots almost every move."""
    weak_focus = source.endswith("+weak")
    source = source.split("+")[0]
    # only once the opponent has played at least one normal move in your line,
    # so an offbeat move is a curveball inside the opening, not a different opening
    # Sideline mode (offbeat > 0): only once the opening's own moves have been
    # played, so the sideline is a curveball inside your opening, not another one.
    reached = len(seq) >= len(path) and seq[:len(path)] == path
    if offbeat > 0 and reached and random.random() < SIDELINE_CHANCE_DRILL \
            and not had_offbeat(seq, user_side) and not off_book(seq):
        u, note = sideline_move(seq)
        if u:
            return u, note
    if len(seq) < len(path) and path[:len(seq)] == seq:
        return path[len(seq)], ""
    steer = _steer_to_weak_spot(seq, user_side, WEAK_FOCUS_STEER if weak_focus else None)
    if steer:
        return steer, ""
    if source == "club":
        u, note = club_reply(seq)
        if u:
            return u, note
    kids = _kids(seq)
    if not kids:
        if off_book(seq):  # out of the book: Stockfish's best reply
            infos = _analyse(_board(seq))
            pv = infos[0].get("pv") if infos else None
            return (pv[0].uci() if pv else None), ""
        return None, ""
    total = sum(_games(c) for c in kids.values()) or 1
    common = [u for u, c in kids.items() if _games(c) / total >= OPP_REPLY_MIN_SHARE] or [max(kids, key=lambda u: _games(kids[u]))]
    return random.choices(common, weights=[(_games(kids[u]) / total) ** 0.5 for u in common])[0], ""


def _label(board: chess.Board, uci: str) -> str:
    mv = chess.Move.from_uci(uci)
    n = board.fullmove_number
    return (f"{n}." if board.turn == chess.WHITE else f"{n}...") + board.san(mv)


def arrows_for(path: List[str], seq: List[str]) -> List[dict]:
    """Up to 3 arrows for the position: your main-line move plus the most-played
    alternatives, with each move's share of master games (for arrow width)."""
    if _engine_mode(seq):
        board = _board(seq)
        out = []
        for i, inf in enumerate(_analyse(board, multipv=3)):
            pv = inf.get("pv")
            if not pv:
                continue
            u = pv[0].uci()
            out.append({"from": u[:2], "to": u[2:4], "share": None, "main": i == 0, "san": _label(board, u),
                        "eval": f"{_cp(inf, board.turn) / 100:+.1f}", "weight": [1.0, 0.65, 0.4][i]})
        return out
    kids = _kids(seq)
    total = sum(_games(c) for c in kids.values())
    exp = expected_move(path, seq)
    ranked = sorted(kids, key=lambda u: -_games(kids[u]))
    picks = ([exp] if exp else []) + [u for u in ranked if u != exp]
    board = chess.Board()
    for m in seq:
        board.push_uci(m)
    out = []
    for u in picks[:3]:
        share = round(100 * _games(kids[u]) / total) if total and u in kids else None
        try:
            san = _label(board, u)
        except Exception:
            san = u
        out.append({"from": u[:2], "to": u[2:4], "share": share, "main": u == exp, "san": san})
    top = max([a["share"] or 0 for a in out] + [1])
    for a in out:
        a["weight"] = (a["share"] or 0) / top
    return out


def _sounds(board_before: chess.Board, moves: List[chess.Move]) -> List[dict]:
    """capture/check flags for moves made in this request (for move sounds)."""
    b = board_before.copy()
    out = []
    for mv in moves:
        cap = b.is_capture(mv)
        b.push(mv)
        out.append({"capture": cap, "check": b.is_check()})
    return out


def _state(board: chess.Board, label: str, path: List[str], side: str, plies: int,
           message: str, kind: str, extra: Optional[dict] = None) -> dict:
    moves = [m.uci() for m in board.move_stack]
    replay = chess.Board()
    sans = []
    for m in board.move_stack:
        sans.append(replay.san(m))
        replay.push(m)
    last = board.move_stack[-1] if board.move_stack else None
    out = {
        "label": label, "line": game_line.line_san(path, len(path) if label == "Custom Line" else game_line.ANNOUNCE_PLIES),
        "fen": board.fen(), "moves": moves, "sans": sans,
        "last": [chess.square_name(last.from_square), chess.square_name(last.to_square)] if last else None,
        "message": message, "kind": kind, "done": kind == "done", "plies": plies,
    }
    legal = {}
    for lm in board.legal_moves:
        legal.setdefault(chess.square_name(lm.from_square), []).append(chess.square_name(lm.to_square))
    out["legal"] = legal
    my_turn = board.turn == (chess.WHITE if side == "white" else chess.BLACK)
    out["arrows"] = arrows_for(path, moves) if (my_turn and kind != "done") else []
    if kind == "done" and board.move_stack:
        # evaluation of where the line leaves you, from your side
        try:
            from chess_trainer.bot.coach import eval_words
            infos = _analyse(board)
            if infos:
                me = chess.WHITE if side == "white" else chess.BLACK
                words = eval_words(infos[0]["score"].pov(me))
                out["final_eval"] = words
                out["message"] = f"{out['message']} Final Position: {words}."
        except Exception as e:
            print(f"[drill] final eval failed: {e}")
    out.update(extra or {})
    return out


def _finished(path, seq, plies) -> bool:
    return len(seq) >= plies or expected_move(path, seq) is None


def _advance_opponent(board, path, side, plies, offbeat: float = 0.0, source: str = "master"):
    """Play the opponent's reply if it's their turn. Returns its label (with an
    'offbeat' note when it was one) or None."""
    my_color = chess.WHITE if side == "white" else chess.BLACK
    seq = [m.uci() for m in board.move_stack]
    if board.turn == my_color or len(seq) >= plies:
        return None
    mv, note = opponent_move(path, seq, side, offbeat, source)
    if not mv:
        return None
    lab = _label(board, mv)
    board.push_uci(mv)
    if note.startswith(("Offbeat", "Sideline")):
        return f"{lab} - {note}. Find the Best Reply"
    return f"{lab} ({note})" if note else lab


def start(target: str, side: str, plies: int, memorize: bool = False, offbeat: float = 0.0,
          source: str = "master", at_end: bool = False) -> dict:
    label, path = resolve(target)
    if not path:
        return {"error": "Opening Not Found in the Book. Pick One From the List or Type the Moves (e.g. e4 e5 Nf3)."}
    try:  # drilling an opening deepens its book (once), like playing it does
        from chess_trainer.openings import book_deepening
        book_deepening.start([target if label != "Custom Line" else ",".join(path)])
    except Exception:
        pass
    board = chess.Board()
    if at_end:
        # "Drill This" from the prep list: jump straight to that position
        for u in path:
            board.push_uci(u)
        plies = max(plies, len(path) + 8)
        opp = _advance_opponent(board, path, side, plies, offbeat, source)  # if it's still their move
        lab = _label(_board(path[:-1]), path[-1]) if path else ""
        seq = [m.uci() for m in board.move_stack]
        if _finished(path, seq, plies):
            return _state(board, label, path, side, plies, "No Book Moves From Here.", "done")
        return _state(board, label, path, side, plies,
                      f"Position After {lab}. Your Move - Find the Best Reply.", "start", {"plies": plies})
    opp = _advance_opponent(board, path, side, plies, offbeat, source)
    seq = [m.uci() for m in board.move_stack]
    if _finished(path, seq, plies):
        return _state(board, label, path, side, plies, "This Line Has No Moves for Your Side in the Book.", "done")
    msg = f"Your Move. {'Opponent Played ' + opp + '. ' if opp else ''}Play Your Main Line."
    if source.startswith("club"):
        try:
            from chess_trainer.openings import club_db
            ok = club_db.moves(path[:2] if len(path) >= 2 else path) is not None
        except Exception:
            ok = False
        if not ok:
            msg += " (Club Data Unavailable Right Now - Using Master Moves.)"
    return _state(board, label, path, side, plies, msg, "start",
                  {"sounds": _sounds(chess.Board(), list(board.move_stack))})


def move(target: str, side: str, plies: int, moves: List[str], uci: str, retry: bool = False,
         memorize: bool = False, offbeat: float = 0.0, top3: bool = True, source: str = "master") -> dict:
    label, path = resolve(target)
    if not path:
        return {"error": "Opening Not Found."}
    board = chess.Board()
    try:
        for m in moves:
            board.push_uci(m)
        mv = chess.Move.from_uci(uci)
    except ValueError:
        return {"error": "Bad Move Data."}
    try:  # accepts both e1g1 and king-onto-rook (e1h1) for castling
        mv = board.parse_uci(uci)
        uci = mv.uci()
    except ValueError:
        pass
    if mv not in board.legal_moves:
        # auto-queen promotions
        q = chess.Move(mv.from_square, mv.to_square, promotion=chess.QUEEN)
        if q in board.legal_moves:
            mv, uci = q, q.uci()
        else:
            return _state(board, label, path, side, plies, "Illegal Move - Try Again.", "illegal")
    seq = [m.uci() for m in board.move_stack]
    engine_mode = _engine_mode(seq)
    good_note = ""
    if engine_mode:
        # Out of the book after an offbeat move: Stockfish judges, with tolerance.
        me = board.turn
        infos = _analyse(board)
        if not infos or not infos[0].get("pv"):
            return _state(board, label, path, side, plies, "The Line Has Ended.", "done")
        exp = infos[0]["pv"][0].uci()
        best_cp = _cp(infos[0], me)
        if uci != exp:
            got = _analyse(board, root_moves=[mv])
            got_cp = _cp(got[0], me) if got else -10000
            if best_cp - got_cp <= GOOD_ENOUGH_CP:
                good_note = f" - Good, Within 0.3 of Best ({got_cp / 100:+.1f})"
                exp = uci
            else:
                played_label = _label(board, uci)
                exp_label = _label(board, exp)
                if not memorize:
                    training_log.record_miss(seq, side, [exp], uci, played_label, "drill", label, [exp_label])
                msg = (f"✗ {played_label} Lets Them Off ({got_cp / 100:+.1f}). "
                       f"Best: {exp_label} ({best_cp / 100:+.1f}). Try Again.")
                return _state(board, label, path, side, plies, msg, "wrong",
                              {"expected": exp_label, "expected_uci": exp})
        else:
            good_note = f" - Best Reply ({best_cp / 100:+.1f})"
    else:
        exp = expected_move(path, seq)
        accepted = accepted_moves(path, seq, top3)
        if exp is not None and uci != exp and uci in accepted:
            # one of the top-3 master moves: counts as correct, but name the main line
            rank = accepted.index(uci)
            good_note = (f" - {_rank_word(rank)} Most Popular ({_share(seq, uci)}%). "
                         f"Main Line Is {_label(board, exp)} ({_share(seq, exp)}%)")
            exp = uci
    if exp is None:
        return _state(board, label, path, side, plies, "The Line Has Ended.", "done")
    played_label = _label(board, uci)
    exp_label = _label(board, exp)
    exp_share = None if (engine_mode or good_note) else _share(seq, exp)
    if uci != exp:
        played_share = _share(seq, uci)
        if not memorize:  # memorization mode shows the answer, so it isn't scored
            acc = accepted_moves(path, seq, top3) or [exp]
            training_log.record_miss(seq, side, acc, uci, played_label, "drill", label,
                                     [_label(board, a) for a in acc])
        note = (f" ({played_share}% of Master Games, but Not Your Main Line)" if played_share
                else " (Not in the Master Book)")
        others = [a for a in accepted_moves(path, seq, top3) if a != exp]
        also = (" Also Fine: " + ", ".join(f"{_label(board, a)} ({_share(seq, a)}%)" for a in others) + ".") if others else ""
        msg = (f"✗ {played_label} Isn't in Your Top Moves{note}. "
               f"Main Line: {exp_label}{f' ({exp_share}%)' if exp_share else ''}.{also} Try Again.")
        return _state(board, label, path, side, plies, msg, "wrong",
                      {"expected": exp_label, "expected_uci": exp})
    # a correction right after a miss doesn't count towards clearing a weak spot
    visit = None if (retry or memorize) else training_log.record_visit(seq, uci)
    before = board.copy()
    board.push(mv)
    opp = None
    if len(board.move_stack) < plies:
        opp = _advance_opponent(board, path, side, plies, offbeat, source)
    seq = [m.uci() for m in board.move_stack]
    weak = (" Weak Spot Cleared!" if visit == "mastered" else
            " Weak Spot Right." if visit == "correct" else "")
    if opp is None or _finished(path, seq, plies):
        if len(seq) >= plies or (opp is not None and len(seq) + 1 >= plies):
            end = "Line Complete - Press Restart for Another Rep."
        else:
            end = (f"The Book Ends Here (Move {board.fullmove_number}). It Is Being Deepened - "
                   "Later Reps Will Go Further. Press Restart for Another Rep.")
        return _state(board, label, path, side, plies, f"✓ {played_label}{good_note}.{weak} {end}", "done",
                      {"sounds": _sounds(before, list(board.move_stack)[len(before.move_stack):])})
    return _state(board, label, path, side, plies,
                  f"✓ {played_label}{f' ({exp_share}%)' if exp_share else ''}{good_note}.{weak} Opponent Played {opp}. Your Move.",
                  "correct", {"sounds": _sounds(before, list(board.move_stack)[len(before.move_stack):])})


def hint(target: str, side: str, moves: List[str], reveal: bool) -> dict:
    label, path = resolve(target)
    if not path:
        return {"error": "Opening Not Found."}
    board = chess.Board()
    for m in moves:
        board.push_uci(m)
    exp = expected_move(path, [m.uci() for m in board.move_stack])
    if not exp:
        return {"message": "The Line Has Ended."}
    mv = chess.Move.from_uci(exp)
    piece = board.piece_at(mv.from_square)
    name = chess.piece_name(piece.piece_type).title() if piece else "Piece"
    if reveal:
        return {"message": f"Main Line: {_label(board, exp)}", "from": chess.square_name(mv.from_square),
                "to": chess.square_name(mv.to_square)}
    return {"message": f"Hint: Move the {name} on {chess.square_name(mv.from_square)}.",
            "from": chess.square_name(mv.from_square)}


def weak_openings(limit: int = 15) -> List[dict]:
    """Openings you're weak at: due weak spots (from drills, bot games and
    imported games) and openings where you score below expectation in your
    imported Lichess games (5+ games). Most urgent first."""
    trie, db = _book()
    rows: dict = {}
    for spot in training_log.load()["weak_spots"].values():
        if spot.get("streak", 0) >= training_log.MASTERED_STREAK:
            continue
        name = spot.get("opening")
        if not name or name == "Custom Line":
            continue
        r = rows.setdefault(name, {"name": name, "spots": 0, "diff": 0.0, "note": ""})
        r["spots"] += 1
    try:
        from chess_trainer.review import lichess_import
        for row in lichess_import.build_report(min_games=5)["rows"]:
            if row["games"] >= 5 and row.get("score_diff") is not None and row["score_diff"] < 0:
                r = rows.setdefault(row["family"], {"name": row["family"], "spots": 0, "diff": 0.0, "note": ""})
                r["diff"] = min(r["diff"], row["score_diff"])
                r["score"] = f"{row['score_pct']}% vs {row['expected_pct']}% Expected as {row['color'].title()}"
    except Exception:
        pass
    out = []
    for r in rows.values():
        if trie is not None and not game_line.resolve_name(trie, db, r["name"]):
            continue  # not drillable from the book
        bits = []
        if r["spots"]:
            bits.append(f"{r['spots']} Weak Spot{'s' if r['spots'] != 1 else ''}")
        if r.get("score"):
            bits.append(r["score"])
        r["note"] = " · ".join(bits)
        out.append(r)
    out.sort(key=lambda r: (-r["spots"], r["diff"]))
    return out[:limit]


def opening_names(limit: int = 400) -> List[dict]:
    """Weak openings pinned first, then the rest by popularity."""
    trie, db = _book()
    if trie is None:
        return []
    weak = weak_openings()
    seen = {w["name"] for w in weak}
    pool = game_line._random_pool(trie, db)
    rest = [{"name": name, "note": "", "weak": False}
            for name, _, _ in sorted(pool, key=lambda p: -p[2]) if name not in seen]
    return [{"name": w["name"], "note": w["note"], "weak": True} for w in weak] + rest[:limit]


def prep_priorities(target: str, side: str, max_rows: int = 8) -> dict:
    """From your imported Lichess games in this opening (as this side): the
    opponent replies you face, how often, and how you score against each,
    ranked by points lost against what your ratings predict."""
    label, path = resolve(target)
    if not path:
        return {"rows": [], "message": "Pick an Opening First."}
    try:
        from chess_trainer.review import lichess_import
        games = list(lichess_import.load_store()["games"].values())
    except Exception:
        games = []
    if not games:
        return {"rows": [], "message": "Import Your Lichess Games on the Report Card to See Your Prep Priorities."}
    with_moves = sum(1 for g in games if g.get("moves"))
    if not with_moves:
        return {"rows": [], "need_moves": True,
                "message": "Your Imported Games Don't Have Move Data Yet - Click the Button Below Once (a Few Minutes, No Re-Analysis)."}

    # Match by POSITION, not exact move order, so transpositions count: a game
    # counts if it reaches the opening's position or any book position in its
    # line up to 6 half-moves deeper (1.Nf3 c5 2.e4 joins 1.e4 c5 2.Nf3).
    user = chess.WHITE if side == "white" else chess.BLACK
    positions = {}
    trie, db = _book()
    start_node = db.get_node_by_path(trie, path) if trie is not None else {}

    def collect(node, p, board, depth):
        positions.setdefault(board.epd(), list(p))
        if depth >= 6:
            return
        for u, child in (node.get("children") or {}).items():
            try:
                board.push_uci(u)
            except ValueError:
                continue
            collect(child, p + [u], board, depth + 1)
            board.pop()

    collect(start_node or {}, list(path), _board(path), 0)
    mine = []
    for g in games:
        mv = g.get("moves")
        if g.get("color") != side or not mv:
            continue
        b = chess.Board()
        hit = None
        for i in range(min(len(mv), len(path) + 10) + 1):
            base = positions.get(b.epd())
            if base is not None:
                hit = (i, base)
                break
            if i >= len(mv):
                break
            try:
                b.push_uci(mv[i])
            except ValueError:
                break
        if hit is not None:
            mine.append((g, hit[0], hit[1]))
    if not mine:
        return {"rows": [], "games": 0,
                "message": f"No Imported Games Reached This Position as {side.title()} Yet."}
    agg: dict = {}
    for g, start, base in mine:
        mv = g["moves"]
        exp = g.get("expected") if g.get("expected") is not None else 0.5
        board = _board(base)  # same position as the game at `start`
        for i in range(start, min(len(mv), start + 12)):
            if board.turn != user:
                # key on the game's continuation from the target position, so
                # transposed games group with the main move order
                key = (tuple(base + mv[start:i]), mv[i])
                a = agg.setdefault(key, {"count": 0, "score": 0.0, "exp": 0.0})
                a["count"] += 1
                a["score"] += g["score"]
                a["exp"] += exp
            try:
                board.push_uci(mv[i])
            except ValueError:
                break
    rows = []
    for (pos, reply), a in agg.items():
        if a["count"] < 2:
            continue
        b = _board(list(pos))
        try:
            reply_label = _label(b, reply)
        except Exception:
            continue
        line = game_line.line_san(list(pos) + [reply], len(pos) + 1)
        rows.append({"reply": reply_label, "line": line, "count": a["count"],
                     "score_pct": round(100 * a["score"] / a["count"]),
                     "expected_pct": round(100 * a["exp"] / a["count"]),
                     "lost": round(a["exp"] - a["score"], 1),
                     "drill": " ".join(list(pos) + [reply])})
    rows.sort(key=lambda r: (-r["lost"], -r["count"]))
    total_score = sum(g["score"] for g, _, _ in mine)
    total_exp = sum((g.get("expected") if g.get("expected") is not None else 0.5) for g, _, _ in mine)
    return {"rows": rows[:max_rows], "games": len(mine),
            "score_pct": round(100 * total_score / len(mine)), "expected_pct": round(100 * total_exp / len(mine)),
            "message": "" if rows else "Not Enough Repeated Replies Yet (Each Needs 2+ Games)."}
