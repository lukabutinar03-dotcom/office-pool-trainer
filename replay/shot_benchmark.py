"""Score shot events against hand-marked motion in a continuous clip."""

from __future__ import annotations

import json
import math
from pathlib import Path

from shots import Shot

MATCH_FRACTION = 0.5


def load_marks(path: Path) -> list[tuple[Shot, str]]:
    """Read an ordered array of shot intervals in seconds from the start of the clip."""
    data = json.loads(path.read_text(encoding="utf-8-sig"), parse_int=float)
    if not isinstance(data, list):
        raise ValueError("annotations must be an array of shots")
    marks: list[tuple[Shot, str]] = []
    for number, item in enumerate(data, 1):
        if not isinstance(item, dict) or set(item) - {"start", "end", "note"}:
            raise ValueError(f"marked shot {number} must have start, end and optionally note")
        start, end, note = item.get("start"), item.get("end"), item.get("note", "")
        if not all(type(t) is float and math.isfinite(t) for t in (start, end)) or not 0 <= start < end:
            raise ValueError(f"marked shot {number} needs finite seconds with 0 <= start < end")
        if marks and start < marks[-1][0].end:
            raise ValueError(f"marked shot {number} overlaps or precedes the previous shot")
        if not isinstance(note, str):
            raise ValueError(f"marked shot {number} note must be text")
        marks.append((Shot(start, end), note))
    return marks


def score_shots(marks: list[tuple[Shot, str]], shots: list[tuple[float, Shot]]) -> dict:
    """Link pairs that share at least half the shorter interval, keeping splits and merges visible."""
    expected = [
        {"number": number, "start": shot.start, "end": shot.end, "note": note, "detections": []}
        for number, (shot, note) in enumerate(marks, 1)
    ]
    detected = [
        {"number": number, "start": shot.start, "end": shot.end, "reported": reported, "marks": []}
        for number, (reported, shot) in enumerate(shots, 1)
    ]
    for mark, (actual, _) in zip(expected, marks, strict=True):
        for detection, (_, found) in zip(detected, shots, strict=True):
            overlap = min(actual.end, found.end) - max(actual.start, found.start)
            if overlap > 0 and overlap >= MATCH_FRACTION * min(actual.duration, found.duration):
                mark["detections"].append(detection["number"])
                detection["marks"].append(mark["number"])

    return {
        "summary": {
            "marked": len(expected),
            "detected": len(detected),
            "missed": sum(not mark["detections"] for mark in expected),
            "split": sum(len(mark["detections"]) > 1 for mark in expected),
            "false_replays": sum(not detection["marks"] for detection in detected),
            "merged": sum(len(detection["marks"]) > 1 for detection in detected),
        },
        "match_fraction": MATCH_FRACTION,
        "expected": expected,
        "detected": detected,
    }


def benchmark_report(result: dict) -> str:
    """Describe each discrepancy with clip times and the event numbers from the report."""
    counts = result["summary"]
    lines = [
        f"Benchmark: {counts['marked']} marked, {counts['detected']} detected, "
        f"{counts['missed']} missed, {counts['split']} split, "
        f"{counts['false_replays']} false replays, {counts['merged']} merged"
    ]
    for mark in result["expected"]:
        matches = mark["detections"]
        when = f"{mark['start']:.2f}-{mark['end']:.2f} s"
        note = f" ({mark['note']})" if mark["note"] else ""
        if not matches:
            lines.append(f"  Missed marked shot {mark['number']} at {when}{note}")
        elif len(matches) > 1:
            numbers = ", ".join(map(str, matches))
            lines.append(f"  Split marked shot {mark['number']} at {when}{note} into detections {numbers}")
    for detection in result["detected"]:
        matches = detection["marks"]
        when = f"{detection['start']:.2f}-{detection['end']:.2f} s"
        if not matches:
            lines.append(f"  False replay from detection {detection['number']} at {when}")
        elif len(matches) > 1:
            numbers = ", ".join(map(str, matches))
            lines.append(f"  Detection {detection['number']} at {when} merged marked shots {numbers}")
    return "\n".join(lines)
