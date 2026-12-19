import chess

from chess_trainer.review import position_insight as P


def test_iqp_and_blockade_square():
    b = chess.Board("r1bq1rk1/pp2bppp/2n1pn2/8/3P4/2NB1N2/PP3PPP/R1BQ1RK1 w - - 0 10")
    d = P.diagnose(b, chess.WHITE)
    assert any("Isolated queen's pawn" in t for t in d["types"])
    assert any("d5" in i for i in d["imbalances"])  # the opponent's blockade outpost


def test_rook_endgame_and_king_plan():
    b = chess.Board("8/5pk1/6p1/R6p/r6P/6P1/5PK1/8 w - - 0 40")
    assert P.diagnose(b, chess.WHITE)["types"] == ["Rook endgame"]
    plan = P.plan_from_line(b, ["g2f3", "g7f6", "f3e3", "f6e6"])
    assert plan["steps"][0].startswith("bring the king up")


def test_minority_attack_steps_merge():
    b = chess.Board("r1bq1rk1/pp1nbppp/2p2n2/3p2B1/3P4/2NBPN2/PPQ2PPP/R3K2R w KQ - 0 10")
    assert any("Carlsbad" in t for t in P.diagnose(b, chess.WHITE)["types"])
    plan = P.plan_from_line(b, ["a2a3", "a7a5", "a1b1", "f8e8", "b2b4", "a5b4", "a3b4"])
    assert plan["wing"] == "queenside"


def test_drift_needs_many_small_losses():
    wps, v = [], 60.0
    for i in range(30):
        wps.append(v)
        v -= 3 if i % 2 == 0 else 0
    mover = [i % 2 == 0 for i in range(len(wps) - 1)]
    assert P.find_drifts(wps, mover)
    flat = [50.0] * 30
    assert P.find_drifts(flat, mover) == []
