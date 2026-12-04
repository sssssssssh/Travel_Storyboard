"""TSB-372-R2-GATE-02-REVIEW-01 — the evaluation report must carry A/B scoring.

The task book's C.3 asks whether the export preserves the **dimension version** of
a blind review. Review-01 found it preserved nothing at all: ``build_report``
queried the A/B sessions and used them only to decide between two status strings,
so a reader of the exported report could not see any score, any scale, or which
side won.

This matters for honesty rather than convenience: a report that omits the scale
lets a nine-dimension result be read as a four-dimension one, which is the exact
confusion the versioning exists to prevent.
"""

from __future__ import annotations

import pytest

from app.services import evaluation_ab as ab
from app.services import evaluation_report as report_mod

#: Reassigned per test so rows from one case cannot leak into the next: the
#: shared ``db_session`` fixture commits, so project scoping is what isolates.
PROJECT_ID = ""


@pytest.fixture(autouse=True)
def _fresh_project():
    global PROJECT_ID
    PROJECT_ID = ab._uid()
    yield
    PROJECT_ID = ""


def _submitted_row(db, *, dimension_set: str, preference: str = "A") -> str:
    """Persist a submitted A/B session and return its id."""
    if dimension_set == "2.0":
        scores = {side: {dim: 2 for dim in ab.GATE02_DIMENSIONS}
                  for side in ("A", "B")}
        context = {
            "schema": ab.AB_SCHEMA_VERSION,
            "dimension_set": "2.0",
            "mapping": {"A": "model", "B": "offline_rules"},
            "model_id": "test-model",
            "prompt_version": "v9",
            "input_digest": "digest-2",
        }
    else:
        scores = {side: {dim: 1 for dim in ab.LEGACY_DIMENSIONS}
                  for side in ("A", "B")}
        context = {
            "schema": "1.0",
            "mapping": {"A": "offline_rules", "B": "model"},
            "input_digest": "digest-1",
        }
    context["submission"] = {
        "preference": preference,
        "scores": scores,
        "at": "2026-12-01T00:00:00+00:00",
    }
    row = ab.EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="ab",
        status="SUBMITTED", sample_seed="",
        sampling_rule_version=ab.AB_SCHEMA_VERSION, reviewer="",
        context_json=context,
    )
    db.add(row)
    db.commit()
    return row.id


def _footage_session(db):
    """A footage session is what the report endpoint is addressed by."""
    from app.models import EvaluationSession

    row = EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="footage",
        status="IN_PROGRESS", sample_seed="seed", sampling_rule_version="1",
        reviewer="", context_json={},
    )
    db.add(row)
    db.commit()
    return row


def _report(db):
    footage = _footage_session(db)
    payload = report_mod.build_report(db, PROJECT_ID, footage.id, footage)
    return payload


# ---------------------------------------------------------------------------
# The defect
# ---------------------------------------------------------------------------

def test_the_report_lists_submitted_ab_rounds(db_session):
    """Reproduced before the fix: ``ab`` was ``None`` whenever any A/B row
    existed, so a completed blind review produced an empty block."""
    _submitted_row(db_session, dimension_set="2.0")
    payload = _report(db_session)
    assert payload["ab"] is not None
    assert payload["ab"].get("rounds"), "a submitted round must appear in the report"


def test_each_round_carries_its_dimension_version(db_session):
    """C.3: a reader must be able to tell a nine-dimension score from a four."""
    _submitted_row(db_session, dimension_set="2.0")
    rounds = _report(db_session)["ab"]["rounds"]
    assert rounds[0]["dimension_set"] == "2.0"
    assert len(rounds[0]["dimensions"]) == 9


def test_a_legacy_round_is_reported_as_v1(db_session):
    _submitted_row(db_session, dimension_set="1.0")
    rounds = _report(db_session)["ab"]["rounds"]
    assert rounds[0]["dimension_set"] == "1.0"
    assert len(rounds[0]["dimensions"]) == 4


def test_v1_and_v2_rounds_are_not_mixed_into_one_number(db_session):
    """Mixing scales is the exact hazard versioning exists to prevent."""
    _submitted_row(db_session, dimension_set="1.0")
    _submitted_row(db_session, dimension_set="2.0")
    block = _report(db_session)["ab"]
    by_set = {r["dimension_set"] for r in block["rounds"]}
    assert by_set == {"1.0", "2.0"}
    # The report must say why they cannot be compared.
    assert any("不可" in note or "not comparable" in note
               for note in block.get("notes", []))


def test_the_report_keeps_the_model_and_prompt_provenance(db_session):
    _submitted_row(db_session, dimension_set="2.0")
    round_ = _report(db_session)["ab"]["rounds"][0]
    assert round_["model_id"] == "test-model"
    assert round_["prompt_version"] == "v9"
    assert round_["input_digest"] == "digest-2"


def test_the_report_does_not_reveal_the_mapping_only_after_submission(db_session):
    """Every listed round is submitted, so revealing is legitimate here --
    but an unsubmitted round must not be listed at all."""
    row_id = _submitted_row(db_session, dimension_set="2.0")
    payload = _report(db_session)
    ids = [r["session_id"] for r in payload["ab"]["rounds"]]
    assert row_id in ids

    # An in-progress session must stay out of the report.
    unsubmitted = ab.EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="ab", status="IN_PROGRESS",
        sample_seed="", sampling_rule_version=ab.AB_SCHEMA_VERSION, reviewer="",
        context_json={"dimension_set": "2.0", "mapping": {"A": "model", "B": "offline_rules"}},
    )
    db_session.add(unsubmitted)
    db_session.commit()
    ids_after = [r["session_id"] for r in _report(db_session)["ab"]["rounds"]]
    assert unsubmitted.id not in ids_after


def test_a_project_without_ab_rounds_says_so(db_session):
    payload = _report(db_session)
    assert payload["ab"]["status"] == "AB_BLOCKED_NO_REAL_MODEL_PLAN"
