"""TSB-372-R2-GATE-02-REVIEW-01 — the probe's two classifiers must agree.

``probe_video_capability`` has two verdict paths:

* :func:`classify_probe_outcome` — the older three-state capability mapping
  (``verified_native_video`` / ``video_accepted_sampling_unknown`` /
  ``unsupported`` / ``unverified``);
* :func:`classify_battery` — the GATE-02-B four-state probe status
  (``TEMPORAL_UNDERSTANDING_VERIFIED`` / ``REQUEST_ACCEPTED`` /
  ``VIDEO_UNSUPPORTED`` / ``UNVERIFIED``).

Both are reachable from production code, so a disagreement is not cosmetic: it
means the same observation can be recorded as "verified" on one path and
"accepted but unproven" on the other. Review-01 found two such disagreements,
reproduced here first.
"""

from __future__ import annotations

import pytest

from app.services.vision import video_capabilities as vc
from tools import probe_video_capability as P


LIMIT_ZERO = (
    '{"error":{"message":"At most 0 video(s) may be provided in one prompt. '
    'Set `--limit-mm-per-prompt` to increase this limit. (parameter=video)"}}'
)


def _expectation(capability_state: str) -> str:
    """The only probe status consistent with a given capability state."""
    return {
        vc.VERIFIED_NATIVE_VIDEO: P.TEMPORAL_UNDERSTANDING_VERIFIED,
        vc.VIDEO_ACCEPTED_SAMPLING_UNKNOWN: P.REQUEST_ACCEPTED,
        vc.UNSUPPORTED: P.VIDEO_UNSUPPORTED,
        vc.UNVERIFIED: P.UNVERIFIED,
    }[capability_state]


# ---------------------------------------------------------------------------
# BUG B-1: one 2xx answer was enough for the three-state path to say "verified"
# ---------------------------------------------------------------------------

def test_a_single_temporal_answer_does_not_verify_on_either_path():
    """Reproduced before the fix: ``classify_probe_outcome`` returned
    ``verified_native_video`` for a single 2xx whose answer happened to match,
    while the four-state path correctly said ``REQUEST_ACCEPTED``.

    The CLI happened to zero the signal afterwards, but that guard lives in
    ``main`` only -- any other caller of the classifier inherited the claim.
    """
    outcome = P.ProbeOutcome(
        attempted=True, http_status=200, control_http_status=200,
        temporal_signal=True, temporal_signal_basis="reported order",
    )
    capability_state, _scope = P.classify_probe_outcome(outcome)
    assert capability_state != vc.VERIFIED_NATIVE_VIDEO
    assert capability_state == vc.VIDEO_ACCEPTED_SAMPLING_UNKNOWN
    assert P.classify_battery(None, outcome=outcome) == P.REQUEST_ACCEPTED


def test_a_full_passing_battery_verifies_on_both_paths():
    """The battery is what earns verification; both classifiers must agree."""
    evidence = P.ProbeEvidence()
    orders = [("red", "green", "blue"), ("green", "blue", "red"), ("blue", "red", "green")]
    for index, order in enumerate(orders):
        evidence.rounds.append(P.RoundEvidence(
            round_index=index, probe_id=f"p{index}", order=order,
            passed=True, basis="ok", http_status=200))
    evidence.control_attempted = True
    evidence.control_answered_correctly = False
    evidence.frame_control_attempted = True
    evidence.frame_control_answered_correctly = False

    assert P.evidence_supports_verification(evidence) is True
    assert P.classify_battery(evidence) == P.TEMPORAL_UNDERSTANDING_VERIFIED
    # With the battery in hand the three-state path may also verify.
    outcome = P.ProbeOutcome(
        attempted=True, http_status=200, control_http_status=200,
        temporal_signal=True, temporal_signal_basis="battery passed")
    state, _ = P.classify_probe_outcome(outcome, evidence=evidence)
    assert state == vc.VERIFIED_NATIVE_VIDEO


# ---------------------------------------------------------------------------
# BUG B-2: a zero video quota was reported as "unsupported"
# ---------------------------------------------------------------------------

def test_a_zero_quota_is_not_reported_as_unsupported_capability():
    """Reproduced before the fix: the three-state path said ``unsupported`` for
    the vLLM per-prompt limit, which reads as "this model cannot do video".

    That is the exact misreading GATE-02-A exists to prevent; the fourth state
    (``UNVERIFIED``) is the honest answer until the deployment is fixed.
    """
    outcome = P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200,
        response_excerpt=LIMIT_ZERO,
    )
    state, scope = P.classify_probe_outcome(outcome)
    assert state != vc.UNSUPPORTED
    assert state == vc.UNVERIFIED
    assert "per-prompt video limit" in scope
    assert P.classify_battery(None, outcome=outcome) == P.UNVERIFIED


def test_a_genuine_unsupported_model_still_maps_to_unsupported():
    """The fix must not blur a real capability refusal into "unverified"."""
    outcome = P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200,
        response_excerpt='{"error":{"message":"This model does not support video input"}}',
    )
    state, _ = P.classify_probe_outcome(outcome)
    assert state == vc.UNSUPPORTED
    assert P.classify_battery(None, outcome=outcome) == P.VIDEO_UNSUPPORTED


# ---------------------------------------------------------------------------
# Consistency table: every observation must agree across both paths
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("label,outcome", [
    ("2xx no temporal", P.ProbeOutcome(
        attempted=True, http_status=200, control_http_status=200, temporal_signal=False)),
    ("2xx temporal", P.ProbeOutcome(
        attempted=True, http_status=200, control_http_status=200, temporal_signal=True)),
    ("400 limit zero", P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200, response_excerpt=LIMIT_ZERO)),
    ("400 unsupported", P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200,
        response_excerpt='"does not support video input"')),
    ("415", P.ProbeOutcome(attempted=True, http_status=415, control_http_status=200)),
    ("503 both", P.ProbeOutcome(attempted=True, http_status=503, control_http_status=503)),
    ("400 empty body", P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200, response_excerpt="{}")),
    ("timeout", P.ProbeOutcome(attempted=True, error_code="MODEL_TIMEOUT")),
    ("429", P.ProbeOutcome(attempted=True, http_status=429, control_http_status=200)),
    ("401", P.ProbeOutcome(attempted=True, http_status=401, control_http_status=200)),
])
def test_the_two_classifiers_never_disagree(label, outcome):
    """One observation, one verdict. A mismatch means one path can record a
    capability the other path denies."""
    capability_state, _scope = P.classify_probe_outcome(outcome)
    expected = _expectation(capability_state)
    actual = P.classify_battery(None, outcome=outcome)
    assert actual == expected, f"{label}: capability={capability_state} probe={actual}"


# ---------------------------------------------------------------------------
# Budget accounting (task book B.5 / B.6)
# ---------------------------------------------------------------------------

def test_a_retry_inside_the_adapter_cannot_exceed_the_planned_attempts():
    """``expected_attempts_for_invocation`` is the number the ledger pre-checks.

    The probe issues one raw POST per attempt with no retry loop of its own, so
    the planned count *is* the spent count. This test pins that property: if a
    retry loop is ever added here, it must be added to the count too.
    """
    import inspect

    source = inspect.getsource(P)
    # The probe module must not contain a retry loop around its own POSTs.
    assert "for attempt in range" not in source
    assert "max_retries" not in source

    assert P.expected_attempts_for_invocation(rounds=3, clip_is_real=False) == 5
    assert P.expected_attempts_for_invocation(rounds=3, clip_is_real=True) == 2
    assert P.expected_attempts_for_invocation(rounds=1, clip_is_real=False) == 2


def test_a_battery_of_n_rounds_costs_n_plus_two():
    for n in (1, 2, 3, 5):
        assert P.expected_attempts(rounds=n, include_frame_control=True) == n + 2
        assert P.expected_attempts(rounds=n, include_frame_control=False) == n + 1
