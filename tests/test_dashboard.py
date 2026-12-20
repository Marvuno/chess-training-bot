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
