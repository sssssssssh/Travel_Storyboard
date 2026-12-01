"""TSB-372-R2-GATE-02-C — historical blind-review integrity check.

The task book asks for a "historical R2 blind-review data integrity report".
An integrity check is only worth having if it can *fail*, so the properties it
asserts are the ones that would make the record untrustworthy:

* every submitted session still parses, and still declares the scale it was
  scored on;
* a ``schema 1.0`` session is still on the four-dimension set -- not silently
  reinterpreted as nine;
* the blind mapping is still recoverable after the fact (otherwise a submitted
  score can no longer be attributed to a plan);
* nothing is reported as verified when the evidence does not support it.

The check reads only; it never writes a session or "repairs" a row.
"""

from __future__ import annotations

import pytest

from app.services import evaluation_ab as ab
from app.services import review_integrity as ri


def _v1_row(sid: str = "s1", *, submitted: bool = True) -> dict:
    return {
        "id": sid,
        "project_id": "p1",
        "status": "SUBMITTED" if submitted else "IN_PROGRESS",
        "context_json": {
            "schema": "1.0",
            "mapping": {"A": "model", "B": "offline_rules"},
            "submission": ({
                "preference": "A",
                "scores": {
                    "A": {"coherence": 2, "pacing": 2,
                          "reason_credibility": 2, "operability": 1},
                    "B": {"coherence": 1, "pacing": 1,
                          "reason_credibility": 1, "operability": 1},
                },
                "at": "2026-11-18T00:00:00+00:00",
            } if submitted else None),
        },
    }


def _v2_row(sid: str = "s2", *, submitted: bool = True) -> dict:
    scores = {dim: 3 for dim in ab.GATE02_DIMENSIONS}
    return {
        "id": sid,
        "project_id": "p1",
        "status": "SUBMITTED" if submitted else "IN_PROGRESS",
        "context_json": {
            "schema": ab.AB_SCHEMA_VERSION,
            "dimension_set": "2.0",
            "mapping": {"A": "offline_rules", "B": "model"},
            "submission": ({
                "preference": "B",
                "scores": {"A": scores, "B": scores},
                "dimension_set": "2.0",
                "at": "2026-12-01T00:00:00+00:00",
            } if submitted else None),
        },
    }


# --- the headline verdict --------------------------------------------------

def test_a_clean_history_passes():
    report = ri.check_sessions([_v1_row(), _v2_row()])
    assert report["verdict"] == ri.INTEGRITY_PASS
    assert report["sessions_checked"] == 2
    assert report["problems"] == []


def test_an_empty_history_is_reported_as_no_data_not_as_pass():
    """Zero sessions is not a clean bill of health; it is no evidence."""
    report = ri.check_sessions([])
    assert report["verdict"] == ri.INTEGRITY_NO_DATA


# --- the v1/v2 boundary ----------------------------------------------------

def test_a_v1_session_keeps_its_four_dimension_scale():
    report = ri.check_sessions([_v1_row()])
    session = report["sessions"][0]
    assert session["dimension_set"] == "1.0"
    assert session["dimensions"] == list(ab.LEGACY_DIMENSIONS)


def test_a_v2_session_is_recognised_as_nine_dimensions():
    report = ri.check_sessions([_v2_row()])
    session = report["sessions"][0]
    assert session["dimension_set"] == "2.0"
    assert len(session["dimensions"]) == 9


def test_scoring_a_v1_session_with_v2_dimensions_is_a_problem():
    """This is exactly the corruption versioning exists to prevent."""
    row = _v1_row()
    row["context_json"]["submission"]["scores"]["A"] = {
        "content_recognition": 3}
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_FAIL
    assert any(p["code"] == "SCORES_NOT_ON_DECLARED_SET" for p in report["problems"])


def test_a_session_with_an_unknown_dimension_set_fails():
    row = _v2_row()
    row["context_json"]["dimension_set"] = "7.7"
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_FAIL
    assert any(p["code"] == "DIMENSION_SET_UNKNOWN" for p in report["problems"])


# --- the blind mapping must survive ---------------------------------------

def test_a_submitted_session_without_a_mapping_fails():
    """Without the mapping a submitted score can no longer be attributed."""
    row = _v1_row()
    del row["context_json"]["mapping"]
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_FAIL
    assert any(p["code"] == "MAPPING_MISSING" for p in report["problems"])


def test_a_mapping_that_names_no_model_fails():
    row = _v1_row()
    row["context_json"]["mapping"] = {"A": "offline_rules", "B": "offline_rules"}
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_FAIL
    assert any(p["code"] == "MAPPING_INCOMPLETE" for p in report["problems"])


def test_an_unsubmitted_session_does_not_need_a_mapping():
    report = ri.check_sessions([_v1_row(submitted=False)])
    assert report["verdict"] == ri.INTEGRITY_PASS


# --- preferences and scores -----------------------------------------------

def test_an_unknown_preference_fails():
    row = _v1_row()
    row["context_json"]["submission"]["preference"] = "C"
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_FAIL
    assert any(p["code"] == "PREFERENCE_INVALID" for p in report["problems"])


def test_an_out_of_range_score_fails():
    row = _v1_row()
    row["context_json"]["submission"]["scores"]["A"]["coherence"] = 9
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_FAIL
    assert any(p["code"] == "SCORE_OUT_OF_RANGE" for p in report["problems"])


def test_a_missing_submission_timestamp_is_a_warning_not_a_failure():
    """Provenance matters, but an old row may predate the field."""
    row = _v1_row()
    del row["context_json"]["submission"]["at"]
    report = ri.check_sessions([row])
    assert report["verdict"] == ri.INTEGRITY_PASS
    assert any(w["code"] == "SUBMISSION_TIMESTAMP_MISSING" for w in report["warnings"])


# --- the honesty rule -----------------------------------------------------

def test_the_report_states_it_cannot_substitute_for_human_review():
    report = ri.check_sessions([_v1_row()])
    assert report["human_review_evidence"] is False
    blob = "".join(report["limitations"])
    # It must say out loud that structure is not judgement.
    assert "真人" in blob and "盲评" in blob


def test_the_check_never_mutates_the_input():
    row = _v1_row()
    before = repr(row)
    ri.check_sessions([row])
    assert repr(row) == before


# --- the rating sheet -----------------------------------------------------

def test_the_rating_sheet_lists_every_dimension_with_a_label():
    sheet = ri.rating_sheet("2.0")
    assert len(sheet) == 9
    for entry in sheet:
        assert entry["dimension"] in ab.GATE02_DIMENSIONS
        assert entry["label"].strip()
        assert entry["scale"] == "0..4"


def test_the_rating_sheet_carries_the_gate02_weights():
    sheet = ri.rating_sheet("2.0")
    weights = {e["dimension"]: e["weight"] for e in sheet}
    assert abs(sum(weights.values()) - 1.0) < 1e-9
    assert weights["content_recognition"] == pytest.approx(0.20)


def test_the_legacy_rating_sheet_has_no_invented_weights():
    sheet = ri.rating_sheet("1.0")
    assert len(sheet) == 4
    assert all(e["weight"] is None for e in sheet)


def test_an_unknown_version_rating_sheet_is_refused():
    with pytest.raises(ab.AbError):
        ri.rating_sheet("7.7")
