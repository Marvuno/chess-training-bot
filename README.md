# Castle — Chess Training Bot

A personal trainer for your opening repertoire. You pick the openings you want to practise. Then:

- **Castle**, a Lichess bot, challenges you and plays those openings at a strength that matches yours.
- A **chat coach** explains your mistakes during the game.
- A **Opening Trainer** in your browser drills the moves until you know them.
- A **report card** shows which openings need work, using your bot games and your real Lichess and Chess.com games.
- **Competitor Analysis** scouts another player's public games for weak openings and habits, and Castle can rehearse their openings with you.
- **Puzzles** turn your own mistakes into "find the move" exercises that come back until you know them.

It runs on your own PC (Windows). Lichess is used for the games themselves, and the move analysis runs locally with Stockfish.

---

## 1. One-time setup

### What you need
- **Python 3.10 or newer**: https://www.python.org/downloads/ (tick "Add Python to PATH" when installing).
- **Two Lichess accounts:**
  - your normal account (the one you play with), and
  - a **separate, brand-new account** for the bot. Upgrading to a bot is permanent, and the account must have played no games.
- **Stockfish** is included in the `stockfish` folder, so there is nothing to install.

### Step 1: Install the Python packages
Open **Command Prompt** in the project folder (type `cmd` in the folder's address bar and press Enter), then run:
```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Step 2: Make the bot account a Lichess BOT
1. Log in to Lichess with the **bot account**.
2. Go to https://lichess.org/account/oauth/token/create.
3. Tick **Play games with the bot API** (`bot:play`), **Create, accept, decline challenges** (`challenge:write`) and **Play games with the board API** (`board:play`). Create the token and copy it. It is a long text starting with `lip_`.
4. In Command Prompt, run this, with your token in place of `YOUR_TOKEN`:
   ```
   curl -d "" https://lichess.org/api/bot/account/upgrade -H "Authorization: Bearer YOUR_TOKEN"
   ```
   The reply `{"ok":true}` means it worked.

### Step 3: Fill in your settings
Copy `.env_example` to a new file named `.env` in the same folder and open it in Notepad. Fill in the two required lines:
```
LICHESS_BOT_TOKEN="lip_..."          # the token from Step 2
LICHESS_USERNAME="YourLichessName"   # YOUR normal account; the bot only plays you
```
Optionally add a free `GEMINI_API_KEY` for the AI coach (see Game Review), and `CHESSCOM_USERNAME` to import your Chess.com games too. Everything else is optional and explained in the file. Stockfish and the bot's account name are found automatically.

### Step 4: Get the opening book
The bot plays openings from a local file, `data/opening_book.json`.
- **If someone gave you one,** put it in the `data` folder (create the folder if needed).
- **Otherwise, build a starter book** (takes several minutes and needs internet):
  ```
  .venv\Scripts\python.exe -m opening_book.crawler
  ```
The openings you train are then extended automatically in the background (see "How the opening book grows").

---

## 2. Starting the app

Double-click **`LAUNCH.bat`**. A black window opens; keep it open while you train, because it is the app. Then go to **http://localhost:8000** in your browser.

To stop the app, close the black window.

---

## 3. Playing the bot (Setup page)

The bot is called **Castle**. To use a different name, set `BOT_DISPLAY_NAME` in `.env` (all your past games show the new name too).

### Pick your openings
- **Search box** (the fastest way). Type:
  - words in any order: `najdorf english`, `goring`, `caro kann advance`, `queens gambit declined`; or
  - moves: `e4 c5 Nf3 d6` or `1.e4 e5 2.Nf3 Nc6 3.d4`.

  Openings where you have **weak spots** appear first, with a red "Weak" badge.
- **Top 100 Lines:** the 100 most-played specific lines. Filter by **White's Choice** (lines White steers into, like the Göring Gambit or Alapin) or **Black's Choice** (defences like the Najdorf or the Caro-Kann Advance).
- **Full Move Tree:** browse move by move, if you'd rather.
- **My Repertoire** (at the top): your saved picks and the lines you recently drilled, one click to tick. Click **×** next to a line to remove it. Positions you drilled from Prep Priorities are named after their opening, e.g. "Italian Game: Giuoco Piano (Move 5)".

Tick one or more lines. Hover over a line to see it on the board. **If you tick nothing**, the bot picks a popular opening for you each game.

### Choose your colour and training modes
- **You play as:** White, Black or Random. The bot keeps this colour even when you press Rematch on Lichess: it declines the swapped rematch and sends a new challenge with the right colours, so just accept that one.
- **In-Game Coach** (on by default): the coach posts your mistakes and opening slips in the game chat. Untick it for a quiet game; your stats are still recorded.
- **Drill Mode:** opening only. The game stops at move 12 with a summary and doesn't change the bot's rating.
- **Main Line Only:** the bot always plays the most popular master move. Same line every game, which is good for first learning a line.
- **Sideline Mode:** now and then (at most once a game) the bot plays an unusual but reasonable move inside your opening, the kind club players actually play. Find the best answer.

### Start
Click **Start Challenge**. A challenge appears on Lichess (in your normal account), so accept it. Your picks, colour and modes are saved for next time.

### During the game
- The bot announces the opening and its first moves in the chat, and tells you when its book ends and Stockfish takes over.
- The **coach** posts in the game chat when you make a mistake or blunder. Each message shows the evaluation change, what went wrong, the better move and why. It also tells you when you leave your chosen line or leave master theory, and what masters play there.
- **Draws:** the bot only agrees to a draw when there's nothing left to play for. If you offer one (½ button), it accepts:
  - in a dead position (e.g. not enough material to win, or a repeated position);
  - in an endgame that has stayed level for about 5 moves; or
  - when it is clearly losing.

  A level middlegame is declined ("Still Plenty to Play For"). The bot offers a draw itself only in a level endgame where nothing is happening: no capture or pawn move for about 10 moves. If you decline, it waits about 20 moves before offering again.
- **Resigning:** when the bot is hopelessly lost (about −10 or a forced mate, for 3 moves in a row), it resigns with "I Resign – Well Played!", but only if the win is easy for you: you have a queen, a rook or pawns. Tricky mates such as bishop + knight are played out, so you have to prove them.
- Type **`--best`** in the chat for the top 3 moves in the position, with reasons. Type **`--help`** for the commands.
- Time control is 45+30 by default (`CLOCK_MINUTES` / `CLOCK_INCREMENT` in `.env`). Games are unrated.

### Bot strength
You don't set the strength. The bot has its own rating (one per engine, see below) that moves after every game: it goes up when you win and down when you lose, so it settles at your level. To play without the coach's chat messages, untick **In-Game Coach** on the Setup page. Your stats are still recorded.

---


### Castle's engine: Stockfish or Maia
After the opening, Castle picks its moves with one of two engines. Choose under **Castle Plays With** on the Play page (and when you start a Championship). Stockfish is the default.

| | Stockfish | Maia (optional) |
|---|---|---|
| Plays like | An engine: near-perfect moves with an occasional big slip | A human: the moves real Lichess players at that rating choose |
| Rating scale | The engine's own scale (not comparable with Lichess) | The Lichess scale; starts at your Lichess rating |
| Needs | Included | A separate install (see **Optional: Maia-3** below) |

Each engine keeps **its own rating**, shown at the top right of the Play page (hover for the "±"). Openings, Opening Trainer, Game Review, Puzzles, draws and resigning always use Stockfish.

**How the ratings move:** the same way Lichess ratings do (Glicko-2, with Lichess's settings). Castle also tracks how sure it is of your level (the "±"). While it's unsure, each result moves the rating a lot; as you keep playing the steps shrink, to about ±6–9 per game. After a break the ± grows again, so it re-adapts faster. As on Lichess, a win with Black counts slightly more than a win with White, and a draw barely moves it.

### Optional: Maia-3 (human-like engine)
[Maia-3](https://github.com/CSSLab/maia3) is a free engine from the University of Toronto, trained on Lichess games to play like humans at a chosen rating (600–2600). It is **not part of this project**: it's a separate download under its own licence (AGPL-3.0), and the bot works without it (the Maia option is then greyed out). It needs about 1 GB of disk space (mostly PyTorch). Install it once:

1. Double-click **`tools\SETUP_MAIA.bat`**. It needs Python 3.10+ (`py -0` lists yours) and Git (or download the ZIP from the Maia-3 page and unzip it as `engines\maia3-src` first).
2. It creates `engines\maia3-env` (Maia's own Python, so your bot's setup isn't touched), installs Maia-3 from `engines\maia3-src`, and downloads the model. (An earlier install in `maia3-env` in the project folder itself still works.)
3. Restart the app: the Play page shows **Maia-3** with its rating, and Maia becomes selectable.

`maia3-env` and `maia3-src` are listed in `.gitignore`, so they are never uploaded to GitHub. Settings: `MAIA_MODEL` (`23m` default; `5m` lighter, `79m` most human-like).

## 4. Opening Trainer (memorise lines)

Click **Opening Trainer** in the top menu, or go to http://localhost:8000/drill.

1. Pick an opening (your weak openings are listed first), your side, and how deep to drill (move 6 to 12).
2. Choose who the opponent plays like:
   - **Master Moves:** the common replies from master games.
   - **Club Moves:** what 1800–2500 rated Lichess players actually play.
3. Make your moves on the board. Any of the **top 3 popular moves** counts as correct. After the book ends, any move close to Stockfish's best counts.

Options:
- **Memorization Mode:** arrows show the top moves (thicker arrow = more popular). Use it to learn a line before testing yourself; it isn't scored.
- **Sideline Mode:** once per rep, the opponent may throw in an unusual move after the opening is reached.
- **Hint / Show Move**, move sounds, and an evaluation at the end of each rep.

**Prep Priorities** (below the board) lists the lines from your real Lichess games where you lose the most points. Click **Drill This** to practise exactly that position. If the list is empty, click **Add Move Data** (it needs your imported games, see below).

Mistakes you make here become **weak spots**, just like in bot games.

---

## 5. Game Review (find the turning points)

Click **Game Review** in the top menu, or go to http://localhost:8000/review. Pick any bot game (listed as e.g. "Castle (Stockfish)" or "Castle (Maia)", showing the engine Castle used) or imported Lichess game, or click **Review** next to a game on the Report Card.

The app downloads the full game from Lichess and checks every move with Stockfish (10–20 seconds). You then get:
- **A winning-chances graph** for the whole game, with the key moments marked. Click anywhere on it to jump there.
- **Key Moments:** your blunders and mistakes, missed wins, moments where your opponent erred and you didn't punish it, and "only moves" you found. Only quiet only moves count: captures, recaptures, checks, getting out of check and moves in the middle of an exchange are skipped, because they are usually obvious. The biggest swing is marked as the **Turning Point**.
- **For each moment (always shown first):** your winning chances before and after, what went wrong, and the better move and why.
- **What kind of position it was, and the plan:** each moment is labelled with its position type when it matches a known pattern (isolated queen's pawn, hanging pawns, Carlsbad structure, closed or open centre, kings castled on opposite wings, or the endgame type: pawn, rook, minor-piece, opposite-coloured bishops, queen). You get the **Usual Plan** for that type, the key **imbalances** (bishop pair, outposts, passed pawns, open files, bad bishops, king safety), and the **Engine's Plan**: Stockfish's best line turned into steps (e.g. "pawn break 12.b4, then put the knight on the d5 outpost") instead of a list of moves. If the best play was on one wing and your move on the other, it says so.
- **Slow Slides:** stretches of several moves where your chances leaked away without one big mistake (shaded on the graph). These show the plan you should have followed across those moves, next to the moves you actually played.
- **Show Best Line / Show What Happens After Your Move:** step through either line on the board.

**AI coach (optional, free).** Create a free key at https://aistudio.google.com (Get API Key) and put it in `.env` as `GEMINI_API_KEY="..."`. Then each review also gets:
- **a Coach's Summary** of the game's main lesson;
- for each moment, a **Coach** paragraph under the engine facts: the idea behind the better move, why yours failed, and what in the position should have tipped you off;
- **Ask the Coach:** type a question about the position on the board, e.g. "Why not Nf5?". Stockfish checks the moves you name first, then the coach explains.

Stockfish decides every move and evaluation; the AI only explains them. Any explanation that mentions a move Stockfish didn't show is hidden, and the engine explanation is shown instead. Without a key, everything works with the engine explanations only.

The board shows arrows: green for the best move, red for your move, blue for theirs. Moves make a sound as you step forward (turn it off with **Move Sounds**), and an eval bar beside the board shows who is better. Use the ← → keys to step through the game. Each review is saved, so opening it again is instant. Reviews saved before this version show the position types and plans too; press **Re-Analyse** to also find Slow Slides.

## 5b. Puzzles (your own mistakes)

Click **Puzzles** in the top menu. Every puzzle is a position from one of your games where you made a mistake: find the move you missed.

- **Where they come from:** your Lichess imports (automatically, from now on), and the Game Reviews you open (including games vs Castle). For games you imported before this version, choose how far back (**6 Months**, 1 Year, 2 Years or All) and press **Find Puzzles** once. It runs in the background (about a second per mistake), and you can solve puzzles while it works.
- **Quality checks:** each mistake is re-checked more deeply by Stockfish and kept only if it really cost you (12%+ winning chances) and you still had a good move. Plain recaptures are skipped. Any move as good as the best one (within 3%) counts as correct.
- **Time trouble:** mistakes made with under 15 seconds (or 10% of the starting clock) left are tagged **Time Trouble** and hidden unless you tick **Include Time-Trouble Mistakes**.
- **Two tries** per puzzle. Afterwards you see the best move, its line, what you played in the game, and how the opponent could punish it. **Open the Game** opens that moment on Lichess; **Bad Puzzle — Remove** hides a puzzle for good.
- **Repetition:** solved on the first try → it comes back after 1, 3, 7, 21, then 60 days. Missed → tomorrow. "Learned" counts puzzles solved first try at least 3 times in a row.
- Filter by **phase** (opening, middlegame, endgame) and by **source** (Lichess or games vs Castle).
- **Move Sounds** (tick box under the board): a knock for each move, a chime when you solve it, a low tone for a wrong try. It shares the on/off setting with Game Review.

## 6. Championship (first to 3 wins)

Click **Championship** in the top menu. Choose an opponent style and press **Start Championship**:

| Style | How it plays |
|---|---|
| **Standard** | The most-played master moves: a mainstream opening each game, by the book |
| **Drilled** | Has studied you: aims for the openings and positions you handle worst (your weak spots and weakest Lichess openings), and tests you with a sound sideline nearly every game |
| **Fixed Openings** | Always the one opening you choose, with both colours; normal play once you leave the book |
| **Aggressive** | Gambits and sharp lines; prefers checks, captures and attacks when they cost almost nothing |

The rules:
- First to **3 wins**; draws are recorded but don't count.
- Every game is **30+0**, and **colours alternate**.
- **No in-game coach and no chat commands**: championship games are for serious play.
- The bot's rating keeps adjusting after every game, as usual.
- **Pause any time:** play one game today and the next one next week. Press **Play Next Game** whenever you're ready, or press Rematch on Lichess.
- A game aborted before both sides moved doesn't count for anything.
- Championship games are also saved with your normal bot games, marked "Championship #N, Game X (W-D-L)" on the Report Card, where W-D-L is your record right after that game.
- Records are always shown as **Wins-Draws-Losses** from your side, e.g. **2-1-1**: on the scoreboard, in the Games table (your record after each game), in the Trophy Cabinet and History, and in the Lichess chat.

Win a championship and a trophy goes into your **Trophy Cabinet**. Lost and abandoned championships are listed under History.

## 7. Weak spots

Whenever you play the wrong move in a book position (in a bot game, in the Opening Trainer, or in your imported Lichess games), that position becomes a **weak spot**. The bot and the Opening Trainer then steer you back into those positions. After you get a weak spot right **3 times in a row**, it counts as mastered.

---

## 8. Report card
Click **Report Card** in the top menu, or go to http://localhost:8000/report.

A **Jump To** bar at the top stays in view while you scroll, with links to each section (At a Glance, My Lichess Games; Castle's Summary, By Opening, Weak Spots and Recent Games) and back to the top.

**Your Openings at a Glance** (the dashboard at the top) answers "what should I work on?". It uses your online games (Lichess and Chess.com together) by default; the **Online Games / Lichess / Chess.com / Vs Castle / Everything** buttons switch the source. Pooling both sites is fair here: score vs expected compares each game with its own rating gap.
- **Tiles:** games, your overall score vs expected, accuracy by phase, and weak spots due.
- **Strongest and Weakest** openings as White and as Black, ranked by **score vs expected** (what you scored minus what the rating gaps predicted), so beating weaker players doesn't flatter an opening. Only openings with 10+ games are ranked.
- **Biggest Leaks:** the openings that cost you the most points (how far below expected, times how often you play them). For each: your accuracy per phase compared with your average, the book exit, and a short "where it goes wrong" (opening preparation, a weak phase, or just results). Buttons: **Drill It in Opening Trainer** (opens the trainer with that opening and colour picked), **Puzzles From It** (puzzles from that opening only), **See the Games**, and its due weak spots.
- **Every Ranked Opening:** a bar chart of score vs expected (blue above, orange below). Hover a bar for the numbers; **Show All** lists every ranked opening.
- **Trend:** your score vs expected by month. Hollow points are months with under 10 games.

Click any **table heading** on the page to sort by that column (click again to reverse).

- **Import Lichess Games:** downloads your blitz, rapid and classical games against humans and analyses them. The first import of a few thousand games takes a while. The black window shows progress, and you can keep training meanwhile.
- **Import Chess.com Games** (needs `CHESSCOM_USERNAME` in `.env`): downloads your rated Chess.com games month by month (one request per month, sent one at a time, as Chess.com asks). Chess.com gives no move-by-move analysis, so your own Stockfish analyses every game: accuracy, mistakes and book exit are measured exactly as for Lichess games, openings get the same Lichess names (so "Italian Game" from either site is one opening), and mistakes become puzzles. Chess.com refreshes its data at most every 12 to 24 hours, so a game you just played may only show up the next day. Later imports only fetch new months. Only one import runs at a time.
- **Where a game came from** is always shown: a **Lichess**, **Chess.com** or **Vs Castle** tag on the imported-games list and the Game Review list, and site filters on the Report Card, Game Review and Puzzles.
- **Ratings:** your and your opponents' Chess.com ratings are kept as they are. Lichess and Chess.com ratings are different scales, so **Performance** is shown per site: a Performance line for each above the table, and two columns in it, **Performance (Lichess)** and **Performance (Chess.com)**, each with the number of games behind it in brackets, e.g. "1932 (587)". Score vs expected and accuracy combine both sites.
- **Openings with fewer than 10 games** are hidden; click **View More** under the table to show them (and **Show Less** to hide them again).
- **If games seem to be missing from a Chess.com import:** the message after the import says how many games were downloaded, how many are in your speeds, and how many were left out and why (other speeds such as bullet or daily, unrated games, chess variants, unreadable games). Each import also re-checks any month that wasn't fully imported before, so a run that stopped part-way is finished next time.
- **Per opening**, for your real games (with a White/Black filter) and separately for your bot games, the report shows:

  | Column | What it means |
  |---|---|
  | Performance | The rating you played at in that opening (for your online games: one column per site, games in brackets) |
  | Score vs Expected | Real games only. How much better or worse you scored than the rating gaps predict. For bot games the report shows a plain **Score**, where 50% is par. |
  | Book Exit | When the game left master theory, who left it, and the evaluation right after |
  | Accuracy % | Calculated the same way as Lichess |
- **Bot games** show the score, book exit and accuracy (no mistake/blunder counts: Castle's own errors make them misleading; use Game Review for that).
- **Stockfish / Maia:** bot games from both engines are shown together, each tagged with the engine Castle used. The **All Games / Stockfish / Maia** buttons filter them. Ratings and Performance are always shown per engine, because the two use different scales.
- **Weak Spots:** your current weak spots.
- **Recent Games:** your last 15 bot games (**Show All** lists every one). Click **View** to open a game on Lichess, or **Delete** to remove a game from your records.
- **View All Imported Games** opens a separate table of your Lichess games.

**Small samples:** with only a few games, Score vs Expected and Performance swing a lot from luck. Trust them after about 30 games in an opening.

---

## 8b. Competitor Analysis (scout another player)

Click **Competitor Analysis** in the top menu, or go to http://localhost:8000/competitors.

1. **Create a player:** give them a label and add every account you know is theirs (Lichess and/or Chess.com). Neither site can tell which accounts belong to the same person, so only link accounts you're sure of. Each username is checked as you type: a username that doesn't exist is flagged in red and the player can't be created until you fix it; a closed account (or one closed for fair play / terms-of-service reasons) is flagged in amber but allowed. You can link or unlink accounts later under **Accounts and Settings**.
2. **Quick Scout** (seconds to a few minutes): **all** their games in the chosen speeds, with no engine: moves, results and clocks, plus Lichess's own analysis for games they had analysed there.
3. **Deep Scout** (background, roughly 20 minutes per 1,000 games): **all** their games again, each analysed by your Stockfish. Games already analysed in an earlier Deep Scout are kept, so repeating it only analyses new games; the page shows how many games still need analysing and roughly how long that takes. A Quick Scout never throws away Deep analysis.

The player's page shows:
- **Prep Sheet:** the main findings in plain words, then two boxes, **When You Play White** and **When You Play Black**. Each has:
  - **Best Move Orders** (up to 3): the moves for you to play, given how they usually reply, that lead them into their worst results. A weak opening is only useful if you can get there, so this looks at their actual move choices: your moves are in bold, their replies show how often they play them. Each shows where it lands, how often they go along with the whole line, their expected score vs expected if you play it, what they score when they deviate, **Drill It in Opening Trainer**, and **See Their Games**. As Black, the plans start from their usual first moves ("If They Open 1.e4 (93% of Games)").
  - **Their Weakest Openings Overall** (folded away): weak lines they rarely allow, for reference.
  - **Avoid:** their 3 strongest openings for that colour.
  - Then **Rehearse vs Castle**: Castle plays this player's opening moves, picked by how often they chose each one, then plays normally from the first position they never reached. Rehearsal games are tagged on the Report Card.
- **Their Repertoire:** what they play as White (and their answers to your replies) and how they answer 1.e4, 1.d4 and so on as Black, each with their score vs expected.
- **Openings:** a score-vs-expected chart and a sortable table, with how often they leave the book first.
- **Habits:** losses on time, early resignations, games ending in time trouble, results against higher- and lower-rated players, long games, draw rate.
- **Phases and Calculation** (analysed games): their accuracy and mistakes per phase compared with their opponents in the same games, converting winning positions, saving lost ones, mistakes in time trouble; after a Deep Scout, the **Position Types They Misplay**.
- **See Their Games** (on each move order and opening, and by clicking an opening's name in the Openings table) lists every game of theirs behind it, newest first, with the result and an **Open on Lichess / Open on Chess.com** link to the game itself.
- **Accounts** and **Recent Games**, each tagged Lichess or Chess.com. Ratings stay on each site's own scale; results are compared as score vs expected per game, so both sites can be pooled.

Findings from fewer than 20 games carry a **Low Confidence** tag. In the Openings table, openings with fewer than 8 games are hidden until you click **View More**. Scouting data is kept in `data/scouting.json`, separate from your own games.

---

## 9. How the opening book grows

When you train an opening, the app automatically downloads deeper moves for it from the Lichess masters database in the background, once per opening (up to move 12 by default). After that, everything runs from your local file. Club moves are fetched only when needed and are cached.

You can also deepen an opening by hand:
```
tools\DEEPEN.bat "Scotch Game: Scotch Gambit"
```

---

## 10. Your personal files

Everything personal is kept in the **`data` folder**, plus your `.env` settings file. **Keep them when you update the program**, and don't share them unless you mean to. (If you used an older version, these files are moved into `data` automatically the first time you start the app.)

| File | Contents |
|---|---|
| `.env` | Your token, keys and settings |
| `data/opening_book.json`, `data/opening_book_deepened.json` | Your opening book |
| `data/bot_strength.json` | Castle's Stockfish rating |
| `data/maia_strength.json` | Castle's Maia rating |
| `data/training_log.json` | Bot games and weak spots |
| `data/my_games.json` | Imported Lichess and Chess.com games |
| `data/lichess_db_cache.json` | Saved club moves |
| `data/repertoire.json` | Your saved picks, colour and modes |
| `data/game_reviews.json` | Your saved game reviews |
| `data/tournaments.json` | Your championships and trophies |
| `data/puzzles.json` | Your puzzles and how you did on them |
| `data/scouting.json` | Your scouted players (Competitor Analysis) |

**Automatic backup:** the first time you start the app each day, the `data` folder is copied into `backups\data-YYYY-MM-DD.zip` in the program folder. The last 7 days are kept. To restore, close the app and unzip one of them into `data`. (`BACKUP=off` in `.env` turns this off.)


### Updating to a new version
Close the app, then in PowerShell (change the two paths if yours differ):
```powershell
$new = "$HOME\Downloads\chess-training-bot-full.zip"; $dst = "C:\path\to\chess-training-bot"
$t = "$env:TEMP\ctb"; Remove-Item $t -Recurse -Force -EA 0; Expand-Archive $new $t
foreach ($d in "chess_trainer","tests","tools","frontend","engines\stockfish") { robocopy "$t\chess-training-bot\$d" "$dst\$d" /MIR /XD node_modules }
robocopy "$t\chess-training-bot" $dst /E /XD chess_trainer tests tools frontend engines
```
The first line makes the code folders exact copies (old files removed); the second copies the remaining top-level files without deleting anything, so `.env`, `.venv`, `data`, `backups` and Maia in `engines` are untouched.

### Advanced settings
Add any of these to `.env` only if you want to change the default.

| Setting | Default | What it does |
|---|---|---|
| `STOCKFISH_PATH` | Found automatically | Path to a different Stockfish |
| `LICHESS_BOT_NAME` | Read from your token | The bot account's name on Lichess |
| `BOT_DISPLAY_NAME` | `Castle` | The bot's name in the app, chat messages and game records |
| `COACH` | on | `off` = never post coach messages (the Setup page's In-Game Coach box does this per game) |
| `COACH_EMOJI` | on | `off` if symbols show as boxes in the Lichess chat |
| `DRILL_MOVES` | 12 | Drill Mode ends the game at this move |
| `DRAW_ACCEPT_CP` / `DRAW_ACCEPT_LEVEL_MOVES` | 50 / 5 | The bot accepts your draw offer in an endgame within ±0.5 that has stayed level this many moves |
| `DRAW_ACCEPT_LOSING_CP` | -300 | ...or when it is this far behind (centipawns) |
| `RESIGN` / `RESIGN_CP` / `RESIGN_MOVES` | on / -1000 / 3 | The bot resigns at this eval (centipawns, -1000 = -10) held for this many moves; `off` = never resigns |
| `TOURNAMENT_WINS` / `TOURNAMENT_CLOCK_MINUTES` / `TOURNAMENT_CLOCK_INCREMENT` | 3 / 30 / 0 | Championship format: wins needed and time control |
| `DRAW_OFFER_MOVES` / `DRAW_OFFER_CP` | 10 / 25 | The bot offers a draw after this many level endgame moves (within ±0.25) |
| `DRAW_QUIET_MOVES` / `DRAW_OFFER_GAP` | 10 / 20 | ...only after this many moves without a capture or pawn move, and waits this long after you decline |
| `SIDELINE_CHANCE` | 0.12 | Bot games: chance per book move of a sideline (Sideline Mode) |
| `DRILL_SIDELINE_CHANCE` | 0.25 | Opening Trainer: same, per opponent move |
| `WEAK_SPOT_STEER` | 0.75 | Bot games: how often the bot steers to your weak spots |
| `DRILL_WEAK_SPOT_STEER` | 0.30 | Opening Trainer: same |
| `WEAK_SPOT_MASTERED` | 3 | Correct answers in a row to master a weak spot |
| `BOOK_MAX_PLY` | 24 | How many half-moves the bot plays from the book |
| `BOOK_VARIETY` | 0.5 | 0 = master frequencies, 1 = all book moves equally likely |
| `AUTO_DEEPEN` | on | Extend the openings you train automatically |
| `IMPORT_MAX` | 0 | How many games to import (0 = all) |
| `IMPORT_WORKERS` / `IMPORT_ANALYSIS_TIME` | 3 / 0.05 | Speed vs accuracy of analysing imported games (also Deep Scout) |
| `SCOUT_QUICK_GAMES` | 0 (all) | Competitor Analysis: optional cap on games per account in a Quick Scout |
| `SCOUT_DEEP_MONTHS` / `SCOUT_DEEP_MAX` | 0 / 0 (all) | Deep Scout: optional limits, months back and most games per account |
| `PUZZLES` / `PUZZLE_VERIFY_TIME` | on / 0.8 | `off` = imports don't make puzzles; seconds of Stockfish per puzzle check |
| `BACKUP` | on | `off` = no daily backup of the `data` folder |
| `MAIA_MODEL` | 23m | Maia-3 model size: `5m`, `23m` or `79m` |
| `MAIA_UCI_PATH` | Found automatically | Only if Maia-3 is installed somewhere other than `engines\maia3-env` |
| `LICHESS_DB_SPEEDS` | blitz,rapid | Club moves: which game speeds |
| `REVIEW_SWEEP_TIME` / `REVIEW_DEEP_TIME` | 0.08 / 0.8 | Game Review: Stockfish seconds per position / per key moment |
| `GEMINI_MODEL` / `GEMINI_LITE_MODEL` | gemini-flash-latest / gemini-flash-lite-latest | AI coach models |
| `COACH_LLM` | on | `off` = no AI coach even with a key |

**Tidy an old `.env`:** run `.venv\Scripts\python.exe tools\tidy_env.py` once. It keeps your values, removes settings that are just the default or no longer used, and saves your old file as `.env.bak`.

---

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| "Virtual env not found" when launching | Do Step 1 of the setup. |
| Error 400 / "not a bot account" | The bot account wasn't upgraded. Repeat Step 2 using the token itself (starting with `lip_`), not the token's name. |
| The challenge never arrives | Check that `LICHESS_USERNAME` is your normal account, and that the black window is still open. |
| The bot doesn't move | Look for error lines in the black window. If Stockfish isn't found, set `STOCKFISH_PATH` in `.env`. |
| Chat symbols show as boxes | Add `COACH_EMOJI="off"` to `.env`. |
| AI coach always says unavailable | Run `.venv\Scripts\python.exe tools\check_gemini.py`. It tests your key and each model and shows Google's exact answer. |
| Prep Priorities is empty | Import your games on the Report page, then click **Add Move Data**. |

---

## Credits

Built on the original chess-training-bot project (see `LICENSE`). Uses [Stockfish](https://stockfishchess.org) (GPL, in `engines/stockfish/`), [python-chess](https://python-chess.readthedocs.io), [berserk](https://github.com/lichess-org/berserk) and the Lichess API. Chess pieces: the Cburnett set by Colin M.L. Burnett (see `chess_trainer/web/static/pieces/README.txt`).

For developers and AI assistants, see **CLAUDE.md** for how the code is organised.
