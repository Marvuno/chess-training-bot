"""Puzzles from your own games: every mistake or blunder you made becomes a
"find the better move" puzzle, re-checked by Stockfish before it is kept.

Where puzzles come from
  * Lichess imports: the importer already has an eval and a best move for every
    move, so it hands your mistakes to ``add_from_game`` (no extra analysis).
  * The backfill (``start_backfill``): re-reads games already imported, last N
    months, from Lichess (their analysis) or with your local Stockfish.
  * Game Review: its blunder / mistake / missed-win moments (``add_from_review``).

Quality filters (a candidate is only kept if all pass)
  * verified: a deeper Stockfish check (PUZZLE_VERIFY_TIME, multipv 3) confirms
    your move really lost 12%+ winning chances. Real positions often have more
    than one good move (a "one best move only" rule kept almost nothing), so every
    move within 3% of the best counts as correct: the top 3 are stored as
    ``good``, others are checked with a quick engine look when you play them;
  * not already lost (best move still gives 20%+), not a plain recapture, more
    than one sensible move available;
  * time trouble: moves played with under max(15s, 10% of the starting clock)
    are tagged ``time_trouble`` - hidden by default on the Puzzles page.

Practice uses Leitner boxes: solved first try -> next box (1, 3, 7, 21, 60
days); missed -> back to box 0 (due again tomorrow).

Stored in data/puzzles.json: {"puzzles": {id: {...}}, "scanned": [game ids]}.
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

import chess
import chess.engine

from chess_trainer.config import data_path
from chess_trainer.review import analysis_stats as stats

STORE = data_path("puzzles.json", "PUZZLES_FILE")
VERIFY_TIME = float(os.getenv("PUZZLE_VERIFY_TIME", "0.8") or 0.8)
LOSS_MIN = 12.0       # win% your move must have lost (deep check)
GOOD_WITHIN = 3.0     # win%: a move this close to the best also solves the puzzle
STILL_ALIVE = 20.0    # best move must still give at least this win%
TT_SECONDS = 15
BOXES_DAYS = [1, 3, 7, 21, 60]
DAY = 86400

_lock = threading.RLock()
STATE = {"running": False, "stage": None, "done": 0, "total": 0, "found": 0, "message": None, "ok": None}


# ---- storage --------------------------------------------------------------------
def _load() -> dict:
    try:
        with open(STORE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("puzzles", {})
    data.setdefault("scanned", [])
    return data


def _save(data: dict) -> None:
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, STORE)


def _put(puzzles: List[dict], scanned: Optional[str] = None) -> int:
    """Add puzzles (keeps practice history of ones already there). Returns how many were new."""
    with _lock:
        data = _load()
        new = 0
        for p in puzzles:
            if p["id"] not in data["puzzles"]:
                data["puzzles"][p["id"]] = p
                new += 1
        if scanned and scanned not in data["scanned"]:
            data["scanned"].append(scanned)
        _save(data)
        return new


def scanned_ids() -> set:
    return set(_load()["scanned"])


# ---- building -------------------------------------------------------------------
def _wp(score: chess.engine.PovScore, color: bool) -> float:
    return stats.win_percent(stats.clamp_cp(score.pov(color).score(mate_score=stats.CP_CAP)))


def _line(board: chess.Board, pv: List[chess.Move], n: int = 6) -> str:
    b = board.copy()
    out = []
    for mv in pv[:n]:
        if mv not in b.legal_moves:
            break
        num = b.fullmove_number
        if b.turn == chess.WHITE:
            out.append(f"{num}.{b.san(mv)}")
        elif not out:
            out.append(f"{num}...{b.san(mv)}")
        else:
            out.append(b.san(mv))
        b.push(mv)
    return " ".join(out)


def _label(board: chess.Board, mv: chess.Move) -> str:
    n = board.fullmove_number
    return (f"{n}." if board.turn == chess.WHITE else f"{n}...") + board.san(mv)


def _is_recapture(board: chess.Board, mv: chess.Move) -> bool:
    if not board.move_stack or not board.is_capture(mv):
        return False
    last = board.peek()
    prev = board.copy()
    prev.pop()
    return prev.is_capture(last) and mv.to_square == last.to_square


def verify(board: chess.Board, played: chess.Move, engine, think: float = VERIFY_TIME) -> Optional[dict]:
    """Deep check of one candidate. Returns the puzzle answer data, or None if it fails a filter."""
    me = board.turn
    legal = list(board.legal_moves)
    if len(legal) < 3:
        return None
    infos = [i for i in engine.analyse(board, chess.engine.Limit(time=think), multipv=3, game=object())
             if i.get("pv")]
    if not infos:
        return None
    best = infos[0]["pv"][0]
    if best == played:
        return None
    wb = _wp(infos[0]["score"], me)
    w2 = _wp(infos[1]["score"], me) if len(infos) > 1 else 0.0
    good = [i["pv"][0].uci() for i in infos if _wp(i["score"], me) >= wb - GOOD_WITHIN]
    after = board.copy()
    after.push(played)
    if after.is_game_over():
        return None
    pinfo = engine.analyse(after, chess.engine.Limit(time=max(0.2, think / 3)), game=object())
    wp = _wp(pinfo["score"], me)
    if wb < STILL_ALIVE or wb - wp < LOSS_MIN or played.uci() in good:
        return None
    if _is_recapture(board, best):
        return None
    return {
        "best": best.uci(), "best_san": _label(board, best),
        "line": _line(board, infos[0]["pv"]),
        "played": played.uci(), "played_san": _label(board, played),
        "punish": _line(after, pinfo.get("pv") or [], 4),
        "win_best": round(wb), "win_played": round(wp), "win_second": round(w2),
        "good": good, "only_move": wb - w2 >= 10,
    }


def _time_trouble(clocks: Optional[List[int]], ply: int, initial: Optional[int]) -> bool:
    """clocks: Lichess centiseconds left after each ply (the mover's clock)."""
    if not clocks or ply >= len(clocks) or clocks[ply] is None:
        return False
    left = clocks[ply] / 100
    limit = max(TT_SECONDS, (initial or 0) * 0.10)
    return left < limit


def candidates(moves: List[chess.Move], evals_white: List[float], my_color: bool) -> List[int]:
    """Plies where you made a mistake or blunder (by the import's evals)."""
    sign = 1 if my_color == chess.WHITE else -1
    out = []
    for i in range(len(moves)):
        if (i % 2 == 0) != (my_color == chess.WHITE) or i + 1 >= len(evals_white):
            continue
        if stats.judgment(sign * evals_white[i], sign * evals_white[i + 1]) in ("mistake", "blunder"):
            out.append(i)
    return out


def add_from_game(meta: dict, moves: List[chess.Move], evals_white: List[float], my_color: bool,
                  engine, clocks: Optional[List[int]] = None, clock_initial: Optional[int] = None) -> int:
    """Turn a game's mistakes into puzzles (deep-checks each). meta: id, opponent, date, opening, url, source."""
    plies = candidates(moves, evals_white, my_color)
    phases = stats.phases_for_moves(moves)
    board = chess.Board()
    out = []
    want = set(plies)
    for i, mv in enumerate(moves):
        if i in want:
            try:
                ans = verify(board, mv, engine)
            except Exception as e:
                print(f"[puzzles] check failed at {meta.get('id')} ply {i}: {e}")
                ans = None
            if ans:
                out.append({
                    "id": f"{meta['id']}-{i}", "game_id": meta["id"], "ply": i,
                    "fen": board.fen(), "side": "white" if my_color == chess.WHITE else "black",
                    "phase": phases[i], "time_trouble": _time_trouble(clocks, i, clock_initial),
                    "opponent": meta.get("opponent") or "", "date": meta.get("date") or "",
                    "opening": meta.get("opening") or "", "url": (meta.get("url") if meta.get("source") == "chesscom" and meta.get("url")
                            else f"https://lichess.org/{meta['id']}" + ("/black" if my_color == chess.BLACK else "") + f"#{i + 1}"),
                    "source": meta.get("source") or "lichess",
                    "prev": board.peek().uci() if board.move_stack else None,
                    "added": int(time.time()), "box": 0, "due": 0, "seen": 0, "solved": 0,
                    **ans,
                })
        board.push(mv)
    return _put(out, scanned=meta["id"])


def add_from_review(review: dict, engine_path: Optional[str]) -> int:
    """Game Review moments (your blunders / mistakes / missed wins) -> puzzles."""
    if not engine_path:
        return 0
    me = chess.WHITE if review.get("color") == "white" else chess.BLACK
    ucis = review.get("ucis") or []
    kinds = {"blunder", "mistake", "missed_win"}
    plies = sorted({m["ply"] for m in review.get("moments", []) if m.get("kind") in kinds})
    if not plies:
        return 0
    known = _load()["puzzles"]
    plies = [p for p in plies if f"{review['id']}-{p}" not in known]
    if not plies:
        return 0
    moves = [chess.Move.from_uci(u) for u in ucis]
    out = []
    eng = chess.engine.SimpleEngine.popen_uci(engine_path)
    try:
        board = chess.Board()
        for i, mv in enumerate(moves):
            if i in plies and board.turn == me:
                ans = verify(board, mv, eng)
                if ans:
                    out.append({
                        "id": f"{review['id']}-{i}", "game_id": review["id"], "ply": i, "fen": board.fen(),
                        "side": review.get("color"), "phase": stats.phase_of(board),
                        "time_trouble": False, "opponent": review.get("opponent") or "",
                        "date": review.get("date") or "", "opening": review.get("opening") or "",
                        "url": review.get("url") or "", "source": review.get("source") or "lichess",
                        "prev": board.peek().uci() if board.move_stack else None,
                        "added": int(time.time()), "box": 0, "due": 0, "seen": 0, "solved": 0, **ans,
                    })
            board.push(mv)
    finally:
        eng.quit()
    return _put(out)


# ---- backfill of already-imported games ---------------------------------------------
def start_backfill(months: int = 6) -> str:
    with _lock:
        if STATE["running"]:
            return "Already Looking for Puzzles."
        STATE.update(running=True, stage="Starting", done=0, total=0, found=0, message=None, ok=None)

    def job():
        try:
            n = _backfill(months)
            STATE.update(message=f"Done: {n} New Puzzles.", ok=True)
        except Exception as e:
            import requests
            why = "Couldn't Reach Lichess - Check Your Connection and Try Again" \
                if isinstance(e, requests.RequestException) else str(e)
            STATE.update(message=f"Couldn't Finish: {why}.", ok=False)
            print(f"[puzzles] backfill failed: {e}")
        finally:
            STATE.update(running=False, stage=None)

    threading.Thread(target=job, name="puzzle-backfill", daemon=True).start()
    return f"Looking for Puzzles in Your Last {months} Months of Games - Progress Shows Below."


def _backfill(months: int) -> int:
    from chess_trainer.review import lichess_import as li
    from chess_trainer.bot.trainer import STOCKFISH_PATH
    if not STOCKFISH_PATH:
        raise RuntimeError("Stockfish Not Found")
    username = (os.getenv("LICHESS_USERNAME") or "").strip()
    if not username:
        raise RuntimeError("Set LICHESS_USERNAME in .env First")
    store = li.load_store()
    since_ms = int((time.time() - months * 30 * DAY) * 1000)
    done = scanned_ids()
    wanted = {gid for gid, g in store["games"].items()  # Chess.com games got their puzzles at import
              if int(g.get("created") or 0) >= since_ms and gid not in done and li.site_of(g) == "lichess"}
    if not wanted:
        return 0
    STATE.update(stage="Downloading")
    perf = (os.getenv("IMPORT_PERF") or "blitz,rapid,classical").replace(" ", "")
    raws = [g for g in li.download(username, os.getenv("LICHESS_BOT_TOKEN"), since_ms - 1, perf, 0)
            if g.get("id") in wanted]
    STATE.update(stage="Checking Positions", total=len(raws), done=0)
    think = float(os.getenv("IMPORT_ANALYSIS_TIME", "0.05") or 0.05)
    workers = max(1, int(os.getenv("IMPORT_WORKERS", "3") or 3))
    found = 0

    def work(raw):
        try:
            return li.puzzles_for_raw(raw, username, STOCKFISH_PATH, think)
        except Exception as e:
            print(f"[puzzles] game {raw.get('id')} skipped: {e}")
            return 0

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, n in enumerate(pool.map(work, raws), start=1):
                found += n or 0
                STATE.update(done=i, found=found)
                if i % 25 == 0:
                    print(f"[puzzles] {i}/{len(raws)} games checked, {found} puzzles")
    finally:
        li.close_engines()
    print(f"[puzzles] backfill done: {found} new puzzles")
    return found


# ---- practice -------------------------------------------------------------------------
def _visible(p: dict, include_tt: bool, phase: str, source: str, opening: str = "") -> bool:
    if p.get("retired"):
        return False
    if not include_tt and p.get("time_trouble"):
        return False
    if phase and p.get("phase") != phase:
        return False
    if source == "castle" and p.get("source") != "bot":
        return False
    if source == "lichess" and p.get("source") in ("bot", "chesscom"):
        return False
    if source == "chesscom" and p.get("source") != "chesscom":
        return False
    if opening and (p.get("opening") or "").split(":")[0].strip() != opening.split(":")[0].strip():
        return False
    return True


def summary(include_tt: bool = False, phase: str = "", source: str = "", opening: str = "") -> dict:
    now = time.time()
    ps = [p for p in _load()["puzzles"].values() if _visible(p, include_tt, phase, source, opening)]
    seen = [p for p in ps if p.get("seen")]
    return {
        "total": len(ps),
        "new": sum(1 for p in ps if not p.get("seen")),
        "due": sum(1 for p in seen if p.get("due", 0) <= now),
        "learned": sum(1 for p in ps if p.get("box", 0) >= 3),
        "solve_rate": round(100 * sum(p.get("solved", 0) for p in seen) / max(1, sum(p.get("seen", 0) for p in seen)))
        if seen else None,
        "time_trouble": sum(1 for p in _load()["puzzles"].values() if p.get("time_trouble")),
    }


def next_puzzle(include_tt: bool = False, phase: str = "", source: str = "", skip: str = "",
                opening: str = "") -> Optional[dict]:
    """Due puzzles first (oldest due), then new ones (from your most recent games)."""
    now = time.time()
    ps = [p for p in _load()["puzzles"].values() if _visible(p, include_tt, phase, source, opening) and p["id"] != skip]
    due = sorted([p for p in ps if p.get("seen") and p.get("due", 0) <= now], key=lambda p: p.get("due", 0))
    if due:
        return due[0]
    new = [p for p in ps if not p.get("seen")]
    if new:
        new.sort(key=lambda p: p.get("date", ""), reverse=True)
        return random.choice(new[:20])
    return None


def public(p: dict) -> dict:
    """What the page may see before you answer (no solution)."""
    board = chess.Board(p["fen"])
    legal: Dict[str, List[str]] = {}
    for mv in board.legal_moves:
        legal.setdefault(chess.square_name(mv.from_square), []).append(chess.square_name(mv.to_square))
    out = {k: p.get(k) for k in ("id", "fen", "side", "phase", "time_trouble", "opponent", "date",
                                 "opening", "url", "source", "box", "seen", "solved", "prev")}
    out.update(legal=legal, to_move=f"Move {board.fullmove_number}, {'White' if board.turn else 'Black'} to Play")
    return out


def get(pid: str) -> Optional[dict]:
    return _load()["puzzles"].get(pid)


def check(pid: str, uci: str, engine_path: Optional[str]) -> dict:
    """Is ``uci`` the answer? The best move, or any move within 3% of it (quick engine check)."""
    p = get(pid)
    if not p:
        return {"error": "Puzzle Not Found"}
    if uci == p["best"]:
        return {"correct": True, "exact": True}
    if uci in (p.get("good") or []):
        return {"correct": True, "exact": False}
    board = chess.Board(p["fen"])
    try:
        mv = chess.Move.from_uci(uci)
    except ValueError:
        return {"correct": False}
    if mv not in board.legal_moves:
        return {"illegal": True}
    if uci == p["played"]:
        return {"correct": False, "same_as_game": True}
    if engine_path:
        try:
            eng = chess.engine.SimpleEngine.popen_uci(engine_path)
            try:
                board.push(mv)
                info = eng.analyse(board, chess.engine.Limit(time=0.4), game=object())
            finally:
                eng.quit()
            w = _wp(info["score"], not board.turn)
            if w >= p["win_best"] - 3:
                return {"correct": True, "exact": False}
        except Exception as e:
            print(f"[puzzles] couldn't check an alternative move: {e}")
    return {"correct": False}


def record(pid: str, solved_first_try: bool) -> Optional[dict]:
    with _lock:
        data = _load()
        p = data["puzzles"].get(pid)
        if not p:
            return None
        p["seen"] = p.get("seen", 0) + 1
        if solved_first_try:
            p["solved"] = p.get("solved", 0) + 1
            p["box"] = min(p.get("box", 0) + 1, len(BOXES_DAYS))
            p["due"] = time.time() + BOXES_DAYS[p["box"] - 1] * DAY
        else:
            p["box"] = 0
            p["due"] = time.time() + DAY
        p["last"] = int(time.time())
        _save(data)
        return p


def retire(pid: str) -> None:
    """Hide a puzzle for good (e.g. a bad one)."""
    with _lock:
        data = _load()
        if pid in data["puzzles"]:
            data["puzzles"][pid]["retired"] = True
            _save(data)
