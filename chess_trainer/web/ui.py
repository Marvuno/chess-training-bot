from __future__ import annotations

import time
import json
import threading
import webbrowser
from typing import List, Optional
import sys
import os

# When executed directly (``python chess_trainer/web/ui.py``) we need the project
# root on ``sys.path`` so absolute imports work.
if __package__ is None or __package__ == "":
    sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from flask import Flask, request, render_template, jsonify, redirect, url_for
import requests
import html

# Helper to load and walk the trie
from chess_trainer.openings.crawler import OPENING_BOOK_FILE
import json

# When this module is run directly ``__package__`` will be ``None`` and relative
# imports will fail.  Using absolute imports keeps things working in that
# scenario as well as when the package is imported.
from chess_trainer.bot.trainer import (
    API_TOKEN,
    handle_events,
    resume_ongoing_games,
    OUR_NAME,
    STOCKFISH_PATH,
    stockfish_version,
    create_challenge,
)
from chess_trainer.bot.bot_profile import BotProfile, white_openings, black_openings
from chess_trainer.bot.strength import current_rating
from chess_trainer.training import repertoire_store
from chess_trainer.config import BOT_NAME

app = Flask(__name__)
# Pre-fill "Your Lichess username" from .env (LICHESS_USERNAME) so you don't
# have to retype it every launch. Still editable in the form.
PROFILE = BotProfile(
    allowed_username=(os.getenv("LICHESS_USERNAME") or "").strip() or None
)
EVENT_THREAD: Optional[threading.Thread] = None
STOP_EVENT: Optional[threading.Event] = None
_STARTUP_RESUME_STARTED = False


_LISTENER_LOCK = threading.Lock()


def ensure_listener() -> None:
    """Start the single Lichess event listener if it isn't running already.

    Before, every Start Challenge opened ANOTHER permanent event stream (the old
    one kept its connection until the next event arrived), so several streams
    piled up on one token and Lichess answered "too many requests". The
    listener reads PROFILE live, so new settings apply without restarting it.
    It also resumes any game already in progress when it starts."""
    global EVENT_THREAD, STOP_EVENT
    if not API_TOKEN:
        return
    with _LISTENER_LOCK:
        if EVENT_THREAD is not None and EVENT_THREAD.is_alive():
            return
        STOP_EVENT = threading.Event()
        EVENT_THREAD = threading.Thread(target=handle_events, args=(PROFILE, None, STOP_EVENT),
                                        name="lichess-events", daemon=True)
        EVENT_THREAD.start()


def start_startup_resume() -> None:
    """On process start, reconnect to any game already in progress on Lichess.

    Runs in a daemon thread so it never holds up the web server. It only
    resumes games that already exist; listening for *new* challenges still
    begins when the user submits the setup form.
    """
    global _STARTUP_RESUME_STARTED
    if _STARTUP_RESUME_STARTED or not API_TOKEN:
        return
    _STARTUP_RESUME_STARTED = True
    threading.Thread(
        target=lambda: resume_ongoing_games(PROFILE),
        name="startup-resume",
        daemon=True,
    ).start()

def setup_status() -> dict:
    """Report which local prerequisites are actually present.

    Drives the badges in the masthead so they reflect the truth instead of
    being hardcoded: the opening-book database is only "there" if the JSON
    file exists and is non-empty, and Stockfish is only "there" if a binary
    was found on this machine.
    """
    try:
        book_available = (
            os.path.isfile(OPENING_BOOK_FILE) and os.path.getsize(OPENING_BOOK_FILE) > 0
        )
    except OSError:
        book_available = False

    engine_available = bool(STOCKFISH_PATH)
    version = stockfish_version() if engine_available else None

    return {
        "book_available": book_available,
        "book_label": "Masters Database"
        + (" \u00b7 Deepening\u2026" if DEEPEN_STATE["running"] else ""),
        "engine_available": engine_available,
        "engine_label": (f"Stockfish {version}" if version else "Stockfish")
        + f" \u00b7 {current_rating()}",
        "engine_detail": (f"{BOT_NAME} vs You With Stockfish: Rating {current_rating()} "
                          f"(\u00b1{_rd('stockfish')}) on the Engine Scale") if engine_available else "",
        **_maia_status(),
    }


def _rd(kind: str) -> int:
    from chess_trainer.bot.strength import current_rd
    try:
        return current_rd(kind)
    except Exception:
        return 0


def _maia_status() -> dict:
    from chess_trainer.bot import maia
    if not maia.available():
        return {"maia_available": False, "maia_label": "Maia Not Installed",
                "maia_detail": "Optional - See README: Optional: Maia-3"}
    r = current_rating("maia")
    return {"maia_available": True, "maia_label": f"Maia-3 \u00b7 {r}",
            "maia_detail": f"{BOT_NAME} vs You With Maia: Rating {r} (\u00b1{_rd('maia')}) on the Lichess Scale"}



def build_options(name_list: List[str], field: str, selected: Optional[List[str]] = None) -> str:
    out = []
    selected_set = set(selected or [])
    for opening in name_list:
        value = html.escape(opening, quote=True)
        label = html.escape(opening)
        checked = " checked" if opening in selected_set else ""
        out.append(
            f"<label><input type='checkbox' name='{field}' value='{value}'{checked}> {label}</label><br>"
        )
    return "\n".join(out)

def load_trie():
    """The live (already loaded, castling-normalised, possibly deepened) book."""
    from chess_trainer.openings import lichess_openings_explorer as book_mod
    if book_mod._LOCAL_BOOK is not None:
        return book_mod._LOCAL_BOOK
    from chess_trainer.openings.query_db import load_trie as _load
    return _load(OPENING_BOOK_FILE)

def get_subtree(node: dict):
    """Children with uci, opening name, and popularity among master games:
    ``share`` = % of games from this position that chose the move, ``games`` =
    how many master games reached it. Sorted most popular first."""
    kids = node.get("children", {}) or {}
    total = sum(sum(c.get("stats") or [0]) for c in kids.values())
    out = []
    for uci, child in kids.items():
        games = sum(child.get("stats") or [0])
        out.append({
            "uci": uci,
            "opening_name": child.get("opening_name"),
            "games": games,
            "share": round(100 * games / total, 1) if total else None,
        })
    out.sort(key=lambda c: -c["games"])
    return out

@app.route("/api/openings")
def api_openings():
    side = request.args.get("side")
    path = request.args.getlist("path[]")  # ["e2e4","g1f3",…]
    trie = load_trie()
    # If black, skip white’s first move: e.g. path[0] is white’s 1st, so we start at trie.children[path[0]].children
    node = trie
    for move in path:
        node = node.get("children", {}).get(move, {})
    return jsonify({
        "children": get_subtree(node)
    })

@app.route("/api/openings/search")
def api_search():
    """Words in any order ("najdorf english", "goring") or moves ("e4 c5 Nf3")."""
    from chess_trainer.training import opening_index
    q = request.args.get("q", "")
    limit = int(request.args.get("limit", 40))
    return jsonify(opening_index.search(q, limit))


@app.route("/api/repertoire/remove", methods=["POST"])
def api_repertoire_remove():
    path = (request.get_json(force=True) or {}).get("path") or []
    repertoire_store.remove(path)
    return jsonify({"ok": True})


@app.route("/api/openings/top")
def api_top_lines():
    """The 100 most popular specific lines (variations / sub-variations) for Browse."""
    from chess_trainer.training import opening_index
    return jsonify(opening_index.top_lines())


def apply_repertoire_from_form(form) -> None:
    """Copy the ticked openings out of a submitted form into ``PROFILE``.

    ``white`` / ``black`` carry ECO opening names; ``white_path`` / ``black_path``
    carry raw move paths for ticked lines that have no name.
    """
    openings = form.getlist("openings")
    if openings:
        PROFILE.chosen_white = openings
        PROFILE.chosen_black = openings
    else:
        PROFILE.chosen_white = form.getlist("white")
        PROFILE.chosen_black = form.getlist("black")
    PROFILE.chosen_white_paths = form.getlist("white_path")
    PROFILE.chosen_black_paths = form.getlist("black_path")
    PROFILE.drill = bool(form.get("drill"))
    PROFILE.sideline = bool(form.get("sideline"))
    PROFILE.main_line_only = bool(form.get("main_line_only"))
    PROFILE.coach = bool(form.get("coach"))
    from chess_trainer.bot import maia
    PROFILE.opponent = "maia" if form.get("opponent") == "maia" and maia.available() else "stockfish"
    # Remember the picks and choices between launches (repertoire.json).
    lines = []
    for raw in form.getlist("line"):
        try:
            lines.append(json.loads(raw))
        except ValueError:
            pass
    color = form.get("color", "random")
    try:
        repertoire_store.save_setup(lines, {
            "color": color if color in ("white", "black", "random") else "random",
            "drill": PROFILE.drill, "sideline": PROFILE.sideline,
            "main_line_only": PROFILE.main_line_only, "coach": PROFILE.coach,
            "opponent": PROFILE.opponent})
    except OSError as e:
        print(f"[repertoire] could not save: {e}")


def _restore_setup() -> None:
    """Load the last saved picks and choices into PROFILE at launch."""
    data = repertoire_store.load()
    named = [l["name"] for l in data["lines"] if l.get("name")]
    paths = [",".join(l["path"]) for l in data["lines"] if not l.get("name")]
    PROFILE.chosen_white, PROFILE.chosen_black = list(named), list(named)
    PROFILE.chosen_white_paths, PROFILE.chosen_black_paths = list(paths), list(paths)
    st = data["settings"]
    if st.get("color") in ("white", "black", "random"):
        PROFILE.preferred_color = st["color"]
    for k in ("drill", "sideline", "main_line_only", "coach"):
        if k in st:
            setattr(PROFILE, k, bool(st[k]))
    if st.get("opponent") in ("stockfish", "maia"):
        PROFILE.opponent = st["opponent"]


@app.context_processor
def _inject_repertoire():
    try:
        data = repertoire_store.load()
    except Exception:
        data = {"lines": [], "recent": []}
    try:  # give unnamed positions (e.g. from Prep Priorities) their opening's name
        from chess_trainer.training import opening_index
        for l in data["lines"] + data["recent"]:
            if not l.get("name"):
                l["name"] = opening_index.name_for_path(l.get("path") or []) or None
    except Exception:
        pass
    return {"repertoire": {"lines": data["lines"], "recent": data["recent"]}, "bot_name": BOT_NAME}


def _tournament_record(game_id):
    """Jinja helper: the tournament W-D-L standing right after this game."""
    try:
        from chess_trainer.bot import tournament
        return tournament.record_after_game(game_id)
    except Exception:
        return None


app.jinja_env.globals["tournament_record"] = _tournament_record
app.jinja_env.filters["from_json"] = json.loads
app.jinja_env.filters["datetime"] = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts or 0)))
app.jinja_env.filters["date_ms"] = lambda ms: time.strftime("%Y-%m-%d", time.localtime(int(ms or 0) / 1000))


def _championship_opening(tid):
    """Jinja helper: the fixed opening of a Fixed Openings championship (else None)."""
    try:
        from chess_trainer.bot import tournament
        t = tournament.get(int(tid))
        return tournament.opening_name(t) if t else None
    except Exception:
        return None


app.jinja_env.globals["championship_opening"] = _championship_opening




def _running_records(t):
    from chess_trainer.bot import tournament
    return tournament.running_records(t)


app.jinja_env.globals["running_records"] = _running_records


@app.route("/", methods=["GET", "POST"])
def index() -> str:
    message: Optional[str] = None
    if request.method == "POST":
        global EVENT_THREAD, STOP_EVENT
        apply_repertoire_from_form(request.form)
        PROFILE.challenge = 0  # strength comes only from the self-calibrating rating
        username = (request.form.get("username", "") or "").strip()
        PROFILE.allow_all_challengers = False  # only your username may challenge the bot
        PROFILE.allowed_username = username or None

        color = request.form.get("color", "random")
        if color not in {"white", "black", "random"}:
            color = "random"
        PROFILE.preferred_color = color

        if not username:
            message = "Please Provide a Username to Challenge."
        else:
            print(PROFILE)
            url = create_challenge(username, PROFILE.preferred_color)
            if not url:
                message = "Failed to Create Challenge."
            else:
                webbrowser.open(url)
                ensure_listener()  # one listener for the whole session
                message = "Challenge Sent!"
        note = start_auto_deepen()
        if note:
            message = f"{message} {note}" if message else note

    if not message and DEEPEN_STATE.get("last_ok") is False:
        message = DEEPEN_STATE["last"] + " (See the Console Window for Details.)"
    white = build_options(white_openings, "white", PROFILE.chosen_white)
    black = build_options(black_openings, "black", PROFILE.chosen_black)
    return render_template(
        "index.html",
        white_options=white,
        black_options=black,
        message=message,
        challenge=PROFILE.challenge,
        username=PROFILE.allowed_username or "",
        allow_all=PROFILE.allow_all_challengers,
        color=PROFILE.preferred_color,
        drill=PROFILE.drill,
        sideline=PROFILE.sideline,
        main_line_only=PROFILE.main_line_only,
        coach=PROFILE.coach,
        opponent=PROFILE.opponent,
        **setup_status(),
    )

@app.route("/profile", methods=["POST"])
def profile() -> str:
    """Save settings and open the bot profile page in the user's browser."""
    global EVENT_THREAD, STOP_EVENT

    apply_repertoire_from_form(request.form)
    PROFILE.challenge = 0  # strength comes only from the self-calibrating rating
    username = (request.form.get("username", "") or "").strip()
    PROFILE.allow_all_challengers = False  # only your username may challenge the bot
    PROFILE.allowed_username = username or None

    color = request.form.get("color", "random")
    if color not in {"white", "black", "random"}:
        color = "random"
    PROFILE.preferred_color = color

    url = f"https://lichess.org/@/{OUR_NAME}"
    try:
        webbrowser.open(url, new=2)
    except Exception:
        pass

    ensure_listener()
    note = start_auto_deepen()

    white = build_options(white_openings, "white", PROFILE.chosen_white)
    black = build_options(black_openings, "black", PROFILE.chosen_black)
    return render_template(
        "index.html",
        white_options=white,
        black_options=black,
        message="Settings Saved - " + BOT_NAME + " Is Ready for Challenges!" + (f" {note}" if note else ""),
        challenge=PROFILE.challenge,
        username=PROFILE.allowed_username or "",
        allow_all=PROFILE.allow_all_challengers,
        color=PROFILE.preferred_color,
        drill=PROFILE.drill,
        sideline=PROFILE.sideline,
        main_line_only=PROFILE.main_line_only,
        coach=PROFILE.coach,
        opponent=PROFILE.opponent,
        **setup_status(),
    )

# ---- deepening the book for the ticked openings ------------------------------
from chess_trainer.openings import book_deepening
DEEPEN_STATE = book_deepening.STATE


def _deepen_targets() -> List[str]:
    white, black = PROFILE.get_clean_openings()
    wpath, bpath = PROFILE.get_opening_paths()
    return list(dict.fromkeys([t for t in white + black + wpath + bpath if t]))


def start_auto_deepen() -> Optional[str]:
    """Deepen the ticked openings in the background (runs on every Start)."""
    return book_deepening.start(_deepen_targets())


@app.route("/deepen", methods=["POST"])
def deepen_route() -> str:
    apply_repertoire_from_form(request.form)
    message = start_auto_deepen() or "Tick at Least One Opening to Deepen."
    if not message and DEEPEN_STATE.get("last_ok") is False:
        message = DEEPEN_STATE["last"] + " (See the Console Window for Details.)"
    white = build_options(white_openings, "white", PROFILE.chosen_white)
    black = build_options(black_openings, "black", PROFILE.chosen_black)
    return render_template(
        "index.html",
        white_options=white,
        black_options=black,
        message=message,
        challenge=PROFILE.challenge,
        username=PROFILE.allowed_username or "",
        allow_all=PROFILE.allow_all_challengers,
        color=PROFILE.preferred_color,
        drill=PROFILE.drill,
        sideline=PROFILE.sideline,
        main_line_only=PROFILE.main_line_only,
        coach=PROFILE.coach,
        opponent=PROFILE.opponent,
        **setup_status(),
    )




@app.route("/drill")
def drill_page() -> str:
    from chess_trainer.training import line_drill
    ticked = _deepen_targets()
    names = [t for t in ticked if "," not in t]
    openings = line_drill.opening_names()
    side = PROFILE.preferred_color if PROFILE.preferred_color in ("white", "black") else "white"
    # /drill?line=<opening>&side=<colour>: preselect (the Report Card's "Drill It" button)
    line = (request.args.get("line") or "").strip()
    if line:
        known = [o["name"] for o in openings]
        pick = line if line in known else next((n for n in known if n.startswith(line + ":")), "")
        if not pick:
            pick = line
            openings = [{"name": line, "note": "", "weak": False}] + openings
        names = [pick] + [n for n in names if n != pick]
    if request.args.get("side") in ("white", "black"):
        side = request.args["side"]
    plan = None
    try:  # Today's Opening Practice (PRACTICE_MINUTES, default 15)
        from chess_trainer.review import dashboard
        plan = dashboard.practice_plan(int(os.getenv("PRACTICE_MINUTES") or 15))
    except Exception as e:
        print(f"[practice] plan unavailable: {e}")
    return render_template("drill.html", state={
        "ticked": names, "openings": openings, "side": side, "plan": plan,
    }, **setup_status())


def _drill_source(d: dict) -> str:
    """'master' or 'club', plus '+weak' when Opening Practice's weak-spot step asks for weak-spot focus."""
    return ("club" if d.get("source") == "club" else "master") + ("+weak" if d.get("weak") else "")


@app.route("/api/drill/start", methods=["POST"])
def drill_start():
    from chess_trainer.training import line_drill
    d = request.get_json(force=True) or {}
    res = line_drill.start(d.get("target", ""), d.get("side", "white"), int(d.get("plies", 20)),
                           bool(d.get("memorize")), float(d.get("offbeat") or 0),
                           _drill_source(d), bool(d.get("at_end")))
    if not res.get("error"):
        try:
            label, path = line_drill.resolve(d.get("target", ""))
            if path:
                name = None if label == "Custom Line" else label
                if not name:  # a position from Prep Priorities: name it after its opening
                    from chess_trainer.training import opening_index
                    name = opening_index.name_for_path(path)
                repertoire_store.add_recent(name, path)
        except Exception as e:
            print(f"[repertoire] recent not saved: {e}")
    return jsonify(res)


@app.route("/api/drill/move", methods=["POST"])
def drill_move():
    from chess_trainer.training import line_drill
    d = request.get_json(force=True) or {}
    return jsonify(line_drill.move(d.get("target", ""), d.get("side", "white"), int(d.get("plies", 20)),
                                   d.get("moves") or [], d.get("move", ""), bool(d.get("retry")),
                                   bool(d.get("memorize")), float(d.get("offbeat") or 0),
                                   d.get("top3", True) is not False,
                                   _drill_source(d)))


@app.route("/api/drill/prep")
def drill_prep():
    from chess_trainer.training import line_drill
    try:
        return jsonify(line_drill.prep_priorities(request.args.get("target", ""),
                                                  "black" if request.args.get("side") == "black" else "white"))
    except Exception as e:  # show the reason in the panel instead of a blank
        import traceback
        traceback.print_exc()
        return jsonify({"rows": [], "message": f"Prep List Error: {e} (Details in the Console Window)."})


@app.route("/api/drill/hint", methods=["POST"])
def drill_hint():
    from chess_trainer.training import line_drill
    d = request.get_json(force=True) or {}
    return jsonify(line_drill.hint(d.get("target", ""), d.get("side", "white"), d.get("moves") or [],
                                   bool(d.get("reveal"))))


@app.route("/tournament")
@app.route("/grand-duel", endpoint="duel_page")
@app.route("/championship", endpoint="champ_page")
def tournament_page():
    from chess_trainer.bot import tournament
    from chess_trainer.training import training_log
    t = tournament.active()
    msg = request.args.get("msg", "")
    bot_games = {g.get("id"): g for g in training_log.load().get("games", [])}
    return render_template("tournament.html", t=t, styles=tournament.STYLES, finished=tournament.finished(),
                           trophies=tournament.trophies(), msg=msg, games=bot_games,
                           next_color=tournament.next_user_color(t) if t else None,
                           wins_needed=tournament.WINS_NEEDED,
                           clock=f"{int(tournament.CLOCK_MINUTES)}+{tournament.CLOCK_INCREMENT}",
                           **_maia_status())


@app.route("/tournament/start", methods=["POST"])
@app.route("/grand-duel/start", methods=["POST"], endpoint="duel_start")
@app.route("/championship/start", methods=["POST"], endpoint="champ_start")
def tournament_start():
    from chess_trainer.bot import tournament
    style = request.form.get("style", "")
    fixed = None
    if style == "fixed":
        try:
            fixed = json.loads(request.form.get("fixed_line") or "null")
        except ValueError:
            fixed = None
    from chess_trainer.bot import maia
    opp = "maia" if request.form.get("opponent") == "maia" and maia.available() else "stockfish"
    try:
        t = tournament.start(style, fixed, opp)
        msg = (f"{tournament.label(t)} Started - {t['style_name']}, With "
               f"{'Maia' if opp == 'maia' else 'Stockfish'}. Press Play Next Game When Ready.")
    except ValueError as e:
        msg = str(e)
    return redirect(url_for("champ_page", msg=msg))


@app.route("/tournament/next", methods=["POST"])
@app.route("/grand-duel/next", methods=["POST"], endpoint="duel_next")
@app.route("/championship/next", methods=["POST"], endpoint="champ_next")
def tournament_next():
    from chess_trainer.bot.trainer import create_tournament_challenge
    username = PROFILE.allowed_username or os.getenv("LICHESS_USERNAME", "")
    if not username:
        return redirect(url_for("champ_page", msg="Set LICHESS_USERNAME in .env First."))
    url, info = create_tournament_challenge(username)
    if not url:
        return redirect(url_for("champ_page", msg=f"Could Not Send the Challenge: {info}."))
    ensure_listener()
    webbrowser.open(url)
    return redirect(url_for("champ_page", msg=f"Challenge Sent - You Play {info.title()}. Accept It on Lichess."))


@app.route("/tournament/abandon", methods=["POST"])
@app.route("/grand-duel/abandon", methods=["POST"], endpoint="duel_abandon")
@app.route("/championship/abandon", methods=["POST"], endpoint="champ_abandon")
def tournament_abandon():
    from chess_trainer.bot import tournament
    t = tournament.abandon()
    return redirect(url_for("champ_page", msg=f"{tournament.label(t)} Abandoned." if t else ""))


# ---- puzzles -------------------------------------------------------------------
def _puzzle_filters(src) -> dict:
    return {"include_tt": str(src.get("tt", "")).lower() in ("1", "true", "on"),
            "phase": src.get("phase") or "", "source": src.get("source") or "",
            "opening": src.get("opening") or ""}


@app.route("/puzzles")
def puzzles_page():
    from chess_trainer.training import puzzles
    from chess_trainer.review import lichess_import
    games = lichess_import.load_store()["games"]
    return render_template("puzzles.html", state={
        "summary": puzzles.summary(), "imported": sum(1 for g in games.values() if lichess_import.site_of(g) == "lichess"),
        "job": puzzles.STATE,
        "opening": request.args.get("opening", "")})


@app.route("/championship/<int:tid>")
@app.route("/tournament/<int:tid>")
def championship_detail(tid: int):
    """One championship: its settings, result and every game with basic stats."""
    from chess_trainer.bot import tournament
    from chess_trainer.training import training_log
    t = tournament.get(tid)
    if not t:
        return redirect(url_for("champ_page"))
    logs = {g.get("id"): g for g in training_log.load().get("games", [])}
    running = tournament.running_records(t)
    games = []
    for g in sorted(t.get("games", []), key=lambda g: g["number"]):
        lg = logs.get(g["game_id"], {})
        games.append({**g, "record": running.get(g["number"]), "log": lg})
    status = ("Running" if t.get("winner") is None and not t.get("ended")
              else "You Won" if t.get("winner") == "you"
              else f"{BOT_NAME} Won" if t.get("winner") == "bot" else "Abandoned")
    return render_template("championship_detail.html", t=t, games=games, status=status,
                           opening=tournament.opening_name(t), label=tournament.label(t))


@app.route("/api/puzzles/next")
def puzzles_next():
    from chess_trainer.training import puzzles
    f = _puzzle_filters(request.args)
    p = puzzles.next_puzzle(skip=request.args.get("skip", ""), **f)
    return jsonify({"puzzle": puzzles.public(p) if p else None, "summary": puzzles.summary(**f)})


@app.route("/api/puzzles/answer", methods=["POST"])
def puzzles_answer():
    """Body: {id, move (uci), first (bool: first try), give_up (bool)}."""
    from chess_trainer.training import puzzles
    from chess_trainer.config import stockfish_path
    body = request.get_json(silent=True) or {}
    pid = body.get("id", "")
    p = puzzles.get(pid)
    if not p:
        return jsonify({"error": "Puzzle Not Found"}), 404
    reveal = {k: p.get(k) for k in ("best", "best_san", "line", "played_san", "punish",
                                     "win_best", "win_played")}

    def after(uci):  # the position once the answer is on the board
        import chess
        b = chess.Board(p["fen"])
        mv = chess.Move.from_uci(uci)
        san = b.san(mv)
        b.push(mv)
        return {"fen_after": b.fen(), "last": [uci[:2], uci[2:4]], "move_san": san}
    if body.get("give_up"):
        puzzles.record(pid, False)
        return jsonify({"correct": False, "done": True, **reveal, **after(p["best"])})
    res = puzzles.check(pid, body.get("move", ""), stockfish_path())
    if res.get("illegal") or res.get("error"):
        return jsonify(res)
    if res.get("correct"):
        puzzles.record(pid, bool(body.get("first")))
        return jsonify({**res, "done": True, **reveal, **after(body.get("move", ""))})
    if body.get("first"):
        pass  # one more try; the result is recorded when it ends
    return jsonify({**res, "done": False})


@app.route("/api/puzzles/retire", methods=["POST"])
def puzzles_retire():
    from chess_trainer.training import puzzles
    puzzles.retire((request.get_json(silent=True) or {}).get("id", ""))
    return jsonify({"ok": True})


@app.route("/api/puzzles/backfill", methods=["POST"])
def puzzles_backfill():
    from chess_trainer.training import puzzles
    months = int((request.get_json(silent=True) or {}).get("months") or 6)
    return jsonify({"message": puzzles.start_backfill(max(1, min(months, 120)))})


@app.route("/api/puzzles/status")
def puzzles_status():
    from chess_trainer.training import puzzles
    return jsonify({"job": puzzles.STATE, "summary": puzzles.summary(**_puzzle_filters(request.args))})


@app.route("/review")
def review_list():
    """Pick a game to review (bot games and imported Lichess games)."""
    from chess_trainer.review import game_review
    q = request.args.get("q", "")
    source = request.args.get("source", "")
    games = game_review.list_games(q, source)
    return render_template("review_list.html", games=games, q=q, source=source)


@app.route("/review/<game_id>")
def review_page(game_id):
    return render_template("review.html", game_id=game_id)


@app.route("/api/review/<game_id>", methods=["GET", "POST"])
def api_review(game_id):
    from chess_trainer.review import game_review
    if request.method == "POST":
        force = bool((request.get_json(silent=True) or {}).get("force"))
        return jsonify(game_review.start(game_id, force))
    return jsonify(game_review.status(game_id))


@app.route("/api/review/<game_id>/coach", methods=["POST"])
def api_review_coach(game_id):
    from chess_trainer.review import game_review
    return jsonify(game_review.recoach(game_id))


@app.route("/api/review/<game_id>/ask", methods=["POST"])
def api_review_ask(game_id):
    from chess_trainer.review import game_review
    d = request.get_json(force=True) or {}
    try:
        return jsonify(game_review.ask_coach(game_id, int(d.get("ply", 0)), str(d.get("question", ""))))
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/report")
def report() -> str:
    from chess_trainer.review import lichess_import, dashboard
    # one set of filters for the whole page (?src=all|real|lichess|chesscom|castle&color=&period=&speed=)
    dash = dashboard.build(request.args.get("src") or request.args.get("dash") or "all", request.args.get("color", ""),
                           request.args.get("period", ""), request.args.get("speed", ""))
    ins = _insights_cached(*[request.args.get(k, "") for k in ("src", "color", "period", "speed")])
    store = lichess_import.load_store()
    pending = [g for g in store["games"].values() if lichess_import._needs(g)]
    try:
        think = float(os.getenv("IMPORT_ANALYSIS_TIME") or 0.05)
        workers = max(1, int(os.getenv("IMPORT_WORKERS") or 3))
    except ValueError:
        think, workers = 0.05, 3
    local_plies = sum(int(g.get("plies") or 70) + 1 for g in pending if g.get("source") != "lichess" and "ev" not in g)
    checks = 6 * len(pending) * float(os.getenv("MISTAKE_CHECK_TIME") or 0.1)   # ~6 mistakes a game, both sides
    catch_minutes = max(1, round((local_plies * think * 1.3 + checks) / workers / 60))
    from chess_trainer.review import insights
    # mg: import state and per-site game counts only
    return render_template("report.html", d=dash, mg=lichess_import.build_report(site=request.args.get("site", "")),
                           ins=ins, needs_details=len(pending), catch_minutes=catch_minutes, peer_gap=insights.peer_gap(),
                           chesscom_user=(os.getenv("CHESSCOM_USERNAME") or "").strip(), **setup_status())


_INSIGHTS_CACHE: dict = {}


def _insights_cached(src: str, color: str, period: str, speed: str) -> dict:
    """review/insights.build is a few seconds on thousands of games: reuse it until a store changes."""
    from chess_trainer.review import dashboard, insights, lichess_import
    try:
        stamp = os.path.getmtime(lichess_import.STORE_FILE)
    except OSError:
        stamp = 0
    key = (src or "all", color, period, speed, stamp)
    if key not in _INSIGHTS_CACHE:
        if len(_INSIGHTS_CACHE) > 40:
            _INSIGHTS_CACHE.clear()
        _INSIGHTS_CACHE[key] = insights.build(dashboard.games(src or "all", color, period, speed))
    return _INSIGHTS_CACHE[key]


@app.route("/report/games")
def imported_games() -> str:
    from urllib.parse import urlencode
    from chess_trainer.review import lichess_import
    opening = request.args.get("opening", "")
    side = request.args.get("side", "")
    result = request.args.get("result", "")
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1
    site = request.args.get("site", "")
    site = site if site in lichess_import.SITES else ""
    data = lichess_import.list_games(opening, side, result, page, site=site)
    qs = urlencode({"opening": opening, "side": side, "result": result, "site": site})
    return render_template("games.html", opening=opening, side=side, result=result, qs=qs, site=site,
                           **data, **setup_status())


@app.route("/report/delete-bot-game", methods=["POST"])
def delete_bot_game():
    from flask import redirect
    from chess_trainer.training import training_log
    gid = (request.form.get("id") or "").strip()
    if gid:
        training_log.delete_game(gid)
    return redirect("/report")


# ---- Competitor Analysis ------------------------------------------------------------------
@app.route("/competitors", methods=["GET", "POST"])
def competitors_page():
    from chess_trainer.review import scout
    error, form = None, None
    if request.method == "POST":
        accounts = [{"site": st, "username": u} for st, u in zip(request.form.getlist("site"), request.form.getlist("username"))]
        res = scout.create(request.form.get("name", ""), accounts, request.form.get("speeds") or scout.DEFAULT_SPEEDS)
        if res["ok"]:
            return redirect(url_for("competitor_page", pid=res["pid"]))
        error, form = res.get("error"), {"name": request.form.get("name", ""), "accounts": res.get("checks") or accounts,
                                          "speeds": request.form.get("speeds")}
    return render_template("competitors.html", players=scout.profiles(), state=dict(scout.STATE),
                           error=error, form=form, speeds=SCOUT_SPEEDS, **setup_status())


SCOUT_SPEEDS = [("blitz,rapid,classical", "Blitz, Rapid and Classical"), ("bullet,blitz,rapid,classical", "All Except Daily"),
                ("bullet", "Bullet Only"), ("blitz", "Blitz Only"), ("rapid", "Rapid Only"), ("classical", "Classical Only")]


@app.route("/api/competitors/check")
def competitor_check():
    """Live check of one account (the form flags usernames that don't exist)."""
    from chess_trainer.review import scout
    site = request.args.get("site", "")
    if site not in scout.SITES:
        return jsonify({"exists": False, "note": "Unknown Site"})
    return jsonify(scout.check_account(site, request.args.get("username", "")))


@app.route("/competitors/<pid>")
def competitor_page(pid: str):
    from chess_trainer.review import scout
    rep = scout.build_report(pid)
    if rep is None:
        return redirect(url_for("competitors_page"))
    note = request.args.get("note")
    return render_template("competitor.html", rep=rep, pid=pid, state=dict(scout.STATE), note=note,
                           error=request.args.get("error"), speeds=SCOUT_SPEEDS,
                           quick_n=scout._int_env("SCOUT_QUICK_GAMES", 0), deep_months=scout._int_env("SCOUT_DEEP_MONTHS", 0),
                           deep_max=scout._int_env("SCOUT_DEEP_MAX", 0),
                           to_analyse=sum(1 for g in scout.get(pid).get("games", {}).values() if not g.get("deep")),
                           **setup_status())


@app.route("/competitors/<pid>/games")
def competitor_games(pid: str):
    """Their games behind a plan / opening, each linking to the game on Lichess or Chess.com."""
    from chess_trainer.review import scout
    moves = [m for m in (request.args.get("moves") or "").split(",") if m]
    data = scout.games_for(pid, request.args.get("color", ""), moves, request.args.get("family", ""))
    if data is None:
        return redirect(url_for("competitors_page"))
    return render_template("competitor_games.html", d=data, pid=pid, **setup_status())


@app.route("/competitors/<pid>/scout", methods=["POST"])
def competitor_scout(pid: str):
    from chess_trainer.review import scout
    msg = scout.start(pid, request.form.get("mode", "quick"))
    return redirect(url_for("competitor_page", pid=pid, note=msg))


@app.route("/competitors/<pid>/account", methods=["POST"])
def competitor_account(pid: str):
    from chess_trainer.review import scout
    if request.form.get("remove"):
        scout.remove_account(pid, request.form.get("site", ""), request.form.get("username", ""))
        return redirect(url_for("competitor_page", pid=pid))
    res = scout.add_account(pid, request.form.get("site", ""), request.form.get("username", ""))
    if not res["ok"]:
        return redirect(url_for("competitor_page", pid=pid, error=res["error"]))
    return redirect(url_for("competitor_page", pid=pid, note="Account Added - Run a Scout to Include Its Games."))


@app.route("/competitors/<pid>/settings", methods=["POST"])
def competitor_settings(pid: str):
    from chess_trainer.review import scout
    data = scout.load()
    p = data["profiles"].get(pid)
    if p:
        if request.form.get("delete"):
            scout.delete(pid)
            return redirect(url_for("competitors_page"))
        if request.form.get("name"):
            p["name"] = request.form["name"].strip()
        if request.form.get("speeds"):
            p["speeds"] = request.form["speeds"]
        scout._save(data)
    return redirect(url_for("competitor_page", pid=pid, note="Saved."))


@app.route("/competitors/<pid>/rehearse", methods=["POST"])
def competitor_rehearse(pid: str):
    """Challenge you to a game where Castle plays this player's openings."""
    from chess_trainer.review import scout
    username = PROFILE.allowed_username or (os.getenv("LICHESS_USERNAME") or "").strip()
    if not username:
        return redirect(url_for("competitor_page", pid=pid, error="Set LICHESS_USERNAME in .env First."))
    color = request.form.get("color", "random")
    color = color if color in ("white", "black", "random") else "random"
    res = create_challenge(username, color, want_id=True)
    if not res or not res[0]:
        return redirect(url_for("competitor_page", pid=pid, error="Lichess Did Not Accept the Challenge."))
    scout.set_pending(res[0], pid)
    webbrowser.open(res[1])
    ensure_listener()
    return redirect(url_for("competitor_page", pid=pid, note="Rehearsal Challenge Sent - Accept It on Lichess."))


@app.route("/import", methods=["POST"])
def import_games():
    from flask import redirect
    from chess_trainer.review import lichess_import
    lichess_import.start(request.args.get("site") or request.form.get("site") or "lichess")
    return redirect("/report#lichess-games")


def run_server() -> None:
    """Start the frontend server and launch the default browser."""
    from chess_trainer.config import backup_data
    try:
        b = backup_data()
        if b:
            print(f"[backup] data backed up to {b}")
    except Exception as e:
        print(f"[backup] couldn't back up data/: {e}")
    threading.Timer(1, lambda: webbrowser.open("http://localhost:8000/")).start() # timer of 1 so we don't see a "connection refused" before Flask starts serving

    app.run(host="localhost", port=8000)


# Fire this at import time so it covers every entry point (``python -m
# chess_trainer``, ``python -m chess_trainer.web.ui``, a WSGI server importing ``app``).
# It's a guarded no-op when there's no token or when already started.
try:
    _restore_setup()  # last saved picks, colour and modes (repertoire.json)
except Exception as e:
    print(f"[repertoire] could not restore: {e}")
ensure_listener()
try:  # Telegram menu (only when TELEGRAM_TOKEN is set)
    from chess_trainer.web import telegram_bot
    telegram_bot.start()
except Exception as e:
    print(f"[telegram] could not start: {e}")


if __name__ == "__main__":
    run_server()
