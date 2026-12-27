"""Game Review move labels: one quality label per move; time trouble / slow slide stack on top."""
import chess

from chess_trainer.review import game_review as gr


def _boards(sans):
    b = chess.Board()
    boards, moves = [b.copy()], []
    for s in sans:
        mv = b.parse_san(s)
        moves.append(mv)
        b.push(mv)
        boards.append(b.copy())
    return boards, moves


def test_labels_exclusive_and_stacking():
    boards, moves = _boards(["e4", "e5", "Nf3", "Nc6", "Bc4", "Nd4"])
    me = chess.WHITE
    # your view: 50 50 50 50 | your Bc4 fine | their Nd4 drops their chances by 35
    wps = [50, 50, 50, 50, 50, 50, 85]
    best = ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6"]
    clocks = [17000, 17000, 16000, 16000, 1000, 15000]   # your 3rd move started with 160 s, Bc4 with 160 -> fine
    labs = gr.move_labels(boards, moves, wps, best, [None] * 6, me, clocks, 180, [])
    assert [l["c"] for l in labs][:4] in (["book"] * 4, ["best"] * 4) or all(l["c"] in ("book", "best") for l in labs[:4])
    assert labs[5]["c"] == "blunder" and labs[5]["bs"] and labs[5]["bf"]
    assert all(isinstance(l.get("c"), (str, type(None))) for l in labs)  # exactly one quality label (or none)
    # time trouble stacks on a quality label: White's 5th ply (Bc4) after a clock of 10 s
    clocks = [17000, 17000, 1000, 16000, 900, 15000]
    labs = gr.move_labels(boards, moves, wps, best, [None] * 6, me, clocks, 180, [])
    assert labs[4].get("t") == 1 and labs[4]["c"] in ("best", "book")
    # a slow slide marks your moves inside it
    labs = gr.move_labels(boards, moves, wps, best, [None] * 6, me, None, None,
                          [{"kind": "drift", "ply": 2, "ply_end": 4}])
    assert labs[2].get("s") == 1 and labs[4].get("s") == 1 and not labs[3].get("s")
