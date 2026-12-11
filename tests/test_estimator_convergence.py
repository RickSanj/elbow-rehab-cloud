"""The convergence flag (step_ini -> step_fin) of the alignment-free estimator.

It must not latch before the estimator has seen a full window of motion: the
cost filter used to start at 0, so ``converged`` was set on the first sample
and the axes learned at the slow final step for the whole session.
"""

from __future__ import annotations

import numpy as np

from src.angle_calculation.estimator import AlignmentFreeElbowEstimator

R_I = np.eye(3)


def consistent_rate(est: AlignmentFreeElbowEstimator, speed: float = 1.0) -> np.ndarray:
    """A relative rate that the current axes explain exactly (zero residual)."""
    a_A, b_B = est.current_axes()
    return speed * a_A + 0.5 * speed * (R_I @ b_B)


def test_rest_does_not_converge_or_move_axes():
    est = AlignmentFreeElbowEstimator(100.0)
    axes_before = (est.theta_a, est.rho_a, est.theta_b, est.rho_b)
    for _ in range(1000):
        est.gradient_step(R_I, np.zeros(3))
    assert not est.converged
    assert est.err_window == []
    assert (est.theta_a, est.rho_a, est.theta_b, est.rho_b) == axes_before


def test_first_moving_sample_does_not_converge():
    est = AlignmentFreeElbowEstimator(100.0)
    est.gradient_step(R_I, consistent_rate(est))
    assert not est.converged
    assert est.step_ini > est.step_fin


def test_converges_after_a_full_window_of_low_cost_motion():
    est = AlignmentFreeElbowEstimator(100.0)
    for _ in range(est.window_size - 1):
        est.gradient_step(R_I, consistent_rate(est))
    assert not est.converged
    est.gradient_step(R_I, consistent_rate(est))
    assert est.converged


def test_high_cost_motion_keeps_initial_step():
    est = AlignmentFreeElbowEstimator(100.0)
    a_A, b_B = est.current_axes()
    off_axis = np.cross(a_A, b_B)
    off_axis /= np.linalg.norm(off_axis)
    for _ in range(3 * est.window_size):
        est.gradient_step(R_I, off_axis)
    assert est.cost_lp > est.cost_thresh
    assert not est.converged
