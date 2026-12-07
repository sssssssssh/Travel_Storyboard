"""TSB-372-R2-REVIEW-02 — A/B scoring must reach every export format.

Review-02 found that only JSON carried the blind-review scores. The Markdown
report's "故事线 A/B" section printed a status line, and ``to_csv`` emitted claim
rows only -- so a reader of either format could not see a single score.

Three properties make the fix safe rather than merely present:

* the dimension list is read from the **live** dimension set, never hard-coded,
  so the export cannot disagree with what the server enforced;
* a legacy v1 round and a v2 round are clearly labelled and never averaged
  together;
* a round with no scores is marked as such -- it is not rendered as zeros.

CSV additionally must not disturb its existing consumers: the claim rows keep
their exact header, and A/B rows are distinguished by a ``record_type`` column.
"""

from __future__ import annotations

import csv
import io

import pytest

from app.services import evaluation_ab as ab
from app.services import evaluation_report as report_mod

PROJECT_ID = ""


@pytest.fixture(autouse=True)
def _fresh_project():
    global PROJECT_ID
    PROJECT_ID = ab._uid()
    yield
    PROJECT_ID = ""


def _scores(set_version: str, value: int) -> dict:
    dims = ab.DIMENSION_SETS[set_version]
    return {dim: value for dim in dims}


def _submitted(db, *, set_version: str = "2.0", preference: str = "A",
               note: str = "", a_value: int = 4, b_value: int = 1,
               with_scores: bool = True) -> str:
    context = {
        "schema": ab.AB_SCHEMA_VERSION if set_version == "2.0" else "1.0",
        "mapping": {"A": "model", "B": "offline_rules"},
        "model_id": "glm-test",
        "prompt_version": "v7",
        "input_digest": f"digest-{set_version}",
        "submission": {
            "preference": preference,
            "scores": ({"A": _scores(set_version, a_value),
                        "B": _scores(set_version, b_value)} if with_scores else {}),
            "note": note,
            "at": "2026-12-02T08:00:00+00:00",
        },
    }
    if set_version == "2.0":
        context["dimension_set"] = "2.0"
    row = ab.EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="ab", status="SUBMITTED",
        sample_seed="", sampling_rule_version=ab.AB_SCHEMA_VERSION,
        reviewer="tester", context_json=context,
    )
    db.add(row)
    db.commit()
    return row.id


def _footage(db):
    from app.models import EvaluationSession

    row = EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="footage", status="IN_PROGRESS",
        sample_seed="s", sampling_rule_version="1", reviewer="", context_json={},
    )
    db.add(row)
    db.commit()
    return row


def _report(db) -> dict:
    footage = _footage(db)
    return report_mod.build_report(db, PROJECT_ID, footage.id, footage)


# ---------------------------------------------------------------------------
# JSON keeps what it already had (task book 4.1)
# ---------------------------------------------------------------------------

def test_json_carries_every_required_field(db_session):
    _submitted(db_session, note="注释")
    block = _report(db_session)["ab"]
    round_ = block["rounds"][0]
    for field in ("session_id", "dimension_set", "dimensions", "preference",
                  "scores", "note", "at", "model_id", "prompt_version",
                  "input_digest", "mapping"):
        assert field in round_, field
    assert len(round_["dimensions"]) == 9
    assert len(round_["scores"]["A"]) == 9


# ---------------------------------------------------------------------------
# Markdown (task book 4.2)
# ---------------------------------------------------------------------------

def test_markdown_has_a_dedicated_ab_section(db_session):
    _submitted(db_session)
    text = report_mod.to_markdown(_report(db_session))
    assert "故事线 A/B 盲评结果" in text


def test_markdown_lists_all_nine_dimensions_with_weights(db_session):
    _submitted(db_session, a_value=4, b_value=1)
    text = report_mod.to_markdown(_report(db_session))
    for dim in ab.GATE02_DIMENSIONS:
        assert dim in text, f"dimension {dim} missing from Markdown"
    # The zero-weight dimension must be shown too, with its 0% weight.
    assert "film_structure" in text
    assert "0%" in text


def test_markdown_shows_both_sides_scores(db_session):
    _submitted(db_session, a_value=4, b_value=1)
    text = report_mod.to_markdown(_report(db_session))
    row = next(line for line in text.splitlines() if "content_recognition" in line)
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert "4" in cells and "1" in cells


def test_markdown_reports_the_review_metadata(db_session):
    _submitted(db_session)
    text = report_mod.to_markdown(_report(db_session))
    assert "glm-test" in text
    assert "v7" in text
    assert "digest-2.0" in text
    assert "2026-12-02" in text
    assert "2.0" in text


def test_markdown_never_calls_one_reviewer_a_population_win_rate(db_session):
    _submitted(db_session, preference="A")
    text = report_mod.to_markdown(_report(db_session))
    assert "胜率" not in text or "不代表" in text or "不是" in text


def test_markdown_marks_a_round_without_scores_instead_of_zeroing_it(db_session):
    _submitted(db_session, with_scores=False)
    text = report_mod.to_markdown(_report(db_session))
    assert "N/A" in text or "未评分" in text


def test_markdown_supports_multiple_rounds(db_session):
    first = _submitted(db_session, preference="A")
    second = _submitted(db_session, preference="B")
    text = report_mod.to_markdown(_report(db_session))
    assert first[:8] in text
    assert second[:8] in text


def test_markdown_distinguishes_a_v1_round_from_v2(db_session):
    _submitted(db_session, set_version="1.0")
    _submitted(db_session, set_version="2.0")
    text = report_mod.to_markdown(_report(db_session))
    assert "1.0" in text and "2.0" in text
    assert "不可" in text or "not comparable" in text


def test_markdown_does_not_average_two_lengths_into_one_number(db_session):
    _submitted(db_session, set_version="1.0", a_value=4)
    _submitted(db_session, set_version="2.0", a_value=2)
    block = _report(db_session)["ab"]
    # No combined score may be produced across sets.
    assert "combined_score" not in block
    assert block["dimension_sets"] == ["1.0", "2.0"]


# ---------------------------------------------------------------------------
# CSV (task book 4.3)
# ---------------------------------------------------------------------------

def _csv_rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def test_csv_keeps_the_original_claim_columns(db_session):
    text = report_mod.to_csv(_report(db_session))
    header = next(csv.reader(io.StringIO(text)))
    # The pre-existing consumer reads these columns by position and name.
    for column in ("session_id", "item_id", "segment_id", "channel",
                   "result_id", "claim_key", "text", "verdict", "counted"):
        assert column in header, column


def test_csv_has_one_row_per_round_per_dimension(db_session):
    _submitted(db_session, set_version="2.0")
    rows = [r for r in _csv_rows(report_mod.to_csv(_report(db_session)))
            if r.get("record_type") == "ab_score"]
    assert len(rows) == 9
    assert {r["dimension"] for r in rows} == set(ab.GATE02_DIMENSIONS)


def test_csv_ab_rows_carry_the_required_fields(db_session):
    _submitted(db_session)
    rows = [r for r in _csv_rows(report_mod.to_csv(_report(db_session)))
            if r.get("record_type") == "ab_score"]
    row = rows[0]
    for field in ("record_type", "session_id", "dimension_set", "dimension",
                  "A_score", "B_score", "weight", "preference", "model_id",
                  "prompt_version", "input_digest", "reviewer", "reviewed_at",
                  "note"):
        assert field in row, field


def test_csv_keeps_two_record_types_apart(db_session):
    _submitted(db_session)
    rows = _csv_rows(report_mod.to_csv(_report(db_session)))
    kinds = {r.get("record_type") for r in rows}
    assert "ab_score" in kinds
    # Claim rows keep their original (empty) record_type marked explicitly.
    assert all(r.get("record_type") in ("ab_score", "claim", "") for r in rows)


def test_csv_writes_the_real_weight(db_session):
    _submitted(db_session)
    rows = {r["dimension"]: r for r in _csv_rows(report_mod.to_csv(_report(db_session)))
            if r.get("record_type") == "ab_score"}
    assert rows["content_recognition"]["weight"] == "0.2"
    assert rows["film_structure"]["weight"] == "0.0"


def test_csv_escapes_chinese_commas_quotes_and_newlines(db_session):
    note = '中文备注，含"引号"与\n换行'
    _submitted(db_session, note=note)
    text = report_mod.to_csv(_report(db_session))
    back = [r for r in _csv_rows(text) if r.get("record_type") == "ab_score"]
    assert back[0]["note"] == note
    # RFC 4180 quoting: the embedded quote is doubled.
    assert '""' in text


def test_csv_marks_an_unscored_round_instead_of_writing_zero(db_session):
    _submitted(db_session, with_scores=False)
    rows = [r for r in _csv_rows(report_mod.to_csv(_report(db_session)))
            if r.get("record_type") == "ab_score"]
    # A missing score is rendered as N/A (the same token the Markdown export
    # uses), never as 0 -- 0 would be a rating nobody gave.
    assert rows, "the round must still be listed so a reader sees it exists"
    assert all(r["A_score"] == "N/A" for r in rows)
    assert all(r["B_score"] == "N/A" for r in rows)


def test_csv_never_writes_a_fabricated_zero_score(db_session):
    """Guards the specific historical bug: gap-filling with 0."""
    _submitted(db_session, with_scores=False)
    text = report_mod.to_csv(_report(db_session))
    rows = [r for r in csv.DictReader(io.StringIO(text))
            if r.get("record_type") == "ab_score"]
    assert all(r["A_score"] != "0" for r in rows)
    assert all(r["B_score"] != "0" for r in rows)


def test_csv_writes_the_legacy_dimension_set_label(db_session):
    _submitted(db_session, set_version="1.0")
    rows = [r for r in _csv_rows(report_mod.to_csv(_report(db_session)))
            if r.get("record_type") == "ab_score"]
    assert {r["dimension_set"] for r in rows} == {"1.0"}
    assert {r["dimension"] for r in rows} == set(ab.LEGACY_DIMENSIONS)


def test_csv_of_a_project_without_ab_still_parses(db_session):
    text = report_mod.to_csv(_report(db_session))
    assert next(csv.reader(io.StringIO(text))), "header must always be present"


# ---------------------------------------------------------------------------
# Blind safety: an in-progress round never reaches an export
# ---------------------------------------------------------------------------

def test_an_unsubmitted_round_is_absent_from_every_format(db_session):
    pending = ab.EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="ab", status="IN_PROGRESS",
        sample_seed="", sampling_rule_version=ab.AB_SCHEMA_VERSION, reviewer="",
        context_json={"dimension_set": "2.0",
                      "mapping": {"A": "model", "B": "offline_rules"}},
    )
    db_session.add(pending)
    db_session.commit()
    report = _report(db_session)
    assert pending.id not in report_mod.to_markdown(report)
    assert pending.id not in report_mod.to_csv(report)
    assert pending.id[:8] not in report_mod.to_markdown(report)


# ---------------------------------------------------------------------------
# Exporting is pure: it must not call a model
# ---------------------------------------------------------------------------

def test_export_performs_no_model_call(db_session, monkeypatch):
    """The report is a read; nothing in it may reach the network."""
    import httpx

    def _explode(*args, **kwargs):  # pragma: no cover - only reached on failure
        raise AssertionError("export must not perform an HTTP call")

    monkeypatch.setattr(httpx, "post", _explode)
    monkeypatch.setattr(httpx, "get", _explode)
    _submitted(db_session)
    report = _report(db_session)
    report_mod.to_markdown(report)
    report_mod.to_csv(report)
    report_mod.to_json(report)


# ---------------------------------------------------------------------------
# TSB-372-R2-REVIEW-02-FIX-01 — exports must not invent a total either
# ---------------------------------------------------------------------------
#
# ``weighted_total`` now refuses a record missing its zero-weight dimension. The
# export paths call it and must degrade to "no total" rather than crash, and the
# three formats must agree with each other about that.


def _round_with(db, *, scores: dict, set_version: str = "2.0",
                preference: str = "A") -> str:
    """Persist a submitted round whose stored scores are exactly ``scores``.

    Used to build *historical* rows that violate today's completeness rule --
    which is how an old record would look if it was written before the rule
    existed. The export must handle them rather than assume they are valid.
    """
    from app.models import EvaluationSession

    context = {
        "schema": ab.AB_SCHEMA_VERSION,
        "mapping": {"A": "model", "B": "offline_rules"},
        "model_id": "m-fix01",
        "prompt_version": "v1",
        "input_digest": "digest-fix01",
        "submission": {
            "preference": preference,
            "scores": scores,
            "note": "",
            "at": "2026-12-05T00:00:00+00:00",
        },
    }
    if set_version == "2.0":
        context["dimension_set"] = "2.0"
    row = EvaluationSession(
        id=ab._uid(), project_id=PROJECT_ID, kind="ab", status="SUBMITTED",
        sample_seed="", sampling_rule_version=ab.AB_SCHEMA_VERSION,
        reviewer="tester", context_json=context,
    )
    db.add(row)
    db.commit()
    return row.id


def test_a_complete_v2_round_still_exports_a_total(db_session):
    """Normal nine-dimension data keeps producing a total in every format."""
    full = {dim: 2 for dim in ab.GATE02_DIMENSIONS}
    full["film_structure"] = 4
    _round_with(db_session, scores={"A": full, "B": dict(full)})
    report = _report(db_session)

    round_ = report["ab"]["rounds"][0]
    assert round_["weighted"]["A"]["weighted_score"] == pytest.approx(2.0)
    assert round_["weighted"]["A"]["unweighted_scores"] == {"film_structure": 4}

    md = report_mod.to_markdown(report)
    assert "综合评分（A 侧）：**2.0**" in md
    assert "film_structure=4" in md

    rows = [r for r in _csv_rows(report_mod.to_csv(report))
            if r.get("record_type") == "ab_score"]
    assert any(r["dimension"] == "film_structure" and r["A_score"] == "4"
               for r in rows)


def test_a_round_missing_film_structure_gets_no_total(db_session):
    """The historical shape this fix is about: eight of nine dimensions."""
    scores = {dim: 4 for dim in ab.GATE02_DIMENSIONS if dim != "film_structure"}
    _round_with(db_session, scores={"A": dict(scores), "B": dict(scores)})
    report = _report(db_session)

    round_ = report["ab"]["rounds"][0]
    # No fabricated number on either side.
    assert round_["weighted"]["A"] is None
    assert round_["weighted"]["B"] is None

    md = report_mod.to_markdown(report)
    assert "综合评分（A 侧）：N/A" in md
    assert "综合评分（B 侧）：N/A" in md


def test_one_incomplete_side_does_not_suppress_the_other(db_session):
    """A/B are scored independently; one gap must not hide the other's total."""
    full = {dim: 2 for dim in ab.GATE02_DIMENSIONS}
    partial = {dim: 3 for dim in ab.GATE02_DIMENSIONS if dim != "film_structure"}
    _round_with(db_session, scores={"A": full, "B": partial})
    report = _report(db_session)

    round_ = report["ab"]["rounds"][0]
    assert round_["weighted"]["A"]["weighted_score"] == pytest.approx(2.0)
    assert round_["weighted"]["B"] is None

    md = report_mod.to_markdown(report)
    assert "综合评分（A 侧）：**2.0**" in md
    assert "综合评分（B 侧）：N/A" in md


def test_the_three_formats_agree_on_whether_a_total_exists(db_session):
    """JSON, Markdown and CSV must not disagree about validity."""
    scores = {dim: 4 for dim in ab.GATE02_DIMENSIONS if dim != "film_structure"}
    _round_with(db_session, scores={"A": dict(scores), "B": dict(scores)})
    report = _report(db_session)

    json_total = report["ab"]["rounds"][0]["weighted"]["A"]
    md = report_mod.to_markdown(report)
    csv_rows = [r for r in _csv_rows(report_mod.to_csv(report))
                if r.get("record_type") == "ab_score"]

    assert json_total is None
    assert "N/A" in md
    # CSV deliberately still lists every dimension of the set, including the
    # unscored one, so a reader can see that film_structure exists and was not
    # filled in. The absence of a total is consistent with that: the row is
    # present and marked N/A rather than dropped.
    assert len(csv_rows) == 9
    film = next(r for r in csv_rows if r["dimension"] == "film_structure")
    assert film["A_score"] == "N/A"
    assert film["B_score"] == "N/A"


def test_an_invalid_zero_weight_value_in_history_does_not_break_export(db_session):
    """An old row with film_structure=9 must render without a total, not crash."""
    full = {dim: 2 for dim in ab.GATE02_DIMENSIONS}
    broken = dict(full) | {"film_structure": 9}
    _round_with(db_session, scores={"A": broken, "B": dict(full)})
    report = _report(db_session)
    round_ = report["ab"]["rounds"][0]
    assert round_["weighted"]["A"] is None
    assert round_["weighted"]["B"]["weighted_score"] == pytest.approx(2.0)
    # Rendering must still succeed and still show the stored value.
    md = report_mod.to_markdown(report)
    assert "N/A" in md
    report_mod.to_csv(report)


def test_v1_rounds_still_have_no_total_in_any_format(db_session):
    """v1 predates weights; no format may invent one for it."""
    legacy = {dim: 2 for dim in ab.LEGACY_DIMENSIONS}
    _round_with(db_session, scores={"A": legacy, "B": dict(legacy)},
                set_version="1.0")
    report = _report(db_session)
    round_ = report["ab"]["rounds"][0]
    assert round_["dimension_set"] == "1.0"
    assert round_["weighted"]["A"] is None

    md = report_mod.to_markdown(report)
    assert "N/A" in md
    rows = [r for r in _csv_rows(report_mod.to_csv(report))
            if r.get("record_type") == "ab_score"]
    assert {r["dimension_set"] for r in rows} == {"1.0"}
