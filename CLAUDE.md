# CLAUDE.md — Chess Training Bot

Guide for AI assistants and developers working on this project. It describes the software as it is now: what it does, where things live, and the rules to keep when changing it.

## What it is

A personal opening-repertoire trainer. It runs locally on Windows: a Flask web app plus a Lichess **BOT account** driven by **Stockfish**.

- The user picks openings in a web UI.
- The bot challenges their (human) Lichess account and plays those openings from a local opening book.
- Once out of book, the bot plays Stockfish at a self-calibrating strength.
- A rule-based chat coach comments on mistakes in the Lichess game chat.
- Results feed a report card, weak-spot tracking, and an in-browser Line Trainer.

The tool is single-user. The bot only accepts challenges from `LICHESS_USERNAME`.

## Running it

| Task | Command |
|---|---|
| Start the app (Windows) | `LAUNCH.bat` → runs `.venv\Scripts\python.exe -m chess_trainer.ui`, serves `http://localhost:8000` |
| Start the app (other) | `python -m chess_trainer.ui` or `python app.py` |
| Deepen the book manually | `DEEPEN.bat "Scotch Game: Scotch Gambit"` (deepening is normally automatic) |
| Tests | `python -m pytest -q tests` |
| Rebuild the front end | `npm install` then `npm run build` → writes `chess_trainer/static/ui/dist/bundle.js` |

**Requirements**
- Python venv with `requirements.txt`.
- A Stockfish binary (Windows build shipped in `stockfish/`; set `STOCKFISH_PATH`).
- A Lichess token for an account already upgraded to BOT, with scopes `bot:play`, `challenge:write` and `board:play`.

**`bundle.js` is committed and must stay up to date.** The end user does not have npm. After any `.jsx` change, rebuild and ship the new bundle.

## Layout

```
app.py                      Thin entry: imports chess_trainer.ui.app
LAUNCH.bat / DEEPEN.bat     Windows launchers
.env_example                All user settings (copy to .env)
stockfish/                  Bundled Stockfish (Windows exe + source/wiki)
chess_trainer/
  ui.py                     Flask app + all routes; owns PROFILE (BotProfile) and the single event listener
  trainer.py                Lichess event loop, challenge handling, play_game() main loop, create_challenge()
  bot_profile.py            BotProfile dataclass: chosen openings, colour, modes; book-move selection hooks
  game_line.py              Picks the opening line for each game and announces it in chat
  strength.py               Self-calibrating bot rating (bot_strength.json) → Stockfish settings
  coach.py                  Chat coach: move judgement, opening checks, --best / --help commands
  analysis_stats.py         Lichess-style accuracy, win%, judgments, phases, Elo expected/performance
  training_log.py           training_log.json: bot game records, weak spots, report builder
  line_drill.py             Line Trainer backend: expected/accepted moves, opponent replies, arrows, prep priorities
  club_db.py                Lichess player-database explorer (club-level moves), cached
  opening_index.py          Opening index: Top 100 specific lines for Browse, and search by words or moves
  repertoire_store.py       repertoire.json: saved picks, recently drilled lines, Setup choices
  lichess_import.py         Imports the user's own Lichess games (vs humans) and analyses them
  book_deepening.py         Background queue that deepens chosen openings via the explorer API
  templates/                Jinja pages: index (setup), drill (Line Trainer), report, games, shared _style/_report_macros
  static/ui/src/            React sources: SetupBody.jsx (setup page), DrillBody.jsx (Line Trainer), index.jsx (mounts)
  static/ui/dist/bundle.js  Built React bundle (committed)
  static/pieces/            Cburnett SVG pieces (licence in README.txt there)
opening_book/
  lichess_openings_explorer.py  Loads/holds the live local book (_LOCAL_BOOK); book move choice; BOOK_MAX_PLY
  query_db.py               Trie helpers: load_trie, normalize_castling, route_probability, choose_book_move
  deepen.py                 Targeted deepening along an opening's path; merges into opening_book.json
  crawler.py                Original book crawler (masters explorer)
tests/                      pytest tests for profile, openings, trie queries
```

## Pages and routes (`chess_trainer/ui.py`)

| Route | Purpose |
|---|---|
| `GET/POST /` | **Setup page.** Pick openings (see Opening picker below), set your colour and the training modes. **Start Challenge** sends the challenge and starts auto-deepening. |
| `POST /profile` | Save setup without challenging |
| `POST /deepen` | Queue deepening (internal; there is no manual button in the UI) |
| `GET /api/openings?path[]=…` | Children of a position, for the Full Move Tree |
| `GET /api/openings/top` | Top 100 specific lines for the Browse list (all / White's choice / Black's choice) |
| `GET /api/openings/search?q=` | Search by words in any order, or by moves |
| `GET /drill` | **Line Trainer** page |
| `POST /api/drill/start`, `/api/drill/move`, `/api/drill/hint`; `GET /api/drill/prep` | Line Trainer session API and Prep Priorities |
| `GET /report` | **Opening report card.** Covers your Lichess games vs humans (White/Black filter via `mg_side`) and your games vs the bot, plus weak spots and recent bot games. |
| `GET /report/games` | Imported Lichess games table (filters, 100 per page) |
| `POST /report/delete-bot-game` | Delete a bot game record (imported games cannot be deleted) |
| `POST /import` | Start importing the user's Lichess games in the background |

## Core behaviour

### Opening picker (Setup page: `SetupBody.jsx`, `opening_index.py`)
- **My Repertoire** is pinned at the top. It lists the saved picks and the lines recently trained in the Line Trainer, one click to tick or untick.
- **Search box:**
  - Words in any order, ignoring accents and punctuation ("najdorf english", "goring", "queens gambit").
  - Moves, with or without move numbers ("e4 c5 Nf3 d6", "1.e4 e5 2.Nf3"). Move search returns the named openings at or beyond that position, plus the position itself as a custom line if it has no name.
  - Each result shows its moves and a popularity bar.
  - **Openings containing your weak spots come first**, ranked by the number of unmastered weak spots, with a red "N Weak" badge. A spot counts for an opening when the spot's position lies down that opening's line. After those, results are ranked by exact name match, then popularity.
- **Top 100 Lines** (the default Browse list): a flat, numbered list with no expanding. It shows the 100 most popular **specific lines**: named variations or sub-variations at least `MIN_LINE_PLIES` (6) half-moves deep, e.g. "Scotch Game: Göring Gambit" or "Ruy Lopez: Berlin Defense". Bare families and broad early lines (e.g. "Indian Defense: Normal Variation", 1.d4 Nf6 2.c4) are left out; search finds everything else.
  - Filter by **White's Choice** or **Black's Choice**: the side that plays the line's last defining move. Each filter has its own top 100.
  - Popularity is `route_probability` of the line's main move order (the share of master games reaching it that way). Bars are scaled to the top line.
  - Names are split as `Family: Variation, Sub-variation`. A line with a variation part counts as specific.
- **Full Move Tree:** move-by-move tree, kept as an alternative.
- The index is built from the live book (about 0.7s) and cached per book object.
- **Ticked lines are submitted** both as `white`/`black` names (or `*_path` for unnamed lines) and as exact `line` JSON (`{name, path}`). The JSON is saved to `repertoire.json` together with the colour and modes. These are restored into `PROFILE` at launch, so picks, colour and modes survive a restart (rematch colour enforcement relies on the colour).

### Bot games (`trainer.py`)
- **Single event listener.** `ui.ensure_listener()` starts exactly one thread at import. Never start another per request, because duplicate streams multiply Lichess API traffic.
- **Challenges**
  - Only `LICHESS_USERNAME` is accepted.
  - The bot ignores challenges it sent itself.
  - If Setup fixes a colour and an incoming challenge (e.g. a Lichess rematch, which swaps colours) has the wrong colour, the bot declines it and sends a fresh challenge with the correct colours.
  - The time control is `CLOCK_MINUTES` + `CLOCK_INCREMENT` (default 45+30), unrated.
- **Opening choice per game** (`game_line.py`)
  - Ticked lines are used first, preferring ones that fit the moves already played. With nothing ticked, the bot makes a random pick weighted by `route_probability`.
  - When the bot is Black, the pick waits for the user's first move.
  - The chat announces the opening name, its first 4 half-moves, and how deep the book goes.
- **Book play**
  - The bot follows the local book up to `BOOK_MAX_PLY` (24 half-moves).
  - `BOOK_VARIETY` tempers master frequencies, and moves under `BOOK_MIN_SHARE` (3%) are ignored.
  - With **Main Line Only** ticked, the bot plays the top move.
- **Training modes** (Setup checkboxes)
  - **Sideline:** at most once per game, with chance `SIDELINE_CHANCE`. The bot plays an offbeat move that stays inside the ticked opening. It comes either from the club database (5% or more at club level but under 10% among masters, within 1.5 pawns of best) or from a rare master move (1–10% of games, not the top two, within 0.4 pawns).
  - **Drill:** the game stops at move `DRILL_MOVES` (12). The bot posts a summary and resigns. Drill games are unrated.
  - **Weak-spot steering:** with chance `WEAK_SPOT_STEER` (0.75), the bot steers toward positions where the user previously went wrong. This applies to bot games only; the Line Trainer uses `DRILL_WEAK_SPOT_STEER`.
- **Leaving book.** A short chat line says when the book ended or the game left the chosen line, and that Stockfish is now playing.
- **Strength** (`strength.py`)
  - The bot's rating lives in `bot_strength.json` and moves Elo-style after each rated game, with K = max(40, 400·0.8^games). The range is 400–3190.
  - At 1320 and above it uses `UCI_LimitStrength`/`UCI_Elo`. Below 1320 it uses Skill Level 0 plus a growing chance of random moves.
- **End of game.** The rating is updated first, then the game is recorded in `training_log.json` with result, accuracy, mistakes+blunders, book exit, eval at move 12 and bot rating before/after.

### Chat coach (`coach.py`)
- **All analysis is local.** The coach uses its own Stockfish instance (0.3s per move check, 1.0s for `--best`). Lichess is only called to post chat messages. Messages are packed into posts of 138 characters or fewer, sent 0.6s apart.
- **Move judgement** uses the drop in winning chances (Lichess thresholds):
  - 0.1 → inaccuracy
  - 0.2 → mistake
  - 0.3 → blunder

  `COACH_LEVEL` sets the minimum level that gets reported. Each message shows the eval change, the problem with the move, the better move with reasons, and the engine line.
- **Opening checks** flag "Off Your Line" (left the ticked line) and "Out of Book" (left the master database), showing what masters play.
- **Chat commands** start with `--`, because Lichess swallows `/`:
  - `--best`: top 3 moves with reasons
  - `--help`
- **Reasons are rule-based**, not from a language model: material won, captures, checks, saving attacked pieces, threats, development, centre control and book share.
- `COACH=off` disables chat posting. Stats are still recorded.

### Line Trainer (`line_drill.py`, `DrillBody.jsx`)
- **Setup:** pick an opening (weak openings are pinned first), a side, and a depth (move 6/8/10/12).
- **Opponent:** plays either **Master Moves** (common replies with a share of 5% or more) or **Club Moves** (Lichess database, players rated 1800–2499 by default via `LICHESS_DB_RATINGS`). Opponents steer toward the user's weak spots with chance `DRILL_WEAK_SPOT_STEER` (0.30) per move. This is lower than in bot games, so reps still vary.
- Starting a drill records the line in `repertoire.json` as recently trained.
- **Judging your moves**
  - In book, any of the top 3 moves with a share of 5% or more counts ("Accept Top 3").
  - Out of book, Stockfish judges at depth 14, and a move within 30cp of best counts.
  - A miss is recorded as a weak spot, but retries after a miss don't add more.
- **Sideline Mode:** same rules as the bot-game sideline. Once per rep, and only after the opening's own moves have been played, the opponent may play an unusual move, with chance `DRILL_SIDELINE_CHANCE` (0.25) per opponent move. The user must find the best reply, which is judged by the book or by Stockfish.
- **Memorization Mode:** shows arrows for the top 3 moves, with arrow width scaled by popularity. These sessions are unscored.
- **Tools:** Hint, Show Move, move sounds (WebAudio), board coordinates, legal-move dots, and a final eval at the end.
- **Prep Priorities:** ranks the user's lines by points lost in imported games. Matching is by position, so transpositions count. Each row has **Drill This** (starts at the end of that line). **Add Move Data** imports moves for older games.

### Weak spots (`training_log.py`)
- A weak spot is a position plus side, with the moves expected there.
- It is created by misses in bot games, in the Line Trainer, and (if `IMPORT_WEAK_SPOTS=on`) in imported games.
- A spot is **mastered** after `WEAK_SPOT_MASTERED` (3) correct visits in a row. Mastered spots are no longer counted.

### Report card (`templates/report.html`)
- **Your Lichess games (vs humans)**, per opening:

  | Column | Meaning |
  |---|---|
  | Games, W/D/L | Counts |
  | Performance | Elo performance rating, shown as your number only |
  | Score vs Expected | Percentage points above or below what the Elo formula predicts from the rating gaps |
  | Book Exit | Move, who left the book, and the eval right after |
  | Mistakes + Blunders / Game | Average per game |
  | Accuracy % | Lichess method, whole game |

  An overall performance rating is shown above the table. Rows with few games are faded, and the small-sample caveat applies.
- **Games vs the bot**, per opening: the same columns, but with a plain **Score** instead of Score vs Expected. The bot plays at the user's level, so 50% is par. Performance here is on the bot's own rating scale, not Lichess Elo.
- **Recent bot games:** date, opening, colour, result, bot rating before → after, book exit, mistakes+blunders, accuracy, notes (Drill / Sideline), View, Delete.
- **Accuracy and mistakes** show overall totals only, with no split by game phase.

### Opening book
- **`opening_book.json`** is a trie of nodes:
  - `stats: [white, draws, black]`
  - `opening_name`
  - `eco`
  - `children` keyed by UCI move
- **The live book** is `lichess_openings_explorer._LOCAL_BOOK`. Always read it through that module (or `ui.load_trie()` / `coach.trie`) so that a book deepened mid-session is picked up without a restart.
- **Castling.** The Lichess explorer encodes castling as king-takes-rook (`e1h1`). The book normalises this to standard UCI (`e1g1`) on load and when merging. Keep this normalisation in any new book code, or the book will appear to "end" after castling.
- **`route_probability`** is the product of move shares along a path. It separates main move orders from transpositions and drives opening popularity and random picks.
- **Auto-deepening** (`AUTO_DEEPEN=on`):
  - Chosen openings are extended in the background via the explorer API, up to `AUTO_DEEPEN_MAX_REQUESTS` (300) per opening.
  - Each opening is deepened once and recorded in `opening_book_deepened.json`.
  - After a failure there is a 30-minute cooldown.
- **Club database** (`club_db.py`): the Lichess player explorer for speeds `LICHESS_DB_SPEEDS` and ratings `LICHESS_DB_RATINGS`. Each band is a lower bound: 1800 = 1800–1999, 2000 = 2000–2199, 2200 = 2200–2499, 2500 = 2500+. The default `1800,2000,2200` covers 1800–2499. Results are cached in `lichess_db_cache.json`. After a failure there is a 10-minute cooldown, and on 401/403 it stops for the session.

### Importing the user's games (`lichess_import.py`)
- Downloads the user's games via `/api/games/user/{user}` (perf types `IMPORT_PERF`; `IMPORT_MAX=0` means all).
- Lichess evals and accuracy are used where available. Otherwise games are analysed locally with `IMPORT_WORKERS` parallel Stockfish engines at `IMPORT_ANALYSIS_TIME` per position.
- Results are stored in `my_games.json`, including the first 30 moves for Prep Priorities.

## User data files (never overwrite, delete or ship)

All of these live in the project root, are created at runtime, and are personal:

| File | Contents |
|---|---|
| `.env` | Token and settings |
| `opening_book.json` | The (possibly deepened) opening book |
| `opening_book_deepened.json` | Which openings have already been deepened |
| `bot_strength.json` | Bot rating and rating history |
| `training_log.json` | Bot game records and weak spots |
| `my_games.json` | Imported Lichess games and analysis |
| `lichess_db_cache.json` | Club-database explorer cache |
| `repertoire.json` | Saved picks, recently drilled lines, colour and modes |

When distributing an update, ship everything **except**:
- `.venv`, `node_modules`, `.git`, `__pycache__`
- `.env`
- the JSON files above

The user replaces the project folder with the new files, so anything shipped overwrites theirs.

## Settings (`.env`)

See `.env_example` for the full annotated list. The key ones:

| Variable | Default |
|---|---|
| `LICHESS_BOT_TOKEN` | Required |
| `LICHESS_BOT_NAME` | Required |
| `STOCKFISH_PATH` | Required |
| `LICHESS_USERNAME` | Required |
| `CLOCK_MINUTES` / `CLOCK_INCREMENT` | 45 / 30 |
| `COACH` | on |
| `COACH_LEVEL` | mistake |
| `COACH_EMOJI` | on (off if symbols show as boxes) |
| `BOOK_MAX_PLY` | 24 |
| `BOOK_VARIETY` | 0.5 |
| `BOOK_MIN_SHARE` | 0.03 |
| `DRILL_MOVES` | 12 |
| `SIDELINE_CHANCE` | 0.12 |
| `DRILL_SIDELINE_CHANCE` | 0.25 (Line Trainer) |
| `WEAK_SPOT_STEER` | 0.75 (bot games) |
| `DRILL_WEAK_SPOT_STEER` | 0.30 (Line Trainer) |
| `WEAK_SPOT_MASTERED` | 3 |
| `AUTO_DEEPEN` | on |
| `AUTO_DEEPEN_MAX_REQUESTS` | 300 |
| `IMPORT_PERF` | blitz,rapid,classical |
| `IMPORT_MAX` | 0 |
| `IMPORT_WORKERS` | 3 |
| `IMPORT_ANALYSIS_TIME` | 0.05 (Stockfish seconds per position, only for imported games Lichess hasn't analysed) |
| `IMPORT_WEAK_SPOTS` | on |
| `LICHESS_DB_RATINGS` | 1800,2000,2200 |
| `LICHESS_DB_SPEEDS` | blitz,rapid |

Defaults that are built into the code but not listed in `.env_example`:
- `COACH_TIME` (0.3)
- `COACH_BEST_TIME` (1.0)
- `EXPLORER_TOKEN` (falls back to the bot token)
- file-path overrides such as `TRAINING_LOG_FILE`, `MY_GAMES_FILE`, `BOT_STRENGTH_FILE`, `LICHESS_DB_CACHE`, `REPERTOIRE_FILE`

## Conventions to keep

- **UI text** is Title Case, both in pages and in chat messages. Chess notation stays as is (e.g. `Nf3`, `4.c3`, `e1g1`).
- **Lichess request volume matters.** Keep:
  - one event stream;
  - chat batching;
  - caching and cooldowns for explorer calls.

  Every explorer request needs the token. Prefer local data (the book, the cache, local Stockfish) over new API calls.
- **The UI is deliberately minimal.** Don't re-add:
  - a strength slider (strength is automatic);
  - a challenger free-for-all option;
  - a manual deepen button;
  - a bot resign mechanism (only Drill mode resigns).
- **Repeatable analysis.** Use fixed-depth or fixed-time `engine.analyse` calls. Pass `game=object()` where repeatable fixed-depth results are needed.
- **No phase split** in accuracy or mistake stats on the report.
- **Front-end changes** go in `static/ui/src/*.jsx`. Rebuild `bundle.js` afterwards. Templates share CSS via `_style.html` and table macros via `_report_macros.html`.
- **Keep this file current.** Update CLAUDE.md in the same change whenever a feature, route, setting or data file changes.
- **Tests:** run `pytest` after backend changes. To test the event loop and Line Trainer without network access, patch `trainer.client`, `robust_stream_incoming_events` and `create_challenge` with fakes.
