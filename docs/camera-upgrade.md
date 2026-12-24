# Camera upgrade investigation

See the [five-camera comparison](camera-comparison.md#five-cameras-at-96-cm) for the 96 cm shortlist,
both Lindy extenders and the latest app FPS benchmark. The wider investigation below covers other
mount positions, camera types and connection options.

**Use the centered lamp position at about 96 cm if the lens can point straight down there.** The existing
100 ± 2 cm position also works in the model with the wide 4:3 camera. With the extender replaceable,
trial the **ELP U3GS05B10C-KH120** in its full-height 60 fps mode on a short USB 3.0 connection first.
The [USB 3 link options](camera-comparison.md#usb-3-link-for-the-lamp) include a powered extender for
the existing Cat6. Add a low second view if the goal is stroke feedback.

## What the office setup is delivering

- The installed 180° USB fisheye covers the whole table at 1920×1080 at 30 fps. Its 1280×720 mode reaches
  60 fps by cropping the sensor and losing table coverage. The usual crop uses about 1,000 raw pixels
  across before remapping. The 1570×902 straightened image has more output pixels, but interpolation
  cannot recover missing detail. The [existing camera tests](camera.md) document these modes.
- On 23 December 2026 the running app reported one connected feed, `table`. The scheduled task used the
  standard crop and full straightening, with no fixed exposure, white-balance or gain flags. Recent starts
  at that framing logged **17.6–30.3 fps** after transformation and JPEG encoding. Three short loopback
  samples from the existing live endpoint delivered **21.1, 26.7 and 27.1 fps** at 1570×902, with
  95th-percentile gaps of 63–78 ms and a mean JPEG size of about 126 KiB. Two extra samples during a
  concurrent offline detector run delivered **10.7–12.0 fps**. This measures the app's output and shows
  why to test under load. It cannot locate where frames are lost or establish the rate during a game.
- The [prior hardware review](https://github.com/lukabutinar03-dotcom/office-pool-trainer/issues/129)
  documents glare near pockets, drifting ball colours and a camera mounted to the lamp. The
  [detector comparison](detection-comparison.md) found full straightening gave the best overall behaviour
  on the tested original captures. Keep it as the reference when testing the current camera.
- The [capture path](../replay/feed.py) transforms and JPEG-encodes each frame, then runs the overhead
  detector on the same thread. The browser samples those frames as MJPEG. The
  [detector settings](shot-detection.md) default to a 520-pixel image. New optics can reduce blur and
  improve the detector's input even at 520 px. The wider input needed to preserve small stripe and
  pocket detail is a separate experiment. [Full-game recording](../replay/game_recording.py) currently
  downsizes the overhead view to fit 1280×720. [Saved replay MP4 export](../replay/replay_export.py)
  samples clips at 30 fps.
- I ran the marked-shot benchmark against the existing 102-second office clip on the current main branch.
  It found both marked shots with zero extra, split or missed replays. The clip has only two shots, so it
  checks the comparison workflow and leaves plenty of room for a stronger test set.

## Lens coverage and mounting height

The saved fisheye calibration estimates which lenses can cover the table. I used the installed crop and
the fitted 498 px focal length. At full straightening and zero tilt, the projected
coordinate divided by the focal length is the tangent of that ray's angle. I mapped the registered table
coordinates back into those rectilinear coordinates. The centred estimate places the lens over the middle
of each set of bounds. The allowance around the cloth adds 5% of its measured width and height at each edge.

| What has to fit | Centred lens, same height | Existing optical axis, same height |
| --- | ---: | ---: |
| Registered pocket centres and mouths, using the calibration's pocket search circles | 111° horizontal × 78° vertical | 112° × 87° |
| Cloth with framing margin | **112° × 80°** | **113° × 92°** |

At the reported 100 cm height, the centred angles imply a padded footprint of roughly **2.97 × 1.67 m**.
That footprint comes from the fitted camera geometry. Measure the physical rails and pocket margins to
verify it. For the existing taped lamp position, use **113° horizontal × 92° vertical** as the fit target.
For the [centered 96 cm position](camera-comparison.md#centered-lamp-position-at-96-cm), use **114° × 82°**.
Check where the new camera's lens sits relative to the old one. A different housing can shift the lens
even with the same mounting surface. All six pockets and the outer rails should remain visible.

Measure the outside rail-to-rail footprint with pocket clearance, and the distance from the lens to the
cloth at the proposed mount. For a centred rectilinear lens, required horizontal FOV is
`2 × atan(covered width / (2 × height))`. Use the same equation with covered depth for vertical FOV.
Use the larger height implied by the two lens angles. For example, a **2.80 × 1.55 m** footprint already
including framing margin needs **109° × 76° at 1.00 m**, or **90° × 58° at 1.40 m**. These are illustrative dimensions. A 90° diagonal rectilinear webcam at 16:9 is about 82° horizontal and
52° vertical. In this example it needs about **1.60 m**. Buy for both axes at the actual video mode.
Check a still from the supplier if its wide lens has appreciable distortion. [Edmund Optics on field of view and working distance](https://www.edmundoptics.com/knowledge-center/application-notes/imaging/6-fundamental-parameters-of-an-imaging-system/).

## Hardware worth testing at the existing position

The [expanded model comparison](camera-comparison.md) includes additional USB and PoE options, coverage
stress tests and a processing benchmark using the existing break footage.

The enclosed **ELP ELP-USBGS5MP01-BH120** is the option for keeping the original USB 2.0 extender.
ELP lists a roughly 125° horizontal
lens, a 4:3 colour global-shutter sensor, and **2592×1944 at 50 fps** in MJPEG over USB 2.0. If the
reported horizontal angle describes the full image and the lens is rectilinear, 4:3 implies roughly
**110° vertical**. ELP does not publish that vertical figure. Verify corner sharpness and all six pockets
with a full frame at the existing position, then verify delivery over the actual extender. Start at
full-height 50 fps. The wider 60 fps modes can sacrifice vertical coverage. The 41 mm square case is
worth checking against the available surface on the light. [ELP mini-case specifications](https://www.elpcctv.com/elp-5mp-50fps-1080p-60fps-global-shutter-usb-camera-with-125-degree-no-distortion-lens-mini-case-p-532.html).

| Option | Useful role and buying condition |
| --- | --- |
| **Borrow a phone and tripod** | Cheapest second angle for stroke coaching. Put it diagonally off a short rail, around cue/hand height, far enough back to see the cue tip, bridge hand and elbow. Compare several positions with shots from both sides. A wired camera makes more sense once the view earns a permanent place. |
| **Logitech Brio 4K** | A straightforward wired stroke camera at 1080p60. It also offers 4K30. Logitech quotes 90° diagonal and 82.1° horizontal at its widest setting. Its EU page showed roughly €110 on promotion against a €170 list price. It would need a centred overhead mount around **1.71 m above the cloth** for the estimated padded bounds. [Specifications](https://support.logi.com/hc/en-ca/articles/31952740030999-Specification-BRIO-4K), [EU pricing](https://www.logitech.com/en-eu/shop/p/brio-4k.960-001718). |
| **ELP ELP-USB4KCAM30H-H120** | USB 3.0 overhead alternative if the format and the view fit. ELP lists roughly **124° horizontal**, adjustable exposure and white balance, and 4K60 or 1440p60 over MJPEG/H.264. Its own table lists **4K15 in YUY2**. Ask for the **vertical FOV** in the selected mode. At 16:9, a rectilinear 124° horizontal view implies only about **93° vertical**, very close to the estimated 92° needed at the taped position. Get a full-frame sample or a return window. Verify sharpness at the table distance and coverage at 1440p60 and 4K60 separately, including all six pockets. Aim to run 1440p60 first if it covers the same area, then test 4K30/60 offline. [ELP mode table](https://www.elpcctv.com/4k-usb30-hdmi-camera-module-with-120-degree-no-distortion-lens-p-414.html). |
| **ELP ELP-USBGS5MP01-BL170 / BL180** | Enclosed global-shutter fisheye alternatives if the BH120 misses rails or pockets. ELP lists approximately **155°** and **200° horizontal** respectively, with **2592×1944 at 50 fps** using MJPEG over USB 2.0. Start with the narrower lens that passes the coverage test and recalibrate for the new fisheye. [ELP fisheye mini-case options](https://www.elpcctv.com/5mp-fisheye-global-shutter-usb-webcam-2592x1944-50fps-2592x1440-60fps-high-speed-camera-for-golf-p-534.html). |
| **ELP ELP-USB4KCAM30H-L185** | Wider USB 3.0 fisheye option if a new cable run is available. ELP lists approximately **190° horizontal** and **1440p60 or 4K60** using MJPEG. Check the actual vertical view, lock exposure and recalibrate. [ELP USB 3.0 fisheye specifications](https://www.elpcctv.com/4k-usb30-hdmi-camera-module-with-fisheye-190-degree-lens-p-416.html). |
| **ELP ELP-USB4KHDR01-L170** | Low-mount detail upgrade with a possible way to keep the USB 2.0 route. ELP lists 170° horizontal and 4K30 MJPEG over USB 2.0. Trial it over the actual extender. It keeps the fisheye calibration work and the 30 fps time sampling. Choose it only if the priority is sharper replay at a constrained mount. [ELP specifications](https://www.elpcctv.com/elp-4k-38402160-30fps-usb-camera-module-with-fisheye-lens-wide-angle-170-degree-p-175.html). |
| **Arducam B0495** | Colour global-shutter USB 3.0 option for a cue-impact close-up. The mode table gives **1920×1200 at 50 fps**, or 80 fps at 960×600. Stock lens is **82° × 66°**, requiring a centred overhead mount around **1.71 m above the cloth** for the estimated padded bounds. The M12 lens can be changed, but wider optics may give away the corner detail that prompted the upgrade. [Arducam datasheet](https://cdn.arducam.com/downloads/datasheet/B0495_AR0234_Global_Shutter_USB3.0_Camera_Module_Datasheet.pdf#page=3). |
| **Reolink RLC-811A PoE** | Comparison for an independent higher mount. Its widest setting is **105° × 55°** and its main stream is **4K25** with RTSP. The vertical limit calls for a centred mount around **1.61 m above the cloth**. Verify near focus, fast exposure control and recovery after a network interruption before committing. Manufacturer EU listings showed roughly €104–130, before mount and PoE power. [Specifications](https://reolink.com/us/product/rlc-811a/), [EU pricing](https://reolink.com/es/product/rlc-811a/?attribute_pa_version=1-pack-black). |
| **Axis M4328-P / Q3538-LVE PoE** | Two distinct wired trials. The **M4328-P** fits a low-position fisheye trial with a **182° × 182°** lens, a 2992×2992 overview and up to 25/30 fps depending on mode and region. Its stereographic lens needs matching dewarping or calibration. The **Q3538-LVE** is the higher-mount candidate at up to **103° × 56.4°**, requiring a centred mount around **1.56 m above the cloth**. Axis specifies 4K50/60 with wide dynamic range disabled, or 25/30 fps with it enabled. Confirm focus distance before buying. [M4328-P datasheet](https://www.axis.com/dam/public/8f/26/9e/datasheet-axis-m4328-p-panoramic-camera-en-US-424450.pdf), [Q3538-LVE datasheet](https://www.axis.com/dam/public/a1/bf/83/datasheet-axis-q3538-lve-dome-camera-en-US-506834.pdf). |
| **Basler ace 2 a2A2448-75ucBAS** | Industrial option if reliable short exposures and hard-shot tracking justify a camera integration project. Colour global shutter, 2448×2048 at roughly 72–75 fps. Basler lists it at **€649 net** before a suitable lens, USB 3.0 cabling and a pylon/GenICam adapter in the app. [Basler specifications](https://docs.baslerweb.com/a2a2448-75ucbas), [list price](https://www.baslerweb.com/en/shop/a2a2448-75ucbas/). |

The [installed Lindy 42680 extender](https://int.lindy.com/usb-c4/usb-extension-c222/50m-cat-6-usb-2-0-extender-p10990)
is USB 2.0. For a USB 3.0 camera, trial a short direct connection first. The **Lindy 43410** extends USB 3.0
over up to 40 m of Cat6 and can power the remote endpoint from the PC side. A powered active USB 3.0
cable is an alternative if a new run is easy. For PoE, reuse the Cat6 as Ethernet by replacing the
extender boxes with an Ethernet link and PoE power source. Verify the cable and connectors for that use.
A wired RTSP feed still adds camera encode, transport and PC decode latency. Measure it with the stream mode
you will actually run. [Lindy 43410](https://www.lindy.eu/Action-81/100m-Cat-6A-USB-3-2-Gen-1-HDBaseT-Extender), [Axis network video latency white paper](https://whitepapers.axis.com/en-us/latency-in-live-network-video-surveillance).

## Settings and second-camera choices

**Light and exposure first.** Use an even, diffused table light and repeat the same test with daylight
controlled and again in a normal daytime session. Lock focus when possible. Set white balance under the
table lamp, then keep it fixed. Set exposure and use the minimum gain that gives a clean picture. Check
for brightness bands and frame-to-frame colour shifts at each shutter setting. The existing Windows
controls can try `--exposure -7` (1/128 s) and `-8` (1/256 s) with fixed white balance, subject to camera
support. Confirm the settings in the app log and in the picture. For new hardware, trial **1/250–1/500 s**
for normal play and **1/500–1/1000 s** for breaks if the lighting allows it. A global shutter prevents
line-by-line skew. Exposure duration still controls smear. [Current camera controls](camera.md#fixing-the-exposure-and-white-balance), [Basler on exposure and gain](https://docs.baslerweb.com/optimizing-image-quality).

| Example ball speed | Travel between frames at 30 / 60 fps | Smear during 1/128 / 1/500 s exposure |
| --- | ---: | ---: |
| 3 m/s | 100 / 50 mm | 23 / 6 mm |
| 8 m/s | 267 / 133 mm | 63 / 16 mm |

These are illustrative speeds. The distance between samples explains gaps in a trail. Travel during the
exposure explains the streak inside one image. A 60 fps mode with a long exposure can still blur the cue
ball. A sufficiently short shutter at 30 fps can give crisp snapshots with large jumps between them.

**One overhead and one stroke camera.** The app already accepts a second USB index or local stream as
`--stroke`. It can display it beside the table picture and include it in shot replays. The overhead feed
alone drives shot detection and table tracking. Start with a phone as a placement trial or a wired Brio
for permanent use. Keep the shot angle away from people and space outside the table as far as practical.
The USB feeds currently share requested width, height and fps, while table exposure controls apply to the
table feed. Separate capture modes are worth adding when the overhead and stroke cameras need different
settings. [Feed configuration](../replay/options.py).

**Two overhead views of the same table.** Consider overlapping views only if a good single camera still
loses balls behind players or has visibly poor pocket detail. With two cameras, map detections separately
to common table coordinates, associate the same ball across the overlap, and handle seams near cushions,
occlusion and camera loss. Frames are currently stamped with the PC clock after read, transform and JPEG
encoding. Matching those timestamps alone cannot establish that two cameras saw an impact together.
Test alignment with a brief light pulse or visible contact point in both views. Aim for at most one frame
of relative error for coaching, and tested shared capture timing for fusing fast trajectories.
Keep clips tied to the same shot and preserve fixed-delay playback eligibility when changing timestamp
handling. [Feed timestamps](../replay/feed.py), [replay history](../replay/shot_replay.py).

## Trial and decision

1. **Measure and establish the baseline.** Measure both tables if the hardware will be moved between them.
   Record a short marked session with the existing camera and normal lighting at the taped lamp position.
   Repeat with daylight controlled and exposure and white balance locked. Use stable illumination, camera
   logs, a repeatable camera position and a fresh empty-table calibration for each camera setup.
2. **Trial one primary candidate.** Test the KH120 in 2592×1944 at 60 fps MJPEG on a short direct USB 3.0
   connection, then over the proposed extender at the same lens position. Test the BH120 in 2592×1944
   at 50 fps if the original USB link is being kept. If the workload is too high, check whether
   2048×1536 preserves the same view. Confirm the actual pixel format, coverage and unique frame rate.
   The Windows capture code requests width, height and fps but has no explicit pixel-format
   selection, so check both Media Foundation and DirectShow if negotiation falls back. For an Ethernet
   trial at the taped height, use the panoramic option and set exposure in the camera itself.
3. **Compare like for like.** Record 20–30 marked shots per setup, including breaks, slow rolls, balls
   against each rail, all six pockets, stripes, similar snooker colours where applicable, bent-over players,
   ball-in-hand and racking. With the new camera, compare the default 520-pixel detector input against a
   640- or 780-pixel input using matching empty references. Record actual capture and served frame rates,
   frame-gap percentiles, misses and false replays, continuity of trails, identity errors, and CPU, archive
   and playback behaviour during a game. Use the existing [marked-shot benchmark](shot-detection.md#benchmarking-continuous-play).
4. **Accept based on the actual outcome.** Treat all six pocket mouths staying visible as a hard requirement.
   For a 50/60 fps upgrade, aim for at least 90% of the target as unique delivered frames in a sustained
   session, with fewer missed ball observations around cushions and fewer gaps through fast shots than the
   baseline. Check that the selected saved shot plays correctly and that fixed-delay playback does not expose
   a frame early. A 4K25/30 camera can pass as a sharpness or reliability upgrade if those gains are measurable.
   Add the stroke angle after judging a few blind replay comparisons with players.

## Processing budget

I timed 70 JPEG encodes at quality 85 per size, after five warm-up frames, with OpenCV 5.1.0 on the
office PC. The input was one resized empty-table image. The test excluded capture, decode, detection,
browser delivery and disk writes.

| Image size | JPEG encode median | JPEG encode p95 |
| --- | ---: | ---: |
| 1570×902 | 3.3 ms | 4.1 ms |
| 1920×1080 | 4.8 ms | 5.9 ms |
| 2560×1440 | 8.4 ms | 9.7 ms |
| 3840×2160 | 18.7 ms | 20.2 ms |

4K60 brings eight times the input pixels per second of 1080p30. In this test, full-frame 4K JPEG
encoding alone exceeded the 16.7 ms budget for 60 fps. A 1440p60 trial leaves more room for capture
and detection. If high-resolution input proves valuable, crop before encoding and benchmark separate
capture, detector and display resolutions. Use the actual camera, gameplay and saved replays for the
final decision. Rapid camera modes and short exposure under the installed lamp still need on-table
verification. The review used the existing live feed and recordings without writing settings.
