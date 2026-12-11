"""Gyro bias that drifts during a session: rest anchors + linear interpolation."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.processing.axes import ACC_COLUMNS, GYRO_COLUMNS
from src.processing.bias import BiasEstimate, estimate_bias, estimate_bias_track, remove_gyro_bias_track
from src.processing.load import split_by_role
from src.processing.pipeline import run_pipeline
from src.processing.segments import assign_segments
from src.processing.timebase import map_to_session_time
from src.processing.axes import to_filter_frame
from tests.synthetic import ANCHOR_UPTIME_S, SensorSpec, simulate_session, static_upper_arm

ZERO_POSE_T = 3.0
DRIFT = (4e-4, -2e-4, 1e-4)  # rad/s per s: 0.036 rad/s on x after 90 s
BIAS_B = (-0.012, 0.008, 0.02)


def bump(t, start, periods, freq, amp):
    """amp * (1 - cos) for whole periods: starts and ends at rest with zero rate."""
    t = np.asarray(t, dtype=float)
    inside = (t >= start) & (t <= start + periods / freq)
    return np.where(inside, amp * (1 - np.cos(2 * np.pi * freq * (t - start))), 0.0)


def fe(t):  # rest 0-6, move 6-38, rest 38-48, move 48-80, rest 80-90
    return 20 + bump(t, 6, 8, 0.25, 20) + bump(t, 48, 8, 0.25, 15)


def ps(t):
    return bump(t, 6, 4, 0.125, 15) - bump(t, 48, 4, 0.125, 20)


def drifting_session():
    spec_b = SensorSpec("B", device_start_s=2410.5, drift_ppm=-25.0, gyro_bias=BIAS_B, gyro_bias_drift=DRIFT)
    return simulate_session(90.0, fe, ps, spec_b=spec_b, upper_arm=static_upper_arm)


def prepared(packets, role):
    seg, _ = assign_segments(split_by_role(packets)[role])
    timed, _ = map_to_session_time(seg, ANCHOR_UPTIME_S)
    return to_filter_frame(timed)


def test_track_follows_a_drifting_bias():
    samples = prepared(drifting_session().packets, "B")
    track = estimate_bias_track(samples, estimate_bias(samples, ZERO_POSE_T))

    assert track.to_dict()["n_anchors"] >= 3  # zero pose, mid rest, end rest
    windows = np.asarray(track.anchor_windows)
    assert ((windows[:, 0] >= 38) & (windows[:, 1] <= 48.5)).any()
    assert (windows[:, 1] >= 88).any()
    # True bias is linear in time, so the interpolation is right everywhere.
    t = np.array([3.0, 20.0, 43.0, 65.0, 85.0])
    truth = np.asarray(BIAS_B) + np.outer(t - 0.3, DRIFT)  # drift starts at the first sample
    np.testing.assert_allclose(track.at(t), truth, atol=0.003)


def test_track_corrected_gyro_has_no_bias_left_at_rest():
    samples = prepared(drifting_session().packets, "B")
    track = estimate_bias_track(samples, estimate_bias(samples, ZERO_POSE_T))
    out = remove_gyro_bias_track(samples, track)
    t = out["t_s"].to_numpy()
    for lo, hi in [(40, 46), (82, 89)]:
        m = (t > lo) & (t < hi)
        assert np.abs(out[GYRO_COLUMNS].to_numpy()[m].mean(axis=0)).max() < 0.002


def still_samples(gyro_rate, duration=60.0, hz=100.0):
    t = np.arange(0.0, duration, 1 / hz)
    n = len(t)
    rng = np.random.default_rng(1)
    frame = pd.DataFrame({"t_s": t, "break_before": np.zeros(n, dtype=bool)})
    frame[ACC_COLUMNS] = np.array([0.0, 0.0, 9.81]) + rng.normal(0, 0.02, (n, 3))
    frame[GYRO_COLUMNS] = np.asarray(gyro_rate(t)) + rng.normal(0, 0.0015, (n, 3))
    return frame


def initial(bias):
    return BiasEstimate(gyro_bias=bias, found=True, from_zero_pose=True, window_start_s=0.0, window_end_s=2.0)


def test_slow_turn_about_the_vertical_is_not_an_anchor():
    # From 10 s on the sensor turns steadily at 3 deg/s about the vertical:
    # quiet gyro, constant acc direction, but not rest.
    def rate(t):
        g = np.zeros((len(t), 3))
        g[:, 2] = np.where(t >= 10, np.radians(3.0), 0.0)
        return g

    track = estimate_bias_track(still_samples(rate), initial((0.0, 0.0, 0.0)))

    assert np.abs(track.at(np.array([30.0, 59.0]))).max() < 0.002
    assert all(end <= 10.5 for _, end in track.anchor_windows)


def test_no_initial_bias_gives_an_empty_track():
    no_rest = BiasEstimate(gyro_bias=(0.0, 0.0, 0.0), found=False, from_zero_pose=False, reason="no_window")
    track = estimate_bias_track(still_samples(lambda t: np.zeros((len(t), 3))), no_rest)

    assert track.to_dict()["n_anchors"] == 0
    np.testing.assert_array_equal(track.at(np.array([1.0, 50.0])), 0.0)


def test_pipeline_angles_return_to_the_start_despite_bias_drift():
    session = drifting_session()
    result = run_pipeline(
        session.packets,
        uptime_anchor_s=ANCHOR_UPTIME_S,
        stopped_uptime_s=ANCHOR_UPTIME_S + 90.0,
        zero_pose_uptimes=[ANCHOR_UPTIME_S + ZERO_POSE_T],
    )
    angles = result.angles
    end = angles[(angles["t_s"] > 82) & (angles["t_s"] < 89) & angles["valid"]]
    assert end["fe_deg"].abs().max() < 3.0
    assert end["ps_deg"].abs().max() < 3.0
    assert result.quality["sensors"]["B"]["bias_track"]["n_anchors"] >= 3
