# The table camera

Measured on 2 December 2026 with the 180° fisheye USB camera (shows up in Windows as "HD USB Camera"),
plugged straight into the PC, with OpenCV's default Windows backend (Media Foundation).

## Which mode to use
| Asked for | What we get | Field of view |
|---|---|---|
| 1920x1080 at 30 fps | 1920x1080 at 30 fps | **Full 180° circle** (top and bottom of the circle cut off) |
| 1280x720 at 60 fps | 1280x720 at 60 fps | **Cropped**: a zoomed-in window of the sensor, the edges of the view are lost |
| 1280x720 at 30 fps | 1280x720 at **9 fps** | Falls back to a slow uncompressed mode |

The installed camera uses **1080p at 30 fps**, the app default. The 180° lens covers the table at the
mounted height. The 720p mode at 60 fps crops out part of that view.

The app logs the capture resolution and the frame rate it delivers a few seconds after connecting. If
framing or resizing changes the dimensions, the log also shows the output size. For example,
`table: 3840x2160 at 29.8 fps (output 1600x900)`. If the replay looks choppy, check that line first.

For a higher-resolution camera, `--table-output-width 1600` keeps the requested capture mode but shrinks
the table image after framing and before JPEG buffering. This can reduce processing time at the cost of
detail in the live view and new replays and game recordings. It preserves the aspect ratio and never upscales.
In the web app, the cap must be at least `--shot-width` (520 pixels by default) to preserve the configured
shot-detection resolution. The app keeps the full framed resolution by default. After changing the output
width, start the app with the table clear so it can learn the new calibration.

## Trying a higher capture rate

For a camera mode that supports 60 fps, request its width and height with `--width` and `--height`
and add `--fps 60 --background-detection` to `replay/web.py`. For example, to try the installed
camera's cropped 60 fps mode with a fresh framing, run:

```powershell
python replay/web.py --width 1280 --height 720 --fps 60 --background-detection
```

The background detector takes the newest frame whenever it is ready, so it may skip some observations
of fast-moving balls or miss a short shot under load. If the detector finishes after the shot footage
has left the buffer, the app still registers the detected shot and skips its replay. The feed publishes
and buffers every frame it reads and forwards it to the game recorder at the configured framing. Check
the measured rate in the app log. At 60 fps the camera and per-frame processing have about 16.7 ms per
frame, and the replay buffers hold about twice as many frames per second as at 30 fps. Use framing and
calibration that match the camera mode. The installed camera's full-table mode is 1080p at 30 fps.

## Opening the camera quickly
Media Foundation normally takes about **14 seconds** to open this camera. With the setting
`OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS=0` it takes about 1 second. The app sets it for you. It has to
be set before OpenCV is loaded, so it sits at the very top of `web.py` and `replay.py`. It matters for every start and
every reconnect.

For Windows USB cameras, the app tries Media Foundation first and switches to DirectShow if Media Foundation
cannot open the camera or read its first frame. If an open camera stops delivering frames, the app tries
the other backend first on the next connection. The app log reports which backend delivers frames and the
frame rate it actually gets.

## Fixing the exposure and white balance
By default the camera sets its own exposure and white balance. It changes them with the daylight and with
what is on the table, and the cloth's and the balls' colours drift with them (on 4 December part of the cloth
moved 4 to 6 hue steps, #38). Telling balls apart by colour, snooker most of all, needs the colours to stay put
(#129). Three options fix them, each on its own; any left out stays automatic:

- `--exposure`: in the backend's own unit. On Windows this is log2 of seconds: `-6` is 1/64 s, `-7` is
  1/128 s. A shorter exposure blurs moving balls less but makes the picture darker.
- `--white-balance KELVIN`: a colour temperature, for example `4000` under a warm lamp.
- `--gain`: brightens a short exposure, at the cost of noise.

The app sets them every time it connects, and logs what the camera reports for each, for example
`camera 0 (DirectShow): exposure set to -6 (camera reports -6)`. Refused settings are logged and the camera
keeps streaming. On V4L2, if the mode was switched to manual and the value is refused, the app tries to
restore the previous mode. White balance requires a colour-temperature control.

To find the values, start with the room lit as usual and the lamp on. Try exposures from `-5` to `-8` until the
cloth is evenly lit with no white patches on the balls, then a white balance that makes the cue ball look white,
and only then add gain if the picture is too dark. Include the existing crop and straightening options
when updating the app task. For example, add the controls to
`-ExtraArgs '--crop 469,300,1002,722 --straighten --exposure -6 --white-balance 4000'`.
Pass the other current task options again too. If the new settings change the look of the cloth
permanently, [relearn the empty table](deployment.md#what-is-where-on-the-pc).

## Load on the PC
Measured with stage 1's `replay.py`, 1080p at 30 fps with a 10 s replay: about 220 MB of memory and about 14% of the CPU (all 16 threads).

## Pointing it the right way
- Upside down? Add `--rotate 180`.
- The fisheye image is a circle. Use `--crop x,y,w,h` to cut the picture down to the table. The camera hangs
  from the lamp since 3 December 2026.

## Straightening the fisheye curve
`--straighten` takes the curve out, so the cushions come out straight instead of bowed. Keep `--crop` as it
was, in the camera's own pixels: the straightened picture shows the cropped part, out to the middle of each
side of the crop (its corners show a little more of the floor). For the office table, use
`--crop 469,300,1002,722 --straighten` to trim the floor and keep all six pockets in view.
Changing the crop makes the app learn the table again at startup, so clear the balls before restarting.

- The lens model: an "equidistant" fisheye, 498 pixels per radian, centred at **966.7, 603.7** in the
  1920x1080 image. The centre is not the middle of the image: it sits about 60 px lower. Fitted on
  3 December 2026 on a full frame: each candidate lens straightened the picture, and the one where all four
  cushions came out flattest won (each within 5 px of straight, and square to within 0.25 degrees).
- A first try assumed the centre was the middle of the image. The top cushion then still bowed by about
  30 px and the table looked narrower at the far end. A wrong lens centre looks like a tilted camera.
- If the camera is moved or replaced, fit it again: `--lens-centre X,Y` and `--lens-focal` set the lens
  (smaller focal straightens more). A full frame shows the lens's image circle, which helps find the
  centre roughly.
- `--tilt DEGREES` is for a camera that really hangs tilted towards one end of the table, so the table
  looks narrower at one end even with the lens right. More widens the top of the picture. Ours does not need
  it.
- `--straighten 0.7` keeps a little of the curve. The edges are then stretched less, so balls near the
  cushions stay rounder and sharper. `1` (the default) makes straight lines straight.
- It costs about 5 ms a frame (1080p camera, the crop above), and the straightened picture is larger
  (about 1570x900), so JPEG takes a few ms more.

See [Comparing fisheye detection](detection-comparison.md) for the offline detection and colour benchmark.

See the [camera upgrade investigation](camera-upgrade.md) for coverage, hardware and an on-table
trial plan, the [five-camera comparison](camera-comparison.md#five-cameras-at-96-cm) for app FPS
with both Lindy extenders, and the [equipment price list](camera-kit-prices.md) for kit totals.
