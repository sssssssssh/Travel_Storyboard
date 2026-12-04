"""TSB-372-R2-GATE-02-C — versioned blind-review dimensions.

The task book asks for nine review dimensions (content, subject, action, time,
shot choice, edit rationale, time placement, continuity, film structure). The
product already ships a **four**-dimension A/B blind review, and five submitted
sessions of that shape are the project's historical evidence.

Two constraints therefore meet, and the design must satisfy both:

1. **History is immutable.** A ``schema 1.0`` session's scores must keep meaning
   what they meant, and re-opening it must not silently re-interpret four
   numbers as nine. Re-scoring is refused, not "upgraded".
2. **New reviews use nine dimensions.** A new session records the dimension set
   it was created with, so a later reader never has to guess which scale a
   number came from.

A dimension-set *version* is what makes both true at once. These tests pin the
version boundary, not just the happy path.
"""

from __future__ import annotations

import json

import pytest

from app.services import evaluation_ab as ab

# --- the two dimension sets are explicit and closed ------------------------

def test_legacy_dimension_set_is_frozen():
    """v1 must never change: it is already written into submitted sessions."""
    assert ab.LEGACY_DIMENSIONS == (
        "coherence", "pacing", "reason_credibility", "operability",
    )


def test_gate02_set_has_the_nine_task_book_dimensions():
    assert len(ab.GATE02_DIMENSIONS) == 9
    assert ab.GATE02_DIMENSIONS == (
        "content_recognition",
        "subject_recognition",
        "action_understanding",
        "temporal_understanding",
        "shot_selection",
        "edit_rationale",
        "time_placement",
        "continuity",
        "film_structure",
    )


def test_dimension_sets_are_registered_by_version():
    assert set(ab.DIMENSION_SETS) >= {"1.0", "2.0"}
    assert ab.DIMENSION_SETS["1.0"] == ab.LEGACY_DIMENSIONS
    assert ab.DIMENSION_SETS["2.0"] == ab.GATE02_DIMENSIONS


def test_each_dimension_has_a_human_label():
    """The rating sheet ships to a reviewer; bare identifiers are unusable."""
    for version, dims in ab.DIMENSION_SETS.items():
        labels = ab.DIMENSION_LABELS[version]
        assert set(labels) == set(dims), version
        for dim in dims:
            assert labels[dim].strip()


def test_gate02_dimension_weights_sum_to_one():
    """GATE-02-E weights; a set that does not total 100% would distort scoring."""
    total = sum(ab.dimension_weights("2.0").values())
    assert abs(total - 1.0) < 1e-9


def test_legacy_set_has_no_weights():
    """v1 predates weights; inventing them retroactively would rewrite history."""
    assert ab.dimension_weights("1.0") == {}


# --- resolving a session's dimension set ----------------------------------

def test_a_legacy_session_resolves_to_v1_dimensions():
    context = {"schema": "1.0", "submission": {"scores": {}}}
    assert ab.dimensions_for(context) == ab.LEGACY_DIMENSIONS


def test_a_new_session_records_its_dimension_version():
    context = {"schema": ab.AB_SCHEMA_VERSION, "dimension_set": "2.0"}
    assert ab.dimensions_for(context) == ab.GATE02_DIMENSIONS


def test_an_unknown_dimension_version_is_refused_not_guessed():
    """Guessing would silently score against the wrong scale."""
    with pytest.raises(ab.AbError) as exc:
        ab.dimensions_for({"dimension_set": "9.9"})
    assert exc.value.code == "AB_DIMENSION_SET_UNKNOWN"


def test_a_session_without_a_version_defaults_to_legacy():
    """Every pre-GATE-02 row lacks the field; they are all v1 by definition."""
    assert ab.dimensions_for({}) == ab.LEGACY_DIMENSIONS


# --- validation is against the session's own set ---------------------------

def test_v2_scores_are_validated_against_nine_dimensions():
    data = {"dimension_set": "2.0"}
    good = {dim: 3 for dim in ab.GATE02_DIMENSIONS}
    scores = ab.validate_scores({"a_scores": good}, set_version="2.0",
                                side="A", data=data)
    assert set(scores) == set(ab.GATE02_DIMENSIONS)


def test_a_v2_session_rejects_a_legacy_dimension_name():
    scores = {"coherence": 3}
    with pytest.raises(ab.AbError) as exc:
        ab.validate_scores({"a_scores": scores}, set_version="2.0", side="A", data={})
    assert exc.value.code == "AB_SCORE_DIMENSION_UNKNOWN"


def test_a_v2_session_rejects_an_out_of_range_score():
    scores = {dim: 9 for dim in ab.GATE02_DIMENSIONS}
    with pytest.raises(ab.AbError) as exc:
        ab.validate_scores({"a_scores": scores}, set_version="2.0", side="A", data={})
    assert exc.value.code == "AB_SCORE_INVALID"


def test_a_v2_session_rejects_a_boolean_score():
    """``True`` is an ``int`` in Python; accepting it would record a fake 1."""
    scores = {dim: True for dim in ab.GATE02_DIMENSIONS}
    with pytest.raises(ab.AbError) as exc:
        ab.validate_scores({"a_scores": scores}, set_version="2.0", side="A", data={})
    assert exc.value.code == "AB_SCORE_INVALID"


# --- history cannot be overwritten ----------------------------------------

def test_submitting_a_v1_session_again_is_refused():
    """The immutability rule must hold for both versions, not just the new one."""
    row = _session_row({"schema": "1.0", "submission": {
        "preference": "A", "scores": {}, "at": "2026-11-18T00:00:00+00:00"}})
    with pytest.raises(ab.AbError) as exc:
        ab.submit_preference(row, {"preference": "B"})
    assert exc.value.code == "AB_ALREADY_SUBMITTED"


def test_submit_preference_records_the_dimension_set_it_scored():
    row = _session_row({"schema": "2.0", "dimension_set": "2.0"})
    data = ab.submit_preference(row, {
        "preference": "A",
        "a_scores": {dim: 2 for dim in ab.GATE02_DIMENSIONS},
        "b_scores": {dim: 1 for dim in ab.GATE02_DIMENSIONS},
    })
    assert data["submission"]["dimension_set"] == "2.0"


def test_a_new_submission_records_when_it_happened():
    """GATE-02-C item 7: record the review time.

    All five historical R2 sessions are missing ``at`` -- the integrity check
    flagged every one of them -- so round ordering cannot be recovered for them.
    New submissions must not repeat that.
    """
    row = _session_row({"schema": "2.0", "dimension_set": "2.0"})
    # REVIEW-02 made every required dimension mandatory server-side.
    scores = {dim: 2 for dim in ab.GATE02_DIMENSIONS}
    data = ab.submit_preference(row, {"preference": "A",
                                      "a_scores": scores, "b_scores": scores})
    stamp = data["submission"].get("at")
    assert stamp, "a submission must record when it was made"
    # ISO-8601 with a timezone, so it is comparable across machines.
    import datetime as _dt

    parsed = _dt.datetime.fromisoformat(stamp)
    assert parsed.tzinfo is not None


def test_legacy_submission_keeps_its_original_four_scores():
    """A v1 session written before this task must read back unchanged."""
    original = {"A": {"coherence": 2, "pacing": 2,
                      "reason_credibility": 2, "operability": 1},
                "B": {"coherence": 1, "pacing": 1,
                      "reason_credibility": 1, "operability": 1}}
    row = _session_row({"schema": "1.0", "submission": {
        "preference": "A", "scores": original, "at": "2026-11-18T00:00:00+00:00"}})
    view = ab.revealed_view(row)
    assert view["submission"]["scores"] == original


# --- the client must be told which scale to render -----------------------

def test_the_blind_view_serves_the_dimension_set_to_score_on():
    """The browser used to hard-code four v1 dimensions.

    Left unfixed, a new v2 session would be unsubmittable: the client would send
    ``coherence`` and the server would refuse it. The set now comes from the same
    source that validates the submission.
    """
    view = ab.blind_view(_session_row({"schema": "2.0", "dimension_set": "2.0"}))
    rating = view["rating"]
    assert rating["dimension_set"] == "2.0"
    assert [d["dimension"] for d in rating["dimensions"]] == list(ab.GATE02_DIMENSIONS)
    assert rating["scale"] == "0..4"


def test_the_blind_view_still_reveals_no_provenance():
    """Serving the scale must not leak which side is the model."""
    view = ab.blind_view(_session_row({
        "schema": "2.0", "dimension_set": "2.0",
        "mapping": {"A": "model", "B": "offline_rules"}, "model_id": "m"}))
    blob = json.dumps(view, ensure_ascii=False)
    assert "offline_rules" not in blob
    for key in ("mapping", "model_id", "prompt_version", "input_digest"):
        assert key not in view


def test_a_legacy_session_serves_the_four_v1_dimensions():
    view = ab.blind_view(_session_row({"schema": "1.0"}))
    assert view["rating"]["dimension_set"] == "1.0"
    assert [d["dimension"] for d in view["rating"]["dimensions"]] == list(
        ab.LEGACY_DIMENSIONS)


def test_the_served_dimensions_carry_labels_and_weights():
    rating = ab.blind_view(_session_row({"dimension_set": "2.0"}))["rating"]
    by_dim = {d["dimension"]: d for d in rating["dimensions"]}
    assert by_dim["content_recognition"]["label"] == "内容识别"
    assert by_dim["content_recognition"]["weight"] == 0.20


def test_the_zero_weight_dimension_is_marked_required():
    """A client must not render 成片结构 as optional just because it is unweighted."""
    rating = ab.blind_view(_session_row({"dimension_set": "2.0"}))["rating"]
    by_dim = {d["dimension"]: d for d in rating["dimensions"]}
    assert by_dim["film_structure"]["weight"] == 0.0
    assert by_dim["film_structure"]["required"] is True


def test_the_revealed_view_also_carries_the_scale():
    row = _session_row({"dimension_set": "2.0", "submission": {
        "preference": "A", "scores": {}, "at": "2026-12-01T00:00:00+00:00"}})
    assert ab.revealed_view(row)["rating"]["dimension_set"] == "2.0"


# --- helpers ---------------------------------------------------------------

class _Row:
    """Minimal stand-in for an ``EvaluationSession`` row."""

    def __init__(self, context: dict) -> None:
        self.id = "sess-1"
        self.project_id = "proj-1"
        self.status = context.get("_status", "IN_PROGRESS")
        self.context_json = context
        self.reviewer = ""


def _session_row(context: dict) -> _Row:
    return _Row(context)
