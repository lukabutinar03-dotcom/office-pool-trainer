# Changelog
All notable changes are listed here. Format based on [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]
### Fixed
- Reduce the wait to watch saved replays and export single shots or selected clips as full-resolution MP4s (#172).
- Add missing players during tournament setup, then draw the bracket and start the first match in one tap (#157).
- Keep nearby moving balls on separate replay tracks using position and colour, retain short motion blurs
  as single sightings, and resume tracks after brief gaps at collisions (#52).
- Suppress false replay trails when a stationary ball's detected centre jumps between nearby spots (#144).
- Recover individual balls in a tight rack when the foreground merges into a single patch (#52).
- Keep clustered balls visible when their edges line up like a cue shaft (#52).
- Keep a visible ball detected when a cue connects its outline to a reaching hand (#52).
- Virtual table balls are smaller relative to the playing surface (#132).
- Reduce false replays from racking, hand-placed balls that keep rolling, and small detection shifts near a resting ball (#52).
- Saved shots open faster in the replay player.
- Quickly restarting a replay triggers the fade and, when sound is enabled, the rewind effect again.
- Reflections on the cloth and small lighting changes on the rail are less likely to register as balls (#52).
- Balls that appear oval at an angle near a cushion stay visible as the camera exposure changes (#42).
- Windows deployments can replace app files while the app directory is still open.
- Delayed pots and fouls stay tied to the rack that was open on the phone.
- Pots after a manual turn change count toward the new player's run.
- Camera capture retries after a frame cannot be processed, and calibration follows the selected source.
- Replay last shot uses the archived footage after the live buffer expires or the app restarts.
- The table screen keeps its QR code after a temporary outage, and the phone clears expired results. Late responses leave the latest score visible.

### Added
- Opt in to background shot detection with `--background-detection` to keep high-frame-rate video
  flowing while the detector is busy (#170).
- Optionally cap the table image width before buffering while keeping the requested camera mode (#168).
- Show likely pots and scratches during automatic replays when a tracked ball reaches a calibrated
  pocket and stays out of sight (#122).
- Default new games and tournament draws to recording the winner at the end, with automatic shot replays
  and optional manual scoring (#160).
- Save and verify daily score backups, with an optional copy off the table PC (#154).
- Highlight detected pool breaks in yellow and the latest shot before each break that starts with two or three visible balls in blue in **Saved replays** (#152).
- Start and stop overhead recordings from another PC on the office network (#150).
- Select saved shots and export them as one MP4 in recording order, preserving each camera view's aspect ratio (#148).
- Option to hide ball trails on automatic shot replays while recording a full game (#146).
- Record a full game from the overhead camera and download it as an MP4, including play between automatic replays (#140).
- Quick live shot controls for WPA pool, with manual entry and optional camera replay (#116).
- WPA 8-ball with confirmed shots, solids and stripes, break choices, ball in hand, and rack results (#119).
- Single-elimination tournaments for 2 to 16 players, with byes, brackets on the table screen, and
  progress saved across restarts (#12).
- `--exposure`, `--white-balance` and `--gain` fix the table camera's picture settings, so ball and cloth colours no
  longer drift with the camera's automatic settings (#129). Left out, the camera stays automatic as before.
- Slow-motion playback at 0.75×, 0.5×, and 0.25× in the saved replay player (#114).
- WPA 9-ball racks with confirmed shot results, push-outs, ball in hand, spotting, and two-foul warnings (#118).
- Score hand-marked clips for missed shots, splits, false replays, and merges with `find_shots.py` (#52).
- Download any saved replay as an MP4 from the table screen, including both recorded camera views.
- **Saved replays** on the table screen (#74). Every detected shot is saved automatically under `--data`.
  The latest 100 replays stay playable after a restart. Saving another replay removes the oldest one.
- Virtual table on the screen (button *Virtual table*, key `v`): a drawing of the table with the balls the
  app finds on it, each drawn as the ball of the game it is taken for (by its colour, and for pool whether it
  is striped), big enough to read the numbers, with the balls not found in a tray under the table. Updated
  twice a second, from `/api/layout`. The game is the one on the remote, else the last one, else `--game`.
- The kinds of game are in one place, `replay/game_kinds.py`: the balls of each and how it is scored (points
  or balls, the foul penalties, the remote's ball buttons, "break" or "run"). The remote, the screen and the
  database read them from there, so a new kind of game is one entry in that file (the remote's ball buttons
  take their text colour and shape from it too). Nothing looks different. Old games of a kind renamed or taken
  out of that file still show, counted in balls; they can't be played again as a rematch.
  The database is changed once on the first start (migration 0004): it no longer lists the kinds of game and
  ball names itself, and keeps every game.
- Ball trails on shot replays: each ball that rolls draws its path behind it as the replay plays, white for
  the cue ball and orange for the others. Balls that stay put get none. `--no-trails` turns them off.
- Sound effects and animations on the table screen (#33). A ball drops past the score after a pot (in its
  colour in snooker), the score counts up, the player's box flashes red after a foul, the player now at the
  table lights up green, the picture fades in when a replay starts, and the winner's name grows in. A sound
  switch at the top of the remote adds the sounds: a pot clicks, drops and dings, a foul gets the sad trombone,
  a replay rewinds, and a win gets a brass fanfare. A sound file of your own in the `sounds` folder inside
  `--data` (for example `foul.mp3`) plays instead of the built-in one, a `pot` file higher for snooker balls
  worth more; `--sounds` picks another folder. Sound is off until someone turns it on, and the switch is saved,
  so it stays after a deploy. Run `install-app-task.ps1` again on the table PC so Edge may play sound without a
  click.
- Deploys warn on their GitHub Actions page (*Table PC setup is out of date*) when the table PC's app task
  was set up by an older `install-app-task.ps1` and needs it run again. A deploy only restarts the task, so
  after the phone remote arrived, the table PC kept listening on itself only until the script was run again.
- The score (stage 2, step 4). During a game the remote has *Potted* and *Foul* for each player (in snooker a
  button per ball with its points, and a foul gives the opponent 4 points), a second tap to say what kind of
  foul it was (and in snooker the penalty, 4 to 7), *Undo* for the last tap, and *Swap turn*. The screen shows
  each player's score next to their name, a green edge on the player at the table, their run (break in
  snooker) and fouls, and the last tap. The app keeps track of turns from the shots it detects: a pot keeps
  the table, a miss or a foul passes it. *End game* has the player ahead already marked, and the result
  shows the score and the fouls. Every tap and every detected shot is saved with the game.
- Phone remote and games (stage 2, step 3). A QR code under the table picture opens the remote on a phone:
  *Start game*, choose the game and two players (*Add player* types a new name), who breaks, and *Start*;
  during the game *Replay last shot*, *Skip* and *End game* with the winner (or no result); after it *Rematch*.
  The screen shows the set-up, the players with today's tally and the game clock, the result for 20 s, and the
  QR code with the last result while the table is free. Taps are safe to retry and are refused when sent from
  an out-of-date view, so two phones can't end a game twice.
- Players and games are saved in a SQLite database (`--data`), kept outside the folder a deploy replaces.
- `--remote-url` sets the address in the QR code when the one found by itself is wrong.
- `install-app-task.ps1` lets phones in: the app listens on the office network and a firewall rule opens its
  port on private networks only (`-LocalOnly` keeps it on the PC).
- `--straighten` takes the fisheye curve out of the table camera's picture, so the cushions are straight.
  The lens is measured for the table camera (`--lens-centre` and `--lens-focal` to adjust, `--tilt` for a
  camera hanging tilted); see `docs/camera.md`.
- Automatic shot replay on the web screen: it shows the table live, finds the balls on the cloth and sees
  when they move and then stop, and plays each shot back once at normal speed, with the stroke camera over
  the same seconds and a bar showing how far it is. Then it goes back to live. People around the table and
  their cues don't count as a shot. Keys `r` (replay the last shot) and `space` (skip).
- Shot detection options (`--shot-move`, `--shot-still`, `--shot-shortest`, `--shot-longest`,
  `--shot-gap`, `--shot-width`, `--cloth-hue`, `--cloth-shadow`, `--ball-min`, `--ball-max`,
  `--ball-edge`), replay options (`--replay-before`, `--replay-after`, `--replay-longest`) and `--history`
  (seconds of every camera kept for replays, default 20).
- `--camera test` draws a table whose white ball is hit every 11 seconds, so the shot replay can be tried
  without a camera.
- `replay/find_shots.py` lists the shots found in a video file and how many balls it found, for tuning those
  options on clips filmed at the table.
- Controls bar on the web screen: it shows when the mouse moves (or on `Esc`) and hides by itself, with
  replay, live, the live corner, and *Minimise* and *Close* for the kiosk window, which has no title bar.
  `install-app-task.ps1` adds a desktop shortcut that opens the screen again.
- Web screen (`replay/web.py`): the same replay as a web page at `/screen`, shown full screen by Edge in
  kiosk mode on the table PC. It reconnects and reloads by itself after every deploy. The first step of stage 2.
- `install-app-task.ps1` sets up the web screen by default (the app without a console window, plus an Edge
  task at logon); `-Screen window` goes back to the OpenCV window.
- The web app logs to `logs\web.log` on the table PC (`--log-file`).
- Stage 1 prototype: delayed replay of a camera or video file (`replay/replay.py`).
- Second camera for the stroke (`--stroke`), shown next to the table, for example a phone stream.
- Live picture in the corner during the replay, and a countdown until the replay starts.
- `--camera test` test pattern, and video files play in real time and loop, so the app runs without a camera.
- Cameras that drop out show NO SIGNAL and reconnect on their own.
- Full screen (`--fullscreen`, key `f`), `--rotate`, `--crop` and `--stroke-rotate`.
- The table PC task starts the app in full screen and takes `-Stroke` and `-ExtraArgs`.
- The app logs the size and frame rate each camera really delivers.

### Changed
- Deployments stage dependencies before stopping the table and restore the previous release if cutover fails.
- Make the table score and current turn easier to read, and group camera views and replay controls (#76).
  The phone remote keeps *Start game* or *Undo* at the bottom and confirms scores, fouls and corrections.
- The table is locked in place (#50). The camera doesn't move, so the app learns where the table is from its
  first 10 seconds of pictures and keeps it there, instead of finding it again from the cloth's colour on
  every frame; each frame only looks for the balls on it. The table is four straight sides with six pockets,
  fitted to the cloth's edge, so the virtual table draws a clean table that no longer wobbles or has notches,
  and it is the same table the balls are looked for on. The table is saved in `table.json` in the `--data` folder and used
  again after a restart or a deploy; it is learnt again by itself when the camera options (`--crop`,
  `--straighten`, ...) change. If the camera is moved, delete `table.json` and restart the app.
- A shot replay fills the table picture: the small live picture in the corner is gone during shot replays. It
  stays in fixed delay mode (`d`), where the table is never shown live, and *Live inset* (`i`) now works there
  only.
- The web screen follows decision record 0003, made bigger after trying it at the table: the table picture
  takes all the height above a slim strip for the game or the QR code (about 1660 x 900 instead of 1170 x 640
  on a 1920 x 1080 screen). The controls bar is always shown, as a slim row above the pictures, so it covers
  neither the table nor the strip (it used to hide by itself; `Esc` no longer toggles it). `/` is now the phone remote; the screen stays at `/screen`.
- The web screen opens on the live table with shot replays instead of the fixed 10 s delay, which is now key
  `d`. The live corner moved to the top right.
- The `test` camera hits its ball every 11 s (it rolls, slows down and stops) instead of moving it all the
  time, and no longer shows a clock, so it has shots to detect.
- Cameras are asked for 1080p at 30 fps by default (was 720p at 30, which the table camera delivers at
  only 9 fps), and the camera opens in about 1 s instead of about 14 s on Windows.
- Buffered frames are stored as JPEG (`--jpeg-quality`, default 85), so 10 s of 1080p takes about
  100 MB instead of about 2 GB.
### Fixed
- Reject cue-stick fragments that look like balls when the cue crosses a cushion (#73).
- Prevent false shot replays when reflections shift inside a pocket or along its outer jaw (#81).
- Keep keyboard-focused controls visible in the phone remote and saved replay list. Show the phone
  remote address next to the QR code so players can type it.
- The shot streams resume live frames as soon as a replay ends (#41).
- Small reflections appearing or disappearing inside a pocket no longer count as balls (#67).
- Keep the cue ball's identity on the virtual table and in replay trails through colour changes and brief
  occlusions (#65).
- Bright reflections outside the playing surface by a pocket need stronger evidence to count as balls (#60).
- The virtual table checks the centre of a mostly white ball before assigning a striped-ball label (#61).
- The calibrated virtual table draws a rectangular playing surface so the six pockets line up with the rails (#58).
- Windows USB camera feeds try another backend when the camera fails to open or stops delivering frames (#57).
- Ball detection adjusts the empty-table reference for gradual changes in brightness and colour across
  the table, such as when daylight shifts.
- Balls against a cushion are found whole, and no longer make shots out of nothing at the table's dark edges
  (#55). The camera sees a ball from above, so a ball against a cushion shows over the cushion's face, outside
  the playing surface balls were looked for on since #48: only its dark inner sliver was found (the cue ball
  taken for a dark ball), it came and went with the light, and balls by the corner pockets were missed. Balls
  are now what differs from the **empty table's picture**, learnt with the table and saved next to it
  (`table-empty.png`), looked for on the whole table as the camera sees it; the cushions, the line under their
  noses and the pockets are in that picture, so they never count. A ball's centre must be on the playing
  surface or within 1.5 % of the table's width of it, so hands and the cue on the cushions are no balls. Balls
  touching each other are cut apart. With the lamp off (a picture less than half as light as the empty table)
  no balls are found. `--ball-differ` (30) replaces `--ball-nose`. On clips filmed at the table
  on 4 December 2026, 12 balls by the cushions and pockets were all found (8 to 10 before), an empty table
  gave none, and real play gave the same shots. **The table is learnt again on the first start after this
  deploy, as soon as the lamp is on: keep it clear for those 10 seconds**; a ball left by a cushion would be
  in the empty table's picture (a `table.json` without that picture is learnt again).
  `find_shots.py` takes `--empty` (a clip of the empty table) or `--table` (the app's `table.json`).
- A shot found while a replay is playing no longer cuts that replay off, trails and all (#39). The replay
  plays to its end; the newer shot is not replayed by itself, since it is nearly always a ball still settling
  or a false shot, but it is the last shot, so *Replay last shot* plays it. The log says which shots were not
  replayed.
- Ball trails keep up with fast balls on the replay (#40). A ball rolling fast is blurred into a streak, which
  was not found as a ball: its trail stopped where the ball was last seen and caught up only where it slowed
  down, and a ball hit hard started its trail late, away from where it lay. Streaks as wide as a ball and up
  to 6 ball widths long are now found too, for the trails only (shots are found from round balls as before),
  and carry on the trail of the ball they come from, from where it lay. A streak's colour, partly the
  cloth's, doesn't count towards which ball is the cue ball.
- Balls against a cushion are found, and the cushions no longer make shots out of nothing (#48). The table
  found from the cloth's colour took in the cushions' faces, and they and the dark line under their noses
  stood out from the cloth: a ball against a cushion joined them into a long strip that was thrown out, and
  the strips flickered into "balls" that jittered. Balls are now looked for only on the playing surface
  inside the cushions' noses, learnt with the table, with the six pockets cut out where their holes really
  reach in. A ball's centre must be `--ball-nose` (0.6 % of the width) inside it; `--ball-edge` is used only
  until the table is learnt. On a minute filmed at the table with nobody playing, 7 replays of nothing are
  now none, and about one more ball is found per frame.
- The phone remote gets back in touch with the table PC after the phone was locked or the browser was in the
  background, so a game can be ended from it mid-game (#47). When a phone sleeps or changes network, the
  connection a request was using can die without the browser ever saying so, and the remote waited for it
  forever: no new state, and after a tap every button stayed greyed out. Every request now has a time limit
  (5 s for a tap, sent again as before; 30 s for the wait for a change), and the remote asks again the moment
  the page is back in front or the network is back. A remote in a background tab now holds no connection, so
  forgotten remote tabs no longer use up the few a phone's browser allows to the table PC.
- Balls lying still no longer count as moving (#38). It made shots out of nothing at the table, kept a shot
  going after its balls stopped and cut replays off, and drew trails where there was no ball. The ball finder
  compared every pixel with one cloth colour taken from the middle of the table; under the lamp, and as the
  camera's exposure changed, parts of the cloth came out a different shade, were taken for not cloth and
  broke up into specks that looked like balls. A ball is now what stands out from the cloth around it
  (`--ball-contrast`, `--ball-surround`), and `--cloth-hue`, now only for the table's outline, allows 12 (was
  5). `--straighten` also stretches balls near the cushions into ovals, which the ball finder took for not
  round, so they were found in some frames and not in others, a few pixels off each time. Balls may now look
  up to 2.2 times as wide as tall (`--ball-aspect`). A ball also counts as moving only once it has left every
  spot a still ball was found on in the second before (`--shot-jitter`, 1 s; 0 turns it off). As the wider
  hue lets jeans or a shirt touching the cloth join the table, the table is now learnt once and locked in
  place (see *Changed*).
- The cue ball's trail no longer turns orange partway through a replay (#44). Which ball is the cue ball was
  decided again on every picture, from only the part of the shot shown so far, and went to the whitest ball
  that had rolled: once a pale ball that looked whiter under the lamp was hit, it took the white trail. It is
  now decided once per replay, on the whole clip, and it is the ball that rolled first of those about as white
  as the whitest ball on the table.
