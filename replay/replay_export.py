"""Export the archived camera views as a synchronized MP4."""

import math
from collections.abc import Iterator
from io import BytesIO

import av
import cv2
import numpy as np
from frames import Frame, decode
from replay_archive import SavedReplay

FPS = 30
PLAYBACK_HEIGHT = 540
PLAYBACK_WIDTH = 1920


class _PlaybackBuffer(BytesIO):
    def seekable(self) -> bool:
        # A fragmented MP4 can be written to a non-seekable output. This lets us send
        # each fragment and reuse the buffer without FFmpeg seeking back into it.
        return False

    def drain(self) -> bytes:
        chunk = self.getvalue()
        self.seek(0)
        self.truncate()
        return chunk


def _playback_frame(jpeg: bytes, reduced: bool) -> Frame:
    if reduced:
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
        if frame is None:
            raise ValueError("JPEG decoding failed")
        return frame
    return decode(jpeg)


def export_mp4(replay: SavedReplay) -> bytes:
    return b"".join(_encode_mp4(replay, for_playback=False))


def stream_mp4(replay: SavedReplay) -> Iterator[bytes]:
    return _encode_mp4(replay, for_playback=True)


def _encode_mp4(replay: SavedReplay, *, for_playback: bool) -> Iterator[bytes]:
    feeds = [name for name in ("table", "stroke") if replay.frames.get(name)]
    shapes = [decode(replay.frames[name][0][1]).shape for name in feeds]
    height = shapes[0][0]
    if for_playback:
        aspect = sum(width / h for h, width, _ in shapes)
        height = min(height, PLAYBACK_HEIGHT, int(PLAYBACK_WIDTH / aspect))
    height = max(2, height // 2 * 2)
    widths = [max(2, round(width * height / h / 2) * 2) for h, width, _ in shapes]
    reduced = [for_playback and h >= height * 2 for h, _, _ in shapes]
    # The cameras may capture below 30 fps. Reuse the image while the same JPEG is still on screen.
    previous: dict[str, tuple[bytes, Frame]] = {}
    output = _PlaybackBuffer() if for_playback else BytesIO()
    options = {"movflags": "empty_moov+default_base_moof+frag_keyframe+skip_trailer"} if for_playback else {}
    with output:
        with av.open(output, mode="w", format="mp4", options=options) as container:
            codec = {"preset": "veryfast"}
            if for_playback:
                # Match the codec advertised to MediaSource in screen.js.
                codec = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline", "level": "4.2"}
            stream = container.add_stream("libx264", rate=FPS, options=codec)
            if for_playback:
                stream.gop_size = 8  # Send a playable fragment about every quarter second of video.
            stream.width = sum(widths)
            stream.height = height
            stream.pix_fmt = "yuv420p"
            for index in range(max(1, math.ceil(replay.duration * FPS))):
                views = []
                for feed, width, use_reduced in zip(feeds, widths, reduced, strict=True):
                    jpeg = replay.frame(feed, index / FPS)
                    cached = previous.get(feed)
                    if cached is None or cached[0] is not jpeg:
                        view = _playback_frame(jpeg, use_reduced)
                        if view.shape[:2] != (height, width):
                            view = cv2.resize(view, (width, height))
                        cached = previous[feed] = (jpeg, view)
                    views.append(cached[1])
                image = np.hstack(views) if len(views) > 1 else views[0]
                frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                container.mux(stream.encode(frame))
                if isinstance(output, _PlaybackBuffer) and output.tell():
                    yield output.drain()
            container.mux(stream.encode())
        yield output.getvalue()
