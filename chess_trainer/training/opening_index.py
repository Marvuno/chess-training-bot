"""Opening catalogue and search for the opening pickers.

Built from the live opening book. Every named opening keeps its main move order
(the path with the highest ``route_probability``), and is split into three
levels:
  Family        "Sicilian Defense"
  Variation     "Sicilian Defense: Najdorf Variation"
  Sub-variation "Sicilian Defense: Najdorf Variation, English Attack"
Browse only lists variations and sub-variations, never a bare family.

``top_lines()`` gives the Browse list (the 100 most popular specific lines). ``search()`` takes either words in any
order ("najdorf english", "goring", "queens gambit") or moves ("e4 c5 Nf3 d6",
"1.e4 e5 2.Nf3"). The index is cached per book object, so a deepened book is
picked up automatically.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from typing import Dict, List, Optional

import chess

_LOCK = threading.Lock()
_CACHE: Dict[int, dict] = {}
MAX_DEPTH = 30          # half-moves walked when collecting names
MIN_PROB = 0.00002      # ignore names only reached by vanishingly rare move orders
TOP_LINES = 100         # Browse: the most popular specific lines (search still finds all)
MIN_LINE_PLIES = 6      # Browse skips broad lines decided in the first 3 moves (e.g. 1.d4 Nf6 2.c4)


def _book():
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    if book_mod._LOCAL_BOOK is not None:
        return book_mod._LOCAL_BOOK
    from chess_trainer.openings.crawler import OPENING_BOOK_FILE
    from chess_trainer.openings.query_db import load_trie
    return load_trie(OPENING_BOOK_FILE)


def fold(text: str) -> str:
    """Lower case, accents removed, punctuation dropped: 'Göring' -> 'goring',
    "Queen's" -> 'queens'."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^a-z0-9 ]+", "", t.replace("-", " "))
    return re.sub(r"\s+", " ", t).strip()


def _san_line(path: List[str]) -> str:
    board = chess.Board()
    out = []
    for i, u in enumerate(path):
        try:
            mv = chess.Move.from_uci(u)
            if mv not in board.legal_moves:
                break
            san = board.san(mv)
        except ValueError:
            break
        out.append(f"{i // 2 + 1}.{san}" if i % 2 == 0 else san)
        board.push(mv)
    return " ".join(out)


def _split(name: str):
    fam, _, rest = name.partition(":")
    fam = fam.strip()
    rest = rest.strip()
    var, _, sub = rest.partition(",")
    return fam, (f"{fam}: {var.strip()}" if var.strip() else None), (name if sub.strip() else None)


def _build(trie: dict) -> dict:
    from chess_trainer.openings import query_db as db

    best: Dict[str, tuple] = {}

    def walk(node, path, prob, depth):
        name = node.get("opening_name")
        if name and depth > 0 and prob >= MIN_PROB:
            if name not in best or prob > best[name][1]:
                best[name] = (list(path), prob)
        if depth >= MAX_DEPTH:
            return
        kids = node.get("children") or {}
        total = sum(sum(c.get("stats") or [0]) for c in kids.values())
        if not total:
            return
        for uci, child in kids.items():
            p = prob * sum(child.get("stats") or [0]) / total
            if p < MIN_PROB:
                continue
            path.append(uci)
            walk(child, path, p, depth + 1)
            path.pop()

    walk(trie, [], 1.0, 0)

    entries = []
    for name, (path, prob) in best.items():
        fam, var, sub = _split(name)
        entries.append({
            "name": name, "path": path, "prob": prob,
            "family": fam, "variation": var, "sub": sub,
            "moves": _san_line(path),
            "key": fold(name), "mkey": fold(_san_line(path).replace(".", ". ")),
        })

    return {"entries": sorted(entries, key=lambda e: -e["prob"])}


def _index() -> dict:
    trie = _book()
    key = id(trie)
    with _LOCK:
        if key not in _CACHE:
            _CACHE.clear()
            _CACHE[key] = _build(trie)
        return _CACHE[key]


def name_for_path(path: List[str]) -> Optional[str]:
    """'Scotch Game: Göring Gambit (Move 7)' for a position inside a named opening."""
    from chess_trainer.openings import query_db as db
    trie = _book()
    node, name, at = trie, None, 0
    for i, u in enumerate(path):
        node = (node.get("children") or {}).get(u)
        if node is None:
            break
        if node.get("opening_name"):
            name, at = node["opening_name"], i + 1
    if not name:
        return None
    return name if at == len(path) else f"{name} (Move {len(path) // 2 + 1})"


def top_lines(limit: int = TOP_LINES) -> dict:
    """Browse list: the most popular specific lines - every named variation or
    sub-variation at least MIN_LINE_PLIES deep ("Scotch Game: Göring Gambit",
    "Sicilian Defense: Najdorf Variation, English Attack"), never a bare family
    or a broad early line. Flat, most popular
    first, for All / White's Choice / Black's Choice (the side that plays the
    line's last defining move)."""
    idx = _index()
    lines = [e for e in idx["entries"] if e["variation"] is not None and len(e["path"]) >= MIN_LINE_PLIES]
    spots = _weak_paths()

    def row(e):
        r = _row(e, _weak_count(e["path"], spots))
        r["chosen_by"] = "white" if len(e["path"]) % 2 == 1 else "black"
        return r

    rows = [row(e) for e in lines]
    return {
        "all": rows[:limit],
        "white": [r for r in rows if r["chosen_by"] == "white"][:limit],
        "black": [r for r in rows if r["chosen_by"] == "black"][:limit],
    }


_MOVE_NO = re.compile(r"^\d+\.+")


def _parse_moves(q: str) -> Optional[List[str]]:
    """'1.e4 e5 2.Nf3' / 'e4 e5 nf3' -> UCI path, or None if it isn't moves."""
    toks = [t for t in (_MOVE_NO.sub("", t) for t in q.replace(",", " ").split()) if t]
    if not toks:
        return None
    board = chess.Board()
    path = []
    for t in toks:
        mv = None
        for cand in (t, t[0].upper() + t[1:] if t[0] in "nbrqk" else t):
            try:
                mv = board.parse_san(cand)
                break
            except ValueError:
                try:
                    m = chess.Move.from_uci(cand.lower())
                    if m in board.legal_moves:
                        mv = m
                        break
                except ValueError:
                    pass
        if mv is None:
            return None
        path.append(mv.uci())
        board.push(mv)
    return path


def _row(e: dict, weak: int = 0) -> dict:
    return {"name": e["name"], "path": e["path"], "moves": e["moves"],
            "pct": round(100 * e["prob"], 3), "family": e["family"], "weak": weak}


def _weak_paths() -> List[List[str]]:
    """Move paths of your weak spots that are not yet mastered (both sides)."""
    try:
        from chess_trainer.training import training_log
        return [k.split() for side in ("white", "black") for k in training_log.due_spots(side)]
    except Exception:
        return []


def _weak_count(path: List[str], spots: List[List[str]]) -> int:
    n = len(path)
    return sum(1 for sp in spots if len(sp) >= n and sp[:n] == path)


def search(q: str, limit: int = 40) -> dict:
    q = (q or "").strip()
    if not q:
        return {"matches": [], "mode": "none"}
    idx = _index()
    spots = _weak_paths()
    path = _parse_moves(q)
    if path:
        # The named openings at or beyond this position, most popular first,
        # plus the position itself if it has no name (a custom line).
        rows = [(e, _weak_count(e["path"], spots)) for e in idx["entries"] if e["path"][:len(path)] == path]
        # openings with weak spots first (most spots first), then by popularity
        rows.sort(key=lambda t: (0 if t[1] else 1, -t[1], -t[0]["prob"]))
        out = [_row(e, w) for e, w in rows[:limit]]
        if not any(r["path"] == path for r in out):
            from chess_trainer.openings import query_db as db
            trie = _book()
            node = db.get_node_by_path(trie, path) or {}
            name = node.get("opening_name")
            out.insert(0, {"name": name, "path": path, "moves": _san_line(path),
                           "pct": round(100 * db.route_probability(trie, path), 3), "family": None,
                           "weak": _weak_count(path, spots)})
        return {"matches": out, "mode": "moves"}
    words = fold(q).split()
    rows = [(e, _weak_count(e["path"], spots)) for e in idx["entries"] if all(w in e["key"] for w in words)]
    # openings with weak spots first (most spots first), then an exact name, then popularity
    rows.sort(key=lambda t: (0 if t[1] else 1, -t[1], 0 if t[0]["key"] == fold(q) else 1, -t[0]["prob"]))
    return {"matches": [_row(e, w) for e, w in rows[:limit]], "mode": "words"}
