"""TSB-371-C — blind A/B between the offline plan and a real model plan.

The blind is the whole point, so the design puts the mapping on the server:

* the A/B *side* assignment is generated with a CSPRNG and stored; it is never
  derived from the plan's mode, and never sent to the browser before submission;
* both sides are rendered from an identical projection, so nothing in the payload
  (title, variant id, logline) can hint at which is the model;
* the reveal happens only after a preference is submitted, and the honest metric
  is reported beside it — with one reviewer, the output is *that reviewer's
  preference*, never a "win rate".

Pairing is refused unless the two plans are genuinely comparable: same project,
same ``input_digest``, same candidate count and target duration, both validated,
and neither being a mock.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import EvaluationSession
from . import director_plan_validation as plan_validation
from .director_plan_schema import PlanDraft, PlanningBrief

AB_SCHEMA_VERSION = "1.1"

# ---------------------------------------------------------------------------
# TSB-372-R2-GATE-02-C — versioned dimension sets
# ---------------------------------------------------------------------------
#
# GATE-02 asks for nine review dimensions. The product shipped four, and five
# submitted sessions already hold scores on that four-point scale. Changing the
# scale in place would silently re-interpret historical numbers, so the sets are
# **versioned** instead:
#
#   * ``1.0`` — the original four dimensions. Frozen: never edited, because rows
#     already record it and a later reader must be able to trust what it meant.
#   * ``2.0`` — the GATE-02 nine dimensions, used by every new session.
#
# A session stores the set it was created with, so a score's meaning never has
# to be guessed.

#: The original four. **Frozen** -- five submitted sessions depend on it.
LEGACY_DIMENSIONS: tuple[str, ...] = (
    "coherence",
    "pacing",
    "reason_credibility",
    "operability",
)

#: GATE-02's nine: content, subject, action, time, shot choice, edit rationale,
#: time placement, continuity, film structure.
GATE02_DIMENSIONS: tuple[str, ...] = (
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

#: Version -> dimensions. A closed set: an unknown version is refused rather
#: than falling back to a default scale.
DIMENSION_SETS: dict[str, tuple[str, ...]] = {
    "1.0": LEGACY_DIMENSIONS,
    "2.0": GATE02_DIMENSIONS,
}

DIMENSION_LABELS: dict[str, dict[str, str]] = {
    "1.0": {
        "coherence": "连贯性",
        "pacing": "节奏",
        "reason_credibility": "理由可信度",
        "operability": "可操作性",
    },
    "2.0": {
        "content_recognition": "内容识别",
        "subject_recognition": "主体识别",
        "action_understanding": "动作理解",
        "temporal_understanding": "时间理解",
        "shot_selection": "镜头选择",
        "edit_rationale": "剪辑理由",
        "time_placement": "时间定位",
        "continuity": "连贯性",
        "film_structure": "成片结构",
    },
}

#: GATE-02-E weights. Legitimate *because* they are version-scoped: v1 predates
#: weights, so giving it weights now would rewrite what those scores meant.
#:
#: Note the deliberate inconsistency inherited from the task book: GATE-02-C
#: lists **nine** review dimensions (including 成片结构), while GATE-02-E's
#: weight table lists **eight** and totals exactly 100%. ``film_structure``
#: therefore carries weight 0 -- it is still **required to be scored** and is
#: reported on its own, but it does not contribute to the weighted total. A
#: 0-weight dimension must never be treated as "may be skipped": dropping it
#: would silently discard the only record of whole-film structure.
_GATE02_WEIGHTS: dict[str, float] = {
    "content_recognition": 0.20,
    "subject_recognition": 0.10,
    "action_understanding": 0.15,
    "temporal_understanding": 0.15,
    "shot_selection": 0.15,
    "edit_rationale": 0.10,
    "time_placement": 0.10,
    "continuity": 0.05,
    "film_structure": 0.00,
}

#: Dimensions that must still be scored even though they carry no weight.
#: Kept as data so "score it but exclude it from the total" is one rule, not a
#: convention a future reader has to rediscover.
REQUIRED_UNWEIGHTED_DIMENSIONS: tuple[str, ...] = ("film_structure",)

#: The version a brand-new session is created with.
CURRENT_DIMENSION_SET = "2.0"

#: Kept for callers that predate versioning; equals the legacy tuple.
DIMENSIONS = LEGACY_DIMENSIONS

VALID_PREFERENCE = ("A", "B", "TIE", "UNABLE", "NEITHER")


def dimension_weights(set_version: str) -> dict[str, float]:
    """Weights for a dimension set, or ``{}`` when that set defines none.

    v1 has no weights on purpose: inventing them retroactively would assign a
    meaning to historical scores that the reviewer never agreed to.
    """
    if set_version == "2.0":
        return dict(_GATE02_WEIGHTS)
    return {}


def weighted_total(scores: dict[str, int], *, set_version: str) -> dict[str, Any]:
    """Weighted score for one side, **refusing to guess** missing dimensions.

    GATE-02-E asks for a comparable number; the honest way to produce one is to
    require the dimensions it is made of. Treating a missing 15% dimension as
    zero would understate the plan, and dropping it and renormalising would
    overstate it -- both silently change the meaning of the total, so both are
    refused instead.

    REVIEW-02-FIX-01: **weight never decides whether a dimension is required.**
    This function used to filter its required set to ``weight > 0`` and then skip
    zero-weight dimensions inside the summation loop, so ``film_structure`` was
    never required and never validated: it could be absent, ``None``, ``True``,
    ``2.5`` or ``9`` and a valid total still came back. That made this function
    disagree with :func:`validate_scores`, which requires all nine.

    The required set now comes from :func:`required_dimensions`, the same source
    the validator uses, and every required score is type-checked here too --
    calling this function directly must not be less safe than going through the
    API. Zero-weight dimensions are still excluded from the arithmetic and
    returned separately under ``unweighted_scores``.
    """
    weights = dimension_weights(set_version)
    if not weights:
        raise AbError(
            "AB_NO_WEIGHTS",
            f"dimension set {set_version!r} defines no weights; a weighted total "
            "would be an invented one",
            422,
        )

    if not isinstance(scores, dict):
        raise AbError("AB_SCORE_INVALID", "scores must be an object", 422)

    required = required_dimensions(set_version)
    required_set = set(required)

    # Unknown names would silently sit in `scores` and be ignored; refuse them
    # so a caller cannot smuggle a v1 name into a v2 computation.
    unknown = sorted(dim for dim in scores if dim not in required_set)
    if unknown:
        raise AbError(
            "AB_SCORE_DIMENSION_UNKNOWN",
            f"dimensions {unknown} are not part of set {set_version}",
            422,
        )

    # Completeness first: a missing dimension is a different failure from a
    # malformed one, and the caller needs to tell them apart.
    missing = [dim for dim in required if dim not in scores]
    if missing:
        raise AbError(
            "AB_SCORES_INCOMPLETE",
            f"cannot compute a weighted total: missing {missing} "
            f"(set {set_version} requires all {len(required)})",
            422,
        )

    # Type/value check every required score, including the zero-weight ones.
    for dim in required:
        value = scores[dim]
        if value is None:
            raise AbError(
                "AB_SCORE_INVALID",
                f"{dim} is null; every required dimension needs a 0..4 integer",
                422,
            )
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 4:
            raise AbError("AB_SCORE_INVALID", f"{dim} must be 0..4", 422)

    total = 0.0
    for dim, weight in weights.items():
        if weight <= 0:
            continue
        total += float(scores[dim]) * weight

    # Scores are 0..4; express the total on the same 0..4 scale so it is
    # directly comparable to an individual dimension score.
    return {
        "set_version": set_version,
        "weighted_score": round(total, 4),
        "scale": "0..4",
        "contributing_dimensions": sorted(
            dim for dim, w in weights.items() if w > 0),
        "excluded_dimensions": sorted(
            dim for dim, w in weights.items() if w <= 0),
        # Zero-weight scores are preserved for the reader, never folded in.
        "unweighted_scores": {
            dim: scores[dim] for dim in REQUIRED_UNWEIGHTED_DIMENSIONS
            if dim in scores
        },
    }


def dimensions_for(context: dict) -> tuple[str, ...]:
    """The dimension set a stored session was scored on.

    Absence means v1: every row written before GATE-02 lacks the field, so a
    missing version can only mean legacy. An *unrecognised* version, on the
    other hand, is refused -- scoring against a guessed scale would corrupt the
    record silently.
    """
    version = (context or {}).get("dimension_set")
    if version is None:
        return LEGACY_DIMENSIONS
    try:
        return DIMENSION_SETS[str(version)]
    except KeyError:
        raise AbError(
            "AB_DIMENSION_SET_UNKNOWN",
            f"unknown dimension set {version!r}; known: {sorted(DIMENSION_SETS)}",
            422,
        ) from None


def required_dimensions(set_version: str) -> tuple[str, ...]:
    """Every dimension a reviewer must score for ``set_version``.

    REVIEW-02: this is the single source of the "what must be present" rule.
    A dimension is required if it is in the set at all -- **including** the
    zero-weight ones listed in :data:`REQUIRED_UNWEIGHTED_DIMENSIONS`. Weight
    decides how a score contributes to the total; it never decides whether the
    score has to exist.

    ``dimension_weights()`` is consulted so that a set whose weights say nothing
    about a dimension cannot silently drop it: every member of the set is
    required, and the weights only annotate how each contributes.
    """
    if set_version not in DIMENSION_SETS:
        raise AbError(
            "AB_DIMENSION_SET_UNKNOWN",
            f"unknown dimension set {set_version!r}; known: {sorted(DIMENSION_SETS)}",
            422,
        )
    dimensions = DIMENSION_SETS[set_version]
    # Every weighted dimension must be present, and so must every unweighted
    # one that GATE-02 marked required. The union is the whole set by
    # construction; written explicitly so a future unweighted addition fails
    # loudly here instead of being silently treated as optional.
    weighted = dimension_weights(set_version)
    unaccounted = [d for d in dimensions
                   if d not in weighted and d not in REQUIRED_UNWEIGHTED_DIMENSIONS]
    if set_version == "2.0" and unaccounted:
        raise AbError(
            "AB_DIMENSION_UNCLASSIFIED",
            f"dimensions {unaccounted} are neither weighted nor listed as "
            "required-unweighted; the set and its rules disagree",
            500,
        )
    return tuple(dimensions)


def validate_scores(payload: dict, *, set_version: str, side: str,
                    data: dict | None = None) -> dict[str, int]:
    """Validate one side's scores against that session's own dimension set.

    Three rules, enforced server-side so a client cannot bypass them by
    dropping its own ``required`` attributes:

    1. **completeness** -- every dimension of the set must be present. A missing
       dimension is refused, not defaulted to 0 and not silently dropped;
    2. **no nulls** -- ``None`` used to be skipped, which let a client omit a
       required dimension by sending it explicitly as ``null``;
    3. **values** -- each must be an ``int`` in 0..4. ``bool`` is refused even
       though Python treats it as ``int``, and ``float`` is refused so ``2.0``
       cannot stand in for ``2``.

    Only dimensions of the session's set may appear: a v2 session cannot be
    scored with ``coherence``, and a v1 session cannot be scored with
    ``content_recognition``.
    """
    raw = payload.get(f"{side.lower()}_scores")
    if raw is None:
        raise AbError(
            "AB_SCORES_INCOMPLETE",
            f"{side} scores are missing entirely",
            422,
        )
    if not isinstance(raw, dict):
        raise AbError("AB_SCORE_INVALID", f"{side} scores must be an object", 422)

    allowed = required_dimensions(set_version)
    allowed_set = set(allowed)

    block: dict[str, int] = {}
    for dim, value in raw.items():
        if dim not in allowed_set:
            raise AbError(
                "AB_SCORE_DIMENSION_UNKNOWN",
                f"{side}.{dim} is not a dimension of set {set_version}; "
                f"allowed: {list(allowed)}",
                422,
            )
        if value is None:
            # REVIEW-02: skipping ``None`` let a client omit a required
            # dimension by naming it explicitly.
            raise AbError(
                "AB_SCORE_INVALID",
                f"{side}.{dim} is null; every required dimension needs a 0..4 integer",
                422,
            )
        # ``bool`` is a subclass of ``int``: accepting it would record a fake 1.
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 4:
            raise AbError("AB_SCORE_INVALID", f"{side}.{dim} must be 0..4", 422)
        block[dim] = value

    missing = [dim for dim in allowed if dim not in block]
    if missing:
        raise AbError(
            "AB_SCORES_INCOMPLETE",
            f"{side} is missing required dimensions: {missing} "
            f"(set {set_version} requires all {len(allowed)})",
            422,
        )
    return block



class AbError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        self.code = code
        self.message = message
        self.status = status
        super().__init__(f"{code}: {message}")


@dataclass
class AbPair:
    session: EvaluationSession
    left: dict[str, Any]
    right: dict[str, Any]
    mapping: dict[str, str]


def _variant_snapshot(variant, *, side: str) -> dict[str, Any]:
    """Server-only snapshot. Original prose is released after submission."""
    section_ids = {section.section_id: f"section-{i}"
                   for i, section in enumerate(variant.sections, 1)}
    return {
        "side": side,
        "title": variant.title,
        "logline": variant.logline,
        "sections": [
            {"section_id": section_ids[s.section_id], "kind": s.kind, "title": s.title}
            for s in variant.sections
        ],
        "shots": [
            {
                "order": i + 1,
                "segment_id": shot.segment_id,
                "section_id": section_ids.get(shot.section_id),
                "source_in_sec": shot.source_in_sec,
                "source_out_sec": shot.source_out_sec,
                "planned_duration_sec": shot.planned_duration_sec,
                "timeline_start_sec": shot.timeline_start_sec,
                "narrative_role": shot.narrative_role,
                "selection_reason": shot.selection_reason,
                # Claims keep their *content* but not their provenance labels,
                # which would otherwise reveal whether rules or a model wrote them.
                "claims": [c.text for c in shot.claims],
                "needs_review": list(shot.needs_review),
                "transition_hint": shot.transition_hint,
                "pacing_hint": shot.pacing_hint,
            }
            for i, shot in enumerate(variant.shots)
        ],
        "total_duration_sec": variant.total_duration_sec,
        "target_duration_sec": variant.target_duration_sec,
        "duration_gap_sec": variant.duration_gap_sec,
        "storyline": {
            "opening": _roles(variant, "opening"),
            "development": _roles(variant, "development"),
            "turning_point": _roles(variant, "turning_point"),
            "climax": _roles(variant, "climax"),
            "closing": _roles(variant, "closing"),
        },
    }


def _roles(variant, role: str) -> list[int]:
    return [i + 1 for i, s in enumerate(variant.shots) if s.narrative_role == role]


_ROLE_LABELS = dict(zip(
    ("opening", "development", "turning_point", "climax", "closing"),
    ("开场", "展开", "转折", "高潮", "收束"),
))
_SECTION_KINDS = ("opening", "body", "closing", "custom")


def _neutral_variant(snapshot: dict, *, side: str) -> dict[str, Any]:
    """Derive the display from cuts alone, including for pre-R1 snapshots."""
    sections = []
    ids = {}
    for index, section in enumerate(snapshot.get("sections") or [], 1):
        section_id = f"section-{index}"
        ids[section.get("section_id")] = section_id
        kind = section.get("kind")
        sections.append({"section_id": section_id,
                         "kind": kind if kind in _SECTION_KINDS else "custom",
                         "title": f"段落 {index}"})
    shots = []
    storyline = {role: [] for role in _ROLE_LABELS}
    for index, shot in enumerate(snapshot.get("shots") or [], 1):
        role = shot.get("narrative_role")
        if role not in _ROLE_LABELS:
            role = "development"
        storyline[role].append(index)
        duration = shot["planned_duration_sec"]
        shots.append({
            "order": index,
            "segment_id": shot["segment_id"],
            "section_id": ids.get(shot.get("section_id")),
            "source_in_sec": shot["source_in_sec"],
            "source_out_sec": shot["source_out_sec"],
            "planned_duration_sec": duration,
            "timeline_start_sec": shot["timeline_start_sec"],
            "narrative_role": role,
            "selection_reason": f"第 {index} 个镜头承担{_ROLE_LABELS[role]}，选用 {duration:.3f} 秒。",
            "claims": [],
            "needs_review": [],
            "transition_hint": "以直接切换预览" if index > 1 else "从此镜头开始",
            "pacing_hint": f"保留 {duration:.3f} 秒",
        })
    return {"side": side, "sections": sections, "shots": shots, "storyline": storyline,
            **{field: snapshot.get(field, 0) for field in (
                "total_duration_sec", "target_duration_sec", "duration_gap_sec",
            )}}


#: Fields the real model adapter stamps onto a draft after a successful call.
RECEIPT_FIELDS = ("model_id", "provider", "call_id", "elapsed_ms")


def has_model_receipt(plan: PlanDraft, *, session=None,
                      project_id: str = "") -> bool:
    """True only when the plan's receipt names a *server* record of a real call.

    TSB-371 asked whether four fields were non-empty, which a client satisfies by
    typing them. A client-supplied receipt is therefore treated as **no evidence**:
    the only thing that counts is a row in ``model_call_records`` written by the
    trusted planner path, belonging to the same project, for a call that succeeded.

    Without a ``session`` there is no way to check, so the answer is False. Pairing
    must never fall back to trusting the document.
    """
    if session is None:
        return False

    summary = getattr(plan, "request_summary", None) or {}
    receipt = summary.get("receipt") if isinstance(summary, dict) else None
    if not isinstance(receipt, dict):
        return False

    call_id = receipt.get("call_id")
    if not isinstance(call_id, str) or not call_id.strip():
        return False

    from ..models import ModelCallRecord

    row = session.get(ModelCallRecord, call_id.strip())
    if row is None or not row.succeeded or row.error_code:
        return False
    if not row.purpose or row.purpose != "director_plan":
        return False
    if project_id and row.project_id != project_id:
        return False
    # A call recorded for a different project is not evidence for this one.
    if not project_id and row.project_id != plan.project_id:
        return False
    return (row.channel == "plan_text"
            and row.model_id == receipt.get("model_id")
            and len(row.result_digest or "") == 64
            and secrets.compare_digest(row.result_digest, receipt_digest(plan)))


def receipt_digest(plan: PlanDraft) -> str:
    """Bind the full validated plan and request receipt, independent of JSON key order."""
    material = json.dumps(plan.model_dump(mode="json"), sort_keys=True,
                          ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def record_model_call(session, *, call_id: str, channel: str, project_id: str,
                      purpose: str, succeeded: bool, model_id: str = "",
                      result_digest: str = "", request_bytes: int = 0,
                      response_bytes: int = 0, elapsed_ms: int = 0,
                      error_code: str = "") -> None:
    """Write the server-side proof. Called by the trusted planner path only."""
    from ..models import ModelCallRecord

    session.add(ModelCallRecord(
        id=call_id, channel=channel, project_id=project_id, purpose=purpose,
        result_digest=result_digest, succeeded=succeeded, model_id=model_id,
        request_bytes=request_bytes, response_bytes=response_bytes,
        elapsed_ms=elapsed_ms, error_code=error_code,
    ))
    session.flush()


def content_fingerprint(plan: PlanDraft) -> str:
    """What the plan actually *cuts* — and nothing else.

    TSB-371 hashed the whole draft minus a few fields, so ``planning_mode`` and the
    model metadata sat inside the hash. Two plans cutting the same shots from the
    same windows therefore looked different, and an A/B between them was accepted
    even though the reviewer was comparing a plan with itself.

    Included: shot order, segment, source window, narrative role, section.
    Excluded: planning_mode, model/provider/call ids, warnings, limitations,
    selection_reason prose, titles, loglines. Two planners may explain the same cut
    differently; that is not a different edit.
    """
    if not plan.variants:
        return hashlib.sha256(b"empty").hexdigest()[:32]

    variant = plan.variants[0]
    section_ids = {section.section_id: i for i, section in enumerate(variant.sections)}
    shape = {
        "total_duration_sec": round(float(variant.total_duration_sec), 3),
        "target_duration_sec": round(float(variant.target_duration_sec), 3),
        "sections": [s.kind for s in variant.sections],
        "shots": [
            {
                "order": index,
                "segment_id": shot.segment_id,
                "asset_id": shot.asset_id,
                "source_in_sec": round(float(shot.source_in_sec), 3),
                "source_out_sec": round(float(shot.source_out_sec), 3),
                "narrative_role": shot.narrative_role,
                "section": section_ids.get(shot.section_id),
            }
            for index, shot in enumerate(variant.shots)
        ],
    }
    raw = json.dumps(shape, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _fingerprint(plan: PlanDraft) -> str:
    """Deprecated alias kept so older call sites keep working."""
    return content_fingerprint(plan)


def _experiment_metadata(plan: PlanDraft) -> dict[str, Any] | None:
    """Extract grouping dimensions from the receipt-bound request summary."""
    summary = plan.request_summary
    brief, snapshot = summary.get("brief"), summary.get("input_snapshot")
    if not isinstance(brief, dict) or not isinstance(snapshot, dict):
        return None
    theme = brief.get("theme_digest")
    limit = snapshot.get("max_candidates")
    if (not isinstance(theme, str) or len(theme) != 64
            or any(char not in "0123456789abcdef" for char in theme)
            or type(limit) is not int or limit < 1):
        return None
    try:
        settings = PlanningBrief.model_validate({k: v for k, v in brief.items() if k != "theme_digest"})
    except ValueError:
        return None
    if brief != {**settings.audit_summary(), "theme_digest": theme}:
        return None
    target = plan.variants[0].target_duration_sec
    if settings.target_duration_sec != target or snapshot.get("digest") != plan.source_input_digest:
        return None
    metadata = {
        "input_digest": plan.source_input_digest,
        "input_version": snapshot.get("version"),
        "prompt_version": summary.get("prompt_version"),
        "model_id": summary["receipt"].get("model_id"),
        "theme_digest": theme,
        "target_duration_sec": target,
        "candidate_limit": limit,
        "brief_digest": hashlib.sha256(json.dumps(
            settings.audit_summary() | {"theme_digest": theme},
            sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest(),
    }
    if not all(isinstance(metadata[key], str) and metadata[key] for key in (
        "input_digest", "input_version", "prompt_version", "model_id",
    )):
        return None
    return metadata


def check_pairing(offline: PlanDraft, model: PlanDraft, planning_input,
                  *, session=None, project_id: str = "") -> list[dict]:
    """Every reason this pair must NOT be presented as a fair A/B."""
    problems: list[dict] = []

    if offline.planning_mode != "offline_rules":
        problems.append({"code": "AB_LEFT_NOT_OFFLINE",
                         "message": "the baseline plan is not an offline rules plan"})

    # Comparability first: "these are two different inputs" is a more actionable
    # finding than "the right side is not backed by a call", so it is reported first.
    if offline.project_id != model.project_id or (project_id and offline.project_id != project_id):
        problems.append({"code": "AB_PROJECT_MISMATCH",
                         "message": "两个方案属于不同项目"})
    if offline.source_input_digest != model.source_input_digest:
        problems.append({"code": "AB_INPUT_DIGEST_MISMATCH",
                         "message": "两份方案的输入摘要不同，不能称 A/B"})

    if model.planning_mode != "model":
        problems.append({"code": "AB_NO_REAL_MODEL_PLAN",
                         "message": "右侧不是真实模型方案（Mock 或离线），不能作为 B 侧"})
    elif not has_model_receipt(model, session=session, project_id=project_id):
        # The label is not evidence. TSB-370 produced "model" drafts from a stub
        # provider; a plan may only stand as the model side if it carries the
        # receipt the real adapter writes when it actually called the endpoint.
        problems.append({"code": "AB_NO_REAL_MODEL_PLAN",
                         "message": "该方案没有真实模型调用回执，不能作为 B 侧"})

    if not offline.variants or not model.variants:
        problems.append({"code": "AB_EMPTY_PLAN", "message": "有一侧没有任何方案"})
        return problems

    left = offline.variants[0]
    right = model.variants[0]
    if abs(left.target_duration_sec - right.target_duration_sec) > 1e-6:
        problems.append({"code": "AB_TARGET_MISMATCH",
                         "message": "目标时长不同，比较不公平"})

    if content_fingerprint(offline) == content_fingerprint(model):
        problems.append({"code": "AB_NOT_DISTINCT",
                         "message": "两份方案内容完全相同，不能作为独立对比"})

    # Both plans must still satisfy the shared validator. Without a planning input
    # there is nothing to validate against; the caller that omits it is checking
    # pairing rules only, so skip rather than crash.
    for label, plan in (("left", offline), ("right", model)):
        if planning_input is None:
            continue
        leftover = plan_validation.validate_plan(plan, planning_input)
        if leftover:
            problems.append({
                "code": "AB_PLAN_INVALID",
                "message": f"{label} 方案未通过校验",
                "problems": [p.as_dict() for p in leftover],
            })
    return problems


def create_ab_session(
    session: Session, project_id: str, offline: PlanDraft, model: PlanDraft,
    planning_input, *, reviewer: str = "",
) -> AbPair:
    """Pair two plans and fix the blind mapping on the server."""
    problems = check_pairing(offline, model, planning_input,
                             session=session, project_id=project_id)
    if problems:
        detail = "; ".join(
            f"{p['code']}:{p.get('message','')}"
            + (": " + str([q.get("code") for q in p.get("problems", [])]) if p.get("problems") else "")
            for p in problems[:3])
        raise AbError(
            problems[0]["code"],
            detail, 409 if problems[0]["code"] != "AB_NO_REAL_MODEL_PLAN" else 422)

    # Cryptographically random, stored, and only revealed after submission.
    model_on_left = secrets.randbelow(2) == 0
    mapping = {
        "A": "model" if model_on_left else "offline_rules",
        "B": "offline_rules" if model_on_left else "model",
    }

    offline_variant = offline.variants[0]
    model_variant = model.variants[0]
    left_variant, right_variant = ((model_variant, offline_variant) if model_on_left
                                   else (offline_variant, model_variant))

    payload = {
        "schema": AB_SCHEMA_VERSION,
        # TSB-372-R2-GATE-02-C: new sessions are scored on the GATE-02 nine
        # dimensions. Recording it here means a later reader can tell a v2
        # record from a legacy v1 one without guessing from the field names.
        "dimension_set": CURRENT_DIMENSION_SET,
        "mapping": mapping,
        "left": _variant_snapshot(left_variant, side="A"),
        "right": _variant_snapshot(right_variant, side="B"),
        "input_digest": offline.source_input_digest,
        "target_duration_sec": offline_variant.target_duration_sec,
        "offline_fingerprint": _fingerprint(offline),
        "model_fingerprint": _fingerprint(model),
        "model_id": model.request_summary["receipt"].get("model_id", ""),
        "input_version": model.request_summary.get("input_snapshot", {}).get("version"),
        "prompt_version": model.request_summary.get("prompt_version"),
        "experiment": _experiment_metadata(model),
    }

    row = EvaluationSession(
        id=_uid(), project_id=project_id, kind="ab", status="IN_PROGRESS",
        sample_seed="", sampling_rule_version=AB_SCHEMA_VERSION,
        reviewer=reviewer, context_json=payload,
    )
    session.add(row)
    session.flush()
    return AbPair(session=row, left=payload["left"], right=payload["right"],
                  mapping=mapping)


def _uid() -> str:
    import uuid

    return str(uuid.uuid4())


def rating_dimensions(pair_row: EvaluationSession) -> dict[str, Any]:
    """The dimensions this session must be scored on, for the client to render.

    TSB-372-R2-GATE-02-C: the browser used to hard-code the four v1 dimensions,
    which would make every new (v2) session unsubmittable -- the client would
    send ``coherence`` and the server would refuse it. The set is therefore served
    from the same source that validates the submission, so the two cannot drift.
    """
    data = pair_row.context_json or {}
    version = str(data.get("dimension_set") or "1.0")
    if version not in DIMENSION_SETS:
        version = "1.0"  # unknown on read: fall back, never invent a scale
    weights = dimension_weights(version)
    return {
        "dimension_set": version,
        "dimensions": [
            {
                "dimension": dim,
                "label": DIMENSION_LABELS[version][dim],
                "weight": weights.get(dim),
                # 0-weight dimensions are still required; say so explicitly so a
                # client cannot render them as optional.
                "required": (dim not in weights) or weights.get(dim, 0) > 0
                or dim in REQUIRED_UNWEIGHTED_DIMENSIONS,
            }
            for dim in DIMENSION_SETS[version]
        ],
        "scale": "0..4",
    }


def blind_view(pair_row: EvaluationSession) -> dict[str, Any]:
    """What the browser may see *before* submitting: no provenance anywhere."""
    data = pair_row.context_json or {}
    return {
        "session_id": pair_row.id,
        "project_id": pair_row.project_id,
        "status": pair_row.status,
        "schema": data.get("schema", AB_SCHEMA_VERSION),
        "A": _neutral_variant(data.get("left") or {}, side="A"),
        "B": _neutral_variant(data.get("right") or {}, side="B"),
        "target_duration_sec": data.get("target_duration_sec"),
        # The dimensions to score on -- not the plan provenance, which would
        # break the blind.
        "rating": rating_dimensions(pair_row),
        # Deliberately absent: mapping, model_id, planning modes.
        "revealed": False,
    }


def current_view(pair_row: EvaluationSession, *, wants_reveal: bool = False) -> dict[str, Any]:
    """What the caller may see, decided by the stored state.

    TSB-371's ``blind_view`` always said ``revealed: False``, so a refresh after
    submitting dropped the reviewer back into the blind — the mapping was still in
    the database, they simply could not see the answer they had earned.

    ``wants_reveal`` is recorded but never overrides the truth in either direction:
    a client cannot reveal early, and cannot hide a result it has already seen.
    """
    data = pair_row.context_json or {}
    submitted = bool(data.get("submission"))
    if submitted:
        return revealed_view(pair_row)
    return blind_view(pair_row)


def _authoritative_context(pair_row: EvaluationSession) -> dict[str, Any]:
    """The stored ``context_json``, refreshing a stale attached row if possible.

    A row loaded before another transaction committed keeps its old value in the
    identity map, so ``row.context_json`` can be stale even though the database
    has moved on. ``expire`` makes the next attribute read come from the store;
    inside the caller's ``BEGIN IMMEDIATE`` transaction that read sees the value
    the winning writer committed, which is what the immutability guard needs.

    Detached rows (unit tests, request handlers that already closed the session)
    cannot be refreshed; their value is used as-is, which preserves the previous
    single-writer behaviour.
    """
    try:
        state = pair_row.__dict__.get("_sa_instance_state")
        if state is not None and state.session is not None:
            state.session.expire(pair_row, ["context_json"])
    except Exception:  # noqa: BLE001, S110 - refresh failure keeps the in-memory copy
        # The object may be detached or mid-flush; the in-memory copy is then
        # the best available view, which is exactly the pre-REVIEW-01 behaviour.
        pass
    return dict(pair_row.context_json or {})


def _row_is_currently_unsubmitted(pair_row: EvaluationSession) -> bool:
    """True when the stored row has no submission.

    Kept separate from :func:`_authoritative_context` so the intent is explicit
    at the guard: "is the *database* still unsubmitted?", not "did the object I
    was handed look unsubmitted?".
    """
    try:
        state = pair_row.__dict__.get("_sa_instance_state")
        if state is not None and state.session is not None:
            state.session.expire(pair_row, ["context_json"])
            stored = pair_row.context_json or {}
            return not bool(stored.get("submission"))
    except Exception:  # noqa: BLE001, S110 - unreadable session keeps the in-memory copy
        # Same rationale as above: an unreadable session must not turn a first
        # submit into a spurious conflict.
        pass
    return not bool((pair_row.context_json or {}).get("submission"))


def submit_preference(pair_row: EvaluationSession, payload: dict) -> dict[str, Any]:
    """Record the blind judgement, then reveal the mapping.

    TSB-372-R2-GATE-02-C: scores are validated against **this session's**
    dimension set, and the set is written into the submission so a later reader
    never has to infer which scale a number came from.

    REVIEW-01: immutability is checked against the *authoritative* stored state,
    not the caller's copy. Two overlapping requests -- a double click, a retry on
    a slow network, two reviewers sharing a session -- each hold a row loaded
    before either wrote. Reading the caller's copy let the second write succeed
    and silently discard the first reviewer's judgement. When the row is attached
    to a live session the stored value is re-read inside the caller's
    ``BEGIN IMMEDIATE`` transaction, so only one submit can win.
    """
    preference = payload.get("preference")
    if preference not in VALID_PREFERENCE:
        raise AbError("AB_PREFERENCE_INVALID",
                      f"preference must be one of {VALID_PREFERENCE}", 422)

    data = dict(_authoritative_context(pair_row))
    # Immutability first: a rejected re-submit must not even reach validation,
    # so no path can half-write over a historical record.
    if data.get("submission"):
        raise AbError("AB_ALREADY_SUBMITTED",
                      "this session was already submitted; blind results are immutable", 409)

    if not _row_is_currently_unsubmitted(pair_row):
        # The stored row already carries a submission even though the in-memory
        # copy did not: another request committed first.
        raise AbError("AB_ALREADY_SUBMITTED",
                      "this session was already submitted; blind results are immutable", 409)

    set_version = str(data.get("dimension_set") or "1.0")
    if set_version not in DIMENSION_SETS:
        raise AbError("AB_DIMENSION_SET_UNKNOWN",
                      f"unknown dimension set {set_version!r}", 422)

    scores = {
        side: validate_scores(payload, set_version=set_version, side=side, data=data)
        for side in ("A", "B")
    }

    choices = payload.get("dimension_preferences", {})
    if (not isinstance(choices, dict)
            or any(dim not in DIMENSION_SETS[set_version]
                   or choice not in VALID_PREFERENCE
                   for dim, choice in choices.items())):
        raise AbError("AB_PREFERENCE_INVALID", "invalid dimension preference", 422)
    data["submission"] = {
        "preference": preference,
        "scores": scores,
        # Which scale this record is on. Written at submit time so the answer
        # survives even if the session's own field were ever lost.
        "dimension_set": set_version,
        "shot_selection": payload.get("shot_selection"),
        "note": str(payload.get("note") or "")[:500],
        "dimension_preferences": choices,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    pair_row.context_json = data
    pair_row.status = "SUBMITTED"
    return data


def revealed_view(pair_row: EvaluationSession) -> dict[str, Any]:
    """After submission the provenance is shown, together with the blind result."""
    data = pair_row.context_json or {}
    if not data.get("submission"):
        raise AbError("AB_NOT_SUBMITTED", "reveal is only available after submission", 409)

    mapping = data.get("mapping", {})
    submission = data["submission"]
    preference = submission["preference"]

    # A single reviewer can only ever express *their own* preference.
    winner = None
    if preference in ("A", "B"):
        winner = mapping.get(preference)

    return {
        "session_id": pair_row.id,
        "project_id": pair_row.project_id,
        "status": pair_row.status,
        "revealed": True,
        "mapping": mapping,
        "submission": submission,
        "rating": rating_dimensions(pair_row),
        "winner_mode": winner,
        "reviewers": 1,
        "interpretation": (
            "仅有 1 位评价者：以下只代表该评价者的偏好，不是人群胜率。"
        ),
        "A": data.get("left"),
        "B": data.get("right"),
        "target_duration_sec": data.get("target_duration_sec"),
        "input_digest": data.get("input_digest"),
        "input_version": data.get("input_version"),
        "prompt_version": data.get("prompt_version"),
        "model_id": data.get("model_id"),
    }


def experiment_results(session: Session, project_id: str) -> dict:
    """Summarize submitted rounds only, by input and model version."""
    rows = session.scalars(select(EvaluationSession).where(
        EvaluationSession.project_id == project_id,
        EvaluationSession.kind == "ab", EvaluationSession.status == "SUBMITTED",
    ).order_by(EvaluationSession.created_at, EvaluationSession.id)).all()
    dimensions = ("input_digest", "input_version", "prompt_version", "model_id",
                  "brief_digest", "theme_digest", "target_duration_sec", "candidate_limit")
    cohorts: dict[tuple, list[dict]] = {}
    for row in rows:
        data = row.context_json or {}
        if not data.get("submission"):
            continue
        result = revealed_view(row)
        metadata = data.get("experiment") or {}
        strict = all(metadata.get(name) is not None for name in dimensions)
        # Missing historical dimensions preclude comparison, even across old rounds.
        key = ((None if strict else row.id),
               *(metadata.get(name) if strict else result.get(name) for name in dimensions))
        cohorts.setdefault(key, []).append({
            "session_id": row.id,
            "reviewer": row.reviewer.strip() or None,
            "mapping": result["mapping"], **result["submission"],
        })
    groups = []
    for key, rounds in cohorts.items():
        reviewers = {r["reviewer"] for r in rounds if r["reviewer"]}
        distribution: dict[str, int] = {}
        # REVIEW-02: aggregate over the dimension sets actually used instead of a
        # fixed v1 list. Keying by set keeps v1 and v2 scores apart -- averaging
        # them into one mean would blend two different scales.
        scores: dict[str, dict[str, list[int]]] = {"model": {}, "offline_rules": {}}
        sets_seen: set[str] = set()
        for r in rounds:
            preference = r["mapping"].get(r["preference"], r["preference"])
            distribution[preference] = distribution.get(preference, 0) + 1
            round_set = str(r.get("dimension_set") or "1.0")
            sets_seen.add(round_set)
            for side, mode in r["mapping"].items():
                for dim, value in (r["scores"].get(side) or {}).items():
                    scores[mode].setdefault(round_set, {}).setdefault(dim, []).append(value)
        groups.append({
            "experiment_status": "strict" if key[0] is None else "legacy_unknown",
            **dict(zip(dimensions, key[1:])),
            "rounds": rounds, "round_count": len(rounds),
            "dimension_sets": sorted(sets_seen),
            "identified_reviewers": len(reviewers),
            "anonymous_rounds": sum(not r["reviewer"] for r in rounds),
            "repeat_identified_rounds": sum(bool(r["reviewer"]) for r in rounds) - len(reviewers),
            "preference_distribution": distribution,
            "tie_ratio": distribution.get("TIE", 0) / len(rounds),
            # Same shape as before, keyed by dimension only, but computed per
            # set and merged only when a single set is present. When two sets
            # coexist the merged view is withheld rather than mixed.
            "dimension_scores": (
                {
                    mode: {
                        dim: {
                            "count": len(values),
                            "mean": sum(values) / len(values) if values else None,
                        }
                        for dim, values in next(iter(scores[mode].values()), {}).items()
                    }
                    for mode in scores
                }
                if len(sets_seen) <= 1 else {}
            ),
            "dimension_scores_by_set": {
                mode: {
                    set_version: {
                        dim: {
                            "count": len(values),
                            "mean": sum(values) / len(values) if values else None,
                        }
                        for dim, values in by_set.items()
                    }
                    for set_version, by_set in scores[mode].items()
                }
                for mode in scores
            },
        })
    return {"round_count": sum(group["round_count"] for group in groups), "groups": groups,
            "interpretation": "评价者为自报标识。匿名与重复轮次不能作为独立用户样本。"}


def find_ab_session(session: Session, project_id: str,
                    session_id: str) -> EvaluationSession | None:
    row = session.get(EvaluationSession, session_id)
    if row is None or row.project_id != project_id or row.kind != "ab":
        return None
    return row
