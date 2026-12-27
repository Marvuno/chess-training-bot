#!/usr/bin/env python3
import os
import sys
import shutil
import threading
import time
import traceback
from typing import Optional

# ---- new imports for retry logic ----
import requests
from requests import HTTPError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import webbrowser
from berserk.exceptions import ResponseError

# When executed directly, add project root so absolute imports work
if __package__ is None or __package__ == "":
    sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# optional .env support
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv() -> None:
        pass

try:
    import berserk
except ImportError:
    berserk = None

try:
    import chess
    import chess.engine
except ImportError:
    chess = None

from chess_trainer.bot.bot_profile import BotProfile
from chess_trainer.bot import strength, coach, game_line
from chess_trainer.training import training_log
from chess_trainer.openings import book_deepening
from chess_trainer.review import analysis_stats
from chess_trainer.bot import tournament, tournament_styles
from chess_trainer.config import BOT_NAME
from chess_trainer.bot import maia
import dataclasses
import random
from chess_trainer.openings import lichess_openings_explorer

load_dotenv()
API_TOKEN = os.getenv("LICHESS_BOT_TOKEN")
OUR_NAME = os.getenv("LICHESS_BOT_NAME")
TIME_PER_MOVE = 2

def find_stockfish_binary() -> Optional[str]:
    """Locate a Stockfish binary, or return ``None`` if none is installed.

    The UI needs to render even when the engine is missing, so this no longer
    raises; callers that actually need the engine (``play_game``) check for
    ``None`` and fail loudly there instead.
    """
    from chess_trainer.config import stockfish_path
    return stockfish_path()


def stockfish_version(path: Optional[str] = None) -> Optional[str]:
    """Return the Stockfish version string (e.g. ``"16"``), or ``None``.

    Runs the binary with a ``uci`` handshake and parses the ``id name`` line.
    """
    path = path or STOCKFISH_PATH
    if not path:
        return None
    try:
        import subprocess

        proc = subprocess.run(
            [path],
            input="uci\nquit\n",
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.lower().startswith("id name ") and "stockfish" in line.lower():
            # "id name Stockfish 16" / "id name Stockfish 16.1"
            return line.split("Stockfish", 1)[1].strip() or None
    return None


STOCKFISH_PATH = find_stockfish_binary()

# ---- set up berserk with a retrying session ----
if berserk is not None and API_TOKEN:
    # create a requests.Session with retries
    base_session = requests.Session()
    retry_strategy = Retry(
        total=5,
        backoff_factor=0.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["HEAD", "GET", "OPTIONS", "POST"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    base_session.mount("http://", adapter)
    base_session.mount("https://", adapter)

    # TokenSession wraps base_session internally; we monkey‑patch it:
    token_sess = berserk.TokenSession(API_TOKEN)
    token_sess.session = base_session

    session = token_sess
    client = berserk.Client(session=session)
else:
    session = client = None

# The bot's own name: LICHESS_BOT_NAME, or asked from Lichess (it owns the token).
if not OUR_NAME and client is not None:
    try:
        OUR_NAME = client.account.get().get("username")
        if OUR_NAME:
            os.environ["LICHESS_BOT_NAME"] = OUR_NAME
            print(f"[bot] bot account: {OUR_NAME}")
    except Exception as e:  # offline at start: colour checks fall back to your username
        print(f"[bot] could not read the bot's name from Lichess ({e}); set LICHESS_BOT_NAME in .env")

###############################################
#   Robust streaming helpers with backoff
###############################################

def robust_stream_incoming_events():
    backoff = 5
    while True:
        try:
            for event in client.bots.stream_incoming_events():
                yield event
            backoff = 5
            time.sleep(2)  # stream closed normally: brief pause, never a tight reconnect loop
        except Exception as e:
            print(f"[stream_incoming_events] error: {e}; reconnecting in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)

def robust_stream_game_state(game_id):
    backoff = 5
    while True:
        try:
            for ev in client.bots.stream_game_state(game_id):
                yield ev
            backoff = 5
            time.sleep(2)  # stream closed normally: brief pause, never a tight reconnect loop
        except Exception as e:
            print(f"[stream_game_state] error: {e}; reconnecting in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)

###############################################
#   Decorated move sender with retry
###############################################

def lichess_moves(game_id: str) -> Optional[list]:
    """The game's moves as Lichess has them right now (UCI), or None."""
    if session is None:
        return None
    try:
        r = session.get(f"https://lichess.org/game/export/{game_id}",
                        params={"moves": "true", "clocks": "false", "evals": "false", "opening": "false"},
                        headers={"Accept": "application/json"}, timeout=15)
        if r.status_code != 200:
            return None
        b = chess.Board()
        out = []
        for san in (r.json().get("moves") or "").split():
            mv = b.parse_san(san)
            out.append(mv.uci())
            b.push(mv)
        return out
    except Exception as e:
        print(f"[move] couldn't read the game from Lichess: {e}")
        return None


def _send(game_id: str, uci: str, offer_draw: bool) -> tuple:
    """(ok, error text) for one move request."""
    if session is None:
        return False, "no Lichess session"
    try:
        r = session.post(f"https://lichess.org/api/bot/game/{game_id}/move/{uci}",
                         params={"offeringDraw": "true"} if offer_draw else None, timeout=15)
        return r.status_code == 200, f"HTTP {r.status_code}: {r.text[:160]}"
    except Exception as e:
        return False, str(e)


def make_move_on_board(board, game_id, chosen_move_uci, offer_draw=False) -> bool:
    """Send a move; True when Lichess has it. Never sends a move twice: after a
    failed request it reads the game back from Lichess and checks whether the move
    went through anyway (or whether it is no longer the bot's turn)."""
    mine = [m.uci() for m in board.move_stack]
    for attempt in range(3):
        ok, err = _send(game_id, chosen_move_uci, offer_draw)
        if ok:
            board.push_uci(chosen_move_uci)
            return True
        print(f"[move] {chosen_move_uci}{' (with draw offer)' if offer_draw else ''} rejected: {err}")
        if offer_draw:
            offer_draw = False  # Lichess may refuse the offer itself; send the plain move next
        live = lichess_moves(game_id)
        if live is not None:
            if live[:len(mine) + 1] == mine + [chosen_move_uci]:
                board.push_uci(chosen_move_uci)  # it went through after all
                return True
            if len(live) != len(mine):
                print(f"[move] Lichess is at a different move ({len(live)} vs {len(mine)} half-moves); waiting for the next update")
                return False
        time.sleep(1 + attempt)
    return False

###############################################
#   Core Bot Logic
###############################################

DRILL_MOVES = int(os.getenv("DRILL_MOVES", "12"))
# Sideline mode: chance per book move of playing a rarer-but-sound move
# instead (at most once per game).
SIDELINE_CHANCE = float(os.getenv("SIDELINE_CHANCE", "0.12"))

# Draws, only when there is nothing left to play for:
#  - accept your offer in a dead position, or in an ENDGAME that is level
#    (|eval| <= DRAW_ACCEPT_CP) and has stayed level for DRAW_ACCEPT_LEVEL_MOVES
#    of the bot's moves; also when the bot is clearly lost (<= DRAW_ACCEPT_LOSING_CP)
#  - offer one itself after DRAW_OFFER_MOVES level endgame moves (|eval| <= DRAW_OFFER_CP)
# A level middlegame is never a draw: there is still play in it.
DRAW_ACCEPT_CP = int(os.getenv("DRAW_ACCEPT_CP", "50"))
DRAW_ACCEPT_LEVEL_MOVES = int(os.getenv("DRAW_ACCEPT_LEVEL_MOVES", "5"))
DRAW_ACCEPT_LOSING_CP = int(os.getenv("DRAW_ACCEPT_LOSING_CP", "-300"))
DRAW_OFFER_MOVES = int(os.getenv("DRAW_OFFER_MOVES", "10"))
DRAW_OFFER_CP = int(os.getenv("DRAW_OFFER_CP", "25"))
DRAW_OFFER_MIN_MOVE = int(os.getenv("DRAW_OFFER_MIN_MOVE", "30"))
# ...and only when nothing is happening: no capture or pawn move for this many moves
DRAW_QUIET_MOVES = int(os.getenv("DRAW_QUIET_MOVES", "10"))
DRAW_OFFER_GAP = int(os.getenv("DRAW_OFFER_GAP", "20"))  # moves to wait after you decline

# Resigning: when the bot's full-strength eval stays at or below RESIGN_CP for
# RESIGN_MOVES of its moves in a row AND the win is easy for a human: you have a
# queen or rook, or pawns that can promote. Hard technical mates (bishop + knight,
# two bishops, with no pawns) are played out so you have to prove them.
RESIGN = (os.getenv("RESIGN") or "on").strip().lower() not in ("off", "0", "false", "no")
RESIGN_CP = int(os.getenv("RESIGN_CP", "-1000"))
RESIGN_MOVES = int(os.getenv("RESIGN_MOVES", "3"))


def easy_win_for(board: chess.Board, color: bool) -> bool:
    """Can a club player convert this without special technique?"""
    return bool(board.pieces(chess.QUEEN, color) or board.pieces(chess.ROOK, color)
                or board.pieces(chess.PAWN, color))


def lichess_post(path: str, params: Optional[dict] = None) -> bool:
    """POST to a Lichess bot endpoint that berserk doesn't wrap (draw offers)."""
    if session is None:
        return False
    try:
        r = session.post(f"https://lichess.org{path}", params=params, timeout=15)
        if r.status_code != 200:
            print(f"[draw] {path} -> {r.status_code} {r.text[:120]}")
        return r.status_code == 200
    except Exception as e:
        print(f"[draw] {path} failed: {e}")
        return False


def _inside_ticked_opening(seq, bot_profile, db, trie) -> bool:
    """True once the game has actually reached one of your ticked openings, so a
    sideline is a variation *within* it rather than a different opening."""
    white, black = bot_profile.get_clean_openings()
    wpath, bpath = bot_profile.get_opening_paths()
    names = [n.lower() for n in white + black if n]
    paths = [p.replace(",", " ").split() for p in wpath + bpath if p]
    if not names and not paths:
        return len(seq) >= 6  # nothing ticked: only after the first 3 moves each
    for p in paths:
        if len(seq) >= len(p) and seq[:len(p)] == p:
            return True
    current = (db.get_opening_name_for_moves(trie, seq) or "").lower()
    return any(n in current for n in names)


def pick_sideline(board, main_move: str, coach_, bot_profile=None) -> Optional[str]:
    """An offbeat move inside your opening, from two sources:
      * club level - common in 1800-2500 Lichess games (5%+) but rare among
        masters (<10%); may be slightly dubious, like the real thing
        (within 1.5 pawns of best, never worse than -1.2 for the bot);
      * rare master moves (1%+ of master games, not the top two); must be
        sound (within 0.4 pawns of best, not worse than -0.5).
    Club-level moves are preferred when available."""
    db = lichess_openings_explorer.local_db
    trie = lichess_openings_explorer._LOCAL_BOOK
    if db is None or trie is None:
        return None
    seq = [m.uci() for m in board.move_stack]
    if bot_profile is not None and not _inside_ticked_opening(seq, bot_profile, db, trie):
        return None
    node = db.get_node_by_path(trie, seq)
    kids = node.get("children") or {}
    total = sum(sum(c.get("stats") or [0]) for c in kids.values())
    legal = {m.uci() for m in board.legal_moves}

    rare = []
    if total and len(kids) >= 2:
        ranked = sorted(kids, key=lambda u: -sum(kids[u].get("stats") or [0]))
        rare = [u for u in ranked[2:] if 0.01 <= sum(kids[u].get("stats") or [0]) / total < 0.10]
        rare = [u for u in rare if u != main_move and u in legal]

    club = []
    try:
        from chess_trainer.openings import club_db
        cmoves = club_db.moves(seq) or []
        ctotal = sum(m["games"] for m in cmoves)
        for m in cmoves:
            u = m["uci"]
            cshare = m["games"] / ctotal if ctotal else 0
            mshare = (sum(kids[u].get("stats") or [0]) / total) if (total and u in kids) else 0
            if u in legal and u != main_move and cshare >= 0.05 and mshare < 0.10:
                club.append(u)
    except Exception as e:
        print(f"[sideline] club lookup skipped: {e}")

    candidates = list(dict.fromkeys(club + rare))
    if not candidates:
        return None
    eng = coach_._ensure_engine() if coach_ is not None else None
    if eng is None:
        return None
    me = board.turn
    try:
        roots = [chess.Move.from_uci(u) for u in candidates + [main_move]]
        infos = eng.analyse(board, chess.engine.Limit(time=0.4), multipv=len(roots), root_moves=roots)
    except Exception as e:
        print(f"[sideline] check failed: {e}")
        return None
    scores = {}
    for info in (infos if isinstance(infos, list) else [infos]):
        pv = info.get("pv") or []
        if pv:
            scores[pv[0].uci()] = info["score"].pov(me).score(mate_score=10000)
    if not scores:
        return None
    best = max(scores.values())
    ok_club = [u for u in club if u in scores and scores[u] >= best - 150 and scores[u] >= -120]
    ok_rare = [u for u in rare if u in scores and scores[u] >= best - 40 and scores[u] >= -50]
    if ok_club and (not ok_rare or random.random() < 0.65):
        pick = random.choice(ok_club)
        print(f"[sideline] club-level move {pick}")
        return pick
    if ok_rare:
        pick = random.choice(ok_rare)
        print(f"[sideline] rare master move {pick}")
        return pick
    return None


def _bot_game_book_exit(moves, user_color, coach_) -> Optional[dict]:
    ex = analysis_stats.book_exit(moves, lichess_openings_explorer._LOCAL_BOOK,
                                  lichess_openings_explorer.local_db, user_color)
    if ex is not None:
        ex["eval"] = coach_.eval_at_ply(ex["ply"] + 1)
    return ex


def _player_id(side: dict) -> Optional[str]:
    return (side or {}).get("id")


def play_game(game_id, bot_profile: BotProfile):
    if not STOCKFISH_PATH:
        raise FileNotFoundError(
            "Could not locate the Stockfish binary! Please install it or set STOCKFISH_PATH."
        )
    engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
    coach_ = None
    maia_eng = None
    predict_eng = None   # Aggressive style: Maia at YOUR rating, to guess your replies
    try:
        stream = robust_stream_game_state(game_id)

        # handle initial state
        start = next(stream)
        # Each game works on its own copy of the settings, narrowed to ONE opening.
        bot_profile = dataclasses.replace(bot_profile)
        bot_profile.determine_color_and_opp_rating(start)
        tinfo = tournament.game_info(game_id)
        if tinfo:
            style_note = tournament_styles.apply_style(bot_profile, tinfo)
            print(f"[tournament] {tinfo['label']} game {tinfo['number']}: {style_note}")
            try:
                client.bots.post_message(
                    game_id, f"{tinfo['label']} - Game {tinfo['number']} - {tournament.STYLES[tinfo['style']]['name']}. "
                             f"Your Record: {tinfo['score']} (W-D-L). First to "
                             f"{tournament.WINS_NEEDED} Wins. Championship Rules: No Coach, No Commands. Good Luck!")
            except Exception:
                pass
        # Competitor Analysis rehearsal: Castle plays the scouted player's opening moves
        try:
            from chess_trainer.review import scout
            rehearsal = None if tinfo else scout.rehearsal_for(game_id)
        except Exception as e:
            print(f"[scout] rehearsal lookup failed: {e}")
            rehearsal = None
        rehearsal_lines = (rehearsal["lines"]["white" if bot_profile.our_color == chess.WHITE else "black"]
                           if rehearsal else [])
        rehearsal_state = {"left": not rehearsal_lines}
        start_moves = start.get("state", {}).get("moves", "").split()
        # When the bot is Black and the game hasn't started, wait for your first
        # move so the opening it picks actually fits it.
        defer_line = (bot_profile.our_color == chess.BLACK and not start_moves)
        line = {"name": None, "path": [], "kind": "none"}

        def pick_line(prefix):
            nonlocal line
            line = game_line.choose(bot_profile, lichess_openings_explorer._LOCAL_BOOK,
                                    lichess_openings_explorer.local_db, prefix)
            game_line.apply_to_profile(bot_profile, line)
            print(f"Game opening ({line['kind']}): {line['name'] or 'custom line'} "
                  f"{game_line.line_san(line['path'], 99)}")

        if rehearsal:
            defer_line = False  # their own repertoire replaces the day's opening line
            print(f"[scout] rehearsal: playing like {rehearsal['name']} ({len(rehearsal_lines)} games with this colour)")
        elif not defer_line:
            pick_line(start_moves)
        user_color = not bot_profile.our_color
        user_color_name = "white" if user_color == chess.WHITE else "black"
        opponent = _player_id(start.get(user_color_name)) or "unknown"

        # Who picks the moves after the opening: Stockfish (default) or Maia-3 (optional add-on).
        # A Championship fixes it for all its games; otherwise the Play page setting.
        kind = (tinfo or {}).get("opponent") or getattr(bot_profile, "opponent", "stockfish")
        maia_note = None
        if kind == "maia":
            try:
                maia_eng = maia.start()
            except Exception as e:
                print(f"[maia] couldn't start Maia-3, playing Stockfish instead: {e}")
                maia_note = "Maia Couldn't Start - Playing Stockfish This Game."
                kind = "stockfish"

        # Strength comes from the saved, self-calibrating rating for that engine (+ slider offset).
        base_rating = strength.current_rating(kind)
        # Championship: the bot plays a little above its rating (TOURNAMENT_LEVEL_UP, default +50)
        level_up = tournament.LEVEL_UP if tinfo else 0
        settings = strength.settings_for(base_rating + bot_profile.challenge + level_up, TIME_PER_MOVE)
        engine.configure({"Threads": 4})
        strength.configure_engine(engine, settings)
        played_at = settings.rating
        if kind == "maia":
            played_at = strength._clamp(base_rating + bot_profile.challenge + level_up, "maia")
            maia.configure(maia_eng, played_at, base_rating)
        engine_name = "Maia" if kind == "maia" else "Stockfish"
        if getattr(bot_profile, "aggressive", False) and maia.available():
            try:
                predict_eng = maia.start()
                maia.configure(predict_eng, base_rating if kind == "maia" else strength.current_rating("maia"), played_at)
            except Exception as e:
                print(f"[aggressive] Maia for reply guesses unavailable, using the only-move check: {e}")
                predict_eng = None
        print(
            f"Playing as {'White' if bot_profile.our_color else 'Black'} vs {opponent}; "
            f"{engine_name} rating {base_rating}, playing at {played_at}"
            + (f" (random-move chance {settings.random_move_prob:.0%})"
               if settings.random_move_prob and kind == "stockfish" else "")
        )
        if maia_note:
            try:
                client.bots.post_message(game_id, maia_note)
            except Exception:
                pass

        coach_ = coach.Coach(
            client, game_id, user_color, bot_profile,
            lichess_openings_explorer._LOCAL_BOOK, lichess_openings_explorer.local_db,
            STOCKFISH_PATH,
        )
        drill = bool(getattr(bot_profile, "drill", False))
        drill_plies = DRILL_MOVES * 2
        if coach_.enabled:
            mode = f" Drill: Opening Only, Stops at Move {DRILL_MOVES}." if drill else ""
            coach_.say(f"Coach On. {BOT_NAME} Plays With {engine_name} at {played_at}.{mode} Type --best on Your Turn for the Top 3 Moves.")

        def announce_line():
            if not line["path"]:
                return
            # Deepen whichever opening this game uses (random picks too), once.
            target = line["name"] or ",".join(line["path"])
            note = book_deepening.start([target])
            if coach_.enabled:
                label = line["name"] or "Custom Line"
                how = " (Random Pick)" if line["kind"] == "random" else ""
                coach_.say(f"{coach_.sym['target']} Today's Opening{how}: {label}"
                           f"{coach_.sym['sep']}{game_line.line_san(line['path'])}")
                reach = book_deepening.book_reach(line["path"])
                if reach:
                    status = " - Deepening Now, Goes Deeper Shortly" if note else ""
                    coach_.say(f"{coach_.sym['book']} Book Covers This Line to Move {(reach + 1) // 2}{status}.")

        if not defer_line:
            announce_line()
        if rehearsal and coach_.enabled:
            coach_.say(f"Rehearsal: {BOT_NAME} Plays {rehearsal['name']}'s Openings, Picked by How Often They "
                       f"Chose Them ({len(rehearsal_lines)} Games With This Colour), Then Plays Normally.")

        sideline_info = {"used": None}
        draw_state = {"level_streak": 0, "last_offer": None, "handled_ply": None, "lost_streak": 0, "resigned": False}

        def bot_eval(board) -> Optional[int]:
            """Full-strength eval from the bot's side (coach's engine if running)."""
            key = board.fen()
            if draw_state.get("eval_fen") == key:
                return draw_state.get("eval_cp")
            eng = (coach_._ensure_engine() if coach_ is not None else None) or engine
            try:
                info = eng.analyse(board, chess.engine.Limit(time=0.3), game=object())
                cp = info["score"].pov(bot_profile.our_color).score(mate_score=10000)
                draw_state["eval_fen"], draw_state["eval_cp"] = key, cp
                return cp
            except Exception as e:
                print(f"[draw] eval failed: {e}")
                return None

        def is_endgame(board) -> bool:
            return analysis_stats.phase_of(board, analysis_stats.MIDDLEGAME) == analysis_stats.ENDGAME

        def maybe_resign(board) -> bool:
            """Before each bot move (from move 15): resign a hopeless position the
            user can win easily. True = resigned."""
            if not RESIGN or drill or board.fullmove_number < 15:
                return False
            cp = bot_eval(board)
            draw_state["last_cp"] = cp
            if cp is not None and cp <= RESIGN_CP and easy_win_for(board, user_color):
                draw_state["lost_streak"] += 1
            else:
                draw_state["lost_streak"] = 0
            if draw_state["lost_streak"] < RESIGN_MOVES:
                return False
            mate = cp is not None and cp <= -9000
            try:
                client.bots.post_message(game_id, "I Resign - Well Played! " + (
                    "Forced Mate on the Board." if mate else f"({cp / 100:+.1f} for Me)"))
            except Exception:
                pass
            try:
                client.bots.resign_game(game_id)
                draw_state["resigned"] = True
                print(f"[resign] bot resigned at {cp}")
                return True
            except Exception as e:
                print(f"[resign] couldn't resign: {e}")
                return False

        def track_level(board) -> None:
            """Before each bot move: count how long an endgame has stayed level."""
            if drill or not is_endgame(board):
                draw_state["level_streak"] = 0
                return
            cp = bot_eval(board)
            draw_state["last_cp"] = cp
            if cp is None or abs(cp) > max(DRAW_OFFER_CP, DRAW_ACCEPT_CP):
                draw_state["level_streak"] = 0
            elif abs(cp) <= DRAW_OFFER_CP:
                draw_state["level_streak"] += 1

        def answer_draw_offer(board) -> bool:
            """Decide on your draw offer. True = accepted."""
            if board.is_insufficient_material() or board.can_claim_draw():
                ok, msg = True, "Fair Enough - It's a Draw."
            else:
                cp = bot_eval(board)
                streak = draw_state["level_streak"]
                if cp is None:
                    ok, msg = False, "Draw Declined - Let's Play On."
                elif cp <= DRAW_ACCEPT_LOSING_CP:
                    ok, msg = True, f"Draw Accepted - I'm Struggling Here ({cp / 100:+.1f} for Me)."
                elif not is_endgame(board):
                    ok, msg = False, f"Draw Declined - Still Plenty to Play For ({cp / 100:+.1f})."
                elif abs(cp) > DRAW_ACCEPT_CP:
                    ok, msg = False, f"Draw Declined - {'I Still Have Chances' if cp > 0 else 'Still Play Left'} ({cp / 100:+.1f} for Me)."
                elif streak < DRAW_ACCEPT_LEVEL_MOVES:
                    ok, msg = False, (f"Draw Declined - Level ({cp / 100:+.1f}), but Let's See if Either Side Can Make "
                                      f"Progress. Offer Again in a Few Moves.")
                else:
                    ok, msg = True, f"Draw Accepted - Level Endgame With Nothing Left to Play For ({cp / 100:+.1f})."
            lichess_post(f"/api/bot/game/{game_id}/draw/{'yes' if ok else 'no'}")
            try:
                client.bots.post_message(game_id, msg)
            except Exception:
                pass
            print(f"[draw] your offer: {'accepted' if ok else 'declined'}")
            return ok

        def want_to_offer_draw(board) -> bool:
            """Offer a draw after DRAW_OFFER_MOVES level endgame moves."""
            if drill or board.fullmove_number < DRAW_OFFER_MIN_MOVE:
                return False
            last = draw_state["last_offer"]
            quiet = board.halfmove_clock >= 2 * DRAW_QUIET_MOVES  # no capture / pawn move lately
            if (draw_state["level_streak"] >= DRAW_OFFER_MOVES and quiet
                    and (last is None or board.fullmove_number - last >= DRAW_OFFER_GAP)):
                draw_state["last_offer"] = board.fullmove_number
                return True
            return False

        move_lock = threading.Lock()

        def retry_after_failed_send():
            """A move couldn't be sent and Lichess won't send another update while
            it waits for us: try again from Lichess's own copy of the game."""
            draw_state["retrying"] = True
            try:
                _retry_loop()
            finally:
                draw_state["retrying"] = False

        def _retry_loop():
            for wait in [5] * 24:  # every 5 seconds, for up to 2 minutes
                time.sleep(wait)
                live = lichess_moves(game_id)
                if live is None:
                    continue
                b = chess.Board()
                for u in live:
                    b.push_uci(u)
                if b.is_game_over() or b.turn != bot_profile.our_color:
                    return
                if draw_state.get("moved_at") == len(b.move_stack):
                    return  # the main loop already moved
                print(f"[move] retrying after a failed send (half-move {len(b.move_stack)})")
                bot_move(b)
                if draw_state.get("moved_at") == len(b.move_stack):
                    return

        def bot_move(board):
            with move_lock:
                _bot_move(board)

        def _bot_move(board):
            if draw_state.get("moved_at") == len(board.move_stack):
                return  # already moved from this position
            if draw_state["resigned"] or maybe_resign(board):
                return
            chosen, source = None, "book"
            if not rehearsal_state["left"]:
                chosen = scout.rehearsal_move(rehearsal_lines, [m.uci() for m in board.move_stack])
                if chosen:
                    source = "rehearsal"
                else:
                    rehearsal_state["left"] = True
                    if coach_.enabled:
                        coach_.say(f"{rehearsal['name']} Never Reached This Position in Their Games - "
                                   f"{BOT_NAME} Plays Normally From Move {board.fullmove_number}.")
            if not chosen:
                chosen = lichess_openings_explorer.get_book_move(board, bot_profile)
                source = "book"
            if (chosen and source == "book" and getattr(bot_profile, "sideline", False) and not sideline_info["used"]
                    and not getattr(bot_profile, "main_line_only", False)
                    and random.random() < (getattr(bot_profile, "sideline_chance", None) or SIDELINE_CHANCE)):
                alt = pick_sideline(board, chosen, coach_, bot_profile)
                if alt:
                    sideline_info["used"] = coach.move_label(board, chess.Move.from_uci(alt))
                    chosen, source = alt, "sideline"
            if not chosen:
                chosen = None
                extra = []
                if kind == "maia":
                    try:
                        chosen = maia.choose_move(maia_eng, board)
                        if getattr(bot_profile, "aggressive", False):
                            extra = maia.top_moves(maia_eng, board, 5)   # other human-like tries
                    except Exception as e:
                        print(f"[maia] move failed, Stockfish moves instead: {e}")
                        chosen = None
                chosen = chosen or strength.choose_move(engine, board, settings)
                if getattr(bot_profile, "aggressive", False):
                    # the normal move above sets the strength; a trap may replace it (never a much better move)
                    try:
                        predict = (lambda b: maia.top_moves(predict_eng, b, 5)) if predict_eng else None
                        chosen = tournament_styles.trap_move(board, chosen, coach_._ensure_engine(), predict,
                                                             extra) or chosen
                    except Exception as e:
                        print(f"[aggressive] trap check failed, normal move: {e}")
                source = "engine"
                if not sideline_info.get("engine_notified"):
                    sideline_info["engine_notified"] = True
                    if coach_.enabled:
                        db = lichess_openings_explorer.local_db
                        trie = lichess_openings_explorer._LOCAL_BOOK
                        node = (db.get_node_by_path(trie, [m.uci() for m in board.move_stack])
                                if db is not None and trie is not None else {})
                        why = ("We Left Today's Opening Line" if node.get("children")
                               else "Opening Book Ended")
                        coach_.say(f"{coach_.sym['book']} {why} at Move {board.fullmove_number}"
                                   f" - I'm Playing {engine_name} From Here.")
            track_level(board)
            offer = source == "engine" and want_to_offer_draw(board)
            draw_state["moved_at"] = len(board.move_stack)
            try:
                sent = make_move_on_board(board, game_id, chosen, offer_draw=offer)
            except Exception as e:  # never let one failed request end the game
                print(f"[move] could not send {chosen}: {e}")
                sent = False
            if not sent:
                draw_state["moved_at"] = None
                if not draw_state.get("retrying"):
                    threading.Thread(target=retry_after_failed_send, daemon=True).start()
                return
            if offer:
                try:
                    client.bots.post_message(game_id, "This Endgame Is Level - I'm Offering a Draw (Press \u00bd to Accept).")
                except Exception:
                    pass
            print(f"-> ({source}) {chosen}" + (" [draw offered]" if offer else ""))

        drill_state = {"done": False}

        def maybe_finish_drill(board):
            if not drill or drill_state["done"] or len(board.move_stack) < drill_plies:
                return
            drill_state["done"] = True
            summ = coach_.summary()
            mistakes = sum(1 for e in summ["events"] if e.get("kind") in ("mistake", "blunder"))
            slips = [e for e in summ["events"] if e.get("kind") in ("off_line", "out_of_book")]
            line = (f"In Line {summ['line_hits']}/{summ['line_moves']}" if summ["line_moves"]
                    else "No Line Moves Checked")
            first = f"{coach_.sym['sep']}First Slip {slips[0]['label']}" if slips else ""
            coach_.say(f"DRILL DONE (Move {DRILL_MOVES}){coach_.sym['sep']}{line}{first}"
                       f"{coach_.sym['sep']}{mistakes} Mistake(s). Ending the Game - Challenge Again for the Next Rep.")
            try:
                client.bots.resign_game(game_id)
            except Exception as e:
                print(f"[drill] couldn't resign: {e}")

        # rebuild board
        board = chess.Board()
        for uci in start.get("state", {}).get("moves", "").split():
            board.push_uci(uci)
        seen_plies = len(board.move_stack)  # don't coach moves made before we joined

        if board.turn == bot_profile.our_color and not board.is_game_over():
            bot_move(board)
            maybe_finish_drill(board)
        else:
            print("Waiting for opponent...")

        status = start.get("state", {}).get("status", "started")
        winner = start.get("state", {}).get("winner")

        # main loop
        for ev in stream:
            if ev.get("type") == "chatLine":
                # Chat commands from the human player, e.g. "/best".
                if (ev.get("room") == "player"
                        and (ev.get("username") or "").casefold() == opponent.casefold()):
                    coach_.handle_command(ev.get("text") or "", board)
                continue
            if ev.get("type") != "gameState":
                continue

            status = ev.get("status")
            winner = ev.get("winner")
            if status != "started":
                print(f"Game ended: status={status}, winner={winner or 'none'}")
                break

            board.reset()
            for uci in ev["moves"].split():
                board.push_uci(uci)

            # your draw offer (Lichess sets wdraw / bdraw on the game state)
            if ev.get("wdraw" if user_color == chess.WHITE else "bdraw") and not drill \
                    and draw_state["handled_ply"] != len(board.move_stack):
                draw_state["handled_ply"] = len(board.move_stack)
                if answer_draw_offer(board):
                    continue  # the game ends; wait for the final state

            if board.turn == bot_profile.our_color:
                # Lichess also sends a game state for draw offers / declines and clock
                # updates. If the bot already moved from this exact position, its move is
                # just not echoed back yet: don't move twice (that caused retry errors).
                if draw_state.get("moved_at") == len(board.move_stack):
                    continue
                if defer_line:
                    defer_line = False
                    pick_line([m.uci() for m in board.move_stack])
                    announce_line()
                if len(board.move_stack) > seen_plies:
                    coach_.on_user_move(board)
                seen_plies = len(board.move_stack)
                maybe_finish_drill(board)
                if drill_state["done"]:
                    continue  # resigned; wait for the final state
                bot_move(board)
                seen_plies = len(board.move_stack)
                maybe_finish_drill(board)

        # ---- update the saved strength rating ----
        score = strength.score_for_player(status, winner, user_color_name)
        if len(board.move_stack) < 2:
            score = None  # ended before both sides moved: treated as aborted, never recorded
        allowed = bot_profile.normalized_allowed_username()

        # ---- rating update first, so the log can show the change ----
        rating_after = None
        if score is None:
            print("No result to record (aborted/unfinished).")
        elif drill:
            print("Drill game: bot rating not changed.")
            if sideline_info["used"] and coach_.enabled:
                coach_.say(f"FYI: I Played a Sideline This Game ({sideline_info['used']}).")
        elif allowed and opponent.casefold() != allowed:
            print(f"Not updating bot rating: opponent {opponent} isn't {bot_profile.allowed_username}.")
        else:
            old, rating_after = strength.record_result(game_id, opponent, score, played_at, user_color_name, kind)
            print(f"{engine_name} rating {old} -> {rating_after}")
            if coach_ is not None and coach_.enabled:
                extra = f" I Played a Sideline at {sideline_info['used']}." if sideline_info["used"] else ""
                coach_.say(f"Good Game. {BOT_NAME}'s {engine_name} Rating {old} -> {rating_after}.{extra}")

        # ---- training log (report card) ----
        if score is not None and not (allowed and opponent.casefold() != allowed):
            try:
                moves = [m.uci() for m in board.move_stack]
                summ = coach_.summary()
                training_log.record_game({
                    "id": game_id,
                    "url": f"https://lichess.org/{game_id}",
                    "date": time.strftime("%Y-%m-%d %H:%M"),
                    "opponent": opponent,
                    "your_color": user_color_name,
                    "opening": coach_._opening_name(moves),
                    "plies": len(moves),
                    "your_score": score,
                    "drill": drill,
                    "sideline": sideline_info["used"],
                    "bot_played_at": played_at,
                    "engine": kind,
                    "bot_rating_after": rating_after,
                    "tournament": ({"id": tinfo["id"], "label": tinfo["label"], "number": tinfo["number"],
                                    "style": tinfo["style"]} if tinfo else None),
                    "rehearsal": ({"id": rehearsal["pid"], "name": rehearsal["name"]} if rehearsal else None),
                    # rating before the game = the bot's estimate of your strength
                    "expected": round(analysis_stats.expected_score(base_rating, played_at), 3),
                    "eval12": coach_.eval_at_ply(24),
                    "book_exit": _bot_game_book_exit(moves, user_color, coach_),
                    **summ,
                })
            except Exception as e:
                print(f"[log] couldn't record game: {e}")

        # ---- tournament standing ----
        if tinfo:
            try:
                t = tournament.record(game_id, score, coach_._opening_name([m.uci() for m in board.move_stack])
                                      if coach_ is not None else "")
                if t and score is not None:
                    if t.get("winner") == "you":
                        msg = (f"{tinfo['label']}: You Win With a {tournament.wdl(t)} Record (W-D-L)! "
                               "A New Trophy for Your Cabinet.")
                    elif t.get("winner") == "bot":
                        msg = (f"{tinfo['label']}: {BOT_NAME} Wins - Your Record {tournament.wdl(t)} (W-D-L). "
                               "Challenge Me to a New Championship for Revenge!")
                    else:
                        msg = (f"{tinfo['label']}: Your Record {tournament.wdl(t)} (W-D-L). "
                               "Next Game From the Championship Page.")
                    client.bots.post_message(game_id, msg)
            except Exception as e:
                print(f"[tournament] couldn't record game: {e}")
    finally:
        if coach_ is not None:
            coach_.close()
        for eng in (engine, maia_eng, predict_eng):
            try:
                if eng is not None:
                    eng.quit()
            except Exception:
                pass

###############################################
#   Reconnecting to games already in progress
###############################################

# Game ids we currently have a ``play_game`` loop running for. Shared across
# threads so the startup "resume" pass and the live event stream never both
# attach to the same game.
_ACTIVE_GAMES: set[str] = set()
_ACTIVE_GAMES_LOCK = threading.Lock()


def _claim_game(game_id: str) -> bool:
    """Register ``game_id`` as being played; return ``False`` if already claimed."""
    with _ACTIVE_GAMES_LOCK:
        if game_id in _ACTIVE_GAMES:
            return False
        _ACTIVE_GAMES.add(game_id)
        return True


def _release_game(game_id: str) -> None:
    with _ACTIVE_GAMES_LOCK:
        _ACTIVE_GAMES.discard(game_id)


def _play_game_guarded(game_id: str, bot_profile: BotProfile, on_game_start=None) -> None:
    """Run ``play_game`` once for ``game_id``, with dedup and error isolation."""
    if not _claim_game(game_id):
        print(f"Already playing {game_id}; not starting a second loop")
        return
    if on_game_start:
        try:
            on_game_start(game_id)
        except Exception:
            pass
    try:
        play_game(game_id, bot_profile)
    except Exception as e:
        traceback.print_exc()
        print(f"Game discontinued, moving on: {e}")
    finally:
        _release_game(game_id)


def resume_ongoing_games(bot_profile: BotProfile, on_game_start=None) -> None:
    """Re-attach to any games already in progress on the bot account.

    Lichess replays a ``gameStart`` for in-progress games whenever the event
    stream re-opens, which already covers a dropped connection. Calling this
    explicitly (e.g. on app startup) means a restarted process picks its game
    back up without waiting for the user to submit the setup form again.

    Safe to call with an unconfigured profile: opening-book moves are simply
    skipped and the engine plays instead. Blocks until each resumed game ends,
    mirroring ``play_game``'s behaviour in the normal event loop.
    """
    if client is None:
        return
    try:
        ongoing = list(client.games.get_ongoing())
    except Exception as e:
        print(f"[resume] couldn't fetch ongoing games: {e}")
        return
    for game in ongoing:
        game_id = game.get("gameId") or game.get("fullId")
        if not game_id:
            continue
        print(f"Resuming ongoing game: {game_id}")
        _play_game_guarded(game_id, bot_profile, on_game_start)


def create_challenge(username: str, color: str, minutes: Optional[float] = None,
                     increment: Optional[int] = None, want_id: bool = False):
    """Send a challenge to ``username`` using the Lichess API.

    ``color`` is the colour the *human* wants to play, matching the "You play
    as" control in the UI. Lichess's ``color`` field is the colour the
    challenger (our bot) gets, so we send the opposite.
    """
    if not API_TOKEN:
        return None
    bot_color = {"white": "black", "black": "white"}.get(color, "random")
    url = f"https://lichess.org/api/challenge/{username}"
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    data = {
        "rated": "false",
        # Default 45+30; override with CLOCK_MINUTES / CLOCK_INCREMENT in .env
        "clock.limit": int((minutes if minutes is not None else float(os.getenv("CLOCK_MINUTES", "45"))) * 60),
        "clock.increment": increment if increment is not None else int(os.getenv("CLOCK_INCREMENT", "30")),
        "color": bot_color,
    }
    resp = requests.post(url, headers=headers, data=data)
    if resp.status_code not in (200, 201):
        return None
    json_data = resp.json()
    ch = json_data.get("challenge") if isinstance(json_data.get("challenge"), dict) else json_data
    if want_id:
        return ch.get("id"), ch.get("url") or json_data.get("url")
    return ch.get("url") or json_data.get("url", {})


def create_tournament_challenge(username: str):
    """Challenge for the active tournament's next game (30+0, alternating colours).
    Returns (url, user_color) or (None, reason)."""
    t = tournament.active()
    if not t:
        return None, "No Active Championship"
    color = tournament.next_user_color(t)
    res = create_challenge(username, color, tournament.CLOCK_MINUTES, tournament.CLOCK_INCREMENT, want_id=True)
    if not res or not res[0]:
        return None, "Lichess Did Not Accept the Challenge"
    tournament.set_pending(res[0], color)
    return res[1], color


def handle_events(
    bot_profile: BotProfile = BotProfile(),
    on_game_start=None,
    stop_event: Optional[threading.Event] = None,
):
    print("Listening for events now...")
    # Pick up anything already in progress before we start streaming, so a
    # reconnect after a crash/restart/network drop resumes the game right away.
    if not (stop_event and stop_event.is_set()):
        resume_ongoing_games(bot_profile, on_game_start)
    for event in robust_stream_incoming_events():
        if stop_event and stop_event.is_set():
            break
        t = event["type"]
        if t == "challenge":
            challenge = event.get("challenge", {})
            challenge_id = challenge.get("id")
            challenger = challenge.get("challenger", {})
            challenger_id = challenger.get("id")

            if not challenge_id:
                print("Received challenge event without an ID; skipping")
                continue

            if OUR_NAME and challenger_id and challenger_id.casefold() == OUR_NAME.casefold():
                continue  # a challenge the bot itself sent: nothing to do

            if not bot_profile.is_challenge_allowed(challenger_id):
                name = challenger_id or "unknown"
                allowed_display = bot_profile.allowed_username or "specified user"
                print(
                    f"Declining challenge from {name}; "
                    f"only accepting challenges from {allowed_display}."
                )
                try:
                    client.bots.decline_challenge(challenge_id)
                except ResponseError as e:
                    print(f"Could not decline challenge; skipping - {e}")
                continue

            # Keep your Setup colour: a Lichess rematch swaps colours, so a
            # challenge with the wrong colour is declined and replaced at once
            # by a fresh challenge from the bot with the right colours.
            # A Lichess "Rematch" of a tournament game becomes the next tournament game.
            if tournament.is_rematch_of_tournament_game(challenge):
                try:
                    client.bots.decline_challenge(challenge_id)
                except ResponseError as e:
                    print(f"Could not decline rematch - {e}")
                url, info = create_tournament_challenge(challenger_id)
                print(f"[tournament] rematch -> next tournament game ({info}): {url}")
                continue

            want = (bot_profile.preferred_color or "random").lower()
            their = (challenge.get("finalColor") or challenge.get("color") or "").lower()
            if want in ("white", "black") and their in ("white", "black") and their != want:
                print(f"Challenge has you as {their}, but Setup says {want}; "
                      f"sending a new challenge with you as {want}.")
                try:
                    client.bots.decline_challenge(challenge_id)
                except ResponseError as e:
                    print(f"Could not decline challenge - {e}")
                if challenger_id and create_challenge(challenger_id, want):
                    print("New challenge sent - accept it on Lichess.")
                else:
                    print("Could not send the new challenge; use Start Challenge in the app.")
                continue

            try:
                client.bots.accept_challenge(challenge_id)
            except ResponseError as e:
                print(f"Could not accept challenge; skipping - {e}")
            else:
                print("Accepted challenge!")
        elif t == "gameStart":
            game_id = event["game"]["id"]
            print(f"Game started: {game_id}")
            _play_game_guarded(game_id, bot_profile, on_game_start)

def main() -> None:
    profile = BotProfile()
    try:
        profile.get_openings_choice_from_user()
    except KeyboardInterrupt:
        print("Exiting"); return

    white, black = profile.get_clean_openings()
    print(f"As White -> {', '.join(white)}; as Black -> {', '.join(black)}")

    try:
        webbrowser.open(f"https://lichess.org/@/{OUR_NAME}", new=2)
    except Exception as e:
        print(f"Couldn't open browser: {e}")

    try:
        handle_events(bot_profile=profile)
    except KeyboardInterrupt:
        print("Exiting")

if __name__ == "__main__":
    main()
