import pytest

from replay import parse_args


def test_defaults():
    args = parse_args([])
    assert args.camera == "0" and args.delay == 10 and args.stroke is None
    assert args.screen == (1920, 1080) and args.crop is None
    assert (args.width, args.height, args.fps) == (1920, 1080, 30)
    assert args.straighten is None


def test_straighten_strength_is_optional():
    assert parse_args(["--straighten"]).straighten == 1.0
    assert parse_args(["--straighten", "0.6", "--camera", "test"]).straighten == 0.6
    assert parse_args(["--straighten", "--tilt", "-4.5"]).tilt == -4.5
    assert parse_args(["--straighten", "--lens-centre", "960,540.5"]).lens_centre == (960, 540.5)


def test_all_options():
    args = parse_args(
        ["--camera", "test", "--stroke", "http://phone/video", "--delay", "6", "--crop", "1,2,3,4",
         "--rotate", "180", "--screen", "1280x720", "--fullscreen", "--jpeg-quality", "0"]
    )  # fmt: skip
    assert args.crop == (1, 2, 3, 4) and args.screen == (1280, 720) and args.fullscreen


@pytest.mark.parametrize(
    "argv",
    [
        ["--delay", "0"],
        ["--screen", "big"],
        ["--crop", "1,2"],
        ["--jpeg-quality", "101"],
        ["--table-output-width", "0"],
        ["--rotate", "45"],
        ["--straighten", "0"],
        ["--straighten", "1.5"],
        ["--lens-focal", "0"],
        ["--tilt", "45"],
        ["--lens-centre", "960"],
    ],
)
def test_bad_values_are_rejected(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)
