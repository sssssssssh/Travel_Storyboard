"""TSB-371-D — the report the user actually reads.

The report is where honesty is easiest to lose, so the rules are structural:

* metrics come from the same computation as the API — the report does not
  recompute them, so it cannot drift;
* ``None`` is rendered as ``N/A`` everywhere, never as ``0%`` or ``100%``;
* the limitations block is always present, even when everything passed;
* gate statuses are read live, not copied from a document;
* no path, token, payload or personal note appears in any format.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from sqlalchemy import select

from ..config import get_settings
from . import evaluation_ratings as ratings

REPORT_SCHEMA_VERSION = "1.0"

#: Default project scope for gate evaluation. Tests override it to keep
#: records from leaking between cases; production always passes one explicitly.
_CURRENT_PROJECT = ""


def _fmt_rate(value: float | None) -> str:
    """A rate with no denominator prints as N/A — never as 0% or 100%."""
    if value is None:
        return "N/A"
    return f"{value * 100:.1f}%"


def _num(value: Any) -> str:
    return "N/A" if value is None else str(value)


#: What each gate needs in order to be considered exercised.
GATE_PURPOSES = {
    "G4_MODEL_PLAN": ("director_plan", "plan_text"),
    "G3_NATIVE_REAL": ("video_probe", "native_video"),
}


def _gate_from_records(session, project_id: str, purposes: tuple[str, str]
                       ) -> dict[str, Any]:
    """Decide one gate from recorded calls, never from a literal.

    TSB-371 hard-coded ``BLOCKED`` with a sentence about "this round's budget".
    True when written, and unchangeable afterwards — a report that cannot change
    its mind is a decoration. Three outcomes, in order:

    * ``PASS``    — a successful call of the gate's purpose for this project;
    * ``BLOCKED`` — an attempt was made and failed; the reason is the error code;
    * ``NOT_RUN`` — nothing was attempted. Never ``PASS``.
    """
    from ..models import ModelCallRecord

    purpose, channel = purposes
    rows = session.scalars(
        select(ModelCallRecord).where(
            ModelCallRecord.project_id == project_id,
            ModelCallRecord.purpose == purpose,
            ModelCallRecord.channel == channel,
        ).order_by(ModelCallRecord.created_at.desc())
    ).all()

    if not rows:
        return {
            "status": "NOT_RUN",
            "reason": "本轮未发起该类真实模型调用，无证据可判定",
            "evidence": [],
        }

    succeeded = [r for r in rows if r.succeeded and not r.error_code
                 and (purpose != "director_plan" or len(r.result_digest or "") == 64)]
    if succeeded:
        first = succeeded[0]
        return {
            "status": "PASS",
            "reason": "存在成功记录的真实模型调用",
            "evidence": [r.id for r in succeeded[:3]],
            "at": first.created_at.isoformat() if first.created_at else None,
        }

    latest = rows[0]
    return {
        "status": "BLOCKED",
        "reason": f"调用尝试失败：{latest.error_code or 'UNKNOWN'}",
        "evidence": [latest.id],
        "at": latest.created_at.isoformat() if latest.created_at else None,
    }


def gate_status(session=None, project_id: str = "") -> dict[str, Any]:
    """The real current status of the model-related gates, from evidence.

    Without a session or project there is nothing to read, so every gate reports
    ``NOT_RUN`` — the safe answer. It is never ``PASS`` by default.
    """
    settings = get_settings()
    out: dict[str, Any] = {}
    for gate, purposes in GATE_PURPOSES.items():
        if session is None or not project_id:
            out[gate] = {
                "status": "NOT_RUN",
                "reason": "无可用证据（未提供会话或项目）",
                "evidence": [],
            }
        else:
            out[gate] = _gate_from_records(session, project_id, purposes)
    out["model_mode"] = settings.model_mode
    return out


def _claims_table(session, project_id: str, session_id: str) -> list[dict[str, Any]]:
    """One row per claim the reviewer was shown, judged or not.

    A total accuracy is not actionable; the sentence is. This is what lets a
    reader quote the model's exact words and see how a human judged them.
    """
    from ..models import EvaluationItem, EvaluationRating
    from ..services.evaluation_feedback import claim_catalogue

    rows: list[dict[str, Any]] = []
    items = session.scalars(
        select(EvaluationItem)
        .where(EvaluationItem.session_id == session_id)
        .order_by(EvaluationItem.position)
    ).all()
    ratings_by_item = {
        r.item_id: r for r in session.scalars(
            select(EvaluationRating).where(EvaluationRating.session_id == session_id)
        ).all()
    }
    for item in items:
        catalogue = claim_catalogue(item.readings_json or {})
        rating = ratings_by_item.get(item.id)
        verdicts = {}
        if rating is not None:
            for entry in (rating.claim_verdicts or []):
                if isinstance(entry, dict) and entry.get("key"):
                    verdicts[entry["key"]] = entry.get("verdict")
        for key, text in catalogue.items():
            verdict = verdicts.get(key)
            # "not sure" is a statement about the reviewer's confidence, not the
            # model being wrong, so it never enters the error rate.
            counted = verdict in ("right", "wrong")
            rows.append({
                "item_id": item.id[:8],
                "segment_id": item.segment_id[:8],
                "channel": item.channel,
                "result_id": (item.result_id or "")[:8],
                "claim_key": key,
                "text": text,
                "verdict": verdict,
                "counted": counted,
            })
    return rows


def _ab_block(session, project_id: str) -> dict[str, Any]:
    """Summarise the project's *submitted* blind A/B rounds.

    REVIEW-01: this used to query the rows and use them only to choose a status
    string, so a completed blind review produced a report that contained no
    score, no scale and no provenance. Two things follow from the fix:

    * every round carries the **dimension set it was scored on**, so a nine-
      dimension result can never be read as a four-dimension one;
    * rounds scored on different sets are listed side by side and explicitly
      marked as not comparable, rather than being averaged into one number.

    Only ``SUBMITTED`` rounds are listed: an in-progress session has no
    judgement yet, and revealing one would break the blind.
    """
    from ..models import EvaluationSession
    from . import evaluation_ab as ab

    ab_rows = session.query(EvaluationSession).filter(
        EvaluationSession.project_id == project_id,
        EvaluationSession.kind == "ab",
        EvaluationSession.status == "SUBMITTED",
    ).order_by(EvaluationSession.created_at, EvaluationSession.id).all()

    if not ab_rows:
        return {
            "status": "AB_BLOCKED_NO_REAL_MODEL_PLAN",
            "reason": "没有可配对的真实模型方案或尚无已提交的盲评；A/B 未开展。",
            "rounds": [],
        }

    rounds: list[dict[str, Any]] = []
    for row in ab_rows:
        data = dict(row.context_json or {})
        submission = data.get("submission") or {}
        if not submission:
            continue
        try:
            dimensions = list(ab.dimensions_for(data))
            set_version = str(data.get("dimension_set") or "1.0")
        except ab.AbError:
            # An unrecognised scale must not be guessed at; report it as unknown
            # so the reader knows the record cannot be interpreted.
            dimensions, set_version = [], "unknown"

        round_scores = submission.get("scores") or {}
        weights = ab.dimension_weights(set_version) if set_version in ab.DIMENSION_SETS else {}

        # REVIEW-02: a weighted score is produced only when the round really
        # carries every required dimension. Filling a gap with 0 would invent a
        # number the reviewer never gave, so the field is simply absent.
        totals: dict[str, dict[str, Any]] = {}
        for side in ("A", "B"):
            side_scores = round_scores.get(side) or {}
            try:
                totals[side] = ab.weighted_total(side_scores, set_version=set_version)
            except ab.AbError:
                totals[side] = None

        rounds.append({
            "session_id": row.id,
            "dimension_set": set_version,
            "dimensions": dimensions,
            "weights": {dim: weights.get(dim) for dim in dimensions},
            "preference": submission.get("preference"),
            "scores": round_scores,
            # None when the round cannot produce a valid total (no scores, or an
            # incomplete legacy record).
            "weighted": totals,
            "note": submission.get("note", ""),
            "at": submission.get("at"),
            "reviewer": row.reviewer or "",
            # Provenance: which model, which prompt, which planning input.
            "model_id": data.get("model_id"),
            "prompt_version": data.get("prompt_version"),
            "input_digest": data.get("input_digest"),
            "mapping": data.get("mapping"),
        })

    notes: list[str] = []
    sets = {r["dimension_set"] for r in rounds}
    if len(sets) > 1:
        notes.append(
            "本轮存在多个评分维度集（" + "、".join(sorted(sets)) + "）："
            "不同刻度的分数不可直接比较，也不得合并为一个数字。"
        )
    if any(r["dimension_set"] == "unknown" for r in rounds):
        notes.append("存在无法识别的评分维度集，相关记录不可解释。")
    notes.append("评审者标识为自报；单轮不代表人群胜率。")

    return {
        "status": "AB_ROUNDS_PRESENT",
        "round_count": len(rounds),
        "dimension_sets": sorted(sets),
        "rounds": rounds,
        "notes": notes,
    }


def build_report(session, project_id: str, session_id: str,
                 evaluation_session) -> dict[str, Any]:
    """Assemble the machine-readable report."""
    summary = ratings.summarise(session, project_id, session_id)

    ab_block = _ab_block(session, project_id)

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "session_id": session_id,
        "project_code": project_id[:8],
        "generated_from": {
            "sampling_rule_version": summary["sampling_rule_version"],
            "sample_seed": summary["sample_seed"],
            "sample_count": summary["sample_count"],
        },
        "metric_basis": summary["metric_basis"],
        "scope": {
            "n": summary["evaluated_claims"],
            "unit": ("句" if summary["metric_basis"] == "sentences" else "条目"),
            "note": "小样本；不能代表全库准确率。",
        },
        "sentences": summary["sentences"],
        "human_metrics": {
            "evaluated_claims": summary["evaluated_claims"],
            "strict_accuracy": summary["strict_accuracy"],
            "partial_or_better_rate": summary["partial_or_better_rate"],
            "by_dimension": summary["by_dimension"],
            "hallucination": summary["hallucination"],
            "usability": summary["usability"],
            "timing": summary["timing"],
            "counts": summary["counts"],
        },
        "items": summary["items"],
        # Which sentence was wrong, in the model's own words.
        "claims": _claims_table(session, project_id, session_id),
        "ab": ab_block,
        "gates": gate_status(session=session, project_id=project_id),
        "status": summary["status"],
        "limitations": list(summary["limitations"]) + [
            "这不是成片质量评价",
            "未进行真人观看的部分不宣称画面匹配结论",
            "小样本不代表全库",
        ],
        "disclaimer": (
            "本报告中的准确率仅在有人类评分时才有值；N/A 表示尚无有效人工判断。"
            "模型自报置信度不作为准确率。"
        ),
    }


def to_markdown(report: dict[str, Any]) -> str:
    m = report["human_metrics"]
    lines: list[str] = []
    lines.append("# TSB-371 真实效果评价报告")
    lines.append("")
    lines.append(f"- 项目代号：`{report['project_code']}`")
    lines.append(f"- 会话：`{report['session_id']}`")
    lines.append(f"- 抽样规则：{report['generated_from']['sampling_rule_version']} · "
                 f"seed `{report['generated_from']['sample_seed']}`")
    lines.append(f"- 样本数：{report['generated_from']['sample_count']}")
    lines.append(f"- **状态：{report['status']}**")
    lines.append("")
    lines.append("## 评价范围与限制")
    lines.append("")
    unit = report["scope"].get("unit", "条目")
    lines.append(f"有效人工判断 n = **{report['scope']['n']}** {unit}。{report['scope']['note']}")
    sent = report.get("sentences") or {}
    if sent.get("judged"):
        lines.append("")
        lines.append(f"逐句判断：判对 {sent['right']} · 判错 {sent['wrong']} · "
                     f"不确定 {sent['unsure']}（不确定不计入分母）")
    for lim in report["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    lines.append("## 人工已核实结果")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("|---|---|")
    lines.append(f"| 有效判断数 | {m['evaluated_claims']} {unit} |")
    lines.append(f"| 严格准确率 | {_fmt_rate(m['strict_accuracy'])} |")
    lines.append(f"| 部分及以上 | {_fmt_rate(m['partial_or_better_rate'])} |")
    lines.append(f"| 幻觉（严重） | {m['hallucination']['severe']} |")
    lines.append(f"| 幻觉（轻微） | {m['hallucination']['mild']} |")
    lines.append(f"| 幻觉率 | {_fmt_rate(m['hallucination']['rate'])} |")
    lines.append(f"| 时序误差中位数 | {_num(m['timing']['median_sec'])} s |")
    lines.append("")
    lines.append("### 分维度")
    lines.append("")
    lines.append("| 维度 | 已评 | 严格准确率 | 部分及以上 |")
    lines.append("|---|---|---|---|")
    for dim, block in m["by_dimension"].items():
        lines.append(f"| {dim} | {block['evaluated']} | "
                     f"{_fmt_rate(block['strict_accuracy'])} | "
                     f"{_fmt_rate(block['partial_or_better_rate'])} |")
    lines.append("")
    claims = report.get("claims") or []
    wrong = [c for c in claims if c["verdict"] == "wrong"]
    if wrong:
        lines.append("### 判错的句子")
        lines.append("")
        lines.append("| 渠道 | 断言 | 模型原话 |")
        lines.append("|---|---|---|")
        for c in wrong[:40]:
            text = str(c["text"]).replace("|", "\\|")[:120]
            lines.append(f"| {c['channel']} | `{c['claim_key']}` | {text} |")
        lines.append("")

    lines.extend(_ab_markdown(report.get("ab") or {}))
    lines.append("## 未完成门禁")
    lines.append("")
    for gate, info in report["gates"].items():
        if isinstance(info, dict):
            lines.append(f"- `{gate}`: **{info.get('status')}** — {info.get('reason', '')}")
        else:
            lines.append(f"- `{gate}`: {info}")
    lines.append("")
    lines.append("## 声明")
    lines.append("")
    lines.append(report["disclaimer"])
    lines.append("")
    return "\n".join(lines)


def _fmt_weight(weight: Any) -> str:
    """Render a weight, or ``—`` when the set defines none (legacy v1)."""
    if weight is None:
        return "—"
    return f"{float(weight) * 100:g}%"


def _fmt_score(value: Any) -> str:
    """Render a score; a missing one is ``N/A``, never ``0``."""
    return "N/A" if value is None else str(value)


def _ab_markdown(block: dict[str, Any]) -> list[str]:
    """The dedicated A/B blind-review section (REVIEW-02, task book 4.2).

    Every number comes from the report's own ``ab`` block, which in turn reads
    the live dimension set, so this rendering cannot drift from what the server
    validated. Deliberate choices:

    * a round with no scores is printed with ``N/A`` and a note, never with 0;
    * each round states its dimension set, so a v1 and a v2 round are visibly
      different objects rather than two averages of the same thing;
    * the weighted score appears only when the round produced one.
    """
    lines: list[str] = ["## 故事线 A/B 盲评结果", ""]
    rounds = block.get("rounds") or []
    if not rounds:
        reason = block.get("reason") or "尚无已提交的盲评。"
        lines.append(f"**{block.get('status', 'AB_NO_ROUNDS')}** — {reason}")
        lines.append("")
        return lines

    sets = block.get("dimension_sets") or []
    if len(sets) > 1:
        lines.append(
            "> ⚠ 本轮存在多个评分维度集（" + "、".join(sets) + "）："
            "不同刻度的分数不可直接比较，本报告不合并为一个平均分。"
        )
        lines.append("")

    for index, round_ in enumerate(rounds, 1):
        set_version = round_.get("dimension_set", "unknown")
        dims = round_.get("dimensions") or []
        weights = round_.get("weights") or {}
        scores = round_.get("scores") or {}

        lines.append(f"### 第 {index} 轮评审")
        lines.append("")
        lines.append("**评审基本信息**")
        lines.append("")
        lines.append("| 项 | 值 |")
        lines.append("| --- | --- |")
        lines.append(f"| 评审轮次 | {index} |")
        lines.append(f"| 会话 | `{str(round_.get('session_id'))[:8]}` |")
        lines.append(f"| 评分维度版本 | `{set_version}` |")
        lines.append(f"| 模型版本 | `{round_.get('model_id') or 'N/A'}` |")
        lines.append(f"| Prompt 版本 | `{round_.get('prompt_version') or 'N/A'}` |")
        lines.append(f"| 输入指纹 | `{round_.get('input_digest') or 'N/A'}` |")
        lines.append(f"| 评审时间 | {round_.get('at') or 'N/A'} |")
        lines.append(f"| 评审者 | {round_.get('reviewer') or '未标识'} |")
        lines.append("")

        lines.append("**评分详情**")
        lines.append("")
        if not dims:
            lines.append("该记录的评分维度集无法识别，不能解释其分数。")
            lines.append("")
        elif not any(scores.get(side) for side in ("A", "B")):
            lines.append("该轮未记录任何维度评分（N/A），因此不产生综合评分。")
            lines.append("")
        else:
            lines.append("| 评分维度 | A 评分 | B 评分 | 权重 |")
            lines.append("| --- | ---: | ---: | ---: |")
            for dim in dims:
                a = _fmt_score((scores.get("A") or {}).get(dim))
                b = _fmt_score((scores.get("B") or {}).get(dim))
                lines.append(f"| `{dim}` | {a} | {b} | {_fmt_weight(weights.get(dim))} |")
            lines.append("")

        lines.append("**评审结论**")
        lines.append("")
        lines.append(f"- 偏好：**{round_.get('preference') or 'N/A'}**")
        weighted = round_.get("weighted") or {}
        for side in ("A", "B"):
            total = weighted.get(side)
            if total:
                lines.append(
                    f"- 综合评分（{side} 侧）：**{total['weighted_score']}** / 4.00"
                    f"（加权维度 {len(total['contributing_dimensions'])} 项）"
                )
            else:
                lines.append(f"- 综合评分（{side} 侧）：N/A（必评维度不完整）")
        unweighted = (weighted.get("A") or {}).get("unweighted_scores") or {}
        if unweighted:
            detail = "、".join(f"{k}={v}" for k, v in sorted(unweighted.items()))
            lines.append(f"- 单独报告（0 权重，不计入综合评分）：{detail}")
        lines.append(f"- 评分维度版本说明：本次按 `{set_version}` 维度集评分"
                     f"（{len(dims)} 项）")
        if round_.get("note"):
            note = str(round_["note"]).replace("\n", " ")
            lines.append(f"- 评审备注：{note}")
        lines.append("")

    lines.append(
        "> 仅有 1 位评价者时，以上只代表该评价者的偏好，不是人群胜率。"
    )
    lines.append("")
    return lines


def _ab_csv_rows(block: dict[str, Any]) -> list[list[Any]]:
    """One full-width row per round per dimension (REVIEW-02, task book 4.3).

    ``record_type`` separates these from the claim rows that share the file, so
    a machine consumer can filter without parsing the other type. A missing
    score is written as an empty cell: ``0`` would be a fabricated rating.

    The row is laid out to the header exactly: ``session_id`` in column 1 (shared
    with claim rows), the claim-only columns blank, then the A/B columns.
    """
    rows: list[list[Any]] = []
    for round_ in block.get("rounds") or []:
        dims = round_.get("dimensions") or []
        weights = round_.get("weights") or {}
        scores = round_.get("scores") or {}
        for dim in dims:
            rows.append([
                # 1: session_id (shared with claim rows)
                str(round_.get("session_id"))[:8],
                # 2..9: claim-only columns
                "", "", "", "", "", "", "", "",
                # 10..22: A/B columns
                "ab_score",
                round_.get("dimension_set"),
                dim,
                _num((scores.get("A") or {}).get(dim)),
                _num((scores.get("B") or {}).get(dim)),
                _num(weights.get(dim)),
                round_.get("preference"),
                round_.get("model_id"),
                round_.get("prompt_version"),
                round_.get("input_digest"),
                round_.get("reviewer"),
                round_.get("at"),
                round_.get("note"),
            ])
    return rows


def to_csv(report: dict[str, Any]) -> str:
    """One row per claim plus one row per A/B dimension.

    The claim columns come first, in their original order, so an existing
    consumer reading by name is unaffected. A/B rows leave them blank and fill
    the trailing columns, tagged ``record_type=ab_score``.
    """
    buffer = io.StringIO()
    # Excel needs a newline="" writer and CRLF to render embedded newlines;
    # csv.writer handles quoting once the dialect is right.
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([
        # --- original claim columns: order and names unchanged ---
        "session_id", "item_id", "segment_id", "channel", "result_id",
        "claim_key", "text", "verdict", "counted",
        # --- REVIEW-02 additions ---
        "record_type", "dimension_set", "dimension", "A_score", "B_score",
        "weight", "preference", "model_id", "prompt_version", "input_digest",
        "reviewer", "reviewed_at", "note",
    ])
    for claim in report.get("claims") or []:
        writer.writerow([
            report["session_id"][:8], claim["item_id"], claim["segment_id"],
            claim["channel"], claim["result_id"], claim["claim_key"],
            claim["text"], _num(claim["verdict"]),
            "yes" if claim["counted"] else "no",
            "claim", "", "", "", "", "", "", "", "", "", "", "", "",
        ])
    for row in _ab_csv_rows(report.get("ab") or {}):
        # ``row`` is already laid out to the full header width.
        writer.writerow(row)
    return buffer.getvalue()


def to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False)
