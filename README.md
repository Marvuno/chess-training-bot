# Castle — Chess Training Bot

A personal trainer for your opening repertoire. You pick the openings you want to practise. Then:

- **Castle**, a Lichess bot, challenges you and plays those openings at a strength that matches yours.
- A **chat coach** explains your mistakes during the game.
- **Opening Practice** in your browser gives you a short daily plan and drills the moves until you know them.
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

Each engine keeps **its own rating**, shown at the top right of the Play page (hover for the "±"). Openings, Opening Practice, Game Review, Puzzles, draws and resigning always use Stockfish.

**How the ratings move:** the same way Lichess ratings do (Glicko-2, with Lichess's settings). Castle also tracks how sure it is of your level (the "±"). While it's unsure, each result moves the rating a lot; as you keep playing the steps shrink, to about ±6–9 per game. After a break the ± grows again, so it re-adapts faster. As on Lichess, a win with Black counts slightly more than a win with White, and a draw barely moves it.

### Optional: Maia-3 (human-like engine)
[Maia-3](https://github.com/CSSLab/maia3) is a free engine from the University of Toronto, trained on Lichess games to play like humans at a chosen rating (600–2600). It is **not part of this project**: it's a separate download under its own licence (AGPL-3.0), and the bot works without it (the Maia option is then greyed out). It needs about 1 GB of disk space (mostly PyTorch). Install it once:

1. Double-click **`tools\SETUP_MAIA.bat`**. It needs Python 3.10+ (`py -0` lists yours) and Git (or download the ZIP from the Maia-3 page and unzip it as `engines\maia3-src` first).
2. It creates `engines\maia3-env` (Maia's own Python, so your bot's setup isn't touched), installs Maia-3 from `engines\maia3-src`, and downloads the model. (An earlier install in `maia3-env` in the project folder itself still works.)
3. Restart the app: the Play page shows **Maia-3** with its rating, and Maia becomes selectable.

`maia3-env` and `maia3-src` are listed in `.gitignore`, so they are never uploaded to GitHub. Settings: `MAIA_MODEL` (`23m` default; `5m` lighter, `79m` most human-like).

## 4. Opening Practice (memorise lines)

Click **Opening Practice** in the top menu, or go to http://localhost:8000/drill.

**Today's Opening Practice** (at the top) is a session of about 15 minutes, built from your games:
1. **Clear Your Weak Spots** in the opening with the most weak spots due. **Start** opens the drill with that opening and colour, and turns on **Weak-Spot Focus**: the opponent heads for the positions you got wrong almost every move (instead of now and then).
2. **Drill Your Biggest Leak:** the variation of the opening that costs you the most points vs expected (from the Report Card).
3. **Solve Puzzles From Your Own Mistakes** (opens the Puzzles page), if any are due or new.

Steps you've started get a tick for the rest of the day. **If You Have More Time** suggests a game vs Castle in your leak opening and reviewing your latest loss. **This Week** shows weak spots fixed this week, still due, and fixed in total. Change the length with `PRACTICE_MINUTES` in `.env`.

To drill any line yourself:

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

The app downloads the full game and checks every move with Stockfish (20–60 seconds). The review works like Chess.com's, built around a large board:
- **Every move, yours and your opponent's, gets one label**, drawn as a small badge on the corner of the piece that moved: Book, Best (star), Great (!: the only good move, found), Brilliant (!!: the best move, and it gives up a piece), Inaccuracy (?!), Mistake (?), Miss (x: you were winning, or they had just erred, and you let it go), Blunder (??). A move only ever gets one of these. Two extra badges can sit next to it: **Time Trouble** (played with under 10% of the clock or 15 s) and **Slow Slide** (part of a slow leak, see below). Moves that are fine but not the engine's top choice get no label.
- **A green arrow** on the board shows the best move whenever the move played wasn't good enough.
- **The whole review fits on one screen**, in three columns (on smaller screens the left column moves under the others):
  - **Middle:** the board, both players' names, ratings and clocks above and below it, and the move buttons right under it, which never move: ⏮ ◀ ▶ ⏭, ▲ (previous key moment) and **Next Key Moment** ▼ (jumps to the next labelled mistake, miss, brilliant or great move). While a line is shown, ◀ ▶ step through the line and **Back to Game** returns.
  - **Right:** the current move with its label and a short explanation (**Position Type**, **Engine Plan**, **Better** move with its line, and the coach's or engine's explanation), the buttons **Show Best Line** / **Show Best Move** / **Show What Happens** (they play the line on the board; its moves appear here and can be clicked), **More Detail** for the full facts, and the move list with the badges, which scrolls by itself.
  - **Left:** the opening and result, both players' **Accuracy** and a count of each label, the winning-chances graph (labelled moves marked in their colour; click to jump), the coach's summary and Ask About This Position, and **Re-Analyse**.
- **Link to a move:** add `#ply=34` to the review's address to open it at that move.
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

Moves make a sound as you step forward (turn it off with **Move Sounds**), and an eval bar beside the board shows who is better. Keys: ← → step through the game, ↑ ↓ jump between key moments, Home / End go to the start / end, Esc leaves a line. Each review is saved, so opening it again is instant. **Reviews saved before the move labels existed are re-analysed automatically the first time you open them** (about a minute each).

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
| **Aggressive** | Gambits and sharp lines, and sets traps. Each move it first picks its normal move, then checks sharper tries (checks, captures, sacrifices, attacks on your king). It plays a trap when, given how you're likely to reply, the trap does better on average, even if it's objectively a little worse (up to about 1.5 pawns). It never plays a move much better than its normal one, so it's the same strength as the other styles, just trickier. With Maia installed it guesses your replies with Maia at your rating; without Maia it heads for positions where only one or two of your moves hold. |

The rules:
- First to **3 wins**; draws are recorded but don't count.
- Every game is **30+0**, and **colours alternate**.
- **No in-game coach and no chat commands**: championship games are for serious play.
- **The bot plays a little above its rating** in championship games: +50 by default (`TOURNAMENT_LEVEL_UP` in `.env`), for both Stockfish and Maia. Its rating still adjusts fairly after every game, because each result is scored against the level it actually played at.
- **Pause any time:** play one game today and the next one next week. Press **Play Next Game** whenever you're ready, or press Rematch on Lichess.
- A game aborted before both sides moved doesn't count for anything.
- Championship games are also saved with your normal bot games, marked "Championship #N, Game X (W-D-L)" on the Report Card, where W-D-L is your record right after that game.
- Records are always shown as **Wins-Draws-Losses** from your side, e.g. **2-1-1**: on the scoreboard, in the Games table (your record after each game), in the Trophy Cabinet and History, and in the Lichess chat.

Win a championship and a trophy goes into your **Trophy Cabinet**. Lost and abandoned championships are listed under History.

## 7. Weak spots

Whenever you play the wrong move in a book position (in a bot game, in Opening Practice, or in your imported Lichess games), that position becomes a **weak spot**. The bot and Opening Practice then steer you back into those positions. After you get a weak spot right **3 times in a row**, it counts as mastered.

---

## 8. Report card
Click **Report Card** in the top menu, or go to http://localhost:8000/report.

The Report Card is like a teacher's report: it tells you where you stand and what your weak spots are. Practising happens in **Opening Practice**.

**Filters** (top of the page) apply to every section:
- **Games:** All Games, Real Games (Lichess + Chess.com), Lichess, Chess.com, or Vs Castle. Pooling is fair: score vs expected compares each game with its own rating gap.
- **You Play** (Both / White / Black), **Period** (All Time, Last 12 Months, 90 Days, 30 Days) and **Speed** (bullet / blitz / rapid / classical).

**Catch Up Older Games (one time):** games imported before this version lack the eval after every move, the clock times and how each game ended. A box at the top offers **Catch Up Older Games**: it downloads them again (Lichess: one request; Chess.com: one request per month) and adds those details. Lichess games with Lichess's own analysis are quick; the rest are analysed by your Stockfish in the background (the box estimates how long; about 45 minutes for a few thousand games). It saves as it goes, so you can close the app and run it again later. New imports store the details automatically. The sections below that need them only use games that have them.

**Skills vs Your Peers** (like Lichess Tutor): one card per speed (with 30+ games). Peers = your opponents in the same games, rated within 100 of you (`PEER_GAP`), measured exactly the same way as you.
- **Gameplay:** **Accuracy**; **Opening Preparation** (the eval after move 12 from your side, so who comes out of the opening better); **Tactical Awareness** (after the other side's mistake, how often the reply kept the advantage); **Blunder Rate** (blunders per 100 moves, lower is better); **Hard Positions** (mistakes per game in positions where only one or two moves held, lower is better, needs the catch-up); **Conversion** (when clearly winning, +2 or better, how often you won); **Resourcefulness** (when clearly losing, −2 or worse, how often you didn't lose).
- **Time:** **Speed** (seconds per move; neutral, neither good nor bad), **Flagging Skills** (of games decided on time, how many you won) and **Clock Time Usage** (how often you got under 10% of your clock while still level or better; lower is better).
- Each bar has 7 segments. 4 = about the same as your peers. It fills further (blue) or less (orange) only when the gap is bigger than luck alone would explain: the gap is measured in "margins" (how much it could move by chance with that many games). Under 30 cases shows no bar. Hover a bar for the numbers.

**Your Openings at a Glance:**
- **Tiles:** games, overall score vs expected, accuracy by phase, weak spots due, and **Last 30 Days** (score vs expected in the last 30 days compared with before: Improving, Slipping or About the Same).
- **Strongest and Weakest** openings as White and as Black, ranked by **score vs expected** (what you scored minus what the rating gaps predicted). Only openings with 10+ games are ranked.
- **Biggest Leaks:** the openings that cost you the most points. Each one shows accuracy by phase against your average, two small tables comparing this opening with your usual numbers as that colour (Opening: book exit move, how often you leave the book first, eval at book exit, eval after move 12, clock left at move 15; Rest of the Game: blunders per 100 moves, mistakes per game, Won From +2, Held From −2; blue = better than usual, orange = worse), the last 30 days, a small board with the most common position in it, its worst variation, See the Games, weak spots due, and Practise in Opening Practice.
- **Are You Improving? Since Your First Game:** every month since your first game. Accuracy and mistakes per game are rolling 12-month averages (each point covers the 12 months up to it, so one odd month can't swing the line). This section ignores the Period filter; the other filters still apply. Score vs expected isn't charted over time: as you improve your rating rises, and so does what's expected, so it always drifts back to zero.

**Where Your Games Are Decided:** two bars. **Where Your Wins Go Right** and **Where Your Losses Go Wrong** split your wins and losses by the phase of the move after which your eval last crossed into clearly winning (+2) or clearly losing (−2). Never Clearly Ahead / Behind = decided on the clock, by resignation in a level position, or a slow slide. (Before the catch-up, losses use the older rule: clearly worse after move 12, else the first phase with a mistake.)

**You vs Your Opponents by Phase:** your accuracy and mistakes per game in the opening, middlegame and endgame next to your opponents' in the same games.

**Why Your Mistakes Happen:** every mistake or blunder gets one cause, checked in this order: **Time Trouble** (under 10% of your clock or under 20 seconds), **Missed Their Mistake** (it came straight after theirs), **Hard Position** (only one or two moves held, checked by Stockfish), **Rushed** (under 2 seconds, or far quicker than your usual pace, in a position that wasn't forced), **Long Think, Still Wrong** (three times your usual time or more), **Relaxed When Winning** (+2 or better), **Already Worse** (−1 or below) and **Normal Situation**. For each cause you see its share of your mistakes, how many you make per game next to your opponents, and links to three recent examples in Game Review. A short tip covers your most common cause and the one that stands out most against your opponents. It also says how often a mistake left a piece hanging, and how often that piece was already under attack (a threat you didn't deal with). This needs the catch-up (it re-downloads your games for the full move list and runs a quick Stockfish check on the mistake positions only).

**Thrown Games:** games where you reached +3 and didn't win, newest first, each linked to Game Review at your costliest move after that.

**Quick Moves vs Slow Moves:** mistakes per 100 moves for quick moves (under 2 seconds) and moves you thought about, yours next to your opponents'. Quick moves always go wrong less often than slow ones (they're mostly easy moves), so the verdict compares you with your opponents, not the two rows with each other. **Clock Left at Move 15:** your share of the clock left vs your opponents', and the openings where you spend the most extra time.

**Playing Habits:** score vs expected after a win / draw / loss, by game number in a sitting (games under 30 minutes apart), and against stronger / similar / weaker players. A habit is only called out when the gap is bigger than luck.

**Endgames:** two tables, from your side, based on what was on the board when the endgame started. **By the Pieces Left:** King and Pawns, Rook vs Rook, Two Rooks Each, Knight vs Knight, Same- or Opposite-Coloured Bishops, Queen vs Queen, Your Knight vs Their Bishop (and the reverse), Rook + Knight vs Rook + Bishop (and the reverse), Rooks and Minor Pieces, Two Minor Pieces Each, Queens and Other Pieces, and Unequal Pieces (you're ahead, behind, or equal in value). **By Material Balance:** Up a Piece or the Exchange, Two Pawns Up or More, One Pawn Up, Level Material, One Pawn Down, Two Pawns Down or More, Down a Piece or the Exchange. Each row shows games, **You Scored** (a win counts 100%, a draw 50%, a loss 0%), **Engine Expected** (the score the engine's eval at the start of the endgame predicts, with Lichess's formula), the **Difference** (above zero means you played those endgames better than the position suggested), **Won From +2** (you started clearly winning: how often you won) and **Held From −2** (you started clearly losing: how often you drew or won). Hover over an endgame or a heading for what it means. Score vs expected isn't used here: it's based on ratings before the game, so being a piece up would always look good. The finer breakdown needs the catch-up.

**All Openings:** one table for the filtered games. Columns: You Play, Games, Score vs Expected, Points vs Expected, Eval After Opening, Book Exit, Accuracy, Weak Spots Due. Tick **More Columns** for W/D/L, Performance (Lichess) and (Chess.com), mistakes per game, **Won From +2** and **Held From −2** (hover for the number of games) — remembered next time. All columns fit on screen without scrolling.
- Click **▸** to open an opening's **variations** (each with 3+ games; the rest are grouped as Other Lines). Sorting keeps variations under their opening.
- Openings with fewer than 10 games are hidden until you click **View More**.
- **Ratings:** Lichess and Chess.com are different scales, so Performance is shown per site, with the number of games in brackets, e.g. "1932 (587)".
- **Eval** is from your side: negative means you were worse.

**Weak Spots:** grouped by opening and colour. Each spot shows a small board, the move you played, the book move, how often you missed it and when you last saw it. Groups show how many are due and how many you've fixed.

**Recent Games:** all sources in one list, newest first, each with its source tag. Bot games also show the championship, rehearsal, drill and sideline tags and a **Delete** button. **Show All** lists every game.

**Importing:** **Import Lichess Games** and **Import Chess.com Games** (needs `CHESSCOM_USERNAME` in `.env`) are at the top.
- Lichess: your blitz, rapid and classical games against humans. The first import of a few thousand games takes a while; the black window shows progress.
- Chess.com: rated games month by month (one request per month, one at a time). Your own Stockfish analyses every game the same way as Lichess games, openings get the same Lichess names, and mistakes become puzzles. Chess.com refreshes its data at most every 12 to 24 hours. Later imports only fetch new months, and any month not fully imported is re-checked. The message after an import says how many games were left out and why (other speeds, unrated games, variants).
- Only one import runs at a time. **View All Imported Games** opens a table of your imported games.

Click any **table heading** to sort by that column (click again to reverse).

**Small samples:** with only a few games, Score vs Expected and Performance swing a lot from luck. Trust them after about 30 games in an opening.

---

## 8b. Competitor Analysis (scout another player)

Click **Competitor Analysis** in the top menu, or go to http://localhost:8000/competitors.

1. **Create a player:** give them a label and add every account you know is theirs (Lichess and/or Chess.com). Neither site can tell which accounts belong to the same person, so only link accounts you're sure of. Each username is checked as you type: a username that doesn't exist is flagged in red and the player can't be created until you fix it; a closed account (or one closed for fair play / terms-of-service reasons) is flagged in amber but allowed. You can link or unlink accounts later under **Accounts and Settings**.
2. **Quick Scout** (seconds to a few minutes): **all** their games in the chosen speeds, with no engine: moves, results and clocks, plus Lichess's own analysis for games they had analysed there.
3. **Deep Scout** (background, roughly 20 minutes per 1,000 games): **all** their games again, each analysed by your Stockfish. Games already analysed in an earlier Deep Scout are kept, so repeating it only analyses new games; the page shows how many games still need analysing and roughly how long that takes. A Quick Scout never throws away Deep analysis.

The player's page shows:
- **Prep Sheet:** the main findings in plain words, then two boxes, **When You Play White** and **When You Play Black**. Each has:
  - **Best Move Orders** (up to 3): the moves for you to play, given how they usually reply, that lead them into their worst results. A weak opening is only useful if you can get there, so this looks at their actual move choices: your moves are in bold, their replies show how often they play them. Each shows where it lands, how often they go along with the whole line, their expected score vs expected if you play it, what they score when they deviate, **Drill It in Opening Practice**, and **See Their Games**. As Black, the plans start from their usual first moves ("If They Open 1.e4 (93% of Games)").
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

## 8c. Telegram Menu (use the bot from your phone)
While the app is running on your PC, you can control it from Telegram with buttons.

**Set up (once):**
1. In Telegram, message **@BotFather**, send `/newbot`, and follow the steps. It gives you a token.
2. Add it to `.env`: `TELEGRAM_TOKEN="..."`. Restart `LAUNCH.bat`.
3. Send any message to your new bot. It replies with your chat ID (only until you set it).
4. Add `TELEGRAM_CHAT_ID="..."` to `.env` and restart `LAUNCH.bat`. From now on the bot answers only you.

**Use it:** send `/menu`.

| Button | What it does |
|---|---|
| ♟ Play a Game | Pick Stockfish or Maia, then your colour. The bot sends the Lichess challenge and a link to accept it. |
| 🏆 Championship | Score and next colour. Play Next Game, Start a New One (style and opponent), or Abandon. Fixed Openings can only be started on the web page. |
| ⬇ Import Games | Import Lichess or Chess.com games, or catch up older games. It messages you when it's done. |
| 👥 Competitor Analysis | Pick a scouted player. For each colour you play: their weakest opening, and the best move order to steer them into it (how often they go along, and how they score there). |

Nothing needs to be reachable from the internet: the app asks Telegram for new button presses. It only works while the app is running.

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
| `TOURNAMENT_LEVEL_UP` | 50 | Championship: the bot plays this many points above its rating |
| `AGGRESSIVE_RISK` / `AGGRESSIVE_THINK` | 150 / 1.5 | Aggressive style: how many centipawns a trap may cost vs its normal move; seconds spent checking traps per move |
| `DRAW_OFFER_MOVES` / `DRAW_OFFER_CP` | 10 / 25 | The bot offers a draw after this many level endgame moves (within ±0.25) |
| `DRAW_QUIET_MOVES` / `DRAW_OFFER_GAP` | 10 / 20 | ...only after this many moves without a capture or pawn move, and waits this long after you decline |
| `SIDELINE_CHANCE` | 0.12 | Bot games: chance per book move of a sideline (Sideline Mode) |
| `DRILL_SIDELINE_CHANCE` | 0.25 | Opening Practice: same, per opponent move |
| `WEAK_SPOT_STEER` | 0.75 | Bot games: how often the bot steers to your weak spots |
| `DRILL_WEAK_SPOT_STEER` | 0.30 | Opening Practice: same (Weak-Spot Focus uses 0.9) |
| `PRACTICE_MINUTES` | 15 | Length of Today's Opening Practice |
| `MISTAKE_CHECK_TIME` | 0.1 | Seconds Stockfish spends on each mistake position (to spot Hard Positions) |
| `TELEGRAM_TOKEN` / `TELEGRAM_CHAT_ID` | (none) | Telegram menu: your bot's token and your own chat ID (see 8c) |
| `PEER_GAP` | 100 | Skills vs Your Peers: opponents within this many rating points count as peers |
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

Built on the original chess-training-bot project (see `LICENSE`). Uses [Stockfish](https://stockfishchess.org) (GPL, in `engines/stockfish/`), [python-chess](https://python-chess.readthedocs.io), [berserk](https://github.com/lichess-org/berserk) and the Lichess API. Chess pieces: the Fresca set by sadsnake1, as used on Lichess, under CC BY-NC-SA 4.0 (non-commercial use only; see `chess_trainer/web/static/pieces/README.txt`). Board colours follow Lichess's "wood" board.

For developers and AI assistants, see **CLAUDE.md** for how the code is organised.
