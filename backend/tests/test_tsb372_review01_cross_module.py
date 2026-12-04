"""TSB-372-R2-GATE-02-REVIEW-01 — cross-module contract between A, B and the
capability model.

Three modules now describe "can this endpoint take video?" with related but
distinct vocabularies:

* :mod:`app.services.vision.video_capabilities` — the **authoritative**
  four-value model (``verified_native_video`` / ``video_accepted_sampling_unknown``
  / ``unsupported`` / ``unverified``), lower-case, consumed by the API and the
  frontend;
* :mod:`tools.probe_video_capability` — the uppercase four-state *probe status*
  that adds "the request was accepted but unproven";
* :mod:`tools.diagnose_video_deployment` — the diagnosis verdicts
  (``CONFIRMED`` / ``RULED_OUT`` / ``UNVERIFIED`` / ``NOT_APPLICABLE``).

They are different layers, not duplicates: the capability model is what the
product acts on, the others are how a probe explains itself. This file pins the
**mapping** between them so a future change cannot let the layers drift apart --
the failure mode being a report that says one thing while the product behaves as
another.
"""

from __future__ import annotations

import pytest

from app.services.vision import video_capabilities as vc
from tools import diagnose_video_deployment as D
from tools import probe_video_capability as P


# ---------------------------------------------------------------------------
# The authoritative model decides sending; nothing else may
# ---------------------------------------------------------------------------

def test_only_verified_is_sendable():
    """Every consumer gates on ``sendable``, so this set is the whole safety
    boundary. ``video_accepted_sampling_unknown`` is deliberately excluded."""
    assert vc.SENDABLE_STATES == frozenset({vc.VERIFIED_NATIVE_VIDEO})
    for state in vc.CAPABILITY_STATES - {vc.VERIFIED_NATIVE_VIDEO}:
        caps = vc.VideoCapabilities(state=state)
        assert caps.sendable is False, state


def test_an_unverified_capability_can_never_be_sendable():
    assert vc.unverified_capabilities(model_id="m").sendable is False


def test_a_verified_claim_requires_a_scope():
    """``record_verification`` must refuse a scope-less claim."""
    with pytest.raises(ValueError):
        vc.record_verification(state=vc.VERIFIED_NATIVE_VIDEO, protocol="p",
                               model_id="m", verification_scope="   ")


# ---------------------------------------------------------------------------
# Probe status -> capability state must be a total, one-way mapping
# ---------------------------------------------------------------------------

#: The probe status a capability state may accompany. The reverse is deliberately
#: not total: several probe statuses collapse onto ``unverified``.
CAPABILITY_TO_PROBE = {
    vc.VERIFIED_NATIVE_VIDEO: P.TEMPORAL_UNDERSTANDING_VERIFIED,
    vc.VIDEO_ACCEPTED_SAMPLING_UNKNOWN: P.REQUEST_ACCEPTED,
    vc.UNSUPPORTED: P.VIDEO_UNSUPPORTED,
    vc.UNVERIFIED: P.UNVERIFIED,
}


def test_every_capability_state_has_a_probe_status():
    assert set(CAPABILITY_TO_PROBE) == set(vc.CAPABILITY_STATES)


def test_every_probe_status_maps_back_to_a_known_capability_state():
    """No probe status may be invented outside the vocabulary the product reads."""
    reachable = set(CAPABILITY_TO_PROBE.values())
    assert reachable == set(P.PROBE_STATUSES)


def test_the_two_vocabularies_are_case_and_wording_distinct():
    """A report must never be mistaken for the capability model.

    ``UNVERIFIED`` (status) and ``unverified`` (capability) mean the same thing
    to a reader but live in different layers; keeping them spelled differently
    is what lets a log say which layer produced a line.
    """
    assert P.UNVERIFIED not in vc.CAPABILITY_STATES
    assert vc.UNVERIFIED not in P.PROBE_STATUSES


# ---------------------------------------------------------------------------
# Diagnosis must never grant a capability
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    '{"error":{"message":"At most 0 video(s) may be provided in one prompt. (parameter=video)"}}',
    '{"error":{"message":"This model does not support video input"}}',
    '{"error":{"message":"Unknown content part type: \'video_url\'"}}',
    "",
])
def test_a_diagnosis_never_grants_video_capability(body):
    """A is a diagnosis. However confident it is, it cannot open the channel."""
    report = D.diagnose(
        observation={"attempted": True, "http_status": 400,
                     "control_http_status": 200, "response_excerpt": body},
        model_id="m",
    )
    assert report["capability_state"] == vc.UNVERIFIED
    assert report["grants_video_capability"] is False
    assert report["remediation"]["production_change_authorized"] is False


def test_a_confirmed_model_gap_does_not_by_itself_become_unsupported_capability():
    """A says *why*; only a probe records *what*. The operator still has to run
    the probe before the capability model changes."""
    report = D.diagnose(
        observation={"attempted": True, "http_status": 400, "control_http_status": 200,
                     "response_excerpt": '{"error":{"message":"This model does not support video input"}}'},
        model_id="m",
    )
    assert report["primary_cause"] == D.CAUSE_MODEL_LACKS_VIDEO
    assert report["capability_state"] == vc.UNVERIFIED


# ---------------------------------------------------------------------------
# The capability store refuses to record what the probe did not earn
# ---------------------------------------------------------------------------

def test_the_store_refuses_a_verified_record_without_evidence(tmp_path):
    from app.services.vision import capability_store as store

    identity = store.EndpointIdentity(
        base_url="https://example.invalid/v1", model_name="m",
        protocol="video_url_data_uri", deployment_id="",
    )
    with pytest.raises(Exception):
        store.build_record(
            identity=identity, state=vc.VERIFIED_NATIVE_VIDEO,
            protocol="video_url_data_uri", model_id="m",
            verification_scope="", evidence_digest="",
        )
