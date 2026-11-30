"""TSB-372-R2-GATE-02-B — the probe must separate four states that sound alike.

GATE-02-B names four statuses and forbids conflating them:

``REQUEST_ACCEPTED``
    the endpoint took the request (HTTP 2xx). Says nothing about understanding.
``TEMPORAL_UNDERSTANDING_VERIFIED``
    the model demonstrably read the clip's *time* structure, attributable to the
    video rather than to the prompt or a single frame.
``VIDEO_UNSUPPORTED``
    the endpoint said, in a way that survives the control request, that it cannot
    take video.
``UNVERIFIED``
    everything else, including outages, partial batteries and dry runs.

These tests pin the mapping from a full multi-round battery onto exactly one of
those four, plus the reporting duties: every round keeps its own evidence, the
before/after comparison is a real diff, and a single correct answer never counts
as verification.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.vision import video_capabilities as vc
from tools import probe_video_capability as P

BACKEND_ROOT = Path(__file__).resolve().parents[1]


# --- helpers ----------------------------------------------------------------

def _evidence(*, passed: int, total: int = 3, control_ok: bool = False,
              control_attempted: bool = True, frame_ok: bool = False,
              frame_attempted: bool = True, distinct: bool = True) -> P.ProbeEvidence:
    """Build a battery with a controllable spread of outcomes."""
    ev = P.ProbeEvidence()
    orders = [("red", "green", "blue"), ("green", "blue", "red"), ("blue", "red", "green")]
    if not distinct:
        orders = [("red", "green", "blue")] * total
    for i in range(total):
        ev.rounds.append(P.RoundEvidence(
            round_index=i,
            probe_id=f"p{i}",
            order=orders[i % len(orders)],
            passed=i < passed,
            basis="ok" if i < passed else "wrong order",
            http_status=200,
        ))
    ev.control_attempted = control_attempted
    ev.control_answered_correctly = control_ok
    ev.frame_control_attempted = frame_attempted
    ev.frame_control_answered_correctly = frame_ok
    return ev


# --- the four-state mapping -------------------------------------------------

def test_full_battery_with_clean_controls_verifies_temporal_understanding():
    ev = _evidence(passed=3)
    assert P.evidence_supports_verification(ev) is True
    assert P.classify_battery(ev) == P.TEMPORAL_UNDERSTANDING_VERIFIED


def test_one_correct_round_is_never_verification():
    """GATE-02-B: "不能因为一次正确回答就判定时序理解通过"."""
    ev = _evidence(passed=1)
    assert P.evidence_supports_verification(ev) is False
    assert P.classify_battery(ev) == P.UNVERIFIED


def test_partial_rounds_are_unverified_not_verified():
    ev = _evidence(passed=2, total=3)
    assert P.classify_battery(ev) == P.UNVERIFIED


def test_repeated_identical_permutations_do_not_count_as_rounds():
    """Three rounds with the same order are one round, and a guess passes all."""
    ev = _evidence(passed=3, distinct=False)
    assert P.evidence_supports_verification(ev) is False


def test_prompt_only_control_success_blocks_verification():
    ev = _evidence(passed=3, control_ok=True)
    assert P.classify_battery(ev) == P.UNVERIFIED


def test_still_frame_control_success_blocks_verification():
    ev = _evidence(passed=3, frame_ok=True)
    assert P.classify_battery(ev) == P.UNVERIFIED


def test_a_never_run_control_cannot_be_treated_as_passing():
    """An absent control is not a passing control -- and not a failing one either."""
    ev = _evidence(passed=3, control_attempted=False)
    assert P.classify_battery(ev) == P.UNVERIFIED


def test_rejections_map_to_video_unsupported_only_with_a_healthy_control():
    outcome = P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200,
        response_excerpt='{"error":{"message":"does not support video input"}}',
    )
    assert P.classify_battery(None, outcome=outcome) == P.VIDEO_UNSUPPORTED


def test_a_limit_zero_rejection_is_not_video_unsupported():
    """The vLLM per-prompt allowance is a serving limit, not a model verdict."""
    outcome = P.ProbeOutcome(
        attempted=True, http_status=400, control_http_status=200,
        response_excerpt='{"error":{"message":"At most 0 video(s) may be provided '
                         'in one prompt. Set `--limit-mm-per-prompt` to increase '
                         'this limit. (parameter=video)"}}',
    )
    assert P.classify_battery(None, outcome=outcome) != P.VIDEO_UNSUPPORTED
    assert P.classify_battery(None, outcome=outcome) == P.UNVERIFIED


def test_an_outage_is_unverified_not_unsupported():
    outcome = P.ProbeOutcome(
        attempted=True, http_status=503, control_http_status=503,
        response_excerpt="no healthy upstream",
    )
    assert P.classify_battery(None, outcome=outcome) == P.UNVERIFIED


def test_http_200_without_temporal_content_is_accepted_not_verified():
    outcome = P.ProbeOutcome(attempted=True, http_status=200,
                             control_http_status=200, temporal_signal=False)
    assert P.classify_battery(None, outcome=outcome) == P.REQUEST_ACCEPTED


def test_a_dry_run_is_unverified():
    assert P.classify_battery(None) == P.UNVERIFIED


# --- the four statuses are distinct ----------------------------------------

def test_the_four_statuses_are_mutually_distinct():
    statuses = {
        P.REQUEST_ACCEPTED,
        P.TEMPORAL_UNDERSTANDING_VERIFIED,
        P.VIDEO_UNSUPPORTED,
        P.UNVERIFIED,
    }
    assert len(statuses) == 4


def test_verified_and_unsupported_never_share_a_name():
    assert P.TEMPORAL_UNDERSTANDING_VERIFIED != P.REQUEST_ACCEPTED
    assert P.VIDEO_UNSUPPORTED != P.UNVERIFIED


# --- per-round evidence -----------------------------------------------------

def test_every_round_keeps_its_own_record():
    ev = _evidence(passed=2)
    summary = ev.public_summary()
    assert summary["rounds_total"] == 3
    assert len(summary["rounds"]) == 3
    for i, r in enumerate(summary["rounds"]):
        assert r["round"] == i
        assert "passed" in r and "basis" in r


def test_public_evidence_never_leaks_the_hidden_orders():
    """The committed report must not carry the answers to its own question.

    Checked against the parsed structure rather than raw substrings: "red" is a
    substring of "answered" and "attempted", so a naive ``in`` test both passes
    for the wrong reason and fails on innocent fields.
    """
    ev = _evidence(passed=3)
    summary = ev.public_summary()

    def keys(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from keys(v)
        elif isinstance(node, list):
            for item in node:
                yield from keys(item)

    assert "order" not in set(keys(summary))
    for r in summary["rounds"]:
        assert "order" not in r


def test_round_orders_survive_in_the_local_record_for_audit():
    """Local (uncommitted) evidence keeps the order so a human can re-check it."""
    ev = _evidence(passed=3)
    local = ev.to_dict()
    assert local["rounds"][0]["order"] == ["red", "green", "blue"]


# --- attempt accounting (the ledger must not over- or under-state) ---------

def test_expected_attempts_counts_the_battery_that_will_actually_run():
    """3 rounds + prompt control + frame control == 5, not 6.

    The TSB-372-R2 invocation computed ``rounds + 3`` = 6, so the ledger's
    pre-flight budget check rejected runs that were actually affordable and
    recorded a ``required_attempts`` the run never needed.
    """
    assert P.expected_attempts(rounds=3, include_frame_control=True) == 5
    assert P.expected_attempts(rounds=3, include_frame_control=False) == 4
    assert P.expected_attempts(rounds=1, include_frame_control=False) == 2


# --- before/after comparison ------------------------------------------------

def test_compare_detects_a_configuration_change_between_runs():
    before = {"capabilities": {"state": vc.UNSUPPORTED},
              "plan": {"model_id": "m"}, "observation": {"http_status": 400}}
    after = {"capabilities": {"state": vc.VERIFIED_NATIVE_VIDEO},
             "plan": {"model_id": "m"}, "observation": {"http_status": 200}}
    diff = P.compare_reports(before, after)
    assert diff["changed"] is True
    assert diff["before_state"] == vc.UNSUPPORTED
    assert diff["after_state"] == vc.VERIFIED_NATIVE_VIDEO
    assert "state" in diff["changed_fields"]


def test_compare_reports_no_change_when_runs_agree():
    same = {"capabilities": {"state": vc.UNSUPPORTED},
            "plan": {"model_id": "m"}, "observation": {"http_status": 400}}
    diff = P.compare_reports(same, json.loads(json.dumps(same)))
    assert diff["changed"] is False
    assert diff["changed_fields"] == []


def test_compare_flags_a_model_swap_as_an_unfair_comparison():
    """A different model means the two runs cannot be compared as one endpoint."""
    before = {"capabilities": {"state": vc.UNSUPPORTED},
              "plan": {"model_id": "model-a"}, "observation": {}}
    after = {"capabilities": {"state": vc.VERIFIED_NATIVE_VIDEO},
             "plan": {"model_id": "model-b"}, "observation": {}}
    diff = P.compare_reports(before, after)
    assert diff["comparable"] is False
    assert any("model" in w.lower() for w in diff["warnings"])


# --- report shape -----------------------------------------------------------

def test_report_carries_the_four_state_status(tmp_path):
    plan = P.plan_probe(clip=None, model_id="m", endpoint="https://h/v1", model_mode="on")
    report = P.build_report(plan=plan, outcome=P.ProbeOutcome(), executed=False)
    assert report["probe_status"] == P.UNVERIFIED
    assert report["capabilities"]["state"] == vc.UNVERIFIED


def test_verified_report_says_temporal_understanding_not_just_accepted():
    plan = P.plan_probe(clip=None, model_id="m", endpoint="https://h/v1", model_mode="on")
    ev = _evidence(passed=3)
    outcome = P.ProbeOutcome(attempted=True, http_status=200, control_http_status=200,
                             temporal_signal=True)
    report = P.build_report(plan=plan, outcome=outcome, executed=True, evidence=ev)
    assert report["probe_status"] == P.TEMPORAL_UNDERSTANDING_VERIFIED
    assert report["capabilities"]["state"] == vc.VERIFIED_NATIVE_VIDEO


# --- wiring (3.2: the producer call site must actually pass the battery) ---

def test_main_passes_the_battery_into_the_report(tmp_path, monkeypatch):
    """Dropping ``evidence`` at the call site would make the four-state status
    unreachable in production while every unit test above still passed."""
    from types import SimpleNamespace

    from app.services.model_call_ledger import ModelCallLedger
    from app.services.vision import authorization

    settings = SimpleNamespace(model_base_url="https://example.invalid/v1",
                               model_name="test", model_mode="on", model_api_key="test")
    monkeypatch.setattr(P, "get_settings", lambda: settings)
    monkeypatch.setattr(authorization, "authorize_upload", lambda **_: object())
    monkeypatch.setattr(authorization, "require_context", lambda _: None)
    monkeypatch.setattr(P, "control_probe", lambda **_: (200, "ok"))

    # The clip must live under the synthetic-dir prefix, otherwise
    # ``clip_source_is_real`` treats it as operator footage and the run takes the
    # single-shot branch instead of the randomised battery.
    clip_dir = tmp_path / f"{P.SYNTHETIC_DIR_PREFIX}test"
    clip_dir.mkdir()
    clip = clip_dir / "synthetic.mp4"
    clip.write_bytes(b"synthetic")
    monkeypatch.setattr(P, "build_synthetic_clip", lambda **_: clip)

    battery = _evidence(passed=3)
    captured: dict = {}

    def fake_multi(**kwargs):
        captured.update(kwargs)
        return battery

    monkeypatch.setattr(P, "run_multi_round_probe", fake_multi)

    out = tmp_path / "report.json"
    ledger = ModelCallLedger(tmp_path / "ledger.json")
    # The default grant allows only 2 capability probes, so a 5-attempt battery
    # needs an explicit top-up. This also exercises the corrected attempt count:
    # the old ``rounds + 3`` (=6) would have demanded one more than the battery
    # actually spends.
    ledger.grant("gate02-test", note="5-attempt battery for the wiring test",
                 caps={"capability_probe": 6})
    rc = P.main(["--execute", "--i-authorize-real-upload", "--rounds", "3",
                 "--ledger", str(ledger.path), "--json", str(out)])
    assert rc == 0
    # The battery must have been *run* (not the single-shot branch), and its
    # result must have reached the report as the four-state status.
    assert captured.get("rounds") == 3, "the randomised battery must be run"
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["probe_status"] == P.TEMPORAL_UNDERSTANDING_VERIFIED
    assert report["evidence"]["rounds_total"] == 3
    # And the budget the report claims must be the battery's real size.
    assert report["budget"]["required_attempts"] == 5


# --- deliverables: Markdown report and before/after comparison --------------

def _dry_run_report(tmp_path: Path, name: str = "r.json") -> tuple[Path, dict]:
    out = tmp_path / name
    rc = P.main(["--json", str(out), "--redact"])
    assert rc == 0
    return out, json.loads(out.read_text(encoding="utf-8"))


def test_markdown_report_is_written_and_states_the_four_state_status(tmp_path):
    out, report = _dry_run_report(tmp_path)
    md = tmp_path / "r.md"
    rc = P.main(["--json", str(out), "--markdown", str(md), "--redact"])
    assert rc == 0
    text = md.read_text(encoding="utf-8")
    assert report["probe_status"] == P.UNVERIFIED
    assert P.UNVERIFIED in text
    assert "多轮证据" in text


def test_compare_writes_the_diff_into_the_report(tmp_path):
    """``--compare-json`` must reach the written report.

    The ``before`` report is built from the **same** model/protocol this run will
    see, read from settings at test time. Hard-coding a model id here made the
    test pass on a developer machine (``backend/.env`` supplies
    ``TRAVELSB_MODEL_NAME``) and fail in CI, where that file does not exist: the
    run then reports ``(unconfigured)``, the comparison correctly flags a model
    swap as incomparable, and the assertion below failed for a good reason.
    A comparison test must not depend on the operator's local configuration.
    """
    settings = P.get_settings()
    before = tmp_path / "before.json"
    before.write_text(json.dumps({
        "probe_status": P.UNVERIFIED,
        "capabilities": {"state": vc.UNSUPPORTED},
        "plan": {
            "protocol": "video_url_data_uri",
            "model_id": settings.model_name or "(unconfigured)",
        },
        "observation": {"http_status": 400, "control_http_status": 200},
    }), encoding="utf-8")

    out = tmp_path / "after.json"
    rc = P.main(["--json", str(out), "--compare-json", str(before),
                 "--markdown", str(tmp_path / "after.md"), "--redact"])
    assert rc == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    comp = report["comparison"]
    assert comp["before_state"] == vc.UNSUPPORTED
    # Same model and protocol on both sides, so the two runs answer the same
    # question and the diff is meaningful.
    assert comp["comparable"] is True, comp["warnings"]
    assert "部署前后对照" in (tmp_path / "after.md").read_text(encoding="utf-8")


def test_compare_marks_a_different_model_as_not_comparable(tmp_path):
    """The counterpart: a genuine model swap must NOT be reported as comparable."""
    before = tmp_path / "before.json"
    before.write_text(json.dumps({
        "probe_status": P.UNVERIFIED,
        "capabilities": {"state": vc.UNSUPPORTED},
        "plan": {"protocol": "video_url_data_uri", "model_id": "some-other-model"},
        "observation": {"http_status": 400, "control_http_status": 200},
    }), encoding="utf-8")

    out = tmp_path / "after.json"
    rc = P.main(["--json", str(out), "--compare-json", str(before), "--redact"])
    assert rc == 0
    comp = json.loads(out.read_text(encoding="utf-8"))["comparison"]
    assert comp["comparable"] is False
    assert any("model" in w.lower() for w in comp["warnings"])


def test_compare_with_a_missing_file_warns_instead_of_crashing(tmp_path):
    out = tmp_path / "after.json"
    rc = P.main(["--json", str(out), "--compare-json", str(tmp_path / "nope.json"),
                 "--redact"])
    assert rc == 0, "a missing comparison file must not fail the probe itself"
    assert "comparison" not in json.loads(out.read_text(encoding="utf-8"))


# --- redaction must cover the console, not just the file -------------------

def test_redacted_console_does_not_echo_the_endpoint(tmp_path):
    """``--redact`` exists for evidence capture; the terminal is evidence too.

    Reproduced before the fix: the JSON was scrubbed but the console still
    printed ``https://<instance>.<region>.pai-eas.aliyuncs.com``, so an operator
    copying a run from the terminal (or a CI log) leaked the exact endpoint this
    flag promises to withhold.
    """
    from types import SimpleNamespace

    settings = SimpleNamespace(
        model_base_url="https://1234567890.cn-hangzhou.pai-eas.aliyuncs.com/v1",
        model_name="m", model_mode="on", model_api_key="k",
    )
    original = P.get_settings
    P.get_settings = lambda: settings
    try:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc = P.main(["--json", str(tmp_path / "o.json"), "--redact"])
        text = buffer.getvalue()
    finally:
        P.get_settings = original

    assert rc == 0
    assert "aliyuncs" not in text, f"console leaked the endpoint:\n{text}"
    assert "1234567890" not in text, "console leaked the instance id"
