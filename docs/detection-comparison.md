# Comparing fisheye detection

Run from the repository root with the usual Python dependencies installed.

```sh
python replay/compare_detection.py --json comparison.json
```

The four modes receive identical images. Full and partial straightening use the app's OpenCV transform
at strengths 1.0 and 0.7. Raw detection uses the camera crop and rotation before straightening.
Full with original colour keeps the 1.0 detections and maps the colour-sampling circle back to the
camera. It measures each original pixel centre in that circle once, using the existing colour classifier.
All four modes use the current 520-pixel detection width and ball settings.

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

## Fixture results

The repository's real empty-table and cushion captures are already straightened and reduced to
520 pixels wide. The comparison inverse-projects them into proxy 1920×1080 camera images. It also draws
an annotated cue, solid and striped balls on the real cloth, then repeats that scene with a smooth
brightness change and a simulated reflection by a pocket. The four proxy frames contain 22 total ball
instances and 12 known labels. A separate baseline runs on the repository's straightened cushion
capture itself and uses a 2.5-pixel tolerance at that fixture's resolution.

Windows, Ryzen 7 7730U, OpenCV 5.1.0, 30 timed repeats per frame.

| Mode | Missed | Phantom | Wrong labels / labeled matches | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full (1.0) | 0 | 1 | 1 / 12 | 29.42 | 32.54 |
| Partial (0.7) | 0 | 1 | 1 / 12 | 38.27 | 41.99 |
| Raw | 0 | 1 | 3 / 12 | 25.95 | 28.97 |
| Full with original colour | 0 | 1 | 1 / 12 | 30.10 | 33.04 |
| Already-straightened real baseline | 0 | 0 | 1 / 2 | 10.24 | 11.49 |

All four modes found every annotated ball and all four picked up the simulated reflection. The cue ball
in the real cushion scene was detected with an unknown label across the four modes. Sampling original
pixels did not recover it. The raw mode also called the synthetic striped 9 a solid 1 in both
synthetic scenes. The separate straightened baseline found all 12 balls without a phantom and also
left the cue ball's label unknown.

Keep full straightening and the existing colour sampler as defaults. The small proxy set favours the
source geometry and cannot recover detail or reproduce the original sensor sampling. It does not show
how each mode behaves with real glare, moving balls or the full range of daylight. The live app exposes
only frames after the feed transform. Saved MJPEG frames, including the stationary cue-ball capture,
are already straightened. No original table frames were available from the saved captures or the
running app's read-only interface. The live camera and application configuration were left alone. This
run used main at 61abd02, which includes the independently merged fixes from PR #62.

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
