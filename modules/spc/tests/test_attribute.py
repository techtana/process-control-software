import random

import pytest

from mfg_spc import p_chart, u_chart


def test_p_chart_limits_depend_on_sample_size_and_flag_a_shift():
    rng = random.Random(3)
    sizes = [rng.randint(80, 120) for _ in range(40)]
    failing = [sum(rng.random() < 0.02 for _ in range(n)) for n in sizes]
    center, points = p_chart(failing, sizes)
    assert center == pytest.approx(0.02, abs=0.01)
    assert sum(p.out for p in points) <= 1
    small, big = p_chart([2, 2], [50, 500], center=0.02)[1]
    assert small.ucl > big.ucl and small.lcl == 0.0
    _, monitored = p_chart([12], [100], center=center)          # a jump to 12 %
    assert monitored[0].out
    with pytest.raises(ValueError, match="more failing"):
        p_chart([5], [3])


def test_u_chart_for_defects_per_unit():
    center, points = u_chart([3, 4, 2, 5, 3], [100] * 5)
    assert center == pytest.approx(0.034)
    assert not any(p.out for p in points)
    assert u_chart([20], [100], center=center)[1][0].out
    with pytest.raises(ValueError, match="positive"):
        u_chart([1], [0])
