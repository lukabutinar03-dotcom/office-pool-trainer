# Shot detection and the automatic replay

The web screen (`replay/web.py`) shows the table live and replays every shot by itself, as decided in
[0002](decisions/0002-stage-2-web-app-on-the-table-pc.md) (point 6) and
[0003](decisions/0003-table-screen-layout-turns-and-rating.md) (point 2). This page explains how a shot is
found, what the options do, and how to tune them on a clip filmed at the table.

A shot is found by **finding the balls and watching whether they move**, not by watching the whole picture
for motion. People walk around the table, lean over it and swing their cue all the time; none of that moves
a ball. The first version measured motion and replayed arms and bodies, so at the table on 3 December 2026
it was replaced by this one.

## How it works
1. Every table camera frame is shrunk to a small picture (`--shot-width`, 520 pixels wide).
2. **The table, locked in place** (`replay/table_area.py`, #50). The camera doesn't move, so the table is
   found once and then kept where it is; every frame only looks for balls on it. To find it, the cloth's
   colour is taken from the middle of the picture (its hue, the median of the centre). Every pixel within
   `--cloth-hue` (12 of 179) of that hue and at least `--cloth-shadow` (0.35) as bright as the middle, so
   cloth in a shadow still counts, is cloth. The hue allows a lot, because the cloth is not the same colour
   all over: on 4 December 2026 the lamp and the camera's exposure made the left third of the cloth 4 to 6
   hue steps off the middle, and with 5 that third was taken for not cloth. So in a single picture something
   of a similar blue touching the cloth (jeans or a shirt against the rail, a blue mat) can join it, and the
   table found on each frame wobbled with the lamp and the exposure. Instead the table is **learnt** from the
   first 10 seconds of pictures, one every 0.5 s: a pixel that was cloth in at least half of them is cloth,
   and the largest patch of those is the table as the camera sees it. Its edge is ragged where the cloth's
   colour is off: a lamp's reflection, dark spots on a cushion, and the dark line where the cloth meets a
   cushion, which can cut along a whole cushion between two pockets. So the table is made what a pool table
   is: **four straight sides**. Each is a line fitted along the patch's edge where it runs between the pockets
   (10-40 % and 60-90 % of the way along). Those cuts only ever go into the cloth, so of the lines through
   either stretch or both, the one with the fewest edge points outside it is the side. The corners are where
   the sides cross.

   Inside that table is the **playing surface**, inside the cushions' noses: on the table's average
   brightness over the same 10 seconds, each side moves in past the last pixels darker than the cloth beside
   it (0.85 of its brightness, looked for in the outer 8 % of the width). It is a rectangle, as on a real
   table. The **pockets** are found where they really are: at each corner and halfway along each long side,
   the pocket's hole (darker than 0.4 of the cloth's brightness, within 6 % of the width) is looked for on that
   average picture. The virtual table draws the surface and its pockets. A patch smaller than a fifth of the
   picture, or nearly all of it (a dark or covered camera), one whose straight sides don't fit it, or a surface
   less than three quarters of the table (the noses were not found) is no table, and the app looks again.

   The learner also keeps the **empty table's picture**: the median of the same 20 pictures, pixel by pixel,
   so someone walking past is not in it. Balls are what differs from it (step 3). A ball left lying on the
   cloth while the table is learnt would be part of that picture, so spots that stand out from the cloth around
   them (as in step 3 before #55) are filled in with that cloth. Along the cushions that can't be done, since
   the cushions stand out themselves, so **keep the table clear while it is learnt**, at least by the cushions.
   If the empty picture is too dark, the app keeps trying to learn the table once the lamp is on.

   The table is saved in `table.json` in the `--data` folder, and the empty table's picture next to it in
   `table-empty.png`, with the size of the small picture and the camera options that shape the picture
   (`--camera`, `--width`, `--height`, `--rotate`, `--crop`, `--straighten`, `--lens-focal`, `--lens-centre`,
   `--tilt`, `--shot-width`), and used again on every start. The next restart relearns older references that
   have no source fingerprint. When one
   of those options changes, or `table-empty.png` is missing (a `table.json` saved before #55), it is learnt
   again by itself. **If the camera itself is moved, or the light over the table changes for good, delete
   `table.json`**: the app learns the table again when it next starts (on the table PC, restart the app task,
   with the table clear). Until the table is learnt, balls are found as in each frame (see step 3).
   `find_shots.py` learns it from the first 10 seconds of the clip, or from `--empty` or `--table`.
   An explicit reference must match the clip's frame dimensions after cropping, rotation and resizing.
3. **Balls** are what **differs from the empty table** (#55): every pixel is compared with the empty
   table's picture at the same spot, and those at least `--ball-differ` (30, a CIELAB distance) from it are
   marked as candidates. The finder subtracts the median colour difference in each pixel's neighbourhood
   before applying that threshold. The neighbourhood spans about 16 % of the picture by default so the balls
   in a tight rack do not dominate the estimate of daylight and camera exposure. The empty picture also
   captures the cushions, the line under their noses and the pockets, so the finder can search those areas too.

   That matters at the cushions. The camera sees each ball from above, so a ball lying against a cushion
   shows over the cushion's face, past its nose, and on the long sides past the cloth's edge too, where the
   face is in shadow and not cloth. Before #55 balls were looked for on the playing surface only (a cushion's
   face and the dark line under it stood out from the cloth, #48), so of a ball against a cushion only its
   inner, shadowed sliver was found: dark even for the cue ball, coming and going with the light, and making
   shots out of nothing. Now balls are looked for on the whole table as the camera sees it and 1.5 % of its
   width past it (`REACH` in `replay/table_area.py`, about 6 pixels), so such a ball is found whole. Its
   centre must lie on the playing surface or within that much of it: a ball against a cushion has its centre
   a few pixels either side of the nose, while a hand, the chalk or the cue resting on a cushion or the rail
   is further out. In the margin outside the playing surface at a pocket, a candidate needs to darken
   the background or have stronger colour contrast. A candidate entirely within a pocket circle also
   needs an area equivalent to a circle at least 2.4 % of the playing width in diameter. This rejects
   small reflections that appear or disappear inside a pocket while keeping the usual size range at its rim.
   The finder also looks across the rails for long, narrow strips of foreground. If the ball search area
   clips the cue shaft into a ball-sized patch, the finder can still identify it as part of the shaft (#73).

   Balls are the patches of such pixels as wide as a ball (`--ball-min` to `--ball-max`, 1.5 to 4.5 % of the
   cloth's width), round or oval and mostly filled. `--straighten` can make a ball near a cushion look oval.
   If a patch within one ball width of the edge fills too little of its upright box, the finder fits a box
   at the patch's own angle. The patch must fill at least 60 % of that box by default, and its longer side
   can be at most `--ball-aspect` (2.2) times its shorter side. **Balls touching** make one patch. The finder
   first tries narrow joins to split groups of up to four balls. For a dense group such as a break rack, it
   looks for separate centres using gaps in the foreground and colour edges between balls. It assigns
   pixels to the nearest centre and checks the resulting pieces for ball size and shape. For a compact
   15-ball rack, it can also fit a five-row triangle when the outline and individual ball colours support
   the fit. A thin bridge from a cue or finger can join a visible ball to a reaching hand. The finder
   removes thin connections and checks the isolated parts for visible balls.

   Until the table is learnt, there is no empty table to compare with, so balls are what **stands out from
   the cloth around them**: every pixel is compared with the typical colour (the median) of a square
   `--ball-surround` wide (6 % of the picture's width, several balls wide) around it, and those at least
   `--ball-contrast` (35) from it are not cloth. Outside the table counts as the cloth's average colour here,
   so the cloth along a cushion or a pocket, whose square is half rail, does not stand out. A ball's centre
   must be at least `--ball-edge` (2 % of the cloth's width) from the cloth's edge, so the cushions and
   pockets don't count.
4. **Moving:** every ball is paired with the nearest ball in the previous frame and in the frame
   `--shot-gap` earlier (0.3 s), when each is the other's nearest. A ball has moved if its centre moved at
   least `--shot-move` ball widths (0.15) and at most 2 ball widths in one frame (a bigger jump is two
   different balls). The comparison over 0.3 s catches a ball that creeps slowly. Changes confined to
   calibrated pocket circles and the adjacent cushion outside the playing surface do not count as
   movement. A ball rolling into a pocket from the cloth still counts.
   A still ball can be found a few pixels off from frame to frame, for example when a shadow beside it near a
   cushion counts as cloth in one frame and not in the next; at the table that made shots out of nothing
   (#38). Such a ball jumps back and forth between the same few spots, while a rolling ball leaves its spots
   behind. So a ball has moved only if it is also `--shot-move` ball widths from every spot a still ball was
   found on in the `--shot-jitter` seconds (1 s) before the frame 0.3 s earlier. Only still balls' spots
   count, so a ball rolling slowly along the line another ball has just rolled along (a follow shot) still
   moves. After a start or a gap in the camera picture nothing counts as moving until there are 1.3 s of
   frames. A ball that rolls straight back over its own path, off a cushion, is not seen moving for a moment,
   far less than `--shot-still`.
5. A **shot** starts when the first ball moves and ends when no ball has moved for `--shot-still` (1.5 s).
   Movement shorter than `--shot-shortest` (0.5 s, a nudge) or longer than `--shot-longest` (20 s,
   racking) is not a shot.
6. In **Auto replay**, a clip runs at normal speed, starting up to `--replay-before` (1 s) before the
   first ball moved and ending `--replay-after` (0.5 s) after the last one stopped. The clip ends earlier
   if it reaches `--replay-longest` (8 s) from the clip start. The stroke camera plays the same seconds
   beside it, then the screen returns to live. A detection during another replay is still saved if its
   footage is available. The replay already playing runs to completion.

So a replay starts about 1.5 s after the last ball stops. Every camera keeps the last `--history` seconds
(20 s) in memory for this, about 200 MB per camera at 1080p. Finding the balls costs about 6 ms per frame.

On the screen, `r` plays the last shot again and `space` skips a replay; the controls bar has the same
buttons, and so does the phone remote.
Use **Saved replays** on the table screen to find an earlier shot or play it in slow motion. **Replay last
shot** can use the saved footage after the live buffer expires or the app restarts.

## Ball trails
While a shot replays, each ball that rolled draws its path behind it, from the start of the clip to the moment
shown: white for the cue ball, orange for the others (`replay/trails.py`). The balls found on every frame are
linked into one track per ball. Each track expects its ball where it would be if it had kept rolling the way
it was, and takes a ball found near there: within 2 ball widths, plus as far as it would have rolled while it
was out of sight, since it may have bounced off a cushion. A ball seen only once may be rolling at any speed,
so its track looks as far as the fastest ball rolls (10 m/s, a hard break). The tracker chooses the set of
matches with the lowest combined cost based on position, whiteness, and the hue of visible pigment. This lets
two balls close together keep separate tracks even if each one's closest candidate is the same detection.
Tracks can go without a match when the evidence is weak. After half a second out of sight, a ball starts a
new track. A trail needs three advances in the same general direction as the first, with the ball at
least one ball width from the start of that run. Slow rolls can accumulate an advance across several
frames. This filters out single jumps and cycles between nearby detected centres on a stationary ball.

Short, ball-width smears can also contribute to a trail. Their width stays relatively even through the
middle, while two touching balls typically narrow where they meet.

If a fast ball disappears for up to 0.15 seconds, the tracker checks whether it could have hit a
recently visible ball. It considers the deflected path when matching the next sighting and estimates
the new speed from that sighting. The track still contains only positions observed by the camera.

The live app labels the cue ball when the same track is clearly the whitest ball for three consecutive
frames. A tentative label can move to another track after three frames of much stronger evidence.
Motion carries more weight than colour for the labeled track. During a brief occlusion or ambiguous match,
the cue label is hidden while the tracker waits for a convincing match. If the track is lost after half a
second, the cue stays unknown until a new track has enough evidence. Balls seen alongside a confirmed cue
are excluded from becoming the cue while their tracks persist. The virtual table and replay use the same
identity. Replay trail colours are fixed when playback begins.

Trails are drawn on the overhead camera view during a replay. Saved replays include the rendered trails,
so they stay visible in the player and in MP4 exports. `--no-trails` turns them off for new shots.
A ball the camera never finds gets no trail. The live tracker retains positions for `--history` seconds,
alongside the buffered camera frames.

On the table's automatic replay, the caption can report a likely pot or scratch after the ball reaches
the pocket. The tracker checks that the ball approached a calibrated mouth and stayed out of sight
while the camera could still see the pocket. If the first clear roll identifies the cue ball, its
disappearance can be marked as a scratch. These observations leave the score and turn alone.

## What fools it
- **Balls hidden for a moment.** A player's arm or body over a ball hides it; when it shows again in the
  same place it has not moved. Touching balls may still be missed if shadows, motion blur or similar
  colours hide their boundaries. A ball that rolls under an arm is lost for those frames, and the shot may
  end early if it stays hidden for longer than `--shot-still`.
- **Racking and placing balls by hand** move balls too. With the table calibrated, the detector looks
  for a hand or arm continuing across a cushion. A ball that appears next to it can keep rolling or
  bump another ball after release. The detector follows that movement separately from a shot until
  the balls settle. A placement can still look like a shot when the camera misses the hand.
- **Shadows.** Someone leaning over the table casts a shadow that differs from the empty table. It is much
  bigger than a ball, so it is no ball, but a ball inside it joins it and is lost for those frames.
- **The lamp off.** A picture less than half or more than twice as light as the empty table (the lamp over
  the table off at night, the camera covered) has no balls at all. If the live picture stays more than twice
  as bright for a full learning window, the app learns a new reference. Keep the table clear when turning
  the lamp on after a dim calibration.
- **The light changes for good** (a lamp replaced, daylight on the cloth): the empty table's picture no
  longer matches, and parts of the cloth differ from it. Patches as big as the change are no balls, but if
  balls are found where there are none (`/api/layout`), delete `table.json` and restart with the table
  clear.
- **A different cloth colour or a camera that sees beyond the table.** The cloth colour comes from the middle
  of the picture, so cut the picture down to the table with `--crop`; the middle must be cloth.
- **A table learnt wrong.** If something lay over the table for most of the 10 seconds it was learnt in (a
  cover, someone leaning across it), check `cloth.outline` in `/api/layout` for a cut-short edge. A dark
  ball lying in a pocket's mouth the whole time makes that pocket's hole bigger. A ball left against a
  cushion is in the empty table's picture: it is not found, and once it is moved its old spot is found as a
  still ball, until the table is learnt again. Delete
  `table.json` in the `--data` folder and restart the app with the table clear.

Skip and replay-last-shot cover the mistakes.

## Tuning on a clip
For a quick check on footage taken directly from the camera, crop the clip to the table and set the
rotation if needed. For example:

```
python replay/find_shots.py table-clip.mp4 --crop 460,290,1040,740
```

Balls are found by comparing with the empty table, so the clip must start with 10 seconds of the empty
table, or give one: `--empty empty-clip.mp4` (filmed the same way), or `--table` with the `table.json` the app
learnt (with `table-empty.png` next to it) for a clip recorded from the app's own stream. A clip recorded from
`/stream/table/live` already has the running app's crop, rotation and straightening. Use that stream
to match what the detector sees at the table:

```
python replay/find_shots.py real-play.avi --table C:\apps\office-pool-trainer\data\table.json
```

It reads the clip as fast as it can and prints every shot it finds, when it was found and what would be
replayed, plus how many balls it found per frame:

```
shot 1: balls moved 12.3-16.1 s (3.8 s), found at 17.6 s, replay 11.3-16.6 s
shot 2: balls moved 41.0-43.2 s (2.2 s), found at 44.7 s, replay 40.0-43.7 s
balls found per frame: median 9, fewest 4, most 11
```

`--moves` adds a line for every second in which a ball moved (how many at once, in how many frames), which
shows where a shot started, stopped or was cut in two. Compare it with what really happened in the clip:

- **Fewer balls found than are on the table:** look at where they are. The screen's virtual table (key `v`)
  shows which ones on the running app: it draws only the balls that are found, and the table as locked, and
   puts the balls of the game that were not found in a tray under the table. Balls of a colour close to the
   cloth's: lower `--ball-differ`. A ball against a cushion not found: was the table learnt with it lying there (see the
  limits above)? A different camera height changes the ball size: adjust `--ball-min` and `--ball-max`.
- **A ball with the wrong number, or a "?", on the virtual table:** the balls are told apart by colour and by
  how much of them is white (`replay/layout.py`), against the usual colours of a set (`replay/game_kinds.py`).
  The app also checks the centre of a mostly white ball, where shadows and reflected colours at its edge
  are less likely to affect the cue-ball match.
  The camera sees colours a little differently; if a ball is often taken for another, adjust its colour in
  `game_kinds.py` to the one the camera sees (`/api/layout` gives each ball's measured `colour`).
- **Replays of nothing (no ball moved):** something is found as a ball and jitters: look on `/api/layout`
  for a ball where there is none. Raise `--ball-differ` or `--shot-jitter` (if it jitters slowly), or learn
  the table again if the light has changed.
- **Shots missing, or ending while a ball still creeps:** lower `--shot-move`, or raise `--shot-gap`.
- **Two shots merged into one:** lower `--shot-still`.
- **One shot cut in two (a slow ball that nearly stopped):** raise `--shot-still`.

All shot options work the same in `find_shots.py` and `web.py`. On the running app, `/api/status` shows how
many balls are found right now and how many are moving (`shots.balls`, `shots.moving_balls`), and
`/api/layout` shows their positions and the table outline. The virtual table uses the calibrated playing
surface when available. `locked` is false while the table is still being learnt.
Put the options that work into the task on the table PC with `-ExtraArgs` (see [deployment.md](deployment.md)).

## Benchmarking continuous play

Record a continuous clip from the table camera, including breaks, slow rolls, racking, ball placement,
and gaps between shots. Footage from `/stream/table/live` has the same crop and straightening as the
running app. Carry the matching `table.json` and `table-empty.png` together, or use `--empty` with
a separate recording of the empty table made the same way. Leave a few seconds of still footage on
both ends so the detector can start comparing frames and finish the last shot.

Before looking at detector output, write down each actual stroke from the clip. Use the first ball
movement and the final stop or pot, in seconds from the beginning of the file. List shots in order
without overlaps. Keep racking and hand placements unmarked, and use an empty array for footage with
no shots. An optional note helps find the shot later.

```json
[
  {"start": 8.20, "end": 11.70, "note": "break"},
  {"start": 19.10, "end": 20.60, "note": "slow roll along the rail"}
]
```

```sh
python replay/find_shots.py real-play.avi --table data/table.json --annotations marks.json --json results.json
```

Two movement intervals match when they overlap for at least half the shorter interval. Replay padding
is ignored when matching. A marked shot with no match was **missed**. Multiple detector events linked
to one marked shot are a **split**. An event with no marked shot is a **false replay**, and an event
linked to several marked shots is a **merge**. One group can contain both a split and a merge.
The report lists each discrepancy with clip times. The optional JSON keeps all event times, matches,
and detector settings so the same footage and marks can be used to compare changes.

This scores the detector events that can trigger replays. The screen may already be playing another
shot when an event arrives. Video timestamps are treated as evenly spaced at the file's frame rate,
so use a constant-frame-rate recording. Keep office footage on the table PC or share it privately.
Choose a separate output file for the JSON report to preserve the clip, annotations, and calibration.
