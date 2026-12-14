# Office pool trainer

We're turning the office pool table into a training setup: a camera over the table, a screen beside it,
and an app that replays every shot and tracks our progress.

## Why
We all play a lot, but we don't get much better, because nobody sees their own mistakes. Most of what
holds amateurs back is the stroke and the cue ball's path after the hit, and both are easy to fix once you
can watch them. So the plan is simple: see every shot again a few seconds later, practise real drills
instead of only playing games, and keep score so we can see who is actually improving.

## What we're building
We build it in stages, so the first useful part works early and the clever parts come later.

1. **Instant replay.** A camera above the table and a screen next to it. Take your shot, then watch it
   again about 10 seconds later, without touching anything. A phone on a small tripod at the end of the
   table films the stroke itself. Running at the table, and since grown into stage 2's web screen, which
   replays each shot by itself (see [Running the replay](#running-the-replay)).
2. **Games, scoring and tracked replays.** The screen beside the table becomes the app, and a phone is
   its remote. Start a game, pick the players, and keep the score and fouls with a tap. The app tracks the
   balls in the overhead camera feed to detect shots and draw their paths on automatic replays. A
   leaderboard will show wins, ball difference and fouls. See
   [decision record 0002](docs/decisions/0002-stage-2-web-app-on-the-table-pc.md).
3. **Automatic drill scoring and shot stats.** Practise straight-in shots, stop, follow and draw, running
   a line of balls, and leaving the cue ball in a target zone. The app will use ball tracking to score
   position drills automatically by measuring how far the cue ball stops from the target. Over time, it
   will show each player's potting percentage by shot distance.
4. **Projector overlay (maybe later).** Drawing aim lines and target zones directly onto the cloth. On
   hold for now: the table lamp is in the way and daylight from the windows would wash it out.

## Hardware
| Item | What it does | Status |
|---|---|---|
| GEEKOM A5 mini PC (Ryzen 7 7730U, 16 GB, 500 GB) | Runs the apps and the camera processing | Set up, updates itself on every merge |
| 180° fisheye USB camera with housing (1080p at 30 fps, 720p at 60 fps) | Sees the whole table from the lamp | Hangs from the lamp, see [docs/camera.md](docs/camera.md) |
| LINDY 42680 USB 2.0 over Cat6 extender, 50 m | Carries the camera signal and power ~15 m through the ceiling, no socket needed at the lamp | Installed |
| Cat6 patch cable (~20 m) and zip ties | Links the two extender boxes; mounts the camera on the lamp | Installed |
| Screen next to the table (office TV or monitor) | Shows the replay, drills and leaderboard | To decide |

The stroke camera is just an old phone or iPad on a tripod to start with.

## How it fits at the table
The camera hangs from the middle of the table lamp, looking straight down. A 180° lens is needed because a
phone's ultra-wide test from the lamp came up about 5 cm short on each side. No socket is needed at the
lamp: the extender sends power up the same cable. The stroke camera (a phone on a tripod) is separate.

## Next steps
- [ ] Decide where the screen and the mini PC go
- [ ] Measure the table's playing surface and the height from the cloth to the lamp
- [x] Set up the mini PC (it stays on Windows for now), see [docs/deployment.md](docs/deployment.md)
- [x] Run the cable through the ceiling and mount the camera on the lamp
- [x] First version: live and delayed replay on the screen
- [x] Agree how to build the second version: decision records [0002](docs/decisions/0002-stage-2-web-app-on-the-table-pc.md)
  and [0003](docs/decisions/0003-table-screen-layout-turns-and-rating.md)
- [x] Second version, step 1 and 2: the web screen in Edge, and the automatic replay of every shot
- [x] Straighten the fisheye picture, so the cushions are straight
- [ ] Check that a phone on the office Wi-Fi reaches the table PC (needed for the remote, see
  [docs/deployment.md](docs/deployment.md#phones-on-the-office-wi-fi))
- [x] Second version, step 3: the phone remote, players and games
- [x] Second version, step 4: the score, fouls and turns
- [x] Second version: ball tracking and trails on replays
- [ ] Second version: leaderboard with ratings and daily backups
- [ ] Third version: automatic drill scoring and shot stats

## How you can help
Get involved. Bring ideas for drills, features and what the screen should show, test the early versions
and tell us what works, and give us a hand with the cabling through the ceiling.

## Ideas
Ideas live in [GitHub Issues](../../issues?q=is%3Aissue+label%3Aidea), labelled `idea` and by stage, so each
one can be discussed and picked up. The team's list from 27 November is there too. Got an idea? Open an
issue with the *Idea / feature* template.

## Running the replay

On the Windows table PC, double-click **Pool trainer screen** on the desktop to open the full-screen app.
Press `v` or choose **Virtual table** to see the balls the camera finds. See
[deployment and shortcut help](docs/deployment.md#opening-the-screen) if the screen does not open.

### Running from a checkout
```
pip install -r requirements.txt
python replay/web.py --camera 0
```
Then open http://localhost:8000/screen. The screen shows the table live. When you take a shot, the app
sees the balls move and then stop, and plays the shot back once at normal speed, from a second before the
hit until the balls stopped, using the whole picture. Each ball that rolls leaves a trail as it goes: white for
the cue ball, orange for the others. Then it goes back to live by itself. Press `d` for the
stage 1 view instead: the whole table 10 seconds late (`--delay`), with a small live picture in the corner so
you can line up the next shot.

### The phone remote
On a phone connected to the office Wi-Fi, scan the QR code or enter the address under the table picture.
In the remote, tap *Start game*, choose WPA or Casual 8-ball, WPA or Casual 9-ball, or snooker, tap two players (or *Add
player* and type a name), choose who breaks, and tap *Start game* at the bottom. During play, the table
screen shows the scores, today's tally and the game clock. The remote also has *Replay last shot*,
*Skip replay* and, for casual scoring, *End game*,
which asks who won (or *No result* for an abandoned game). After a game the screen shows the result for 20 seconds, and the
remote offers *Rematch* with the same players. Any number of phones can be remotes at once; a tap sent from an
out-of-date view is refused and the phone redraws. Multiple phones can still record pots and fouls
in the same rack, and a delayed scoring tap stays tied to that rack (see
[decision record 0002](docs/decisions/0002-stage-2-web-app-on-the-table-pc.md), point 4).

**WPA 8-ball.** Confirm one shot at a time on the phone. Select every ball pocketed or driven off the
table and record any foul. Use *Confirm obvious pot* for an obvious shot. For an explicit call, select the
intended ball and pocket and where the called ball went in if pocketed. Select *Declared safety* when the
shooter called safety. After a dry break, say whether four object balls reached a rail.
The app shows who shoots next, the balls remaining, and any break choice or ball-in-hand restriction.
Use *Undo last shot* or *Undo last action* to make a correction, and *Save result* once the rack is decided.
Use the numbered buttons to select pocketed balls, *Scratch* to mark a scratch, or *Confirm miss* for a miss.
*Shot details* holds called shots, safeties, and other fouls. The controls work without a camera and stay
available during play. When the camera detects a shot, *Replay last shot* is available on the rack screen.
[WPA Rules of Play, 21 October 2026](https://wpapool.com/wp-content/uploads/2026/10/WPA-Rules-2026-10-21-211.pdf#page=18)

**Casual scoring.** Tap *Potted* under the player who potted a ball (in snooker, the ball's colour) and *Foul*
under the player who fouled; then, if you like, tap what kind of foul it was (in snooker also the penalty, 4
points unless you change it). *Undo* stays at the bottom of the remote and takes back the last action
shown beside it. The app passes the turn when the balls stop after a shot with no *Potted* for the player
at the table, or with a foul. Both screens mark the current player with an *At the table* label and show
their current run (break in snooker). If the app missed a shot or saw one that wasn't, *Swap turn* puts it
right and starts a fresh run for the player taking over (see
[decision record 0003](docs/decisions/0003-table-screen-layout-turns-and-rating.md), point 6).

**WPA 9-ball.** Choose *WPA 9-ball* to referee a rack from the phone. For each shot, confirm first
contact, any pocketed or jumped balls, and any foul. The remote shows the lowest ball still on the
table, ball in hand, when to spot the 9, and the push-out and two-foul warning options. A legal 9
or a warned third consecutive foul decides the rack. Review the ruling, then tap *Save rack result*.
Use *Legal dry break* or *Legal miss* to record a shot with legal first contact and enough rail contact.
Tap *Scratch* to mark a scratch, then confirm the shot with any balls pocketed. Use *Undo last shot*
to correct a result. *Camera replay* holds the optional replay controls. Manual entry works without a camera.
The rack uses the [October 2026 WPA rules](https://wpapool.com/wp-content/uploads/2026/10/WPA-Rules-2026-10-21-211.pdf#page=22),
with the standard four-rail requirement on a dry break. *9-ball* uses casual scoring.

**Tournaments.** With the table free, tap *New tournament* on the remote, choose the game and select
2 to 16 existing players. The app draws a single-elimination bracket and assigns byes as needed.
Start any pending match in the current round and use the selected game's scoring controls.
The table screen shows the pairings, results and eventual winner. Ending a match without a result makes
it available to play again. The bracket and any match in progress survive an app restart.

**Sound and animations.** The screen marks what just happened with a short animation: a ball drops past the
score after a pot, the player's box flashes red after a foul, the player now at the table lights up green, the
picture fades in when a replay starts, and the winner's name grows in at the end. The sound switch at the top of
the remote adds a sound to each: a pot clicks, drops into the pocket and dings (higher for a snooker colour worth
more), a foul gets the sad trombone, a replay rewinds, and a win gets a brass fanfare. It is off until someone
turns it on, for every screen and phone at once, and stays as it is after a restart. The sounds come out of the
screen's own speaker.

**Sounds of your own.** Put a sound file in the `sounds` folder inside `--data` and the screen plays it instead
of its own sound, within a few seconds and without a restart. Name it after the moment: `pot`, `foul`,
`replay`, `win` or `sound-on` (the switch turned on), as `.mp3`, `.ogg`, `.wav` or `.m4a`, for example
`foul.mp3`. In snooker a `pot` file plays a step higher for every point the ball is worth, so a black sounds
brighter than a red. Delete the file to get the built-in sound back. Sound files never go in git: this repo is public,
and a clip from the web usually comes with no right to publish it. On the table PC the folder is
`C:\apps\office-pool-trainer\data\sounds` (see [docs/deployment.md](docs/deployment.md#sounds-of-your-own)).

Players and games are kept in a SQLite database in `--data` (default `data` next to the app, ignored by git;
the table PC keeps it in `C:\apps\office-pool-trainer\data`). Phones only reach the remote when the app
listens on the network (`--host 0.0.0.0`, which the table PC's task does).

No camera yet? You don't need one:
```
python replay/web.py --camera test
```
`test` is a generated table whose ball is hit every 11 seconds: it rolls, slows down and stops, and then the
replay starts. You can also pass a video file (`--camera clip.mp4`); it plays in real time and loops, as if a
camera were filming it.

Shots are found by finding the balls on the cloth and watching whether they move, so people walking around
the table or swinging their cue don't count. How it works, its options and how to tune them on a clip:
[docs/shot-detection.md](docs/shot-detection.md).

`replay/replay.py` is the first version of the same screen, drawn in its own window instead of a browser. It
takes the same camera options plus `--fullscreen` and `--screen 1920x1080`, and stays until the web screen has
proven itself at the table.

Useful options (all in `python replay/web.py --help`):

| Option | What it does |
|---|---|
| `--camera` | Table camera: device index (`0`), stream URL, video file or `test` |
| `--stroke` | Second camera for the stroke, shown on the right, for example a phone running an IP camera app (`http://<phone>:8080/video`) |
| `--delay` | Seconds of delay for the fixed delay view, key `d` (default 10) |
| `--game` | The kind of game before the first one is played: `8-ball` (default), `9-ball` or `snooker` (for the virtual table) |
| `--no-trails` | No ball trails on the shot replays |
| `--shot-move`, `--shot-still`, `--cloth-hue`, `--ball-edge`, ... | How balls are found, when they count as moving and when a shot is over, see [docs/shot-detection.md](docs/shot-detection.md) |
| `--exposure`, `--white-balance`, `--gain` | Fix the table camera's picture settings instead of leaving them automatic, so colours stay put (see [docs/camera.md](docs/camera.md#fixing-the-exposure-and-white-balance)) |
| `--rotate`, `--crop x,y,w,h` | Turn the table image and cut it down to the table (camera pixels) |
| `--straighten [strength]` | Take the fisheye curve out of the table image, so the cushions are straight (see [docs/camera.md](docs/camera.md)) |
| `--lens-centre x,y`, `--lens-focal`, `--tilt` | With `--straighten`: the table lens, measured already; see [docs/camera.md](docs/camera.md) |
| `--stroke-rotate` | Turn the stroke image, for a phone filming upright |
| `--host`, `--port` | Where the web app listens (default `127.0.0.1:8000`, this PC only; `--host 0.0.0.0` lets phones in) |
| `--data` | Folder for players, games and saved replays (default `data` next to the app) |
| `--remote-url` | The address in the QR code, if the one the app finds by itself is wrong |
| `--sounds` | Folder of sound files of your own, such as `foul.mp3` (default `sounds` in `--data`) |
| `--width`, `--height`, `--fps` | What to ask the camera for (default 1920x1080 at 30, the table camera's full-view mode, see [docs/camera.md](docs/camera.md)) |

The toolbar groups table views, replay commands and fixed-delay options. The badge on the camera picture
shows what is playing. Use **Live** to leave a replay immediately. Choose **Auto replay** for live
viewing with automatic shot replays. Keys on the screen: `a`
live with shot replays (the default), `d` fixed delay, `l` live only, `v` virtual table, `r` replay the last
shot, `space` skip the replay, `i` live corner on/off (fixed delay only), `f` full screen on/off.

Open **Saved replays** on the table screen to watch an earlier shot. The player streams the video so
you can start watching while the rest loads. Use **Playback speed** in the player to slow the clip down
to 0.75×, 0.5×, or 0.25×, or return to normal speed with 1×. Choose **Export MP4** beside a shot to
download it at full resolution. Both videos show the recorded ball trails and the stroke camera view
when available. Every detected shot is saved automatically. The list shows the newest shots first and
survives restarts. When a new replay is saved beyond the 100-replay limit, the oldest one is deleted.
**Replay last shot** can use the saved copy after the live buffer expires or the app restarts.

The **virtual table** draws a plain table with every ball the app finds on it, as the ball of the game it
takes it for. Pool balls are drawn slightly larger than snooker balls to leave room for their numbers and
stripes. Missing balls wait in a tray under the table, and unidentified balls get a "?". Set the balls up
and compare: a ball in the tray is one the app does not see, so it can't tell when that ball moves (see
[docs/shot-detection.md](docs/shot-detection.md) for what to tune). Once calibration is loaded, the virtual
playing surface is rectangular so the rails meet the pockets. While the app is still learning the table,
the outline follows the cloth seen by the camera. The game is the one being played or set
up on the remote, else the last one played, else `--game`. The game choices, their balls, and their basic
scoring settings are in `replay/game_kinds.py`. Confirmed shot results for WPA 9-ball are interpreted in
`replay/nine_ball.py`.

If a camera is unplugged or the phone app closes, its picture shows NO SIGNAL and the app reconnects by
itself when the camera comes back. If the app restarts (every deploy), the screen shows *Reconnecting* and
then reloads by itself. Keep the phone's address out of git: it belongs only in the task on the
table PC (see [docs/deployment.md](docs/deployment.md)).

## Deployment
Merging to `main` updates the app on the table PC automatically. How it works and how to set it up:
[docs/deployment.md](docs/deployment.md).

## Contributing
All changes go through pull requests, never straight to `main`. [CONTRIBUTING.md](CONTRIBUTING.md) covers the git workflow, code standards, testing, docs, changelog and reviews. Ideas and bugs go in [Issues](../../issues).

## License
MIT, see [LICENSE](LICENSE).
