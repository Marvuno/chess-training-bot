"""Tidy your .env: keeps your values, drops settings that are just the default
or no longer used, and lays it out like .env_example. Your old file is kept as
.env.bak. Run once:   .venv\\Scripts\\python.exe scripts\\tidy_env.py
"""
import os
import re
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.path.join(ROOT, ".env")

# Lines shown in the tidy file, in order (from .env_example)
MAIN = ["LICHESS_BOT_TOKEN", "LICHESS_USERNAME", "GEMINI_API_KEY", "CLOCK_MINUTES", "CLOCK_INCREMENT",
        "COACH_LEVEL", "IMPORT_PERF", "LICHESS_DB_RATINGS"]
# Advanced settings and their defaults: kept only when you changed them
ADVANCED = {
    "STOCKFISH_PATH": None, "LICHESS_BOT_NAME": None, "BOT_DISPLAY_NAME": "Castle", "PUZZLES": "on", "PUZZLE_VERIFY_TIME": "0.8", "BACKUP": "on", "MAIA_MODEL": "23m", "MAIA_UCI_PATH": None, "COACH": "on", "COACH_EMOJI": "on", "COACH_LLM": "on",
    "GEMINI_MODEL": "gemini-flash-latest", "GEMINI_LITE_MODEL": "gemini-flash-lite-latest",
    "COACH_TIME": "0.3", "COACH_BEST_TIME": "1.0",
    "BOOK_MAX_PLY": "24", "BOOK_VARIETY": "0.5", "BOOK_MIN_SHARE": "0.03",
    "DRILL_MOVES": "12", "DRAW_ACCEPT_CP": "50", "DRAW_ACCEPT_LEVEL_MOVES": "5", "DRAW_ACCEPT_LOSING_CP": "-300", "DRAW_OFFER_MOVES": "10",
    "DRAW_OFFER_CP": "25", "DRAW_OFFER_MIN_MOVE": "30", "DRAW_QUIET_MOVES": "10", "DRAW_OFFER_GAP": "20",
    "RESIGN": "on", "RESIGN_CP": "-1000", "RESIGN_MOVES": "3",
    "TOURNAMENT_WINS": "3", "TOURNAMENT_CLOCK_MINUTES": "30", "TOURNAMENT_CLOCK_INCREMENT": "0", "SIDELINE_CHANCE": "0.12", "WEAK_SPOT_STEER": "0.75", "WEAK_SPOT_MASTERED": "3",
    "DRILL_WEAK_SPOT_STEER": "0.30", "DRILL_SIDELINE_CHANCE": "0.25",
    "AUTO_DEEPEN": "on", "AUTO_DEEPEN_MAX_REQUESTS": "300",
    "IMPORT_MAX": "0", "IMPORT_WORKERS": "3", "IMPORT_ANALYSIS_TIME": "0.05", "IMPORT_WEAK_SPOTS": "on",
    "LICHESS_DB_SPEEDS": "blitz,rapid", "REVIEW_SWEEP_TIME": "0.08", "REVIEW_DEEP_TIME": "0.8",
    "EXPLORER_TOKEN": None, "DATA_DIR": None,
}
# Paths that only matter if they point somewhere other than the defaults
DROP_IF_SAME = {"STOCKFISH_PATH": ["/usr/games/stockfish", "stockfish"]}


def read(path):
    vals = {}
    for line in open(path, encoding="utf-8"):
        m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*)$", line)
        if not m:
            continue
        v = m.group(2).strip()
        if v[:1] in "\"'":
            q = v[0]
            v = v[1:v.find(q, 1)] if q in v[1:] else v[1:]
        else:
            v = v.split(" #")[0].strip()
        vals[m.group(1)] = v
    return vals


def main():
    if not os.path.exists(ENV):
        print("No .env found next to this project - copy .env_example to .env first.")
        return
    vals = read(ENV)
    example = open(os.path.join(ROOT, ".env_example"), encoding="utf-8").read()
    out = []
    for line in example.splitlines():
        m = re.match(r"([A-Z0-9_]+)=", line)
        if m and m.group(1) in MAIN and m.group(1) in vals:
            out.append(f'{m.group(1)}="{vals[m.group(1)]}"')
        else:
            out.append(line)
    kept, dropped = [], []
    for k, v in vals.items():
        if k in MAIN:
            continue
        default = ADVANCED.get(k, "unknown")
        if k not in ADVANCED:
            dropped.append(f"{k} (no longer used)")
        elif k == "LICHESS_BOT_NAME":
            dropped.append(f"{k} (now read from your token automatically)")
        elif (v == "" or v == default or v in DROP_IF_SAME.get(k, [])
              or (k == "STOCKFISH_PATH" and v.replace(chr(92), "/").endswith("stockfish/stockfish-windows-x86-64-universal.exe"))):
            dropped.append(f"{k} (same as default)")
        else:
            kept.append(f'{k}="{v}"')
    if kept:
        out += ["", "# ===== Advanced (your changes from the defaults) ====="] + kept
    shutil.copy(ENV, ENV + ".bak")
    with open(ENV, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print("Tidied .env (old file saved as .env.bak).")
    print("Kept your advanced settings:", ", ".join(k.split("=")[0] for k in kept) or "none")
    print("Removed:", ", ".join(dropped) or "nothing")


if __name__ == "__main__":
    main()
