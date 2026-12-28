"""Telegram menu: play a game, run the championship, import games and see a scouted player's
weakest openings from Telegram buttons, while the app (LAUNCH.bat) runs on your PC.

Set in .env:
  TELEGRAM_TOKEN    the token from @BotFather (TELEGRAM_BOT_TOKEN also works)
  TELEGRAM_CHAT_ID  your own chat ID. Until it's set, the bot only replies with your chat ID.
The bot answers nobody but TELEGRAM_CHAT_ID. It long-polls Telegram from a background thread,
so nothing has to be reachable from the internet.
"""
from __future__ import annotations

import html
import os
import threading
import time
from typing import List, Optional

import requests

API = "https://api.telegram.org/bot{token}/{method}"
_THREAD: Optional[threading.Thread] = None
_SESSION = requests.Session()


def _token() -> str:
    return (os.getenv("TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()


def _chat_id() -> str:
    return (os.getenv("TELEGRAM_CHAT_ID") or "").strip()


def api(method: str, **params) -> dict:
    """One Telegram Bot API call. Errors are printed, never raised."""
    try:
        r = _SESSION.post(API.format(token=_token(), method=method), json=params,
                          timeout=(params.get("timeout") or 0) + 15)
        data = r.json()
        if not data.get("ok"):
            print(f"[telegram] {method} failed: {data.get('description')}")
        return data
    except Exception as e:
        print(f"[telegram] {method} failed: {e}")
        return {"ok": False}


# ---- keyboards ---------------------------------------------------------------------------------
def kb(rows: List[List[tuple]]) -> dict:
    """[[(text, callback_data or url), ...], ...] -> inline keyboard. A value starting with
    http becomes a link button."""
    return {"inline_keyboard": [[{"text": t, "url": v} if v.startswith("http") else {"text": t, "callback_data": v}
                                 for t, v in row] for row in rows]}


BACK = [("⬅ Menu", "m")]


def main_menu() -> tuple:
    return ("<b>Chess Training Bot</b>\nWhat would you like to do?",
            kb([[("♟ Play a Game", "play"), ("🏆 Championship", "ch")],
                [("⬇ Import Games", "im"), ("👥 Competitor Analysis", "co")]]))


def _username() -> str:
    from chess_trainer.web import ui
    return (ui.PROFILE.allowed_username or os.getenv("LICHESS_USERNAME") or "").strip()


def _maia_ok() -> bool:
    try:
        from chess_trainer.bot import maia
        return maia.available()
    except Exception:
        return False


# ---- screens ------------------------------------------------------------------------------------------
def screen_play(parts: List[str]) -> tuple:
    if len(parts) == 1:
        opts = [("Stockfish", "play:sf")] + ([("Maia", "play:maia")] if _maia_ok() else [])
        return "<b>Play a Game</b>\nWho do you want to play?", kb([opts, BACK])
    if len(parts) == 2:
        o = parts[1]
        return ("<b>Play a Game</b>\nWhich colour?",
                kb([[("White", f"play:{o}:white"), ("Black", f"play:{o}:black"), ("Random", f"play:{o}:random")],
                    BACK]))
    from chess_trainer.web import ui
    from chess_trainer.bot.trainer import create_challenge, ensure_listener
    user = _username()
    if not user:
        return "Add LICHESS_USERNAME to your .env first.", kb([BACK])
    ui.PROFILE.opponent = "maia" if parts[1] == "maia" and _maia_ok() else "stockfish"
    ui.PROFILE.preferred_color = parts[2]
    ui.PROFILE.allowed_username = user
    url = create_challenge(user, parts[2])
    if not url:
        return "Lichess didn't accept the challenge. Try again in a minute.", kb([BACK])
    ensure_listener()
    name = "Maia" if ui.PROFILE.opponent == "maia" else "Stockfish"
    return (f"Challenge sent: {name}, you play {parts[2].title()}.\nAccept it on Lichess.",
            kb([[("Open on Lichess", url)], BACK]))


def screen_championship(parts: List[str]) -> tuple:
    from chess_trainer.bot import tournament
    t = tournament.active()
    sub = parts[1] if len(parts) > 1 else ""
    if sub == "next":
        from chess_trainer.bot.trainer import create_tournament_challenge, ensure_listener
        user = _username()
        if not user:
            return "Add LICHESS_USERNAME to your .env first.", kb([BACK])
        url, info = create_tournament_challenge(user)
        if not url:
            return f"Couldn't send the challenge: {info}.", kb([BACK])
        ensure_listener()
        return (f"Challenge sent. You play {info.title()}.\nAccept it on Lichess.",
                kb([[("Open on Lichess", url)], [("🏆 Championship", "ch")] + BACK]))
    if sub == "new":
        if len(parts) == 2:
            styles = [(v["name"], f"ch:new:{k}") for k, v in tournament.STYLES.items() if k != "fixed"]
            return ("<b>New Championship</b>\nPick a style. (Fixed Openings needs the web page, to choose the line.)",
                    kb([styles[:2], styles[2:], BACK]))
        if len(parts) == 3:
            st = parts[2]
            opts = [("Stockfish", f"ch:new:{st}:sf")] + ([("Maia", f"ch:new:{st}:maia")] if _maia_ok() else [])
            return f"<b>{tournament.STYLES[st]['name']}</b>\nWho should you play?", kb([opts, BACK])
        try:
            t = tournament.start(parts[2], None, "maia" if parts[3] == "maia" and _maia_ok() else "stockfish")
        except ValueError as e:
            return str(e), kb([BACK])
        return (f"{tournament.label(t)} started: {t['style_name']}.",
                kb([[("▶ Play Next Game", "ch:next")], BACK]))
    if sub == "ab":
        return ("Abandon the current championship? This can't be undone.",
                kb([[("Yes, Abandon", "ch:ab!"), ("No", "ch")]]))
    if sub == "ab!":
        tournament.abandon()
        return "Championship abandoned.", kb([[("Start a New One", "ch:new")], BACK])
    if not t:
        return "<b>Championship</b>\nNo championship running.", kb([[("Start a New One", "ch:new")], BACK])
    opp = "Maia" if t.get("opponent") == "maia" else "Stockfish"
    games = t.get("games") or []
    text = (f"<b>{tournament.label(t)}</b>: {t['style_name']}, vs {opp}\n"
            f"Score (W-D-L): {tournament.wdl(t)}\n"
            f"First to {t.get('wins_needed', tournament.WINS_NEEDED)} wins. "
            f"Next game: you play {tournament.next_user_color(t).title()}.")
    if games:
        text += f"\nLast game: {_result(games[-1].get('score'))}"
    return text, kb([[("▶ Play Next Game", "ch:next")], [("Abandon", "ch:ab")] + BACK])


def _result(score) -> str:
    return {1: "Won", 1.0: "Won", 0.5: "Draw", 0: "Lost", 0.0: "Lost"}.get(score, "—")


def _pp(v) -> str:
    return "—" if v is None else f"{v:+.0f}%"


def screen_competitors(parts: List[str]) -> tuple:
    """Pick a scouted player, then see their weakest opening and the best move order, per your colour."""
    from chess_trainer.review import scout
    esc = html.escape
    if len(parts) == 1:
        ps = scout.profiles()
        if not ps:
            return "No scouted players yet. Add one on the Competitor Analysis page first.", kb([BACK])
        rows = [[(f"{p['name'][:28]} ({p.get('n_games', 0)} games)", f"co:{p['id']}")] for p in ps[:10]]
        return "<b>Competitor Analysis</b>\nPick a player.", kb(rows + [BACK])
    rep = scout.build_report(parts[1])
    if not rep:
        return "That player is gone.", kb([[("👥 Players", "co")] + BACK])
    name = (rep.get("profile") or {}).get("name") or "Player"
    lines = [f"<b>{esc(name)}</b> ({rep.get('games') or 0} games)"]
    for yc in ("white", "black"):
        lines.append(f"\n<b>You Play {yc.title()}</b>")
        weak = (rep.get("steer_by") or {}).get(yc) or []
        if weak:
            w = weak[0]
            lines.append(f"Weakest opening: {esc(w['family'])} ({_pp(w.get('pp'))} vs expected, {w['games']} games)")
        else:
            lines.append("Weakest opening: none stands out yet")
        plans = (rep.get("plans") or {}).get(yc) or []
        if plans:
            pl = plans[0]
            seq = " ".join(f"{x['label']}{x['san']}" for x in pl["line"])
            lines.append(f"Best move order: {esc(seq)}")
            op = pl.get("opening") if pl.get("opening") not in (None, "", "Unknown") else "this line"
            lines.append(f"Lands in {esc(op)}, they go along {pl.get('reach', 0)}% "
                         f"of the time, {_pp(pl.get('pp_end'))} for them ({pl.get('games', 0)} games)")
        else:
            lines.append("Best move order: not enough games yet")
    return "\n".join(lines), kb([[("👥 Other Players", "co")] + BACK])


def screen_import(parts: List[str], chat: str) -> tuple:
    from chess_trainer.review import lichess_import
    if len(parts) == 1:
        st = lichess_import.STATE
        status = (f"\nRunning: {st.get('stage') or '…'} {st.get('done', 0)}/{st.get('total') or '?'}"
                  if st.get("running") else "")
        return ("<b>Import</b>" + status,
                kb([[("Lichess", "im:lichess"), ("Chess.com", "im:chesscom")],
                    [("Catch Up Older Games", "im:catchup")], BACK]))
    note = lichess_import.start(parts[1])
    if note:
        return note, kb([BACK])
    threading.Thread(target=_watch_import, args=(chat,), daemon=True, name="telegram-import").start()
    return "Import started. I'll message you when it's done.", kb([BACK])


def _watch_import(chat: str) -> None:
    from chess_trainer.review import lichess_import
    time.sleep(3)
    while lichess_import.STATE.get("running"):
        time.sleep(10)
    api("sendMessage", chat_id=chat, text=lichess_import.STATE.get("message") or "Import finished.",
        reply_markup=kb([BACK]))


# ---- dispatch ----------------------------------------------------------------------------------------
def handle_callback(chat: str, data: str) -> Optional[tuple]:
    parts = data.split(":")
    head = parts[0]
    if head == "m":
        return main_menu()
    if head == "play":
        return screen_play(parts)
    if head == "ch":
        return screen_championship(parts)
    if head == "co":
        return screen_competitors(parts)
    if head == "im":
        return screen_import(parts, chat)
    return main_menu()


def _handle(update: dict) -> None:
    allowed = _chat_id()
    if "callback_query" in update:
        q = update["callback_query"]
        chat = str(((q.get("message") or {}).get("chat") or {}).get("id", ""))
        api("answerCallbackQuery", callback_query_id=q["id"])
        if not allowed or chat != allowed:
            return
        try:
            out = handle_callback(chat, q.get("data") or "m")
        except Exception as e:
            print(f"[telegram] {q.get('data')} failed: {e}")
            out = (f"Something went wrong: {e}", kb([BACK]))
        if out:
            text, markup = out
            mid = (q.get("message") or {}).get("message_id")
            res = api("editMessageText", chat_id=chat, message_id=mid, text=text, parse_mode="HTML",
                      reply_markup=markup, disable_web_page_preview=True)
            if not res.get("ok"):
                api("sendMessage", chat_id=chat, text=text, parse_mode="HTML", reply_markup=markup,
                    disable_web_page_preview=True)
        return
    msg = update.get("message") or {}
    chat = str((msg.get("chat") or {}).get("id", ""))
    if not chat:
        return
    if not allowed:
        print(f"[telegram] message from chat ID {chat}. Add TELEGRAM_CHAT_ID={chat} to .env and restart.")
        api("sendMessage", chat_id=chat,
            text=f"Your chat ID is {chat}.\nAdd TELEGRAM_CHAT_ID={chat} to your .env and restart the app.")
        return
    if chat != allowed:
        return
    text, markup = main_menu()
    api("sendMessage", chat_id=chat, text=text, parse_mode="HTML", reply_markup=markup)


def _poll() -> None:
    offset = None
    api("setMyCommands", commands=[{"command": "menu", "description": "Show the menu"}])
    print("[telegram] connected. Send /menu to your bot.")
    while True:
        res = api("getUpdates", timeout=30, offset=offset, allowed_updates=["message", "callback_query"])
        if not res.get("ok"):
            time.sleep(10)
            continue
        for u in res.get("result") or []:
            offset = u["update_id"] + 1
            try:
                _handle(u)
            except Exception as e:
                print(f"[telegram] update failed: {e}")


def start() -> None:
    """Start the Telegram menu once, if TELEGRAM_TOKEN is set."""
    global _THREAD
    if not _token() or (_THREAD and _THREAD.is_alive()):
        return
    _THREAD = threading.Thread(target=_poll, daemon=True, name="telegram")
    _THREAD.start()
