import json
import os
import random
import re
from typing import List, Tuple, Dict, Any, Set, Optional


# How evenly the bot spreads its choices among book moves once it's inside your
# opening: 0 = exactly master frequencies, 1 = every book move equally likely.
# Default 0.5 (square-root weighting): 2nd/3rd moves come up noticeably more
# often, but the main line still leads.
BOOK_VARIETY = min(1.0, max(0.0, float(os.getenv("BOOK_VARIETY", "0.5"))))
# Never pick book moves that masters play in under this share of games.
BOOK_MIN_SHARE = float(os.getenv("BOOK_MIN_SHARE", "0.03"))


def _temper(games: float) -> float:
    return max(games, 0) ** (1.0 - BOOK_VARIETY) if games > 0 else 0.0


_CASTLE_FIX = {"e1h1": "e1g1", "e1a1": "e1c1", "e8h8": "e8g8", "e8a8": "e8c8"}


def standard_uci(board, uci: str) -> str:
    """Lichess's explorer writes castling as king-takes-rook (e1h1); games use
    e1g1. Convert, but only when it really is castling in this position."""
    std = _CASTLE_FIX.get(uci)
    if std is None:
        return uci
    import chess
    piece = board.piece_at(chess.parse_square(uci[:2]))
    return std if piece is not None and piece.piece_type == chess.KING else uci


def _merge_nodes(a: dict, b: dict) -> dict:
    if a.get('stats') and b.get('stats'):
        a['stats'] = [x + y for x, y in zip(a['stats'], b['stats'])]
    elif b.get('stats'):
        a['stats'] = b['stats']
    a['opening_name'] = a.get('opening_name') or b.get('opening_name')
    a['eco'] = a.get('eco') or b.get('eco')
    kids = a.setdefault('children', {})
    for k, v in (b.get('children') or {}).items():
        kids[k] = _merge_nodes(kids[k], v) if k in kids else v
    return a


def normalize_castling(trie: dict) -> dict:
    """Rewrite king-takes-rook castling keys to standard UCI, in place."""
    import chess

    def walk(node, board):
        kids = node.get('children') or {}
        if any(k in _CASTLE_FIX for k in kids):
            fixed = {}
            for k, v in kids.items():
                std = standard_uci(board, k)
                fixed[std] = _merge_nodes(fixed[std], v) if std in fixed else v
            node['children'] = kids = fixed
        for k, v in kids.items():
            try:
                board.push_uci(k)
            except ValueError:
                continue
            walk(v, board)
            board.pop()

    walk(trie, chess.Board())
    return trie


def load_trie(path: str) -> dict:
    with open(path, 'r', encoding='utf-8') as f:
        return normalize_castling(json.load(f))

def find_matching_nodes(
    node: dict,
    targets: List[str]
) -> List[Tuple[List[str], dict, Set[str]]]:
    # Return (path, node, matched_targets), where matched_targets is the subset of `targets` whose substrings matched node['opening_name']
    out: List[Tuple[List[str], dict, Set[str]]] = []
    patterns = [(t, re.compile(re.escape(t), re.IGNORECASE))
                for t in targets]

    def dfs(n: dict, path: List[str]):
        name = n.get('opening_name')
        # skip any node that has no opening_name
        if not name:
            matched = set()
        else:
            matched = {t for t, p in patterns if p.search(name)}

        if matched:
            out.append((path.copy(), n, matched))
        for uci, child in n.get('children', {}).items():
            path.append(uci)
            dfs(child, path)
            path.pop()

    dfs(node, [])
    return out

def collect_full_continuations(path: List[str], node: dict) -> List[List[str]]:
    if not node.get('children'):
        return [path]
    leaves: List[List[str]] = []
    def dfs(n: dict, so_far: List[str]):
        if not n.get('children'):
            leaves.append(so_far.copy())
        else:
            for uci, ch in n['children'].items():
                so_far.append(uci)
                dfs(ch, so_far)
                so_far.pop()
    dfs(node, path.copy())
    return leaves

def get_node_by_path(trie: dict, path: List[str]) -> dict:
    n = trie
    for move in path:
        n = n.get('children', {}).get(move, {})
    return n

def route_probability(trie: dict, path: List[str]) -> float:
    """How likely masters are to reach the end of ``path`` in this exact move
    order: the product of each move's share of games in its position.

    The explorer counts a position the same however it was reached, so this is
    what separates the main move order (1.e4 e5 2.Nf3 Nc6 3.d4) from rare
    transpositions (1.d4 Nc6 2.e4 ...)."""
    prob = 1.0
    node = trie
    for mv in path:
        kids = node.get('children') or {}
        total = sum(sum(c.get('stats') or [0]) for c in kids.values())
        child = kids.get(mv)
        if not child or not total:
            return 0.0
        prob *= sum(child.get('stats') or [0]) / total
        node = child
    return prob


def _split_move_path(raw: str) -> List[str]:
    """Parse a stored move-path target (``"e2e4,e7e5,g1f3"`` or space-joined)."""
    return [m for m in raw.replace(",", " ").split() if m]


def candidate_moves_for_position(
    trie: dict,
    targets: List[str],
    current_seq: List[str],
    path_targets: Optional[List[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Returns a mapping:
      {
      "c7c5": {
        "stats": [  179913, 240745, 147001 ],
        "continuations": [
          "e2e4 c7c5 g1f3 g7g6 d2d4",
          "e2e4 c7c5 g1f3 g7g6"
        ]
      },
      "g7g6": {
        "stats": [  3569, 3655, 2340 ],
        "continuations": [
          "e2e4 g7g6 g1f3 c7c5 d2d4",
          "e2e4 g7g6 g1f3 c7c5"
        ]
      },
      # ... etc. for any other transposed paths
    }
    """
    matches = find_matching_nodes(trie, targets)

    # Prefer the exact opening name: if "Scotch Game: Scotch Gambit" exists
    # as a node, don't also chase longer names that merely contain it.
    kept = []
    for t in targets:
        tl = t.lower()
        exact = [m for m in matches if t in m[2] and (m[1].get('opening_name') or '').lower() == tl]
        kept.extend(exact if exact else [m for m in matches if t in m[2]])
    seen_paths = set()
    matches = [m for m in kept if not (tuple(m[0]) in seen_paths or seen_paths.add(tuple(m[0])))]

    all_conts: List[Tuple[List[str], Set[str], Tuple[str, ...], int]] = []
    # build list of (full_continuation_path, matched_targets, target_path, target_games)
    for path, node, matched in matches:
        target_games = route_probability(trie, path)
        for leaf in collect_full_continuations(path, node):
            all_conts.append((leaf, matched, tuple(path), target_games))

    k = len(current_seq)
    resp: Dict[str, Dict[str, Any]] = {}

    for cont, matched, target_path, target_games in all_conts:
        # only look at lines that begin with exactly current_seq
        if cont[:k] == current_seq and len(cont) > k:
            nxt = cont[k]
            full_path = cont[:k+1]
            child = get_node_by_path(trie, full_path)
            stats = child.get('stats') or [0, 0, 0]
            entry = resp.setdefault(nxt, {
                'stats': list(stats),
                'continuations': [],
                'queried': set(),
                '_w': {},
            })
            # Weight: before reaching the target, by how many master games
            # reach the target via this route (so rare transpositions such as
            # 1.d4 ... -> Scotch Gambit hardly ever get picked). Past the
            # target, by how popular the move is in that position.
            if k < len(target_path):
                entry['_w'][target_path] = target_games
            else:
                entry['_w'][('pos',)] = _temper(sum(stats))
                entry['past_target'] = True
            # record only those targets that actually matched here
            entry['queried'].update(matched)
            line = " ".join(cont)
            if line not in entry['continuations']:
                entry['continuations'].append(line)

    # Explicit move-path targets: moves the user ticked that have no ECO name,
    # so there is nothing for the name matcher above to catch. A target steers
    # this position only when we are still on its line, i.e. current_seq is a
    # strict prefix of it.
    for raw in (path_targets or []):
        tp = _split_move_path(raw)
        if len(tp) <= k or tp[:k] != current_seq:
            continue
        nxt = tp[k]
        child = get_node_by_path(trie, tp[:k + 1])
        if not child:  # this continuation isn't in the book from here
            continue
        stats = child.get('stats') or [0, 0, 0]
        entry = resp.setdefault(nxt, {
            'stats': list(stats),
            'continuations': [],
            'queried': set(),
            '_w': {},
        })
        entry['_w'][('path', raw)] = max(_temper(sum(stats)), 1)
        entry['queried'].add(" ".join(tp))
        line = " ".join(tp)
        if line not in entry['continuations']:
            entry['continuations'].append(line)

    # convert queried sets to sorted lists; collapse route weights
    for info in resp.values():
        info['queried'] = sorted(info['queried'])
        info['weight'] = sum(info.pop('_w', {}).values())

    return resp

def _past_target(info: Dict[str, Any]) -> bool:
    return bool(info.get('past_target'))


def choose_book_move(
    trie_: dict,
    targets: List[str],
    current_seq: List[str],
    path_targets: Optional[List[str]] = None,
    main_line_only: bool = False,
) -> Optional[str]:
    # Return a weighted random book move leading toward the target openings
    # rather than a set of candidate moves
    candidates_ = candidate_moves_for_position(trie_, targets, current_seq, path_targets)
    # print(f"Candidate moves for position: {candidates_}")
    if not candidates_:
        return None

    # Drop rare book moves (under BOOK_MIN_SHARE of this position's games),
    # unless that would leave nothing.
    node = get_node_by_path(trie_, current_seq)
    kids = node.get('children') or {}
    total = sum(sum(c.get('stats') or [0]) for c in kids.values())
    if total and len(candidates_) > 1:
        common = {u: i for u, i in candidates_.items()
                  if sum((kids.get(u) or {}).get('stats') or [0]) / total >= BOOK_MIN_SHARE}
        if common:
            candidates_ = common

    moves_ = []
    weights = []
    for uci, info_ in candidates_.items():
        moves_.append(uci)
        weights.append(info_.get('weight', sum(info_.get('stats') or [0])))

    print(f"Candidate moves for position: {moves_}")
    if main_line_only:
        # Same game every time: before your opening is reached follow its main
        # move order; after that always the most-played master move.
        def games(u):
            return sum((kids.get(u) or {}).get('stats') or [0])
        return max(moves_, key=lambda u: (weights[moves_.index(u)] if not _past_target(candidates_[u]) else 0, games(u)))
    if not any(weights):
        weights = [1] * len(moves_)

    return random.choices(moves_, weights=weights, k=1)[0]

def get_opening_name_for_moves(trie_: dict, moves_: list[str]) -> Optional[str]:
    """
    Follow moves down the trie via get_node_by_path.
    If _any_ move isn’t in the book, return None.
    Otherwise, return the deepest non-null opening_name seen since that's easiest
    """
    last_name: Optional[str] = None
    for i in range(1, len(moves_) + 1):
        prefix = moves_[:i]
        node = get_node_by_path(trie_, prefix)  # must exist, since full path did
        if node.get("opening_name"):
            last_name = node["opening_name"]

    return last_name

if __name__ == "__main__":
    # Testing to see all the variations of "Hyperaccelerated Dragon", "Italian Game", "Scandinavian" when current move is "e2e4"
    from chess_trainer.config import data_path
    book = load_trie(data_path("opening_book.json"))
    candidates = candidate_moves_for_position(
        trie=book,
        targets=["Sicilian Defense: Hyperaccelerated Pterodactyl"], # "Hyperaccelerated Dragon", "Italian Game", "Scandinavian",
        current_seq=['e2e4', 'c7c5', 'b1c3']
    )
    # print(candidates)
    for move, info in candidates.items():
        print(f"--> {move}")
        print(f"\tstats:\t\t{info['stats']}")
        print(f"\tqueried:\t\t{info['queried']}")
        print("\toccurs in:")
        for line in info['continuations']:
            print("\t\t\t", line)


    # Query the local DB to see what opening we are currently in
    with open(data_path("opening_book.json"), encoding="utf-8") as f:
        trie = json.load(f)

    play = "e2e4 g7g6 g1f3 c7c5 d2d4 f8g7 c2c4"
    moves = play.split()
    print(f"{play} -> {get_opening_name_for_moves(trie, moves)}")