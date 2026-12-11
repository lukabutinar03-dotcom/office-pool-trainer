import pytest
from shot_benchmark import benchmark_report, load_marks, score_shots
from shots import Shot


def test_reports_missed_split_false_and_merged_shots():
    marks = [
        (Shot(2, 4), "clean"),
        (Shot(6, 8), "slow roll"),
        (Shot(10, 15), "occlusion"),
        (Shot(20, 21), ""),
        (Shot(22, 23), ""),
    ]
    detected = [
        (5.7, Shot(2.2, 4.2)),
        (12.5, Shot(10, 11)),
        (16.5, Shot(13, 15)),
        (19.5, Shot(17, 18)),
        (25, Shot(20, 23.5)),
    ]

    result = score_shots(marks, detected)

    assert result["summary"] == {
        "marked": 5,
        "detected": 5,
        "missed": 1,
        "split": 1,
        "false_replays": 1,
        "merged": 1,
    }
    assert [mark["detections"] for mark in result["expected"]] == [[1], [], [2, 3], [5], [5]]
    assert [shot["marks"] for shot in result["detected"]] == [[1], [3], [3], [], [4, 5]]
    text = benchmark_report(result)
    assert "Missed marked shot 2 at 6.00-8.00 s (slow roll)" in text
    assert "Split marked shot 3 at 10.00-15.00 s (occlusion) into detections 2, 3" in text
    assert "False replay from detection 4 at 17.00-18.00 s" in text
    assert "merged marked shots 4, 5" in text


def test_a_detection_only_grazing_a_mark_counts_as_a_false_replay():
    result = score_shots([(Shot(3, 5), "")], [(7.4, Shot(4.9, 5.9))])
    assert result["summary"]["missed"] == 1
    assert result["summary"]["false_replays"] == 1


def test_a_no_shot_clip_still_counts_false_replays():
    result = score_shots([], [(3, Shot(1, 1.5))])
    assert result["summary"]["false_replays"] == 1
    assert result["summary"]["missed"] == 0


@pytest.mark.parametrize(
    ("data", "error"),
    [
        ("{}", "array"),
        ('[{"start": 2, "end": 1}]', "finite seconds"),
        ('[{"start": true, "end": 5}]', "finite seconds"),
        ('[{"start": 2, "end": Infinity}]', "finite seconds"),
        ('[{"start": 0, "end": 2}, {"start": 1, "end": 3}]', "overlaps or precedes"),
    ],
)
def test_invalid_annotations(tmp_path, data, error):
    marks = tmp_path / "marks.json"
    marks.write_text(data, encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        load_marks(marks)
