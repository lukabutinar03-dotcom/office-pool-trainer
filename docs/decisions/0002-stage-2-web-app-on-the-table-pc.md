# 0002 Stage 2: the table screen as a web app, with phones as remotes
Status: accepted
Date: 2026-12-02

**Implementation status.** Stage 2 includes the web screen, phone remote, games, ball tracking and replay
trails. The leaderboard and scheduled database backups below are still planned. See the
[README](../../README.md#what-were-building) for the current roadmap and
[shot detection](../shot-detection.md) for the current detector and replay settings.

## Context
Stage 2 adds games with a score, automatic replays with ball trails, and a leaderboard. Drills come in
[Stage 3](#stage-3-drills-and-shot-stats). To build Stage 2, we need:

- **the table screen as the app**: it opens on the mini PC by itself and shows everything (menus, players,
  the game, the score, replays, leaderboard). A **phone is just a remote** for it: buttons to press and a
  keyboard for typing names;
- **games with a score**: *Start game*, choose the players, keep the score and the fouls while playing,
  *End game*; the results feed stats such as ball difference and fouls per game;
- **a replay of every shot, by itself**: the screen shows the live table, and after each shot it plays that
  shot back, then returns to live. Stage 1 shows the whole table on a fixed 10 s delay instead, which means
  watching everything late, aiming and walking around included;
- **a leaderboard** on the screen;
- results that **survive** deploys, restarts and power cuts.

Constraints:

- One Windows mini PC (Ryzen 7 7730U, 16 GB) runs everything. Phones are on the office Wi-Fi and reach the PC
  over it. Nothing depends on the internet.
- The repo is public. Players' names and results must never end up in git.
- Every merge to `main` replaces the app folder and restarts the app (0001).
- Today the screen is an OpenCV window drawn by `replay/screen.py`. OpenCV only has its built-in Hershey fonts,
  which are ASCII-only, so names like *Jakša* cannot be drawn correctly. Building a scoreboard, menus and
  layout from `cv2.putText` and rectangles would also be slow work.
- The team knows Python. We prefer few, well-known dependencies and no front-end build step.

## Decision
**One Python web app on the table PC. The table screen is the app; phones are remotes for it.**

1. **Server:** FastAPI on uvicorn, listening on the office network (port 8000). It runs the camera feeds
   (`Feed` and the frame buffer are reused), shot detection and the game logic in one process. One scheduled
   task starts it at logon, as the replay app is started today.
2. **Table screen (the app):** a web page (`/screen`) that the same task opens full screen in Microsoft Edge
   kiosk mode, so the PC boots straight into it. It shows everything: the menus, the player lists, the game
   and its score, the replays and the leaderboard. When no game is running it shows the live table.
   Pictures reach the page as MJPEG streams (an `<img>` whose source never ends). The buffer already holds
   every frame as a JPEG (`--jpeg-quality`), so frames are streamed with no re-encoding. Layout and text are
   HTML and CSS, so every name shows correctly. A keyboard plugged into the PC works too.
3. **Phone (the remote):** a mobile page (`/`), opened from a QR code on the screen. It shows only the buttons
   for what the screen is showing right now, nothing else: on the home screen *Start game* and
   *Leaderboard*; while choosing players a button per name and *Add player*, which opens a text box (the
   phone's keyboard is the easy way to type names); during a game the score buttons (point 5), *Undo*,
   *Replay last shot*, *Skip* and *End game*. Any number of phones can be remotes at once.
4. **One state, two views:** what the app is doing (home, choosing players, playing, leaderboard) is a small
   state machine on the server, in plain Python. Remote buttons send actions to it. The table screen
   polls for status, and the phones keep a request open for new state. This keeps them in step and lets
   us test the whole flow without a browser.

   **Several phones, one game: no tap counts twice, none acts on something its player did not see.**
   - The state has a **version** number that goes up with every change, and every view shows the version it
     was drawn from.
   - Each tap on a remote gets a **command id**, made by the phone when the button is pressed and sent again
     unchanged if the phone retries (for example after a Wi-Fi hiccup). The server stores the id with the
     change it made (a unique column in the database), so a repeated id changes nothing and gets the same
     answer as the first time.
   - Each command also carries the **version the phone was showing**. Commands that act on what the player saw
     (*End game*, choosing the winner, *Undo*, choosing players, *Start game*) are refused if the state has
     moved on since: the server answers *conflict* with the current state, the phone redraws, and the player
     taps again if it still makes sense. So of two phones tapping *End game* at once, only the first ends the
     game.
   - *Potted* and *Foul* only need the game to be still running, so two people scoring for different players
     at the same moment both count; the command id still stops a retry from counting twice.
   - *Undo* names the exact tap it takes back (the remote shows the last tap: who, what, which player). It
     never removes a newer tap the player has not seen, and undoing a tap twice does nothing the second time.
   - The server handles one command at a time, and each command's changes are saved in one database
     transaction, so a half-applied command cannot happen.

   *Changed on 3 December 2026, with the score (step 4):* *Undo* is not checked against the version after all.
   Since 0003 every detected shot moves the version on (it can pass the turn), so at the table an *Undo* would
   often be refused for nothing. Naming the exact tap already does what the check was for: it takes back the tap
   the player saw, never a newer one, and a tap taken back twice changes nothing the second time. The second tap
   on a foul (its kind, its penalty) names its tap in the same way. *Swap turn* stays checked against the version.

   The tests for the games and the score cover exactly these cases: a retried *Potted* or *Foul* counts once;
   two *End game* taps end the game once; an *End game* or *Swap turn* sent from an out-of-date view is refused;
   *Undo* after someone else's newer tap removes the tap that was shown, not the newer one; two phones scoring
   for different players at once both count.
5. **Games and score:** *Start game*, choose the game (8-ball, 9-ball, snooker) and the players. The screen
   shows the players, the score and the live table. The score is kept with the remote:
   - **8-ball and 9-ball:** per player, *Potted* (one ball) and *Foul*.
   - **Snooker:** per player, the ball potted (red, or a colour, which gives the points) and *Foul* with its
     penalty (4 to 7 points).
   - A foul can be given its kind with a second tap (cue ball potted, no rail, wrong ball first, double hit,
     other), or left as a plain foul. This is the start of the foul board (#15).
   - *Undo* takes back the last tap, which the remote shows, whoever made it (see point 4).

   *End game* asks who won, with the leader already selected. Each game is saved with its players, winner,
   balls potted (or points) per player, fouls per player and kind, and how long it took.
6. **Shot-triggered replay:** the app keeps the last 20 s of every camera in memory and finds the balls on
   the table camera's picture. A shot is *balls moving, then no ball moving again* (default: none for 1.5 s).
   When a shot ends, the screen plays it back once at normal speed, with the stroke camera beside it over the
   same seconds, then returns to live. The current clip defaults to 1 s before the first movement and
   0.5 s after the last movement, capped at 8 s. The detector compares each frame with the calibrated
   empty table to find balls. See [shot detection](../shot-detection.md#how-it-works) for the detector
   and timing options.

   *Changed on 3 December 2026, after testing at the table:* this point first watched the picture for motion
   (the share of pixels that changed). At the table, people walking around it, leaning over it and moving
   their cue were motion too: one round of play was 36 s of motion without a break, too long to be a shot,
   so nothing was replayed. Watching only the balls ignores
   all of that, so ball finding moved forward from stage 3. Pots, fouls and scoring from ball tracking stay in
   stage 3. *Replay last shot* and
   *Skip* on the remote cover detection mistakes. The fixed-delay replay from stage 1 remains as an option.
7. **Leaderboard:** games played, games won and win rate, **ball difference** (balls a player potted minus
   balls their opponents potted, added up over their games; points in snooker), and fouls per game. It covers
   all time; weekly or monthly views can come later if people want them.
8. **Storage:** SQLite through Python's built-in `sqlite3`, no ORM. The database file lives in
   `C:\apps\office-pool-trainer\data\`, outside the folder a deploy replaces. Changes to the database layout are
   numbered SQL scripts that the app applies at start-up. The database runs in WAL mode, so the screen can read
   while a phone writes.

   **Planned backups use consistent snapshots.** Once a day the app would write a backup with SQLite's own backup function
   (`sqlite3.Connection.backup()`) into a new file in `data\backups\`, while it keeps running. It never copies
   the database file itself: in WAL mode, recent results may still sit in the separate `-wal` file, and a
   plain file copy can miss them or catch a half-written page. Each new backup is checked with
   `PRAGMA integrity_check` before older ones are deleted (the last 14 are kept). A **restore test** saves
   games, makes a backup, restores it into a fresh database, and checks every game, score and foul came back.
   Restoring by hand is documented: stop the app, put the backup file in place of the database, start the app.
9. **Players** are added with the remote, by their real name, which is what the screen shows. No logins: this
   is an office table, and anyone on the office network can start games and keep score. Names live only in
   the database on the PC.
10. **Front end:** plain HTML, CSS and JavaScript served by the app. No npm and no build step.

New dependencies: `fastapi` and `uvicorn` (runtime), `httpx` (tests, for FastAPI's test client).

### How we get there (one small PR each)
1. *(Done: #22, controls bar #25.)* Web server plus `/screen` with the same picture as today (replay, live inset, stroke camera), and the task
   starts Edge in kiosk mode. `replay.py` stays as a fallback until the web screen is proven at the table.
2. *(Done: #26.)* Shot detection and the automatic replay on the screen. The `test` camera gets shots (the ball moves, then
   stops) so this can be tried without the table, and the thresholds get tuned on clips filmed at the table.
3. *(Done: #29.)* The remote and games: the state machine, the home and player screens, the remote page with its QR code,
   the database and players, *Start game*, *End game* with the winner, *Replay last shot* and *Skip*. Versions
   and command ids are in from the start, with the tests for retries and out-of-date views (point 4).
4. *(Done: #30, snooker points included.)* The score: *Potted*, *Foul* (with its kind) and *Undo* on the remote, the score on the screen, and the
   score saved with each game, with the retry, conflict and *Undo* tests from point 4. Snooker points come in
   their own PR if this one gets big.
5. The leaderboard: wins, win rate, ball difference and fouls per game.
6. Daily backup with `Connection.backup()`, the integrity check and the restore test, and an export of
   results (CSV).
7. Remove `replay.py` and the OpenCV screen code once nobody misses them.

### Stage 3: drills and shot stats
Build on Stage 2 ball tracking to score position drills automatically and collect shot stats such as potting
percentage by distance. The original drill-library proposal included *Made* and *Missed* on the remote
and one TOML file per drill in the repo. Which drills come first and how their definitions are stored are
implementation decisions for Stage 3. Using the standard-library `tomllib` would require Python 3.11 or newer.

## Alternatives considered
- **Keep the OpenCV window and draw stage 2 into it**, with a separate small web server only for the phones.
  No browser needed, and `replay.py` stays as it is. Rejected: no non-ASCII text, every bit of layout drawn by
  hand, and two processes that have to share data.
- **Desktop GUI toolkit (Qt / PySide6)** for the screen. Good text and layout, but a large dependency, and the
  phones still need a web server, so we would build two user interfaces instead of one.
- **Separate processes** for the camera and for the web app, passing frames between them. More moving parts
  for no gain on one PC; we can split them later if the camera work in stage 3 needs its own process.
- **Hosted service or Google Forms/Sheets** for results. No server code, but it needs the internet and
  accounts, and players' data would leave the office. Rejected.
- **JSON or CSV files instead of SQLite.** Several phones writing at once can corrupt or lose data, and
  leaderboards are a few lines of SQL. Rejected.
- **A front-end framework (React, Vue) with a build step.** Not needed for a handful of pages, and it adds
  Node.js to CI and to the PC. Rejected for now.
- **The app on the phone**, with menus and lists on the phone and the screen only showing pictures. Rejected:
  the table screen is where everyone looks, and the phone should stay a simple remote.
- **A plain arrow-key remote** (up, down, OK, back) on the phone, moving a highlight on the screen. Simple, but
  picking a player by stepping through a list is slow, and typing names needs the phone's keyboard anyway. The
  remote shows the actual choices as buttons instead; arrow keys can still come later for a keyboard.
- **Only recording the winner.** Less tapping, but no ball difference or foul stats, which are what make the
  leaderboard interesting. Rejected.
- **Replay only on request** (a button after every shot) instead of detecting shots. Reliable, but someone has
  to tap after every shot, and the point is to see it without touching anything. Kept as the fallback button.
- **Detecting shots by motion in the picture** (the first version of point 6). Cheap and simple, but people
  and cues around the table are motion too. Replaced by finding the balls after testing at the table.
- **Detecting pots and fouls by tracking the balls.** It would keep the score without tapping, but it is
  stage 3 work. Finding the balls for shots now, score buttons now; pots and fouls can build on it later.

## Consequences
- The screen's layout moves from `replay/screen.py` to HTML and CSS, which is much easier to change. The
  camera code (`feed.py`, `sources.py`, `frames.py`) stays; the delay buffer grows into a buffer of the last
  20 s that clips can be cut from. 20 s of 1080p JPEG frames from two cameras is about 400 MB of memory.
- Shot detection will sometimes be fooled: a ball hidden under an arm, two balls touching, a ball put back
  by hand. Expect a few wrong or missed replays until it is tuned on real clips; *Skip* and *Replay last
  shot* cover the rest.
- The score is only as good as the taps. Somebody has to tap *Potted* and *Foul* during the game; *Undo* fixes
  mistakes, and the score on the screen makes them easy to spot.
- Stage 2 draws ball trails into the overhead replay frames. Stage 3 can use the same positions to score
  target-zone drills. Stage 4's projector could use another browser window.
- The app becomes reachable from the office network on port 8000, so the PC needs a Windows Firewall rule for
  that port on the private network profile. It must not be reachable from the internet. Anyone on the office
  network can start games and keep score; that is accepted.
- The first PR checks that a phone on the office Wi-Fi really opens the page; Wi-Fi that isolates devices from
  each other would block it.
- Real names are shown on the screen, which visitors walking past can see. The team chose that.
- The PC's setup gets two more steps: the firewall rule, and Edge in kiosk mode (preinstalled on Windows 11).
  `install-app-task.ps1` and `docs/deployment.md` change accordingly.
- The database becomes the only copy of everyone's results. The daily backup sits on the same disk, so a
  second copy off the PC (a network share or a USB stick) is worth adding once there is data worth keeping.
- The server, the game rules and the shot detector are easy to test without a camera or a browser (FastAPI's
  test client, generated frames). The screen's look is checked by hand.

## Decided in review
- Phones are on the office Wi-Fi.
- The screen shows real names.
- The app opens on the mini PC and runs on the monitor. The phone is only a remote: buttons, and typing names.
- *Start game*, choose players, then the screen shows the live table, and every detected shot is replayed
  automatically.
- Games keep a score, with ball difference and foul counts, not only the winner.
- Replays run at normal speed. Slow motion can come later if we want it.
- The leaderboard covers all time. Other periods can come later.
- When nobody is playing, the screen shows the live table.
- Drills move to a later phase.
- Commands from several phones are safe to retry and are refused when sent from an out-of-date view, with
  tests for each case (point 4).
- Backups are consistent snapshots made with `sqlite3.Connection.backup()`, checked, and covered by a restore
   test when implemented (point 8).
