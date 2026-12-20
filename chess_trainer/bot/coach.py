"""In-game coach: comments on YOUR moves in the Lichess game chat.

After each of your moves it can post:
  * "Off your line" - you left the openings you ticked in the UI; shows the
    move(s) that keep you in the line, with how often masters played them.
  * "Out of book"   - you left the Masters database; shows what masters play.
  * "?" / "??"      - mistake / blunder by a full-strength Stockfish check;
    shows the eval swing and the better move.

Settings (optional, in .env):
  COACH=on|off                    (default on)
  COACH_LEVEL=inaccuracy|mistake|blunder|off   (default mistake)
  COACH_BEST_TIME=1.0             (seconds of analysis for /best)

Chat commands (type in the game chat; Lichess swallows messages that start
with "/", so they use "--"):
  --best   top 3 moves for you in the current position, with a reason each
  --help   list commands
"""
from __future__ import annotations

import math
import os
import re
from typing import List, Optional

import chess
import chess.engine

from chess_trainer.training import training_log

from chess_trainer.review import analysis_stats

OPENING_ACPL_PLIES = 30  # "opening ACPL" covers moves 1-15
CHAT_LIMIT = 138  # Lichess chat message length limit is 140

# Chat symbols. Set COACH_EMOJI=off in .env if they show up as boxes.
EMOJI = {"target": "🎯", "ok": "✅", "book": "📖", "blunder": "❌", "mistake": "❗", "inaccuracy": "⚠️",
         "nums": ["①", "②", "③"], "to": "→", "sub": "↳", "line": "▸", "sep": " · "}
ASCII = {"target": "[LINE]", "ok": "[OK]", "book": "[BOOK]", "blunder": "??", "mistake": "?", "inaccuracy": "?!",
         "nums": ["1)", "2)", "3)"], "to": "->", "sub": ">", "line": ">", "sep": " | "}

# Drop in "winning chances" (-1..1 scale), same thresholds Lichess uses.
LEVELS = {"inaccuracy": 0.1, "mistake": 0.2, "blunder": 0.3}
_PATH_LIKE = re.compile(r"^[a-h][1-8][a-h][1-8]")


def _env_on(name: str, default: str = "on") -> bool:
    return os.getenv(name, default).strip().lower() not in {"off", "0", "false", "no"}


def pack_messages(msgs: List[str], limit: int = CHAT_LIMIT) -> List[str]:
    """Join a move's messages into as few chat posts as fit the 140-character
    limit, so one bad move doesn't fire 4-5 chat requests in a second."""
    out: List[str] = []
    for m in msgs:
        if out and len(out[-1]) + 3 + len(m) <= limit:
            out[-1] = f"{out[-1]} | {m}"
        else:
            out.append(m)
    return out


def winning_chances(cp: int) -> float:
    return 2 / (1 + math.exp(-0.00368208 * cp)) - 1


def move_label(board_before: chess.Board, move: chess.Move) -> str:
    n = board_before.fullmove_number
    prefix = f"{n}." if board_before.turn == chess.WHITE else f"{n}..."
    return prefix + board_before.san(move)


def eval_words(score: chess.engine.Score) -> str:
    """Score from YOUR side, as words plus the number: 'Equal (+0.3)', 'Losing (-4.7)'."""
    mate = score.mate()
    if mate is not None:
        return f"You Mate in {mate}" if mate > 0 else f"Mated in {-mate}"
    cp = score.score()
    if cp >= 300:
        word = "Winning"
    elif cp >= 150:
        word = "Clearly Better"
    elif cp >= 50:
        word = "Slightly Better"
    elif cp > -50:
        word = "Equal"
    elif cp > -150:
        word = "Slightly Worse"
    elif cp > -300:
        word = "Clearly Worse"
    else:
        word = "Losing"
    return f"{word} ({cp / 100:+.1f})"


def fmt_score(score: chess.engine.Score) -> str:
    mate = score.mate()
    if mate is not None:
        return f"M{mate}" if mate > 0 else f"-M{-mate}"
    return f"{score.score() / 100:+.1f}"


class Coach:
    def __init__(self, client, game_id: str, user_color: bool, profile,
                 trie: Optional[dict], local_db, stockfish_path: Optional[str]):
        self.client = client
        self.game_id = game_id
        self.user_color = user_color
        self.profile = profile
        self._trie = trie
        self.db = local_db
        # Chat messages: COACH in .env (default on) and the Setup page's In-Game Coach box.
        # Move analysis runs either way, so accuracy and weak spots are always recorded.
        self.enabled = _env_on("COACH") and getattr(profile, "coach", True)
        level = os.getenv("COACH_LEVEL", "mistake").strip().lower()
        self.threshold = LEVELS.get(level)  # None = no move-quality checks
        try:
            self.think = float(os.getenv("COACH_TIME", "0.3"))
        except ValueError:
            self.think = 0.3
        try:
            self.best_time = float(os.getenv("COACH_BEST_TIME", "1.0"))
        except ValueError:
            self.best_time = 1.0
        self.sym = EMOJI if _env_on("COACH_EMOJI") else ASCII
        self.events: List[dict] = []
        self.line_moves = 0
        self.line_hits = 0
        self.left_line_move: Optional[int] = None
        self.weak_spot_hits = 0
        self.cpl: List[tuple] = []  # (ply, centipawn loss) for each of your analysed moves
        self.move_evals: List[tuple] = []  # (phase, best eval, your eval) for accuracy
        self.evals_by_ply: dict = {}  # ply of your move -> (eval before, eval after), your view
        self._phase = analysis_stats.OPENING
        self.stockfish_path = stockfish_path
        self.engine = None
        if self.threshold is not None:
            self._ensure_engine()

    def _ensure_engine(self):
        if self.engine is None and self.stockfish_path:
            try:
                self.engine = chess.engine.SimpleEngine.popen_uci(self.stockfish_path)
                self.engine.configure({"Threads": 2})  # full strength
            except Exception as e:
                print(f"[coach] couldn't start analysis engine: {e}")
                self.engine = None
        return self.engine

    @property
    def trie(self):
        """Always the live book, so a book deepened mid-game is used at once."""
        try:
            from chess_trainer.openings import lichess_openings_explorer as book_mod
            return book_mod._LOCAL_BOOK if book_mod._LOCAL_BOOK is not None else self._trie
        except Exception:
            return self._trie

    # ---- output ----------------------------------------------------------
    def say(self, text: str) -> None:
        text = text if len(text) <= CHAT_LIMIT else text[: CHAT_LIMIT - 1] + "…"
        print(f"[coach] {text}")
        if self.client is None:
            return
        try:
            import time as _t
            gap = _t.time() - getattr(self, "_last_post", 0)
            if gap < 0.6:  # space chat posts out a little (Lichess flood protection)
                _t.sleep(0.6 - gap)
            self.client.bots.post_message(self.game_id, text)
            self._last_post = _t.time()
        except Exception as e:
            print(f"[coach] couldn't post to chat: {e}")

    def close(self) -> None:
        if self.engine is not None:
            try:
                self.engine.quit()
            except Exception:
                pass
            self.engine = None

    # ---- main hook ---------------------------------------------------------
    def on_user_move(self, board_after: chess.Board) -> None:
        """Call when it's the bot's turn and the last move was yours.

        Always records what happened (for weak spots and the report card);
        only posts in chat when the coach is on."""
        if not board_after.move_stack:
            return
        board_before = board_after.copy()
        move = board_before.pop()
        if board_before.turn != self.user_color:
            return
        seq = [m.uci() for m in board_before.move_stack]
        played = move.uci()
        label = move_label(board_before, move)
        side = "white" if self.user_color == chess.WHITE else "black"
        msgs: List[str] = []
        missed = False

        # 1) Back at a weak spot?
        visit = None
        try:
            visit = training_log.record_visit(seq, played)
        except Exception as e:
            print(f"[coach] weak-spot check failed: {e}")
        S = self.sym

        # 2) Opening line / book.
        try:
            omsgs, ev = self._opening_feedback(board_before, move)
            if ev:
                ev["ply"] = len(seq)
                if ev["kind"] in ("off_line", "out_of_book"):
                    self.line_moves += 1
                    self.events.append(ev)
                    if self.left_line_move is None:
                        self.left_line_move = board_before.fullmove_number
                    training_log.record_miss(seq, side, ev["expected"], played, label,
                                             ev["kind"], ev.get("opening"), ev.get("expected_san"))
                    missed = True
                elif ev["kind"] == "on_line":
                    self.line_moves += 1
                    self.line_hits += 1
            msgs += omsgs or []
        except Exception as e:
            print(f"[coach] opening check failed: {e}")

        # 3) Move quality (full-strength engine).
        try:
            qmsgs, qev = self._quality_feedback(board_before, move)
            if qev:
                qev["ply"] = len(seq)
                self.events.append(qev)
                node = self.db.get_node_by_path(self.trie, seq) if (self.trie and self.db) else {}
                if node and not missed:  # still in the book: a repeatable position
                    training_log.record_miss(seq, side, [qev["best"]], played, label,
                                             qev["kind"], self._opening_name(seq), [qev["best_san"]])
                    missed = True
            msgs += qmsgs or []
        except Exception as e:
            print(f"[coach] move check failed: {e}")

        if visit in ("correct", "mastered") and not missed:
            spot = training_log.get_spot(seq) or {}
            if visit == "mastered":
                msgs.insert(0, f"{S['ok']} WEAK SPOT MASTERED{S['sep']}{label}")
            else:
                msgs.insert(0, f"{S['ok']} Weak Spot Right{S['sep']}{label}"
                               f"{S['sep']}{spot.get('streak', 0)}/{training_log.MASTERED_STREAK}")
            self.weak_spot_hits += 1
        elif visit == "wrong" and not missed:
            spot = training_log.get_spot(seq) or {}
            training_log.record_miss(seq, side, spot.get("expected", []), played, label,
                                     "weak_spot", spot.get("opening"), spot.get("expected_san"))

        if self.enabled:
            for m in pack_messages(msgs):
                self.say(m)

    def _opening_name(self, seq: List[str]) -> Optional[str]:
        if self.trie is None or self.db is None:
            return None
        try:
            return self.db.get_opening_name_for_moves(self.trie, seq)
        except Exception:
            return None

    def eval_at_ply(self, ply: int) -> Optional[float]:
        """Eval (pawns, your view) of the position after ``ply`` half-moves,
        from the analysis of your moves: after your move, or before your next."""
        if (ply - 1) in self.evals_by_ply:      # your move was the ply-th half-move
            return round(self.evals_by_ply[ply - 1][1] / 100, 2)
        if ply in self.evals_by_ply:            # your next move starts from it
            return round(self.evals_by_ply[ply][0] / 100, 2)
        return None

    def summary(self) -> dict:
        def avg(xs):
            return round(sum(xs) / len(xs)) if xs else None
        losses = [l for _, l in self.cpl]
        opening = [l for p, l in self.cpl if p < OPENING_ACPL_PLIES]
        errs = {p: 0 for p in analysis_stats.PHASES}
        for ph, b, a in self.move_evals:
            if analysis_stats.judgment(b, a) in ("mistake", "blunder"):
                errs[ph] += 1
        errs["total"] = sum(errs.values())
        return {
            "accuracy": analysis_stats.accuracy_from_pairs(self.move_evals) if self.move_evals else None,
            "errors": errs if self.move_evals else None,
            "acpl": avg(losses),
            "acpl_opening": avg(opening),
            "cpl_moves": len(losses),
            "events": self.events,
            "line_moves": self.line_moves,
            "line_hits": self.line_hits,
            "left_line_move": self.left_line_move,
            "weak_spot_hits": self.weak_spot_hits,
        }

    # ---- opening ---------------------------------------------------------
    def _user_prefs(self):
        white, black = self.profile.get_clean_openings()
        wpath, bpath = self.profile.get_opening_paths()
        if self.user_color == chess.WHITE:
            return white, wpath
        return black, bpath

    def _book_alternatives(self, board_before: chess.Board, node: dict, ucis) -> str:
        children = node.get("children") or {}
        total = sum(sum(c.get("stats") or [0]) for c in children.values()) or 1
        rows = []
        for uci in ucis:
            child = children.get(uci) or {}
            games = sum(child.get("stats") or [0])
            try:
                label = move_label(board_before, chess.Move.from_uci(uci))
            except Exception:
                continue
            rows.append((games, f"{label} {round(100 * games / total)}%"))
        rows.sort(reverse=True)
        return " / ".join(text for _, text in rows[:3])

    def _ranked(self, node: dict, ucis) -> List[str]:
        kids = node.get("children") or {}
        return sorted(ucis, key=lambda u: -sum((kids.get(u) or {}).get("stats") or [0]))

    def _opening_feedback(self, board_before: chess.Board, move: chess.Move):
        """Returns (chat messages, event). Event kinds: on_line, in_book,
        off_line, out_of_book; None when outside the book."""
        if self.trie is None or self.db is None or board_before.root().fen() != chess.STARTING_FEN:
            return [], None
        seq = [m.uci() for m in board_before.move_stack]
        node = self.db.get_node_by_path(self.trie, seq)
        children = node.get("children") or {}
        if not node or not children:
            return [], None  # already out of the database earlier
        played = move.uci()
        label = move_label(board_before, move)
        S = self.sym

        def san_list(ucis):
            out = []
            for u in ucis[:3]:
                try:
                    out.append(move_label(board_before, chess.Move.from_uci(u)))
                except Exception:
                    pass
            return out

        prefs, paths = self._user_prefs()
        if prefs or paths:
            line = self.db.candidate_moves_for_position(self.trie, prefs, seq, paths)
            if line and played not in line:
                names = sorted({q for info in line.values() for q in info.get("queried", [])
                                if not _PATH_LIKE.match(q)})
                name = names[0] if names else "Your Line"
                alts = self._book_alternatives(board_before, node, line.keys())
                expected = self._ranked(node, line.keys())
                ev = {"kind": "off_line", "label": label, "played": played,
                      "expected": expected, "expected_san": san_list(expected), "opening": name}
                return ([f"{S['book']} OFF YOUR LINE{S['sep']}{name}",
                         f"{S['sub']} You: {label}{S['sep']}Line: {alts}"], ev)
            if line:
                return [], {"kind": "on_line"}

        if played not in children:
            alts = self._book_alternatives(board_before, node, children.keys())
            expected = self._ranked(node, children.keys())
            ev = {"kind": "out_of_book", "label": label, "played": played,
                  "expected": expected, "expected_san": san_list(expected),
                  "opening": self._opening_name(seq)}
            return ([f"{S['book']} OUT OF BOOK{S['sep']}You: {label}{S['sep']}Masters: {alts}"], ev)
        if not (prefs or paths):
            return [], {"kind": "on_line"}  # no repertoire ticked: any book move counts
        return [], {"kind": "in_book"}

    def _book_shares(self, board: chess.Board) -> dict:
        if self.trie is None or self.db is None or board.root().fen() != chess.STARTING_FEN:
            return {}
        node = self.db.get_node_by_path(self.trie, [m.uci() for m in board.move_stack])
        kids = node.get("children") or {}
        total = sum(sum(c.get("stats") or [0]) for c in kids.values())
        if not total:
            return {}
        return {u: round(100 * sum(c.get("stats") or [0]) / total) for u, c in kids.items()}

    # ---- move quality ------------------------------------------------------
    def _quality_feedback(self, board_before: chess.Board, move: chess.Move):
        if self.engine is None:
            return [], None
        limit = chess.engine.Limit(time=self.think)
        best_info = self.engine.analyse(board_before, limit)
        best_pv = best_info.get("pv") or []
        ply = len(board_before.move_stack)
        if not best_pv:
            return [], None
        self._phase = analysis_stats.phase_of(board_before, self._phase)
        if best_pv[0] == move:
            self.cpl.append((ply, 0))  # you played the engine's choice
            b = best_info["score"].pov(self.user_color).score(mate_score=10000)
            self.move_evals.append((self._phase, analysis_stats.clamp_cp(b), analysis_stats.clamp_cp(b)))
            self.evals_by_ply[ply] = (analysis_stats.clamp_cp(b), analysis_stats.clamp_cp(b))
            return [], None
        played_info = self.engine.analyse(board_before, limit, root_moves=[move])
        best = best_info["score"].pov(self.user_color)
        got = played_info["score"].pov(self.user_color)
        # Centipawn loss, Lichess-style: evals capped at +/-1000 before comparing.
        cap = lambda sc: max(-1000, min(1000, sc.score(mate_score=10000)))
        self.cpl.append((ply, max(0, cap(best) - cap(got))))
        self.move_evals.append((self._phase, cap(best), cap(got)))
        self.evals_by_ply[ply] = (cap(best), cap(got))
        drop = (winning_chances(best.score(mate_score=10000))
                - winning_chances(got.score(mate_score=10000)))
        if drop < self.threshold:
            return [], None
        S = self.sym
        if drop >= LEVELS["blunder"]:
            kind = "blunder"
        elif drop >= LEVELS["mistake"]:
            kind = "mistake"
        else:
            kind = "inaccuracy"
        played_pv = played_info.get("pv") or [move]
        header = (f"{S[kind]} {kind.upper()}{S['sep']}{move_label(board_before, move)}"
                  f"{S['sep']}{eval_words(best)} {S['to']} {eval_words(got)}")
        threat = describe_threat(board_before, played_pv, self.user_color)
        better = move_label(board_before, best_pv[0])
        why = explain_move(board_before, best_pv[0], best_pv, best_info["score"],
                           self._book_shares(board_before).get(best_pv[0].uci()))
        msgs = [header]
        if threat:
            msgs.append(f"{S['sub']} Problem: {threat}")
        msgs.append(f"{S['sub']} Better: {better} ({why}) {S['line']} {pv_line(board_before, best_pv)}")
        ev = {"kind": kind, "label": move_label(board_before, move), "played": move.uci(),
              "best": best_pv[0].uci(), "best_san": better,
              "eval_before": fmt_score(best), "eval_after": fmt_score(got)}
        return msgs, ev


# ---- chat commands -----------------------------------------------------------
PIECE_VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
PIECE_NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
              chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}
CENTER = {chess.D4, chess.E4, chess.D5, chess.E5}


PIECE_TITLE = {chess.PAWN: "Pawn", chess.KNIGHT: "Knight", chess.BISHOP: "Bishop",
               chess.ROOK: "Rook", chess.QUEEN: "Queen", chess.KING: "King"}
_NUM = {2: "Two", 3: "Three", 4: "Four", 5: "Five"}


def _counts(board: chess.Board, color: bool) -> dict:
    return {t: len(board.pieces(t, color)) for t in PIECE_VALUE if t != chess.KING}


def material_change(start: chess.Board, end: chess.Board, me: bool):
    """(pieces I lost, pieces I won) between two positions, with even swaps
    (knight for knight) cancelled and promotions accounted for."""
    s_me, e_me = _counts(start, me), _counts(end, me)
    s_op, e_op = _counts(start, not me), _counts(end, not me)
    lost = {t: max(0, s_me[t] - e_me[t]) for t in s_me}
    won = {t: max(0, s_op[t] - e_op[t]) for t in s_op}
    # a promoted pawn isn't "lost"
    promoted_me = sum(max(0, e_me[t] - s_me[t]) for t in e_me if t != chess.PAWN)
    lost[chess.PAWN] = max(0, lost[chess.PAWN] - promoted_me)
    promoted_op = sum(max(0, e_op[t] - s_op[t]) for t in e_op if t != chess.PAWN)
    won[chess.PAWN] = max(0, won[chess.PAWN] - promoted_op)
    for t in lost:  # cancel like-for-like swaps
        n = min(lost[t], won[t])
        lost[t] -= n
        won[t] -= n
    return ({t: n for t, n in lost.items() if n}, {t: n for t, n in won.items() if n})


def pieces_phrase(pieces: dict) -> str:
    parts = []
    for t in sorted(pieces, key=lambda t: -PIECE_VALUE[t]):
        n = pieces[t]
        parts.append(f"a {PIECE_TITLE[t]}" if n == 1 else f"{_NUM.get(n, n)} {PIECE_TITLE[t]}s")
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def trade_phrase(give: dict, get: dict) -> str:
    """'a Queen', 'a Queen for a Knight', 'the Exchange' (rook for a minor piece)."""
    if (give == {chess.ROOK: 1} and len(get) == 1
            and list(get.items())[0] in ((chess.KNIGHT, 1), (chess.BISHOP, 1))):
        return "the Exchange"
    if not get:
        return pieces_phrase(give)
    return f"{pieces_phrase(give)} for {pieces_phrase(get)}"


def _material(board: chess.Board, color: bool) -> int:
    return sum(PIECE_VALUE[p.piece_type] for p in board.piece_map().values() if p.color == color)


def _balance(board: chess.Board, color: bool) -> int:
    return _material(board, color) - _material(board, not color)


def pv_line(board: chess.Board, pv, plies: int = 4) -> str:
    b = board.copy()
    out = []
    for mv in pv[:plies]:
        if mv not in b.legal_moves:
            break
        out.append(move_label(b, mv) if not out or b.turn == chess.WHITE else b.san(mv))
        b.push(mv)
    return " ".join(out)


def explain_move(board: chess.Board, move: chess.Move, pv, score: chess.engine.PovScore,
                 book_share: Optional[int] = None) -> str:
    """Plain-language reasons for a move, from simple, checkable facts."""
    me = board.turn
    reasons = []
    pov = score.pov(me)
    mate = pov.mate()
    if mate is not None and mate > 0:
        reasons.append(f"Forces Mate in {mate}")

    piece = board.piece_at(move.from_square)
    captured = board.piece_at(move.to_square)
    if board.is_en_passant(move):
        captured = chess.Piece(chess.PAWN, not me)

    # Material won/lost over the engine's main line (catches combinations).
    b = board.copy()
    start = _balance(b, me)
    for mv in pv[:6]:
        if mv not in b.legal_moves:
            break
        b.push(mv)
    gain = _balance(b, me) - start
    lost, won = material_change(board, b, me)
    if len(pv) < 3:  # line too short to judge the trade; don't guess
        gain = 0
    if mate is None:
        if gain >= 2 and won:
            reasons.append(f"Wins {trade_phrase(won, lost)}")
        elif captured and gain >= 0:
            reasons.append(f"Takes the {PIECE_TITLE[captured.piece_type]}")
        elif gain <= -2 and lost:
            reasons.append(f"Sacrifices {trade_phrase(lost, won)} for Activity")

    if board.is_castling(move):
        reasons.append("Castles: King Safety, Connects Rooks")
    if move.promotion:
        reasons.append(f"Promotes to a {PIECE_TITLE[move.promotion]}")
    if board.gives_check(move):
        reasons.append("Gives Check")

    # Saves a piece that was hanging or attacked by something cheaper.
    if (piece and piece.piece_type != chess.PAWN and not captured
            and board.is_attacked_by(not me, move.from_square)):
        attackers = board.attackers(not me, move.from_square)
        cheapest = min(PIECE_VALUE[board.piece_at(sq).piece_type] or 99 for sq in attackers)
        if not board.is_attacked_by(me, move.from_square) or cheapest < PIECE_VALUE[piece.piece_type]:
            reasons.append(f"Saves the Attacked {PIECE_TITLE[piece.piece_type]}")

    # New threats against undefended or more valuable enemy pieces.
    after = board.copy()
    after.push(move)
    if piece:
        threats = []
        for sq in after.attacks(move.to_square):
            target = after.piece_at(sq)
            if not target or target.color == me or target.piece_type == chess.KING:
                continue
            if (PIECE_VALUE[target.piece_type] > PIECE_VALUE[piece.piece_type]
                    or not after.is_attacked_by(not me, sq)):
                threats.append(f"{PIECE_TITLE[target.piece_type]} on {chess.square_name(sq)}")
        if threats:
            reasons.append("Attacks the " + " and the ".join(threats[:2]))

    # Opening principles.
    if piece and board.fullmove_number <= 12:
        home_rank = 0 if me == chess.WHITE else 7
        if (piece.piece_type in (chess.KNIGHT, chess.BISHOP)
                and chess.square_rank(move.from_square) == home_rank):
            reasons.append(f"Develops the {PIECE_TITLE[piece.piece_type]}")
        if piece.piece_type == chess.PAWN and move.to_square in CENTER:
            reasons.append("Claims the Centre")
    if book_share:
        reasons.append(f"Book {book_share}%")

    if not reasons:
        reasons.append("Quiet Improving Move")
    return ", ".join(reasons[:3])


def describe_threat(board_before: chess.Board, played_pv, user_color: bool) -> Optional[str]:
    """What goes wrong after your move: the opponent's best reply and its effect."""
    if len(played_pv) < 2:
        return None
    b = board_before.copy()
    if played_pv[0] not in b.legal_moves:
        return None
    b.push(played_pv[0])
    reply = played_pv[1]
    if reply not in b.legal_moves:
        return None
    reply_label = move_label(b, reply)
    start = _balance(board_before, user_color)
    line = board_before.copy()
    for mv in played_pv[:7]:
        if mv not in line.legal_moves:
            break
        line.push(mv)
        if line.is_checkmate():
            plies = len(line.move_stack) - len(board_before.move_stack)
            return f"{reply_label} Leads to Mate ({pv_line(board_before.copy(), played_pv, plies)})"
    loss = start - _balance(line, user_color)
    lost, won = material_change(board_before, line, user_color)
    if loss >= 1 and lost:
        return f"After {reply_label} You Lose {trade_phrase(lost, won)}"
    return f"After {reply_label} the Position Turns Against You"


def _coach_best(self, board: chess.Board):
    if board.is_game_over():
        self.say("Game Is Over.")
        return
    if board.turn != self.user_color:
        self.say("It's My Move - Type --best Again After I Play.")
        return
    engine = self._ensure_engine()
    if engine is None:
        self.say("Analysis Engine Unavailable.")
        return
    infos = engine.analyse(board, chess.engine.Limit(time=self.best_time), multipv=3)
    if isinstance(infos, dict):
        infos = [infos]

    shares = self._book_shares(board)

    S = self.sym
    for i, info in enumerate(infos[:3]):
        pv = info.get("pv") or []
        if not pv:
            continue
        mv = pv[0]
        score = info["score"]
        why = explain_move(board, mv, pv, score, shares.get(mv.uci()))
        self.say(f"{S['nums'][i]} {move_label(board, mv)} ({eval_words(score.pov(self.user_color))})"
                 f"{S['sep']}{why} {S['line']} {pv_line(board, pv)}")


def _handle_command(self, text: str, board: chess.Board) -> None:
    cmd = text.strip().lower()
    if not cmd.startswith(("--", "/")):
        return
    cmd = cmd.lstrip("-/")
    if getattr(self.profile, "serious", False):
        if cmd in ("best", "help"):
            self.say("Commands Are Off in Championship Games - Good Luck!")
        return
    try:
        if cmd == "best":
            self.best_moves(board)
        elif cmd == "help":
            self.say("Commands: --best = Top 3 Moves for You Now, With Reasons.")
    except Exception as e:
        print(f"[coach] command {cmd} failed: {e}")


Coach.best_moves = _coach_best
Coach.handle_command = _handle_command
