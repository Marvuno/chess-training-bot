"""Pick the one opening a game will aim for, and describe it for the chat.

* Lines ticked in the UI  -> one of them, chosen at random per game.
* Nothing ticked          -> a popular named opening from the book, chosen at
  random, weighted by how often masters reach it.
"""
from __future__ import annotations

import random
from typing import List, Optional

import chess

ANNOUNCE_PLIES = 4          # how many half-moves of the line to show in chat
RANDOM_MIN_PLY = 3          # random picks: named positions 3-8 half-moves deep
RANDOM_MAX_PLY = 8

_random_cache: dict = {}


def resolve_name(trie: dict, db, name: str) -> Optional[List[str]]:
    """Main move order reaching an opening name (exact name preferred)."""
    matches = db.find_matching_nodes(trie, [name])
    exact = [m for m in matches if (m[1].get("opening_name") or "").lower() == name.lower()]
    pool = exact or matches
    if not pool:
        return None
    return max(pool, key=lambda m: db.route_probability(trie, m[0]))[0]


def _random_pool(trie: dict, db):
    key = id(trie)
    if key in _random_cache:
        return _random_cache[key]
    pool = []

    def walk(node, path, parent_name):
        name = node.get("opening_name")
        if (RANDOM_MIN_PLY <= len(path) <= RANDOM_MAX_PLY and name
                and name != parent_name and (node.get("children") or {})):
            pool.append((name, list(path)))
        if len(path) >= RANDOM_MAX_PLY:
            return
        for uci, child in (node.get("children") or {}).items():
            path.append(uci)
            walk(child, path, name or parent_name)
            path.pop()

    walk(trie, [], None)
    # one entry per name, using its main move order
    best = {}
    for name, path in pool:
        prob = db.route_probability(trie, path)
        if name not in best or prob > best[name][1]:
            best[name] = (path, prob)
    # weighted by how often masters actually reach it: mainstream openings
    # dominate (top 20 = about half the picks) but rarer ones still appear
    items = [(name, path, prob) for name, (path, prob) in best.items() if prob > 0]
    _random_cache[key] = items
    return items


def _fits(path: List[str], prefix: List[str]) -> bool:
    n = min(len(path), len(prefix))
    return path[:n] == prefix[:n]


def random_opening(trie: dict, db, prefix: Optional[List[str]] = None):
    pool = _random_pool(trie, db)
    if prefix:
        pool = [p for p in pool if _fits(p[1], prefix) and len(p[1]) > len(prefix)]
    if not pool:
        return None, None
    name, path, _ = random.choices(pool, weights=[w for _, _, w in pool], k=1)[0]
    return name, path


def choose(profile, trie: Optional[dict], db, prefix: Optional[List[str]] = None) -> dict:
    """Returns {'name', 'path', 'kind': 'ticked'|'custom'|'random'|'none'}.

    ``prefix`` = moves already played (e.g. your first move when the bot is
    Black): openings that still fit it are preferred."""
    if trie is None or db is None:
        return {"name": None, "path": [], "kind": "none"}
    white, black = profile.get_clean_openings()
    wpath, bpath = profile.get_opening_paths()
    names = list(dict.fromkeys([n for n in white + black if n]))
    paths = list(dict.fromkeys([p for p in wpath + bpath if p]))
    options = [("name", n) for n in names] + [("path", p) for p in paths]
    random.shuffle(options)
    resolved = []
    for kind, value in options:
        if kind == "name":
            path = resolve_name(trie, db, value)
            if path:
                resolved.append({"name": value, "path": path, "kind": "ticked"})
        else:
            path = [m for m in value.replace(",", " ").split() if m]
            if path:
                resolved.append({"name": None, "path": path, "kind": "custom"})
    if resolved:
        fitting = [r for r in resolved if not prefix or _fits(r["path"], prefix)]
        return (fitting or resolved)[0]
    name, path = random_opening(trie, db, prefix)
    if name:
        return {"name": name, "path": path, "kind": "random"}
    return {"name": None, "path": [], "kind": "none"}


def line_san(path: List[str], plies: int = ANNOUNCE_PLIES) -> str:
    board = chess.Board()
    moves = []
    for u in path[:plies]:
        mv = chess.Move.from_uci(u)
        if mv not in board.legal_moves:
            break
        moves.append(mv)
        board.push(mv)
    return chess.Board().variation_san(moves)


def apply_to_profile(profile, line: dict) -> None:
    """Narrow this game's profile to the chosen line."""
    profile.game_line = list(line.get("path") or [])
    if line["kind"] in ("ticked", "random"):
        # The exact announced move order steers the bot until the opening is
        # reached; the name then keeps it inside that opening's variations.
        joined = ",".join(line["path"])
        profile.chosen_white = [line["name"]]
        profile.chosen_black = [line["name"]]
        profile.chosen_white_paths = [joined]
        profile.chosen_black_paths = [joined]
    elif line["kind"] == "custom":
        joined = ",".join(line["path"])
        profile.chosen_white = []
        profile.chosen_black = []
        profile.chosen_white_paths = [joined]
        profile.chosen_black_paths = [joined]
