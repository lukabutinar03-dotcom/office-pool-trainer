# The table camera

Measured on 2 December 2026 with the 180° fisheye USB camera (shows up in Windows as "HD USB Camera"),
plugged straight into the PC, with OpenCV's default Windows backend (Media Foundation).

## Which mode to use
| Asked for | What we get | Field of view |
|---|---|---|
| 1920x1080 at 30 fps | 1920x1080 at 30 fps | **Full 180° circle** (top and bottom of the circle cut off) |
| 1280x720 at 60 fps | 1280x720 at 60 fps | **Cropped**: a zoomed-in window of the sensor, the edges of the view are lost |
| 1280x720 at 30 fps | 1280x720 at **9 fps** | Falls back to a slow uncompressed mode |

So the app asks for **1080p at 30 fps** by default. We chose a 180° lens because a narrower view came up
short of the table edges, and the 60 fps mode throws that width away again. Try 720p at 60 only if the table
still fits in it once the camera hangs from the lamp.

The app logs what it really gets a few seconds after connecting, for example
`table: 1920x1080 at 30.4 fps`. If the replay looks choppy, check that line first.

## Opening the camera quickly
Media Foundation normally takes about **14 seconds** to open this camera. With the setting
`OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS=0` it takes about 1 second. The app sets it for you. It has to
be set before OpenCV is loaded, so it sits at the very top of `web.py` and `replay.py`. It matters for every start and
every reconnect.

For Windows USB cameras, the app tries Media Foundation first and switches to DirectShow if Media Foundation
cannot open the camera or read its first frame. If an open camera stops delivering frames, the app tries
the other backend first on the next connection. The app log reports which backend delivers frames and the
frame rate it actually gets.

## Load on the PC
Measured with stage 1's `replay.py`, 1080p at 30 fps with a 10 s replay: about 220 MB of memory and about 14% of the CPU (all 16 threads).

## Pointing it the right way
- Upside down? Add `--rotate 180`.
- The fisheye image is a circle. Use `--crop x,y,w,h` to cut the picture down to the table. The camera hangs
  from the lamp since 3 December 2026.

## Straightening the fisheye curve
`--straighten` takes the curve out, so the cushions come out straight instead of bowed. Keep `--crop` as it
was, in the camera's own pixels: the straightened picture shows the cropped part, out to the middle of each
side of the crop (its corners show a little more of the floor). The table PC runs with
`--crop 460,290,1040,740 --straighten`.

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
  (about 1600x930), so JPEG takes a few ms more.

See [Comparing fisheye detection](detection-comparison.md) for the offline detection and colour benchmark.
