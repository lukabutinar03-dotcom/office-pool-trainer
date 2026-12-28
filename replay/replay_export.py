"""Export the archived camera views as a synchronized MP4."""

import math
from collections.abc import Generator, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from typing import BinaryIO, Protocol

import av
import cv2
import numpy as np
from frames import Frame, decode
from replay_archive import CAMERA_FEEDS, SavedReplay

FPS = 30
PLAYBACK_HEIGHT = 540
PLAYBACK_WIDTH = 1920


class TimedReplay(Protocol):
    @property
    def duration(self) -> float: ...

    def frame(self, feed: str, position: float) -> bytes | None: ...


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
    with BytesIO() as output:
        write_mp4(output, (replay,), _camera_samples(replay))
        return output.getvalue()


def stream_mp4(replay: TimedReplay, samples: dict[str, bytes]) -> Iterator[bytes]:
    with _PlaybackBuffer() as output:
        yield from _encode_mp4(output, (replay,), samples, playback=output)


def write_mp4(output: BinaryIO, replays: Iterable[SavedReplay], samples: dict[str, bytes]) -> None:
    for _ in _encode_mp4(output, replays, samples):
        pass


def _camera_samples(replay: SavedReplay) -> dict[str, bytes]:
    return {feed: frames[0][1] for feed, frames in replay.frames.items() if frames}


def _encode_mp4(
    output: BinaryIO,
    replays: Iterable[TimedReplay],
    samples: dict[str, bytes],
    *,
    playback: _PlaybackBuffer | None = None,
) -> Iterator[bytes]:
    feeds = [feed for feed in CAMERA_FEEDS if feed in samples]
    shapes = [decode(samples[feed]).shape for feed in feeds]
    height = shapes[0][0]
    if playback is not None:
        aspect = sum(width / h for h, width, _ in shapes)
        height = min(height, PLAYBACK_HEIGHT, int(PLAYBACK_WIDTH / aspect))
    height = max(2, height // 2 * 2)
    panels = [
        (feed, max(2, round(width * height / h / 2) * 2), playback is not None and h >= height * 2)
        for feed, (h, width, _) in zip(feeds, shapes, strict=True)
    ]
    options = {}
    # Keep the lookahead used by veryfast so quicker motion estimation still produces compact downloads.
    codec = {"preset": "superfast", "x264-params": "rc-lookahead=10:mbtree=1"}
    if playback is not None:
        options = {
            "movflags": "empty_moov+default_base_moof+frag_keyframe+skip_trailer",
            "frag_duration": "100000",
        }
        # Match the codec advertised to MediaSource in screen.js.
        codec = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline", "level": "4.2"}
    with av.open(output, mode="w", format="mp4", options=options) as container:
        stream = container.add_stream("libx264", rate=FPS, options=codec)
        if playback is not None:
            stream.gop_size = 8
        stream.width = sum(width for _, width, _ in panels)
        stream.height = height
        stream.pix_fmt = "yuv420p"
        frames = (frame for replay in replays for frame in _video_frames(replay, panels, height))
        prepared = frames if playback is not None else _prepare_ahead(frames)
        with closing(prepared):
            for frame in prepared:
                container.mux(stream.encode(frame))
                if playback is not None and playback.tell():
                    yield playback.drain()
        container.mux(stream.encode())
    if playback is not None:
        yield playback.drain()


def _prepare_ahead(frames: Iterator[av.VideoFrame]) -> Generator[av.VideoFrame, None, None]:
    """Decode and compose one frame ahead while the export encoder works on the current frame."""
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="replay-export") as worker:
        pending = worker.submit(next, frames, None)
        while (frame := pending.result()) is not None:
            pending = worker.submit(next, frames, None)
            yield frame


def _video_frames(
    replay: TimedReplay, panels: list[tuple[str, int, bool]], height: int
) -> Iterator[av.VideoFrame]:
    # Reuse the decoded image when a slower camera has no new frame. Missing views stay blank.
    previous = {feed: (None, np.zeros((height, width, 3), dtype=np.uint8)) for feed, width, _ in panels}
    for index in range(max(1, math.ceil(replay.duration * FPS))):
        views = []
        for feed, width, use_reduced in panels:
            jpeg = replay.frame(feed, index / FPS)
            cached_jpeg, view = previous[feed]
            if jpeg is not None and jpeg is not cached_jpeg:
                view = _fit_panel(_playback_frame(jpeg, use_reduced), width, height)
                previous[feed] = jpeg, view
            views.append(view)
        image = np.hstack(views) if len(views) > 1 else views[0]
        yield av.VideoFrame.from_ndarray(image, format="bgr24")


def _fit_panel(view: Frame, width: int, height: int) -> Frame:
    source_height, source_width = view.shape[:2]
    if (source_width, source_height) == (width, height):
        return view
    scale = min(width / source_width, height / source_height)
    fitted_width = max(1, round(source_width * scale))
    fitted_height = max(1, round(source_height * scale))
    resized = cv2.resize(view, (fitted_width, fitted_height))
    left = (width - fitted_width) // 2
    top = (height - fitted_height) // 2
    return cv2.copyMakeBorder(
        resized, top, height - fitted_height - top, left, width - fitted_width - left, cv2.BORDER_CONSTANT
    )
