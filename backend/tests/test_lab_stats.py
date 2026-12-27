"""`lab_stats`: the limits the lab judges pairs by, on their own feet."""
import subprocess
import sys
from pathlib import Path

import pytest

from pathbrain import duel, lab_stats


@pytest.mark.parametrize("n", [4, 6, 10, 25])
def test_a_clean_sweep_has_the_exact_chance(n):
    gaps = [float(i + 1) for i in range(n)]
    assert lab_stats.signed_rank_p(gaps) == pytest.approx(1 / 2**n)
    assert lab_stats.signed_rank_p(gaps, -1) == 1.0


def test_too_few_pairs_say_nothing():
    assert lab_stats.signed_rank_p([5.0, 6.0, 7.0]) == 1.0
    assert lab_stats.signed_rank_p([5.0, 6.0, 7.0, 0.0]) == 1.0  # an even pair is left out


def test_what_settles_a_match_did_not_move():
    # What the lab required while it borrowed the race's statistics.
    assert [lab_stats.enough_pairs(q) for q in (1, 2, 3, 5)] == [7, 8, 8, 9]
    assert lab_stats.clear_side([float(i + 1) for i in range(8)], 3) == "a"
    assert lab_stats.clear_side([-float(i + 1) for i in range(8)], 3) == "b"
    assert lab_stats.clear_side([1.0, -2.0, 3.0, -4.0, 5.0, -6.0, 7.0, -8.0], 3) == "unclear"


def test_the_race_still_gets_the_same_answers():
    for gaps in ([1.0, 2.0, 3.0, 4.0], [3.0, 3.0, -1.0, 2.0, 5.0], [0.5 * i - 3 for i in range(30)]):
        assert duel.wilcoxon_p(gaps) == lab_stats.signed_rank_p(gaps)
    assert [duel.peek_penalty(n) for n in (2, 6, 36)] == [lab_stats.peek_penalty(n) for n in (2, 6, 36)]


def test_the_lab_judges_without_the_old_race():
    # A fresh interpreter: here other tests have loaded the race already.
    code = "import sys, pathbrain.lab; sys.exit('pathbrain.duel' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1]).returncode == 0
