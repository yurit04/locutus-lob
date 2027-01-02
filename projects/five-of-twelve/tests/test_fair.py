"""Fair value against simulation, and the index recovered from its own average."""

from __future__ import annotations

import numpy as np
import pytest
from five_of_twelve import prob_up, recover_index, settle_moments, variance


def walk(seed, n, sd=4.0, start=50_000.0):
    return start + np.cumsum(np.random.default_rng(seed).normal(0, sd, n))


def averages(x):
    total = np.cumsum(np.insert(x, 0, 0.0))
    out = np.full(len(x), np.nan)
    out[59:] = (total[60:] - total[:-60]) / 60
    return out


@pytest.mark.parametrize("left", [295, 120, 61, 60, 59, 30, 5, 1])
def test_probability_matches_simulation(left):
    sd, n = 4.0, 100_000
    path = walk(1, 60, sd)
    steps = np.random.default_rng(2).normal(0, sd, (n, left)).astype(np.float32)
    future = path[-1] + np.cumsum(steps, axis=1)
    whole = np.concatenate([np.repeat(path[None], n, 0), future], axis=1)[:, -60:]
    settle = whole.mean(1)
    mean, factor = settle_moments(path[None], np.array([left]))
    assert settle.mean() == pytest.approx(mean[0], abs=4 * settle.std() / n**0.5 + 1e-3)
    assert settle.var() == pytest.approx(factor[0] * sd**2, rel=0.03)
    strike = mean[0] + 0.7 * settle.std()
    p = prob_up(path[None], strike, np.array([left]), sd**2)[0]
    assert (settle >= strike).mean() == pytest.approx(p, abs=0.006)


def test_at_the_close_the_outcome_is_certain_and_a_tie_is_up():
    path = np.full((3, 60), 100.0)
    got = prob_up(path, np.array([99.0, 100.0, 101.0]), np.zeros(3, int), 1.0)
    assert got.tolist() == [1.0, 1.0, 0.0]


def test_index_is_recovered_from_the_rounded_average():
    x = walk(3, 20_000)
    avg, out = np.round(averages(x), 2), np.empty(60)
    errors = []
    for i in range(8_000, 20_000, 500):
        recover_index(avg, i, out)
        errors.append(out - x[i - 59 : i + 1])
        assert out.mean() == pytest.approx(avg[i])
    # The index moves 4 a second, about 31 over a minute.
    assert np.std(errors) < 6


def test_recovery_reads_nothing_after_the_moment():
    avg, a, b = averages(walk(4, 9_000)), np.empty(60), np.empty(60)
    recover_index(avg, 8_000, a)
    avg[8_001:] = 0
    recover_index(avg, 8_000, b)
    assert (a == b).all()


def test_variance_is_per_second():
    got = variance(averages(walk(5, 200_000)))[200:]
    assert got.mean() == pytest.approx(16, rel=0.05)
