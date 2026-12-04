"""TSB-372-R2-REVIEW-02 — the completeness rule must hold at the HTTP boundary.

The task book requires the *server* to enforce nine-dimension completeness and
gives a specific list of payloads the API must refuse with a stable error code.
Testing the service function is not enough: a router could catch or re-wrap the
error, or a dependency could bypass validation entirely.

Every case here goes through the real FastAPI app with the project's ``client``
fixture, so what is asserted is the status code and error code a browser would
actually receive.
"""

from __future__ import annotations

import pytest

from app.database import session_scope
from app.models import EvaluationSession
from app.services import evaluation_ab as ab

AB_POST = "/api/projects/{p}/evaluation/ab-sessions"


def _full(value: int = 2) -> dict:
    return {dim: value for dim in ab.GATE02_DIMENSIONS}


def _pair_session(client) -> tuple[str, str]:
    """Create a real project via the API, then a v2 A/B session for it."""
    pid = client.post("/api/projects", json={"name": "review02-ab"}).json()["id"]
    sid = ab._uid()
    with session_scope() as s:
        row = EvaluationSession(
            id=sid, project_id=pid, kind="ab", status="IN_PROGRESS",
            sample_seed="", sampling_rule_version=ab.AB_SCHEMA_VERSION, reviewer="",
            context_json={
                "schema": ab.AB_SCHEMA_VERSION,
                "dimension_set": "2.0",
                "mapping": {"A": "model", "B": "offline_rules"},
                "left": {"sections": [], "shots": [], "storyline": {}},
                "right": {"sections": [], "shots": [], "storyline": {}},
                "target_duration_sec": 60,
            },
        )
        s.add(row)
        s.commit()
    return pid, sid


def _submit(client, pid: str, sid: str, body: dict):
    return client.post(f"{AB_POST.format(p=pid)}/{sid}/submit", json=body)


def _error_code(response) -> str:
    detail = response.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else str(detail)


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------

def test_a_complete_nine_dimension_submission_succeeds(client):
    pid, sid = _pair_session(client)
    body = {"preference": "A", "a_scores": _full(4), "b_scores": _full(1)}
    response = _submit(client, pid, sid, body)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["revealed"] is True
    assert len(payload["submission"]["scores"]["A"]) == 9
    assert len(payload["submission"]["scores"]["B"]) == 9
    assert payload["submission"]["dimension_set"] == "2.0"


# ---------------------------------------------------------------------------
# Refusals, each with a stable code (never a bare 500)
# ---------------------------------------------------------------------------

def _missing_one(side: str) -> dict:
    scores = _full()
    del scores["continuity"]
    return {"A": dict(_full()), "B": dict(_full()), side: scores} | {
        "preference": "A"}


@pytest.mark.parametrize("side", ["A", "B"])
def test_a_side_missing_one_dimension_is_refused(client, side):
    pid, sid = _pair_session(client)
    scores = _full()
    del scores["temporal_understanding"]
    body = {"preference": "A", "a_scores": _full(), "b_scores": _full()}
    body[f"{side.lower()}_scores"] = scores
    response = _submit(client, pid, sid, body)
    assert response.status_code == 422, response.text
    assert _error_code(response) == "AB_SCORES_INCOMPLETE"


def test_both_sides_missing_a_dimension_is_refused(client):
    pid, sid = _pair_session(client)
    scores = _full()
    del scores["shot_selection"]
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": scores})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORES_INCOMPLETE"


def test_a_missing_film_structure_is_refused(client):
    """0 weight, still mandatory."""
    pid, sid = _pair_session(client)
    scores = _full()
    del scores["film_structure"]
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": _full()})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORES_INCOMPLETE"


def test_a_null_score_is_refused(client):
    pid, sid = _pair_session(client)
    scores = _full()
    scores["film_structure"] = None
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": _full()})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORE_INVALID"


@pytest.mark.parametrize("bad", [True, False])
def test_a_boolean_score_is_refused(client, bad):
    pid, sid = _pair_session(client)
    scores = _full()
    scores["continuity"] = bad
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": _full()})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORE_INVALID"


@pytest.mark.parametrize("bad", [4.5, 2.0])
def test_a_float_score_is_refused(client, bad):
    pid, sid = _pair_session(client)
    scores = _full()
    scores["continuity"] = bad
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": _full()})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORE_INVALID"


@pytest.mark.parametrize("bad", [5, -1])
def test_an_out_of_range_score_is_refused(client, bad):
    pid, sid = _pair_session(client)
    scores = _full()
    scores["continuity"] = bad
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": _full()})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORE_INVALID"


def test_an_unknown_dimension_is_refused(client):
    pid, sid = _pair_session(client)
    scores = _full()
    scores["pacing"] = 2
    response = _submit(client, pid, sid,
                       {"preference": "A", "a_scores": scores, "b_scores": _full()})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORE_DIMENSION_UNKNOWN"


# ---------------------------------------------------------------------------
# Nothing may be persisted by a refused submission
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    {"preference": "A"},                                        # no scores at all
    {"preference": "A", "a_scores": _full()},                    # B missing
    {"preference": "A", "a_scores": {}, "b_scores": _full()},     # A empty
])
def test_a_refused_submission_leaves_the_session_unsubmitted(client, body):
    pid, sid = _pair_session(client)
    assert _submit(client, pid, sid, body).status_code == 422
    with session_scope() as s:
        row = s.get(EvaluationSession, sid)
        assert row.status == "IN_PROGRESS"
        assert not (row.context_json or {}).get("submission")


# ---------------------------------------------------------------------------
# The immutability rule is unchanged by the stricter validation
# ---------------------------------------------------------------------------

def test_a_second_complete_submission_is_refused_with_the_original_code(client):
    pid, sid = _pair_session(client)
    body = {"preference": "A", "a_scores": _full(4), "b_scores": _full(1)}
    assert _submit(client, pid, sid, body).status_code == 200
    second = _submit(client, pid, sid,
                     {"preference": "B", "a_scores": _full(1), "b_scores": _full(4)})
    assert second.status_code == 409
    assert _error_code(second) == "AB_ALREADY_SUBMITTED"


def test_a_blind_client_cannot_bypass_completeness_by_omitting_fields(client):
    """The server enforces the rule; a client that drops ``required`` still fails."""
    pid, sid = _pair_session(client)
    # A payload shaped like a browser that never enforced anything client-side.
    response = _submit(client, pid, sid, {"preference": "A", "a_scores": {}, "b_scores": {}})
    assert response.status_code == 422
    assert _error_code(response) == "AB_SCORES_INCOMPLETE"
