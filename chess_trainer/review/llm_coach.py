"""LLM coach for Game Review (Google Gemini, free tier).

The rule: Stockfish and python-chess decide every fact; the LLM only explains
them. Each prompt carries the checked facts (evals, best lines, the line after
your move, threats, position features), and every piece move the LLM mentions
is checked against the moves in those facts. A moment whose text mentions a
move that isn't there falls back to the rule-based explanation.

One request per game (all moments at once), one per "Ask the Coach" question.
Results are stored with the review in game_reviews.json.

Settings (.env):
  GEMINI_API_KEY   your key from aistudio.google.com (required)
  GEMINI_MODEL     main model id (default gemini-flash-latest; if Google rejects
                   it, the newest available Flash model is picked automatically)
  GEMINI_LITE_MODEL  backup model (default gemini-flash-lite-latest, auto-picked
                   the same way). Used when the main model is busy or over its
                   daily limit, and first for "Ask the Coach" questions.
  COACH_LLM        on / off (default on when a key is set)
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Dict, List, Optional

import chess
import requests

API = "https://generativelanguage.googleapis.com/v1beta"
_MODEL_CACHE: Dict[str, str] = {}

SYSTEM = """You are a friendly, practical chess coach for a club player rated about 1900-2000.
You explain the key moments of the player's own game.

Strict rules:
- Use ONLY the facts given: evaluations, winning chances, best moves, lines, threats and position features.
  Never invent moves, variations or evaluations. Only mention moves that appear in the facts.
- Explain ideas, not just moves: what the position was about, what the player should have noticed,
  and which direction (plan) to steer the game in.
- Teach a thinking habit the player can reuse (e.g. "before every move, check your opponent's best reply").
- Think like a strong coach about DIRECTION, not just moves. When the facts give a position_type and a
  usual_plan, say what kind of position it is and what that usually asks for, then connect it to the
  engine_plan (e.g. "this is a Carlsbad structure, so the queenside minority attack is the plan - that's
  what b4 starts"). If your_move_wing differs from engine_plan_wing, point out that the player played on the
  wrong side of the board. Use the imbalances (bishop pair, outposts, passed pawns, open files, king safety)
  to explain WHY a plan is right. In endgames, explain the endgame principle that decides it.
- A "drift" moment is a stretch of several moves where the player slowly lost ground without one big
  mistake. Explain the plan they should have followed across those moves and what their moves did instead.
- Never invent a position type or plan that isn't in the facts.
- Plain, simple English. Short sentences. No jargon without explanation.
- Address the player as "you". The opponent is "your opponent".
- Write chess moves in standard notation exactly as given (e.g. Nf3, exd5, O-O).
"""

GAME_TASK = """Here are the facts for the key moments of one game, as JSON.
Return JSON only, in this shape:
{"lesson": "2-3 sentences: the main theme of this game (what kind of positions it was about and the plan or principle that decided it) and the one habit to train",
 "moments": [{"ply": <same ply number>,
              "coach": "2-4 sentences explaining what happened and why"}]}
Include every moment, in the same order.

The engine facts (winning chances, what went wrong, the better move, position type, usual plan, engine plan) are
already shown to the player right above your text, so don't repeat them. Add what they don't say: the idea
behind the better move, why the player's move fails, and what in the position should have tipped them off -
naming the concrete pieces, squares and moves from the facts. No generic advice ("play actively", "prioritise
king safety", "check all forcing moves") unless you tie it to a named piece or square.

FACTS:
"""

ASK_TASK = """A player asks a question about one position of their game. Answer in 2-5 sentences,
using ONLY the facts below (engine analysis of the position and of any move the player asked about).
If the facts don't answer the question, say what the facts do show instead.
Return JSON only: {"answer": "..."}

FACTS:
"""


def enabled() -> bool:
    return bool(os.getenv("GEMINI_API_KEY")) and os.getenv("COACH_LLM", "on").lower() not in ("off", "0", "false")


# ---- Gemini ----------------------------------------------------------------------
class LLMError(RuntimeError):
    pass


def _pick_model(key: str, lite: bool = False) -> str:
    """Newest Flash (or Flash-Lite) model this key can use (no live / tts / image)."""
    slot = "lite" if lite else "auto"
    if slot in _MODEL_CACHE:
        return _MODEL_CACHE[slot]
    r = requests.get(f"{API}/models", params={"pageSize": 200}, headers={"x-goog-api-key": key}, timeout=20)
    if r.status_code != 200:
        raise LLMError(f"Gemini Model List Failed ({r.status_code})")
    pattern = r"gemini-(\d+(?:\.\d+)?)-flash-lite" if lite else r"gemini-(\d+(?:\.\d+)?)-flash"
    best = None
    for m in r.json().get("models", []):
        name = m.get("name", "").split("/")[-1]
        if "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        hit = re.fullmatch(pattern, name)
        if hit and (best is None or float(hit.group(1)) > best[0]):
            best = (float(hit.group(1)), name)
    if not best:
        raise LLMError("No Gemini Flash Model Available for This Key")
    _MODEL_CACHE[slot] = best[1]
    print(f"[coach-llm] using model {best[1]}")
    return best[1]


BUSY = (500, 502, 503, 504)
WAITS = (2, 6)  # seconds between retries when Gemini is overloaded


def _models(key: str, prefer_lite: bool) -> List[str]:
    main = _MODEL_CACHE.get("auto") or os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    lite = _MODEL_CACHE.get("lite") or os.getenv("GEMINI_LITE_MODEL", "gemini-flash-lite-latest")
    return [lite, main] if prefer_lite else [main, lite]


def call_gemini(task: str, payload: dict, prefer_lite: bool = False) -> dict:
    """Try the main Flash model (retrying when Gemini is busy), then Flash-Lite,
    which has its own, much larger free allowance."""
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise LLMError("No GEMINI_API_KEY in .env")
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": task + json.dumps(payload, ensure_ascii=False)}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4},
    }
    last = "Gemini Did Not Answer"
    for i, model in enumerate(_models(key, prefer_lite)):
        is_lite = "lite" in model
        r = None
        tried_pick = False
        attempt = 0
        while attempt <= len(WAITS):
            try:
                r = requests.post(f"{API}/models/{model}:generateContent", json=body,
                                  headers={"x-goog-api-key": key}, timeout=90)
            except requests.RequestException as e:
                raise LLMError(f"Could Not Reach Gemini: {e}")
            if r.status_code == 404 and not tried_pick:
                tried_pick = True
                model = _pick_model(key, lite=is_lite)
                continue
            if r.status_code in BUSY and attempt < len(WAITS):
                print(f"[coach-llm] {model} busy ({r.status_code}), retrying in {WAITS[attempt]}s")
                time.sleep(WAITS[attempt])
                attempt += 1
                continue
            break
        if r.status_code == 200:
            try:
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text.startswith("```"):
                    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
                data = json.loads(text)
                data["_model"] = model
                return data
            except (KeyError, IndexError, ValueError) as e:
                last = f"Gemini Gave an Unreadable Answer ({e})"
                continue
        if r.status_code in (401, 403):
            raise LLMError("Gemini Rejected the API Key - Check GEMINI_API_KEY")
        if r.status_code == 429:
            last = "Gemini Free Limit Reached for Today - Try Again After 4pm Hong Kong Time"
        elif r.status_code in BUSY:
            last = "Gemini Is Busy Right Now - Try Again in a Few Minutes"
        else:
            last = f"Gemini Error {r.status_code}: {r.text[:160]}"
        print(f"[coach-llm] {model}: {last}" + ("; trying the next model" if i == 0 else ""))
    raise LLMError(last)


# ---- facts --------------------------------------------------------------------
def position_features(board: chess.Board, me: bool) -> List[str]:
    """Plain, checkable facts about a position, from your point of view."""
    out = []
    val = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
    mat = lambda c: sum(v * len(board.pieces(p, c)) for p, v in val.items())
    diff = mat(me) - mat(not me)
    out.append("Material: equal" if diff == 0 else f"Material: you are {'up' if diff > 0 else 'down'} {abs(diff)} point(s)")
    for color, who in ((me, "Your"), (not me, "Your opponent's")):
        k = board.king(color)
        if k is None:
            continue
        file_, rank = chess.square_file(k), chess.square_rank(k)
        home = 0 if color == chess.WHITE else 7
        castled = rank == home and file_ in (6, 2)
        step = 1 if color == chess.WHITE else -1
        shield = 0
        for df in (-1, 0, 1):
            f = file_ + df
            if 0 <= f < 8:
                for dr in (1, 2):
                    r = rank + step * dr
                    if 0 <= r < 8 and board.piece_at(chess.square(f, r)) == chess.Piece(chess.PAWN, color):
                        shield += 1
                        break
        state = "castled" if castled else ("still in the centre" if file_ in (3, 4) else "on " + chess.square_name(k))
        attackers = sum(len(board.attackers(not color, sq)) for sq in chess.SquareSet(chess.BB_KING_ATTACKS[k]))
        out.append(f"{who} king: {state}, {shield}/3 pawn shield, {attackers} enemy attacks near it")
    # files
    for f in range(8):
        wp = board.pieces(chess.PAWN, chess.WHITE) & chess.BB_FILES[f]
        bp = board.pieces(chess.PAWN, chess.BLACK) & chess.BB_FILES[f]
        if not wp and not bp:
            rooks = [c for c in (me, not me) if (board.pieces(chess.ROOK, c) | board.pieces(chess.QUEEN, c)) & chess.BB_FILES[f]]
            note = ""
            if rooks:
                note = " (" + " and ".join("you" if c == me else "opponent" for c in rooks) + " on it)"
            out.append(f"Open {chess.FILE_NAMES[f]}-file{note}")
    # pawn structure
    for color, who in ((me, "You have"), (not me, "Your opponent has")):
        pawns = board.pieces(chess.PAWN, color)
        passed, isolated, doubled = [], [], set()
        for sq in pawns:
            f, r = chess.square_file(sq), chess.square_rank(sq)
            adj = [x for x in (f - 1, f + 1) if 0 <= x < 8]
            if not any(pawns & chess.BB_FILES[x] for x in adj):
                isolated.append(chess.square_name(sq))
            if len(pawns & chess.BB_FILES[f]) > 1:
                doubled.add(chess.FILE_NAMES[f])
            ahead = chess.BB_EMPTY
            for x in [f] + adj:
                for rr in (range(r + 1, 8) if color == chess.WHITE else range(0, r)):
                    ahead |= chess.BB_SQUARES[chess.square(x, rr)]
            if not (board.pieces(chess.PAWN, not color) & ahead):
                passed.append(chess.square_name(sq))
        if passed:
            out.append(f"{who} passed pawn(s) on {', '.join(passed)}")
        if isolated:
            out.append(f"{who} isolated pawn(s) on {', '.join(isolated)}")
        if doubled:
            out.append(f"{who} doubled pawns on the {', '.join(sorted(doubled))}-file")
    # activity
    b = board.copy(stack=False)
    for color, who in ((me, "Your"), (not me, "Your opponent's")):
        b.turn = color
        out.append(f"{who} legal moves (activity): {b.legal_moves.count()}")
    hanging = []
    for sq, p in board.piece_map().items():
        if p.color == me and p.piece_type != chess.KING and board.is_attacked_by(not me, sq) and not board.is_attacked_by(me, sq):
            hanging.append(f"{chess.piece_name(p.piece_type)} on {chess.square_name(sq)}")
    if hanging:
        out.append("Your undefended pieces under attack: " + ", ".join(hanging))
    if board.is_check():
        out.append("The side to move is in check")
    return out


def _moment_facts(review: dict, m: dict) -> dict:
    me = chess.WHITE if review["color"] == "white" else chess.BLACK
    board = chess.Board(review["fens"][m["ply"]])
    return {
        "ply": m["ply"],
        "move_number": m["ply"] // 2 + 1,
        "who_moved": "you" if m["yours"] else "your opponent",
        "move_played": m["move"],
        "type": m["kind"], "tags": m["tags"],
        "your_winning_chances_before": f"{m['wp_before']:.0f}%",
        "your_winning_chances_after": f"{m['wp_after']:.0f}%",
        "engine_top_moves": [{"move": t["san"], "eval_white_view": t["eval"], "reasons": t["why"],
                              "line": " ".join(x["san"] for x in t["line"][:8])} for t in m["top"]],
        "line_after_move_played": " ".join(x["san"] for x in m["played_line"][:8]),
        "what_goes_wrong": m.get("threat"),
        "clock": m.get("clock"),
        "position_before_move": position_features(board, me),
        "position_type": (m.get("insight") or {}).get("types") or None,
        "usual_plan": (m.get("insight") or {}).get("plans") or None,
        "imbalances": (m.get("insight") or {}).get("imbalances") or None,
        "game_phase": (m.get("insight") or {}).get("phase"),
        "engine_plan": m.get("plan"),
        "engine_plan_wing": m.get("plan_wing"),
        "your_move_wing": m.get("played_wing"),
        **({"stretch": {"your_moves": m.get("your_moves"), "your_move_wings": m.get("your_wings"),
                        "from_move": m["ply"] // 2 + 1, "to_move": m.get("ply_end", m["ply"]) // 2 + 1}}
           if m.get("kind") == "drift" else {}),
    }


# ---- move check ----------------------------------------------------------------
_SAN = re.compile(r"(?<![\w.])(?:\d+\.(?:\.\.)?)?((?:[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h]x[a-h][1-8](?:=[QRBN])?|O-O(?:-O)?)[+#]?)")


def _norm(san: str) -> str:
    return re.sub(r"^\d+\.(?:\.\.)?", "", san).rstrip("+#!?")


def allowed_moves(review: dict, moments: List[dict]) -> set:
    ok = {_norm(s) for s in review["sans"]}
    for m in moments:
        ok.add(_norm(m["move"]))
        for t in m["top"]:
            ok.add(_norm(t["san"]))
            ok |= {_norm(x["san"]) for x in t["line"]}
        ok |= {_norm(x["san"]) for x in m["played_line"]}
        for x in m.get("asked_lines", []):
            ok.add(_norm(x))
    return ok


def unknown_moves(text: str, ok: set) -> List[str]:
    return [s for s in (_norm(x) for x in _SAN.findall(text or "")) if s not in ok]


# ---- title case (not used for coach prose: the coach writes normal sentences) ----
_SMALL_KEEP = re.compile(r"^(?:[a-h][1-8]|[a-h]x[a-h][1-8].*|[KQRBN][a-h1-8x].*|O-O.*|[a-h]-file|[+-]?\d.*)$")


def title_case(text: str) -> str:
    def fix(w: str) -> str:
        core = w.strip("(\"'.,;:!?")
        if not core or _SMALL_KEEP.match(core) or not core[0].isalpha() or core[0].isupper():
            return w
        i = w.index(core[0])
        return w[:i] + w[i].upper() + w[i + 1:]
    return " ".join(fix(w) for w in (text or "").split(" "))


# ---- public -------------------------------------------------------------------
def coach_game(review: dict) -> dict:
    """{"lesson", "moments": {ply: {coach, plan, think}}, "rejected": [ply...], "model"}."""
    moments = review["moments"]
    if not moments:
        return {"lesson": "", "moments": {}, "rejected": []}
    facts = {"you_played": review["color"], "opening": review.get("opening"),
             "result_for_you": {1: "win", 0: "loss", 0.5: "draw"}.get(review.get("score"), "unknown"),
             "moments": [_moment_facts(review, m) for m in moments]}
    data = call_gemini(GAME_TASK, facts)
    ok = allowed_moves(review, moments)
    out, rejected = {}, []
    for item in data.get("moments", []):
        try:
            ply = int(item.get("ply"))
        except (TypeError, ValueError):
            continue
        texts = [item.get("coach", "")]
        bad = [u for t in texts for u in unknown_moves(t, ok)]
        if bad:
            print(f"[coach-llm] ply {ply}: rejected, mentions moves not in the analysis: {bad}")
            rejected.append(ply)
            continue
        out[str(ply)] = {"coach": texts[0]}
    lesson = data.get("lesson", "")
    if unknown_moves(lesson, ok):
        lesson = ""
    return {"lesson": lesson, "moments": out, "rejected": rejected,
            "model": data.get("_model", "")}


def ask(review: dict, ply: int, question: str, engine_facts: dict) -> str:
    facts = {"you_played": review["color"], "question": question[:500],
             **{k: v for k, v in engine_facts.items() if not k.startswith("_") and k != "summary"}}
    data = call_gemini(ASK_TASK, facts, prefer_lite=True)
    answer = data.get("answer", "")
    ok = allowed_moves(review, review["moments"]) | {_norm(x) for x in engine_facts.get("_moves", [])}
    if unknown_moves(answer, ok):
        return ("The Coach's Answer Mentioned Moves Outside the Engine Analysis, So It Was Hidden. "
                "Engine Facts: " + "; ".join(engine_facts.get("summary", [])))
    return answer
