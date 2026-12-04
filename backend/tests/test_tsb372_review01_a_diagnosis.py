"""TSB-372-R2-GATE-02-REVIEW-01 — diagnosis must not over-claim.

The GATE-02-A diagnosis answers "why is video rejected?" from one recorded
observation. A review of that tool found three ways it claimed more than the
evidence supported. Each is reproduced here **as a failing test first**, then
fixed in ``diagnose_video_deployment.py``.

The common failure mode is *over-determination*: a single error string was
allowed to confirm a cause that another, equally-plausible cause could explain.
"""

from __future__ import annotations

from tools import diagnose_video_deployment as D

LIMIT_ZERO_BODY = (
    '{"error":{"message":"At most 0 video(s) may be provided in one prompt. '
    'Set `--limit-mm-per-prompt` to increase this limit. (parameter=video)"}}'
)


def _diagnose(body: str, *, status=400, control=200, attempted=True) -> dict:
    return D.diagnose(
        observation={
            "attempted": attempted,
            "http_status": status,
            "control_http_status": control,
            "response_excerpt": body,
        },
        model_id="m",
    )


def _verdict(report: dict, cause: str) -> str:
    return next(c["verdict"] for c in report["causes"] if c["cause"] == cause)


# ---------------------------------------------------------------------------
# BUG A-1: a quota verdict was allowed without a control request at all
# ---------------------------------------------------------------------------

def test_a_quota_verdict_requires_that_the_control_actually_ran():
    """Task book A.4: a missing control is not a passing control.

    Reproduced before the fix: with ``control_http_status=None`` the quota cause
    came back CONFIRMED, even though nothing established that the endpoint was
    healthy -- a dead gateway that answers every request with the same cached
    error would have looked identical.
    """
    report = _diagnose(LIMIT_ZERO_BODY, control=None)
    assert _verdict(report, D.CAUSE_SERVER_VIDEO_QUOTA) == D.CAUSE_UNVERIFIED
    assert report["primary_cause"] != D.CAUSE_SERVER_VIDEO_QUOTA
    assert report["diagnosis_status"] == D.DIAGNOSIS_INCONCLUSIVE


def test_a_quota_verdict_is_confirmed_when_the_control_succeeded():
    """The control *did* run and succeeded -- the quota reading is usable."""
    report = _diagnose(LIMIT_ZERO_BODY, control=200)
    assert _verdict(report, D.CAUSE_SERVER_VIDEO_QUOTA) == D.CAUSE_CONFIRMED
    assert report["primary_cause"] == D.CAUSE_SERVER_VIDEO_QUOTA


def test_a_failed_control_also_blocks_the_quota_verdict():
    report = _diagnose(LIMIT_ZERO_BODY, control=503)
    assert _verdict(report, D.CAUSE_SERVER_VIDEO_QUOTA) != D.CAUSE_CONFIRMED


# ---------------------------------------------------------------------------
# BUG A-2: one error string confirmed two contradictory causes at once
# ---------------------------------------------------------------------------

def test_a_model_support_rejection_does_not_also_confirm_a_format_problem():
    """Reproduced before the fix: the body says the *model* lacks video, yet
    ``request_format`` was CONFIRMED too, because the text also contained
    ``parameter=``. Two confirmed causes with different remedies is a report the
    operator cannot act on.
    """
    body = '{"error":{"message":"This model does not support video input (parameter=video)"}}'
    report = _diagnose(body)
    assert _verdict(report, D.CAUSE_MODEL_LACKS_VIDEO) == D.CAUSE_CONFIRMED
    assert _verdict(report, D.CAUSE_REQUEST_FORMAT) != D.CAUSE_CONFIRMED


def test_only_one_capability_cause_is_confirmed_for_one_observation():
    """At most one of quota/model/protocol/codec/format is the blocker."""
    for body in (
        LIMIT_ZERO_BODY,
        '{"error":{"message":"This model does not support video input"}}',
        '{"error":{"message":"Unknown content part type: \'video_url\'"}}',
        '{"error":{"message":"Request body too large"}}',
    ):
        report = _diagnose(body)
        confirmed = [c["cause"] for c in report["causes"]
                     if c["verdict"] == D.CAUSE_CONFIRMED
                     and c["cause"] != D.CAUSE_AUTH_ROUTING]
        assert len(confirmed) <= 1, (body, confirmed)


# ---------------------------------------------------------------------------
# BUG A-3: an incidental keyword confirmed a cause
# ---------------------------------------------------------------------------

def test_an_incidental_codec_word_does_not_confirm_a_codec_problem():
    """Reproduced before the fix: any body containing "codec" was read as a codec
    rejection, so "internal codec service timeout" -- an infrastructure fault --
    was reported as a transcoding remedy.
    """
    report = _diagnose('{"error":{"message":"internal codec service timeout"}}')
    assert _verdict(report, D.CAUSE_CODEC_CONTAINER) != D.CAUSE_CONFIRMED


def test_a_real_codec_rejection_is_still_recognised():
    report = _diagnose(
        '{"error":{"message":"Could not decode video: unsupported codec"}}')
    assert _verdict(report, D.CAUSE_CODEC_CONTAINER) == D.CAUSE_CONFIRMED


def test_http_415_still_confirms_a_media_type_rejection():
    report = _diagnose("", status=415)
    assert _verdict(report, D.CAUSE_CODEC_CONTAINER) == D.CAUSE_CONFIRMED


# ---------------------------------------------------------------------------
# The three-way boundary the task book calls out explicitly
# ---------------------------------------------------------------------------

def test_quota_and_model_support_are_never_both_confirmed():
    report = _diagnose(LIMIT_ZERO_BODY)
    assert _verdict(report, D.CAUSE_SERVER_VIDEO_QUOTA) == D.CAUSE_CONFIRMED
    assert _verdict(report, D.CAUSE_MODEL_LACKS_VIDEO) != D.CAUSE_CONFIRMED


def test_quota_and_protocol_are_never_both_confirmed():
    report = _diagnose(LIMIT_ZERO_BODY)
    assert _verdict(report, D.CAUSE_API_PROTOCOL) != D.CAUSE_CONFIRMED


def test_video_in_the_body_alone_does_not_rule_out_a_format_problem():
    """Task book: "cannot conclude every other cause is excluded just because the
    error mentions video". An unrecognised 400 must leave format UNVERIFIED.
    """
    report = _diagnose('{"error":{"message":"bad request involving video somehow"}}')
    assert _verdict(report, D.CAUSE_REQUEST_FORMAT) == D.CAUSE_UNVERIFIED
    assert report["primary_cause"] == ""


# ---------------------------------------------------------------------------
# Verdict vocabulary must stay distinguishable in the report
# ---------------------------------------------------------------------------

def test_the_report_separates_observed_confirmed_ruled_out_and_unknown():
    report = _diagnose(LIMIT_ZERO_BODY)
    verdicts = {c["cause"]: c["verdict"] for c in report["causes"]}
    # All four vocabularies coexist in one report, each on a different cause.
    assert D.CAUSE_CONFIRMED in verdicts.values()
    assert D.CAUSE_RULED_OUT in verdicts.values()
    assert D.CAUSE_NOT_APPLICABLE in verdicts.values()


def test_unknown_is_the_default_when_nothing_was_attempted():
    report = D.diagnose(observation={"attempted": False}, model_id="m")
    assert all(c["verdict"] in (D.CAUSE_UNVERIFIED, D.CAUSE_NOT_APPLICABLE)
               for c in report["causes"])
    assert report["primary_cause"] == ""


# ---------------------------------------------------------------------------
# BUG A-4: a Notepad-saved observation file was rejected outright
# ---------------------------------------------------------------------------

def test_an_observation_file_with_a_utf8_bom_is_accepted(tmp_path):
    """Reproduced before the fix: Windows Notepad writes a UTF-8 BOM by default,
    and ``read_text(encoding="utf-8")`` refuses it with "Unexpected UTF-8 BOM".
    A routine file on this platform must not read as a malformed one.
    """
    payload = (
        b'{"http_status":400,"control_http_status":200,"attempted":true,'
        b'"response_excerpt":"At most 0 video(s) may be provided in one prompt"}'
    )
    obs = tmp_path / "obs.json"
    obs.write_bytes(b"\xef\xbb\xbf" + payload)
    out = tmp_path / "o.json"
    assert D.main(["--observation", str(obs), "--json", str(out)]) == 0
    assert D.load_observation(obs)["http_status"] == 400


def test_a_bom_free_file_still_loads(tmp_path):
    """The BOM fix must not change behaviour for ordinary files."""
    obs = tmp_path / "obs.json"
    obs.write_text('{"http_status": 500}', encoding="utf-8")
    assert D.load_observation(obs) == {"http_status": 500}


# ---------------------------------------------------------------------------
# Redaction must reach every output channel (task book A.7)
# ---------------------------------------------------------------------------

def test_redaction_covers_console_json_and_markdown(tmp_path, capsys):
    """A host or key leaking through *any* channel is an incident."""
    obs = tmp_path / "obs.json"
    obs.write_text(
        '{"http_status":400,"control_http_status":200,"attempted":true,'
        '"response_excerpt":"reached https://abc123.cn-hangzhou.pai-eas.aliyuncs.com/v1 '
        'secret=sk-abcdefgh12345678"}',
        encoding="utf-8",
    )
    out_json = tmp_path / "o.json"
    out_md = tmp_path / "o.md"
    assert D.main(["--observation", str(obs), "--json", str(out_json),
                   "--markdown", str(out_md), "--redact"]) == 0

    console = capsys.readouterr().out
    for name, text in (
        ("console", console),
        ("json", out_json.read_text(encoding="utf-8")),
        ("markdown", out_md.read_text(encoding="utf-8")),
    ):
        assert "aliyuncs" not in text, f"{name} leaked the endpoint"
        assert "sk-abcdefgh" not in text, f"{name} leaked the key"
