"""TSB-372-R2-GATE-02-REVIEW-01 — blind-review must survive concurrent submits.

The immutability rule ("a submitted session can never be re-scored") is enforced
by reading ``context_json`` and checking for an existing ``submission`` before
writing. When two requests arrive close together -- a double-click, a retry on a
slow network, two reviewers on one session -- both can read the *pre-submission*
state and both write. The second write wins, silently, and the first reviewer's
judgement is gone.

Review-01 reproduced this by holding a stale copy of the row while a second
submit completed, which is exactly what two overlapping transactions see.
"""

from __future__ import annotations

import pytest

from app.services import evaluation_ab as ab


def _row(context: dict | None = None):
    class _Row:
        id = "sess-concurrent"
        project_id = "proj-1"
        status = "IN_PROGRESS"
        reviewer = ""

        def __init__(self, ctx):
            self.context_json = ctx

    return _Row(dict(context or {"dimension_set": "2.0"}))


def _scores(value: int) -> dict:
    return {dim: value for dim in ab.GATE02_DIMENSIONS}


def _persisted_session(db_session):
    """Create a real, unsubmitted A/B session row on the v2 dimension set."""
    row = ab.EvaluationSession(
        id=ab._uid(), project_id="proj-review01", kind="ab", status="IN_PROGRESS",
        sample_seed="", sampling_rule_version=ab.AB_SCHEMA_VERSION, reviewer="",
        context_json={
            "schema": ab.AB_SCHEMA_VERSION,
            "dimension_set": "2.0",
            "mapping": {"A": "model", "B": "offline_rules"},
        },
    )
    db_session.add(row)
    db_session.commit()
    return row



# ---------------------------------------------------------------------------
# The defect
# ---------------------------------------------------------------------------

def test_a_stale_row_cannot_overwrite_a_completed_submission(db_session):
    """Reproduced before the fix: the guard read the *caller's* copy.

    Two overlapping HTTP requests each hold their **own** ``Session`` and disable
    their own copy of the row before either writes. That is the real shape of
    the race -- a second handle on the *same* session would share one identity
    map and could never be stale.
    """
    from app.database import SessionLocal

    row_a = _persisted_session(db_session)
    session_id = row_a.id

    session_a = SessionLocal()
    session_b = SessionLocal()
    try:
        handle_a = session_a.get(ab.EvaluationSession, session_id)
        handle_b = session_b.get(ab.EvaluationSession, session_id)
        assert handle_a is not handle_b, "the two handles must be independent"
        # B has now read the row; it is unsubmitted in B's view.
        assert (handle_b.context_json or {}).get("submission") is None

        # A submits and commits.
        ab.submit_preference(handle_a, {"preference": "A", "a_scores": _scores(4), "b_scores": _scores(1)})
        session_a.commit()
        first = dict(handle_a.context_json["submission"])

        # B submits on its stale copy: it must be refused, not silently win.
        with pytest.raises(ab.AbError) as exc:
            ab.submit_preference(handle_b, {"preference": "B", "b_scores": _scores(1)})
        assert exc.value.code == "AB_ALREADY_SUBMITTED"
        session_b.rollback()

        # The database still holds A's judgement, byte for byte.
        session_b.expire_all()
        stored = session_b.get(ab.EvaluationSession, session_id)
        assert stored.context_json["submission"] == first
        assert stored.context_json["submission"]["preference"] == "A"
    finally:
        session_a.close()
        session_b.close()


def test_the_second_submission_does_not_reach_validation_on_a_stale_row():
    """The refusal must happen before any scoring work, not after."""
    row = _row()
    stale = _row(dict(row.context_json))
    ab.submit_preference(row, {"preference": "A", "a_scores": _scores(2), "b_scores": _scores(2)})
    with pytest.raises(ab.AbError):
        # Deliberately invalid scores: if validation ran first this would raise
        # AB_SCORE_INVALID instead, proving the guard is out of order.
        ab.submit_preference(stale, {"preference": "B", "a_scores": {"nope": 9}})


# ---------------------------------------------------------------------------
# The legitimate path must still work
# ---------------------------------------------------------------------------

def test_a_first_submission_on_a_fresh_row_still_succeeds():
    row = _row()
    data = ab.submit_preference(row, {"preference": "A", "a_scores": _scores(3), "b_scores": _scores(1)})
    assert data["submission"]["preference"] == "A"


def test_resubmitting_the_same_row_is_still_refused():
    row = _row()
    ab.submit_preference(row, {"preference": "A", "a_scores": _scores(2), "b_scores": _scores(2)})
    with pytest.raises(ab.AbError) as exc:
        ab.submit_preference(row, {"preference": "B", "a_scores": _scores(2), "b_scores": _scores(2)})
    assert exc.value.code == "AB_ALREADY_SUBMITTED"


# ---------------------------------------------------------------------------
# Historical protection must be unaffected by the concurrency guard
# ---------------------------------------------------------------------------

def test_a_legacy_v1_session_cannot_be_overwritten_either():
    context = {
        "schema": "1.0",
        "mapping": {"A": "model", "B": "offline_rules"},
        "submission": {"preference": "A", "scores": {"A": {"coherence": 2}},
                       "at": "2026-11-18T00:00:00+00:00"},
    }
    row = _row(context)
    with pytest.raises(ab.AbError) as exc:
        ab.submit_preference(row, {"preference": "B", "a_scores": _scores(2), "b_scores": _scores(2)})
    assert exc.value.code == "AB_ALREADY_SUBMITTED"
    assert row.context_json["submission"]["scores"] == {"A": {"coherence": 2}}
