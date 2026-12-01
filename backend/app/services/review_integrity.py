"""TSB-372-R2-GATE-02-C — blind-review history integrity and the rating sheet.

The task book asks for two deliverables here:

* a **rating sheet** the reviewer fills in (nine GATE-02 dimensions with their
  weights);
* an **integrity report** over the historical R2 blind-review data.

The integrity check exists to catch one class of damage: a record whose meaning
changed after it was written. Concretely, a ``schema 1.0`` session scored on four
dimensions must never be read back as if it held nine, and a submitted score must
still be attributable to a plan. So the check asserts:

* the declared dimension set is known, and every stored score sits on it;
* a submitted session still carries a mapping that names both a model side and an
  offline side;
* preferences and scores are still within their declared ranges.

It **reads only**. Nothing here repairs, migrates or rewrites a row: a check that
edits its subject cannot be used as evidence about that subject.

Honesty rule: this module never reports human review as done. It has no way to
know whether a person judged anything, so it says so explicitly rather than
letting a green verdict be read as a completed review.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from . import evaluation_ab as ab

#: Verdicts. ``NO_DATA`` exists because an empty history is *no evidence*, and
#: calling that PASS is how "0/0" turns into a false green.
INTEGRITY_PASS = "INTEGRITY_PASS"
INTEGRITY_FAIL = "INTEGRITY_FAIL"
INTEGRITY_NO_DATA = "INTEGRITY_NO_DATA"

#: Score range shared by every dimension (0..4, matching the A/B scale).
SCORE_MIN = 0
SCORE_MAX = 4
SCALE_LABEL = f"{SCORE_MIN}..{SCORE_MAX}"

#: A mapping is only usable if it separates the two plans being compared.
_REQUIRED_MODES = ("model", "offline_rules")


def rating_sheet(set_version: str) -> list[dict[str, Any]]:
    """The sheet a reviewer fills in for one dimension set.

    Legacy (``1.0``) rows carry ``weight: None`` on purpose: v1 predates the
    weighting scheme, and assigning weights retroactively would change what
    those historical scores were supposed to measure.
    """
    dims = ab.DIMENSION_SETS.get(set_version)
    if dims is None:
        raise ab.AbError(
            "AB_DIMENSION_SET_UNKNOWN",
            f"unknown dimension set {set_version!r}; known: {sorted(ab.DIMENSION_SETS)}",
            422,
        )
    labels = ab.DIMENSION_LABELS[set_version]
    weights = ab.dimension_weights(set_version)
    return [
        {
            "dimension": dim,
            "label": labels[dim],
            "scale": SCALE_LABEL,
            "weight": weights.get(dim),
        }
        for dim in dims
    ]


def _check_one(row: dict) -> tuple[list[dict], list[dict], dict]:
    """Check one session. Returns ``(problems, warnings, summary)``."""
    sid = str(row.get("id") or "")
    context = row.get("context_json") or {}
    if not isinstance(context, dict):
        return ([{"session_id": sid, "code": "CONTEXT_UNREADABLE",
                  "detail": "context_json is not an object"}], [], {})

    problems: list[dict] = []
    warnings: list[dict] = []

    def problem(code: str, detail: str) -> None:
        problems.append({"session_id": sid, "code": code, "detail": detail})

    def warning(code: str, detail: str) -> None:
        warnings.append({"session_id": sid, "code": code, "detail": detail})

    # -- which scale is this record on? ----------------------------------
    declared = context.get("dimension_set")
    version = str(declared) if declared is not None else "1.0"
    if version not in ab.DIMENSION_SETS:
        problem("DIMENSION_SET_UNKNOWN",
                f"dimension_set {version!r} is not a known set")
        return problems, warnings, {"dimension_set": version}

    dimensions = ab.DIMENSION_SETS[version]
    dim_set = set(dimensions)
    submission = context.get("submission") or {}

    # -- scores must sit on the declared set -----------------------------
    scores = submission.get("scores") or {}
    if not isinstance(scores, dict):
        problem("SCORES_UNREADABLE", "submission.scores is not an object")
        scores = {}
    stored_set = submission.get("dimension_set")
    if stored_set is not None and str(stored_set) != version:
        problem("SUBMISSION_SET_MISMATCH",
                f"submission records set {stored_set!r} but the session says {version!r}")

    for side, block in scores.items():
        if side not in ("A", "B"):
            problem("SCORE_SIDE_UNKNOWN", f"unknown side {side!r} in scores")
            continue
        if not isinstance(block, dict):
            problem("SCORES_UNREADABLE", f"{side} scores is not an object")
            continue
        for dim, value in block.items():
            if dim not in dim_set:
                problem("SCORES_NOT_ON_DECLARED_SET",
                        f"{side}.{dim} is not a dimension of set {version}")
                continue
            if (isinstance(value, bool) or not isinstance(value, int)
                    or not SCORE_MIN <= value <= SCORE_MAX):
                problem("SCORE_OUT_OF_RANGE",
                        f"{side}.{dim} = {value!r} is outside {SCALE_LABEL}")

    # -- a submitted record must still be attributable -------------------
    submitted = bool(submission)
    mapping = context.get("mapping") or {}
    if submitted:
        preference = submission.get("preference")
        if preference not in ab.VALID_PREFERENCE:
            problem("PREFERENCE_INVALID", f"preference {preference!r} is not valid")
        if not isinstance(mapping, dict) or not mapping:
            problem("MAPPING_MISSING",
                    "a submitted session must keep the A/B mapping")
        else:
            modes = set(mapping.values())
            if not all(mode in modes for mode in _REQUIRED_MODES):
                problem("MAPPING_INCOMPLETE",
                        f"mapping {mapping!r} does not name both "
                        f"{_REQUIRED_MODES}")
        if not submission.get("at"):
            # Not a failure: the record can still be judged, but its date is
            # gone, which matters when comparing rounds across time.
            warning("SUBMISSION_TIMESTAMP_MISSING",
                    "submission has no timestamp; round ordering is unreliable")

    summary = {
        "session_id": sid,
        "project_id": row.get("project_id"),
        "status": row.get("status"),
        "dimension_set": version,
        "dimensions": list(dimensions),
        "submitted": submitted,
    }
    return problems, warnings, summary


def check_sessions(rows: Iterable[dict]) -> dict[str, Any]:
    """Check every session row and produce the committable integrity report.

    ``rows`` are plain dicts (``id``, ``project_id``, ``status``,
    ``context_json``) so this function has no database dependency and can be run
    against a read-only copy.
    """
    problems: list[dict] = []
    warnings: list[dict] = []
    sessions: list[dict] = []

    rows = list(rows)
    for row in rows:
        p, w, s = _check_one(row)
        problems.extend(p)
        warnings.extend(w)
        if s:
            sessions.append(s)

    checked = len(rows)
    if checked == 0:
        verdict = INTEGRITY_NO_DATA
    elif problems:
        verdict = INTEGRITY_FAIL
    else:
        verdict = INTEGRITY_PASS

    by_set: dict[str, int] = {}
    for s in sessions:
        key = str(s.get("dimension_set"))
        by_set[key] = by_set.get(key, 0) + 1

    return {
        "task": "TSB-372-R2-GATE-02-C",
        "verdict": verdict,
        "sessions_checked": checked,
        "sessions_submitted": sum(1 for s in sessions if s.get("submitted")),
        "sessions_by_dimension_set": by_set,
        "problems": problems,
        "warnings": warnings,
        "sessions": sessions,
        # The one claim this module must never make on its own.
        "human_review_evidence": False,
        "limitations": [
            "本检查只验证历史数据的结构与时标一致性，不能证明真人已完成盲评",
            "PASS 表示记录未被改写、含义未被重新解释，不表示评审结论成立",
            "评审者标识为自报；匿名与重复轮次不可当作独立用户样本",
            "空历史返回 NO_DATA，而不是 PASS",
        ],
    }


def load_sessions_from_db(session, *, project_id: str | None = None) -> list[dict]:
    """Read A/B sessions as plain dicts, without writing anything."""
    from sqlalchemy import select

    from ..models import EvaluationSession

    stmt = select(EvaluationSession).where(EvaluationSession.kind == "ab")
    if project_id:
        stmt = stmt.where(EvaluationSession.project_id == project_id)
    stmt = stmt.order_by(EvaluationSession.created_at, EvaluationSession.id)
    rows = session.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "project_id": row.project_id,
            "status": row.status,
            "context_json": dict(row.context_json or {}),
        }
        for row in rows
    ]


def to_markdown(report: dict[str, Any]) -> str:
    """Human-readable rendering of the same facts as the JSON."""
    lines: list[str] = []
    lines.append("# 历史盲评数据完整性检查（GATE-02-C）")
    lines.append("")
    lines.append(f"- 结论：`{report['verdict']}`")
    lines.append(f"- 会话数：{report['sessions_checked']}"
                 f"（已提交 {report['sessions_submitted']}）")
    sets = report.get("sessions_by_dimension_set") or {}
    if sets:
        lines.append("- 按维度集分布：" + "，".join(
            f"`{k}` × {v}" for k, v in sorted(sets.items())))
    lines.append("")
    if report["problems"]:
        lines.append("## 问题")
        lines.append("")
        lines.append("| 会话 | 代码 | 说明 |")
        lines.append("| --- | --- | --- |")
        for p in report["problems"]:
            lines.append(f"| `{p['session_id'][:8]}` | `{p['code']}` | {p['detail']} |")
        lines.append("")
    if report["warnings"]:
        lines.append("## 警告")
        lines.append("")
        lines.append("| 会话 | 代码 | 说明 |")
        lines.append("| --- | --- | --- |")
        for w in report["warnings"]:
            lines.append(f"| `{w['session_id'][:8]}` | `{w['code']}` | {w['detail']} |")
        lines.append("")
    lines.append("## 限制")
    lines.append("")
    for item in report["limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)
