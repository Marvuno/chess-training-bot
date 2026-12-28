# CLAUDE.md — Castle (Chess Training Bot)

Guide for AI assistants and developers working on this project. It describes the software as it is now: what it does, where things live, and the rules to keep when changing it.

## What it is

A personal opening-repertoire trainer. It runs locally on Windows: a Flask web app plus a Lichess **BOT account** driven by **Stockfish**.

- The user picks openings in a web UI.
- The bot challenges their (human) Lichess account and plays those openings from a local opening book.
- Once out of book, the bot plays Stockfish at a self-calibrating strength.
- A rule-based chat coach comments on mistakes in the Lichess game chat.
- Results feed a report card, weak-spot tracking, and in-browser Opening Practice.
- Your Lichess and Chess.com games are imported and analysed; Competitor Analysis scouts other players' public games and lets Castle rehearse their openings.

The tool is single-user. The bot only accepts challenges from `LICHESS_USERNAME`.

**Name:** the bot is called **Castle** everywhere the user sees it (pages, chat messages, game records). The name is `config.BOT_NAME` (env `BOT_DISPLAY_NAME`, default "Castle"); never hard-code "Bot"/"Training Bot" in user-facing text. Templates get `bot_name` from the context processor; React reads `window.BOT_NAME` (set in `_nav.html`) as `BOT`. The name is not stored in data files: bot games show it at render time, and `game_review.get_saved` overwrites `opponent` on old bot reviews. `LICHESS_BOT_NAME` is separate: it is the Lichess account name.

## Running it

| Task | Command |
|---|---|
| Start the app (Windows) | `LAUNCH.bat` → runs `.venv\Scripts\python.exe -m chess_trainer`, serves `http://localhost:8000` |
| Start the app (other) | `python -m chess_trainer` |
| Deepen the book manually | `tools\DEEPEN.bat "Scotch Game: Scotch Gambit"` (deepening is normally automatic) |
| Install Maia-3 (optional) | `tools\SETUP_MAIA.bat` → `engines/maia3-src`, `engines/maia3-env` |
| Tidy an old `.env` | `.venv\Scripts\python.exe tools\tidy_env.py` (keeps values, drops defaults/obsolete keys, saves `.env.bak`) |
| Tests | `python -m pytest -q tests` |
| Rebuild the front end | `cd frontend`, `npm install`, `npm run build` → writes `chess_trainer/web/static/ui/dist/bundle.js` |

**Requirements**
- Python venv with `requirements.txt` (direct dependencies only).
- Stockfish: found automatically (`config.stockfish_path()`): `STOCKFISH_PATH` if set, else the Windows exe in `engines/stockfish/` (or `stockfish/` in the root, for older installs), else a system install. A `STOCKFISH_PATH` written for the old location is also found under `engines/`.
- A Lichess token for an account already upgraded to BOT, with scopes `bot:play`, `challenge:write` and `board:play`. The bot's account name is read from the token at start (`LICHESS_BOT_NAME` optional).

**`bundle.js` is committed and must stay up to date** (`.gitignore` un-ignores `chess_trainer/web/static/ui/dist/`). The end user does not have npm. After any `.jsx` change, rebuild and ship the new bundle.

## Layout

Top level is kept short: only what people open directly, plus folders.
```
LAUNCH.bat                  Starts the app (the one thing most users run)
README.md / CLAUDE.md / LICENSE
.env_example                Short settings template (required + common); advanced settings are in README
requirements.txt            Direct Python dependencies
data/                       ALL personal data (created by the app, git-ignored except data/opening_book.json)
engines/
  stockfish/                Bundled Stockfish (Windows exe + source/wiki)
  maia3-env/, maia3-src/    Optional Maia-3, created by tools/SETUP_MAIA.bat (git-ignored)
tools/                      Things run by hand, rarely
  DEEPEN.bat                Deepen the opening book along chosen openings (runs chess_trainer.openings.deepen)
  SETUP_MAIA.bat            Optional Maia-3 install into engines/
  tidy_env.py               One-off tidy of an existing .env
  check_gemini.py           Diagnoses the Gemini key/models (lists Flash models, one test call each)
frontend/                   Front-end source and build (only needed to change the UI; output is committed)
  src/                      React: SetupBody.jsx, DrillBody.jsx, ReviewBody.jsx, PuzzleBody.jsx, index.jsx (mounts)
  package.json, package-lock.json, webpack.config.js, build.js   (npm run build / watch)
tests/                      pytest tests
chess_trainer/
  __main__.py               Entry point: python -m chess_trainer → web.ui.run_server()
  __init__.py               Imports config first, so .env is loaded before any module reads settings
  config.py                 PROJECT_ROOT, DATA_DIR, data_path() (with migration from the old root location),
                            stockfish_path(), env_on()
  bot/                      Playing on Lichess
    trainer.py              Event loop, challenge handling, play_game() main loop, create_challenge(), OUR_NAME
    bot_profile.py          BotProfile dataclass: chosen openings, colour, modes; book-move selection hooks
    game_line.py            Picks the opening line for each game and announces it in chat
    strength.py             Self-calibrating bot rating (data/bot_strength.json) → Stockfish settings
    coach.py                In-game chat coach: move judgement, opening checks, --best / --help
    tournament.py           Championships: first-to-3 matches, pending game, results, trophies (data/tournaments.json)
    tournament_styles.py    The four tournament styles: profile set-up + Aggressive trap moves
  training/                 Learning your repertoire
    puzzles.py              Puzzles from your own mistakes: build + deep-check, backfill job, Leitner practice (data/puzzles.json)
    line_drill.py           Opening Practice backend: expected/accepted moves, opponent replies, arrows, prep priorities
    training_log.py         data/training_log.json: bot game records, weak spots, report builder
    repertoire_store.py     data/repertoire.json: saved picks, recently drilled lines, Setup choices
    opening_index.py        Top 100 specific lines for Browse, and search by words or moves
  review/                   Analysing your games
    analysis_stats.py       Lichess-style accuracy, win%, judgments, phases, Elo expected/performance
    lichess_import.py       Imports your own Lichess games (vs humans) into data/my_games.json; shared analysis, report, import job
    chesscom_import.py      Imports your Chess.com games into the same store (converted to Lichess-export shape)
    scout.py                Competitor Analysis: profiles of linked accounts, quick/deep scouting, report, rehearsal moves
    dashboard.py            Report Card data (all sources, filters, leaks, losses, variations, weak spots) + practice_plan()
    game_review.py          Game Review: key moments via Stockfish (data/game_reviews.json)
    llm_coach.py            Gemini coach: rewrites Game Review facts into coaching text, answers "Ask the Coach"
  openings/                 The opening book and online opening data
    lichess_openings_explorer.py  Loads/holds the live local book (_LOCAL_BOOK); book move choice; BOOK_MAX_PLY
    query_db.py             Trie helpers: load_trie, normalize_castling, route_probability, choose_book_move
    deepen.py               Targeted deepening along an opening's path; merges into data/opening_book.json
    crawler.py              Original book crawler (masters explorer); OPENING_BOOK_FILE
    book_deepening.py       Background queue that deepens chosen openings via the explorer API
    club_db.py              Lichess player-database explorer (club-level moves), cached in data/
  web/                      The browser app
    ui.py                   Flask app + all routes; owns PROFILE (BotProfile) and the single event listener
    templates/              Jinja pages: index (setup), drill, report, games, review, review_list, tournament;
                            shared _style (design system + fonts), _nav (top navigation), _report_macros
    static/ui/dist/         Built bundle.js (committed; source in frontend/src)
    static/pieces/          Fresca SVG pieces by sadsnake1, CC BY-NC-SA 4.0 (licence in README.txt there); board colours = Lichess "wood" (--square-light/--square-dark in _style.html)
    static/favicon.ico      Browser-tab icon
```

Import convention: `from chess_trainer.<group> import <module>` (e.g. `from chess_trainer.bot import coach`, `from chess_trainer.openings import query_db`). There is no top-level `opening_book` package any more. New data files must go through `config.data_path("name.json", "OPTIONAL_ENV_OVERRIDE")`.

## Pages and routes (`chess_trainer/web/ui.py`)

| Route | Purpose |
|---|---|
| `GET/POST /` | **Setup page.** Pick openings (see Opening picker below), set your colour and the training modes. **Start Challenge** sends the challenge and starts auto-deepening. |
| `POST /profile` | Save setup without challenging |
| `POST /deepen` | Queue deepening (internal; there is no manual button in the UI) |
| `GET /api/openings?path[]=…` | Children of a position, for the Full Move Tree |
| `GET /api/openings/top` | Top 100 specific lines for the Browse list (all / White's choice / Black's choice) |
| `GET /api/openings/search?q=` | Search by words in any order, or by moves |
| `GET /drill` | **Opening Practice** page (Today's plan from `dashboard.practice_plan`, `PRACTICE_MINUTES`). `?line=<opening>&side=white\|black` preselects (exact name, else the first `<line>:` variation, else added to the list) |
| `POST /api/drill/start`, `/api/drill/move`, `/api/drill/hint`; `GET /api/drill/prep` | Opening Practice session API (`weak: true` → source `master+weak`/`club+weak`) and Prep Priorities |
| `GET /report` | **Opening report card.** Filters `?src=` all\|real\|lichess\|chesscom\|castle, `?color=`, `?period=` (days), `?speed=`, `?recent=all`. |
| `GET /report/games` | Imported games table, both sites (filters `opening`, `side`, `result`, `site`; 100 per page) |
| `POST /report/delete-bot-game` | Delete a bot game record (imported games cannot be deleted) |
| `GET /puzzles` | Puzzles page (`PuzzleBody.jsx`): stats, filters, backfill job, board |
| `GET /api/puzzles/next` | Next puzzle without its answer (`?phase=&source=lichess\|castle&tt=0\|1&opening=<family>&skip=id`) + summary |
| `POST /api/puzzles/answer` | `{id, move, first}` or `{id, give_up}` → correct / not; when done, the answer, line, game move and `fen_after` |
| `POST /api/puzzles/retire` / `/api/puzzles/backfill` / `GET /api/puzzles/status` | Hide a bad puzzle / start the backfill (`{months}`) / job progress |
| `GET /review` | Game Review list: bot games and imported Lichess / Chess.com games, with search and source filter (`bot`, `lichess`, `chesscom`) |
| `GET /review/<id>` | Game Review page for one game (React `ReviewBody.jsx`) |
| `GET/POST /api/review/<id>` | GET: status or saved review. POST (`{force}`): start the analysis in a background thread |
| `POST /api/review/<id>/coach` | Re-run only the LLM coach for a saved review |
| `POST /api/review/<id>/ask` | `{ply, question}`: Stockfish checks the moves named in the question, then the LLM answers (engine facts only without a key) |
| `GET /championship` (also `/grand-duel`, `/tournament`) | Championship page: start (style choice), scoreboard, games, Trophy Cabinet, History |
| `POST /championship/start` / `/championship/next` / `/championship/abandon` | Start (`style`, `fixed_line` JSON), send the next game's challenge, abandon |
| `GET/POST /competitors` | Competitor Analysis list + New Player form (`name`, repeated `site`/`username`, `speeds`); a missing account re-renders with the error |
| `GET /api/competitors/check?site=&username=` | Live account check (`exists` true / false / null = couldn't check, `status`, `note`) |
| `GET /competitors/<pid>` | Player page (`competitor.html`); `?note=`, `?error=` |
| `GET /competitors/<pid>/games?color=&moves=uci,uci&family=` | Their games behind a plan (move prefix from the start) or opening (`scout.games_for`), with links to each game on its site (`competitor_games.html`) |
| `POST /competitors/<pid>/scout` (`mode` quick\|deep), `/account` (add; `remove=1` unlinks), `/settings` (`name`, `speeds`, `delete=1`), `/rehearse` (`color`) | Player actions |
| `POST /import?site=lichess\|chesscom` | Start importing the user's games from that site in the background (one import at a time) |

## Core behaviour

### Opening picker (Setup page: `SetupBody.jsx`, `opening_index.py`)
- **My Repertoire** is pinned at the top. It lists the saved picks and the lines recently trained in Opening Practice, one click to tick or untick. The **×** button calls `POST /api/repertoire/remove` (`repertoire_store.remove`), which drops the line from both lists. Unnamed positions are labelled with `opening_index.name_for_path()` (the deepest named opening on the path, plus "(Move N)"), both when recorded and when displayed.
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
  - **Weak-spot steering:** with chance `WEAK_SPOT_STEER` (0.75), the bot steers toward positions where the user previously went wrong. This applies to bot games only; Opening Practice uses `DRILL_WEAK_SPOT_STEER`.
- **Draws:**
  - **Principle:** a draw only when there is nothing left to play for. A level (0.0) middlegame is never drawn.
  - **Level streak:** before each bot move in an endgame, `track_level()` gets a full-strength eval (0.3s, coach engine) and counts how many bot moves in a row the endgame has stayed within ±`DRAW_OFFER_CP` (25cp). Outside endgames the streak resets.
  - **Your offer** (Lichess sets `wdraw`/`bdraw` on the game state) is answered once per ply, before the bot's next move. It is **accepted** when:
    - the position is dead (insufficient material, or a claimable repetition / 50-move draw); or
    - it's an endgame with |eval| ≤ `DRAW_ACCEPT_CP` (50) that has stayed level for `DRAW_ACCEPT_LEVEL_MOVES` (5) bot moves; or
    - the bot is clearly lost (≤ `DRAW_ACCEPT_LOSING_CP`, −300).

    Otherwise it is **declined** with a chat line saying why: "Still Plenty to Play For", "I Still Have Chances", or "Level, but… Offer Again in a Few Moves". Uses `POST /api/bot/game/{id}/draw/yes|no` via `lichess_post()`.
  - **The bot offers** with its move (`offeringDraw=true` on the move endpoint) when all of these hold:
    - the level streak has reached `DRAW_OFFER_MOVES` (10);
    - the position is quiet: no capture or pawn move for `DRAW_QUIET_MOVES` (10) moves (`halfmove_clock`);
    - it's move `DRAW_OFFER_MIN_MOVE` (30) or later;
    - it hasn't offered in the last `DRAW_OFFER_GAP` (20) moves.

    No draws in Drill mode.
- **Sending moves safely** (`make_move_on_board`):
  - **Never twice from one position:** Lichess also sends game states for draw offers/declines and clock updates, which can arrive before the bot's own move is echoed back. `draw_state["moved_at"]` records the ply the bot last moved from, and the bot never moves again from that ply.
  - **Verify instead of blind retries:** a move is POSTed directly (with `offeringDraw=true` when offering). If Lichess rejects the request, the bot reads the game back (`lichess_moves()`, `game/export`). If the move went through anyway (e.g. the move was played but the draw-offer part refused), it counts as sent. If Lichess is at a different move, the bot waits for the next update. Otherwise it resends once more as a plain move, up to 3 attempts.
  - **Recovery:** if sending still fails, `retry_after_failed_send()` retries from Lichess's own copy every 5 seconds for up to 2 minutes, because Lichess sends no further update while it waits for the bot.
  - **Why:** the old tenacity retry resent the same move and ended in a RetryError that left the game hanging until a reconnect.
  - **Thread safety:** `bot_move` runs under a lock, since the retry thread and the event loop can both call it.
- **Resigning** (`maybe_resign()`, before each bot move from move 15, not in Drill mode): the bot resigns when its full-strength eval is ≤ `RESIGN_CP` (−1000, i.e. −10) for `RESIGN_MOVES` (3) of its moves in a row **and** `easy_win_for()` says the user can win without special technique (they have a queen, rook or pawns). Hard technical mates (bishop + knight, two bishops, no pawns) are played out. It posts "I Resign - Well Played!" first. `RESIGN=off` disables it. Evals are cached per position (`bot_eval`), so draw tracking and resigning share one analysis per move.
- **Leaving book.** A short chat line says when the book ended or the game left the chosen line, and that Stockfish is now playing.
- **Strength** (`strength.py`)
  - The bot's rating lives in `bot_strength.json` and moves Elo-style after each rated game, with K = max(40, 400·0.8^games). The range is 400–3190.
  - At 1320 and above it uses `UCI_LimitStrength`/`UCI_Elo`. Below 1320 it uses Skill Level 0 plus a growing chance of random moves.
- **End of game.** The rating is updated first, then the game is recorded in `training_log.json` with result, accuracy, mistakes+blunders, book exit, eval at move 12 and bot rating before/after.

### Engines: Stockfish (default) or Maia-3 (optional) (`bot/maia.py`)
- After the opening, Castle's moves come from Stockfish (weakened, `strength.settings_for`) or Maia-3. Chosen per game on the Play page (`PROFILE.opponent`, saved as `settings.opponent` in repertoire.json) or per Championship (`t["opponent"]`, fixed for all its games, returned by `game_info`). Default "stockfish". Opening Practice, Game Review, Puzzles, coach, draws and resigning always use Stockfish.
- **Maia-3 is an optional, separate install** (AGPL-3.0, github.com/CSSLab/maia3): `tools/SETUP_MAIA.bat` clones it to `engines/maia3-src/`, creates `engines/maia3-env/` (its own Python + PyTorch), installs it and caches the model. Both folders are git-ignored; never copy Maia code or weights into this repo. `config.maia_uci_path()` finds `engines/maia3-env/Scripts/maia3-uci.exe`, then the old root `maia3-env/` (or `MAIA_UCI_PATH`); if missing, Maia options are greyed out and everything else works.
- Run as a UCI engine: `[maia3-uci, --model MAIA_MODEL, --device cpu, --no-use-amp]`; options `SelfElo`/`OppoElo` = the Maia rating (Lichess scale); moves with `Limit(nodes=1)` (instant; no simulated human thinking time, by the user's choice). Options reported by the installed version: Elo, SelfElo, OppoElo, Temperature (default 1.0), TopP, MultiPV.
- If Maia fails to start, the game falls back to Stockfish with a chat note; if a single move fails, Stockfish plays that move.
- Aggressive style (Stockfish or Maia): the normal move is picked first (Elo-limited `strength.choose_move`, or `maia.choose_move`), then `tournament_styles.trap_move` may replace it. Candidates = normal move + up to 6 `sharp_moves` (forcing score ≥ 2) + Maia's top 5 (Maia opponent). Each is scored by the full-strength coach engine: objective (vs your best reply) and practical (your likely replies from a second Maia, `predict_eng`, configured at YOUR rating, weighted by rank `RANK_WEIGHTS`; without Maia, `ONLY_MOVE_ERROR` by how many of your replies hold within 60 cp). Allowed: objective within `TRAP_RISK` (150, `AGGRESSIVE_RISK`) below and `TRAP_UPCAP` (40) above the normal move, not below `TRAP_FLOOR` (−250) unless the normal move is; practical + `FORCING_BONUS`×forcing must beat the normal move by `TRAP_EDGE`. Time budget `AGGRESSIVE_THINK` (1.5 s). The old "most forcing of Stockfish's top lines" choice was removed: `analyse` ignores UCI_Elo, so it played near full strength.
- Game Review shows the engine for bot games: list label "<name> (Stockfish|Maia)", review header "Vs <name> (<engine>)" (`game_review._engine_label`; old saved reviews look it up in training_log on load).
- Online-games opening table (`#online-openings`): columns Performance (Lichess) and Performance (Chess.com) from `row.perf_site[site] = {perf, games}`, shown as "perf (games)". Rows with `small` (fewer than `min_games`) are hidden by CSS until **View More** (`#online-more`) adds `.show-all`. Same pattern on the competitor page (`#scout-openings`, rows under 8 games, `.view-more[data-table]`).

### Castle's rating updates (`bot/strength.py`)
- **Glicko-2, as Lichess uses it**, one game at a time: `rating` + `rd` + `vol` (volatility) + `last_ts` in `bot_strength.json`. Lichess parameters: tau 0.75, volatility start 0.09 / max 0.1, RD floor 45 (`RD_MIN`), RD cap here 350, 0.21436 rating periods per day, White advantage 7.786 (Black wins earn slightly more; `record_result(..., color)`).
- Castle's played level is treated as exact (opponent RD 0). RD grows only with time away (`_rd_now`, by volatility × elapsed periods) and shrinks with each game, so steps go from ~±175 (new) to about ±6–9 once settled. Volatility is updated with Glickman's Illinois algorithm (`_new_vol`). A draw at equal level moves it only by the colour advantage (well under 1 point).
- Files saved before Glicko-2 keep their rating; RD and volatility are rebuilt from the history (`_replay`) on load. History entries record `rd_after` and `color`.
- **Two ratings, one per engine** (`kind`): `bot_strength.json` (Stockfish, engine scale) and `maia_strength.json` (Maia, Lichess scale; first created at the user's latest Lichess rating of their most-played speed, RD 200, range 600–2600). All functions take `kind` (default "stockfish"). There is NO conversion between the two scales: never mix them (report shows performance per engine).
- The Play page shows both ratings at the top right (`setup_status()` / `_maia_status()`), with the ± in the hover text.

### Championships (`bot/tournament.py`, `bot/tournament_styles.py`)
- **Naming:** users see "Championship" / "Championship #N" (`tournament.label`; the report pill builds it from the id, so old records show the new name). Code, routes (`/tournament/...` and `/grand-duel/...` kept as aliases of `/championship/...`), settings (`TOURNAMENT_*`) and `tournaments.json` keep the internal name "tournament" on purpose.
- **Format:** first to `TOURNAMENT_WINS` (3) wins, at `TOURNAMENT_CLOCK_MINUTES`+`TOURNAMENT_CLOCK_INCREMENT` (30+0). Draws are recorded but don't count. Colours alternate: game 1 is random, and aborted games don't flip the colour.
- **Rating:** the bot's normal rating is used and keeps adjusting after every game.
- **Serious rules:** `apply_style()` sets `profile.coach=False`, `drill=False` and `serious=True`. Coach chat is off, and `--best`/`--help` reply only "Commands Are Off in Championship Games". Draw and resign logic is unchanged.
- **Linking games:** "Play Next Game" calls `create_tournament_challenge()`, which challenges with `want_id=True` and stores the challenge id as `pending`; a Lichess game id equals the challenge id. `play_game` calls `tournament.game_info(game_id)` to detect a championship game, applies the style, posts the standing, and at the end calls `tournament.record()`. A Lichess Rematch of the last championship game (`rematchOf`) is declined and replaced by the next championship challenge.
- **Aborts:** games ending before both sides moved (`len(move_stack) < 2`, or an abort status) get score `None`. They never reach `training_log`, the rating or the tournament.
- **Records:** championship games are saved like any bot game in `training_log.json`, with a `tournament` field (`{id, label, number, style}`), shown as a pill on the report with the standing after that game (Jinja global `tournament_record(game_id)`).
- **W-D-L:** every record is shown as Wins-Draws-Losses from the user's side (`tournament.wdl(t)`, e.g. "2-1-1"): scoreboard, Games table (`running_records(t)` = standing after each game), Trophy Cabinet, History and the chat messages.
- **Persistence:** one active championship at a time, saved in `data/tournaments.json` (`active`, `finished`, `next_id`). It survives restarts; a resumed game is still matched through `pending`.
- **Styles:** display names are Standard, Drilled, Fixed Openings and Aggressive (`STYLES` in `tournament.py`). Saved championships store a `style_name`, but `_load()` refreshes it from `STYLES` by the `style` key, so renaming a style also renames it on old records.
  - `standard`: `main_line_only` plus a popularity-weighted random opening.
  - `fixed`: the chosen line both colours, with `main_line_only`.
  - `drilled`: candidate lines from unmastered weak spots (`due_spots`) and the user's worst-scoring Lichess openings (`build_report`, ≥5 games, negative score diff). It also sets `weak_steer=1.0` and `sideline_chance=0.35` (one sound sideline nearly every game).
  - `aggressive`: popular gambit/countergambit lines decided by the bot's side (Queen's Gambit excluded) and `sideline_chance=0.15`. Out of book, `trap_move()` (see above).
- **Profile fields used:** `serious`, `sideline_chance`, `weak_steer` (read by `weak_spot_move`) and `aggressive`.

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
- **Turning it off:** the Setup page's **In-Game Coach** box (`BotProfile.coach`, saved in `repertoire.json`) or `COACH=off` in `.env` stops the mistake and opening messages. Move analysis still runs (the engine starts whenever `COACH_LEVEL` isn't off), so accuracy, mistakes and weak spots are always recorded. `--best` / `--help` still answer when asked, and the trainer's own messages (opening announcement, book-ended notice) are unaffected.
- **Emoji:** on by default (`COACH_EMOJI`, advanced; set off only if symbols show as boxes).

### Opening Practice (`line_drill.py`, `DrillBody.jsx`; URL stays `/drill`)
- **Today's Opening Practice** (top panel, `state.plan` from `dashboard.practice_plan(PRACTICE_MINUTES or 15)`): steps `weak` (opening group with most due spots, 2–5 min), `leak` (worst variation of the top leak, 5 min), `puzzles` (link to `/puzzles`, if due/new); extras (play Castle in the leak opening, review latest real loss); `due`, `fixed_week`, `mastered`. Start sets line + side and calls `/api/drill/start`; the `weak` step sends `weak: true`, which makes the opponent steer to due weak spots with `WEAK_FOCUS_STEER` (0.9) instead of `DRILL_WEAK_SPOT_STEER`. Done steps are kept in localStorage (`practiceDone`, today only).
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

### Game Review (`game_review.py`, `ReviewBody.jsx`)
- **Game source:** the full game (moves, clocks, players) is fetched from Lichess `game/export/{id}`, one request per game. If Lichess can't be reached, the review falls back to the locally stored moves (only the first 30 half-moves for imported games; none for bot games) and is marked partial.
- **Sweep:** every position is analysed for `REVIEW_SWEEP_TIME` (0.08s), with the two best moves (both sides, so Great can be found for either player). Evals become the user's winning chances (Lichess win% formula). A game takes about 10–20s.
- **Key moments** (at most 10):
  - `blunder` / `mistake`: the user's move dropped their winning chances by 30 / 20+ points.
  - `missed_win` tag: the user was at 75%+ and fell to 60% or below.
  - `missed_punish` tag: the opponent had just erred (+20) and the user's reply gave back 15+.
  - `only_move`: the second-best move was 20+ points worse. Kept as "Found" when the user played it. Only QUIET moves count (`_is_quiet_only_move`): captures, checks, promotions, check escapes, moves right after an opponent capture (mid-exchange) and positions with 2 or fewer legal moves are skipped. `get_saved` applies the same filter to older saved reviews, so they need no re-analysis.
  - `opponent_error`: the opponent's move gained the user 25+ points.
  - `turning_point` tag: the biggest single swing of the game.
- **Explanation:** each moment gets a deeper look (`REVIEW_DEEP_TIME`, 0.8s): the top 3 moves with lines and reasons, and the line after the played move. Text comes from rule-based facts reused from `coach.py` (`explain_move`, `describe_threat`, `move_label`), plus clock data when the user was low on time.
- **LLM coach** (`llm_coach.py`, Google Gemini via REST):
  - **Facts first:** Stockfish and the rule-based facts decide everything. The LLM only rewrites them into coaching text.
  - **Prompt content:** each moment's facts plus `position_features()`: material, king safety and pawn shield, open files, passed/isolated/doubled pawns, activity, and undefended pieces.
  - **Output:** one request per game returns JSON with a game `lesson` and a per-moment `coach` paragraph.
  - **Move check:** every piece move or capture in the LLM text must appear in the game or the engine lines. Otherwise that moment falls back to the rule-based text, and the rejected plies are recorded.
  - **Sentence case:** coach prose (summary, moment text, Ask the Coach answers) is kept as normal sentences on purpose. This is the one exception to the Title Case UI rule. `title_case()` exists but isn't applied to it.
  - **Model choice:** `GEMINI_MODEL` (default `gemini-flash-latest`) is the main model; `GEMINI_LITE_MODEL` (default `gemini-flash-lite-latest`) is the backup. On a 404 the newest `gemini-X.Y-flash` / `gemini-X.Y-flash-lite` from the model list is used.
  - **Busy and limits:** a busy reply (500/502/503/504) is retried after 2s and 6s. If the main model is still busy or over its daily limit (429), the call moves to Flash-Lite, which has a far larger free allowance (about 500 vs 20 requests a day at the time of writing).
  - **Ask the Coach** uses Flash-Lite first; game reviews use the main model first.
  - **Errors:** when both models fail, or the key is rejected, the error is stored as `llm_error` and shown on the page with a Retry button. The model that answered is saved in `llm.model`.
  - **Storage:** coach results are saved inside the review (`llm`).
  - **Ask the Coach:** works on the position on the board. Moves named in the question are parsed as SAN and analysed with `root_moves`. "What goes wrong" is only given when the move is 10+ points worse than best.
- **Board:** a chess.com-style eval bar sits beside the board. White's share is shown from White's side and follows the board's orientation. The label is the eval from White's view; `evals` are stored from White's view (`evals_pov: "white"`), and older reviews (your view) are converted in `whiteEval()`. Arrows: green for best, red for your move, blue for theirs. Move sounds (WebAudio, the same synthesised set as Opening Practice) play when stepping forward through the game or a line, never when going back. A "Move Sounds" toggle is remembered in localStorage (`reviewSound`).
- **Storage:** results are saved in `game_reviews.json` (keyed by game id, with `REVIEW_VERSION`, now 2), so a game is analysed once. A saved review of another version counts as missing, so the page re-analyses it automatically (version 2 added move labels). "Re-Analyse" forces a new run. `labels_from_saved` still gives partial labels (no Best/Great/Brilliant: older reviews stored no best moves) if an old review is read directly.
- **Move labels** (`move_labels`, stored as `labels`, one per half-move): `c` = exactly ONE of book (the first moves found in the opening book trie), brilliant (played the engine's best move, `_is_sacrifice`: a knight or bigger left where it can be taken for at least 2 less than it's worth, mover still 50%+ after and at most 92% before), great (best move, second-best 20+ worse, mover 35%+, quiet per `_is_quiet_only_move`), best, blunder (30+ drop), mistake (20+), inaccuracy (10+), miss (a mistake/inaccuracy of 15+ where the mover had 75%+ and fell to 60% or less, or the other side had just given 20+; blunders stay blunders) or null. Drops are from the mover's view. Stacking flags: `t` (clock before the move under max(15 s, 10% of the base time)) and `s` (the user's moves inside a drift). For bad moves `bs`/`bu`/`bf` = best move SAN, UCI and FEN after it. `accuracy` = `{you, them}` (Lichess accuracy, whole game) from the sweep. `labels_full` = labels from a full analysis.
- **Review screen (`ReviewBody.jsx`):** fits one screen with no page scrolling (user's requirement). Three columns (`.rv-grid` 230–290px / board / 290–370px; under 1080px the left column moves below, under 900px everything stacks). Sized for 100% zoom with Windows display scaling (e.g. a 1920×1080 screen at 125% = 1536×730 page, at 150% = 1280×620): board width `min(100%, 100vh - 130px)`, and the review page has a slimmer top bar and page padding (`body.rv-page`). Middle: opponent plate (name, rating, clock at this point), eval bar + board, your plate, then ONE fixed row of buttons that never appears or disappears (⏮ ◀ ▶ ⏭, ▲ previous key moment, Next Key Moment ▼; in a line ◀ ▶ step the line and Back to Game replaces the key-moment buttons). Right (`.rv-side`, viewport height): the current-move card (label, mover's chances before → after; for moments only Position Type (Title Case via `titleCase`), Engine Plan, Better + line, coach text or `threat`; slow slides; or "Best Was"; then the line buttons Show Best Line / Show Best Move / Show What Happens and More Detail = full `m.text`; while a line is shown, its clickable moves) and the move list (fills the rest, scrolls inside). Left (`.rv-left`): title, Sound toggle, per-player table (accuracy, counts of each label that occurs), eval graph, and the coach (summary, Ask About This Position, Re-Analyse). Board badges: drawn SVG discs (`Badge`; ? and ! are drawn paths, not text, so they are centred on every system) at the top-right of the moved piece's square, quality label first and time / slide stacked beside it; green arrow = best move (moment's top move or `bu`) when the played move was labelled bad or is a moment. `#ply=N` opens at a move. Keys: ← → ↑ ↓ Home End Esc. The review page has no header (only a hidden h1) and a wider shell (`shell-wide`).
- **Links:** Setup page ("Game Review"), and a "Review" link next to "View" in the report's recent games and in the imported games table.

- **Position insight (`review/position_insight.py`)**, rule-based, no engine: `diagnose(board, me)` gives `phase`, `types` (only clear patterns: IQP, hanging pawns, Carlsbad, closed centre, open centre, opposite-side castling; in endgames the endgame type), the textbook `plans` for those types (from the player's side), and `imbalances` (material, bishop pair, exchange, bad bishop = 3+ own pawns on its colour with 2+ blocked central ones, outposts, passed pawns, open files in the middlegame, thin king shelter). `plan_from_line` turns the mover's moves in the best line into merged steps (castling, winning material, attacking a more valuable or undefended piece, developing in the opening, pawn breaks, space, passed-pawn pushes, king activation, trades, outposts, rooks to open files / 7th rank, checks) plus the `wing`; `move_wing` gives the wing of the move played. Stored per moment as `insight`, `plan`, `plan_wing`, `played_wing`; `_insight_lines` adds them to the rule-based text. Reviews saved without `insight` get it on load (`get_saved`).
- **Slow slides (`kind: "drift"`)**: `find_drifts` = windows of 6 of the player's moves where their own moves lost 12+ win% in total and 9.6+ net, none of them 20+ alone, starting from 25%+; at most 2, non-overlapping. Each becomes a moment from `ply` to `ply_end` with the best line (10 plies) and plan at its start, `your_moves` and `your_wings`. Shaded on the eval graph. Summary counts `drifts`.
- **Moment layout:** the current-move card shows only Position Type, Engine Plan, Better (+ line) and the coach (or engine) explanation (user's choice: shorter); the full rule-based facts (`m.text`) are behind "More Detail". There is no Direction or How to Think section any more (user's choice): the AI returns only `lesson` and per-moment `coach`, told not to repeat the facts and to avoid generic advice. `m.think` is still computed but not shown.
- **AI coach facts** now include `position_type`, `usual_plan`, `imbalances`, `game_phase`, `engine_plan`, `engine_plan_wing`, `your_move_wing`, and for drifts a `stretch`; the system prompt asks for direction and philosophy, tied to those facts only. No tablebase (by choice).

### Weak spots (`training_log.py`)
- A weak spot is a position plus side, with the moves expected there.
- It is created by misses in bot games, in Opening Practice, and (if `IMPORT_WEAK_SPOTS=on`) in imported games.
- A spot is **mastered** after `WEAK_SPOT_MASTERED` (3) correct visits in a row. Mastered spots are no longer counted.

### Telegram menu (`web/telegram_bot.py`)
- Started at import of `ui.py` (`telegram_bot.start()`), only when `TELEGRAM_TOKEN` (or `TELEGRAM_BOT_TOKEN`) is set. Long-polls `getUpdates` in a daemon thread via `requests`; no webhook, no extra package.
- Answers only `TELEGRAM_CHAT_ID`; with no chat ID set it replies to any message with that chat's ID and does nothing else. Never log or echo the token.
- Only four features, by the user's choice: Play, Championship, Import, Competitor Analysis (no review, practice or report card in Telegram). Callback data: `m` menu, `play[:sf|maia[:color]]`, `ch[:next|new[:style[:sf|maia]]|ab|ab!]`, `im[:lichess|chesscom|catchup]`, `co[:pid]` (per your colour: `steer_by[yc][0]` weakest opening and `plans[yc][0]` move order). Screens return `(html_text, keyboard)` and edit the message in place; import runs in a thread and messages when done. Reuses `create_challenge`, `create_tournament_challenge`, `tournament.*`, `lichess_import.start`, `scout.profiles/build_report`. Dynamic text is HTML-escaped.

### Report card (`web/templates/report.html`, data `review/dashboard.py`)
- The Report Card only reports (the user's view: "a teacher's report card"); practising lives in Opening Practice. No practice plan on this page.
- **One data layer:** `dashboard.games(source, color, period, speed)` normalises Lichess, Chess.com and Castle games into one shape (`src`, `family`, `opening`, `color`, `score`, `expected`, `accuracy`, `errors`, `book_exit`, `eval12`, `ts`, `speed`, `url`, ...; Castle games also `engine`, `raw`). Sources: `all`, `real` (Lichess + Chess.com; `online` is an alias), `lichess`, `chesscom`, `castle`.
- **Route:** `GET /report?src=&color=&period=&speed=` (`period` = days, e.g. 365/90/30; `?dash=` still accepted as `src`). `dashboard.build(...)` feeds every section; `mg = lichess_import.build_report` is only used for import state and site counts. Filter links come from the Jinja macro `fq(**changes)` (uses the implicit `kwargs`; `**kw` syntax is a TemplateSyntaxError in Jinja).
- **Sections (ids):** `top`, catch-up box, `skills`, At a Glance (`_dashboard.html`), `losses` (Where Your Games Are Decided), `phases`, `thrown`, `clock`, `habits`, `endgames`, `all-openings` (`#openings`, `#openings-more`, `#more-cols`), `weak-spots` (`#ws-all`), `recent-games`. A sticky Jump To bar (`nav.toc`) links them.
- **At a Glance:** an opening = family (before ":") × your colour, ranked with `MIN_GAMES` (10) games; `pp` = 100 × (score − expected) / n. Tiles include **Last 30 Days** (`pp_30` vs `pp_before`, `RECENT_DAYS`). Leaks: 5 most negative `points`; each has `phase_gap`, `diagnosis` (`opening_prep` / worst phase ≤ −3 / `results`), `worst_var` (worst variation with negative points), `due_spots`. Leak actions: Worst Variation, See the Games (not Castle), weak spots due, Practise in Opening Practice (`/drill?line=<worst var or family>&side=`). `trend` = monthly pp (no longer charted). `progress` = every month since the first game (ignores the Period filter): rolling 12-month accuracy and mistakes per game (`full` = a whole year behind the point, else hollow) (the rating chart was removed at the user's request: it mixed speeds), drawn by the `month_chart` macro in `_dashboard.html` (three small charts). The Every Ranked Opening chart was removed (it repeated Strongest/Weakest and the All Openings table).
- **Losses** (`loss_phase`): opening if eval12 ≤ −1.5; else first of middlegame/endgame with a mistake or blunder; else opening if opening errors and eval12 < −0.5; else `none`. `losses = {total, parts[{phase, games, pct}]}`; colours opening `#5aa0d8`, middlegame `#d0743a`, endgame `#a99cc9`, none `#77736c`.
- **All Openings:** rows from `_row()` (adds `name`, `acc_total`, `err_game`, `eval12`, `src` counts, `perf_site`). `variations`: openings by full name with `VAR_MIN` (3) games, the rest as "Other Lines"; shown as `tr.var[data-parent]` behind a ▸ `.vtog`. `_sortable.html` keeps `tr.var` rows under their parent when sorting. Extra columns (`.col-more`) behind the More Columns checkbox. Rows under `MIN_GAMES` hidden until View More. Performance is per site (`perf (games)`); eval is from the user's side. No Mistakes column by default (user's choice).
- **Weak Spots** (`weak_spots(color)`): groups by opening × side with `due`, `mastered`, spots with `board: {fen}` and `flip`; mini boards are drawn client-side from `data-fen` (server-side SVG made the page ~1MB). `fixed_week` = mastered in the last 7 days.
- **Recent Games:** all filtered sources, newest first, source pill; Castle rows keep championship/rehearsal/drill/sideline pills and the Delete form. 15 shown, `?recent=all` for all.
- **Game details** (`review/game_details.py`, `dv` = 1): imported games carry `ev` (your-POV cp, start + every ply), `ph` [first middlegame ply, first endgame ply], `clk` (tenths of a second after each ply), `tc` [initial, increment], `status`, `oacc`/`oerr` (opponent accuracy/mistakes by phase), `eg` (endgame type). `analyse_game` adds them; older games get them from `lichess_import.run_catch_up` (`start("catchup")`, `/import?site=catchup`; re-downloads Lichess in one request and Chess.com month by month, Lichess analysis when present else local Stockfish, saves every 25, `dv_skip` for games no longer downloadable). No puzzles/weak spots are re-seeded by the catch-up. `dashboard.games` passes them as `g["d"]` (None without).
- **Insights** (`review/insights.py`, `_insights.html` macros imported as `im`, cached in `ui._insights_cached` by filters + store mtime): real games with details only. Peers = opponents within `PEER_GAP` (100) in the same games. `compare_rates` / `compare_means` → bar 1–7 from z = gap / standard error (|z| < .5 → 4, < 1.5 → ±1, < 2.5 → ±2, else ±3); `MIN_CASES` 30 else no bar. Measures (grouped Gameplay / Time): Accuracy, Opening Preparation (ev at ply 24 per side, ±5 pawns cap), Tactical Awareness, Blunder Rate (blunders per 100 moves), Hard Positions (`mk` mistakes with h ≤ 2 per game), Conversion, Resourcefulness | Speed (neutral, bar = faster/slower, per-game average seconds), Flagging Skills, Clock Time Usage. Mistake causes (`mistake_cause`, `CAUSES` order: time, missed, hard (`mk.h` ≤ 2), rushed, long, relaxed, worse, normal) from `g.d.mk` facts written by `game_details.mistake_facts` (`MK_VERSION` 1; both sides; `en_prise` for hung pieces / threats; `holding_moves` = Stockfish multipv 3 within 60 cp, `MISTAKE_CHECK_TIME`); `mv` = full move list. `lichess_import._needs` = no `ev` or old `mkv`; the catch-up only adds `mv`/`mk` (no full re-analysis) to games that already have `ev`. Sections: skills per speed, wins (`decisive_phase`: phase of the move after the LAST crossing into ±200cp; "none" if never), you vs opponents by phase, mistakes (missed = your mistake right after theirs; else allowed), thrown games (+300 reached, not won; link `/review/<id>#ply=<turn+1>`), quick vs slow moves (< 2 s, after ply 8; verdict = you vs opponents per row, never quick vs slow, because quick moves are mostly easy ones), clock at move 15 (ply first+28), habits (sittings = < 30 min apart; takeaways only when gap ≥ 3 and ≥ 1.5 × 50·√(1/n1+1/n2)), endgames (`egm` = material at the endgame start from your side, pieces as sorted letters, pawn counts, bishop square colours; `endgame_kind` and `material_balance` name the rows (`EG_HELP` = hover text); rows show You Scored, Engine Expected (`win_chance` of the eval at the endgame start), difference, Won From +2, Held From −2 (no score vs expected: rating-based, meaningless once material differs); games without `egm` fall back to the old `eg` via `OLD_EG`; `MK_VERSION` 2 added `egm`, so the catch-up recomputes it from `mv`). Losses (`dashboard._losses`) use `decisive_phase` when any game has details (`rule: "eval"`), else the older `loss_phase`.
- All Openings has Conversion / Saved (`dashboard._conversion`, 5+ cases) in More Columns; the Sources column was removed so everything fits at 1280px. Castle games have no evals: insight sections hide for `src=castle`.
- **Hover text:** one short, plain sentence in the user's voice, like "You missed the chance to punish their mistake." No definitions packed with conditions; numbers go in the cell, not the tooltip.
- **Wording rule (all pages):** only use words for what the chart or table doesn't already show: a definition, a number that isn't displayed, or advice. Never restate or summarise what the reader can see (no "most of your X are in Y", no "you're improving"). Leak cards show no prose diagnosis: `dashboard.leak_table` compares the opening with your average for that colour (`LEAK_METRICS`, two groups: Opening / Rest of the Game; `_practical` adds clock at move 15 and blunders per 100 moves).
- Leak cards show a small board (`dashboard.typical_position`: deepest move sequence shared by 35%+ of the leak's games, from the worst variation when it has 5+ games; flipped for Black; last move highlighted).
- **Report Card wording:** headings, labels and buttons in Title Case; full sentences (notes, diagnoses, takeaways, empty states) in plain sentence case, written like a person talking: short sentences, `because`/`so`, no em dashes or semicolons, no jargon. Keep footnotes to what the reader needs.
- Charts are inline SVG built in Jinja (`_charts.html`), colours `--pos #5aa0d8` / `--neg #d0743a` (colour-blind safe on the dark surface); `from_json` filter registered in `ui.py`. All `table.rc` tables sort on header click.
- Records: training_log games carry `engine` ("stockfish" default, `training_log.engine_of`); Castle ratings and performance are per engine.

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
- Clocks are downloaded too (`clocks=true`), for the puzzles' time-trouble tag. Each new game's mistakes go to `puzzles.add_from_game` inside the same worker (`PUZZLES=on`), reusing its engine.
- **Sites:** every record has `site` (`lichess` / `chesscom`; missing = lichess, use `site_of(g)`). `start(site)` runs one import at a time (both write `my_games.json`), sharing `STATE` (`STATE["site"]`). `build_report(min_games, site)`: rows with games from both sites get `perf=None, mixed=True`; `perf_by_site` gives performance and average rating per site; `site_counts`, `total_all`. `list_games(..., site)`.
- Lichess-only users of the store: the puzzle backfill (re-downloads from Lichess) and Maia's starting rating (`strength._maia_start_rating`, Lichess scale) filter to `site == "lichess"`.

### Importing Chess.com games (`chesscom_import.py`)
- Public API, no key: `/pub/player/{user}/games/archives`, then each month, **serially** (parallel requests get 429; `_get` retries 429 with back-off). User-Agent names the app. `store["cc_months_complete"]` = months where every wanted game is imported, excluded or in `store["cc_skipped"]` (id -> reason); only those are skipped next time (the newest month is always re-fetched). The old `cc_months_done` (marked before analysis, so an interrupted run lost games) is ignored and removed. `run_import()` returns a breakdown (downloaded, in your speeds, new, left out by speed / unrated / variant, unreadable) shown as the import message.
- Keeps `rules == "chess"`, rated, speeds from `IMPORT_PERF` (`_wanted_speeds`: classical maps to rapid; daily only if `daily`/`correspondence` listed). `_speed` uses `time_class`, else the time control.
- `to_raw` converts a game to Lichess-export shape (id `cc<game id>`, SAN `moves`, `players.*.user.id/name`, `rating`, `winner` from `result` (`win`; draws: agreed, repetition, stalemate, insufficient, 50move, timevsinsufficient; anything else skipped), `clocks` in centiseconds from `[%clk]`, `clock.initial/increment`, `createdAt` from PGN UTCDate/UTCTime). Opening = deepest `opening_name` in the book trie along the moves (Lichess names), else from Chess.com's ECO URL slug.
- Then `lichess_import.analyse_game` (no Lichess analysis, so local Stockfish). The record adds `site`, Chess.com `url`, full `all_moves`, `clocks`, `clock_initial/increment`, `site_accuracy` (Chess.com's own number, if any). Puzzles get `source: "chesscom"` and the Chess.com URL (`_meta`).
- Game Review: Chess.com games can't be re-fetched by id, so `review_game` uses the stored `all_moves` and clocks (`_local_record` `full`).
- Puzzles source filter: `lichess` (not bot / chesscom), `chesscom`, `castle`. Dashboard sources: `online` (default, both sites), `lichess`, `chesscom`, `castle`, `all`; `by_src` counts. Site pills: `.pill-site.pill-lichess|pill-chesscom|pill-castle`.

### Competitor Analysis (`review/scout.py`, `competitors.html`, `competitor.html`)
- Data: `data/scouting.json` = `{"profiles": {pid: {id, name, accounts: [check results], speeds, created, updated, mode, games: {"site:id": record}}}, "pending": {challenge id: pid}}`. Never mixed with `my_games.json`.
- `check_account(site, user)`: Lichess `/api/user/{u}` (404 = missing; `disabled` = closed; `tosViolation`), Chess.com `/pub/player/{u}` (404/410 = missing; `status` closed / closed:fair_play_violations). `exists` None = couldn't check (allowed). `create()` refuses the whole profile if any account is missing; `add_account` likewise.
- `run(pid, mode)` in one background job (`STATE`, one at a time). Both modes read ALL games in the chosen speeds (optional caps `SCOUT_QUICK_GAMES`, `SCOUT_DEEP_MAX`, `SCOUT_DEEP_MONTHS`, default 0 = none). Quick: no engine (Lichess evals used when present). Deep: local Stockfish (`li._local_evals`, `IMPORT_WORKERS`, `IMPORT_ANALYSIS_TIME`). Lichess via `lichess_import.download` (`LICHESS_BOT_TOKEN` for limits); Chess.com newest month first via `chesscom_import._get` / `to_raw`. Each run replaces the profile's game list with what was downloaded, but games already deep-analysed are kept as they are (not re-analysed, and never downgraded by a Quick Scout).
- `record(raw, site, account, deep, ...)`: the scouted player's view: colour, score, expected (that game's ratings), status, plies, first `TREE_PLIES` (30) moves, opening (Lichess name; unnamed games named from the book trie), book exit (`by` "you" = them), `low_clock_end`. With evals: `acc`/`opp_acc`, `err`/`opp_err` per phase, `had_win`/`had_loss` (±300 cp), `tt_moves`/`tt_err` (their clock < 10% or 15 s before the move). Deep: `types` = `{position type: [moves, errors]}` from `position_insight.diagnose` on their moves from ply 16 ("your" in labels becomes "their").
- `build_report(pid)`: `accounts` (games, main speed, latest rating, pp), `as_white` (first moves, replies met, their next choice), `as_black` (replies to each first move), `openings` (family × their colour: pp, points, W/D/L, book exit, accuracy, `yours` = your games in it with the other colour), `steer_by[your colour]` (3 weakest with ≥ `MIN_GAMES` 8 per colour you play; among the 6 weakest, lines you have 5+ games in first) and `avoid_by[your colour]` (3 strongest), plus flat `steer` (top one per colour, used by the summary) and `avoid`, `habits` (flags: time losses ≥ 25%, resign before move 30 ≥ 40%, time trouble ≥ 30%, vs higher/lower ≤ −5, long games 8+ below short), `phases` with `gap` vs opponents, `weakest_phase`, `conversion`, `defence`, `time_trouble`, `types`, `summary` sentences. `low` = under `SOLID_GAMES` (20).
- Move orders (`_plans(games with them as the other colour, you_white)`): a tree of their games (first `PLAN_PLIES` 12 plies; per position: games, sum of score − expected, openings). Value of a position = their expected score vs expected: at your move, the minimum over your moves with ≥ `PLAN_MIN` (10) games; at their move, the average over their replies weighted by how often they chose them (replies under `PLAN_REPLY_MIN` 3 games take the position's own value). Every position's own value is shrunk toward the position before it (`PLAN_SHRINK` 30 games) so a few lucky games don't win. `walk` follows your best moves and their most likely reply (stops when no reply has 30%+ share or 10+ games). As White: candidates = each first move, plus the next-best move at each later decision on the best line (ranked by the change in the root value, weighted by how often that decision is reached); as Black: one plan per their top 3 first moves (`if_first`), filled with your next-best answers to their usual first move. Each plan: `line` (`san`, `label` move number, `you`, `share`), `opening`, `family`, `games` at the end, `pp_end`, `value`, `reach` (% they follow every move), `alts` (their deviations with share and value). `rep["plans"][your colour]`; the summary states the top plan per colour.
- Rehearsal: `/rehearse` sends a challenge (`create_challenge(..., want_id=True)`), `set_pending(challenge id, pid)`. `trainer.play_game` calls `scout.rehearsal_for(game_id)` (not for championship games): no day's line is picked; `_bot_move` plays `rehearsal_move(lines for Castle's colour, moves so far)` (weighted by their frequency) until the position never occurred, then announces it and plays book/engine as usual (sidelines only on book moves). The log gets `rehearsal: {id, name}` (pill on Report Card).
- Charts: `_charts.html` (`diverging`), shared with the dashboard; sortable tables: `_sortable.html`, shared with the Report Card.

### Puzzles (`training/puzzles.py`, `PuzzleBody.jsx`)
- **Sources:** (1) Lichess imports, from the evals the importer already has; (2) the backfill (`start_backfill(months)`), which re-downloads already-imported games from the last N months (Lichess analysis, or `_local_evals` if none) via `lichess_import.puzzles_for_raw`, in `IMPORT_WORKERS` threads, resumable through `scanned`; (3) Game Review moments (blunder / mistake / missed win) via `add_from_review`, run in a background thread after a review is saved. Castle games get puzzles only through Game Review.
- **Candidates:** the user's moves judged mistake/blunder by the import evals (`stats.judgment`).
- **Deep check (`verify`)**, `PUZZLE_VERIFY_TIME` (0.8s) with multipv 3, then 1/3 of that on the position after the game move. Kept only if: the game move lost ≥12 win% (`LOSS_MIN`), the best move still gives ≥20% (`STILL_ALIVE`), the game move isn't among the good moves, the best move isn't a plain recapture, and there are 3+ legal moves.
- **No "only one best move" rule on purpose:** real positions usually have several good moves; a strict uniqueness gap kept 0 of 9 real mistakes in testing. Instead every move within 3 win% of the best counts as correct: the multipv moves that qualify are stored as `good`, and any other move gets a 0.4s engine check (`check`). `only_move` marks puzzles where the best beats the second by 10%+.
- **Time trouble:** `time_trouble` is set when the mover had under max(15s, 10% of the initial clock) after the move (Lichess `clocks`, centiseconds). Hidden by default on the page.
- **Practice:** due puzzles first, then new ones (random among the 20 most recent). Two tries; the result is recorded when the puzzle ends. Solved on the first try → next Leitner box (1, 3, 7, 21, 60 days); otherwise box 0, due in a day. `retire` hides a bad puzzle. The page never receives the answer before the puzzle ends (`public()`).
- **Sounds:** `PuzzleBody.jsx` reuses Game Review's synthesised `SFX` (move / capture / check from `move_san`, `done` chime when solved, `error` on a wrong try) and its localStorage key `reviewSound`.
- **Storage:** `data/puzzles.json` = `{puzzles: {"<game>-<ply>": {...}}, scanned: [game ids]}`.

### Backups (`config.py`)
- `config.backup_data()` runs at server start: zips `data/` (except the shipped `opening_book.json`) to `backups/data-YYYY-MM-DD.zip`, once per day (the day's first launch, never overwritten), keeping the last 7 days. `BACKUP=off` disables it. `backups/` is git-ignored and never shipped.

## User data files (never overwrite, delete or ship)

All personal data lives in **`data/`** (`config.DATA_DIR`, overridable with `DATA_DIR`). It is created at runtime. Files left in the project root by older versions are moved into `data/` at start-up (`config.migrate_data()`, run when `chess_trainer` is imported); `data_path()` also moves a single file on first use.

| File (in `data/`) | Contents |
|---|---|
| `opening_book.json` | The (possibly deepened) opening book (the only data file tracked in git) |
| `opening_book_deepened.json` | Which openings have already been deepened |
| `bot_strength.json` | Castle's Stockfish rating (engine scale) and history |
| `maia_strength.json` | Castle's Maia rating (Lichess scale) and history |
| `training_log.json` | Bot game records and weak spots |
| `my_games.json` | Imported Lichess and Chess.com games and analysis (`cc_months_complete`, `cc_skipped`: Chess.com import progress) |
| `lichess_db_cache.json` | Club-database explorer cache |
| `repertoire.json` | Saved picks, recently drilled lines, colour and modes |
| `game_reviews.json` | Saved Game Reviews |
| `tournaments.json` | Active championship, finished championships (trophies = won ones) |
| `puzzles.json` | Puzzles from your mistakes and their practice history |
| `scouting.json` | Competitor Analysis: scouted players, their linked accounts and games |

Daily zips of these files are kept in `backups/` (project root), also personal.

`.env` (token, keys, settings) is also personal and lives in the project root.

When distributing an update, ship everything **except**:
- `.venv`, `node_modules`, `.git`, `__pycache__`
- `.env`, `.env.bak`
- `data/`, `backups/`, `engines/maia3-env/`, `engines/maia3-src/` (and the old root `maia3-env/`, `maia3-src/`)

The user copies the new files over the project folder, so anything shipped overwrites theirs. Copying never deletes, so removed or moved code files linger in folders that aren't mirrored. The update command mirrors `chess_trainer/`, `tests/`, `tools/`, `frontend/` and `engines/stockfish/` (see README, "Updating"); when a top-level file is removed, tell the user to delete it.

## Settings (`.env`)

`.env_example` holds only the required and common settings. Every other setting has a built-in default and is documented in README ("Advanced Settings"). `tools/tidy_env.py` rewrites an old `.env` in the new layout.

| Variable | Default | Where |
|---|---|---|
| `LICHESS_BOT_TOKEN` | Required | bot, explorer, imports |
| `LICHESS_USERNAME` | Required | the only account the bot plays |
| `GEMINI_API_KEY` | Empty = AI coach off | review/llm_coach |
| `CHESSCOM_USERNAME` | Empty = Chess.com import off | review/chesscom_import |
| `CLOCK_MINUTES` / `CLOCK_INCREMENT` | 45 / 30 | bot challenges |
| `COACH_LEVEL` | mistake (inaccuracy / mistake / blunder / off) | bot/coach |
| `IMPORT_PERF` | blitz,rapid,classical | review/lichess_import, chesscom_import |
| `LICHESS_DB_RATINGS` | 1800,2000,2200 | openings/club_db |
| **Advanced** | | |
| `STOCKFISH_PATH` | auto (`config.stockfish_path()`) | all engines |
| `LICHESS_BOT_NAME` | read from the token | bot/trainer |
| `BOT_DISPLAY_NAME` | Castle | config (`BOT_NAME`) |
| `COACH` | on (off = no coach chat in any game; per-game switch is the Setup page's In-Game Coach box) | bot/coach |
| `COACH_EMOJI` | on (off if symbols show as boxes) | bot/coach |
| `COACH_TIME` / `COACH_BEST_TIME` | 0.3 / 1.0 s | bot/coach |
| `BOOK_MAX_PLY` / `BOOK_VARIETY` / `BOOK_MIN_SHARE` | 24 / 0.5 / 0.03 | opening_book |
| `DRILL_MOVES` | 12 | bot Drill mode |
| `DRAW_ACCEPT_CP` / `DRAW_ACCEPT_LEVEL_MOVES` / `DRAW_ACCEPT_LOSING_CP` | 50 / 5 / -300 | bot accepts your draw offer |
| `DRAW_OFFER_MOVES` / `DRAW_OFFER_CP` / `DRAW_OFFER_MIN_MOVE` | 10 / 25 / 30 | bot offers a draw itself |
| `DRAW_QUIET_MOVES` / `DRAW_OFFER_GAP` | 10 / 20 | offer only after this many moves without capture/pawn move; wait this long after a decline |
| `RESIGN` / `RESIGN_CP` / `RESIGN_MOVES` | on / -1000 / 3 | bot resigns hopeless positions you can win easily |
| `TOURNAMENT_WINS` / `TOURNAMENT_CLOCK_MINUTES` / `TOURNAMENT_CLOCK_INCREMENT` | 3 / 30 / 0 | championship format |
| `TOURNAMENT_LEVEL_UP` | 50 | championship games: bot plays this far above its rating (Stockfish and Maia); results scored vs the level played |
| `AGGRESSIVE_RISK` / `AGGRESSIVE_THINK` | 150 / 1.5 | Aggressive style: max cp a trap may cost vs the normal move; seconds of checking per move |
| `SIDELINE_CHANCE` | 0.12 | bot Sideline mode |
| `WEAK_SPOT_STEER` / `WEAK_SPOT_MASTERED` | 0.75 / 3 | bot games, weak spots |
| `DRILL_WEAK_SPOT_STEER` / `DRILL_SIDELINE_CHANCE` | 0.30 / 0.25 | Opening Practice |
| `AUTO_DEEPEN` / `AUTO_DEEPEN_MAX_REQUESTS` | on / 300 | openings/book_deepening |
| `IMPORT_MAX` / `IMPORT_WORKERS` / `IMPORT_ANALYSIS_TIME` / `IMPORT_WEAK_SPOTS` | 0 / 3 / 0.05 / on | review/lichess_import (workers and time also Deep Scout) |
| `SCOUT_QUICK_GAMES` / `SCOUT_DEEP_MONTHS` / `SCOUT_DEEP_MAX` | 0 / 0 / 0 (no limit) | review/scout |
| `PUZZLES` / `PUZZLE_VERIFY_TIME` | on / 0.8 | training/puzzles (on: imports make puzzles) |
| `BACKUP` | on | config (daily zip of `data/`) |
| `MAIA_MODEL` / `MAIA_UCI_PATH` | 23m / auto (`engines/maia3-env`) | bot/maia (optional Maia-3) |
| `LICHESS_DB_SPEEDS` | blitz,rapid | openings/club_db |
| `REVIEW_SWEEP_TIME` / `REVIEW_DEEP_TIME` | 0.08 / 0.8 s | review/game_review |
| `GEMINI_MODEL` / `GEMINI_LITE_MODEL` / `COACH_LLM` | gemini-flash-latest / gemini-flash-lite-latest / on | review/llm_coach |
| `EXPLORER_TOKEN` | the bot token | explorer calls |
| `DATA_DIR` and file overrides (`TRAINING_LOG_FILE`, `MY_GAMES_FILE`, `BOT_STRENGTH_FILE`, `LICHESS_DB_CACHE`, `REPERTOIRE_FILE`, `REVIEW_FILE`, `OPENING_BOOK_FILE`) | `data/…` | config.data_path |

When adding a setting: give it a default in code, add it to this table and README's Advanced Settings, and to `ADVANCED` in `tools/tidy_env.py`. Only add it to `.env_example` if most users will want to change it.

## Visual design (`web/templates/_style.html`)
- **Concept:** a chess club room at night, in onyx: near-black neutral greys (no green tint), walnut and maple board, brass fittings. Kept muted and low-contrast on purpose so it is easy on the eyes: no glows, flat buttons, soft text colour.
- **Tokens:**
  - colours: `--ink` #0e0e10, `--felt` #161618 / `--felt-2` #1c1c1f, `--maple` #d6d3cc (text), `--brass` #b89b62 / `--brass-light` #d3bf94 (accent), `--sage` #93b59d (good), `--ember` #cf8173 (bad);
  - board squares: `--square-light` #d6c7a3, `--square-dark` #8a6b50.
  - type size: body 16px; no text smaller than 13px.
  - The old `--color-*` names map onto these, so components keep working.
- **Type:** Cormorant Garamond for headings, big numbers and the scoreboard; Manrope for body and buttons. Both are loaded from Google Fonts in `_style.html`. No uppercase labels.
- **The one memorable element:** the masthead's faint checkerboard with a slow brass glint (`::after`, disabled under `prefers-reduced-motion`). The Championship scoreboard and the Trophy Cabinet's brass trophies on a walnut shelf are the other showpieces.
- **Navigation:** pages share `_nav.html` (top navigation with a knight and the name as the brand, active page in brass). Per-page back buttons in `.masthead-meta` are hidden by CSS.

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
- **Repeatable analysis.** Use fixed-depth or fixed-time `engine.analyse` calls. Pass `game=object()` where repeatable fixed-depth results are needed.
- **No phase split** in accuracy or mistake stats on the report.
- **Front-end changes** go in `frontend/src/*.jsx`. Rebuild `bundle.js` afterwards. Templates share CSS via `_style.html` and table macros via `_report_macros.html`.
- **Keep this file current.** Update CLAUDE.md in the same change whenever a feature, route, setting or data file changes.
- **Tests:** run `pytest` after backend changes. To test the event loop and Opening Practice without network access, patch `trainer.client`, `robust_stream_incoming_events` and `create_challenge` with fakes.
