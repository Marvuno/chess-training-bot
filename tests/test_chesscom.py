"""Chess.com import: game conversion, results, clocks, speeds and opening names."""
from chess_trainer.review import chesscom_import as cc

PGN = """[Event "Live Chess"]
[Site "Chess.com"]
[White "Me"]
[Black "Opp"]
[Result "0-1"]
[UTCDate "2026.11.03"]
[UTCTime "10:20:30"]
[ECO "C50"]
[ECOUrl "https://www.chess.com/openings/Italian-Game-3...Bc5"]

1. e4 {[%clk 0:02:59.9]} 1... e5 {[%clk 0:02:58]} 2. Nf3 {[%clk 0:02:57.5]} 2... Nc6 {[%clk 0:02:55]} 0-1
"""

TRIE = {"children": {"e2e4": {"opening_name": "King's Pawn Game", "children": {
    "e7e5": {"opening_name": None, "children": {"g1f3": {"opening_name": "King's Knight Opening", "children": {}}}}}}}}


def _game(**kw):
    g = {"url": "https://www.chess.com/game/live/123", "pgn": PGN, "time_control": "180+2", "rules": "chess",
         "white": {"username": "Me", "rating": 1600, "result": "resigned"},
         "black": {"username": "Opp", "rating": 1650, "result": "win"}, "time_class": "blitz"}
    g.update(kw)
    return g


def test_to_raw():
    raw = cc.to_raw(_game(), TRIE)
    assert raw["id"] == "cc123" and raw["winner"] == "black" and raw["site"] == "chesscom"
    assert raw["moves"] == "e4 e5 Nf3 Nc6"
    assert raw["clocks"] == [17990, 17800, 17750, 17500]
    assert raw["clock"] == {"initial": 180, "increment": 2}
    assert raw["opening"]["name"] == "King's Knight Opening"  # Lichess name from the book, not Chess.com's
    assert raw["players"]["white"]["user"]["id"] == "me"


def test_draw_and_unknown_results():
    draw = cc.to_raw(_game(white={"username": "Me", "rating": 1600, "result": "repetition"},
                           black={"username": "Opp", "rating": 1650, "result": "repetition"}), TRIE)
    assert draw["winner"] is None
    odd = cc.to_raw(_game(white={"username": "Me", "result": "??"}, black={"username": "Opp", "result": "??"}), TRIE)
    assert odd is None


def test_speeds_and_fallback_name():
    assert cc._wanted_speeds("blitz,rapid,classical") == {"blitz", "rapid"}
    assert "daily" in cc._wanted_speeds("blitz,daily")
    assert cc._speed({"time_control": "60"}) == "bullet"
    assert cc._speed({"time_control": "1/86400"}) == "daily"
    assert cc._opening_name({}, ["a2a3"], "https://www.chess.com/openings/Anderssens-Opening-1...e5") == "Anderssens Opening"
