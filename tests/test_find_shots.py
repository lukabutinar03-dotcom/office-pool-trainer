import json
import os

import cv2
import pytest
from find_shots import find_shots, learn_table, main, parse_args, read_frames, report
from frames import make_transform
from shot_replay import ClipSettings
from shots import ShotSettings
from sources import TestPatternSource


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clip(tmp_path):
    """16 s of the test pattern at 15 fps: shots at 2 and 10 s."""
    t = FakeTime()
    source = TestPatternSource(320, 180, 15, t.clock, t.sleep, first=2.0, period=8.0)
    path = str(tmp_path / "table.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 15, (320, 180))
    for _ in range(16 * 15):
        writer.write(source.read())
    writer.release()
    return path


def test_finds_the_shots_in_a_clip(clip):
    shots, counts = find_shots(read_frames(clip, make_transform()), 15, ShotSettings())
    assert [round(shot.start) for _, shot in shots] == [2, 10]
    text = report(shots, counts, ClipSettings(), 15, moves=True)
    assert text.startswith("shot 1: balls moved 2.1-") and "shot 2: balls moved 10.1-" in text
    assert "  2 s: up to 1 balls moving, in 14 frames" in text  # the first frame of the second has none yet
    assert text.endswith("balls found per frame: median 1, fewest 1, most 1")


def test_report_without_shots():
    assert report([], [], ClipSettings()) == "no shots found"


def test_benchmarks_a_clip_with_annotations(clip, tmp_path, monkeypatch, capsys):
    marks = tmp_path / "marks.json"
    marks.write_text('[{"start": 2, "end": 3}, {"start": 6, "end": 7, "note": "short shot"}]')
    output = tmp_path / "results.json"
    monkeypatch.setattr(
        "sys.argv", ["find_shots.py", clip, "--annotations", str(marks), "--json", str(output)]
    )

    main()

    text = capsys.readouterr().out
    assert "2 marked, 2 detected, 1 missed, 0 split, 1 false replays, 0 merged" in text
    assert "Missed marked shot 2 at 6.00-7.00 s (short shot)" in text
    result = json.loads(output.read_text(encoding="utf-8"))
    assert [shot["marks"] for shot in result["detected"]] == [[1], []]
    assert result["fps"] == 15
    assert result["duration"] == 16


def test_args():
    args = parse_args(["clip.mp4", "--crop", "1,2,3,4", "--shot-still", "2"])
    assert (args.clip, args.crop, args.shot_still) == ("clip.mp4", (1, 2, 3, 4), 2.0)
    with pytest.raises(SystemExit):
        parse_args(["clip.mp4", "--json", "result.json"])


@pytest.mark.parametrize("input_name", ["annotations", "clip", "empty", "table", "table_image"])
def test_benchmark_output_cannot_overwrite_an_input(tmp_path, input_name, capsys):
    inputs = {
        "annotations": tmp_path / "marks.json",
        "clip": tmp_path / "clip.avi",
        "empty": tmp_path / "empty.avi",
        "table": tmp_path / "table.json",
        "table_image": tmp_path / "reference.png",
    }
    inputs["annotations"].write_text("[]", encoding="utf-8")
    inputs["table"].write_text('{"empty": "reference.png"}', encoding="utf-8")
    for name in ("clip", "empty", "table_image"):
        inputs[name].write_bytes(b"input to preserve")
    original = inputs[input_name].read_bytes()
    reference = (
        ["--empty", str(inputs["empty"])] if input_name == "empty" else ["--table", str(inputs["table"])]
    )
    with pytest.raises(SystemExit):
        parse_args(
            [
                str(inputs["clip"]),
                "--annotations",
                str(inputs["annotations"]),
                "--json",
                str(inputs[input_name]),
                *reference,
            ]
        )
    assert "--json must differ from the benchmark inputs" in capsys.readouterr().err
    assert inputs[input_name].read_bytes() == original


def test_benchmark_output_cannot_be_a_hard_link_to_annotations(tmp_path, capsys):
    marks, report_path = tmp_path / "marks.json", tmp_path / "report.json"
    marks.write_text("[]", encoding="utf-8")
    os.link(marks, report_path)
    with pytest.raises(SystemExit):
        parse_args(["clip.avi", "--annotations", str(marks), "--json", str(report_path)])
    assert "--json must differ from the benchmark inputs" in capsys.readouterr().err


def test_the_table_is_learnt_from_a_clip_of_the_empty_table():
    from test_shots import table

    lock = learn_table((table() for _ in range(11 * 15)), 15, ShotSettings())
    assert lock is not None and lock.area is not None and lock.area.search is not None
    assert learn_table((table() for _ in range(5 * 15)), 15, ShotSettings()) is None  # too short


def test_clip_analysis_rejects_a_mismatched_calibration():
    from test_shots import table

    settings = ShotSettings()
    empty = table()
    lock = learn_table([empty] * 22, 2, settings)
    assert lock is not None
    calibration = lock.area
    with pytest.raises(OSError, match="but the supplied calibration is"):
        find_shots([empty, empty[:-20]], 2, settings, lock)
    assert lock.area is calibration


def test_the_table_comes_from_an_empty_clip_or_the_apps_file_not_both():
    assert parse_args(["clip.mp4", "--table", "data/table.json"]).table == "data/table.json"
    assert parse_args(["clip.mp4", "--empty", "empty.mp4"]).empty == "empty.mp4"
    with pytest.raises(SystemExit):
        parse_args(["clip.mp4", "--empty", "empty.mp4", "--table", "data/table.json"])
