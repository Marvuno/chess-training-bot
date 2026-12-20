"""Extend the opening book deeper along specific openings only.

The base book stops after 8 half-moves. This grows it, past that point, along
the openings you name (e.g. to move 10 or 12) using the Lichess Masters
explorer, without re-crawling the whole tree.

Usage (from the project folder):
    .venv\\Scripts\\python.exe -m chess_trainer.openings.deepen "Scotch Game: Scotch Gambit"
    .venv\\Scripts\\python.exe -m chess_trainer.openings.deepen "Ruy Lopez" "Caro-Kann Defense" --plies 24
    .venv\\Scripts\\python.exe -m chess_trainer.openings.deepen "e4 e5 Nf3 Nc6 d4 exd4 Bc4"   (a move list)
or just double-click DEEPEN.bat and type the names.

Needs a Lichess token (the explorer requires one): it uses LICHESS_BOT_TOKEN
from .env, or EXPLORER_TOKEN if set. Safe to stop with Ctrl+C and re-run:
progress is saved and positions already fetched are skipped.
Restart the bot afterwards so it loads the bigger book.
"""
from __future__ import annotations

import argparse
import heapq
import itertools
import json
import os
import sys
import time
from typing import List, Optional, Tuple

import chess
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from chess_trainer.openings.query_db import find_matching_nodes, get_node_by_path, route_probability

from chess_trainer.config import data_path
BOOK_FILE = data_path("opening_book.json", "OPENING_BOOK_FILE")
EXPLORER_URL = "https://explorer.lichess.ovh/masters"
# Which openings have already been deepened (so automatic runs don't repeat).
DONE_FILE = data_path("opening_book_deepened.json")


def load_done() -> dict:
    try:
        with open(DONE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def mark_done(target: str, plies: int, requests_used: int, hit_cap: bool) -> None:
    done = load_done()
    done[target] = {"plies": plies, "requests": requests_used, "hit_cap": hit_cap,
                    "date": time.strftime("%Y-%m-%d %H:%M")}
    tmp = DONE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(done, f, indent=1, ensure_ascii=False)
    os.replace(tmp, DONE_FILE)


# ---- explorer access -----------------------------------------------------------
class Explorer:
    def __init__(self, token: Optional[str], delay: float = 0.3):
        if not token:
            raise RuntimeError("No token found. Put LICHESS_BOT_TOKEN (or EXPLORER_TOKEN) in .env - "
                               "the Lichess explorer requires one.")
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"
        self.delay = delay
        self.requests = 0

    def moves(self, path: List[str], top_n: int) -> list:
        params = {"moves": top_n, "topGames": 0, "recentGames": 0}
        if path:
            params["play"] = ",".join(path)
        for attempt in range(5):
            resp = self.session.get(EXPLORER_URL, params=params, timeout=30)
            if resp.status_code == 429:
                print("  rate-limited by Lichess - waiting 60s (this is normal)...")
                time.sleep(60)
                continue
            if resp.status_code == 401:
                raise RuntimeError("Lichess rejected the token (401). Check LICHESS_BOT_TOKEN in .env.")
            resp.raise_for_status()
            self.requests += 1
            time.sleep(self.delay)
            return resp.json().get("moves", [])
        raise RuntimeError("Explorer kept rate-limiting; try again later.")


# ---- book helpers ------------------------------------------------------------
def load_book(path: str) -> dict:
    from chess_trainer.openings.query_db import normalize_castling
    with open(path, encoding="utf-8") as f:
        return normalize_castling(json.load(f))


def save_book(book: dict, path: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(book, f, ensure_ascii=False)
    os.replace(tmp, path)


def merge_moves(node: dict, moves: list, min_games: int, path: Optional[List[str]] = None) -> None:
    from chess_trainer.openings.query_db import standard_uci
    board = chess.Board()
    for u in path or []:
        board.push_uci(u)
    kids = node.setdefault("children", {})
    for m in moves:
        games = m.get("white", 0) + m.get("draws", 0) + m.get("black", 0)
        if games < min_games:
            continue
        uci = standard_uci(board, m["uci"])
        child = kids.setdefault(uci, {"stats": None, "opening_name": None, "eco": None, "children": {}})
        child["stats"] = [m.get("white", 0), m.get("draws", 0), m.get("black", 0)]
        opening = m.get("opening") or {}
        if opening.get("name"):
            child["opening_name"] = opening["name"]
            child["eco"] = opening.get("eco")
    node["fetched"] = True


def parse_move_list(text: str) -> Optional[List[str]]:
    """'e4 e5 Nf3' or 'e2e4 e7e5 g1f3' -> UCI list, or None if not a move list."""
    tokens = text.replace(",", " ").split()
    if not tokens:
        return None
    board = chess.Board()
    out = []
    for tok in tokens:
        tok = tok.rstrip(".")
        if tok and tok[0].isdigit() and tok.rstrip(".").isdigit():
            continue  # move numbers like "1."
        try:
            move = board.parse_san(tok)
        except ValueError:
            try:
                move = chess.Move.from_uci(tok)
                if move not in board.legal_moves:
                    return None
            except ValueError:
                return None
        out.append(move.uci())
        board.push(move)
    return out


def resolve_target(book: dict, text: str, explorer: Explorer, top_n: int, min_games: int) -> Optional[List[str]]:
    """Turn an opening name or move list into the main move order reaching it."""
    moves = parse_move_list(text)
    if moves is not None:
        node = book
        for i, mv in enumerate(moves):
            if mv not in (node.get("children") or {}):
                merge_moves(node, explorer.moves(moves[:i], top_n), 1, moves[:i])
            if mv not in (node.get("children") or {}):
                print(f"  '{text}': move {i + 1} not found in master games.")
                return None
            node = node["children"][mv]
        return moves

    matches = find_matching_nodes(book, [text])
    exact = [m for m in matches if (m[1].get("opening_name") or "").lower() == text.lower()]
    pool = exact or matches
    if not pool:
        print(f"  '{text}': no opening with that name in the book. "
              "Use the exact name from the UI, or give the moves instead.")
        return None
    best = max(pool, key=lambda m: route_probability(book, m[0]))
    return best[0]


def san_line(path: List[str]) -> str:
    board = chess.Board()
    return board.variation_san([chess.Move.from_uci(u) for u in path])


# ---- deepening -----------------------------------------------------------------
def deepen(book: dict, start: List[str], explorer: Explorer, plies: int, top_n: int,
           min_games: int, min_share: float, max_requests: int, save_every: int) -> int:
    """Best-first expansion from ``start``: the most-played positions first, so
    stopping early (Ctrl+C or the request cap) still leaves the main lines deep."""
    counter = itertools.count()
    heap: List[Tuple[float, int, List[str]]] = [(-1.0, next(counter), start)]
    added = 0
    start_requests = explorer.requests
    while heap and explorer.requests - start_requests < max_requests:
        neg_prob, _, path = heapq.heappop(heap)
        if len(path) >= plies:
            continue
        node = get_node_by_path(book, path)
        if not node:
            continue
        if not node.get("fetched"):
            before = len(node.get("children") or {})
            merge_moves(node, explorer.moves(path, top_n), min_games, path)
            added += len(node.get("children") or {}) - before
            done = explorer.requests - start_requests
            if done % 25 == 0:
                print(f"  {done} positions fetched, {added} new moves, at: {san_line(path)}")
            if done % save_every == 0:
                save_book(book, BOOK_FILE)
        kids = node.get("children") or {}
        total = sum(sum(c.get("stats") or [0]) for c in kids.values())
        if not total:
            continue
        for uci, child in kids.items():
            games = sum(child.get("stats") or [0])
            share = games / total
            if games < min_games or share < min_share:
                continue
            heapq.heappush(heap, (neg_prob * share, next(counter), path + [uci]))
    return added


def depth_below(node: dict) -> int:
    kids = node.get("children") or {}
    return 0 if not kids else 1 + max(depth_below(c) for c in kids.values())


def pending_targets(targets: List[str], plies: int = 20) -> List[str]:
    """Targets not yet deepened to at least ``plies``."""
    done = load_done()
    return [t for t in targets if done.get(t, {}).get("plies", 0) < plies]


def run(targets: List[str], plies: int = 20, min_games: int = 20, min_share: float = 0.08,
        top: int = 6, max_requests: int = 1500, log=print, skip_done: bool = False) -> dict:
    """Deepen each target and save. Returns the updated book (used by the UI to
    swap the live book in without a restart).

    With ``skip_done`` (automatic runs), openings already deepened to this
    depth are skipped entirely, so pressing Start/Save again costs nothing."""
    if skip_done:
        targets = pending_targets(targets, plies)
        if not targets:
            log("All ticked openings already deepened - nothing to do.")
            return load_book(BOOK_FILE)
    token = os.getenv("EXPLORER_TOKEN") or os.getenv("LICHESS_BOT_TOKEN")
    explorer = Explorer(token)
    book = load_book(BOOK_FILE)
    try:
        for text in targets:
            path = resolve_target(book, text, explorer, top, min_games)
            if path is None:
                continue
            node = get_node_by_path(book, path)
            log(f"\n{text}\n  line: {san_line(path)}\n  book currently reaches ply "
                f"{len(path) + depth_below(node)}; extending to ply {plies}...")
            before = explorer.requests
            added = deepen(book, path, explorer, plies, top, min_games,
                           min_share, max_requests, save_every=50)
            save_book(book, BOOK_FILE)
            used = explorer.requests - before
            mark_done(text, plies, used, hit_cap=used >= max_requests)
            log(f"  done: {added} new moves; now reaches ply {len(path) + depth_below(node)}."
                + (" (stopped at the request cap - run DEEPEN.bat to go further)" if used >= max_requests else ""))
    finally:
        save_book(book, BOOK_FILE)
        log(f"Saved {BOOK_FILE} ({explorer.requests} explorer requests).")
    return book


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Extend the opening book deeper along chosen openings.")
    ap.add_argument("targets", nargs="*", help="Opening names (as shown in the UI) or move lists")
    ap.add_argument("--plies", type=int, default=20, help="Total depth in half-moves from the start (default 20 = move 10)")
    ap.add_argument("--min-games", type=int, default=20, help="Skip moves with fewer master games (default 20)")
    ap.add_argument("--min-share", type=float, default=0.08, help="Skip moves played in less than this share of games (default 0.08)")
    ap.add_argument("--top", type=int, default=6, help="Moves to request per position (default 6)")
    ap.add_argument("--max-requests", type=int, default=1500, help="Cap on explorer requests per opening (default 1500)")
    args = ap.parse_args(argv)

    targets = args.targets
    if not targets:
        raw = input("Openings to deepen (names or moves, separate several with ';'): ").strip()
        targets = [t.strip() for t in raw.split(";") if t.strip()]
    if not targets:
        sys.exit("Nothing to do.")
    try:
        run(targets, args.plies, args.min_games, args.min_share, args.top, args.max_requests)
        print("Restart the bot to use it (or use the UI button, which reloads automatically).")
    except KeyboardInterrupt:
        print("\nStopped - progress saved.")
    except RuntimeError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
