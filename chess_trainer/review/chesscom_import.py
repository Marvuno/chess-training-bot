"""Import your Chess.com games into the same store as your Lichess games.

Chess.com's public API (no key): a list of monthly archives, then one request
per month, sent one at a time (parallel requests get "429 Too Many Requests").
Chess.com refreshes it at most every 12-24 hours, so a game you just played may
only appear the next day.

Each Chess.com game is converted to the shape of a Lichess export game and goes
through the same ``lichess_import.analyse_game``: your Stockfish analyses it
(Chess.com gives no per-move evals), accuracy by phase uses the Lichess method,
the opening is named from the moves with the Lichess names in your opening book
(so "Italian Game" from either site is one opening), and expected score uses
the Elo formula on the Chess.com ratings of that game.

Records get ``site: "chesscom"``, id ``cc<chess.com game id>``, the Chess.com
URL, and the full game (``all_moves``, ``clocks``) because Game Review can't
fetch Chess.com games later. Ratings stay on the Chess.com scale, so
performance and average ratings are shown per site, never mixed.

.env: CHESSCOM_USERNAME (required for this importer). IMPORT_PERF, IMPORT_MAX,
IMPORT_WORKERS, IMPORT_ANALYSIS_TIME, IMPORT_WEAK_SPOTS and PUZZLES apply as for
Lichess. Chess.com has no "classical": its rapid counts as rapid. Daily games
are only imported if IMPORT_PERF contains "daily" or "correspondence".
"""
from __future__ import annotations

import io
import os
import re
import time
from calendar import timegm
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

import chess
import chess.pgn
import requests

from chess_trainer.review import lichess_import as li

ARCHIVES_URL = "https://api.chess.com/pub/player/{user}/games/archives"
HEADERS = {"User-Agent": "chess-training-bot (personal training app; github.com/Marvuno/chess-training-bot)",
           "Accept": "application/json"}
WIN = {"win"}
DRAWS = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}
_CLK = re.compile(r"\[%clk\s+(\d+):(\d+):(\d+(?:\.\d+)?)\]")


def game_id(url: str) -> str:
    return "cc" + (url or "").rstrip("/").split("/")[-1]


def _get(url: str, tries: int = 3):
    for i in range(tries):
        r = requests.get(url, headers=HEADERS, timeout=60)
        if r.status_code == 429:  # too many requests: wait and retry
            time.sleep(5 * (i + 1))
            continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Chess.com is rate-limiting - wait a minute and try again.")


def _speed(g: dict) -> str:
    tc = g.get("time_class")
    if tc:
        return tc
    ctrl = g.get("time_control") or ""
    if "/" in ctrl:
        return "daily"
    try:
        base, _, inc = ctrl.partition("+")
        total = int(base) + 40 * int(inc or 0)
    except ValueError:
        return "rapid"
    return "bullet" if total < 180 else "blitz" if total < 600 else "rapid"


def _wanted_speeds(perf: str) -> set:
    want = {p.strip().lower() for p in (perf or "").split(",") if p.strip()}
    if not want:
        return {"bullet", "blitz", "rapid", "daily"}
    out = want & {"bullet", "blitz", "rapid"}
    if "classical" in want:
        out.add("rapid")  # Chess.com's longest live class
    if want & {"daily", "correspondence"}:
        out.add("daily")
    return out


def download(username: str, store: dict, perf: str, max_games: int, counts: dict) -> List[dict]:
    """Games from every month not yet complete. A month is complete only once every
    wanted game in it is imported (or skipped for a recorded reason), so an import
    that stopped part-way picks up the rest next time. ``counts`` gets a breakdown."""
    data = _get(ARCHIVES_URL.format(user=username.lower()))
    if data is None:
        raise RuntimeError(f"Chess.com user '{username}' not found.")
    archives = data.get("archives") or []
    complete = set(store.get("cc_months_complete", []))
    todo = [u for u in archives if u not in complete or u == archives[-1]]
    speeds = _wanted_speeds(perf)
    games: List[dict] = []
    li.STATE.update(stage="Downloading From Chess.com")
    for i, url in enumerate(todo, start=1):
        month = _get(url) or {}
        for g in month.get("games") or []:
            counts["downloaded"] = counts.get("downloaded", 0) + 1
            if g.get("rules", "chess") != "chess":
                counts["variant"] = counts.get("variant", 0) + 1
                continue
            if g.get("rated") is False:
                counts["unrated"] = counts.get("unrated", 0) + 1
                continue
            sp = _speed(g)
            if sp not in speeds:
                counts[sp] = counts.get(sp, 0) + 1
                continue
            g["_month"] = url
            games.append(g)
        li.STATE["total"] = len(games)
        print(f"[chess.com] month {i}/{len(todo)}: {len(games)} games to check so far")
    if max_games > 0:
        games = sorted(games, key=lambda g: g.get("end_time") or 0)[-max_games:]
    return games


def _clocks(pgn_text: str) -> List[int]:
    """Centiseconds left after each ply, from the PGN's [%clk h:mm:ss.s] comments."""
    out = []
    for h, m, s in _CLK.findall(pgn_text or ""):
        out.append(int(round((int(h) * 3600 + int(m) * 60 + float(s)) * 100)))
    return out


def _opening_name(trie, ucis: List[str], eco_url: str) -> str:
    """Deepest Lichess opening name in the book along the game's moves; else from Chess.com's ECO URL."""
    name = None
    node = trie
    for u in ucis[:30]:
        node = ((node or {}).get("children") or {}).get(u)
        if not node:
            break
        if node.get("opening_name"):
            name = node["opening_name"]
    if name:
        return name
    slug = (eco_url or "").rstrip("/").split("/")[-1]
    slug = re.split(r"-\d", slug)[0]  # chess.com appends the moves ("...-3.Bc4")
    return slug.replace("-", " ").strip() or "Unknown"


def to_raw(g: dict, trie) -> Optional[dict]:
    """A Chess.com game in the shape of a Lichess export game (for analyse_game)."""
    pgn_text = g.get("pgn") or ""
    game = chess.pgn.read_game(io.StringIO(pgn_text))
    if game is None:
        return None
    board = game.board()
    if board.fen() != chess.STARTING_FEN:
        return None
    sans, ucis = [], []
    for mv in game.mainline_moves():
        sans.append(board.san(mv))
        ucis.append(mv.uci())
        board.push(mv)
    w, b = g.get("white") or {}, g.get("black") or {}
    if w.get("result") in WIN:
        winner = "white"
    elif b.get("result") in WIN:
        winner = "black"
    elif w.get("result") in DRAWS:
        winner = None
    else:
        return None
    loser = (b if winner == "white" else w).get("result") if winner else None
    status = {"checkmated": "mate", "resigned": "resign", "timeout": "outoftime",
              "abandoned": "timeout"}.get(loser, "draw" if winner is None else "finished")
    h = game.headers
    try:  # start time (UTC) from the PGN, else the end time
        start = timegm(time.strptime(f"{h.get('UTCDate')} {h.get('UTCTime')}", "%Y.%m.%d %H:%M:%S"))
    except (TypeError, ValueError):
        start = g.get("end_time") or 0
    ctrl = g.get("time_control") or ""
    base, _, inc = ctrl.partition("+")
    gid = game_id(g.get("url"))
    return {
        "id": gid, "variant": "standard", "status": status, "speed": _speed(g),
        "createdAt": int(start) * 1000, "winner": winner, "moves": " ".join(sans),
        "players": {c: {"user": {"id": (p.get("username") or "").lower(), "name": p.get("username")},
                        "rating": p.get("rating")} for c, p in (("white", w), ("black", b))},
        "clocks": _clocks(pgn_text),
        "clock": {"initial": int(base) if base.isdigit() else None, "increment": int(inc) if inc.isdigit() else 0},
        "opening": {"name": _opening_name(trie, ucis, g.get("eco") or h.get("ECOUrl", "")), "eco": h.get("ECO")},
        "url": g.get("url"), "site": "chesscom", "ucis": ucis,
        "site_accuracy": (g.get("accuracies") or {}),
    }


def run_import() -> str:
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    from chess_trainer.bot.trainer import STOCKFISH_PATH
    username = (os.getenv("CHESSCOM_USERNAME") or "").strip()
    if not username:
        raise RuntimeError("Set CHESSCOM_USERNAME in .env first.")
    if not STOCKFISH_PATH:
        raise RuntimeError("Stockfish not found - it's needed to analyse Chess.com games.")
    perf = li._env("IMPORT_PERF", "blitz,rapid,classical").replace(" ", "")
    max_games = int(li._env("IMPORT_MAX", "0") or 0)
    workers = max(1, int(li._env("IMPORT_WORKERS", "3") or 3))
    think = float(li._env("IMPORT_ANALYSIS_TIME", "0.05") or 0.05)
    seed = li._on("IMPORT_WEAK_SPOTS")

    store = li.load_store()
    skipped = store.setdefault("cc_skipped", {})   # game id -> reason (not retried)
    print(f"[chess.com] downloading {username}'s games...")
    counts: dict = {}
    games = download(username, store, perf, max_games, counts)
    trie = book_mod._LOCAL_BOOK
    raws = []
    months: dict = {}
    for g in games:
        gid = game_id(g.get("url"))
        months.setdefault(g.get("_month"), []).append(gid)
        if gid in store["games"] or gid in store.get("excluded", []) or gid in skipped:
            continue
        raw = to_raw(g, trie)
        if raw:
            raws.append(raw)
        else:
            skipped[gid] = "unreadable game or unknown result"
    print(f"[chess.com] {counts.get('downloaded', 0)} downloaded, {len(games)} in your speeds, {len(raws)} new to analyse")
    li.STATE.update(stage="Analysing Chess.com Games", done=0, total=len(raws))

    def work(raw):
        try:
            rec = li.analyse_game(raw, username, trie, None, STOCKFISH_PATH, think, seed)
        except Exception as e:
            print(f"[chess.com] game {raw.get('id')} skipped: {e}")
            return None
        if rec is None:
            skipped[raw["id"]] = "not your game, too short, or analysis failed"
        if rec:
            me = rec["color"]
            rec.update(site="chesscom", url=raw["url"], all_moves=raw["ucis"], clocks=raw["clocks"],
                       clock_initial=raw["clock"]["initial"], clock_increment=raw["clock"]["increment"],
                       site_accuracy=(raw.get("site_accuracy") or {}).get(me), lichess_accuracy=None)
        return rec

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, rec in enumerate(pool.map(work, raws), start=1):
                li.STATE["done"] = i
                if rec:
                    store["games"][rec["id"]] = rec
                if i % 25 == 0:
                    li._save_store(store)
                    print(f"[chess.com] {i}/{len(raws)} analysed")
    finally:
        li.close_engines()
    # a month is complete when every wanted game in it is imported or skipped (the newest month never is)
    done = set(store.get("cc_months_complete", []))
    newest = max(months) if months else None
    for url, ids in months.items():
        if url != newest and all(i in store["games"] or i in skipped or i in store.get("excluded", []) for i in ids):
            done.add(url)
    store["cc_months_complete"] = sorted(done)
    store.pop("cc_months_done", None)  # older versions marked months done too early
    li._save_store(store)
    total = sum(1 for g in store["games"].values() if g.get("site") == "chesscom")
    left_out = ", ".join(f"{v} {k.title()}" for k, v in counts.items()
                         if k not in ("downloaded",) and v) or "None"
    note = (f"{total} Chess.com Games in Your Records. This Run: {counts.get('downloaded', 0)} Downloaded, "
            f"{len(games)} in Your Speeds, {len(raws)} New. Left Out: {left_out}"
            + (f"; {len(skipped)} Couldn't Be Read (See the Console)" if skipped else "") + ".")
    print(f"[chess.com] {note}")
    return note
