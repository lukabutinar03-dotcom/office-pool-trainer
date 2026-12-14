# Comparing fisheye detection

Run from the repository root with the usual Python dependencies installed.

```sh
python replay/compare_detection.py --json comparison.json
```

The tables below record specific past captures and detector versions. Rerun the comparison to
measure the current detector. Use the [shot benchmark](shot-detection.md#benchmarking-continuous-play)
to measure missed or false replays on moving footage.

The five modes receive identical images. Full and partial straightening use the app's OpenCV transform
at strengths 1.0 and 0.7. Both raw modes use the camera crop and rotation before straightening.
Full with original colour keeps the 1.0 detections and maps the colour-sampling circle back to the
camera. It measures each original pixel centre in that circle once, using the existing colour classifier.
All modes use the current 520-pixel detection width.

The tuned raw mode adjusts the acceptable ball diameter at each position. It uses the camera model to
measure local area magnification into the full view and converts that to a diameter scale. The detector
also uses this scale to compare the widths of touching pieces. It caps the raw blob's bounding-box
aspect ratio at 1.8, compared with 2.2 for the existing detector, to account for the smaller stretch
in the raw view. For colour it samples the centre using each blob's measured diameter, so a single
median radius does not determine the sample for balls of different apparent sizes. Both raw modes
share the same calibration and the same foreground subtraction and pocket rules.

The app learns the table geometry from the full-view empty images. The comparison projects its
playing-surface, search and pocket-margin masks into each curved view, where it builds a median background from
the same empty captures processed in that view. This keeps the physical search region comparable and
avoids asking the app's straight-rail calibration to fit curved rails. Full and full with original
colour share a calibration. The offline comparison leaves the live feed, virtual table and replay on
their existing coordinate paths.

Detections are matched to hand annotations in original camera pixels, one-to-one within the same
13-pixel radius by default. The matcher uses positions alone. Unmatched annotations count as misses
and unmatched detections as phantoms. The wrong-label count includes an unknown classifier result for a
matched ball with a known label. The denominator is the number of matched balls with known labels.

Timing includes the frame transform, ball finding and virtual-table ball colour classification. The raw
and partial modes also produce the 1.0 image to account for keeping the presentation and replay view.
Timing excludes file decoding, map construction, calibration, evaluation, virtual-table cloth drawing,
tracking and JPEG encoding. The benchmark uses one OpenCV thread and an untimed warm-up per image and
mode. It rotates mode order across repeats and images and reports p50 and p95 from the individual timed
iterations. Repeats time the same images and contribute only once to accuracy. The JSON includes each
frame's errors and individual timings.

## Camera-frame regression test for #52

Run `pytest -q tests/test_marked_table.py` to score the default calibrated detector.
The lossless fixtures in `tests/frames/marked-table/` contain the same 520-pixel-wide
straightened images that reach the ball finder. Six empty frames calibrate the table.
Four different empty frames and 20 occupied frames cover three stationary layouts.
The expected centres come from the hand marks in original camera coordinates, projected
into the detector image. Each expected centre must match a different detection within
3.5 detector pixels. Pytest reports misses and extra centres by frame and runs in CI.
The same test module checks that the detector can recover the individual balls in a tight 15-ball
rack using a pair of occupied and empty camera crops.

On these frames, main at `03a809b` found all 136 marked ball observations, with one
extra on the cloth and three at the same rail spot. Checking foreground contrast against
the pixels immediately around each isolated candidate retained all 136 and removed all
four extras. This set measures stationary positions. Moving balls and player occlusion
need separate footage.

## Rerun with the detector from main at a7672ae

On 8 December 2026 the comparison used the same four proxy frames and the same 18 original-camera
frames and annotations as the earlier runs below. The curved views also project the calibrated pocket
circles and outer jaws used by the updated detector. Every mode found all 118 annotated instances on
the original images, and every mode misclassified all 26 confirmed labels.

| Mode | Proxy misses / phantoms | Proxy wrong labels out of 12 | Original phantoms | Original p50 / p95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| Full (1.0) | 0 / 1 | 1 | 1 | 48.27 / 55.84 |
| Partial (0.7) | 0 / 1 | 1 | 7 | 62.68 / 72.47 |
| Raw | 1 / 1 | 3 | 8 | 43.95 / 52.10 |
| Tuned raw | 0 / 1 | 1 | 8 | 43.44 / 51.07 |
| Full with original colour | 0 / 1 | 1 | 1 | 48.65 / 56.64 |

Keep full straightening for live detection. Both raw modes produced seven additional false detections
across the original frames. Original-pixel colour sampling gave the same label error count as full
straightening. The original-camera timings use 20 repeats per frame on the table PC while the test
suite was running. Absolute timings across runs reflect different workloads.

### Cue and stripe verification on 8 December 2026

The final classifier recognises white surfaces under warm light and discounts cue evidence
when a bright coloured band is visible outside the centre. The live tracker uses the same
surface evidence on each detected blob. On the original frames all five modes correctly
labelled the 14 pocket-side cue observations and the six observations each of the 1 and 9.

Six new original-camera frames recorded a separately confirmed layout. The cue was near the
upper-left long rail, the 9 against the right cushion, and the 1 in open cloth in the lower
right. Scoring used the previous empty-table reference and the same 13-pixel matching radius.

| Mode | New confirmed labels correct | New annotated balls missed | New extra detections |
| --- | ---: | ---: | ---: |
| Full (1.0) | 18 / 18 | 0 | 3 |
| Partial (0.7) | 15 / 15 | 3 | 0 |
| Raw | 12 / 12 | 6 | 0 |
| Tuned raw | 12 / 12 | 6 | 4 |
| Full with original colour | 18 / 18 | 0 | 3 |

The live tracking path was also run from a fresh start on each of the three occupied
layouts. It identified the cue on the third frame of each and all 30 confirmed labels
from then on were correct. All modes retained the correct cue label on six separate
cue-only frames. Stationary accuracy here does not measure identity through a shot.

### First correction for the solid yellow 1

In the second original layout, the median BGR sample from the solid yellow 1 was about
(0, 159, 255) on the first frame. Its better-lit half measured (0, 185, 255), closer to the
yellow reference (0, 194, 242). Measuring bright pigments from the better-lit half after
excluding white highlights identified the 1 in all six frames in all five modes. Dark pigments
retain the median. The original-frame error count fell from 26/26 to 20/26 for each mode.

On the first frame of that layout, the cue and yellow 9 both had zero measured white share.
Both appeared yellow near the pockets. The cue was missed as an identity on all 14 frames and
the 9 on all six. A separate cue-only placement with a projected empty reference retained all
six correct cue labels in every mode. Proxy label counts and the real straightened baseline
also held steady. The later verification above includes a second confirmed yellow-pair placement.

## Live-play follow-up on 9 December 2026

A replay of 932 frames covering about 100 seconds exposed two issues. An artefact in the
saved empty-table reference merged four separate balls into one foreground region. Cleaning
the interior of the saved reference when loading it recovered all four balls in each of the
40 opening frames. Total detections went from 10 or 11 to 14 or 15 of the 15 visible balls,
with zero extra detections there. The saved calibration files are left untouched.

Between 26 and 32 seconds, two stationary stripes alternated as the reported 9. The classifier
now withholds the number when multiple stripe candidates have near-equal colour and pattern
scores. It withheld the 9 throughout that interval. Identifying which physical stripe is the
9 in that crowded scene remains unverified.

## Historical fixture results

The repository's real empty-table and cushion captures are already straightened and reduced to
520 pixels wide. The comparison inverse-projects them into proxy 1920×1080 camera images. It also draws
an annotated cue, solid and striped balls on the real cloth, then repeats that scene with a smooth
brightness change and a simulated reflection by a pocket. The four proxy frames contain 22 total ball
instances and 12 known labels. A separate baseline runs on the repository's straightened cushion
capture itself and uses a 2.5-pixel tolerance at that fixture's resolution.

Windows, Ryzen 7 7730U, OpenCV 5.1.0, 30 timed repeats per frame.

| Mode | Missed | Phantom | Wrong labels / labeled matches | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full (1.0) | 0 | 1 | 1 / 12 | 30.04 | 34.03 |
| Partial (0.7) | 0 | 1 | 1 / 12 | 39.41 | 44.60 |
| Raw | 0 | 1 | 3 / 12 | 27.22 | 31.12 |
| Tuned raw | 0 | 1 | 1 / 12 | 26.97 | 30.91 |
| Full with original colour | 0 | 1 | 1 / 12 | 30.43 | 34.78 |
| Already-straightened real baseline | 0 | 0 | 1 / 2 | 10.06 | 11.86 |

All five modes found every annotated ball and picked up the simulated reflection. The cue ball in
the real cushion scene was detected with an unknown label in every mode. Untuned raw detection called
the synthetic striped 9 a solid 1 in both synthetic scenes. Tuned raw labeled it 9 in both, matching
the full mode's accuracy across the proxy fixtures with a median around 3 ms lower on this PC.
The separate straightened baseline found all 12
balls without a phantom and also left the cue ball's label unknown.

Keep full straightening and the existing colour sampler as defaults. The small proxy set favours the
source geometry and cannot recover detail or reproduce the original sensor sampling. It does not show
how each mode behaves with real glare, moving balls or the full range of daylight. The live app exposes
only frames after the feed transform. Saved MJPEG frames, including the stationary cue-ball capture,
are already straightened. The proxy run used main at 61abd02, which includes the fixes from PR #62.

## Historical original-camera spot check

On 7 December 2026, a Windows shared read-only camera reader acquired six original 1920×1080
frames while the table app was running. The app retained its camera configuration. All six frames
showed the same stationary cue ball and the same lighting.
[Windows shared camera mode](https://learn.microsoft.com/en-us/uwp/api/windows.media.capture.mediacapturesharingmode).

The table stayed occupied, so the comparison used two approximate empty references. The first
inverse-projected the app's saved straightened empty table into camera space. The second started with
the median of the six original frames and inpainted the cue-ball region. Each mode calibrated in
its own image space from each reference. The second reference suppresses static scene artefacts by
construction.

Every mode found and correctly labeled the cue ball in all six frames, with zero observed phantom
detections under either reference. Times below are medians, with 20 timed repeats per frame on the
table PC. The timing includes generating the 1.0 presentation image in both raw modes.

| Mode | Projected reference, ms | Inpainted reference, ms |
| --- | ---: | ---: |
| Full (1.0) | 28.62 | 28.64 |
| Partial (0.7) | 37.22 | 37.29 |
| Raw | 25.78 | 25.41 |
| Tuned raw | 26.00 | 25.33 |
| Full with original colour | 28.87 | 28.72 |

This confirms the tuned raw pipeline handles the stationary cue in this scene. It covers one
ball position and one lighting condition.

## Historical original-camera test with an empty reference

The [annotation manifest](detection-comparison/live-manifest.json) and
[per-frame results and timings](detection-comparison/live-results.json) cover this run.
Running the manifest requires the original camera captures.

The table was cleared for ten original 1080p empty frames. Six calibrated the modes in their
respective image spaces, and four were held out for scoring. Two stationary layouts exercised
cushions and pocket jaws. The first held eight balls for eight frames. In the second, the solid
yellow ball was moved and the striped yellow ball was placed beside it near the bottom-left
pocket, giving nine balls for six frames. Only the cue ball and the yellow pair had confirmed
identities. The other balls contributed to position scoring.

All five modes found all 118 annotated ball instances across the two layouts. None produced a
phantom on the four held-out empty frames. In the occupied frames the phantoms recurred at two
locations, a reflection on the cloth and a bright pocket edge. Counts are detections across frames,
so a recurring reflection contributes more than once.

| Mode | Missed | Phantom | Wrong labels / labeled matches | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full (1.0) | 0 | 15 | 26 / 26 | 30.53 | 33.24 |
| Partial (0.7) | 0 | 13 | 26 / 26 | 38.70 | 43.47 |
| Raw | 0 | 8 | 26 / 26 | 26.76 | 30.17 |
| Tuned raw | 0 | 16 | 26 / 26 | 26.67 | 29.43 |
| Full with original colour | 0 | 15 | 26 / 26 | 30.69 | 34.12 |

With 20 timed repeats per frame on the table PC, both raw modes were about 4 ms faster at the
median than full straightening. The cue ball by the bottom-right pocket was unknown or reported
as yellow 1. Every mode assigned the striped 9 to yellow 1 and the solid 1 to orange 5 in all six
frames of the second layout. The tuned colour sampler's improvement on the proxy fixture did not
carry over to this placement. Untuned raw produced the fewest phantoms in these two stationary
layouts. Keep the current live setting pending wider evidence from moving balls and different lighting.

## Running with original table frames

Use full-size images taken before the app's crop, rotation and straightening. Keep the lamp on and use
same-camera, same-position empty frames for calibration. Include independently annotated frames with
balls in the open, at cushions and pocket jaws, and touching, along with empty scenes and different
daylight levels. Prefer lossless stills when available. Run each camera setup in its own manifest.
Frame paths are relative to the manifest. Each ball is an original image pixel centre and the
classifier's label as a string. Use null when the identity is unknown and an empty array when the table
has no balls.

```json
{
  "empty": ["empty-01.png", "empty-02.png"],
  "frames": [
    {"image": "cushion.png", "balls": [[525.5, 490.0, "cue"], [1410, 620, "3"]]},
    {"image": "glare-empty.png", "balls": []}
  ]
}
```

```sh
python replay/compare_detection.py captures/manifest.json --json comparison.json
```

The default crop and lens settings match the 1080p table camera. For a different setup pass
the capture's actual crop, lens, tilt and rotation options, and choose a matching radius in original
pixels before comparing modes. Use the same radius for all modes and keep it smaller than typical
ball-centre separation. Use `--kind` for a ball set other than 8-ball.
