"""Export the archived camera views as a synchronized MP4."""

import math
from io import BytesIO

import av
import cv2
import numpy as np
from frames import decode
from replay_archive import SavedReplay

FPS = 30


def export_mp4(replay: SavedReplay) -> bytes:
    feeds = [name for name in ("table", "stroke") if replay.frames.get(name)]
    shapes = [decode(replay.frames[name][0][1]).shape for name in feeds]
    height = max(2, shapes[0][0] // 2 * 2)
    widths = [max(2, round(width * height / h / 2) * 2) for h, width, _ in shapes]
    with BytesIO() as output:
        with av.open(output, mode="w", format="mp4") as container:
            stream = container.add_stream("libx264", rate=FPS, options={"preset": "veryfast"})
            stream.width = sum(widths)
            stream.height = height
            stream.pix_fmt = "yuv420p"
            for index in range(max(1, math.ceil(replay.duration * FPS))):
                views = []
                for feed, width in zip(feeds, widths, strict=True):
                    jpeg = replay.frame(feed, index / FPS)
                    views.append(cv2.resize(decode(jpeg), (width, height)))
                image = np.hstack(views) if len(views) > 1 else views[0]
                frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                container.mux(stream.encode(frame))
            container.mux(stream.encode())
        return output.getvalue()
