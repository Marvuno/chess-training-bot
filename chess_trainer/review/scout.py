"""Competitor Analysis: scout another player's public games for weak openings and habits.

A *player profile* groups the accounts you say belong to one person (Lichess
and/or Chess.com; neither site can tell). Each account is checked when added:
not found -> refused; closed / terms-of-service flag -> kept with a warning.

Both modes read ALL of the player's games (in the chosen speeds); they differ
only in how deeply each game is analysed (one job at a time, in the background):
  quick  no engine: moves, results, clocks, plus Lichess's own evals for games
         the player had analysed there.
  deep   your Stockfish analyses every game (IMPORT_WORKERS engines,
         IMPORT_ANALYSIS_TIME per position), adding accuracy and errors by phase
         for both players, conversion of winning positions, time-trouble errors
         and the position types they misplay. Games already deep-analysed in an
         earlier scout are kept, so a repeat Deep Scout only analyses new games.
Optional limits (0 = no limit, the default): SCOUT_QUICK_GAMES, SCOUT_DEEP_MAX
(games per account, newest first), SCOUT_DEEP_MONTHS (months back).

Ratings from the two sites are different scales, so results are measured as
score vs expected per game (Elo formula on that game's ratings).
Everything is stored in data/scouting.json, separate from your own games.
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

import chess
import requests

from chess_trainer.config import data_path
from chess_trainer.review import analysis_stats as stats
from chess_trainer.review import lichess_import as li

SCOUT_FILE = data_path("scouting.json")
SITES = {"lichess": "Lichess", "chesscom": "Chess.com"}
DEFAULT_SPEEDS = "blitz,rapid,classical"
MIN_GAMES = 8         # an opening needs this many games to be called weak/strong
SOLID_GAMES = 20      # below this a finding is marked "low confidence"
TREE_PLIES = 30       # moves stored per game (opening tree + rehearsal)
DECISIVE_LOSS = {"mate", "resign", "outoftime", "timeout"}

STATE = {"running": False, "pid": None, "mode": None, "stage": None, "done": 0, "total": 0,
         "message": None, "ok": None}
_lock = threading.Lock()
_file_lock = threading.Lock()


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name) or default)
    except ValueError:
        return default


# ---- storage ------------------------------------------------------------------------
def load() -> dict:
    try:
        with open(SCOUT_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("profiles", {})
    data.setdefault("pending", {})
    return data


def _save(data: dict) -> None:
    with _file_lock:
        tmp = SCOUT_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, SCOUT_FILE)


def profiles() -> List[dict]:
    out = []
    for p in load()["profiles"].values():
        out.append({k: v for k, v in p.items() if k != "games"} | {"n_games": len(p.get("games", {}))})
    return sorted(out, key=lambda p: -(p.get("updated") or p.get("created") or 0))


def get(pid: str) -> Optional[dict]:
    return load()["profiles"].get(pid)


# ---- checking accounts ------------------------------------------------------------------
def check_account(site: str, username: str) -> dict:
    """{"site", "username", "exists": True/False/None, "status", "note"}. None = couldn't check."""
    username = (username or "").strip()
    out = {"site": site, "username": username, "exists": None, "status": None, "note": ""}
    if not username:
        out.update(exists=False, note="No Username Given")
        return out
    try:
        if site == "lichess":
            r = requests.get(f"https://lichess.org/api/user/{username}", timeout=15,
                             headers={"Accept": "application/json"})
            if r.status_code == 404:
                out.update(exists=False, note="No Lichess Account With This Username")
                return out
            r.raise_for_status()
            d = r.json()
            out["username"] = d.get("username") or username
            if d.get("disabled"):
                out.update(exists=True, status="closed", note="Account Closed - Few or No Games May Be Available")
            elif d.get("tosViolation"):
                out.update(exists=True, status="tos_violation", note="Marked by Lichess for a Terms of Service Violation")
            else:
                out.update(exists=True, status="active")
        else:
            from chess_trainer.review.chesscom_import import HEADERS
            r = requests.get(f"https://api.chess.com/pub/player/{username.lower()}", timeout=15, headers=HEADERS)
            if r.status_code in (404, 410):
                out.update(exists=False, note="No Chess.com Account With This Username")
                return out
            r.raise_for_status()
            d = r.json()
            out["username"] = d.get("username") or username
            st = d.get("status") or "active"
            out["status"] = st
            out["exists"] = True
            if st == "closed:fair_play_violations":
                out["note"] = "Closed by Chess.com for Fair Play Violations"
            elif st.startswith("closed"):
                out["note"] = "Account Closed - Few or No Games May Be Available"
    except (requests.RequestException, ValueError) as e:
        out["note"] = f"Couldn't Check Right Now ({type(e).__name__})"
    return out


def create(name: str, accounts: List[dict], speeds: str = DEFAULT_SPEEDS) -> dict:
    """Check every account; refuse the whole profile if any account doesn't exist.
    Returns {"ok", "pid", "checks"}."""
    checks = [check_account(a.get("site"), a.get("username")) for a in accounts
              if a.get("site") in SITES and (a.get("username") or "").strip()]
    if not checks:
        return {"ok": False, "checks": [], "error": "Add at Least One Account."}
    bad = [c for c in checks if c["exists"] is False]
    if bad:
        return {"ok": False, "checks": checks,
                "error": "; ".join(f"{SITES[c['site']]} '{c['username']}': {c['note']}" for c in bad)}
    pid = uuid.uuid4().hex[:10]
    data = load()
    data["profiles"][pid] = {"id": pid, "name": (name or "").strip() or checks[0]["username"],
                             "accounts": checks, "speeds": speeds or DEFAULT_SPEEDS,
                             "created": int(time.time()), "updated": None, "mode": None, "games": {}}
    _save(data)
    return {"ok": True, "pid": pid, "checks": checks}


def add_account(pid: str, site: str, username: str) -> dict:
    c = check_account(site, username)
    if c["exists"] is False:
        return {"ok": False, "error": f"{SITES.get(site, site)} '{username}': {c['note']}", "check": c}
    data = load()
    p = data["profiles"].get(pid)
    if not p:
        return {"ok": False, "error": "Player Not Found."}
    if any(a["site"] == site and a["username"].lower() == c["username"].lower() for a in p["accounts"]):
        return {"ok": False, "error": "That Account Is Already Linked."}
    p["accounts"].append(c)
    _save(data)
    return {"ok": True, "check": c}


def remove_account(pid: str, site: str, username: str) -> None:
    data = load()
    p = data["profiles"].get(pid)
    if p:
        p["accounts"] = [a for a in p["accounts"] if not (a["site"] == site and a["username"] == username)]
        p["games"] = {k: g for k, g in p["games"].items()
                      if not (g["site"] == site and g["account"].lower() == username.lower())}
        _save(data)


def delete(pid: str) -> None:
    data = load()
    data["profiles"].pop(pid, None)
    _save(data)


# ---- downloading ------------------------------------------------------------------------
def _limits(mode: str):
    """(max games per account, months back); 0 = no limit."""
    if mode == "quick":
        return _int_env("SCOUT_QUICK_GAMES", 0), 0
    return _int_env("SCOUT_DEEP_MAX", 0), _int_env("SCOUT_DEEP_MONTHS", 0)


def _lichess_raws(username: str, mode: str, speeds: str) -> List[dict]:
    token = os.getenv("LICHESS_BOT_TOKEN")
    cap, months = _limits(mode)
    since = int((time.time() - months * 30.5 * 86400) * 1000) if months else 0
    return li.download(username, token, since, speeds, cap)


def _chesscom_raws(username: str, mode: str, speeds: str, trie) -> List[dict]:
    from chess_trainer.review import chesscom_import as cc
    data = cc._get(cc.ARCHIVES_URL.format(user=username.lower()))
    if data is None:
        raise RuntimeError(f"Chess.com user '{username}' not found.")
    archives = list(reversed(data.get("archives") or []))  # newest first
    want = cc._wanted_speeds(speeds)
    cap, months = _limits(mode)
    oldest = time.gmtime(time.time() - months * 30.5 * 86400) if months else None
    out: List[dict] = []
    for url in archives:
        try:
            y, m = int(url.rstrip("/").split("/")[-2]), int(url.rstrip("/").split("/")[-1])
        except ValueError:
            continue
        if oldest and (y, m) < (oldest.tm_year, oldest.tm_mon):
            break
        month = cc._get(url) or {}
        games = sorted(month.get("games") or [], key=lambda g: -(g.get("end_time") or 0))
        for g in games:
            if g.get("rules", "chess") != "chess" or g.get("rated") is False or cc._speed(g) not in want:
                continue
            raw = cc.to_raw(g, trie)
            if raw:
                out.append(raw)
        STATE["total"] = len(out)
        if cap and len(out) >= cap:
            break
    return out[:cap] if cap else out


# ---- one game -----------------------------------------------------------------------------
def _parse(raw: dict) -> Optional[List[chess.Move]]:
    board = chess.Board()
    moves = []
    try:
        for san in (raw.get("moves") or "").split():
            mv = board.parse_san(san)
            moves.append(mv)
            board.push(mv)
    except ValueError:
        return None
    return moves


def record(raw: dict, site: str, account: str, deep: bool, trie, db, think: float = 0.05,
           stockfish: Optional[str] = None) -> Optional[dict]:
    """The scouted player's view of one game."""
    if raw.get("variant", "standard") != "standard" or raw.get("status") in li.SKIP_STATUSES:
        return None
    players = raw.get("players") or {}
    me = account.lower()
    ids = {c: ((players.get(c) or {}).get("user") or {}).get("id", "") for c in ("white", "black")}
    if ids["white"] == me:
        color, side, opp_side = chess.WHITE, "white", "black"
    elif ids["black"] == me:
        color, side, opp_side = chess.BLACK, "black", "white"
    else:
        return None
    opp = players.get(opp_side) or {}
    if "user" not in opp:
        return None
    moves = _parse(raw)
    if not moves or len(moves) < 4:
        return None
    winner = raw.get("winner")
    score = 0.5 if not winner else (1.0 if winner == side else 0.0)
    rating, opp_rating = (players.get(side) or {}).get("rating"), opp.get("rating")
    ucis = [m.uci() for m in moves]
    name = (raw.get("opening") or {}).get("name")
    if not name:  # name it from the moves, with the Lichess names in your book
        from chess_trainer.review.chesscom_import import _opening_name
        name = _opening_name(trie or {}, ucis, "")
    clocks = raw.get("clocks") or []
    initial = (raw.get("clock") or {}).get("initial")
    my_clocks = clocks[0 if color == chess.WHITE else 1::2]  # centiseconds after each of their moves
    low_end = bool(my_clocks and initial and my_clocks[-1] < max(1500, initial * 10))  # <10% or <15 s
    exit_info = stats.book_exit(ucis, trie, db or True, color) if trie is not None else None
    rec = {
        "key": f"{site}:{raw.get('id')}", "id": raw.get("id"), "site": site, "account": account,
        "url": raw.get("url") or f"https://lichess.org/{raw.get('id')}",
        "created": raw.get("createdAt") or 0, "speed": raw.get("speed"), "color": side,
        "opponent": (opp.get("user") or {}).get("name"), "rating": rating, "opp_rating": opp_rating,
        "score": score, "expected": (round(stats.expected_score(rating, opp_rating), 3) if rating and opp_rating else None),
        "status": raw.get("status"), "plies": len(moves), "moves": ucis[:TREE_PLIES],
        "opening": name, "family": name.split(":")[0].strip(),
        "book_exit": ({"move": exit_info["move"], "by": exit_info["by"]} if exit_info else None),
        "low_clock_end": low_end, "analysed": None, "deep": False,
    }

    got = li._lichess_evals(raw, len(moves))
    if got is None and deep and stockfish:
        got = li._local_evals(moves, stockfish, think, color)
        rec["analysed"] = "stockfish"
    elif got is not None:
        rec["analysed"] = "lichess"
    if got is None:
        return rec
    evals = got[0]
    phases = stats.phases_for_moves(moves)
    opp_color = not color
    rec["acc"] = stats.game_accuracy(evals, color, phases)
    rec["opp_acc"] = stats.game_accuracy(evals, opp_color, phases)
    rec["err"] = stats.errors_by_phase(evals, color, phases)
    rec["opp_err"] = stats.errors_by_phase(evals, opp_color, phases)
    sign = 1 if color == chess.WHITE else -1
    pov = [sign * e for e in evals]
    rec["had_win"] = any(v >= 300 for v in pov[:-1])
    rec["had_loss"] = any(v <= -300 for v in pov[:-1])
    # errors made with little time left (their clock before the move < 10% or < 15 s)
    tt_moves = tt_err = 0
    if my_clocks and initial:
        for k, i in enumerate(range(0 if color == chess.WHITE else 1, len(moves), 2)):
            before = my_clocks[k - 1] if k > 0 else initial * 100
            if before < max(1500, initial * 10) and i + 1 < len(pov):
                tt_moves += 1
                if stats.judgment(pov[i], pov[i + 1]) in ("mistake", "blunder"):
                    tt_err += 1
    rec["tt_moves"], rec["tt_err"] = tt_moves, tt_err
    if deep:
        from chess_trainer.review import position_insight as pi
        by_type: Dict[str, List[int]] = defaultdict(lambda: [0, 0])  # type -> [moves, errors]
        b = chess.Board()
        for i, mv in enumerate(moves):
            if b.turn == color and i >= 16 and i + 1 < len(pov):
                try:
                    types = pi.diagnose(b, color)["types"]
                except Exception:
                    types = []
                bad = stats.judgment(pov[i], pov[i + 1]) in ("mistake", "blunder")
                for t in types:
                    t = t.replace("your ", "their ").replace("Your ", "Their ")  # labels are from the scouted player's side
                    by_type[t][0] += 1
                    by_type[t][1] += int(bad)
            b.push(mv)
        rec["types"] = dict(by_type)
        rec["deep"] = True
    return rec


# ---- the job ---------------------------------------------------------------------------------
def start(pid: str, mode: str) -> str:
    mode = "deep" if mode == "deep" else "quick"
    if not get(pid):
        return "Player Not Found."
    with _lock:
        if STATE["running"]:
            return "A Scout Is Already Running."
        STATE.update(running=True, pid=pid, mode=mode, stage="Starting", done=0, total=0, message=None, ok=None)

    def job():
        try:
            n = run(pid, mode)
            STATE.update(message=f"{'Deep' if mode == 'deep' else 'Quick'} Scout Finished: {n} Games.", ok=True)
        except Exception as e:
            STATE.update(message=f"Scout Failed: {e}", ok=False)
            print(f"[scout] FAILED: {e}")
        finally:
            STATE.update(running=False, stage=None)

    threading.Thread(target=job, name="scout", daemon=True).start()
    return "Scout Started."


def run(pid: str, mode: str) -> int:
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    from chess_trainer.bot.trainer import STOCKFISH_PATH
    p = get(pid)
    if not p:
        raise RuntimeError("Player not found.")
    deep = mode == "deep"
    if deep and not STOCKFISH_PATH:
        raise RuntimeError("Stockfish not found - it's needed for a Deep Scout.")
    trie, db = book_mod._LOCAL_BOOK, book_mod.local_db
    speeds = p.get("speeds") or DEFAULT_SPEEDS
    raws = []
    for a in p["accounts"]:
        STATE.update(stage=f"Downloading {SITES[a['site']]}: {a['username']}")
        try:
            got = (_lichess_raws(a["username"], mode, speeds) if a["site"] == "lichess"
                   else _chesscom_raws(a["username"], mode, speeds, trie))
        except RuntimeError as e:
            print(f"[scout] {a['site']} {a['username']}: {e}")
            got = []
        for r in got:
            r.setdefault("url", None)
            raws.append((a["site"], a["username"], r))
    workers = max(1, _int_env("IMPORT_WORKERS", 3))
    think = float(os.getenv("IMPORT_ANALYSIS_TIME") or 0.05)
    old = p.get("games", {})
    games = {}
    todo = []
    for item in raws:  # keep games already deep-analysed; analyse only the rest
        key = f"{item[0]}:{item[2].get('id')}"
        if key in old and old[key].get("deep"):
            games[key] = old[key]
        else:
            todo.append(item)
    raws = todo
    STATE.update(stage="Analysing" if deep else "Reading Games", done=0, total=len(raws))

    def work(item):
        site, account, raw = item
        try:
            return record(raw, site, account, deep, trie, db, think, STOCKFISH_PATH)
        except Exception as e:
            print(f"[scout] game {raw.get('id')} skipped: {e}")
            return None

    try:
        if deep:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for i, rec in enumerate(pool.map(work, raws), start=1):
                    STATE["done"] = i
                    if rec:
                        games[rec["key"]] = rec
        else:
            for i, item in enumerate(raws, start=1):
                rec = work(item)
                STATE["done"] = i
                if rec:
                    games[rec["key"]] = rec
    finally:
        li.close_engines()
    data = load()
    prof = data["profiles"].get(pid)
    if prof is None:
        return 0
    for key, g in prof.get("games", {}).items():  # games no longer downloaded (e.g. a narrower speed choice) are dropped;
        if key in games and g.get("deep") and not games[key].get("deep"):  # never lose deep analysis to a quick scout
            games[key] = g
    prof["games"] = games
    prof.update(mode=mode, updated=int(time.time()))
    _save(data)
    return len(games)


# ---- the report ---------------------------------------------------------------------------------
def _pp(gs: List[dict]) -> Optional[float]:
    xs = [g for g in gs if g.get("expected") is not None]
    if not xs:
        return None
    return round(100 * (sum(g["score"] for g in xs) - sum(g["expected"] for g in xs)) / len(xs), 1)


def _points(gs: List[dict]) -> float:
    xs = [g for g in gs if g.get("expected") is not None]
    return round(sum(g["score"] for g in xs) - sum(g["expected"] for g in xs), 1)


def _avg(xs) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _san_path(ucis: List[str]) -> str:
    b = chess.Board()
    out = []
    for i, u in enumerate(ucis):
        mv = chess.Move.from_uci(u)
        san = b.san(mv)
        out.append(f"{i // 2 + 1}. {san}" if i % 2 == 0 else san)
        b.push(mv)
    return " ".join(out)


def _branch(gs: List[dict], prefix: List[str]) -> List[dict]:
    """Their choices (or the replies they faced) right after ``prefix``."""
    n = len(prefix)
    by: Dict[str, List[dict]] = defaultdict(list)
    for g in gs:
        m = g.get("moves") or []
        if len(m) > n and m[:n] == prefix:
            by[m[n]].append(g)
    total = sum(len(v) for v in by.values()) or 1
    rows = []
    for u, xs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        rows.append({"uci": u, "line": _san_path(prefix + [u]), "games": len(xs), "share": round(100 * len(xs) / total),
                     "pp": _pp(xs), "low": len(xs) < SOLID_GAMES})
    return rows


# ---- move-order planning ---------------------------------------------------------------------
PLAN_PLIES = 12       # look 6 moves deep
PLAN_MIN = 10         # a move of yours needs this many games behind it to be suggested
PLAN_REPLY_MIN = 3    # his replies with fewer games count as "other" (their result = the position's)
PLAN_SHRINK = 30      # pull small samples toward the position before them (games' worth)


def _plan_tree(gs: List[dict]):
    """{moves tuple: [games, sum of (score - expected), Counter(opening)]} and children, from his point of view."""
    stats: Dict[tuple, list] = {}
    kids: Dict[tuple, set] = defaultdict(set)
    for g in gs:
        if g.get("expected") is None:
            continue
        d = g["score"] - g["expected"]
        m = tuple((g.get("moves") or [])[:PLAN_PLIES])
        for k in range(len(m) + 1):
            key = m[:k]
            st = stats.setdefault(key, [0, 0.0, Counter()])
            st[0] += 1
            st[1] += d
            st[2][g["opening"]] += 1
            if k < len(m):
                kids[key].add(m[k])
    return stats, kids


def _plans(gs: List[dict], you_white: bool) -> List[dict]:
    """Move orders for you that lead him into his worst results, given how he usually replies.

    His side is modelled by how often he chose each reply; your side picks the move that
    minimises his expected score vs expected. Small samples are shrunk toward the position
    before them, so one lucky 5-game line doesn't win. Values are his score vs expected
    (negative = good for you)."""
    stats, kids = _plan_tree(gs)
    if () not in stats or stats[()][0] < PLAN_MIN:
        return []
    memo: Dict[tuple, tuple] = {}

    def est(key, parent):
        n, s_, _ = stats[key]
        return (s_ + PLAN_SHRINK * parent) / (n + PLAN_SHRINK)

    def your_turn(key) -> bool:
        return (len(key) % 2 == 0) == you_white

    def value(key, parent) -> tuple:
        """(his expected score vs expected from here, your best move or None)."""
        if key in memo:
            return memo[key]
        e = est(key, parent)
        out = (e, None)
        if len(key) < PLAN_PLIES:
            ch = [(u, stats[key + (u,)][0]) for u in kids.get(key, ())]
            if your_turn(key):
                opts = {u: value(key + (u,), e)[0] for u, n in ch if n >= PLAN_MIN}
                if opts:
                    best = min(opts, key=opts.get)
                    out = (opts[best], best)
            else:
                n = stats[key][0]
                acc = covered = 0
                for u, nc in ch:
                    if nc >= PLAN_REPLY_MIN:
                        acc += nc * value(key + (u,), e)[0]
                        covered += nc
                out = ((acc + (n - covered) * e) / n, None)
        memo[key] = out
        return out

    root_est = stats[()][1] / stats[()][0]
    value((), root_est)

    def walk(start: tuple, forced: Optional[dict] = None) -> dict:
        """Follow your best moves (or ``forced`` ones) and his most likely replies."""
        key, steps, reach = start, [], 1.0
        while len(key) < PLAN_PLIES:
            ch = sorted(((u, stats[key + (u,)][0]) for u in kids.get(key, ())), key=lambda x: -x[1])
            if your_turn(key):
                u = (forced or {}).get(key) or memo.get(key, (0, None))[1]
                if not u:
                    break
                steps.append({"uci": u, "you": True})
            else:
                n = stats[key][0]
                ch = [(u, c) for u, c in ch if c >= PLAN_REPLY_MIN]
                if not ch:
                    break
                u, c = ch[0]
                if c / n < 0.3 or c < PLAN_MIN:  # no clear main reply, or too few games beyond: stop here
                    break
                alts = [{"uci": a, "share": round(100 * ca / n), "pp": round(100 * memo.get(key + (a,), (est(key + (a,), 0),))[0], 1),
                         "games": ca} for a, ca in ch[1:4]]
                steps.append({"uci": u, "you": False, "share": round(100 * c / n), "alts": alts, "key": key})
                reach *= c / n
            key = key + (u,)
        return {"key": key, "steps": steps, "reach": reach}

    def describe(plan: dict, start_value: float) -> dict:
        key = plan["key"]
        n, s_, ops = stats[key]
        b = chess.Board()
        line, alts_out = [], []
        for i, st in enumerate(plan["steps"]):
            mv = chess.Move.from_uci(st["uci"])
            san = b.san(mv)
            num = f"{b.fullmove_number}." if b.turn == chess.WHITE else f"{b.fullmove_number}..."
            # move numbers as in a score sheet: always for White, for Black only at the start
            label = num if (b.turn == chess.WHITE or i == 0) else ""
            line.append({"san": san, "num": num, "label": label, "you": st["you"], "share": st.get("share")})
            if not st["you"]:
                for a in st["alts"]:
                    am = chess.Move.from_uci(a["uci"])
                    if a["share"] >= 5:
                        alts_out.append({"move": num + b.san(am), "share": a["share"], "pp": a["pp"], "games": a["games"]})
            b.push(mv)
        name = ops.most_common(1)[0][0] if ops else ""
        return {"line": line, "ucis": [st["uci"] for st in plan["steps"]], "opening": name,
                "family": name.split(":")[0].strip(), "games": n,
                "pp_end": round(100 * s_ / n, 1), "value": round(100 * start_value, 1),
                "reach": round(100 * plan["reach"]), "alts": alts_out[:4], "low": n < SOLID_GAMES}

    out: List[dict] = []
    if you_white:
        # candidates: each first move you could play, plus switching to the next-best move at
        # each later decision on the best line (its effect on the result, weighted by how often
        # you'd reach that decision)
        root_val = memo[()][0]
        cands = []
        for u in kids.get((), ()):
            if stats[(u,)][0] >= PLAN_MIN:
                cands.append((memo[(u,)][0], walk((), {(): u})))
        best = walk(())
        key, reach = (), 1.0
        for st in best["steps"]:
            if your_turn(key) and key != ():
                opts = sorted(((memo[key + (u,)][0], u) for u in kids.get(key, ()) if stats[key + (u,)][0] >= PLAN_MIN))
                for v, u in opts[1:3]:
                    cands.append((root_val + reach * (v - opts[0][0]), walk((), {key: u})))
            if not st["you"]:
                reach *= st["share"] / 100
            key = key + (st["uci"],)
        seen = set()
        for v, pl in sorted(cands, key=lambda x: x[0]):
            sig = tuple(s_["uci"] for s_ in pl["steps"])
            if sig in seen or not pl["steps"]:
                continue
            seen.add(sig)
            d = describe(pl, v)
            out.append(d)
            if len(out) == 3:
                break
    else:
        n0 = stats[()][0]
        firsts = sorted(((u, stats[(u,)][0]) for u in kids.get((), ()) if stats[(u,)][0] >= PLAN_MIN), key=lambda x: -x[1])
        for u, c in firsts[:3]:
            pl = walk((u,))
            pl["steps"].insert(0, {"uci": u, "you": False, "share": round(100 * c / n0), "alts": [], "key": ()})
            pl["reach"] *= c / n0
            d = describe(pl, memo.get((u,), (0,))[0])
            d["if_first"] = round(100 * c / n0)
            out.append(d)
        if len(out) < 3 and firsts:  # fill with your second-best answers to his usual first move
            u0 = firsts[0][0]
            key = (u0,)
            opts = sorted(((memo[key + (u,)][0], u) for u in kids.get(key, ()) if (key + (u,)) in memo and stats[key + (u,)][0] >= PLAN_MIN))
            for v, u in opts[1:]:
                if len(out) == 3:
                    break
                pl = walk((u0,), {key: u})
                pl["steps"].insert(0, {"uci": u0, "you": False, "share": round(100 * firsts[0][1] / n0), "alts": [], "key": ()})
                d = describe(pl, v)
                d["if_first"] = round(100 * firsts[0][1] / n0)
                out.append(d)
    return out


def games_for(pid: str, color: str = "", moves: Optional[List[str]] = None, family: str = "") -> Optional[dict]:
    """Their games filtered by their colour, a move sequence from the start and/or an opening family."""
    p = get(pid)
    if not p:
        return None
    gs = sorted(p.get("games", {}).values(), key=lambda g: -g["created"])
    if color in ("white", "black"):
        gs = [g for g in gs if g["color"] == color]
    if moves:
        gs = [g for g in gs if (g.get("moves") or [])[:len(moves)] == moves]
    if family:
        gs = [g for g in gs if g["family"] == family]
    line = ""
    if moves:
        b = chess.Board()
        parts = []
        try:
            for i, u in enumerate(moves):
                mv = chess.Move.from_uci(u)
                num = f"{b.fullmove_number}." if b.turn == chess.WHITE else (f"{b.fullmove_number}..." if i == 0 else "")
                parts.append(num + b.san(mv))
                b.push(mv)
        except ValueError:
            pass
        line = " ".join(parts)
    return {"profile": {k: v for k, v in p.items() if k != "games"}, "games": gs, "line": line,
            "color": color, "family": family, "pp": _pp(gs),
            "wdl": (sum(g["score"] == 1 for g in gs), sum(g["score"] == 0.5 for g in gs), sum(g["score"] == 0 for g in gs))}


def _your_repertoire() -> Counter:
    """(family, your colour) -> games, from your own imported games and bot games."""
    c: Counter = Counter()
    for g in li.load_store().get("games", {}).values():
        c[(g.get("family"), g.get("color"))] += 1
    return c


def build_report(pid: str) -> Optional[dict]:
    p = get(pid)
    if not p:
        return None
    gs = list(p.get("games", {}).values())
    rep = {"profile": {k: v for k, v in p.items() if k != "games"}, "games": len(gs)}
    if not gs:
        return rep
    rep["wdl"] = (sum(g["score"] == 1 for g in gs), sum(g["score"] == 0.5 for g in gs), sum(g["score"] == 0 for g in gs))
    rep["pp"] = _pp(gs)
    rep["first"] = time.strftime("%Y-%m-%d", time.localtime(min(g["created"] for g in gs) / 1000))
    rep["last"] = time.strftime("%Y-%m-%d", time.localtime(max(g["created"] for g in gs) / 1000))

    # accounts
    accs = []
    for a in p["accounts"]:
        xs = sorted([g for g in gs if g["site"] == a["site"] and g["account"].lower() == a["username"].lower()],
                    key=lambda g: -g["created"])
        speeds = Counter(g["speed"] for g in xs)
        main = speeds.most_common(1)[0][0] if speeds else None
        latest = next((g["rating"] for g in xs if g["speed"] == main), None)
        accs.append({**a, "games": len(xs), "main_speed": main, "rating": latest, "pp": _pp(xs),
                     "speeds": dict(speeds)})
    rep["accounts"] = accs

    # repertoire tree
    white = [g for g in gs if g["color"] == "white"]
    black = [g for g in gs if g["color"] == "black"]
    rep["as_white"] = _branch(white, [])[:6]
    for r in rep["as_white"][:3]:
        r["next"] = _branch(white, [r["uci"]])[:4]          # the replies they meet
        for x in r["next"][:3]:
            x["theirs"] = _branch(white, [r["uci"], x["uci"]])[:3]  # their next choice
    faced = _branch(black, [])[:5]
    for r in faced:
        r["replies"] = _branch(black, [r["uci"]])[:4]        # their reply as Black
    rep["as_black"] = faced

    # openings
    groups: Dict[tuple, List[dict]] = defaultdict(list)
    for g in gs:
        groups[(g["family"], g["color"])].append(g)
    mine = _your_repertoire()
    rows = []
    for (fam, col), xs in groups.items():
        exits = [g["book_exit"] for g in xs if g.get("book_exit") and g["book_exit"]["by"] != "book end"]
        your_col = "black" if col == "white" else "white"
        rows.append({"family": fam, "color": col, "your_color": your_col, "games": len(xs), "pp": _pp(xs),
                     "points": _points(xs),
                     "w": sum(g["score"] == 1 for g in xs), "d": sum(g["score"] == 0.5 for g in xs),
                     "l": sum(g["score"] == 0 for g in xs),
                     "exit_move": _avg([g["book_exit"]["move"] for g in xs if g.get("book_exit")]),
                     "exit_them": (round(100 * sum(e["by"] == "you" for e in exits) / len(exits)) if exits else None),
                     "acc": _avg([(g.get("acc") or {}).get("total") for g in xs]),
                     "yours": mine.get((fam, your_col), 0), "low": len(xs) < SOLID_GAMES})
    rows.sort(key=lambda r: -r["games"])
    rep["openings"] = rows
    ranked = [r for r in rows if r["games"] >= MIN_GAMES and r["pp"] is not None and r["family"] != "Unknown"]
    weak = sorted([r for r in ranked if r["pp"] < 0], key=lambda r: (r["points"], r["pp"]))
    strong = sorted([r for r in ranked if r["pp"] > 0], key=lambda r: -r["points"])
    # per YOUR colour: 3 to steer toward (their weakest; lines you already play first among the
    # 6 weakest) and 3 to avoid (their strongest)
    rep["steer_by"], rep["avoid_by"] = {}, {}
    for yc in ("white", "black"):
        w = [r for r in weak if r["your_color"] == yc]
        rep["steer_by"][yc] = sorted(w[:6], key=lambda r: (-(r["yours"] >= 5), r["points"]))[:3]
        rep["avoid_by"][yc] = [r for r in strong if r["your_color"] == yc][:3]
    rep["steer"] = rep["steer_by"]["white"][:1] + rep["steer_by"]["black"][:1]
    # reachable plans: your move orders vs his most likely replies
    rep["plans"] = {"white": _plans(black, True), "black": _plans(white, False)}
    rep["avoid"] = rep["avoid_by"]["white"] + rep["avoid_by"]["black"]
    rep["weak"] = weak

    # habits (moves, results and clocks: available in every mode)
    losses = [g for g in gs if g["score"] == 0]
    habits = []

    def add(label, value, detail, flag=False, n=None):
        habits.append({"label": label, "value": value, "detail": detail, "flag": flag,
                       "low": n is not None and n < SOLID_GAMES})

    if losses:
        tl = sum(g["status"] in ("outoftime",) for g in losses)
        add("Losses on Time", f"{round(100 * tl / len(losses))}%", f"{tl} of {len(losses)} Losses",
            flag=tl / len(losses) >= 0.25, n=len(losses))
        early = sum(g["status"] == "resign" and g["plies"] < 60 for g in losses)
        add("Resigns Before Move 30", f"{round(100 * early / len(losses))}%", f"{early} of {len(losses)} Losses",
            flag=early / len(losses) >= 0.4, n=len(losses))
    with_clock = [g for g in gs if g.get("low_clock_end") is not None and g.get("speed")]
    low = sum(bool(g.get("low_clock_end")) for g in with_clock)
    if with_clock:
        add("Games Ending in Time Trouble", f"{round(100 * low / len(with_clock))}%",
            "Under 10% of the Clock (or 15 s) Left at the End", flag=low / len(with_clock) >= 0.3, n=len(with_clock))
    up = [g for g in gs if g.get("rating") and g.get("opp_rating") and g["opp_rating"] - g["rating"] >= 100]
    down = [g for g in gs if g.get("rating") and g.get("opp_rating") and g["rating"] - g["opp_rating"] >= 100]
    if up:
        v = _pp(up)
        add("Vs Higher-Rated (100+)", f"{v:+.0f}%" if v is not None else "—", f"{len(up)} Games, Score vs Expected",
            flag=(v or 0) <= -5, n=len(up))
    if down:
        v = _pp(down)
        add("Vs Lower-Rated (100+)", f"{v:+.0f}%" if v is not None else "—", f"{len(down)} Games, Score vs Expected",
            flag=(v or 0) <= -5, n=len(down))
    short = [g for g in gs if g["plies"] < 60]
    long_ = [g for g in gs if g["plies"] >= 120]
    if short and long_:
        vs, vl = _pp(short), _pp(long_)
        add("Long Games (60+ Moves)", f"{vl:+.0f}%" if vl is not None else "—",
            f"{len(long_)} Games; Under 30 Moves: {vs:+.0f}%" if vs is not None else f"{len(long_)} Games",
            flag=(vl or 0) - (vs or 0) <= -8, n=len(long_))
    draws = sum(g["score"] == 0.5 for g in gs)
    add("Draw Rate", f"{round(100 * draws / len(gs))}%", f"{draws} of {len(gs)} Games")
    rep["habits"] = habits

    # engine-based (analysed games only)
    an = [g for g in gs if g.get("acc")]
    rep["analysed"] = len(an)
    rep["deep_games"] = sum(1 for g in gs if g.get("deep"))
    if len(an) >= 5:
        phases = []
        for ph in stats.PHASES:
            mine_a = _avg([g["acc"].get(ph) for g in an])
            opp_a = _avg([g["opp_acc"].get(ph) for g in an])
            n = sum(1 for g in an if g["acc"].get(ph) is not None)
            phases.append({"phase": ph, "acc": mine_a, "opp_acc": opp_a, "n": n,
                           "gap": round(mine_a - opp_a, 1) if mine_a is not None and opp_a is not None else None,
                           "err": _avg([g["err"].get(ph) for g in an]), "opp_err": _avg([g["opp_err"].get(ph) for g in an])})
        rep["phases"] = phases
        gaps = [x for x in phases if x["gap"] is not None and x["n"] >= 5]
        rep["weakest_phase"] = min(gaps, key=lambda x: x["gap"]) if gaps else None
        wins = [g for g in an if g.get("had_win")]
        saves = [g for g in an if g.get("had_loss")]
        rep["conversion"] = {"games": len(wins), "won": sum(g["score"] == 1 for g in wins),
                             "pct": round(100 * sum(g["score"] == 1 for g in wins) / len(wins)) if wins else None}
        rep["defence"] = {"games": len(saves), "saved": sum(g["score"] > 0 for g in saves),
                          "pct": round(100 * sum(g["score"] > 0 for g in saves) / len(saves)) if saves else None}
        tm, te = sum(g.get("tt_moves", 0) for g in an), sum(g.get("tt_err", 0) for g in an)
        moves_all = sum(g["plies"] // 2 for g in an)
        err_all = sum(g["err"]["total"] for g in an)
        rep["time_trouble"] = {"moves": tm, "err": te,
                               "rate": round(100 * te / tm, 1) if tm else None,
                               "base": round(100 * err_all / moves_all, 1) if moves_all else None}
    deep = [g for g in gs if g.get("deep")]
    if deep:
        tot = defaultdict(lambda: [0, 0])
        for g in deep:
            for t, (m, e) in (g.get("types") or {}).items():
                tot[t][0] += m
                tot[t][1] += e
        allm = sum(v[0] for v in tot.values()) or 1
        base = 100 * sum(v[1] for v in tot.values()) / allm
        types = [{"type": t, "moves": m, "errors": e, "rate": round(100 * e / m, 1), "base": round(base, 1)}
                 for t, (m, e) in tot.items() if m >= 30]
        rep["types"] = sorted(types, key=lambda x: -(x["rate"] - x["base"]))
    rep["summary"] = _summary(rep)
    rep["recent"] = sorted(gs, key=lambda g: -g["created"])[:40]
    return rep


def _line_text(line: List[dict]) -> str:
    return " ".join(f"{m.get('label', '')}{m['san']}" for m in line)


def _summary(rep: dict) -> List[str]:
    """Plain sentences for the top of the prep sheet."""
    out = []
    for yc in ("white", "black"):
        pl = (rep.get("plans") or {}).get(yc) or []
        if pl and pl[0]["value"] < 0:
            p0 = pl[0]
            out.append(f"When You Play {yc.title()}: {_line_text(p0['line'])} - Lands in the {p0['family']} "
                       f"({p0['reach']}% of the Time); Expected for Them: {p0['value']:+.0f}% vs Expected.")
    wp = rep.get("weakest_phase")
    if wp and wp["gap"] is not None and wp["gap"] < -2:
        out.append(f"Weakest Phase: the {wp['phase'].title()} - Their Accuracy Is {abs(wp['gap']):.1f} Points Below "
                   f"Their Opponents' in the Same Games. Aim for Long, {'Simplified' if wp['phase'] == 'endgame' else 'Complex'} Games.")
    tt = rep.get("time_trouble") or {}
    if tt.get("rate") and tt.get("base") and tt["moves"] >= 30 and tt["rate"] >= 1.5 * tt["base"]:
        out.append(f"Time Trouble Hurts Them: {tt['rate']}% of Their Moves With Little Time Left Are Mistakes "
                   f"(vs {tt['base']}% Overall). Keep the Game Going When Their Clock Is Low.")
    for h in rep.get("habits", []):
        if h["flag"] and len(out) < 5:
            out.append(f"{h['label']}: {h['value']} ({h['detail']}).")
    conv = rep.get("conversion") or {}
    if conv.get("pct") is not None and conv["games"] >= 10 and conv["pct"] < 70:
        out.append(f"They Convert Only {conv['pct']}% of Clearly Winning Positions - Keep Fighting When Worse.")
    if not out:
        out.append("No Clear Weakness Yet. Try a Deep Scout or Add Their Other Accounts.")
    return out


# ---- rehearsal (Castle plays their repertoire) --------------------------------------------------
def set_pending(challenge_id: str, pid: str) -> None:
    data = load()
    data["pending"] = {challenge_id: pid}
    _save(data)


def rehearsal_for(game_id: str) -> Optional[dict]:
    """{"pid", "name", "lines": {"white": [...], "black": [...]}} if this game is a rehearsal."""
    data = load()
    pid = data.get("pending", {}).get(game_id)
    p = data["profiles"].get(pid) if pid else None
    if not p:
        return None
    lines = {"white": [], "black": []}
    for g in p.get("games", {}).values():
        lines[g["color"]].append(g.get("moves") or [])
    return {"pid": pid, "name": p["name"], "lines": lines}


def rehearsal_move(lines: List[List[str]], played: List[str]) -> Optional[str]:
    """Their move in this position, picked by how often they chose it (None = they never got here)."""
    n = len(played)
    c = Counter(m[n] for m in lines if len(m) > n and m[:n] == played)
    if not c:
        return None
    moves, weights = zip(*c.items())
    return random.choices(moves, weights=weights, k=1)[0]
