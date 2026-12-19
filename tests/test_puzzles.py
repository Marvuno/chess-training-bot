import importlib
import time

import chess


def _fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("PUZZLES_FILE", str(tmp_path / "puzzles.json"))
    from chess_trainer.training import puzzles
    monkeypatch.setattr(puzzles, "STORE", str(tmp_path / "puzzles.json"))
    return puzzles


def test_time_trouble():
    from chess_trainer.training import puzzles
    assert puzzles._time_trouble([18000, 17000, 1200], 2, 180) is True     # 12s left in 3+0
    assert puzzles._time_trouble([18000, 17000, 2000], 2, 180) is False    # 20s, limit 18s
    assert puzzles._time_trouble([60000, 60000, 5000], 2, 600) is True    # 50s left in 10+0 (limit 60s)
    assert puzzles._time_trouble(None, 0, 60) is False


def test_candidates_only_my_moves():
    from chess_trainer.training import puzzles
    moves = [chess.Move.from_uci(u) for u in ("e2e4", "e7e5", "d1h5", "b8c6", "h5f7")]
    evals = [20, 20, 20, 20, 20, -600]    # white's move at ply 4 (Qxf7+?) drops a lot
    assert puzzles.candidates(moves, evals, chess.WHITE) == [4]
    assert puzzles.candidates(moves, evals, chess.BLACK) == []


def test_leitner_boxes(tmp_path, monkeypatch):
    puzzles = _fresh(tmp_path, monkeypatch)
    p = {"id": "g-1", "fen": chess.STARTING_FEN, "best": "e2e4", "played": "a2a3", "good": ["e2e4", "d2d4"],
         "side": "white", "box": 0, "due": 0, "seen": 0, "solved": 0}
    puzzles._put([p])
    assert puzzles.next_puzzle()["id"] == "g-1"
    assert "best" not in puzzles.public(puzzles.get("g-1"))
    assert puzzles.check("g-1", "d2d4", None)["correct"] is True
    assert puzzles.check("g-1", "a2a3", None).get("same_as_game") is True
    r = puzzles.record("g-1", True)
    assert r["box"] == 1 and r["due"] > time.time() + 0.9 * 86400
    assert puzzles.next_puzzle() is None          # not due again yet
    r = puzzles.record("g-1", False)
    assert r["box"] == 0
    puzzles.retire("g-1")
    assert puzzles.summary()["total"] == 0
