"""Report Card dashboard: ranking by score vs expected, leaks by points lost."""
import importlib
import json


def test_dashboard_ranks_and_leaks(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    games = {}
    # 12 games of Opening A as white: scored 100% vs 50% expected -> strongest
    for i in range(12):
        games[f"a{i}"] = {"id": f"a{i}", "family": "Opening A", "color": "white", "score": 1, "expected": 0.5,
                          "created": 1_700_000_000_000 + i, "accuracy": {"opening": 90}}
    # 20 games of Opening B as black: scored 0 vs 0.5 -> weakest and biggest leak
    for i in range(20):
        games[f"b{i}"] = {"id": f"b{i}", "family": "Opening B", "color": "black", "score": 0, "expected": 0.5,
                          "created": 1_700_000_000_000 + i, "accuracy": {"opening": 70}}
    # 3 games of Opening C: too few to rank
    for i in range(3):
        games[f"c{i}"] = {"id": f"c{i}", "family": "Opening C", "color": "white", "score": 0, "expected": 0.5,
                          "created": 1_700_000_000_000 + i}
    (tmp_path / "my_games.json").write_text(json.dumps({"games": games}))
    import chess_trainer.config as config
    importlib.reload(config)
    from chess_trainer.review import lichess_import, dashboard
    from chess_trainer.training import training_log
    for m in (lichess_import, training_log, dashboard):
        importlib.reload(m)

    d = dashboard.build("lichess")
    assert d["games"] == 35
    assert d["strongest"]["white"][0]["family"] == "Opening A"
    assert d["weakest"]["black"][0]["family"] == "Opening B"
    assert d["leaks"][0]["family"] == "Opening B" and d["leaks"][0]["points"] == -10.0
    assert d["unranked"] == 1
    assert all(r["family"] != "Opening C" for r in d["ranked"])


def _setup(tmp_path, monkeypatch, games, log=None):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "my_games.json").write_text(json.dumps({"games": games}))
    if log is not None:
        (tmp_path / "training_log.json").write_text(json.dumps(log))
    import chess_trainer.config as config
    importlib.reload(config)
    from chess_trainer.review import lichess_import, dashboard
    from chess_trainer.training import training_log
    for m in (lichess_import, training_log, dashboard):
        importlib.reload(m)
    return dashboard


def test_loss_phase_rules():
    from chess_trainer.review.dashboard import loss_phase
    assert loss_phase({"eval12": -2.0, "errors": {"endgame": 1}}) == "opening"
    assert loss_phase({"eval12": 0.3, "errors": {"opening": 1, "middlegame": 1}}) == "middlegame"
    assert loss_phase({"eval12": 0.3, "errors": {"opening": 1}}) == "none"      # opening slip, still fine at move 12
    assert loss_phase({"eval12": -0.8, "errors": {"opening": 1}}) == "opening"
    assert loss_phase({"eval12": 0.0, "errors": {}}) == "none"


def test_filters_variations_and_plan(tmp_path, monkeypatch):
    import time
    now_ms = int(time.time() * 1000)
    old_ms = now_ms - 400 * 86400 * 1000
    games = {}
    for i in range(12):   # recent, two variations of one family as black, all lost
        name = "Sicilian Defense: Najdorf Variation" if i < 6 else "Sicilian Defense: Alapin Variation"
        games[f"s{i}"] = {"id": f"s{i}", "family": "Sicilian Defense", "opening": name, "color": "black",
                          "score": 0, "expected": 0.5, "created": now_ms - i * 1000, "speed": "blitz",
                          "eval12": -2.0, "errors": {"opening": 1}}
    for i in range(4):   # a year old, as white
        games[f"o{i}"] = {"id": f"o{i}", "family": "Italian Game", "opening": "Italian Game", "color": "white",
                          "score": 1, "expected": 0.5, "created": old_ms - i, "speed": "rapid"}
    log = {"games": [], "weak_spots": {
        "e2e4 c7c5 g1f3": {"side": "black", "misses": 2, "streak": 0, "expected_san": "d6",
                           "last_played_san": "a6", "opening": "Sicilian Defense", "last_seen": now_ms / 1000}}}
    dashboard = _setup(tmp_path, monkeypatch, games, log)

    assert len(dashboard.games("lichess")) == 16
    assert len(dashboard.games("lichess", color="white")) == 4
    assert len(dashboard.games("lichess", period="30")) == 12
    assert len(dashboard.games("lichess", speed="rapid")) == 4

    d = dashboard.build("lichess", color="black")
    row = next(r for r in d["rows"] if r["family"] == "Sicilian Defense")
    assert {v["name"] for v in row["variations"]} == {"Sicilian Defense: Najdorf Variation",
                                                    "Sicilian Defense: Alapin Variation"}
    assert d["losses"]["total"] == 12 and d["losses"]["parts"][0] == {"phase": "opening", "games": 12, "pct": 100}

    plan = dashboard.practice_plan(15)
    kinds = [s["kind"] for s in plan["steps"]]
    assert kinds[0] == "weak" and plan["steps"][0]["side"] == "black"
    assert "leak" in kinds
    assert sum(s["minutes"] for s in plan["steps"]) <= 15
