"""Export the archived camera views as a synchronized MP4."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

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
    with TemporaryDirectory() as folder:
        path = Path(folder) / "shot.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (sum(widths), height))
        try:
            if not writer.isOpened():
                raise RuntimeError("Could not open the MP4 encoder.")
            for index in range(max(1, math.ceil(replay.duration * FPS))):
                views = []
                for feed, width in zip(feeds, widths, strict=True):
                    jpeg = replay.frame(feed, index / FPS)
                    views.append(cv2.resize(decode(jpeg), (width, height)))
                writer.write(np.hstack(views) if len(views) > 1 else views[0])
        finally:
            writer.release()
        return path.read_bytes()
