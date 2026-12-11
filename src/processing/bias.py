"""Gyroscope bias from a rest window (instead of "the first N samples").

With a zero-pose event the patient holds still around that moment: search
[zero_pose - 3 s, zero_pose + 3 s] for the 2-3 s window with the lowest gyro
variance. Without a zero pose, use the lowest-variance 2 s window in the first
30 s and flag ``from_zero_pose = False``.

The bias also drifts during a session (sensor warm-up). ``estimate_bias_track``
starts from that first estimate and adds every later window of real rest as an
anchor; ``remove_gyro_bias_track`` subtracts the bias interpolated linearly
between anchors (held constant before the first and after the last).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from src.processing.axes import ACC_COLUMNS, GYRO_COLUMNS
from src.processing.settings import (
    ACC_REST_TOLERANCE,
    GRAVITY_MS2,
    GRID_HZ,
    NO_ZERO_POSE_SEARCH_S,
    NO_ZERO_POSE_WINDOW_S,
    REST_ANCHOR_BIAS_TOL,
    REST_ANCHOR_MAX_BIAS_RATE,
    REST_ANCHOR_MAX_GYRO_STD,
    REST_ANCHOR_MAX_TILT_DEG,
    REST_ANCHOR_STEP_S,
    REST_ANCHOR_WINDOW_S,
    REST_MAX_GYRO_STD,
    REST_MIN_SAMPLE_FRACTION,
    REST_WINDOW_LENGTHS_S,
    REST_WINDOW_STEP_S,
    ZERO_POSE_SEARCH_HALF_WIDTH_S,
)


@dataclass(frozen=True)
class BiasEstimate:
    gyro_bias: tuple[float, float, float]
    found: bool  # False -> no usable rest window, bias = 0 (see `reason`)
    from_zero_pose: bool
    window_start_s: float | None = None
    window_end_s: float | None = None
    gyro_std: float | None = None  # rad/s, mean per-axis std in the window
    acc_norm: float | None = None  # |mean acc| in the window (m/s^2)
    acc_rest_ok: bool | None = None  # acc_norm within tolerance of g
    reason: str | None = None  # why no bias was applied

    def to_dict(self) -> dict:
        return asdict(self)


def find_rest_window(
    t: np.ndarray,
    gyro: np.ndarray,
    breaks: np.ndarray,
    search_start: float,
    search_end: float,
    lengths=REST_WINDOW_LENGTHS_S,
    step: float = REST_WINDOW_STEP_S,
    sample_rate_hz: float = GRID_HZ,
) -> tuple[float, float, float] | None:
    """Lowest-variance window (start, end, score) inside [search_start, search_end]."""
    best = None
    for length in lengths:
        min_samples = REST_MIN_SAMPLE_FRACTION * length * sample_rate_hz
        start = search_start
        while start + length <= search_end + 1e-9:
            lo, hi = np.searchsorted(t, [start, start + length])
            if hi - lo >= min_samples and not breaks[lo + 1 : hi].any():
                score = float(np.mean(np.var(gyro[lo:hi], axis=0)))
                # Prefer the longer window on (near) ties.
                if best is None or score < best[2] * 0.999:
                    best = (start, start + length, score)
            start += step
    return best


def estimate_bias(samples: pd.DataFrame, zero_pose_t_s: float | None) -> BiasEstimate:
    """``samples``: one sensor, ordered, with t_s, break_before and filter-frame gyro/acc."""
    t = samples["t_s"].to_numpy(dtype=float)
    gyro = samples[GYRO_COLUMNS].to_numpy(dtype=float)
    acc = samples[ACC_COLUMNS].to_numpy(dtype=float)
    breaks = samples["break_before"].to_numpy(dtype=bool)
    if len(t) == 0:
        return BiasEstimate(gyro_bias=(0.0, 0.0, 0.0), found=False, from_zero_pose=False, reason="no_samples")

    window = None
    from_zero_pose = False
    if zero_pose_t_s is not None:
        window = find_rest_window(
            t,
            gyro,
            breaks,
            zero_pose_t_s - ZERO_POSE_SEARCH_HALF_WIDTH_S,
            zero_pose_t_s + ZERO_POSE_SEARCH_HALF_WIDTH_S,
        )
        from_zero_pose = window is not None
    if window is None:
        window = find_rest_window(
            t, gyro, breaks, t[0], t[0] + NO_ZERO_POSE_SEARCH_S, lengths=(NO_ZERO_POSE_WINDOW_S,)
        )
    if window is None:
        return BiasEstimate(gyro_bias=(0.0, 0.0, 0.0), found=False, from_zero_pose=False, reason="no_window")

    start, end, _ = window
    lo, hi = np.searchsorted(t, [start, end])
    bias = gyro[lo:hi].mean(axis=0)
    gyro_std = float(np.mean(gyro[lo:hi].std(axis=0)))
    acc_norm = float(np.linalg.norm(acc[lo:hi].mean(axis=0)))
    acc_rest_ok = abs(acc_norm - GRAVITY_MS2) <= ACC_REST_TOLERANCE * GRAVITY_MS2
    still = gyro_std <= REST_MAX_GYRO_STD and acc_rest_ok
    return BiasEstimate(
        gyro_bias=tuple(float(v) for v in bias) if still else (0.0, 0.0, 0.0),
        found=still,
        from_zero_pose=from_zero_pose,
        window_start_s=float(start),
        window_end_s=float(end),
        gyro_std=gyro_std,
        acc_norm=acc_norm,
        acc_rest_ok=acc_rest_ok,
        reason=None if still else "no_rest_window",
    )


def remove_gyro_bias(samples: pd.DataFrame, bias: BiasEstimate) -> pd.DataFrame:
    out = samples.copy()
    out[GYRO_COLUMNS] = out[GYRO_COLUMNS].to_numpy(dtype=float) - np.asarray(bias.gyro_bias)
    return out


@dataclass(frozen=True)
class BiasTrack:
    """Gyro bias over time: linear between anchors, constant outside them."""

    anchor_t_s: tuple[float, ...] = ()  # window centres, increasing
    anchor_bias: tuple[tuple[float, float, float], ...] = ()
    anchor_windows: tuple[tuple[float, float], ...] = ()

    def at(self, t: np.ndarray) -> np.ndarray:
        t = np.asarray(t, dtype=float)
        if not self.anchor_t_s:
            return np.zeros((len(t), 3))
        bias = np.asarray(self.anchor_bias)
        return np.column_stack([np.interp(t, self.anchor_t_s, bias[:, k]) for k in range(3)])

    def to_dict(self) -> dict:
        bias = np.asarray(self.anchor_bias).reshape(-1, 3)
        change = float(np.linalg.norm(bias[-1] - bias[0])) if len(bias) else 0.0
        return {
            "n_anchors": len(self.anchor_t_s),
            "anchor_t_s": list(self.anchor_t_s),
            "anchor_bias": [list(b) for b in self.anchor_bias],
            "anchor_windows": [list(w) for w in self.anchor_windows],
            "change_rad_s": change,  # |last - first anchor bias|
        }


def _tilt_change_deg(acc: np.ndarray) -> float:
    half = len(acc) // 2
    u, v = acc[:half].mean(axis=0), acc[half:].mean(axis=0)
    c = float(u @ v / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-12))
    return float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))


def estimate_bias_track(samples: pd.DataFrame, initial: BiasEstimate) -> BiasTrack:
    """Bias anchors: ``initial`` (the zero-pose rest) plus every later rest run.

    Without a usable initial estimate the track is empty (bias 0), as before:
    the plausibility check of later anchors needs a trusted starting point.
    """
    if not initial.found or initial.window_end_s is None:
        return BiasTrack()
    t = samples["t_s"].to_numpy(dtype=float)
    gyro = samples[GYRO_COLUMNS].to_numpy(dtype=float)
    acc = samples[ACC_COLUMNS].to_numpy(dtype=float)
    breaks = samples["break_before"].to_numpy(dtype=bool)
    min_samples = REST_MIN_SAMPLE_FRACTION * REST_ANCHOR_WINDOW_S * GRID_HZ

    # 1. Still windows after the initial one, merged into runs of rest.
    runs: list[list[float]] = []
    start = initial.window_end_s
    while start + REST_ANCHOR_WINDOW_S <= t[-1] + 1e-9:
        end = start + REST_ANCHOR_WINDOW_S
        lo, hi = np.searchsorted(t, [start, end])
        if (
            hi - lo >= min_samples
            and not breaks[lo + 1 : hi].any()
            and float(np.mean(gyro[lo:hi].std(axis=0))) <= REST_ANCHOR_MAX_GYRO_STD
            and _tilt_change_deg(acc[lo:hi]) <= REST_ANCHOR_MAX_TILT_DEG
        ):
            if runs and start <= runs[-1][1]:
                runs[-1][1] = end
            else:
                runs.append([start, end])
        start += REST_ANCHOR_STEP_S

    # 2. One anchor per run, if its bias is a plausible drift from the last one.
    centres = [0.5 * (initial.window_start_s + initial.window_end_s)]
    biases = [tuple(initial.gyro_bias)]
    windows = [(initial.window_start_s, initial.window_end_s)]
    for run_start, run_end in runs:
        lo, hi = np.searchsorted(t, [run_start, run_end])
        if breaks[lo + 1 : hi].any():
            continue
        bias = gyro[lo:hi].mean(axis=0)
        centre = 0.5 * (run_start + run_end)
        allowed = REST_ANCHOR_BIAS_TOL + REST_ANCHOR_MAX_BIAS_RATE * (centre - centres[-1])
        if np.linalg.norm(bias - np.asarray(biases[-1])) > allowed:
            continue  # a slow steady turn, not rest
        centres.append(float(centre))
        biases.append(tuple(float(v) for v in bias))
        windows.append((float(run_start), float(run_end)))
    return BiasTrack(tuple(centres), tuple(biases), tuple(windows))


def remove_gyro_bias_track(samples: pd.DataFrame, track: BiasTrack) -> pd.DataFrame:
    out = samples.copy()
    t = out["t_s"].to_numpy(dtype=float)
    out[GYRO_COLUMNS] = out[GYRO_COLUMNS].to_numpy(dtype=float) - track.at(t)
    return out
