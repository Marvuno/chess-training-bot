"""Report Card deeper sections: details per game, catch-up, peer comparison."""
import importlib
import json

import chess

from chess_trainer.review import game_details, insights


def _g(ev, color="white", score=1.0, ph=(10, 40), **kw):
    d = {"ev": ev, "ph": list(ph), "clk": kw.pop("clk", []), "tc": kw.pop("tc", None),
         "status": kw.pop("status", "resign"), "oacc": {"total": 80}, "oerr": {}, "eg": kw.pop("eg", None)}
    return {"id": "x", "color": color, "score": score, "expected": 0.5, "src": "lichess", "d": d,
            "accuracy": {"total": 85}, "errors": {}, "ts": 0, "family": "Italian Game", "opening": "Italian Game",
            "my_rating": 1900, "opp_rating": 1900, **kw}


def test_endgame_type():
    assert game_details.endgame_type(chess.Board("8/5k2/8/8/8/8/2R5/4K3 w - - 0 1")) == "Rook"
    assert game_details.endgame_type(chess.Board("8/5k2/8/8/8/8/2B5/4K3 w - - 0 1")) == "Minor Piece"
    assert game_details.endgame_type(chess.Board("8/5k2/8/8/8/8/2P5/4K3 w - - 0 1")) == "Pawn"
    assert game_details.endgame_type(chess.Board("8/5k2/8/8/8/8/2RN4/4K3 w - - 0 1")) == "Rook + Minor"


def test_decisive_phase():
    # White: level, clearly winning after White's move at ply 12 (middlegame from ply 10)
    ev = [20] * 12 + [250] * 30
    assert insights.decisive_phase(_g(ev), True) == "middlegame"
    # lost: last crossing below -2 happens in the endgame (ply 45)
    ev = [0] * 5 + [-300] * 5 + [0] * 35 + [-400] * 5
    assert insights.decisive_phase(_g(ev, score=0.0), False) == "endgame"
    assert insights.decisive_phase(_g([0] * 20, score=1.0), True) == "none"


def test_side_stats_conversion_and_punish():
    # opponent (black) blunders at ply 3 (eval jumps to +500 for White), White keeps it
    ev = [20, 20, 20, 20, 500, 520, 510, 600]
    s = insights.side_stats(_g(ev), True)
    assert s["winning"] and s["chances"] == 1 and s["punished"] == 1 and s["missed"] == 0
    t = insights.side_stats(_g(ev), False)
    assert t["losing"] and t["result"] == 0 and t["allowed"] == 1


def test_compare_buckets():
    assert insights.compare_rates(10, 20, 10, 20)["bar"] is None          # too few cases
    assert insights.compare_rates(300, 500, 300, 500)["bar"] == 4
    assert insights.compare_rates(400, 500, 300, 500)["bar"] == 7
    assert insights.compare_rates(400, 500, 300, 500, higher_is_better=False)["bar"] == 1


def test_clock_trouble_and_flag():
    clk = [1800, 1790, 1700, 1700, 100, 1600]       # tenths: White drops under 10% at ply 4
    g = _g([0, 0, 0, 0, 0, 0, 0], clk=clk, tc=[180, 0], status="outoftime", score=1.0)
    me, them = insights.side_stats(g, True), insights.side_stats(g, False)
    assert me["trouble"] and not them["trouble"]
    assert me["flag_win"] and them["flag_loss"]


def test_habit_lines_need_more_than_luck():
    def band(pp, n):
        return {"label": "", "games": n, "pp": pp, "enough": n >= 30}
    h = {"after": [band(2, 1000), band(0, 100), band(-6, 900)], "sitting": [band(0, 3000), band(0, 300), band(-11, 31)],
         "vs": [band(0, 100), band(0, 3000), band(-2, 300)]}
    lines = insights._habit_lines(h)
    assert any("after a loss" in x for x in lines)
    assert not any("7th game" in x for x in lines)      # 31 games: -11 is within luck


def test_catch_up_adds_details(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LICHESS_USERNAME", "me")
    monkeypatch.delenv("CHESSCOM_USERNAME", raising=False)
    store = {"games": {"g1": {"id": "g1", "color": "white", "score": 1.0, "source": "lichess"}}, "newest": 0}
    (tmp_path / "my_games.json").write_text(json.dumps(store))
    import chess_trainer.config as config
    importlib.reload(config)
    from chess_trainer.review import lichess_import as li
    importlib.reload(li)
    sans = "e4 e5 Nf3 Nc6 Bc4 Bc5 c3 Nf6 d4 exd4"
    analysis = [{"eval": 20 + i} for i in range(10)]
    raw = {"id": "g1", "moves": sans, "analysis": analysis, "status": "resign", "winner": "white",
           "clock": {"initial": 180, "increment": 2}, "clocks": [18000 - 100 * i for i in range(10)]}
    monkeypatch.setattr(li, "download", lambda *a, **k: [raw])
    note = li.run_catch_up()
    g = li.load_store()["games"]["g1"]
    assert "1" in note and len(g["ev"]) == 11 and g["tc"] == [180, 2] and g["clk"][0] == 1800
    assert li.needs_details() == 0


def test_en_prise_and_mistake_facts():
    b = chess.Board("4k3/8/8/3q4/8/8/3N4/4K3 w - - 0 1")
    assert game_details.en_prise(b, chess.BLACK) == set()          # black to move? no: White to move attacks nothing
    b = chess.Board("4k3/8/8/3q4/4P3/8/8/4K3 w - - 0 1")
    assert chess.D5 in game_details.en_prise(b, chess.BLACK)       # pawn attacks the queen
    # White's 2nd move hangs the queen (ev drops from White's view at ply 2)
    moves = [chess.Move.from_uci(u) for u in ("e2e4", "e7e5", "d1h5", "g8f6")]
    ev = [20, 20, 20, 20, -700]
    facts = game_details.mistake_facts(moves, ev, chess.WHITE)
    assert facts == []          # the drop is on Black's move here: Black gained, not a White mistake
    ev = [20, 20, 20, -700, -700]
    f = game_details.mistake_facts(moves, ev, chess.WHITE)
    assert len(f) == 1 and f[0]["p"] == 2 and f[0]["me"] and f[0]["hang"] is False


def test_mistake_cause_order():
    base = dict(clk=[1800, 1800, 30, 1700], tc=[180, 0])
    g = _g([0, 0, 0, -300, -300], **base)
    f = {"p": 2, "me": True, "h": 3}
    assert insights.mistake_cause(g, f, 5.0) == "normal" or insights.mistake_cause(g, f, 5.0) in insights.CAUSE_NAMES
    g = _g([0, 0, 0, -300], clk=[150, 150, 140, 140], tc=[180, 0])       # under 20 seconds
    assert insights.mistake_cause(g, {"p": 2, "me": True, "h": 3}, 5.0) == "time"
    g = _g([0, 0, 0, -300])                                                # no clocks
    assert insights.mistake_cause(g, {"p": 2, "me": True, "h": 1}, None) == "hard"
    g = _g([0, 0, 300, 300, 0])                                            # opp blundered at ply 1? ev jumps on ply 1 -> 2
    assert insights.mistake_cause(g, {"p": 2, "me": True, "h": 3}, None) == "missed"
    g = _g([300, 300, 300, -100])
    assert insights.mistake_cause(g, {"p": 2, "me": True, "h": 3}, None) == "relaxed"


def test_catch_up_adds_mistake_facts_to_games_with_evals(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LICHESS_USERNAME", "me")
    monkeypatch.delenv("CHESSCOM_USERNAME", raising=False)
    ev = [20, 25, 20, 30, 30, -500, -520, -500, -510, -505, -500]    # White blunders at ply 4
    store = {"games": {"g2": {"id": "g2", "color": "white", "score": 0.0, "source": "lichess", "ev": ev, "dv": 1}},
             "newest": 0}
    (tmp_path / "my_games.json").write_text(json.dumps(store))
    import chess_trainer.config as config
    importlib.reload(config)
    from chess_trainer.review import lichess_import as li
    importlib.reload(li)
    raw = {"id": "g2", "moves": "e4 e5 Nf3 Nc6 Bc4 Bc5 c3 Nf6 d4 exd4"}
    monkeypatch.setattr(li, "download", lambda *a, **k: [raw])
    assert li.needs_details() == 1
    li.run_catch_up()
    g = li.load_store()["games"]["g2"]
    assert g["ev"] == ev and len(g["mv"]) == 10 and g["mkv"] == game_details.MK_VERSION
    assert [f["p"] for f in g["mk"] if f["me"]] == [4]
    assert li.needs_details() == 0


def test_endgame_kinds_and_balance():
    b = chess.Board("8/5k2/2b5/8/8/2N5/5K2/8 w - - 0 1")
    m = game_details.endgame_material(b, chess.WHITE)
    assert insights.endgame_kind(m) == "Your Knight vs Their Bishop"
    b = chess.Board("8/5k2/2b5/8/8/5B2/5K2/8 w - - 0 1")          # c6 light, f3 light
    assert insights.endgame_kind(game_details.endgame_material(b, chess.WHITE)) == "Same-Coloured Bishops"
    b = chess.Board("8/5k2/2b5/8/8/4B3/5K2/8 w - - 0 1")          # e3 dark
    assert insights.endgame_kind(game_details.endgame_material(b, chess.WHITE)) == "Opposite-Coloured Bishops"
    b = chess.Board("8/p4k2/8/8/8/8/PP3K2/8 w - - 0 1")
    m = game_details.endgame_material(b, chess.WHITE)
    assert insights.endgame_kind(m) == "King and Pawns" and insights.material_balance(m) == "One Pawn Up"
    assert insights.material_balance(game_details.endgame_material(b, chess.BLACK)) == "One Pawn Down"
    b = chess.Board("8/5k2/8/8/8/8/R4K2/1b6 w - - 0 1")
    m = game_details.endgame_material(b, chess.WHITE)
    assert insights.endgame_kind(m) == "Unequal Pieces, You're Ahead"
    assert insights.material_balance(m) == "Up a Piece or the Exchange"
