"""Competitor Analysis: account checks, per-game records, report and rehearsal moves."""
import importlib


def _raw(i, me_white, winner, moves="e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6", status="resign"):
    me = {"user": {"id": "rival", "name": "Rival"}, "rating": 1800}
    opp = {"user": {"id": f"o{i}", "name": f"O{i}"}, "rating": 1800}
    return {"id": f"g{i}", "variant": "standard", "status": status, "speed": "blitz", "createdAt": 1760000000000 + i,
            "winner": winner, "moves": moves, "players": {"white": me if me_white else opp, "black": opp if me_white else me},
            "clocks": [17000, 17000, 16000, 1000, 15000, 900, 14000, 800], "clock": {"initial": 180, "increment": 0},
            "opening": {"name": "Sicilian Defense: Najdorf Variation"}}


def _fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import chess_trainer.config as config
    importlib.reload(config)
    from chess_trainer.review import lichess_import, scout
    importlib.reload(lichess_import)
    return importlib.reload(scout)


def test_record_and_report(tmp_path, monkeypatch):
    scout = _fresh(tmp_path, monkeypatch)
    rec = scout.record(_raw(1, False, "white"), "lichess", "Rival", False, None, None)
    assert rec["color"] == "black" and rec["score"] == 0 and rec["expected"] == 0.5
    assert rec["family"] == "Sicilian Defense" and rec["low_clock_end"] is True  # 8 s left of 180
    assert scout.record(_raw(2, True, None), "lichess", "someone_else", False, None, None) is None

    data = scout.load()
    games = {}
    for i in range(12):  # as Black in the Sicilian: lost 10 of 12
        r = scout.record(_raw(i, False, "white" if i < 10 else "black"), "lichess", "Rival", False, None, None)
        games[r["key"]] = r
    data["profiles"]["p1"] = {"id": "p1", "name": "Rival", "accounts": [{"site": "lichess", "username": "Rival"}],
                              "speeds": "blitz", "created": 0, "updated": 1, "mode": "quick", "games": games}
    scout._save(data)
    rep = scout.build_report("p1")
    assert rep["steer"][0]["family"] == "Sicilian Defense" and rep["steer"][0]["your_color"] == "white"
    assert rep["as_black"][0]["line"] == "1. e4"
    assert any(h["label"] == "Games Ending in Time Trouble" and h["flag"] for h in rep["habits"])

    scout.set_pending("chal1", "p1")
    lines = scout.rehearsal_for("chal1")["lines"]
    assert scout.rehearsal_move(lines["black"], ["e2e4"]) == "c7c5"
    assert scout.rehearsal_move(lines["black"], ["d2d4"]) is None
    assert scout.rehearsal_for("other") is None


def test_create_refuses_missing_account(tmp_path, monkeypatch):
    scout = _fresh(tmp_path, monkeypatch)
    fake = {"ghost": False, "real": True}
    monkeypatch.setattr(scout, "check_account", lambda site, u: {"site": site, "username": u, "exists": fake[u],
                                                                  "status": None, "note": "" if fake[u] else "Not Found"})
    res = scout.create("X", [{"site": "lichess", "username": "real"}, {"site": "chesscom", "username": "ghost"}])
    assert not res["ok"] and "ghost" in res["error"] and not scout.load()["profiles"]
    assert scout.create("X", [{"site": "lichess", "username": "real"}])["ok"]


def test_plans_pick_reachable_move_order(tmp_path, monkeypatch):
    """He always answers 1.e4 with 1...e5; he does badly after 2.f4 and fine after 2.Nf3.
    A rare line where he is even worse (1.d4, 3 games) must not win: you can't rely on it."""
    scout = _fresh(tmp_path, monkeypatch)
    gs = []
    for i in range(40):
        gs.append({"moves": ["e2e4", "e7e5", "g1f3", "b8c6"], "score": 0.5, "expected": 0.5, "opening": "Italian"})
    for i in range(30):
        gs.append({"moves": ["e2e4", "e7e5", "f2f4", "e5f4"], "score": 0.0, "expected": 0.5, "opening": "King's Gambit Accepted"})
    for i in range(3):
        gs.append({"moves": ["d2d4", "d7d5"], "score": 0.0, "expected": 0.6, "opening": "Queen's Pawn"})
    plans = scout._plans(gs, you_white=True)
    best = plans[0]
    assert [m["san"] for m in best["line"]][:3] == ["e4", "e5", "f4"]
    assert best["family"] == "King's Gambit Accepted" and best["value"] < 0
    assert scout._line_text(best["line"]).startswith("1.e4 e5 2.f4")
