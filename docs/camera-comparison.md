# Camera comparison at 100 cm and 96 cm

See the [camera and equipment price list](camera-kit-prices.md) for priced bundles, individual listings
and items that still need a quote.

## Five cameras at 96 cm

The shortlist uses a camera directly above the table center, 96 cm from the lens to the cloth, and a
9 ft playing surface. The simulation estimated the outer footprint at 3.15 × 1.79 m and compared the
same straightened table crop at 1570 × 902. The ball pixel counts estimate sensor sampling at the same
spot on the table. They depend on the modeled lens and do not measure sharpness or motion blur.

| Camera | Input and rated FPS | Sensor pixels across the sample ball | App FPS on Lindy 42680 (USB 2.0) | App FPS on Lindy 43410 (USB 3.0) |
| --- | --- | ---: | --- | --- |
| Current Accum, straightened | 1920 × 1080 at 30 fps | ~12 | **29.5 measured** | ~30 estimated |
| Enclosed SVPRO AR0234 | 1920 × 1200 at 90 fps in MJPEG | ~34 at 120°, ~30 at 126° | ~24–26 estimated | ~24–26 estimated |
| SVPRO TH120 | 1920 × 1200 at 120 fps on USB 3.0 | ~30 | Up to ~26 by processing time, full-size USB 2.0 mode unverified | ~24–26 estimated |
| ELP IMX415 H120 | 3840 × 2160 at 30 fps in MJPEG | ~63 | ~12–13 estimated | ~12–13 estimated |
| ELP 5 MP H120 | 2592 × 1944 at 60 fps in MJPEG | ~41 | ~17–18 estimated | ~17–18 estimated |

The Accum measurement counts 590 frames delivered by the local live stream over 20 seconds. The
replacement estimates use archived-break processing at each input size and assume a working MJPEG
connection. They exclude hardware and extender verification. The USB 3.0 estimate for the Accum
assumes the same capture mode as on USB 2.0.

Keep the 42680 for this shortlist. The 43410 can enable the TH120's faster capture mode, while
processing throughput on the office PC limits the app rates above. The recommended first check for
the TH120 is a short direct USB 3.0 connection, followed by a separate app throughput test. The
ELP IMX415 H120 is the detail-first option, at a lower estimated app frame rate.

In the 4K archived-break simulation, limiting the output to 1600 pixels wide reduced median decode,
JPEG buffering and detection time from 78.5 ms to 64.8 ms per frame, about 13 to 15 processing fps.
The [proposed output-width option](https://github.com/lukabutinar03-dotcom/office-pool-trainer/pull/169) trades image detail for that speed.

## Wider hardware investigation

**Trial the ELP U3GS05B10C-KH120 first when evaluating full-size 60 fps capture over USB 3.0.** It has a published 2592×1944 mode at
60 fps, so it avoids depending on how much the BH120's wide mode crops. The BH120 remains the option
for keeping the original USB 2.0 extender. **The Reolink FE-P is the first inexpensive PoE model to evaluate** if the existing Cat6
needs to carry Ethernet. Its circular 25 fps feed can cover the table at this height. Its 126 mm diameter
and 293 g weight have to fit the lamp and its mounting hardware. [BH120](https://www.elpcctv.com/elp-5mp-50fps-1080p-60fps-global-shutter-usb-camera-with-125-degree-no-distortion-lens-mini-case-p-532.html), [ELP USB 3.0 mode and lens table](https://www.elpcctv.com/elp-5mp-global-shutter-usb30-camera-mjpeg-60fps-yuy2-60fps-og05b10-no-distortion-lens-86-degree-p-792.html), [Reolink FE-P](https://reolink.com/us/product/fe-p/?attribute_pa_version=1-camera-poe-version).

## USB 3 link for the lamp

For the reported 15–20 m route, the **Lindy 43410** is the first extender to quote. Its specification
explicitly supports **5 Gbit/s USB 3.2 Gen 1** and **up to 40 m on Cat6**, with a direct link between the two
boxes. It supports isochronous USB traffic and power over the category cable, so the single supply can
stay at the PC end. The receiver takes the KH120's short USB-A-to-C data cable. The reviewed German
listings were roughly **€322–329**, before region-specific delivery. Cable grade, couplers and the exact
camera mode still need a test on the installed run. [Lindy specification](https://www.lindy.eu/Action-81/100m-Cat-6A-USB-3-2-Gen-1-HDBaseT-Extender), [Future-X price](https://www.future-x.de/LINDY-Sender-und-Empfaenger-USB-Netzwerk-Extender-USB-3.2-Gen-1-HDBaseT/999883369), [Jacob price](https://www.jacob.de/produkt/lindy-43410-usb-netzwerk-extender-5-gbit-s-schwarz-100501969/).

If a new cable is straightforward to pull, a **20 m hybrid optical USB-A-to-C cable with device power**
can provide SuperSpeed without two extender boxes. Unibrain lists a bus-powered hybrid model.
Check the complete end-to-end length with slack, connector clearance, SuperSpeed compatibility and
power at the lamp. The 15 m Lindy 43229 copper repeater is another option if the measured route with
slack fits its length. [Unibrain hybrid optical cable](https://store.unibrain.com/shop/usb3x-products/usb-3-0-active-optical-cables/20musb-3-1-gen1-hybrid-aoc-type-a-to-type-c-screw-lock/), [Lindy 43229](https://www.lindy.eu/Action-37/15m-USB-3-0-Active-Extension-Pro).

Start with a short USB cable on one of the office PC's SuperSpeed ports. At **2592×1944**, ELP specifies
**60 fps in MJPEG** and **35 fps in YUY2** over USB 3.0. Verify the negotiated link, format, resolution and
unique capture rate before adding the extender. Repeat the test over the installed run and after a
disconnect and reconnect, with the same lens and lighting. Measure the app's delivered rate separately.
A stronger link gives the host access to the intended camera mode. The processing budget below still
limits the app's delivered frame rate. [GEEKOM A5 ports](https://help.geekompc.com/hc/en-us/articles/18581687659535-A5-AMD-Ryzen-7-7730U-United-Kingdom-Specifications-Pricing-and-Availability), [Windows USBView](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/usbview), [ELP capture modes](https://www.elpcctv.com/elp-5mp-global-shutter-usb30-camera-mjpeg-60fps-yuy2-60fps-og05b10-no-distortion-lens-86-degree-p-792.html).

## Coverage and sampling

The model uses the [existing fisheye calibration and measured height](camera-upgrade.md#lens-coverage-and-mounting-height),
including the offset of the taped position. It projects the table margin and all six pocket zones into
each candidate's frame. It checks geometric coverage across a grid of **162** combinations of height
and horizontal offsets of −2, 0 and +2 cm, roll of −3°, 0° and +3°, and focal magnification of 1.00 or
1.05. Every case is weighted equally for this comparison. The count measures the specified test grid.
It does not estimate a probability of fit. It covers the chosen crop margins and ignores lens blur,
flicker, focus, exposure, and occlusion by objects or players.

For lenses without a published vertical angle, the model infers that angle from the stated horizontal
angle and image aspect ratio. Fisheye projections, circular sensor areas, and panoramic stitching are
approximations. The ball values are geometry estimates for a nominal **57.2 mm** ball, sampled in the
middle and near four corners. They use the smallest modeled diameter of the five projected ball circles.
Camera footage can resolve fewer pixels of useful detail than the ideal model suggests.

| Camera and mode | Nominal pocket zones visible | Full margin in stress grid | Smallest ball sample |
| --- | ---: | ---: | ---: |
| Existing raw fisheye, 1920×1080 at 30 | 6/6 | 162/162 | 12 px |
| ELP BH120, 2592×1944 at 50 | 6/6 | 162/162 | 40 px |
| ELP BH120, simulated wide 2592×1440 at 60 | 6/6 | 33/162 | 40 px |
| ELP KH120 USB 3.0, 2592×1944 at 60, 125° lens | 6/6 | 162/162 | 40 px |
| ELP KH110 USB 3.0, 2592×1944 at 60, 115° lens | 6/6 | 72/162 | 49 px |
| ELP BL170, 2592×1944 at 50 | 6/6 | 162/162 | 23 px |
| ELP BL180, 2592×1944 at 50 | 6/6 | 162/162 | 18 px |
| ELP IMX415 H120, 2560×1440 at 60 | 6/6 | 27/162 | 40 px |
| ELP IMX678 L32, 3840×2160 at 60, 130° lens | 6/6 | 156/162 | 53 px |
| Reolink FE-P, 2560×2560 at 25 | 6/6 | 162/162 | 19 px |
| Dahua EBW81242-AS-S2, 4000×3000 at 25 | 6/6 | 162/162 | 22 px |
| Hanwha XNF-9010RV, 3008×3008 at 25 | 6/6 | 162/162 | 20 px |
| Axis M4328-P, 2992×2992 at 25 | 6/6 | 162/162 | 21 px |
| Reolink Duo 3 PoE, 7680×2160 at 20 | 2/6 | 0/162 | — |
| Reolink RLC-811A, 3840×2160 at 25 | 0/6 | 0/162 | — |
| Axis Q3538-LVE, 3840×2160 at 50 | 0/6 | 0/162 | — |
| Arducam B0495 stock lens, 1920×1200 at 50 | 1/6 | 0/162 | — |
| Logitech Brio 4K overhead, 3840×2160 at 30 | 0/6 | 0/162 | — |

The BH120 and KH120 each retained at least **5.7%** of their simulated frame dimension as clearance to
the closest edge. The wide BH120 had just **1.5% nominal clearance**. Before selecting a 60 fps mode, get
a full-frame sample with the exact lens, codec, and sensor mode. The wide BH120 calculation assumes a
centered vertical crop. The manufacturer does not document how that mode reads the sensor.

## Centered lamp position at 96 cm

Moving the lens to the middle of the table at approximately **96 cm** reduces the required vertical
field of view from **92° to 82°**, despite lowering it 4 cm. The horizontal requirement rises slightly
from **113° to 114°** because the same table width is closer. The centered calculation assumes the
optical axis is straight down over the center of the padded footprint. The same 162-case tolerance grid
applies around each mount, so centered height varies from 94 to 98 cm in the test.

| Camera and mode | Current position, 100 cm | Centered position, 96 cm |
| --- | ---: | ---: |
| ELP BH120, full-height 50 fps | 162/162 | 162/162 |
| ELP BH120, modeled wide crop at 60 fps | 33/162 | 162/162 |
| ELP KH120, full-height USB 3.0 at 60 fps | 162/162 | 162/162 |
| ELP KH110, narrower USB 3.0 lens at 60 fps | 72/162 | 24/162 |
| ELP H120, 1440p60 | 27/162 | 162/162 |
| ELP IMX678 L32, 4K60 | 156/162 | 162/162 |
| Reolink FE-P, circular 25 fps | 162/162 | 162/162 |
| Reolink RLC-811A, 4K25 | 0/162 | 0/162 |

The centered position is most useful for **16:9** modes. The BH120's modeled 60 fps crop has **9.2%**
nominal clearance there, up from **1.5%**. It still has only **1.1%** clearance in the worst tested case,
so verify the real sensor crop and all six pockets with an uncropped frame. The 4:3 50 fps mode remains
the easiest first trial for the BH120. The narrower KH110 loses margin in the centered position because
horizontal framing is already tight. Recapture the empty-table calibration if the current or a new
camera moves. [Calibration procedure](deployment.md#what-is-where-on-the-pc).

## Additional hardware and what to verify

| Candidate | Specs that affect this setup | Fit and integration |
| --- | --- | --- |
| **ELP U3GS05B10C-KH120 / KH110** | Colour global shutter. ELP lists 2592×1944 at 60 MJPEG or 35 YUY2 over USB 3.0. Case is 42×42×36 mm. Choose the **KH120** suffix for 125° horizontal. KH110 is 115°. | The manufacturer also lists fast MJPEG under USB 2.0, with 1 fps YUY2 at full resolution. Treat the short USB 3.0 connection as the reference and measure both modes and the long extender. [ELP](https://www.elpcctv.com/elp-5mp-global-shutter-usb30-camera-mjpeg-60fps-yuy2-60fps-og05b10-no-distortion-lens-86-degree-p-792.html). |
| **ELP U3GS05B10C-KL170 / KL180** | Same 5 MP USB 3.0 platform with 158° or 195° horizontal fisheye lenses. | Keep these as lens options if the low-distortion lens clips actual rails. Refit the fisheye map. [ELP lens table](https://www.elpcctv.com/elp-5mp-global-shutter-usb30-camera-mjpeg-60fps-yuy2-60fps-og05b10-no-distortion-lens-86-degree-p-792.html). |
| **ELP U3CAM4K60-L32** | Larger 1/1.8-inch Sony IMX678 rolling-shutter sensor. ELP lists 4K60 MJPEG over USB 3.0, 4K30 over USB 2.0 and a 130° horizontal L32 lens option. | Good candidate for detail if light or optics on the BH120 disappoint. The nearby **L39** SKU has a narrower 120° lens. Confirm vertical angle and which modes crop the larger sensor. The office PC workload makes 4K60 a stretch. [ELP IMX678 mode and lens table](https://www.elpcctv.com/elp-4k-usb30-camera-module-large-sensor-118-imx678-type-c-connector-with-m12-39mm-lens-120-p-705.html). |
| **Kayeton KYT-U500-M3GS5** | Colour global shutter, manual focus, USB 3.0 UVC. Lists 2592×1944 at 60 MJPEG or 10 YUY2, and 1600×1200 at 60 in both formats. | Request a quote with measured angles on both axes at 2592×1944. The 1.7 and 1.9 mm options are leads. Focal length alone cannot establish fisheye coverage. [Kayeton specification](https://www.kayetoncctv.com/Product/Info/1728?cid=0&page=1). |
| **Arducam OG05B10 USB 3.0 colour** | 2592×1944 at up to 25 fps according to Arducam, despite using the same sensor family as some faster ELP units. | Consider for a detail-first or close-up setup. Require exact M12 lens coverage and a mode table before using it overhead. [Arducam enclosed camera](https://www.arducam.com/arducam-5mp-og05b10-color-global-shutter-usb-3-0-camera-with-enclosure.html). |
| **Reolink FE-P PoE** | 180° on both axes, 2560×2560 at 25 fps, RTSP and 802.3af PoE. Its German shop showed around €136 promotional and €160 list. | Physically larger than the USB modules. Verify that RTSP delivers the circular overview, that close focus is sharp, and that exposure stays short enough for acceptable blur. [Specifications](https://reolink.com/us/product/fe-p/?attribute_pa_version=1-camera-poe-version), [EU pricing](https://reolink.com/de/product/fe-p/?attribute_pa_version=1-pack-black). |
| **Dahua IPC-EBW81242-AS-S2** | 185° horizontal × 180° vertical. 4000×3000 at 25 fps, 3280×2480 at up to 30 fps. Manual shutter is listed. | PoE detail and exposure-control alternative. Check the precise suffix, near focus, actual image-circle size and raw versus dewarped stream. [Dahua AS-S2 specifications](https://www.dahuasecurity.com/be/products/network-products/network-cameras/WizMind-Series/Panoramic-Series/Fisheye/IPC-EBW81242-AS-S2%3DS2). |
| **Hanwha XNF-9010RV** | 187° on both axes. Square 3008×3008 overview option and 25/30 fps via H.264/H.265 at 50/60 Hz. Large MJPEG mode is slower. | Wide coverage plus manual white-balance and shutter controls. The 1.1 kg, 160 mm housing makes this a different mechanical installation from a miniature lamp camera. [Hanwha specifications](https://www.hanwhavision.com/en-ca/products/product-details/XNF-9010RV), [projection](https://www.hanwhavision.com/in/news-events/article/60074). |
| **Hikvision DS-2CD63C5G0-IVS / IVS(D)** | 12 MP fisheye. US IVS sheet lists 4000×3000 at 20 fps. Regional IVS(D) page gives 180° on both axes and 0.2 m near focus. | Treat these as different suffixes and markets. Confirm the local unit's mode and lens before comparing rates. [US IVS data sheet](https://www.hikvision.com/content/dam/hikvision/usa/data-sheet/fisheye-panovu/DS-2CD63C5G0-IVS.pdf), [IVS(D) specifications](https://pro-av.hikvision.com/mena-en/products/IP-Products/Network-Cameras/Panoramic-Series/ds-2cd63c5g0-ivs-d-/). |
| **Reolink Duo 3 PoE** | 7680×2160 at 20 fps. Stitched from two lenses, **180° horizontal × 55° vertical**. | The published vertical angle and the simulated crop make it a poor match for the overhead mount. [Reolink Duo 3 specifications](https://reolink.com/us/product/reolink-duo-3-poe/). |
| **Basler ace 2 a2A2448-105g5cBAS / Allied Vision Alvium G5-511** | Colour 5 MP industrial global shutter over 5GigE. Basler lists approximately 106 fps. Allied Vision lists up to 79 fps under its documented byte-rate conditions and supports PoE. | Requires a matching wide lens, multi-gigabit path, and a GigE Vision/GenICam adapter in the app. A 180° nominal industrial C-mount lens is available for this sensor class, but confirm horizontal and vertical angles and useful corner detail as a lens-and-sensor pair. [Basler](https://docs.baslerweb.com/a2a2448-105g5cbas), [Allied Vision](https://www.alliedvision.com/en/products/area-scan-cameras/alvium/alvium-g5/view/1192), [Towin lens](https://www.towinlens.com/product/fisheye-lens-c02211828m10). |
| **The Imaging Source DFK 33UX547** | Colour 2448×2048 global shutter at up to 74 fps over USB3 Vision. | Industrial USB alternative if frame timing and an interchangeable lens justify the cost. Requires SDK integration and a suitable wide C/CS-mount configuration. [The Imaging Source](https://www.theimagingsource.com/en-us/product/industrial/33u/dfk33ux547/). |
| **Raspberry Pi Camera Module 3 Wide / Global Shutter Camera** | Module 3 Wide is 102° × 67° despite 120° diagonal marketing. The interchangeable-lens Global Shutter Camera reaches 1456×1088 at 60 fps. | Module 3's stock lens is too narrow for the current lamp. A Pi plus wide lens and streaming could work, but the Global Shutter Camera trades ball detail for speed and requires another host. [Module 3 brief](https://pip-assets.raspberrypi.com/categories/786-raspberry-pi-camera-module-3/documents/RP-008151-DS-1-camera-module-3-product-brief.pdf), [Global Shutter Camera](https://www.raspberrypi.com/products/raspberry-pi-global-shutter-camera/). |
| **GoPro HERO13 Black** | High-speed onboard recording. Official webcam and live-stream specifications top out at 1080p30. | Worth borrowing for standalone slow-motion footage. The USB webcam path offers limited gain for live overhead ball tracking. [GoPro specifications](https://gopro.com/en/us/shop/cameras/buy/hero13black/CHDHX-131-master.html?option-id=HERO13SB-SO&tab=tech-specs). |

The manufacturer pages for the ELP variants gave no reliable single-unit price. Quote the full SKU and
lens suffix and request an unscaled sample in the intended MJPEG mode. A camera with the same sensor or
a listing that only says “120°” can ship a different lens or sensor crop.

## Real PC benchmark and live stream

An independent 26-second loopback sample of the running table app delivered **26.6 fps** and a **63 ms**
95th-percentile inter-frame gap. The mean served JPEG was **126.4 KiB**, about **27.6 Mbit/s** for one
local viewer. The read-only status endpoint showed one connected feed. These are served frames, which
include app processing and delivery.

For a heavier workload, I took 72 consecutive frames from around 54.8 s of the archived break clip.
I resampled the existing footage into each simulated sensor frame, surrounded the table with a flat
background, encoded it as MJPEG at quality 85, and then timed the serial **JPEG decode → output JPEG
encode → 520-pixel shot detection** path with OpenCV 5.1.0 and the app's Python detector on the Ryzen
7 7730U. Each row measures 60 frames after 12 warm-up frames. Both variants run detection on the
same table region. The cropped variant encodes only that region. This is a processing benchmark using
real footage at simulated camera sizes. It excludes device negotiation, actual camera compression,
RTSP/H.264 buffering and decode, fisheye remap, browser rendering, archive, and full-game recording.

| Input and target mode | Full encode median / p95 | Table crop median / p95 | Serial frame budget |
| --- | ---: | ---: | ---: |
| 1570×902 at 30 fps, reference | 35.6 / 39.0 ms | — | 33.3 ms |
| 1600×1200 at 50 fps | 34.9 / 38.9 ms | 33.4 / 39.4 ms | 20.0 ms |
| 2048×1536 at 50 fps | 47.1 / 53.3 ms | 38.7 / 49.3 ms | 20.0 ms |
| 2592×1944 at 50 fps | 53.9 / 59.3 ms | 49.2 / 54.1 ms | 20.0 ms |
| 2592×1944 at 60 fps | 53.3 / 57.3 ms | 53.8 / 58.2 ms | 16.7 ms |
| 3840×2160 at 60 fps | 75.8 / 81.7 ms | 71.6 / 80.1 ms | 16.7 ms |

The break sequence's detection alone took roughly **23–29 ms per frame** across these runs. Encoding
excludes camera transport: at 2592×1944 the generated full replay JPEG averaged 191 KiB, compared
with 148 KiB for the table crop. These sizes characterize this input and the app JPEG setting, not
the bitrate a new camera will send over USB. Windows can also choose the wrong transport format.
For example, Kayeton lists **60 fps in MJPEG vs 10 fps in YUY2** at the same full resolution.

Buying a faster camera can improve exposure, geometry and captured detail. For smooth 50–60 fps replays
through the current app, the benchmark supports testing a lower display resolution and moving detection
off the capture loop. The app should retain real capture timestamps and the replay's shot association
and configured delay while doing that. Test the exact camera on a short connection, then the extender,
with a dense break, 20–30 marked shots and recording enabled. Measure capture, delivered frames,
replay, and ball detection separately. All replacement-camera results here are simulated or based on
published specifications. The live feed and timings came from the existing setup.
