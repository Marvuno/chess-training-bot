"""Aggressive style: trap moves stay within the bot's normal strength."""
import chess
import chess.engine
import pytest

from chess_trainer.bot import tournament_styles as ts
from chess_trainer.bot.trainer import STOCKFISH_PATH


@pytest.fixture(scope="module")
def sf():
    if not STOCKFISH_PATH:
        pytest.skip("no Stockfish")
    eng = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
    yield eng
    eng.quit()


def _obj(sf, board, uci):
    b = board.copy()
    b.push_uci(uci)
    info = sf.analyse(b, chess.engine.Limit(depth=12))
    return -info["score"].pov(b.turn).score(mate_score=10000)


def test_never_much_better_or_much_worse(sf, monkeypatch):
    monkeypatch.setattr(ts, "TRAP_THINK", 1.0)
    # Italian-type middlegame, White to move, normal move = a quiet one
    board = chess.Board("r1bq1rk1/pppp1ppp/2n2n2/2b1p3/2B1P3/2NP1N2/PPP2PPP/R1BQK2R w KQ - 0 6")
    normal = "e1g1"
    pick = ts.trap_move(board, normal, sf)
    if pick:
        base, got = _obj(sf, board, normal), _obj(sf, board, pick)
        assert got >= base - ts.TRAP_RISK - 60          # analysis noise allowed
        assert got <= base + ts.TRAP_UPCAP + 60


def test_does_not_upgrade_a_weak_normal_move(sf, monkeypatch):
    """Normal (Elo-limited) move hangs nothing big but is poor; a winning capture exists.
    The style must not swap in a much stronger move."""
    monkeypatch.setattr(ts, "TRAP_THINK", 1.0)
    board = chess.Board("rnb1kbnr/pppp1ppp/8/4p1q1/4P3/3P4/PPP2PPP/RNBQKBNR w KQkq - 0 3")
    pick = ts.trap_move(board, "a2a3", sf)       # Bxg5 wins the queen
    assert pick != "c1g5"


def test_prefers_trap_with_likely_human_error(sf, monkeypatch):
    monkeypatch.setattr(ts, "TRAP_THINK", 1.0)
    board = chess.Board()
    # with a predictor that always "plays" a bad reply, any candidate is scored on it - just check it runs
    pick = ts.trap_move(board, "e2e4", sf, predict=lambda b: [next(iter(b.legal_moves)).uci()])
    assert pick is None or chess.Move.from_uci(pick) in board.legal_moves
