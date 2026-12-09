import pytest

from src.angle_calculation.calculations import normalize_fe, normalize_ps


@pytest.mark.parametrize(
    ("raw_angle", "expected"),
    [
        (0.0, 0.0),
        (35.0, 35.0),
        (-35.0, 35.0),
        (350.0, 10.0),
        (190.0, 150.0),
    ],
)
def test_normalize_fe_maps_to_hinge_range(raw_angle, expected):
    assert normalize_fe(raw_angle) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("raw_angle", "expected"),
    [
        (0.0, 0.0),
        (45.0, 45.0),
        # Beyond +-90 deg the angle is kept, not folded by 180 deg: a rotation
        # angle has a 360 deg period, so 100 and -80 are different poses.
        (100.0, 100.0),
        (-100.0, -100.0),
        (170.0, 170.0),
        (180.0, 180.0),
        (-180.0, 180.0),
        (190.0, -170.0),
        (-190.0, 170.0),
        (360.0, 0.0),
        (433.0, 73.0),
        (-347.0, 13.0),
    ],
)
def test_normalize_ps_wraps_to_full_turn(raw_angle, expected):
    assert normalize_ps(raw_angle) == pytest.approx(expected)


def test_normalize_ps_is_continuous_inside_the_anatomical_range():
    # Regression: the old 180 deg fold turned a smooth pass through 90 deg
    # into a jump from +90 to -90 (session 9f659b03, t = 102.8 s).
    import numpy as np

    raw = np.linspace(60.0, 120.0, 601)
    wrapped = np.array([normalize_ps(a) for a in raw])
    assert np.abs(np.diff(wrapped)).max() < 1.0
