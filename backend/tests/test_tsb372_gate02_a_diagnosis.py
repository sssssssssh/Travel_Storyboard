"""TSB-372-R2-GATE-02-A — deployment diagnosis must be evidence, not guesswork.

GATE-02-A asks one question: *why* cannot this deployment take native video, and
which of the eight named causes is it? A diagnosis is only useful if it states
what it proved and what it merely suspects, so these tests pin three properties:

1. the diagnosis is derived from recorded observations -- never from a model name
   or an assumed default;
2. "video limit 0" and "model does not support video" stay distinct, because
   their remedies differ completely (serving flag vs. different model);
3. every unmeasured cause is reported as ``UNVERIFIED``, not silently omitted.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.vision import video_capabilities as vc
from tools import diagnose_video_deployment as D

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent

#: The committed R2 field record. The diagnosis is derived from *this*, so the
#: report and the evidence cannot drift apart.
R2_PROBE = REPO_ROOT / "docs" / "validation" / "tsb372-r2" / "NATIVE_VIDEO_PROBE.json"


def _r2_observation() -> dict:
    data = json.loads(R2_PROBE.read_text(encoding="utf-8"))
    return data["observation"]


# --- cause taxonomy ---------------------------------------------------------

def test_the_eight_task_book_causes_all_exist():
    """The task book names eight causes; omitting one would hide a possibility."""
    assert len(D.DEPLOYMENT_CAUSES) == 8
    assert len(set(D.DEPLOYMENT_CAUSES)) == 8


def test_every_cause_gets_a_verdict():
    """Each cause must be settled into a verdict -- silence is not a diagnosis."""
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    verdicts = {c["cause"]: c["verdict"] for c in report["causes"]}
    assert set(verdicts) == set(D.DEPLOYMENT_CAUSES)
    for verdict in verdicts.values():
        assert verdict in D.CAUSE_VERDICTS


# --- the actual R2 finding --------------------------------------------------

def test_r2_field_record_identifies_the_serving_video_limit():
    """The recorded 400 names the per-prompt video limit as the blocker."""
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    bucket = report["cause_buckets"]
    assert bucket["server_video_quota"] is True
    assert bucket["model_lacks_video"] is False
    assert report["primary_cause"] == "server_video_quota"
    assert report["diagnosis_status"] == D.DIAGNOSIS_CAUSE_IDENTIFIED


def test_video_limit_zero_is_not_reported_as_unsupported_model():
    """The regression that matters: a serving flag must not become a model verdict.

    R2's HTTP 400 body says the server *recognises* the video content part and
    that ``video=0`` may be supplied. Reading that as "the model cannot do video"
    would send an operator to swap models for a flag change.
    """
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    quota = next(c for c in report["causes"] if c["cause"] == "server_video_quota")
    assert quota["verdict"] == D.CAUSE_CONFIRMED
    assert quota["remedy_class"] == "server_side_serving_flag"
    assert "limit-mm-per-prompt" in quota["evidence"]

    model_side = next(c for c in report["causes"] if c["cause"] == "model_lacks_video")
    assert model_side["verdict"] == D.CAUSE_RULED_OUT


def test_unknown_content_part_is_reported_as_a_protocol_mismatch():
    """A different body text must produce a different, precise cause."""
    obs = {
        "http_status": 400,
        "control_http_status": 200,
        "response_excerpt": (
            '{"error":{"message":"Unknown content part type: \'video_url\'",'
            '"type":"BadRequestError","code":400}}'
        ),
    }
    report = D.diagnose(observation=obs, model_id="m")
    assert report["cause_buckets"]["api_protocol"] is True
    assert report["cause_buckets"]["server_video_quota"] is False
    assert report["primary_cause"] == "api_protocol"


def test_payload_too_large_is_its_own_cause():
    report = D.diagnose(
        observation={"http_status": 413, "control_http_status": 200}, model_id="m")
    assert report["cause_buckets"]["payload_too_large"] is True
    assert report["primary_cause"] == "payload_too_large"


# --- honesty rules ----------------------------------------------------------

def test_unhealthy_endpoint_is_not_a_capability_verdict():
    """A 503 on both control and video is an outage, not "no video"."""
    report = D.diagnose(
        observation={"http_status": 503, "control_http_status": 503}, model_id="m")
    assert report["diagnosis_status"] == D.DIAGNOSIS_INCONCLUSIVE
    assert report["cause_buckets"]["auth_or_routing"] is True
    assert report["cause_buckets"]["server_video_quota"] is False


def test_unmeasured_causes_stay_unverified():
    """With a text-only control and no video attempt, nothing can be concluded."""
    report = D.diagnose(
        observation={"http_status": None, "attempted": False}, model_id="m")
    for cause in report["causes"]:
        assert cause["verdict"] in (D.CAUSE_UNVERIFIED, D.CAUSE_NOT_APPLICABLE)
    assert report["diagnosis_status"] == D.DIAGNOSIS_INCONCLUSIVE


def test_diagnosis_never_claims_video_capability():
    """GATE-02-A is a *diagnosis*; it must never upgrade the capability state."""
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    assert report["capability_state"] == vc.UNVERIFIED
    assert report["grants_video_capability"] is False


def test_no_endpoint_or_credential_reaches_the_report():
    """The report is committed; a host or key in it is an incident.

    The evidence strings are curated by the tool, so the only place a raw body
    can still surface is an *unrecognised* rejection. That is exactly the path
    exercised here: a body that matches none of the known causes falls through
    to ``UNVERIFIED``/``NOT_APPLICABLE`` and must still be scrubbed before it is
    written to disk. The test therefore drives ``redact_report`` directly --
    asserting on the un-scrubbed report would be a test that cannot fail.
    """
    obs = {
        "http_status": 400,
        "control_http_status": 200,
        "response_excerpt": (
            "failed to reach https://secret.eas.aliyuncs.com/path with "
            "Authorization: Bearer sk-abcdef0123456789abcdef"
        ),
    }
    report = D.diagnose(observation=obs, model_id="GLM-5.3-Flash")
    # Plant the secrets in a field the diagnosis does echo, so the scrubber is
    # genuinely exercised rather than trivially bypassed.
    report["observation_ref"]["error_code"] = obs["response_excerpt"]
    moved = dict(report)
    moved["model_id"] = "GLM-5.3-Flash https://secret.eas.aliyuncs.com"

    redacted = D.redact_report(moved)
    blob = json.dumps(redacted, ensure_ascii=False)
    assert "aliyuncs.com" not in blob
    assert "sk-abcdef0123456789abcdef" not in blob
    assert "<endpoint>" in blob


def test_redaction_is_applied_when_the_cli_writes(tmp_path):
    """Wiring: ``--redact`` must reach the file that is committed."""
    obs_file = tmp_path / "obs.json"
    obs_file.write_text(
        json.dumps({
            "http_status": 400,
            "control_http_status": 200,
            "response_excerpt": "see https://secret.eas.aliyuncs.com/x",
            "error_code": "reach https://secret.eas.aliyuncs.com/x",
        }),
        encoding="utf-8",
    )
    out = tmp_path / "o.json"
    assert D.main(["--observation", str(obs_file), "--json", str(out), "--redact"]) == 0
    assert "aliyuncs" not in out.read_text(encoding="utf-8")


# --- the remaining-budget plan ---------------------------------------------

def test_remediation_plan_is_ordered_and_has_a_rollback():
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    plan = report["remediation"]
    assert plan["steps"], "a confirmed cause must come with steps"
    for step in plan["steps"]:
        assert step["id"] and step["action"] and step["owner"]
        assert step["changes_production_deployment"] is False or step["needs_authorization"] is True
    assert plan["rollback"]["restore_command"].strip()
    assert plan["rollback"]["verification"].strip()


def test_plan_explicitly_refuses_to_touch_production_without_authorization():
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    assert report["remediation"]["production_change_authorized"] is False


# --- CLI wiring (3.2: the wiring must be tested separately) -----------------

def test_cli_reads_the_observation_from_a_file(tmp_path):
    out = tmp_path / "diag.json"
    rc = D.main(["--observation", str(R2_PROBE), "--json", str(out), "--redact"])
    assert rc == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["primary_cause"] == "server_video_quota"


def test_cli_writes_markdown_alongside_json(tmp_path):
    out = tmp_path / "diag.json"
    md = tmp_path / "diag.md"
    rc = D.main(["--observation", str(R2_PROBE), "--json", str(out), "--markdown", str(md)])
    assert rc == 0
    text = md.read_text(encoding="utf-8")
    assert "server_video_quota" in text
    assert "limit-mm-per-prompt" in text


def test_cli_marks_an_unreadable_observation_as_an_error(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert D.main(["--observation", str(bad), "--json", str(tmp_path / "o.json")]) == 2


def test_cli_marks_a_wrongly_shaped_observation_as_an_error(tmp_path):
    """Valid JSON of the wrong shape must fail visibly, not traceback (C6)."""
    array = tmp_path / "array.json"
    array.write_text("[1, 2, 3]", encoding="utf-8")
    assert D.main(["--observation", str(array), "--json", str(tmp_path / "o.json")]) == 2


def test_config_checklist_separates_declared_from_measured():
    """The checklist is what an EAS admin acts on; unmeasured fields must say so."""
    report = D.diagnose(observation=_r2_observation(), model_id="GLM-5.3-Flash")
    checklist = {item["key"]: item for item in report["config_checklist"]}
    assert checklist["video_limit_per_prompt"]["observed"] == 0
    # fps/frame caps were never disclosed by the server, so they stay unknown.
    assert checklist["frame_sampling"]["observed"] is None
    assert checklist["frame_sampling"]["status"] == D.CHECK_UNKNOWN
