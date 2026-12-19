"""Maia-3: the optional human-like opponent.

Maia-3 is a separate download (see README, "Optional: Maia-3"), installed in its
own environment (maia3-env/) and run as a UCI engine - the same way the bot runs
Stockfish. Nothing from Maia is part of this project's code.

It plays on the Lichess (blitz) rating scale: we set SelfElo (its own level) and
OppoElo (yours) to the saved Maia rating (strength.py, kind "maia"), which adapts
to your results with Glicko-2. It moves at once (no search: one look per move).

Settings (.env): MAIA_MODEL (5m / 23m / 79m, default 23m), MAIA_UCI_PATH (only if
installed somewhere else).
"""
from __future__ import annotations

import os
import threading
from typing import List, Optional

import chess
import chess.engine

from chess_trainer.config import maia_uci_path

MODEL = (os.getenv("MAIA_MODEL") or "23m").strip().lower()
_lock = threading.Lock()


def available() -> bool:
    return maia_uci_path() is not None


def start() -> chess.engine.SimpleEngine:
    path = maia_uci_path()
    if not path:
        raise FileNotFoundError("Maia-3 is not installed (see README: Optional: Maia-3).")
    eng = chess.engine.SimpleEngine.popen_uci([path, "--model", MODEL, "--device", "cpu", "--no-use-amp"],
                                              timeout=120)
    return eng


def configure(eng, rating: int, your_rating: Optional[int] = None) -> None:
    opts = {"SelfElo": int(rating), "OppoElo": int(your_rating or rating)}
    eng.configure({k: v for k, v in opts.items() if k in eng.options})


def choose_move(eng, board: chess.Board) -> str:
    return eng.play(board, chess.engine.Limit(nodes=1)).move.uci()


def top_moves(eng, board: chess.Board, n: int = 5) -> List[str]:
    """Maia's most likely human moves here (best first)."""
    infos = eng.analyse(board, chess.engine.Limit(nodes=1), multipv=n)
    infos = infos if isinstance(infos, list) else [infos]
    return [i["pv"][0].uci() for i in infos if i.get("pv")]
