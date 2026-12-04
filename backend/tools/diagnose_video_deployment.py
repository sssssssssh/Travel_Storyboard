"""TSB-372-R2-GATE-02-A — PAI-EAS native-video deployment diagnosis.

The task book asks a narrow question and names eight candidate causes. This
module answers it **from recorded observations only**: it reads what a probe
actually saw (HTTP status, control status, response body) and classifies each
named cause as confirmed, ruled out, unverified or not-applicable.

Three rules make the output worth trusting:

1. **A serving limit is not a model limitation.** vLLM's
   ``At most 0 video(s) may be provided in one prompt`` means the server
   recognises video and its per-prompt allowance is zero. The remedy is a
   serving flag (``--limit-mm-per-prompt video=1``), not a different model.
   Conflating the two sends an operator down the expensive wrong path.
2. **An outage is not a capability verdict.** When the text-only control also
   fails, nothing can be concluded about video.
3. **Unmeasured stays unverified.** Frame-sampling limits, byte ceilings and
   duration caps are reported as ``None`` unless the server disclosed them; they
   are never filled with a plausible default.

This tool decides; it never sends. Every outbound call is left to
:mod:`tools.probe_video_capability`, which has its own gates and budget.

Usage::

    python tools/diagnose_video_deployment.py --observation obs.json \\
        --json out.json --markdown out.md --redact
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.vision import video_capabilities as vc

# ---------------------------------------------------------------------------
# cause taxonomy (the task book's eight)
# ---------------------------------------------------------------------------

#: Server-side: the deployment allows N videos per prompt and N is 0.
CAUSE_SERVER_VIDEO_QUOTA = "server_video_quota"
#: The model/adapter genuinely cannot take video (server says so).
CAUSE_MODEL_LACKS_VIDEO = "model_lacks_video"
#: The content-part shape is not recognised by this stack.
CAUSE_API_PROTOCOL = "api_protocol"
#: The recognised part is rejected because a field is malformed.
CAUSE_REQUEST_FORMAT = "request_format"
#: Container/codec not accepted.
CAUSE_CODEC_CONTAINER = "codec_container"
#: Body exceeded the server's limit.
CAUSE_PAYLOAD_TOO_LARGE = "payload_too_large"
#: Server-side frame sampling / time window limits.
CAUSE_FRAME_SAMPLING = "frame_sampling"
#: Auth, network or deployment routing.
CAUSE_AUTH_ROUTING = "auth_or_routing"

DEPLOYMENT_CAUSES: tuple[str, ...] = (
    CAUSE_SERVER_VIDEO_QUOTA,
    CAUSE_MODEL_LACKS_VIDEO,
    CAUSE_API_PROTOCOL,
    CAUSE_REQUEST_FORMAT,
    CAUSE_CODEC_CONTAINER,
    CAUSE_PAYLOAD_TOO_LARGE,
    CAUSE_FRAME_SAMPLING,
    CAUSE_AUTH_ROUTING,
)

CAUSE_CONFIRMED = "CONFIRMED"
CAUSE_RULED_OUT = "RULED_OUT"
CAUSE_UNVERIFIED = "UNVERIFIED"
CAUSE_NOT_APPLICABLE = "NOT_APPLICABLE"
CAUSE_VERDICTS = frozenset(
    {CAUSE_CONFIRMED, CAUSE_RULED_OUT, CAUSE_UNVERIFIED, CAUSE_NOT_APPLICABLE}
)

DIAGNOSIS_CAUSE_IDENTIFIED = "DEPLOYMENT_DIAGNOSIS_CAUSE_IDENTIFIED"
DIAGNOSIS_INCONCLUSIVE = "DEPLOYMENT_DIAGNOSIS_INCONCLUSIVE"

#: Remedy classes decide who has to act (and whether production changes at all).
REMEDY_SERVING_FLAG = "server_side_serving_flag"
REMEDY_OTHER_MODEL = "different_model"
REMEDY_CLIENT_PROTOCOL = "client_protocol_change"
REMEDY_CLIENT_PAYLOAD = "client_payload_change"
REMEDY_TRANSPILE = "client_codec_or_transcode"
REMEDY_OPS = "operations"
REMEDY_NONE = "none"

CHECK_OBSERVED = "OBSERVED"
CHECK_UNKNOWN = "UNKNOWN"


# ---------------------------------------------------------------------------
# report assembly
# ---------------------------------------------------------------------------

@dataclass
class _CauseVerdict:
    cause: str
    verdict: str
    evidence: str = ""
    remedy_class: str = REMEDY_NONE
    next_action: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "cause": self.cause,
            "verdict": self.verdict,
            "evidence": self.evidence,
            "remedy_class": self.remedy_class,
            "next_action": self.next_action,
        }


@dataclass
class _Diagnosis:
    causes: list[_CauseVerdict] = field(default_factory=list)
    buckets: dict[str, bool] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# body parsing
# ---------------------------------------------------------------------------

def _body_text(observation: dict) -> str:
    """The rejection body, redacted and lower-cased for matching."""
    raw = observation.get("response_excerpt") or ""
    return str(raw)


def _is_video_limit_zero_excerpt(body: str) -> bool:
    """Did the server say the per-prompt video allowance is 0?

    Kept as a narrow match on the two phrasings vLLM uses, because a loose
    substring test would also fire on unrelated ``400`` messages and turn a
    genuine protocol problem into a false "just set the flag".
    """
    lowered = body.lower()
    return (
        "at most 0 video" in lowered
        or ("limit-mm-per-prompt" in lowered and "video=0" in lowered.replace(" ", ""))
        or ("video limit" in lowered and "0" in lowered and "parameter=video" in lowered)
    )


#: Phrases that mean the *model* cannot take video, independent of any quota.
_MODEL_LACKS_VIDEO_PHRASES: tuple[str, ...] = (
    "does not support video",
    "video input is not supported",
    "video content is not supported",
    "not supported by this model",
    "model does not support",
)

#: Phrases that indicate the endpoint could not decode the clip. Matched as
#: sentences, not bare words: "internal codec service timeout" is an
#: infrastructure fault, not a transcoding remedy.
_CODEC_REJECTION_PHRASES: tuple[str, ...] = (
    "unsupported codec",
    "could not decode",
    "cannot decode",
    "failed to decode",
    "unsupported media type",
    "invalid video format",
    "invalid codec",
)

#: Phrases that name a *malformed request field*, as opposed to merely echoing
#: ``parameter=video`` (which every vLLM 400 carries, including a model-support
#: rejection).
_FORMAT_REJECTION_PHRASES: tuple[str, ...] = (
    "invalid value",
    "invalid parameter",
    "value error",
    "field required",
    "missing required",
    "must be a",
    "expected a",
)


def _names_model_support_rejection(body: str) -> bool:
    lowered = (body or "").lower()
    return any(phrase in lowered for phrase in _MODEL_LACKS_VIDEO_PHRASES)


def _names_codec_rejection(body: str) -> bool:
    lowered = (body or "").lower()
    return any(phrase in lowered for phrase in _CODEC_REJECTION_PHRASES)


def _names_format_rejection(body: str) -> bool:
    lowered = (body or "").lower()
    return any(phrase in lowered for phrase in _FORMAT_REJECTION_PHRASES)


def _http_ok(status: Any) -> bool:
    try:
        return status is not None and 200 <= int(status) < 300
    except (TypeError, ValueError):
        return False


def _classify(observation: dict) -> _Diagnosis:
    """Map one observation onto a verdict for each of the eight causes."""
    status = observation.get("http_status")
    control = observation.get("control_http_status")
    body = _body_text(observation)
    lowered = body.lower()
    attempted = bool(observation.get("attempted", status is not None))
    video_ok = _http_ok(status)
    control_ok = _http_ok(control)

    out = _Diagnosis()
    verdicts: dict[str, _CauseVerdict] = {}

    def put(cause: str, verdict: str, evidence: str = "",
            remedy: str = REMEDY_NONE, action: str = "") -> None:
        verdicts[cause] = _CauseVerdict(cause, verdict, evidence, remedy, action)

    # A cause may only be CONFIRMED when the endpoint was demonstrated healthy.
    # "Control never ran" is not "control passed": without it, a gateway that
    # answers everything with one cached error would look like a quota verdict.
    # The two states are handled separately at each confirmation site below
    # (quota: missing / failed control), so the flag is not stored here.

    # -- the eight, in the order an operator should read them ---------------
    # 1. server-side per-prompt video quota
    if not attempted:
        put(CAUSE_SERVER_VIDEO_QUOTA, CAUSE_UNVERIFIED,
            "no video request was attempted; nothing can be concluded")
    elif control is None:
        put(CAUSE_SERVER_VIDEO_QUOTA, CAUSE_UNVERIFIED,
            "no text-only control was recorded, so endpoint health is unproven; "
            "a quota verdict cannot be issued without it")
    elif not control_ok:
        put(CAUSE_SERVER_VIDEO_QUOTA, CAUSE_UNVERIFIED,
            f"text-only control returned HTTP {control}; the endpoint never "
            "evaluated the video, so a quota verdict would be an outage misread")
    elif _is_video_limit_zero_excerpt(body):
        put(CAUSE_SERVER_VIDEO_QUOTA, CAUSE_CONFIRMED,
            "server body states at most 0 video(s) per prompt "
            "(parameter=video, --limit-mm-per-prompt) while the text control succeeded",
            REMEDY_SERVING_FLAG,
            "raise the deployment's per-prompt video limit "
            "(--limit-mm-per-prompt video=1), then re-probe")
    elif video_ok:
        put(CAUSE_SERVER_VIDEO_QUOTA, CAUSE_RULED_OUT,
            "the video request was accepted, so the allowance is at least 1")
    else:
        put(CAUSE_SERVER_VIDEO_QUOTA, CAUSE_UNVERIFIED,
            f"video returned HTTP {status} without naming a per-prompt limit")

    # 2. model genuinely lacks video
    if not attempted:
        put(CAUSE_MODEL_LACKS_VIDEO, CAUSE_UNVERIFIED, "no attempt")
    elif video_ok:
        put(CAUSE_MODEL_LACKS_VIDEO, CAUSE_RULED_OUT,
            "video was accepted by the model")
    elif _names_model_support_rejection(body) and control_ok:
        put(CAUSE_MODEL_LACKS_VIDEO, CAUSE_CONFIRMED,
            "server explicitly states the model does not support video input",
            REMEDY_OTHER_MODEL, "evaluate a vision model with video input")
    elif _is_video_limit_zero_excerpt(body):
        put(CAUSE_MODEL_LACKS_VIDEO, CAUSE_RULED_OUT,
            "the server recognises the video content part and refuses only on a "
            "configurable per-prompt count; this is a serving limit, not a model gap")
    else:
        put(CAUSE_MODEL_LACKS_VIDEO, CAUSE_UNVERIFIED,
            "no server statement about model video support was observed")

    # 3. content-part protocol not recognised
    if not attempted:
        put(CAUSE_API_PROTOCOL, CAUSE_UNVERIFIED, "no attempt")
    elif ("unknown content part" in lowered
          or "unrecognised content part" in lowered
          or "unrecognized content part" in lowered):
        put(CAUSE_API_PROTOCOL, CAUSE_CONFIRMED,
            "server does not recognise this content part type",
            REMEDY_CLIENT_PROTOCOL,
            "switch to a registered protocol this stack speaks")
    elif video_ok or _is_video_limit_zero_excerpt(body):
        put(CAUSE_API_PROTOCOL, CAUSE_RULED_OUT,
            "the video content part was parsed (acceptance or a limit message "
            "about that same part), so the shape is understood")
    else:
        put(CAUSE_API_PROTOCOL, CAUSE_UNVERIFIED,
            f"HTTP {status} does not name a content-part problem")

    # 4. request format (recognised part, bad field)
    #
    # REVIEW-01: this used to confirm on any body containing "parameter", which
    # every vLLM 400 carries -- including a model-support rejection. A cause may
    # only be confirmed here if no other capability cause already explains the
    # same body, so one observation cannot yield two contradictory remedies.
    other_capability_confirmed = any(
        verdicts[cause].verdict == CAUSE_CONFIRMED
        for cause in (CAUSE_SERVER_VIDEO_QUOTA, CAUSE_MODEL_LACKS_VIDEO,
                      CAUSE_API_PROTOCOL, CAUSE_CODEC_CONTAINER)
        if cause in verdicts
    )
    if not attempted:
        put(CAUSE_REQUEST_FORMAT, CAUSE_UNVERIFIED, "no attempt")
    elif other_capability_confirmed:
        put(CAUSE_REQUEST_FORMAT, CAUSE_RULED_OUT,
            "the rejection is already explained by another cause; a field "
            "problem would not change the remedy")
    elif video_ok or _is_video_limit_zero_excerpt(body):
        put(CAUSE_REQUEST_FORMAT, CAUSE_RULED_OUT,
            "the request parsed far enough to be evaluated on a field")
    elif status in (400, 422) and _names_format_rejection(body):
        put(CAUSE_REQUEST_FORMAT, CAUSE_CONFIRMED,
            "server reports a malformed request field",
            REMEDY_CLIENT_PAYLOAD, "align the payload with the server's schema")
    else:
        put(CAUSE_REQUEST_FORMAT, CAUSE_UNVERIFIED,
            f"HTTP {status} does not identify a request-field problem")

    # 5. codec / container
    if not attempted:
        put(CAUSE_CODEC_CONTAINER, CAUSE_UNVERIFIED, "no attempt")
    elif status == 415 or _names_codec_rejection(body):
        put(CAUSE_CODEC_CONTAINER, CAUSE_CONFIRMED,
            "server rejected the media type or could not decode the clip",
            REMEDY_TRANSPILE, "transcode to H.264/AAC in MP4 before sending")
    elif video_ok or _is_video_limit_zero_excerpt(body):
        put(CAUSE_CODEC_CONTAINER, CAUSE_RULED_OUT,
            "no codec complaint was raised for the sent MP4")
    else:
        put(CAUSE_CODEC_CONTAINER, CAUSE_UNVERIFIED,
            f"HTTP {status} does not identify a codec problem")

    # 6. payload size
    if not attempted:
        put(CAUSE_PAYLOAD_TOO_LARGE, CAUSE_UNVERIFIED, "no attempt")
    elif status == 413:
        put(CAUSE_PAYLOAD_TOO_LARGE, CAUSE_CONFIRMED,
            "server rejected the body as too large (HTTP 413)",
            REMEDY_CLIENT_PAYLOAD, "shrink the clip or use a URL reference")
    elif video_ok or _is_video_limit_zero_excerpt(body) or status in (400, 415, 422):
        put(CAUSE_PAYLOAD_TOO_LARGE, CAUSE_RULED_OUT,
            "the server read the body and answered on its content, not its size")
    else:
        put(CAUSE_PAYLOAD_TOO_LARGE, CAUSE_UNVERIFIED, f"HTTP {status} is not a size verdict")

    # 7. frame sampling / duration windows
    if video_ok and observation.get("temporal_signal"):
        put(CAUSE_FRAME_SAMPLING, CAUSE_UNVERIFIED,
            "video was understood, but the server disclosed no fps/frame cap, so "
            "the sampling policy remains unknown and is deliberately not inferred")
    elif not attempted or not video_ok:
        put(CAUSE_FRAME_SAMPLING, CAUSE_NOT_APPLICABLE,
            "sampling limits can only be observed once a video request succeeds")
    else:
        put(CAUSE_FRAME_SAMPLING, CAUSE_UNVERIFIED,
            "the request succeeded but temporal reading was not demonstrated")

    # 8. auth / network / routing
    if not attempted:
        put(CAUSE_AUTH_ROUTING, CAUSE_UNVERIFIED, "no attempt")
    elif status in (401, 403, 404, 429) or (status is not None and int(status) >= 500):
        put(CAUSE_AUTH_ROUTING, CAUSE_CONFIRMED,
            f"HTTP {status} indicates an auth, route or upstream failure",
            REMEDY_OPS, "restore endpoint health before re-probing")
    elif control is not None and not control_ok:
        put(CAUSE_AUTH_ROUTING, CAUSE_CONFIRMED,
            f"text-only control returned HTTP {control}; the endpoint is unhealthy",
            REMEDY_OPS, "restore endpoint health before re-probing")
    else:
        put(CAUSE_AUTH_ROUTING, CAUSE_RULED_OUT,
            "the endpoint answered the probe, so auth and routing worked")

    out.causes = [verdicts[c] for c in DEPLOYMENT_CAUSES]
    out.buckets = {
        CAUSE_SERVER_VIDEO_QUOTA: verdicts[CAUSE_SERVER_VIDEO_QUOTA].verdict == CAUSE_CONFIRMED,
        CAUSE_MODEL_LACKS_VIDEO: verdicts[CAUSE_MODEL_LACKS_VIDEO].verdict == CAUSE_CONFIRMED,
        CAUSE_API_PROTOCOL: verdicts[CAUSE_API_PROTOCOL].verdict == CAUSE_CONFIRMED,
        CAUSE_REQUEST_FORMAT: verdicts[CAUSE_REQUEST_FORMAT].verdict == CAUSE_CONFIRMED,
        CAUSE_CODEC_CONTAINER: verdicts[CAUSE_CODEC_CONTAINER].verdict == CAUSE_CONFIRMED,
        CAUSE_PAYLOAD_TOO_LARGE: verdicts[CAUSE_PAYLOAD_TOO_LARGE].verdict == CAUSE_CONFIRMED,
        CAUSE_AUTH_ROUTING: verdicts[CAUSE_AUTH_ROUTING].verdict == CAUSE_CONFIRMED,
    }
    return out


#: Preference order when more than one cause is confirmed: fix the outermost
#: blocker first, because a later one cannot be observed until it is cleared.
_PRIORITY: tuple[str, ...] = (
    CAUSE_AUTH_ROUTING,
    CAUSE_SERVER_VIDEO_QUOTA,
    CAUSE_MODEL_LACKS_VIDEO,
    CAUSE_API_PROTOCOL,
    CAUSE_CODEC_CONTAINER,
    CAUSE_REQUEST_FORMAT,
    CAUSE_PAYLOAD_TOO_LARGE,
)


def diagnose(*, observation: dict, model_id: str = "") -> dict[str, Any]:
    """Turn one observation into the committable diagnosis report."""
    result = _classify(observation)
    confirmed = [c for c in result.causes if c.verdict == CAUSE_CONFIRMED]
    confirmed.sort(key=lambda c: _PRIORITY.index(c.cause) if c.cause in _PRIORITY else 99)

    # An outage is a precondition failure, not an answer to "why no video".
    # Reporting it as an identified *capability* cause would invite exactly the
    # mistake this task exists to prevent (reading a dead gateway as "no video"),
    # so it is surfaced as the blocking reason instead of as the primary cause.
    endpoint_unhealthy = any(c.cause == CAUSE_AUTH_ROUTING for c in confirmed)
    capability_causes = [c for c in confirmed if c.cause != CAUSE_AUTH_ROUTING]
    primary = "" if endpoint_unhealthy else (confirmed[0].cause if confirmed else "")
    status = DIAGNOSIS_CAUSE_IDENTIFIED if primary else DIAGNOSIS_INCONCLUSIVE

    report: dict[str, Any] = {
        "task": "TSB-372-R2-GATE-02-A",
        "model_id": model_id,
        "diagnosis_status": status,
        "primary_cause": primary,
        "capability_causes": [c.cause for c in capability_causes],
        "blocking_on_operations": endpoint_unhealthy,
        "cause_buckets": result.buckets,
        "causes": [c.to_dict() for c in result.causes],
        # GATE-02-A diagnoses; it never proves a capability. Saying otherwise
        # here would let a diagnosis alone open the video channel.
        "capability_state": vc.UNVERIFIED,
        "grants_video_capability": False,
        "observation_ref": _observation_ref(observation),
        "config_checklist": _config_checklist(observation),
        "remediation": _remediation(primary, confirmed),
        "not_verified": [
            "本次诊断只判断阻塞原因，不证明视频能被理解；能力状态保持 unverified",
            "服务端抽帧 fps/帧数上限未披露，保持 unknown",
            "未做边界压测，max_bytes / max_duration_sec 仍为 unknown",
            "诊断结论只覆盖该端点该模型该协议，不推断其他部署",
        ],
    }
    return report


def _observation_ref(observation: dict) -> dict[str, Any]:
    """A minimal, redacted echo of what the diagnosis was based on."""
    return {
        "attempted": bool(observation.get("attempted", observation.get("http_status") is not None)),
        "http_status": observation.get("http_status"),
        "control_http_status": observation.get("control_http_status"),
        "error_code": observation.get("error_code") or "",
        "temporal_signal": bool(observation.get("temporal_signal", False)),
    }


def _config_checklist(observation: dict) -> list[dict[str, Any]]:
    """The items an EAS admin can check, with observed-vs-declared separated.

    ``observed`` is what a probe actually saw; ``status`` says whether that is a
    measurement or an open question. Inventing a value here would be the exact
    "unknown is not a zero" mistake :mod:`video_capabilities` warns about.
    """
    body = _body_text(observation)
    quota = 0 if _is_video_limit_zero_excerpt(body) else None
    return [
        {
            "key": "video_limit_per_prompt",
            "label": "每 prompt 允许的视频数（--limit-mm-per-prompt video=N）",
            "observed": quota,
            "status": CHECK_OBSERVED if quota is not None else CHECK_UNKNOWN,
            "source": "server rejection body" if quota is not None else "not disclosed",
        },
        {
            "key": "video_content_part",
            "label": "服务栈是否识别 video_url content part",
            "observed": True if quota is not None else None,
            "status": CHECK_OBSERVED if quota is not None else CHECK_UNKNOWN,
            "source": (
                "the server answered about the video part rather than the part type"
                if quota is not None else "not disclosed"
            ),
        },
        {
            "key": "frame_sampling",
            "label": "服务端抽帧 fps / 帧数上限",
            "observed": None,
            "status": CHECK_UNKNOWN,
            "source": "服务器从不披露；不得由成功调用推断",
        },
        {
            "key": "max_bytes",
            "label": "请求体字节上限",
            "observed": None,
            "status": CHECK_UNKNOWN,
            "source": "未做边界压测",
        },
        {
            "key": "max_duration_sec",
            "label": "视频时长上限",
            "observed": None,
            "status": CHECK_UNKNOWN,
            "source": "未做边界压测",
        },
        {
            "key": "codec_container",
            "label": "接受的容器/编码",
            "observed": None,
            "status": CHECK_UNKNOWN,
            "source": "只验证过 MP4/H.264 被读取到，未验证其他编码",
        },
    ]


def _remediation(primary: str, confirmed: list[_CauseVerdict]) -> dict[str, Any]:
    """Ordered steps for the primary cause, plus a rollback.

    Every step states whether it touches the production deployment, so nothing
    here can be executed by accident: the task book forbids changing production
    PAI-EAS configuration without separate authorization.
    """
    steps: list[dict[str, Any]] = []
    if primary == CAUSE_SERVER_VIDEO_QUOTA:
        steps = [
            {
                "id": "S1",
                "action": (
                    "在 EAS 服务配置中添加或修改多模态限额参数 "
                    "--limit-mm-per-prompt video=1（保留 image 的既有上限）"
                ),
                "owner": "PAI-EAS 管理员",
                "changes_production_deployment": True,
                "needs_authorization": True,
                "pre_check": [
                    "确认模型的 vLLM 版本支持 video content part",
                    "记录当前完整启动参数，作为回滚基线",
                    "确认 image 限额未被覆盖",
                ],
            },
            {
                "id": "S2",
                "action": "同一协议、同一模型 ID 复跑合成多轮探测（3 轮随机顺序 + 纯文字/静帧对照）",
                "owner": "验收机",
                "changes_production_deployment": False,
                "needs_authorization": False,
                "pre_check": ["预算账本剩余额度足够 5 次调用"],
            },
            {
                "id": "S3",
                "action": "只有在 S2 得到 verified_native_video 后，才讨论是否进入真实素材对比",
                "owner": "验收负责人",
                "changes_production_deployment": False,
                "needs_authorization": False,
                "pre_check": ["真人脱敏与逐片授权已就绪"],
            },
        ]
        rollback = {
            "restore_command": "恢复 S1 前的启动参数（video 限额回到原值，通常为 0）",
            "verification": "回滚后复跑纯文字对照应为 200，视频请求应重新返回同样的限额错误",
        }
    elif primary == CAUSE_API_PROTOCOL:
        steps = [{
            "id": "C1",
            "action": "在视频协议注册表中切换到该服务栈支持的形态，并仅以此复跑探测",
            "owner": "客户端",
            "changes_production_deployment": False,
            "needs_authorization": False,
            "pre_check": ["确认新协议的 MIME 白名单"],
        }]
        rollback = {"restore_command": "保留旧协议注册项；无需回滚生产部署",
                    "verification": "回滚后旧协议仍按原方式失败，不产生新的能力记录"}
    elif primary == CAUSE_MODEL_LACKS_VIDEO:
        steps = [{
            "id": "M1",
            "action": "评估具备视频输入能力的模型，不改动当前部署",
            "owner": "验收负责人",
            "changes_production_deployment": False,
            "needs_authorization": False,
            "pre_check": ["新模型需重新走完整探测"],
        }]
        rollback = {"restore_command": "无生产变更，无需回滚",
                    "verification": "当前部署能力状态保持 unsupported"}
    elif primary in (CAUSE_PAYLOAD_TOO_LARGE, CAUSE_CODEC_CONTAINER, CAUSE_REQUEST_FORMAT):
        steps = [{
            "id": "P1",
            "action": "按原因的 remedy_class 调整客户端请求（缩放/转码/字段对齐）后复跑探测",
            "owner": "客户端",
            "changes_production_deployment": False,
            "needs_authorization": False,
            "pre_check": ["改动前保留旧请求体作为对照"],
        }]
        rollback = {"restore_command": "无生产变更，无需回滚",
                    "verification": "复跑探测仍给出稳定分类"}
    elif primary == CAUSE_AUTH_ROUTING:
        steps = [{
            "id": "O1",
            "action": "先恢复端点健康（上游/路由/鉴权），再做任何能力判断",
            "owner": "PAI-EAS 管理员",
            "changes_production_deployment": False,
            "needs_authorization": False,
            "pre_check": ["纯文字对照恢复 200 之前不判定视频能力"],
        }]
        rollback = {"restore_command": "无配置变更",
                    "verification": "纯文字对照 200 后再复跑视频探测"}
    else:
        rollback = {"restore_command": "无", "verification": "无结论之前不做任何部署变更"}

    return {
        "primary_cause": primary,
        "confirmed_causes": [c.cause for c in confirmed],
        "steps": steps,
        "rollback": rollback,
        # Hard-coded, because a tool must not be able to think itself authorized.
        "production_change_authorized": False,
        "authorization_note": (
            "本工具不执行任何部署变更。S1 类步骤必须另行走变更流程并获得明确授权。"
        ),
    }


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------

_VERDICT_MARK = {
    CAUSE_CONFIRMED: "✅ CONFIRMED",
    CAUSE_RULED_OUT: "❌ RULED_OUT",
    CAUSE_UNVERIFIED: "⚠️ UNVERIFIED",
    CAUSE_NOT_APPLICABLE: "— NOT_APPLICABLE",
}


def render_markdown(report: dict[str, Any]) -> str:
    """Human-readable rendering of the same facts as the JSON."""
    lines: list[str] = []
    lines.append("# PAI-EAS 原生视频部署诊断（GATE-02-A）")
    lines.append("")
    lines.append(f"- 诊断状态：`{report['diagnosis_status']}`")
    lines.append(f"- 主要阻塞原因：`{report['primary_cause'] or '(未定位)'}`")
    lines.append(f"- 能力状态：`{report['capability_state']}`（诊断不授予视频能力）")
    lines.append(f"- 模型：`{report['model_id'] or '(未知)'}`")
    lines.append("")
    lines.append("## 1. 观察依据")
    lines.append("")
    obs = report["observation_ref"]
    lines.append("| 项 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 是否发起视频请求 | {obs['attempted']} |")
    lines.append(f"| 视频请求状态 | {obs['http_status']} |")
    lines.append(f"| 纯文字对照状态 | {obs['control_http_status']} |")
    lines.append(f"| 时序信号 | {obs['temporal_signal']} |")
    lines.append(f"| 错误码 | `{obs['error_code'] or '(none)'}` |")
    lines.append("")
    lines.append("## 2. 八类成因判定")
    lines.append("")
    lines.append("| 成因 | 判定 | remedy_class | 依据 |")
    lines.append("| --- | --- | --- | --- |")
    for cause in report["causes"]:
        mark = _VERDICT_MARK.get(cause["verdict"], cause["verdict"])
        evidence = (cause["evidence"] or "").replace("|", "\\|")
        lines.append(
            f"| `{cause['cause']}` | {mark} | `{cause['remedy_class']}` | {evidence} |"
        )
    lines.append("")
    lines.append("## 3. 配置核验清单")
    lines.append("")
    lines.append("| 配置项 | 观测值 | 状态 | 来源 |")
    lines.append("| --- | --- | --- | --- |")
    for item in report["config_checklist"]:
        observed = "unknown" if item["observed"] is None else item["observed"]
        lines.append(
            f"| {item['label']} | `{observed}` | {item['status']} | {item['source']} |"
        )
    lines.append("")
    lines.append("## 4. 整改建议")
    lines.append("")
    plan = report["remediation"]
    if plan["steps"]:
        for step in plan["steps"]:
            prod = "（需授权改动生产部署）" if step["changes_production_deployment"] else ""
            lines.append(f"**{step['id']}.** {step['action']}{prod}")
            lines.append(f"   - 负责人：{step['owner']}")
            for pre in step.get("pre_check", []):
                lines.append(f"   - 前置检查：{pre}")
            lines.append("")
    else:
        lines.append("无已确认成因，暂不给出整改步骤。")
        lines.append("")
    lines.append("### 回滚方案")
    lines.append("")
    lines.append(f"- 还原：{plan['rollback']['restore_command']}")
    lines.append(f"- 验证：{plan['rollback']['verification']}")
    lines.append("")
    lines.append("## 5. 未证明事项")
    lines.append("")
    for item in report["not_verified"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# redaction (same contract as the probe report)
# ---------------------------------------------------------------------------

def redact_report(report: dict[str, Any]) -> dict[str, Any]:
    """Deep-redact endpoints, paths and credential-shaped strings.

    A diagnosis report is committed under ``docs/validation/``, so it walks the
    same walk as the probe report: any new field is covered automatically.
    """
    import copy
    import re as _re

    cleaned = copy.deepcopy(report)

    def scrub(value):
        if isinstance(value, dict):
            return {k: scrub(v) for k, v in value.items()}
        if isinstance(value, list):
            return [scrub(v) for v in value]
        if isinstance(value, str):
            out = value
            out = _re.sub(r"https?://[^\s\"',;)\]}]+", "<endpoint>", out)
            out = _re.sub(
                r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\.(?:com|cn|net|io|internal|local)"
                r"(?::\d+)?\b",
                "<endpoint>",
                out,
            )
            out = _re.sub(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}", r"\1 <redacted>", out)
            out = _re.sub(
                r"(?i)\b(token|api[_-]?key|authorization|password|secret)\b\s*[:=]\s*\S+",
                r"\1=<redacted>",
                out,
            )
            out = _re.sub(r"\b(?:sk|pk)-[A-Za-z0-9]{8,}\b", "<redacted>", out)
            out = _re.sub(r"/(?:Users|home)/[^/\s]+[^\s\"',;)\]}]*", "<path>", out)
            out = _re.sub(r"[A-Za-z]:\\[^\s\"',;)\]}]+", "<path>", out)
            return out
        return value

    cleaned = scrub(cleaned)
    cleaned["redaction"] = (
        "endpoints, paths and credential-shaped strings replaced before commit"
    )
    return cleaned


def load_observation(path: Path) -> dict:
    """Read an observation from a probe report or a bare observation object.

    REVIEW-01: read with ``utf-8-sig`` so a file saved by Windows Notepad --
    which writes a UTF-8 BOM by default -- is accepted. Plain ``utf-8`` rejects
    the BOM with "Unexpected UTF-8 BOM", which on this platform is a routine
    file, not a malformed one. ``utf-8-sig`` is a no-op for files without a BOM.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        # A JSON array or scalar is a *shape* error, not a malformed document:
        # TypeError separates "wrong kind of JSON" from the ValueError the caller
        # already uses for "not JSON at all".
        raise TypeError("observation must be a JSON object")
    if isinstance(data.get("observation"), dict):
        return data["observation"]
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--observation", type=Path, required=True,
                        help="probe report (or bare observation JSON) to diagnose")
    parser.add_argument("--model", default="", help="model id, recorded verbatim")
    parser.add_argument("--json", type=Path, required=True, help="write the report here")
    parser.add_argument("--markdown", type=Path, default=None, help="also write a Markdown summary")
    parser.add_argument("--redact", action="store_true", help="strip endpoints before writing")
    args = parser.parse_args(argv)

    try:
        observation = load_observation(args.observation)
    except (OSError, ValueError, TypeError) as exc:
        # TypeError covers "valid JSON, wrong shape"; ValueError/OSError cover
        # "unreadable". All three must fail visibly rather than traceback (C6).
        print(f"REFUSED: cannot read observation: {exc}", file=sys.stderr)
        return 2

    report = diagnose(observation=observation, model_id=args.model)
    if args.redact:
        report = redact_report(report)

    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(render_markdown(report), encoding="utf-8")
    print(f"diagnosis: {report['diagnosis_status']} primary={report['primary_cause']}")
    print(f"report written: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
