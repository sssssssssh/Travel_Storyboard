"""TSB-372-R2-REVIEW-02 — nine-dimension completeness must be enforced.

Review-02 found that ``validate_scores`` only validated the dimensions it *was
given*; it never checked that every required dimension was present. A payload
carrying one of nine dimensions, or eight with ``film_structure`` omitted, or
``film_structure: null``, was accepted and stored.

That defeats the whole point of the versioned dimension set: a stored record
claiming to be a v2 review would silently contain fewer than nine data points,
and ``weighted_total`` would either refuse it later (leaving a half-record in the
database) or -- worse -- a caller that fills gaps with 0 would produce a number
that no reviewer ever earned.

The rules are taken from the same single source the rest of the module uses:
``DIMENSION_SETS``, ``REQUIRED_UNWEIGHTED_DIMENSIONS`` and
``dimension_weights()``.
"""

from __future__ import annotations

import pytest

from app.services import evaluation_ab as ab


def _full(value: int = 2) -> dict[str, int]:
    return {dim: value for dim in ab.GATE02_DIMENSIONS}


def _payload(**scores) -> dict:
    """Build a submit payload; ``a``/``b`` are the per-side score dicts."""
    return {
        "preference": "A",
        "a_scores": scores.get("a", _full()),
        "b_scores": scores.get("b", _full()),
    }


def _validate(side: str, raw: dict):
    return ab.validate_scores({"a_scores": raw, "b_scores": raw},
                              set_version="2.0", side=side, data={})


# ---------------------------------------------------------------------------
# The defect: completeness was never checked
# ---------------------------------------------------------------------------

def test_a_single_dimension_is_rejected():
    """Reproduced before the fix: one of nine dimensions was accepted."""
    with pytest.raises(ab.AbError) as exc:
        _validate("A", {"content_recognition": 2})
    assert exc.value.code == "AB_SCORES_INCOMPLETE"


def test_eight_of_nine_is_rejected():
    scores = _full()
    del scores["temporal_understanding"]
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    assert "temporal_understanding" in exc.value.message


def test_an_empty_score_block_is_rejected():
    with pytest.raises(ab.AbError) as exc:
        _validate("A", {})
    assert exc.value.code == "AB_SCORES_INCOMPLETE"


def test_a_missing_zero_weight_dimension_is_rejected():
    """``film_structure`` carries weight 0 but is still required (GATE-02-C)."""
    assert "film_structure" in ab.REQUIRED_UNWEIGHTED_DIMENSIONS
    scores = _full()
    del scores["film_structure"]
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    assert "film_structure" in exc.value.message


def test_null_does_not_bypass_the_required_check():
    """Reproduced before the fix: ``None`` was skipped, leaving eight scores."""
    scores = _full()
    scores["film_structure"] = None
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORE_INVALID"
    assert "film_structure" in exc.value.message


def test_the_error_names_the_side_that_is_incomplete():
    scores = _full()
    del scores["continuity"]
    with pytest.raises(ab.AbError) as exc:
        _validate("B", scores)
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    assert exc.value.message.startswith("B.") or "B" in exc.value.message


# ---------------------------------------------------------------------------
# Value rules that must keep working
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [True, False])
def test_a_boolean_is_not_an_integer_score(bad):
    scores = _full()
    scores["continuity"] = bad
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORE_INVALID"


@pytest.mark.parametrize("bad", [4.5, 2.0, -0.5])
def test_a_float_is_rejected(bad):
    scores = _full()
    scores["continuity"] = bad
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORE_INVALID"


@pytest.mark.parametrize("bad", [5, -1, 99])
def test_an_out_of_range_integer_is_rejected(bad):
    scores = _full()
    scores["continuity"] = bad
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORE_INVALID"


def test_an_unknown_dimension_is_rejected():
    scores = _full()
    scores["pacing"] = 2          # a v1 name, not a v2 dimension
    with pytest.raises(ab.AbError) as exc:
        _validate("A", scores)
    assert exc.value.code == "AB_SCORE_DIMENSION_UNKNOWN"


def test_a_complete_nine_dimension_block_is_accepted():
    result = _validate("A", _full(3))
    assert set(result) == set(ab.GATE02_DIMENSIONS)


# ---------------------------------------------------------------------------
# weighted_total must agree with the completeness rule, not invent values
# ---------------------------------------------------------------------------

def test_weighted_total_refuses_an_incomplete_score_set():
    scores = _full()
    del scores["temporal_understanding"]
    with pytest.raises(ab.AbError) as exc:
        ab.weighted_total(scores, set_version="2.0")
    assert exc.value.code == "AB_SCORES_INCOMPLETE"


def test_weighted_total_never_treats_a_missing_dimension_as_zero():
    """The failure this guards: filling a gap with 0 and returning a number."""
    scores = _full(4)
    del scores["content_recognition"]      # the 20% dimension
    with pytest.raises(ab.AbError):
        ab.weighted_total(scores, set_version="2.0")


def test_the_zero_weight_dimension_does_not_change_the_total():
    low = ab.weighted_total(_full(2) | {"film_structure": 0}, set_version="2.0")
    high = ab.weighted_total(_full(2) | {"film_structure": 4}, set_version="2.0")
    assert low["weighted_score"] == pytest.approx(high["weighted_score"])


def test_the_zero_weight_dimension_is_still_reported():
    result = ab.weighted_total(_full(2) | {"film_structure": 3}, set_version="2.0")
    assert result["unweighted_scores"] == {"film_structure": 3}


# ---------------------------------------------------------------------------
# submit_preference must not write a half-record
# ---------------------------------------------------------------------------

def _row(context: dict | None = None):
    class _Row:
        id = "sess-review02"
        project_id = "proj-1"
        status = "IN_PROGRESS"
        reviewer = ""

        def __init__(self, ctx):
            self.context_json = ctx

    return _Row(context or {"dimension_set": "2.0"})


def test_submit_refuses_an_incomplete_a_side():
    row = _row()
    scores = _full()
    del scores["edit_rationale"]
    with pytest.raises(ab.AbError) as exc:
        ab.submit_preference(row, {"preference": "A",
                                   "a_scores": scores, "b_scores": _full()})
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    # Nothing may be written when the payload is refused.
    assert "submission" not in row.context_json


def test_submit_refuses_when_both_sides_are_incomplete():
    row = _row()
    with pytest.raises(ab.AbError) as exc:
        ab.submit_preference(row, {"preference": "A", "a_scores": {}, "b_scores": {}})
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
    assert "submission" not in row.context_json


def test_submit_still_accepts_a_complete_batterys_worth_of_scores():
    row = _row()
    data = ab.submit_preference(row, {"preference": "A",
                                      "a_scores": _full(4), "b_scores": _full(1)})
    assert len(data["submission"]["scores"]["A"]) == 9
    assert len(data["submission"]["scores"]["B"]) == 9


def test_a_second_submit_on_a_complete_record_is_still_refused():
    row = _row()
    ab.submit_preference(row, {"preference": "A", "a_scores": _full(), "b_scores": _full()})
    with pytest.raises(ab.AbError) as exc:
        ab.submit_preference(row, {"preference": "B", "a_scores": _full(), "b_scores": _full()})
    assert exc.value.code == "AB_ALREADY_SUBMITTED"


# ---------------------------------------------------------------------------
# Legacy v1 behaviour must not change
# ---------------------------------------------------------------------------

def test_a_v1_session_still_validates_against_its_own_four_dimensions():
    scores = {dim: 2 for dim in ab.LEGACY_DIMENSIONS}
    result = ab.validate_scores({"a_scores": scores}, set_version="1.0",
                                side="A", data={})
    assert set(result) == set(ab.LEGACY_DIMENSIONS)


def test_a_v1_session_missing_one_of_four_is_now_rejected_too():
    """The completeness rule is a property of the set, not of v2 only."""
    scores = {dim: 2 for dim in ab.LEGACY_DIMENSIONS}
    del scores["operability"]
    with pytest.raises(ab.AbError) as exc:
        ab.validate_scores({"a_scores": scores}, set_version="1.0", side="A", data={})
    assert exc.value.code == "AB_SCORES_INCOMPLETE"
