"""Import your own Lichess games (vs humans) and compute opening statistics.

Run from the report page ("Import My Lichess Games") - it works in the
background, saves progress every 25 games, and on later runs only fetches new
games. Data is stored in ``my_games.json`` (delete it to start over).

Per game it records, for YOUR side:
  * accuracy % - opening / middlegame / endgame / total (Lichess method)
  * mistakes + blunders per phase
  * eval at move 12 (your point of view)
  * book exit - first move that left the opening book, who left, eval there
  * score vs expected score from the rating gap (Elo formula)

Evals come from Lichess when the game was analysed there; otherwise your local
Stockfish analyses it (IMPORT_WORKERS engines in parallel).

.env settings (all optional):
  LICHESS_USERNAME      your account (required)
  IMPORT_PERF           blitz,rapid,classical
  IMPORT_MAX            0 = all games
  IMPORT_WORKERS        3   (parallel Stockfish processes)
  IMPORT_ANALYSIS_TIME  0.05 (seconds per position for unanalysed games)
  IMPORT_WEAK_SPOTS     on  (opening mistakes become weak spots for the bot)
  PUZZLES               on  (your mistakes become puzzles - see training/puzzles.py)
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

import chess
import chess.engine
import requests

from chess_trainer.review import analysis_stats as stats
from chess_trainer.review import game_details

from chess_trainer.config import data_path
STORE_FILE = data_path("my_games.json", "MY_GAMES_FILE")
EXPORT_URL = "https://lichess.org/api/games/user/{user}"
EVAL_MOVE = 12            # "eval after the opening" = after move 12
START_EVAL = 15           # centipawns for the starting position
SKIP_STATUSES = {"aborted", "noStart", "created", "started", "unknownFinish"}

STATE = {"running": False, "stage": None, "done": 0, "total": 0, "message": None, "ok": None, "site": None}
SITES = {"lichess": "Lichess", "chesscom": "Chess.com"}


def site_of(g: dict) -> str:
    """Where an imported game was played ("lichess" for records made before Chess.com import existed)."""
    return g.get("site") or "lichess"
_lock = threading.Lock()
_store_lock = threading.Lock()


# ---- one-time catch-up: full details for games imported before they were kept -----------
def _mistake_think() -> float:
    try:
        return float(_env("MISTAKE_CHECK_TIME", "0.1") or 0.1)
    except ValueError:
        return 0.1


def _needs(g: dict) -> bool:
    return not g.get("dv_skip") and ("ev" not in g or g.get("mkv") != game_details.MK_VERSION)


def needs_details(store: Optional[dict] = None) -> int:
    store = store or load_store()
    return sum(1 for g in store["games"].values() if _needs(g))


def _details_for_raw(raw: dict, my_side: str, stockfish: Optional[str], think: float,
                     have: Optional[dict] = None) -> Optional[dict]:
    """Eval line, clocks and the rest for one game (no puzzles, no weak spots - those exist already).
    A game that already has its eval line only gets the move list and the mistake facts."""
    my_color = chess.WHITE if my_side == "white" else chess.BLACK
    board = chess.Board()
    moves = []
    try:
        for san in (raw.get("moves") or "").split():
            mv = board.parse_san(san)
            moves.append(mv)
            board.push(mv)
    except ValueError:
        return None
    if len(moves) < 4:
        return None
    eng = _engine(stockfish) if stockfish else None
    ev = (have or {}).get("ev")
    if ev and len(ev) == len(moves) + 1:
        return {"mv": [m.uci() for m in moves],
                "mk": game_details.mistake_facts(moves, ev, my_color, eng, _mistake_think()),
                "mkv": game_details.MK_VERSION,
                "egm": game_details.endgame_material_from_moves(moves, ((have or {}).get("ph") or [None, None])[1],
                                                                my_color)}
    got = _lichess_evals(raw, len(moves))
    if got is None:
        if not stockfish:
            return None
        got = _local_evals(moves, stockfish, think, my_color)
    evals, _best = got
    return game_details.build(raw, moves, evals, stats.phases_for_moves(moves), my_color, eng, _mistake_think())


def run_catch_up() -> str:
    """Re-fetch older games (Lichess: one request; Chess.com: one per month) and add their
    details. Resumable: games that already have them are skipped, progress is saved every 25."""
    from chess_trainer.bot.trainer import STOCKFISH_PATH
    store = load_store()
    need = {gid: g for gid, g in store["games"].items() if _needs(g)}
    if not need:
        return "All Games Already Have Full Details."
    think = float(_env("IMPORT_ANALYSIS_TIME", "0.05") or 0.05)
    workers = max(1, int(_env("IMPORT_WORKERS", "3") or 3))
    raws = []
    if any(site_of(g) == "lichess" for g in need.values()):
        username = (_env("LICHESS_USERNAME", "") or "").strip()
        if username:
            STATE.update(stage="Downloading Lichess Games Again", done=0, total=0)
            perf = _env("IMPORT_PERF", "blitz,rapid,classical").replace(" ", "")
            raws += [r for r in download(username, os.getenv("LICHESS_BOT_TOKEN"), 0, perf, 0) if r.get("id") in need]
    if any(site_of(g) == "chesscom" for g in need.values()):
        username = (os.getenv("CHESSCOM_USERNAME") or "").strip()
        if username:
            from chess_trainer.review import chesscom_import as cc
            from chess_trainer.openings import lichess_openings_explorer as book_mod
            perf = _env("IMPORT_PERF", "blitz,rapid,classical").replace(" ", "")
            for g in cc.download(username, {}, perf, 0, {}):   # empty store = every month
                if cc.game_id(g.get("url")) in need:
                    raw = cc.to_raw(g, book_mod._LOCAL_BOOK)
                    if raw:
                        raws.append(raw)
    found = {r["id"] for r in raws}
    for gid in need:
        if gid not in found:
            store["games"][gid]["dv_skip"] = True   # no longer downloadable: don't retry
            store["games"][gid].setdefault("mkv", game_details.MK_VERSION)
    STATE.update(stage="Adding Details to Older Games", done=0, total=len(raws))

    def work(raw):
        try:
            return raw["id"], _details_for_raw(raw, need[raw["id"]]["color"], STOCKFISH_PATH, think, need[raw["id"]])
        except Exception as e:
            print(f"[catch-up] game {raw.get('id')} skipped: {e}")
            return raw["id"], None

    added = 0
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, (gid, d) in enumerate(pool.map(work, raws), start=1):
                STATE["done"] = i
                if d:
                    store["games"][gid].update(d)
                    added += 1
                elif "ev" not in store["games"][gid]:
                    store["games"][gid]["dv_skip"] = True
                if i % 25 == 0:
                    _save_store(store)
                    print(f"[catch-up] {i}/{len(raws)}")
    finally:
        close_engines()
        _save_store(store)
    return f"Added Details to {added} Older Games."


def _env(name, default):
    return os.getenv(name, default)


def _on(name, default="on"):
    return _env(name, default).strip().lower() not in {"off", "0", "false", "no"}


# ---- storage -----------------------------------------------------------------
def load_store() -> dict:
    try:
        with open(STORE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("games", {})
        data.setdefault("newest", 0)
        data.setdefault("excluded", [])
        return data
    except (OSError, ValueError):
        return {"games": {}, "newest": 0, "excluded": []}


def delete_game(game_id: str) -> bool:
    """Remove an imported game; it stays excluded from future imports."""
    store = load_store()
    removed = store["games"].pop(game_id, None) is not None
    if game_id not in store["excluded"]:
        store["excluded"].append(game_id)
    _save_store(store)
    return removed


def _save_store(data: dict) -> None:
    with _store_lock:
        tmp = STORE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, STORE_FILE)


# ---- download ----------------------------------------------------------------
def download(username: str, token: Optional[str], since: int, perf: str, max_games: int) -> List[dict]:
    params = {"opening": "true", "evals": "true", "accuracy": "true", "moves": "true",
              "clocks": "true", "finished": "true", "ongoing": "false"}
    if perf:
        params["perfType"] = perf
    if max_games > 0:
        params["max"] = max_games
    if since:
        params["since"] = since + 1
    headers = {"Accept": "application/x-ndjson"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    games = []
    with requests.get(EXPORT_URL.format(user=username), params=params, headers=headers,
                      stream=True, timeout=60) as resp:
        if resp.status_code == 404:
            raise RuntimeError(f"Lichess user '{username}' not found.")
        if resp.status_code == 429:
            raise RuntimeError("Lichess is rate-limiting - wait a minute and try again.")
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line:
                continue
            try:
                games.append(json.loads(line))
            except ValueError:
                continue
            STATE["total"] = len(games)
    return games


# ---- per-game analysis -----------------------------------------------------------
_local = threading.local()


def _engine(path: str):
    eng = getattr(_local, "engine", None)
    if eng is None:
        eng = chess.engine.SimpleEngine.popen_uci(path)
        eng.configure({"Threads": 1, "Hash": 32})
        _local.engine = eng
        _ENGINES.append(eng)
    return eng


_ENGINES: List = []


def _lichess_evals(raw: dict, n_plies: int):
    """(evals_white, best_moves) from Lichess analysis, or None if absent."""
    analysis = raw.get("analysis")
    if not analysis or len(analysis) < n_plies:
        return None
    evals = [START_EVAL]
    best = [None] * n_plies
    for i, a in enumerate(analysis[:n_plies]):
        if "eval" in a:
            evals.append(stats.clamp_cp(a["eval"]))
        elif "mate" in a:
            evals.append(stats.CP_CAP if a["mate"] > 0 else -stats.CP_CAP)
        else:
            return None
        if a.get("best"):
            best[i] = a["best"]  # best move instead of ply i (when judged)
    return evals, best


def _local_evals(moves: List[chess.Move], stockfish: str, think: float, my_color: bool):
    eng = _engine(stockfish)
    board = chess.Board()
    evals, best = [], []
    limit = chess.engine.Limit(time=think)
    for i in range(len(moves) + 1):
        info = eng.analyse(board, limit)
        evals.append(stats.clamp_cp(info["score"].white().score(mate_score=stats.CP_CAP)))
        if i < len(moves):
            pv = info.get("pv") or []
            best.append(pv[0].uci() if pv and board.turn == my_color else None)
            board.push(moves[i])
    if board.is_checkmate():  # final position: the mated side is lost
        evals[-1] = -stats.CP_CAP if board.turn == chess.WHITE else stats.CP_CAP
    return evals, best


def close_engines() -> None:
    for eng in _ENGINES:
        try:
            eng.quit()
        except Exception:
            pass
    _ENGINES.clear()


def _meta(raw: dict, my_side: str, opp: dict) -> dict:
    return {"id": raw.get("id"), "opponent": (opp.get("user") or {}).get("name"),
            "date": time.strftime("%Y-%m-%d", time.localtime((raw.get("createdAt") or 0) / 1000)),
            "opening": (raw.get("opening") or {}).get("name") or "", "source": raw.get("site") or "lichess",
            "url": raw.get("url")}


def _puzzles(raw: dict, moves, evals, my_color: bool, my_side: str, opp: dict, stockfish: Optional[str]) -> int:
    """Hand this game's mistakes to the puzzle store (deep-checked with Stockfish)."""
    if not stockfish or not _on("PUZZLES"):
        return 0
    from chess_trainer.training import puzzles
    return puzzles.add_from_game(_meta(raw, my_side, opp), moves, evals, my_color, _engine(stockfish),
                                 raw.get("clocks"), (raw.get("clock") or {}).get("initial"))


def puzzles_for_raw(raw: dict, username: str, stockfish: str, think: float) -> int:
    """Puzzles for an already-imported game (the backfill): evals from Lichess or local Stockfish."""
    players = raw.get("players", {})
    me = username.lower()
    ids = {c: ((players.get(c) or {}).get("user") or {}).get("id", "") for c in ("white", "black")}
    if ids["white"] == me:
        my_color, my_side, opp_side = chess.WHITE, "white", "black"
    elif ids["black"] == me:
        my_color, my_side, opp_side = chess.BLACK, "black", "white"
    else:
        return 0
    board = chess.Board()
    moves = []
    for san in (raw.get("moves") or "").split():
        mv = board.parse_san(san)
        moves.append(mv)
        board.push(mv)
    if len(moves) < 4:
        return 0
    got = _lichess_evals(raw, len(moves)) or _local_evals(moves, stockfish, think, my_color)
    return _puzzles(raw, moves, got[0], my_color, my_side, players.get(opp_side) or {}, stockfish)


def _uci_moves(raw: dict, limit: int = 30) -> Optional[List[str]]:
    board = chess.Board()
    out = []
    try:
        for san in (raw.get("moves") or "").split()[:limit]:
            mv = board.parse_san(san)
            out.append(mv.uci())
            board.push(mv)
    except ValueError:
        return None
    return out


def _san_label(board: chess.Board, move: chess.Move) -> str:
    n = board.fullmove_number
    return (f"{n}." if board.turn == chess.WHITE else f"{n}...") + board.san(move)


def analyse_game(raw: dict, username: str, trie, db, stockfish: Optional[str], think: float,
                 seed_weak_spots: bool) -> Optional[dict]:
    if raw.get("variant", "standard") != "standard" or raw.get("status") in SKIP_STATUSES:
        return None
    players = raw.get("players", {})
    wid = ((players.get("white") or {}).get("user") or {}).get("id", "")
    bid = ((players.get("black") or {}).get("user") or {}).get("id", "")
    me = username.lower()
    if wid == me:
        my_color, my_side, opp_side = chess.WHITE, "white", "black"
    elif bid == me:
        my_color, my_side, opp_side = chess.BLACK, "black", "white"
    else:
        return None
    opp = players.get(opp_side) or {}
    if "user" not in opp:  # vs Lichess AI / anonymous
        return None

    board = chess.Board()
    moves = []
    try:
        for san in (raw.get("moves") or "").split():
            mv = board.parse_san(san)
            moves.append(mv)
            board.push(mv)
    except ValueError:
        return None
    if len(moves) < 4:
        return None

    got = _lichess_evals(raw, len(moves))
    source = "lichess"
    if got is None:
        if not stockfish:
            return None
        got = _local_evals(moves, stockfish, think, my_color)
        source = "local"
    evals, best = got
    phases = stats.phases_for_moves(moves)
    sign = 1 if my_color == chess.WHITE else -1

    acc = stats.game_accuracy(evals, my_color, phases)
    errs = stats.errors_by_phase(evals, my_color, phases)
    ply12 = EVAL_MOVE * 2
    eval12 = round(sign * evals[ply12] / 100, 2) if len(evals) > ply12 else None
    try:
        _puzzles(raw, moves, evals, my_color, my_side, opp, stockfish)
    except Exception as e:
        print(f"[import] puzzles for {raw.get('id')} skipped: {e}")

    # book exit + weak spots
    exit_info = None
    b = chess.Board()
    node = trie
    side = my_side
    for i, mv in enumerate(moves):
        kids = (node or {}).get("children") or {}
        mover_is_me = (b.turn == my_color)
        if seed_weak_spots and mover_is_me and kids and i < len(evals) - 1:
            j = stats.judgment(sign * evals[i], sign * evals[i + 1])
            if j in ("mistake", "blunder") and best[i] and best[i] != mv.uci():
                try:
                    from chess_trainer.training import training_log
                    bm = chess.Move.from_uci(best[i])
                    training_log.record_miss(
                        [m.uci() for m in b.move_stack], side, [best[i]], mv.uci(),
                        _san_label(b, mv), j, raw.get("opening", {}).get("name"),
                        [_san_label(b, bm)] if bm in b.legal_moves else None)
                except Exception:
                    pass
        if exit_info is None:
            if not kids:
                exit_info = {"move": b.fullmove_number, "by": "book end", "at_book_end": True,
                             "eval": round(sign * evals[i] / 100, 2)}
            elif mv.uci() not in kids:
                exit_info = {"move": b.fullmove_number, "by": "you" if mover_is_me else "opponent",
                             "at_book_end": False, "eval": round(sign * evals[i + 1] / 100, 2)}
        node = kids.get(mv.uci()) if kids else None
        b.push(mv)
        if exit_info is not None and not seed_weak_spots:
            break

    winner = raw.get("winner")
    score = 0.5 if not winner else (1.0 if winner == my_side else 0.0)
    my_rating = (players.get(my_side) or {}).get("rating")
    opp_rating = opp.get("rating")
    expected = (round(stats.expected_score(my_rating, opp_rating), 3)
                if my_rating and opp_rating else None)
    opening = raw.get("opening") or {}
    name = opening.get("name") or "Unknown"
    return {
        "id": raw.get("id"),
        "url": f"https://lichess.org/{raw.get('id')}",
        "date": time.strftime("%Y-%m-%d", time.localtime((raw.get("createdAt") or 0) / 1000)),
        "created": raw.get("createdAt") or 0,
        "speed": raw.get("speed"),
        "site": raw.get("site") or "lichess",
        "color": my_side,
        "opponent": (opp.get("user") or {}).get("name"),
        "my_rating": my_rating,
        "opp_rating": opp_rating,
        "score": score,
        "expected": expected,
        "opening": name,
        "family": name.split(":")[0].strip(),
        "eco": opening.get("eco"),
        "plies": len(moves),
        "source": source,
        "accuracy": acc,
        "lichess_accuracy": ((players.get(my_side) or {}).get("analysis") or {}).get("accuracy"),
        "errors": errs,
        "eval12": eval12,
        "book_exit": exit_info,
        "moves": [m.uci() for m in moves[:30]],
        **game_details.build(raw, moves, evals, phases, my_color, _engine(stockfish) if stockfish else None,
                             _mistake_think()),
    }


# ---- the import job ------------------------------------------------------------------
def run_import() -> None:
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    username = (_env("LICHESS_USERNAME", "") or "").strip()
    if not username:
        raise RuntimeError("Set LICHESS_USERNAME in .env first.")
    token = os.getenv("LICHESS_BOT_TOKEN")
    bot_name = (os.getenv("LICHESS_BOT_NAME") or "").strip().lower()
    perf = _env("IMPORT_PERF", "blitz,rapid,classical").replace(" ", "")
    max_games = int(_env("IMPORT_MAX", "0") or 0)
    workers = max(1, int(_env("IMPORT_WORKERS", "3") or 3))
    think = float(_env("IMPORT_ANALYSIS_TIME", "0.05") or 0.05)
    seed = _on("IMPORT_WEAK_SPOTS")
    from chess_trainer.bot.trainer import STOCKFISH_PATH

    store = load_store()
    missing_moves = {gid for gid, g in store["games"].items() if "moves" not in g}
    STATE.update(stage="Downloading", done=0, total=0)
    print(f"[import] downloading {username}'s games ({perf or 'all speeds'})...")
    # Games imported by an older version lack their moves (needed for the prep
    # list): fetch everything once to fill them in - no re-analysis.
    since = 0 if missing_moves else store["newest"]
    raw_games = download(username, token, since, perf, max_games)
    if missing_moves:
        filled = 0
        for g in raw_games:
            if g.get("id") in missing_moves:
                mv = _uci_moves(g)
                if mv:
                    store["games"][g["id"]]["moves"] = mv
                    filled += 1
        _save_store(store)
        print(f"[import] filled in moves for {filled} earlier games")
    todo = []
    for g in raw_games:
        if g.get("id") in store["games"] or g.get("id") in store.get("excluded", []):
            continue
        ids = [((g.get("players", {}).get(c) or {}).get("user") or {}).get("id", "") for c in ("white", "black")]
        if bot_name and bot_name in ids:
            continue  # games against your own training bot are already in the bot report
        todo.append(g)
    print(f"[import] {len(raw_games)} downloaded, {len(todo)} new to analyse")
    STATE.update(stage="Analysing", done=0, total=len(todo))
    trie, db = book_mod._LOCAL_BOOK, book_mod.local_db

    def work(g):
        try:
            return analyse_game(g, username, trie, db, STOCKFISH_PATH, think, seed)
        except Exception as e:
            print(f"[import] game {g.get('id')} skipped: {e}")
            return None

    newest = store["newest"]
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, rec in enumerate(pool.map(work, todo), start=1):
                STATE["done"] = i
                if rec:
                    store["games"][rec["id"]] = rec
                    newest = max(newest, rec["created"])
                if i % 25 == 0:
                    store["newest"] = store["newest"]  # only advance once fully done
                    _save_store(store)
                    print(f"[import] {i}/{len(todo)} analysed")
    finally:
        close_engines()
    store["newest"] = newest
    _save_store(store)
    print(f"[import] done: {len(store['games'])} games in {STORE_FILE}")


def start(site: str = "lichess") -> str:
    """Run one import at a time (both sites write the same store)."""
    site = site if site in SITES or site == "catchup" else "lichess"
    with _lock:
        if STATE["running"]:
            return "Import Already Running."
        STATE.update(running=True, message=None, ok=None, site=site)

    def job():
        try:
            if site == "catchup":
                STATE.update(message=f"Catch-Up Finished. {run_catch_up()}", ok=True)
            elif site == "chesscom":
                from chess_trainer.review import chesscom_import
                note = chesscom_import.run_import()
                STATE.update(message=f"Chess.com Import Finished. {note}", ok=True)
            else:
                run_import()
                n = sum(1 for g in load_store()["games"].values() if site_of(g) == site)
                STATE.update(message=f"{SITES[site]} Import Finished: {n} {SITES[site]} Games.", ok=True)
        except Exception as e:
            STATE.update(message=f"{SITES.get(site, 'Catch-Up')} Import Failed: {e}", ok=False)
            print(f"[import] FAILED: {e}")
        finally:
            STATE.update(running=False, stage=None)

    threading.Thread(target=job, name=f"{site}-import", daemon=True).start()
    return "Import Started - This Page Refreshes With Progress."


# ---- report ------------------------------------------------------------------------
def list_games(opening: str = "", side: str = "", result: str = "", page: int = 1, per_page: int = 100,
               site: str = "") -> dict:
    games = sorted(load_store()["games"].values(), key=lambda g: -g.get("created", 0))
    families = sorted({g["family"] for g in games})
    if site in SITES:
        games = [g for g in games if site_of(g) == site]
    want = {"win": 1.0, "draw": 0.5, "loss": 0.0}.get(result)
    if opening:
        games = [g for g in games if g["family"] == opening]
    if side in ("white", "black"):
        games = [g for g in games if g["color"] == side]
    if want is not None:
        games = [g for g in games if g["score"] == want]
    total = len(games)
    pages = max(1, -(-total // per_page))
    page = max(1, min(page, pages))
    return {"games": games[(page - 1) * per_page: page * per_page], "total": total, "page": page,
            "pages": pages, "families": families}


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _perf_by_site(gs: List[dict]) -> Dict[str, dict]:
    """Performance and average rating per site: Lichess and Chess.com ratings are different scales."""
    out = {}
    for site in SITES:
        xs = [g for g in gs if site_of(g) == site]
        if xs:
            mine = [g["my_rating"] for g in xs if g.get("my_rating")]
            out[site] = {"perf": stats.performance_rating([g.get("opp_rating") for g in xs], [g["score"] for g in xs]),
                         "my_avg": round(sum(mine) / len(mine)) if mine else None, "games": len(xs)}
    return out


def build_report(min_games: int = 10, site: str = "") -> dict:
    """Per (opening family, colour). site "" = both sites; performance is then per site."""
    every = list(load_store()["games"].values())
    counts = {s: sum(1 for g in every if site_of(g) == s) for s in SITES}
    games = [g for g in every if site_of(g) == site] if site in SITES else every
    groups: Dict[tuple, List[dict]] = {}
    for g in games:
        groups.setdefault((g["family"], g["color"]), []).append(g)
    rows = []
    for (family, color), gs in groups.items():
        n = len(gs)
        exp = [g["expected"] for g in gs if g.get("expected") is not None]
        sc = [g["score"] for g in gs if g.get("expected") is not None]
        exits = [g["book_exit"] for g in gs if g.get("book_exit")]
        real_exits = [e for e in exits if not e.get("at_book_end")]
        sites_here = {site_of(g) for g in gs}
        rows.append({
            # one number only when every game is from one site (ratings aren't comparable across sites)
            "perf": (stats.performance_rating([g.get("opp_rating") for g in gs], [g["score"] for g in gs])
                     if len(sites_here) == 1 else None),
            "mixed": len(sites_here) > 1,
            # performance on each site's own scale, with the games behind it
            "perf_site": {s: {"perf": stats.performance_rating([g.get("opp_rating") for g in xs], [g["score"] for g in xs]),
                              "games": len(xs)}
                          for s in SITES for xs in [[g for g in gs if site_of(g) == s]] if xs},
            "avg_opp": round(sum(g["opp_rating"] for g in gs if g.get("opp_rating")) /
                             max(1, sum(1 for g in gs if g.get("opp_rating")))) if any(g.get("opp_rating") for g in gs) else None,
            "family": family, "color": color, "games": n,
            "w": sum(1 for g in gs if g["score"] == 1), "d": sum(1 for g in gs if g["score"] == 0.5),
            "l": sum(1 for g in gs if g["score"] == 0),
            "score_pct": round(100 * sum(sc) / len(sc)) if sc else None,
            "expected_pct": round(100 * sum(exp) / len(exp)) if exp else None,
            "score_diff": round(sum(sc) - sum(exp), 1) if exp else None,
            "eval12": _avg([g.get("eval12") for g in gs]),
            "exit_move": _avg([e["move"] for e in exits]),
            "exit_by_you": (round(100 * sum(1 for e in real_exits if e["by"] == "you") / len(real_exits))
                            if real_exits else None),
            "exit_eval": _avg([e.get("eval") for e in real_exits]),
            "err": {p: _avg([g["errors"][p] for g in gs]) for p in stats.PHASES + ("total",)},
            "acc": {p: _avg([g["accuracy"].get(p) for g in gs]) for p in stats.PHASES + ("total",)},
            "small": n < min_games,
        })
    rows.sort(key=lambda r: (-r["games"]))
    recent = sorted(games, key=lambda g: -g.get("created", 0))[:20]
    return {
        "perf_by_site": _perf_by_site(games), "site": site if site in SITES else "", "site_counts": counts,
        "total_all": len(every),
        "rows": rows, "recent": recent, "count": len(games),
        "lichess_analysed": sum(1 for g in games if g.get("source") == "lichess"),
        "stockfish_analysed": sum(1 for g in games if g.get("source") != "lichess"),
        "min_games": min_games, "state": dict(STATE),
    }
