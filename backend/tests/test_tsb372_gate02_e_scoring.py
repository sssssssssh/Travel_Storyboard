"""TSB-372-R2-GATE-02-E (scoring core) — the weighted total must not invent data.

GATE-02-E asks for one comparable number per plan. The dangerous ways to get one
are all silent:

* treat a missing 15% dimension as 0 — understates the plan;
* drop the missing dimension and renormalise — overstates it;
* fold the 0-weight ``film_structure`` into the total — contradicts the weight
  table the task book supplied.

Each of those changes the meaning of the number without changing its type, so
none of them can be caught by looking at the output. These tests therefore pin
the *refusals*, not just the arithmetic.
"""

from __future__ import annotations

import pytest

from app.services import evaluation_ab as ab


def _full(**overrides: int) -> dict[str, int]:
    scores = {dim: 2 for dim in ab.GATE02_DIMENSIONS}
    scores.update(overrides)
    return scores


# --- the happy path --------------------------------------------------------

def test_a_complete_score_set_produces_a_weighted_total():
    result = ab.weighted_total(_full(), set_version="2.0")
    # Every weighted dimension at 2, on a 0..4 scale, totals 2.
    assert result["weighted_score"] == pytest.approx(2.0)
    assert result["scale"] == "0..4"


def test_all_zero_scores_total_zero():
    result = ab.weighted_total({dim: 0 for dim in ab.GATE02_DIMENSIONS},
                               set_version="2.0")
    assert result["weighted_score"] == pytest.approx(0.0)


def test_all_max_scores_total_the_max():
    result = ab.weighted_total({dim: 4 for dim in ab.GATE02_DIMENSIONS},
                               set_version="2.0")
    assert result["weighted_score"] == pytest.approx(4.0)


def test_content_recognition_dominates_the_total():
    """20% is the largest weight; one point there moves more than one elsewhere."""
    from app.services.evaluation_ab import _GATE02_WEIGHTS as W

    assert max(W.values()) == W["content_recognition"]


# --- the refusals ----------------------------------------------------------

def test_a_missing_weighted_dimension_is_refused_not_zeroed():
    scores = _full()
    del scores["temporal_understanding"]
    with pytest.raises(ab.AbError) as exc:
        ab.weighted_total(scores, set_version="2.0")
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    assert "temporal_understanding" in exc.value.message


def test_a_legacy_set_cannot_produce_a_weighted_total():
    """v1 has no weights; computing one would invent the scale."""
    with pytest.raises(ab.AbError) as exc:
        ab.weighted_total({"coherence": 2}, set_version="1.0")
    assert exc.value.code == "AB_NO_WEIGHTS"


# --- film_structure: 0 weight, but still required to be scored -------------

def test_film_structure_is_listed_as_an_Unweighted_but_required_dimension():
    assert "film_structure" in ab.REQUIRED_UNWEIGHTED_DIMENSIONS


def test_film_structure_does_not_affect_the_weighted_total():
    low = ab.weighted_total(_full(film_structure=0), set_version="2.0")
    high = ab.weighted_total(_full(film_structure=4), set_version="2.0")
    assert low["weighted_score"] == pytest.approx(high["weighted_score"])


def test_the_total_is_the_sum_of_weighted_scores_not_a_renormalised_mean():
    """A property that breaks if the code ever divides by a different denominator.

    With every weighted dimension at ``v`` the total must be exactly ``v`` -- not
    ``v / number_of_dimensions`` and not a renormalised average over a subset.
    """
    for value in (0, 1, 2, 3, 4):
        result = ab.weighted_total(
            {dim: value for dim in ab.GATE02_DIMENSIONS}, set_version="2.0")
        assert result["weighted_score"] == pytest.approx(float(value))


def test_film_structure_weight_is_zero_in_the_table():
    """Guards the weight table itself, not just the loop that reads it."""
    assert ab.dimension_weights("2.0")["film_structure"] == 0.0
    assert ab.dimension_weights("2.0")["film_structure"] not in (0.05, 0.10)


def test_film_structure_is_reported_separately_rather_than_dropped():
    """0 weight must not mean "silently discarded"."""
    result = ab.weighted_total(_full(film_structure=3), set_version="2.0")
    assert result["unweighted_scores"] == {"film_structure": 3}


def test_film_structure_is_named_as_excluded_from_the_total():
    result = ab.weighted_total(_full(), set_version="2.0")
    assert "film_structure" in result["excluded_dimensions"]
    assert "film_structure" not in result["contributing_dimensions"]


def test_an_absent_film_structure_blocks_the_total_and_is_visible():
    """REVIEW-02-FIX-01 reversed the rule this test used to assert.

    It previously held that a missing zero-weight dimension "does not block the
    total, but is visible". That produced a valid-looking score from an
    incomplete sheet -- the exact defect FIX-01 removes: the scorer and the
    validator disagreed about what "required" means, so an eight-of-nine record
    still yielded a number.

    The strictness now applies to the number too: a missing required dimension
    raises, and the caller (the report exporter) renders ``N/A`` instead of a
    fabricated score. The original intent -- that the gap must never be silently
    absorbed -- is preserved and strengthened.
    """
    scores = _full()
    del scores["film_structure"]
    with pytest.raises(ab.AbError) as exc:
        ab.weighted_total(scores, set_version="2.0")
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    assert "film_structure" in exc.value.message


# --- weights are honest ----------------------------------------------------

def test_contributing_weights_sum_to_one():
    weights = ab.dimension_weights("2.0")
    contributing = {d: w for d, w in weights.items() if w > 0}
    assert sum(contributing.values()) == pytest.approx(1.0)


def test_the_total_is_bounded_by_the_scale():
    for value in (0, 1, 2, 3, 4):
        result = ab.weighted_total({d: value for d in ab.GATE02_DIMENSIONS},
                                   set_version="2.0")
        assert 0.0 <= result["weighted_score"] <= 4.0
