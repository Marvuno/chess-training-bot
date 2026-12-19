"""Quick test of a local Maia-3 install (run it with the Maia environment's Python).

    maia3-env\\Scripts\\python.exe try_maia3.py

It starts Maia-3 as a UCI engine (the same way the bot talks to Stockfish),
prints the options it offers, then asks for a move in a few positions at a
2000 rating and times each answer. Nothing here touches your bot or its data.
"""
import os
import sys
import time

import chess
import chess.engine

MODEL = os.getenv("MAIA_MODEL", "23m")      # 5m / 23m / 79m
RATING = int(os.getenv("MAIA_ELO", "2000"))  # Lichess blitz scale

# maia3-uci.exe sits next to this environment's python.exe
exe = os.path.join(os.path.dirname(sys.executable), "maia3-uci.exe" if os.name == "nt" else "maia3-uci")
cmd = [exe, "--model", MODEL, "--device", "cpu", "--no-use-amp"]
print("Starting:", " ".join(cmd))

engine = chess.engine.SimpleEngine.popen_uci(cmd)
try:
    print("\nOptions Maia-3 offers:")
    for name, opt in engine.options.items():
        print(f"  {name}: default={opt.default}")

    wanted = {"SelfElo": RATING, "OppoElo": RATING, "Temperature": 1.0}
    engine.configure({k: v for k, v in wanted.items() if k in engine.options})

    positions = {
        "Start position": chess.STARTING_FEN,
        "Italian Game": "r1bqk1nr/pppp1ppp/2n5/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4",
        "Queen's Gambit Declined": "rnbqkb1r/ppp2ppp/4pn2/3p4/2PP4/2N5/PP2PPPP/R1BQKBNR w KQkq - 2 4",
    }
    print(f"\nModel {MODEL}, playing at {RATING}:")
    for name, fen in positions.items():
        board = chess.Board(fen)
        t = time.time()
        result = engine.play(board, chess.engine.Limit(nodes=1))
        print(f"  {name}: plays {board.san(result.move)}  ({time.time() - t:.2f}s)")

    # what a human at this rating would likely play here (top 3 with MultiPV)
    if "MultiPV" in engine.options:
        board = chess.Board(positions["Italian Game"])
        infos = engine.analyse(board, chess.engine.Limit(nodes=1), multipv=3)
        print("\nTop human-like moves in the Italian Game position:")
        for info in infos:
            if info.get("pv"):
                print(f"  {board.san(info['pv'][0])}  {info.get('score')}")
    print("\nMaia-3 works. Send this output to Claude.")
finally:
    engine.quit()
