"""Opening Practice: the weak-spot step ("+weak" source) steers to due weak spots almost every move."""
from chess_trainer.training import line_drill


def test_weak_focus_steers(monkeypatch):
    spots = {"e2e4 c7c5 g1f3 d7d6 b1c3": {"side": "black", "misses": 2}}
    monkeypatch.setattr(line_drill.training_log, "due_spots", lambda side: spots)
    monkeypatch.setattr(line_drill.random, "random", lambda: 0.5)   # above DRILL (0.30), below focus (0.9)
    seq = ["e2e4", "c7c5"]
    assert line_drill._steer_to_weak_spot(seq, "black") is None
    assert line_drill._steer_to_weak_spot(seq, "black", line_drill.WEAK_FOCUS_STEER) == "g1f3"
    mv, _ = line_drill.opponent_move(["e2e4", "c7c5"], seq, "black", 0.0, "master+weak")
    assert mv == "g1f3"
