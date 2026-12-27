"""Game Review: find the inflection points of one of your games.

Stockfish decides everything here; the text is rule-based (an LLM coach can
later rewrite it from the same facts). Steps:

1. Get the full game (moves + clocks) from Lichess, falling back to the moves
   stored locally.
2. Sweep every position with Stockfish (REVIEW_SWEEP_TIME seconds each, two
   best moves on your turns) and turn the evals into your winning chances.
3. Flag the moments that decided the game:
     blunder / mistake        your move dropped your winning chances 30 / 20+ points
     missed_win               you were winning (75%+) and let it slip
     missed_punish            the opponent erred and your reply gave it back
     only_move                only one QUIET move held (2nd best much worse) - found or not;
                              captures, checks, check escapes and mid-exchange moves don't count
     opponent_error           the opponent dropped 25+ points
     turning_point            the single biggest swing of the game (an extra tag)
4. Analyse each moment deeper (top 3 moves, the line after your move) and
   write the explanation from checkable facts.

Results are saved in game_reviews.json, so a game is only analysed once.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Dict, List, Optional

import chess
import chess.engine
import requests

from chess_trainer.review import analysis_stats
from chess_trainer.review import analysis_stats as stats
from chess_trainer.review import position_insight as insight
from chess_trainer.bot import coach as coach_mod

from chess_trainer.config import data_path, stockfish_path, BOT_NAME
REVIEW_FILE = data_path("game_reviews.json", "REVIEW_FILE")
SWEEP_TIME = float(os.getenv("REVIEW_SWEEP_TIME", "0.08"))
DEEP_TIME = float(os.getenv("REVIEW_DEEP_TIME", "0.8"))
MAX_MOMENTS = 10
REVIEW_VERSION = 2  # 2: per-move labels; older reviews re-analyse when opened

_LOCK = threading.Lock()
JOBS: Dict[str, dict] = {}  # game id -> {"status", "progress", "error"}


# ---- storage -----------------------------------------------------------------
def _load() -> dict:
    try:
        with open(REVIEW_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    tmp = REVIEW_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, REVIEW_FILE)


def get_saved(game_id: str) -> Optional[dict]:
    r = _load().get(game_id)
    if not (r and r.get("version") == REVIEW_VERSION):
        return None
    if r.get("source") == "bot":  # older reviews stored the old bot name; engine from the game record
        r = dict(r, opponent=BOT_NAME, engine=r.get("engine") or _bot_engine(game_id) or "Stockfish")
    if any("insight" not in m for m in r.get("moments", [])):
        me = chess.WHITE if r.get("color") == "white" else chess.BLACK
        ms = []
        for m in r["moments"]:
            m = dict(m)
            if "insight" not in m:
                _add_insight(m, chess.Board(r["fens"][m["ply"]]), me)
                try:
                    m["title"], m["text"], m["think"] = _write(m)
                except (KeyError, IndexError, TypeError):  # older saved format: just add the new lines
                    m["text"] = list(m.get("text") or []) + _insight_lines(m)
            ms.append(m)
        r = dict(r, moments=ms)
    r = _drop_obvious_only_moves(r)
    if "labels" not in r:
        r = dict(r, labels=labels_from_saved(r), labels_full=False)
    return r


# ---- per-move labels (like Chess.com's review) -----------------------------------------------
# One quality label per move, from the mover's point of view (never two of them at once):
#   book, brilliant (!!), great (!), best (star), inaccuracy (?!), mistake (?), miss (x), blunder (??)
# Moves that lose under 10% winning chances and aren't the engine's top move get no quality label.
# Two extra markers can stack on top: "t" = played in time trouble, "s" = part of a slow slide.
PIECE_VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}


def _book_plies(moves: List[chess.Move]) -> int:
    """How many opening moves are in your opening book (Lichess master names)."""
    try:
        from chess_trainer.openings import lichess_openings_explorer as book_mod
        node = book_mod._LOCAL_BOOK
    except Exception:
        node = None
    k = 0
    for mv in moves:
        node = ((node or {}).get("children") or {}).get(mv.uci())
        if not node:
            break
        k += 1
    return k


def _is_sacrifice(board: chess.Board, mv: chess.Move) -> bool:
    """The moved piece (knight or bigger) is left where it can be taken for less than it is worth."""
    piece = board.piece_at(mv.from_square)
    if not piece or piece.piece_type in (chess.PAWN, chess.KING):
        return False
    val = PIECE_VALUE[piece.piece_type]
    cap = board.piece_at(mv.to_square)
    got = PIECE_VALUE[cap.piece_type] if cap else (1 if board.is_en_passant(mv) else 0)
    if mv.promotion:
        return False
    after = board.copy(stack=False)
    after.push(mv)
    attackers = after.attackers(not piece.color, mv.to_square)
    if not attackers or val - got < 2:
        return False
    cheapest = min(PIECE_VALUE[after.piece_at(sq).piece_type] or 99 for sq in attackers)
    defended = bool(after.attackers(piece.color, mv.to_square))
    return cheapest < val or not defended


def move_labels(boards, moves, wps, best_uci, second_wp, me, clocks, clock_init, moments) -> List[dict]:
    """[{c: label or None, t: time trouble, s: slow slide, bs/bu/bf: best move SAN/UCI/FEN when it was missed}]."""
    n = len(moves)
    book = _book_plies(moves)
    slide = set()
    for m in moments or []:
        if m.get("kind") == "drift":
            for i in range(m["ply"], (m.get("ply_end") if m.get("ply_end") is not None else m["ply"]) + 1):
                if i < n and boards[i].turn == me:
                    slide.add(i)
    out = []
    for i in range(n):
        b, mv = boards[i], moves[i]
        mine = b.turn == me
        pov = (lambda v: v) if mine else (lambda v: 100 - v)
        before, after = pov(wps[i]), pov(wps[i + 1])
        drop = before - after
        best = best_uci[i] if best_uci else None
        played_best = best is not None and best == mv.uci()
        sec = second_wp[i] if second_wp else None
        sec = pov(sec) if sec is not None else None
        c = None
        if i < book:
            c = "book"
        elif played_best:
            c = "best"
            if _is_sacrifice(b, mv) and after >= 50 and before <= 92:
                c = "brilliant"
            elif (sec is not None and before - sec >= 20 and before >= 35
                  and _is_quiet_only_move(b, best, moves, i)):
                c = "great"
        elif drop >= 30:
            c = "blunder"
        elif drop >= 20:
            c = "mistake"
        elif drop >= 10:
            c = "inaccuracy"
        # a missed chance: you were winning (or they had just erred) and let it go - shown as Miss, not as
        # a Mistake / Inaccuracy (a Blunder stays a Blunder)
        if c in ("mistake", "inaccuracy") and drop >= 15:
            had_win = before >= 75 and after <= 60
            punish = i >= 1 and (pov(wps[i]) - pov(wps[i - 1])) >= 20
            if had_win or punish:
                c = "miss"
        lab = {"c": c}
        if clocks and clock_init and i < len(clocks):
            prev = clocks[i - 2] / 100 if i >= 2 else float(clock_init)
            if prev < max(15.0, 0.1 * clock_init):
                lab["t"] = 1
        if i in slide:
            lab["s"] = 1
        if c in ("inaccuracy", "mistake", "miss", "blunder") and best:
            try:
                bm = chess.Move.from_uci(best)
                lab["bs"] = coach_mod.move_label(b, bm)
                lab["bu"] = best
                nb = b.copy(stack=False)
                nb.push(bm)
                lab["bf"] = nb.fen()
            except ValueError:
                pass
        out.append(lab)
    return out


def labels_from_saved(r: dict) -> List[dict]:
    """Labels for a review saved before labels existed: no engine best moves were stored, so
    Best / Great / Brilliant can't be given (a Re-Analyse adds them)."""
    try:
        moves = [chess.Move.from_uci(u) for u in r.get("ucis", [])]
        boards = [chess.Board(f) for f in r["fens"]]
        me = chess.WHITE if r.get("color") == "white" else chess.BLACK
        clocks = [c * 100 for c in r.get("clock_left") or []]
        return move_labels(boards, moves, r["wp"], None, None, me, clocks, r.get("clock_initial"), r.get("moments"))
    except Exception as e:
        print(f"[review] labels skipped: {e}")
        return []


def _drop_obvious_only_moves(r: dict) -> dict:
    """Reviews saved before the quiet-only-move rule: hide 'Only Move - Found'
    moments that were captures, checks or mid-exchange, without re-analysing."""
    keep = []
    moves = [chess.Move.from_uci(u) for u in r.get("ucis", [])]
    for m in r.get("moments", []):
        if m.get("kind") == "only_move":
            board = chess.Board()
            for mv in moves[:m["ply"]]:
                board.push(mv)
            best = (m.get("top") or [{}])[0].get("uci") or m.get("played_uci")
            if not _is_quiet_only_move(board, best, moves, m["ply"]):
                continue
        keep.append(m)
    if len(keep) != len(r.get("moments", [])):
        me = chess.WHITE if r.get("color") == "white" else chess.BLACK
        r = dict(r, moments=keep, summary=_summary(keep, me))
    return r


def reviewed_ids() -> set:
    return set(_load())


# ---- the game list -----------------------------------------------------------
def list_games(q: str = "", source: str = "", limit: int = 300) -> List[dict]:
    """Bot games and imported Lichess / Chess.com games, newest first. source: bot, lichess, chesscom."""
    from chess_trainer.review import lichess_import
    from chess_trainer.training import training_log
    out = []
    for g in training_log.load().get("games", []):
        out.append({"id": g.get("id"), "date": g.get("date", ""), "source": "bot",
                    "opponent": f"{BOT_NAME} ({_engine_label(g)})", "color": g.get("your_color"),
                    "opening": g.get("opening") or "", "score": g.get("your_score"),
                    "my_rating": None, "opp_rating": g.get("bot_played_at")})
    for g in lichess_import.load_store().get("games", {}).values():
        out.append({"id": g.get("id"), "date": g.get("date", ""), "source": lichess_import.site_of(g),
                    "opponent": g.get("opponent") or "", "color": g.get("color"),
                    "opening": g.get("opening") or "", "score": g.get("score"),
                    "my_rating": g.get("my_rating"), "opp_rating": g.get("opp_rating")})
    q = (q or "").casefold().strip()
    if q:
        out = [g for g in out if q in (g["opening"] + " " + g["opponent"]).casefold()]
    if source in ("bot", "lichess", "chesscom"):
        out = [g for g in out if g["source"] == source]
    done = reviewed_ids()
    for g in out:
        g["reviewed"] = g["id"] in done
    out.sort(key=lambda g: str(g["date"]), reverse=True)
    return out[:limit]


def _engine_label(g: dict) -> str:
    """The engine Castle used in a bot game ("Stockfish" for games before Maia existed)."""
    return "Maia" if g.get("engine") == "maia" else "Stockfish"


def _bot_engine(game_id: str) -> Optional[str]:
    from chess_trainer.training import training_log
    for g in training_log.load().get("games", []):
        if g.get("id") == game_id:
            return _engine_label(g)
    return None


def _local_record(game_id: str) -> Optional[dict]:
    from chess_trainer.review import lichess_import
    from chess_trainer.training import training_log
    g = lichess_import.load_store().get("games", {}).get(game_id)
    if g:
        site = lichess_import.site_of(g)
        return {"color": g.get("color"), "moves": g.get("all_moves") or g.get("moves") or [],
                "opening": g.get("opening"), "url": g.get("url"), "full": bool(g.get("all_moves")),
                "clocks": g.get("clocks") or [], "clock_initial": g.get("clock_initial"),
                "clock_increment": g.get("clock_increment"),
                "opponent": g.get("opponent"), "date": g.get("date"), "source": site,
                "my_rating": g.get("my_rating"), "opp_rating": g.get("opp_rating"), "score": g.get("score")}
    for g in training_log.load().get("games", []):
        if g.get("id") == game_id:
            return {"color": g.get("your_color"), "moves": [], "opening": g.get("opening"),
                    "opponent": BOT_NAME, "engine": _engine_label(g), "date": g.get("date"), "source": "bot",
                    "my_rating": None, "opp_rating": g.get("bot_played_at"), "score": g.get("your_score")}
    return None


# ---- fetching the full game ---------------------------------------------------
def fetch_game(game_id: str) -> Optional[dict]:
    """Full game from Lichess: moves (SAN), clocks (centiseconds after each ply),
    players, clock settings. None when Lichess can't be reached."""
    token = os.getenv("LICHESS_BOT_TOKEN") or os.getenv("EXPLORER_TOKEN")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = requests.get(f"https://lichess.org/game/export/{game_id}",
                         params={"moves": "true", "clocks": "true", "evals": "false", "opening": "true"},
                         headers=headers, timeout=20)
        if r.status_code != 200:
            print(f"[review] Lichess returned {r.status_code} for {game_id}")
            return None
        return r.json()
    except (requests.RequestException, ValueError) as e:
        print(f"[review] could not fetch {game_id}: {e}")
        return None


def _parse_san_moves(text: str) -> List[chess.Move]:
    board = chess.Board()
    out = []
    for san in (text or "").split():
        try:
            mv = board.parse_san(san)
        except ValueError:
            break
        out.append(mv)
        board.push(mv)
    return out


# ---- engine helpers -----------------------------------------------------------
def _engine() -> chess.engine.SimpleEngine:
    path = stockfish_path() or "stockfish"
    eng = chess.engine.SimpleEngine.popen_uci(path)
    try:
        eng.configure({"Threads": max(1, min(4, (os.cpu_count() or 2) - 1)), "Hash": 64})
    except chess.engine.EngineError:
        pass
    return eng


def _cp(score: chess.engine.PovScore, color: bool) -> int:
    return stats.clamp_cp(score.pov(color).score(mate_score=10000))


def _wp(cp: float) -> float:
    return round(stats.win_percent(cp), 1)


def _terminal_wp(board: chess.Board, me: bool) -> Optional[float]:
    if board.is_checkmate():
        return 0.0 if board.turn == me else 100.0
    if board.is_game_over(claim_draw=False):
        return 50.0
    return None


def _san_line(board: chess.Board, pv, plies: int = 8) -> List[dict]:
    """[{san, fen, uci}] for a line, numbered like 23.Nf5 / 23...Qxf5."""
    b = board.copy()
    out = []
    for mv in pv[:plies]:
        if mv not in b.legal_moves:
            break
        num = b.fullmove_number
        san = b.san(mv)
        label = f"{num}.{san}" if b.turn == chess.WHITE else (f"{num}...{san}" if not out else san)
        b.push(mv)
        out.append({"san": label, "fen": b.fen(), "uci": mv.uci()})
    return out


def _fmt_eval(cp: int) -> str:
    if abs(cp) >= 9000:
        return "Mate" if cp > 0 else "Getting Mated"
    return f"{cp / 100:+.1f}"


def _words(wp: float) -> str:
    if wp >= 90:
        return "Winning"
    if wp >= 70:
        return "Clearly Better"
    if wp >= 57:
        return "Slightly Better"
    if wp > 43:
        return "Equal"
    if wp > 30:
        return "Slightly Worse"
    if wp > 10:
        return "Clearly Worse"
    return "Losing"


# ---- the review ---------------------------------------------------------------
def _progress(game_id: str, pct: int, text: str) -> None:
    JOBS[game_id] = {"status": "running", "progress": pct, "text": text}


def review_game(game_id: str) -> dict:
    username = (os.getenv("LICHESS_USERNAME") or "").casefold()
    local = _local_record(game_id) or {}
    clocks: List[int] = []
    clock_init = clock_inc = None
    color = local.get("color")
    if local.get("source") == "chesscom":  # the whole game was stored at import (Chess.com can't be re-fetched by id)
        raw = None
        _progress(game_id, 2, "Loading the Chess.com Game")
    else:
        _progress(game_id, 2, "Fetching the Game From Lichess")
        raw = fetch_game(game_id)
    if local.get("full"):
        moves = [chess.Move.from_uci(u) for u in local["moves"]]
        clocks = local.get("clocks") or []
        clock_init, clock_inc = local.get("clock_initial"), local.get("clock_increment")
        partial = False
    elif raw:
        moves = _parse_san_moves(raw.get("moves", ""))
        clocks = raw.get("clocks") or []
        clk = raw.get("clock") or {}
        clock_init, clock_inc = clk.get("initial"), clk.get("increment")
        players = raw.get("players") or {}
        for side in ("white", "black"):
            name = ((players.get(side) or {}).get("user") or {}).get("name", "")
            if username and name.casefold() == username:
                color = side
        partial = False
    else:
        moves = [chess.Move.from_uci(u) for u in (local.get("moves") or [])]
        partial = True
    if not moves:
        raise RuntimeError("Could Not Get This Game's Moves From Lichess (Check Your Internet), "
                           "and No Moves Are Stored Locally.")
    if color not in ("white", "black"):
        raise RuntimeError("Could Not Tell Which Side You Played.")
    me = chess.WHITE if color == "white" else chess.BLACK

    # positions
    boards = [chess.Board()]
    sans = []
    for mv in moves:
        b = boards[-1].copy()
        sans.append(b.san(mv))
        b.push(mv)
        boards.append(b)
    n = len(moves)

    # 1) sweep
    eng = _engine()
    try:
        cps: List[int] = []          # your view, per position
        best_uci: List[Optional[str]] = []
        second_wp: List[Optional[float]] = []
        for i, b in enumerate(boards):
            if i % 4 == 0:
                _progress(game_id, 5 + int(70 * i / (n + 1)), f"Analysing Move {i // 2 + 1} of {n // 2 + 1}")
            term = _terminal_wp(b, me)
            if term is not None:
                cps.append(10000 if term == 100 else -10000 if term == 0 else 0)
                best_uci.append(None)
                second_wp.append(None)
                continue
            mpv = 2
            infos = eng.analyse(b, chess.engine.Limit(time=SWEEP_TIME), multipv=mpv, game=object())
            if isinstance(infos, dict):
                infos = [infos]
            cps.append(_cp(infos[0]["score"], me))
            pv = infos[0].get("pv") or []
            best_uci.append(pv[0].uci() if pv else None)
            second_wp.append(_wp(_cp(infos[1]["score"], me)) if len(infos) > 1 else None)
        wps = [_wp(c) for c in cps]

        # 2) moments
        cand: List[dict] = []
        for i in range(n):
            mover_is_me = boards[i].turn == me
            before, after = wps[i], wps[i + 1]
            if mover_is_me:
                drop = before - after
                played_best = best_uci[i] == moves[i].uci()
                kind = None
                if drop >= 30:
                    kind = "blunder"
                elif drop >= 20:
                    kind = "mistake"
                tags = []
                if before >= 75 and after <= 60 and drop >= 15:
                    kind = kind or "mistake"
                    tags.append("missed_win")
                # opponent had just erred and this move gave it back
                if i >= 1 and (wps[i] - wps[i - 1]) >= 20 and drop >= 15:
                    kind = kind or "mistake"
                    tags.append("missed_punish")
                sec = second_wp[i]
                only = (sec is not None and before - sec >= 20 and before >= 35
                        and _is_quiet_only_move(boards[i], best_uci[i], moves, i))
                if only and played_best:
                    cand.append({"ply": i, "kind": "only_move", "tags": ["found"], "weight": before - sec})
                elif kind:
                    if only:
                        tags.append("only_move")
                    cand.append({"ply": i, "kind": kind, "tags": tags, "weight": drop + 5 * len(tags)})
            else:
                gain = after - before  # their move, your view: positive = they erred
                if gain >= 25:
                    cand.append({"ply": i, "kind": "opponent_error", "tags": [], "weight": gain * 0.6})
        swings = [abs(wps[i + 1] - wps[i]) for i in range(n)]
        if swings:
            tp = max(range(n), key=lambda i: swings[i])
            if swings[tp] >= 15:
                hit = next((c for c in cand if c["ply"] == tp), None)
                if hit:
                    hit["tags"].append("turning_point")
                    hit["weight"] += 10
                else:
                    cand.append({"ply": tp, "kind": "opponent_error" if boards[tp].turn != me else "mistake",
                                 "tags": ["turning_point"], "weight": swings[tp]})
        cand.sort(key=lambda c: -c["weight"])
        chosen = sorted(cand[:MAX_MOMENTS], key=lambda c: c["ply"])

        # 3) deep look at each moment
        moments = []
        for k, c in enumerate(chosen):
            _progress(game_id, 78 + int(18 * k / max(1, len(chosen))), f"Looking Closer at Moment {k + 1} of {len(chosen)}")
            moments.append(_explain(eng, boards[c["ply"]], moves[c["ply"]], c, wps, me, clocks,
                                    clock_init, clock_inc))
        # 4) slow slides: chances leaking over several moves with no single big mistake
        _progress(game_id, 97, "Looking for Slow Slides")
        taken = {m["ply"] for m in moments}
        for d in insight.find_drifts(wps, [b.turn == me for b in boards[:-1]]):
            if d["start"] in taken:
                continue
            moments.append(_drift_moment(eng, boards, moves, sans, d, me))
        moments.sort(key=lambda m: m["ply"])
    finally:
        eng.quit()

    # clocks per ply (seconds left after the move)
    clock_left = [round(c / 100) for c in clocks] if clocks else []
    labels = move_labels(boards, moves, wps, best_uci, second_wp, me, clocks, clock_init, moments)
    acc = {}
    try:
        white_cps = [c if me == chess.WHITE else -c for c in cps]
        phases = stats.phases_for_moves(moves)
        for side, col in (("you", me), ("them", not me)):
            acc[side] = stats.game_accuracy(white_cps, col, phases).get("total")
    except Exception as e:
        print(f"[review] accuracy skipped: {e}")

    review = {
        "version": REVIEW_VERSION, "id": game_id, "color": color,
        "opening": (raw or {}).get("opening", {}).get("name") or local.get("opening") or "",
        "date": local.get("date") or "", "source": local.get("source") or "lichess",
        "opponent": local.get("opponent") or "", "engine": local.get("engine"), "my_rating": local.get("my_rating"),
        "opp_rating": local.get("opp_rating"), "score": local.get("score"),
        "url": local.get("url") or f"https://lichess.org/{game_id}", "partial": partial,
        "sans": sans, "fens": [b.fen() for b in boards], "ucis": [m.uci() for m in moves],
        "wp": wps, "evals": [_fmt_eval(c if me == chess.WHITE else -c) for c in cps], "evals_pov": "white", "clock_left": clock_left,
        "clock_initial": clock_init, "clock_increment": clock_inc,
        "moments": moments, "summary": _summary(moments, me),
        "labels": labels, "accuracy": acc, "labels_full": True,
        "created": int(time.time()),
    }
    _add_llm(game_id, review)
    with _LOCK:
        data = _load()
        data[game_id] = review
        _save(data)
    _puzzles_later(review)
    return review


def _puzzles_later(review: dict) -> None:
    """Your blunders / mistakes / missed wins from this review become puzzles (in the background)."""
    def job():
        try:
            from chess_trainer.training import puzzles
            n = puzzles.add_from_review(review, stockfish_path())
            if n:
                print(f"[puzzles] {n} new puzzles from the review of {review['id']}")
        except Exception as e:
            print(f"[puzzles] couldn't add puzzles from review {review.get('id')}: {e}")
    threading.Thread(target=job, name="review-puzzles", daemon=True).start()


def _is_quiet_only_move(board: chess.Board, best: Optional[str], moves: List[chess.Move], i: int) -> bool:
    """Only moves worth highlighting are QUIET ones - the kind you have to find.
    Not counted: captures and recaptures, checks, getting out of check, moves in
    the middle of an exchange (the opponent just captured), and positions with
    hardly any choice (2 legal moves or fewer)."""
    if not best:
        return False
    try:
        mv = chess.Move.from_uci(best)
    except ValueError:
        return False
    if board.is_check() or board.legal_moves.count() <= 2:
        return False
    if board.is_capture(mv) or board.gives_check(mv) or mv.promotion:
        return False
    if i > 0:
        prev_board = board.copy()
        prev_board.pop()
        if prev_board.is_capture(moves[i - 1]):
            return False  # mid-exchange: the natural reply is usually forced
    return True


def _is_recapture(board: chess.Board, moves: List[chess.Move], i: int) -> bool:
    """A plain recapture (taking back on the square just captured on) is an
    'only move' nobody needs coaching on."""
    if i == 0:
        return False
    prev = moves[i - 1]
    prev_board = board.copy()
    prev_board.pop()
    return prev_board.is_capture(prev) and moves[i].to_square == prev.to_square and board.is_capture(moves[i])


def _add_llm(game_id: str, review: dict) -> None:
    """Gemini explanations on top of the engine facts (skipped without a key)."""
    from chess_trainer.review import llm_coach
    review.pop("llm", None)
    review.pop("llm_error", None)
    if not llm_coach.enabled() or not review["moments"]:
        return
    _progress(game_id, 96, "The Coach Is Writing Explanations")
    try:
        review["llm"] = llm_coach.coach_game(review)
    except Exception as e:
        print(f"[coach-llm] {game_id}: {e}")
        review["llm_error"] = str(e)


def recoach(game_id: str) -> dict:
    """Re-run only the LLM coach for a saved review."""
    review = get_saved(game_id)
    if not review:
        return {"status": "none"}
    _add_llm(game_id, review)
    with _LOCK:
        data = _load()
        data[game_id] = review
        _save(data)
    JOBS.pop(game_id, None)
    return {"status": "done", "review": review}


def ask_coach(game_id: str, ply: int, question: str) -> dict:
    """Answer a question about one position: Stockfish checks every move named in
    the question, the LLM explains (or the engine facts are shown without a key)."""
    from chess_trainer.review import llm_coach
    review = get_saved(game_id)
    if not review:
        return {"error": "Review This Game First."}
    ply = max(0, min(int(ply), len(review["fens"]) - 1))
    board = chess.Board(review["fens"][ply])
    me = chess.WHITE if review["color"] == "white" else chess.BLACK
    asked = []
    for tok in re.findall(r"[A-Za-z0-9+#=x-]+", question):
        for cand in (tok, tok[0].upper() + tok[1:] if tok[0] in "nbrqk" and len(tok) > 2 else tok):
            try:
                mv = board.parse_san(cand)
            except ValueError:
                continue
            if mv not in asked:
                asked.append(mv)
            break
    eng = _engine()
    try:
        infos = eng.analyse(board, chess.engine.Limit(time=DEEP_TIME), multipv=3, game=object())
        if isinstance(infos, dict):
            infos = [infos]
        pov = board.turn
        top, moves, summary = [], [], []
        for inf in infos:
            pv = inf.get("pv") or []
            if not pv:
                continue
            line = _san_line(board, pv, 8)
            moves += [x["san"] for x in line]
            cp = _cp(inf["score"], pov)
            top.append({"move": coach_mod.move_label(board, pv[0]), "eval_white_view": _fmt_eval(cp if pov == chess.WHITE else -cp),
                        "mover_winning_chances": f"{_wp(cp):.0f}%", "reasons": coach_mod.explain_move(board, pv[0], pv, inf["score"]),
                        "line": " ".join(x["san"] for x in line)})
        summary.append("Best: " + "; ".join(f"{t['move']} ({t['eval_white_view']})" for t in top))
        asked_out = []
        for mv in asked[:3]:
            inf = eng.analyse(board, chess.engine.Limit(time=DEEP_TIME), root_moves=[mv], game=object())
            pv = inf.get("pv") or [mv]
            line = _san_line(board, pv, 8)
            moves += [x["san"] for x in line]
            cp = _cp(inf["score"], pov)
            best_wp = _wp(_cp(infos[0]["score"], pov)) if infos else _wp(cp)
            worse = best_wp - _wp(cp) >= 10  # only explain "what goes wrong" for a clearly worse move
            entry = {"move": coach_mod.move_label(board, mv), "eval_white_view": _fmt_eval(cp if pov == chess.WHITE else -cp),
                     "mover_winning_chances": f"{_wp(cp):.0f}%", "line": " ".join(x["san"] for x in line),
                     "what_goes_wrong": coach_mod.describe_threat(board, pv, pov) if worse else None,
                     "reasons": coach_mod.explain_move(board, mv, pv, inf["score"])}
            asked_out.append(entry)
            summary.append(f"{entry['move']}: {entry['eval_white_view']}, Line {entry['line']}"
                           + (f" - {entry['what_goes_wrong']}" if entry["what_goes_wrong"] else ""))
    finally:
        eng.quit()
    facts = {"side_to_move": "you" if board.turn == me else "your opponent",
             "position": llm_coach.position_features(board, me),
             "engine_best_moves": top, "moves_you_asked_about": asked_out,
             "_moves": moves, "summary": summary}
    if not llm_coach.enabled():
        return {"answer": " · ".join(summary), "engine_only": True}
    try:
        send = {k: v for k, v in facts.items() if not k.startswith("_") and k != "summary"}
        send["_moves"] = moves
        return {"answer": llm_coach.ask(review, ply, question, {**send, "summary": summary})}
    except Exception as e:
        return {"answer": " · ".join(summary), "error": str(e)}


def _clock_note(ply: int, me: bool, clocks, init, inc) -> Optional[dict]:
    if not clocks or ply >= len(clocks) or init is None:
        return None
    left = clocks[ply] / 100
    prev = clocks[ply - 2] / 100 if ply >= 2 else float(init)
    spent = max(0.0, prev - left + (inc or 0))
    low = left < max(20.0, 0.1 * init)
    return {"left": round(left), "spent": round(spent), "low": low}


def _explain(eng, board: chess.Board, played: chess.Move, c: dict, wps, me: bool,
             clocks, clock_init, clock_inc) -> dict:
    ply = c["ply"]
    before, after = wps[ply], wps[ply + 1]
    yours = board.turn == me
    label = coach_mod.move_label(board, played)
    out = {"ply": ply, "kind": c["kind"], "tags": c["tags"], "yours": yours,
           "move": label, "played_uci": played.uci(),
           "wp_before": before, "wp_after": after,
           "words_before": _words(before), "words_after": _words(after)}
    infos = eng.analyse(board, chess.engine.Limit(time=DEEP_TIME), multipv=3, game=object())
    if isinstance(infos, dict):
        infos = [infos]
    pov = board.turn  # side to move = the mover of this moment
    tops = []
    for inf in infos:
        pv = inf.get("pv") or []
        if not pv:
            continue
        cp = _cp(inf["score"], pov)
        tops.append({"san": coach_mod.move_label(board, pv[0]), "uci": pv[0].uci(),
                     "eval": _fmt_eval(cp if pov == chess.WHITE else -cp), "wp": _wp(cp),
                     "line": _san_line(board, pv, 8),
                     "why": coach_mod.explain_move(board, pv[0], pv, inf["score"])})
    out["top"] = tops
    played_info = eng.analyse(board, chess.engine.Limit(time=DEEP_TIME * 0.6), root_moves=[played], game=object())
    ppv = played_info.get("pv") or [played]
    out["played_line"] = _san_line(board, ppv, 8)
    out["threat"] = coach_mod.describe_threat(board, ppv, pov) if c["kind"] in ("blunder", "mistake") and yours else None
    out["clock"] = _clock_note(ply, me, clocks, clock_init, clock_inc) if yours else None
    _add_insight(out, board, me)
    out["title"], out["text"], out["think"] = _write(out)
    return out


def _add_insight(m: dict, board: chess.Board, me: bool) -> None:
    """Position type, textbook plan, and the plan inside the best line vs the move played."""
    try:
        m["insight"] = insight.diagnose(board, me)
        best = m["top"][0] if m.get("top") else None
        if best:
            plan = insight.plan_from_line(board, [x["uci"] for x in best["line"] if x.get("uci")])
            m["plan"] = insight.plan_sentence(plan)
            m["plan_wing"] = plan.get("wing")
        if m.get("played_uci") and m.get("kind") != "drift":
            m["played_wing"] = insight.move_wing(board, m["played_uci"])
    except Exception as e:  # insight is a bonus: never let it break a review
        print(f"[review] insight skipped at ply {m.get('ply')}: {e}")


def _drift_moment(eng, boards, moves, sans, d: dict, me: bool) -> dict:
    """A 'slow slide': several of your moves in a row that each lost a little."""
    start, end = d["start"], d["end"]
    board = boards[start]
    infos = eng.analyse(board, chess.engine.Limit(time=DEEP_TIME), multipv=1, game=object())
    infos = infos if isinstance(infos, list) else [infos]
    tops = []
    for inf in infos:
        pv = inf.get("pv") or []
        if pv:
            cp = _cp(inf["score"], board.turn)
            tops.append({"san": coach_mod.move_label(board, pv[0]), "uci": pv[0].uci(),
                         "eval": _fmt_eval(cp if board.turn == chess.WHITE else -cp), "wp": _wp(cp),
                         "line": _san_line(board, pv, 10),
                         "why": coach_mod.explain_move(board, pv[0], pv, inf["score"])})
    yours_played = [moves[i] for i in range(start, end + 1) if boards[i].turn == me]
    wings = [insight.move_wing(boards[i], moves[i].uci()) for i in range(start, end + 1) if boards[i].turn == me]
    first, last = start // 2 + 1, end // 2 + 1
    m = {"ply": start, "ply_end": end, "kind": "drift", "tags": [], "yours": True,
         "move": f"Moves {first}\u2013{last}", "played_uci": moves[start].uci(),
         "wp_before": d["wp_start"], "wp_after": d["wp_end"],
         "words_before": _words(d["wp_start"]), "words_after": _words(d["wp_end"]),
         "top": tops, "played_line": _san_line(board, moves[start:end + 1], end - start + 1),
         "your_moves": [coach_mod.move_label(boards[i], moves[i]) for i in range(start, end + 1) if boards[i].turn == me],
         "your_wings": [w for w in wings if w], "threat": None, "clock": None}
    _add_insight(m, board, me)
    m["title"], m["text"], m["think"] = _write(m)
    return m


KIND_TITLE = {"blunder": "Blunder", "mistake": "Mistake", "only_move": "Only Move",
              "opponent_error": "Opponent's Mistake", "drift": "Slow Slide"}


def _insight_lines(m: dict) -> list:
    ins = m.get("insight") or {}
    out = []
    if ins.get("types"):
        out.append("Position Type: " + "; ".join(ins["types"]) + ".")
    if ins.get("plans"):
        out.append("Usual Plan: " + ins["plans"][0])
    if m.get("plan"):
        out.append("Engine's Plan: " + m["plan"])
    pw, mw = m.get("plan_wing"), m.get("played_wing")
    if m.get("yours") and pw and mw and pw != mw and "centre" not in (pw, mw):
        out.append(f"Side of the Board: The Best Play Was on the {pw.title()}, Your Move Played on the {mw.title()}.")
    return out


def _write(m: dict):
    """(title, explanation lines, thinking tip) from the facts only."""
    best = m["top"][0] if m["top"] else None
    kind = m["kind"]
    tags = m["tags"]
    title = KIND_TITLE.get(kind, kind.title())
    if "missed_win" in tags:
        title = "Missed Win"
    elif "missed_punish" in tags:
        title = "Missed the Punishment"
    if kind == "only_move" and "found" in tags:
        title = "Only Move - Found"
    if "turning_point" in tags:
        title += " - Turning Point"

    lines = [f"Your Winning Chances: {m['wp_before']:.0f}% ({m['words_before']}) "
             f"→ {m['wp_after']:.0f}% ({m['words_after']})."]
    think = None
    if kind == "drift":
        lines = [f"Over {m['move']}, Your Chances Slid {m['wp_before']:.0f}% → {m['wp_after']:.0f}% "
                 f"Without One Big Mistake: Each Move Lost a Little."]
        lines.append("Your Moves: " + " ".join(m.get("your_moves", [])))
        lines += _insight_lines(m)
        wings = m.get("your_wings") or []
        pw = m.get("plan_wing")
        if pw and wings and pw != "centre" and sum(1 for w in wings if w == pw) * 2 < len(wings):
            lines.append(f"Side of the Board: The Plan Was on the {pw.title()}, but Most of Your Moves Were Elsewhere.")
        think = ("When Nothing Is Hanging, Ask: What Is the Plan in This Kind of Position, and Does My Move "
                 "Serve It? Aimless Moves Leak Small Amounts That Add Up.")
        return title, lines, think
    if kind == "opponent_error":
        lines = [f"Your Opponent Played {m['move']} and Your Chances Rose "
                 f"{m['wp_before']:.0f}% → {m['wp_after']:.0f}%."]
        if best:
            lines.append(f"Their Best Was {best['san']} ({best['why']}).")
        think = ("When Your Opponent Slips, Slow Down: Look for Checks, Captures and Threats "
                 "Before Making Your Next Move.")
        return title, lines, think
    if kind == "only_move" and "found" in tags:
        if len(m["top"]) > 1:
            lines.append(f"You Found {m['move']} ({best['why']}). The Next-Best Move, "
                         f"{m['top'][1]['san']}, Would Have Dropped Your Chances to {m['top'][1]['wp']:.0f}%.")
        think = "Positions Where Only One Move Holds Deserve Extra Time - Well Spent Here."
        return title, lines, think

    if m.get("threat"):
        lines.append(f"What Went Wrong: {m['threat']}.")
    lines += _insight_lines(m)
    if best and best["uci"] != m["played_uci"]:
        line = " ".join(x["san"] for x in best["line"][:6])
        lines.append(f"Better: {best['san']} ({best['why']}). Line: {line}")
    clk = m.get("clock")
    if clk and clk["low"]:
        lines.append(f"Time: You Had Only {clk['left']}s Left.")

    why = (best or {}).get("why", "")
    hung = bool(m.get("threat") and ("Lose" in m["threat"] or "Mate" in m["threat"]))
    if clk and clk["low"]:
        think = "This Was Played in Time Trouble - Manage the Clock Earlier So Critical Moments Get Time."
    elif hung and "missed_win" in tags:
        think = ("You Were Winning, Then Left Something Hanging. When Ahead, Check Your Opponent's "
                 "Best Reply Before Every Move - Safety First, Then the Forcing Finish.")
    elif hung:
        think = "Before Moving, Ask: What Is My Opponent's Best Reply? Check What Your Move Leaves Undefended."
    elif "missed_win" in tags:
        think = "When You're Winning, Look for the Forcing Move (Check, Capture, Threat) That Ends the Game."
    elif "missed_punish" in tags:
        think = "Your Opponent Had Just Erred. Ask: What Did Their Last Move Leave Undefended?"
    elif any(w in why for w in ("Wins", "Mate", "Takes", "Check", "Attacks")):
        think = "There Was a Tactic Here: Scan Checks, Captures and Threats First."
    elif "only_move" in tags:
        think = "Only One Move Held Here - Positions Like This Deserve Extra Time."
    else:
        think = "Compare Your Move With the Best Line: Which Pieces Become Better or Worse?"
    return title, lines, think


def _summary(moments: List[dict], me: bool) -> dict:
    mine = [m for m in moments if m["yours"]]
    return {
        "blunders": sum(1 for m in mine if m["kind"] == "blunder"),
        "mistakes": sum(1 for m in mine if m["kind"] == "mistake"),
        "missed_wins": sum(1 for m in mine if "missed_win" in m["tags"]),
        "only_found": sum(1 for m in mine if m["kind"] == "only_move"),
        "time_trouble": sum(1 for m in mine if (m.get("clock") or {}).get("low")),
        "opponent_errors": sum(1 for m in moments if m["kind"] == "opponent_error"),
        "drifts": sum(1 for m in moments if m["kind"] == "drift"),
    }


# ---- background jobs ------------------------------------------------------------
def start(game_id: str, force: bool = False) -> dict:
    if not force and get_saved(game_id):
        return {"status": "done"}
    job = JOBS.get(game_id)
    if job and job.get("status") == "running":
        return job

    def run():
        try:
            review_game(game_id)
            JOBS[game_id] = {"status": "done", "progress": 100}
        except Exception as e:  # shown on the page
            print(f"[review] {game_id} failed: {e}")
            JOBS[game_id] = {"status": "error", "error": str(e)}

    JOBS[game_id] = {"status": "running", "progress": 0, "text": "Starting"}
    threading.Thread(target=run, daemon=True, name=f"review-{game_id}").start()
    return JOBS[game_id]


def status(game_id: str) -> dict:
    saved = get_saved(game_id)
    job = JOBS.get(game_id, {})
    if job.get("status") == "running":
        return job
    if saved:
        return {"status": "done", "review": saved}
    if job.get("status") == "error":
        return job
    return {"status": "none"}
