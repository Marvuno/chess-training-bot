"""Telegram menu: only your chat gets answers; buttons lead to the right screens."""
from chess_trainer.web import telegram_bot as tb


def _capture(monkeypatch):
    sent = []
    monkeypatch.setattr(tb, "api", lambda method, **p: sent.append((method, p)) or {"ok": True, "result": {}})
    return sent


def test_unknown_chat_only_gets_its_id(monkeypatch):
    sent = _capture(monkeypatch)
    monkeypatch.setenv("TELEGRAM_TOKEN", "x")
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    tb._handle({"update_id": 1, "message": {"chat": {"id": 42}, "text": "/start"}})
    assert sent[0][0] == "sendMessage" and "TELEGRAM_CHAT_ID=42" in sent[0][1]["text"]


def test_other_chats_are_ignored(monkeypatch):
    sent = _capture(monkeypatch)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    tb._handle({"update_id": 1, "message": {"chat": {"id": 7}, "text": "/menu"}})
    tb._handle({"update_id": 2, "callback_query": {"id": "q", "data": "play", "message": {"chat": {"id": 7}, "message_id": 1}}})
    assert [m for m, _ in sent] == ["answerCallbackQuery"]


def test_menu_and_play_screens(monkeypatch):
    sent = _capture(monkeypatch)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    tb._handle({"update_id": 1, "message": {"chat": {"id": 42}, "text": "/menu"}})
    buttons = [b["callback_data"] for row in sent[-1][1]["reply_markup"]["inline_keyboard"] for b in row]
    assert buttons == ["play", "ch", "im", "co"]
    text, markup = tb.handle_callback("42", "play:sf")
    assert [b["callback_data"] for b in markup["inline_keyboard"][0]] == ["play:sf:white", "play:sf:black", "play:sf:random"]


def test_competitor_screen(monkeypatch):
    from chess_trainer.review import scout
    rep = {"profile": {"name": "Rival"}, "games": 50,
           "steer_by": {"white": [{"family": "Sicilian Defense", "pp": -18.5, "games": 41}], "black": []},
           "plans": {"white": [{"line": [{"label": "1.", "san": "e4"}, {"label": "", "san": "c5"}],
                                "opening": "Sicilian Defense", "reach": 80, "pp_end": -21.1, "games": 33}],
                     "black": []}}
    monkeypatch.setattr(scout, "build_report", lambda pid: rep)
    text, _ = tb.handle_callback("42", "co:abc")
    assert "Weakest opening: Sicilian Defense (-18% vs expected, 41 games)" in text
    assert "Best move order: 1.e4 c5" in text and "none stands out yet" in text
