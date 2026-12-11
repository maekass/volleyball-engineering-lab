"""Contact-regime profiles use counted tasks. They do not measure a region."""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ball001.adobe_handoff import EVIDENCE_LABELS
from ball001.contact_regimes import (
    CLEAR_SHARE_SHIFT,
    EVIDENCE_UNKNOWN,
    MIN_CONTACTS_FOR_DIRECTION,
    REGIONAL_HYPOTHESES,
    UNCOUNTED_TASKS,
    ContactRegime,
    CountBasis,
    DirectionStatus,
    RegionalHypothesis,
    diff_profiles,
    evaluate_hypothesis,
    hypothesis_by_id,
    largest_positive_gap,
    load_profiles,
    profile_contacts,
    profile_from_skill_tally,
    render_report,
)

ROOT = Path(__file__).resolve().parents[1]
REGIME_HEADER = (
    "label,surface,platform_pass,hand_set,attack,jump_serve,float_serve,block_touch"
)
SKILL_HEADER = "label,surface,A,B,S,R,D,E"


def _counts(**kwargs: int) -> dict[ContactRegime, int]:
    return {ContactRegime(key): value for key, value in kwargs.items()}


def test_profile_does_not_accept_a_region() -> None:
    assert "region" not in inspect.signature(profile_contacts).parameters
    assert "hypothesis" not in inspect.signature(profile_contacts).parameters


def test_catalog_stays_unknown_and_names_no_weights() -> None:
    fields = {field.name for field in RegionalHypothesis.__dataclass_fields__.values()}
    assert "weight" not in fields
    ids = [item.hypothesis_id for item in REGIONAL_HYPOTHESES]
    assert ids == [
        "midwest-platform-vs-california-hand",
        "texas-attack-serve-vs-midwest-platform",
        "pnw-block-vs-midwest",
        "northeast-entropy-vs-specialist",
        "beach-wet-vs-indoor-dry",
    ]
    for hypothesis in REGIONAL_HYPOTHESES:
        assert hypothesis.evidence == EVIDENCE_UNKNOWN
        assert hypothesis.evidence in EVIDENCE_LABELS
        assert "position mix" in hypothesis.confounders
    texas = hypothesis_by_id("texas-attack-serve-vs-midwest-platform")
    assert ContactRegime.FLOAT_SERVE not in {
        regime for regime, _sign in texas.share_shifts
    }
    assert texas.sources == ()
    assert "out_of_system_set" in {task.task_id for task in UNCOUNTED_TASKS}


def test_single_regime_loads_its_functions_and_not_wet_friction() -> None:
    profile = profile_contacts(
        "platform-only",
        _counts(platform_pass=40),
        surface="dry",
    )

    assert profile.total == 40
    assert profile.entropy_bits == 0.0
    assert profile.leading == (ContactRegime.PLATFORM_PASS,)
    assert profile.multi_regime is False
    assert profile.basis is CountBasis.REGIME_COUNT
    functions = dict(profile.function_shares)
    assert functions["dry_friction"] == pytest.approx(1.0)
    assert functions["rebound_consistency"] == pytest.approx(1.0)
    assert "wet_friction" not in functions
    assert "peak_force" not in functions
    assert dict(profile.skin_shares)["forearm"] == pytest.approx(1.0)
    assert dict(profile.skin_shares)["palm"] == 0.0
    assert dict(profile.energy_shares)["pass"] == pytest.approx(1.0)
    assert dict(profile.study_shares)["surface"] == pytest.approx(1.0)


def test_wet_surface_adds_wet_friction_without_renaming_the_sample() -> None:
    profile = profile_contacts(
        "beach-practice",
        _counts(attack=12),
        surface="wet",
    )

    assert dict(profile.function_shares)["wet_friction"] == pytest.approx(1.0)
    assert dict(profile.function_shares)["peak_force"] == pytest.approx(1.0)
    assert profile.label == "beach-practice"


def test_even_split_is_one_bit_and_multi_regime() -> None:
    profile = profile_contacts(
        "split",
        _counts(platform_pass=50, hand_set=50),
    )

    assert profile.entropy_bits == pytest.approx(1.0)
    assert profile.multi_regime is True
    assert set(profile.leading) == {
        ContactRegime.PLATFORM_PASS,
        ContactRegime.HAND_SET,
    }


def test_ten_percent_second_regime_is_not_multi_regime() -> None:
    profile = profile_contacts(
        "specialist",
        _counts(platform_pass=90, hand_set=10),
    )

    assert profile.multi_regime is False


def test_empty_count_is_explicit() -> None:
    profile = profile_contacts("empty", {})

    assert profile.total == 0
    assert profile.leading == ()
    assert profile.function_shares == ()
    assert "NO_CONTACTS_COUNTED" in render_report((profile,))


def test_negative_and_unknown_counts_are_rejected() -> None:
    with pytest.raises(ValueError, match="platform_pass"):
        profile_contacts("bad", {ContactRegime.PLATFORM_PASS: -1})
    with pytest.raises(ValueError, match="unknown contact regime"):
        profile_contacts("bad", {"slide": 3})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="surface"):
        profile_contacts("bad", _counts(attack=1), surface="sand")


def test_practice_gap_flags_the_regime_the_target_adds() -> None:
    current = profile_contacts(
        "current-log",
        _counts(platform_pass=80, hand_set=10, attack=10),
    )
    target = profile_contacts(
        "fast-tempo-target",
        _counts(platform_pass=40, hand_set=40, attack=20),
    )

    gap = largest_positive_gap(diff_profiles(current, target))

    assert gap is not None
    assert gap.regime is ContactRegime.HAND_SET
    assert gap.delta_share == pytest.approx(0.30)


def test_skill_codes_do_not_invent_a_serve_or_a_platform() -> None:
    profile = profile_from_skill_tally(
        "match-file",
        {"S": 10, "R": 10, "A": 10, "B": 5, "D": 10, "E": 10},
    )

    assert profile.basis is CountBasis.SKILL_CODE
    assert profile.total == 15
    assert profile.excluded_contacts == 40
    shares = dict(profile.shares)
    assert shares[ContactRegime.ATTACK] == pytest.approx(10 / 15)
    assert shares[ContactRegime.BLOCK_TOUCH] == pytest.approx(5 / 15)
    assert shares[ContactRegime.PLATFORM_PASS] == 0.0
    assert shares[ContactRegime.JUMP_SERVE] == 0.0
    assert shares[ContactRegime.HAND_SET] == 0.0
    unresolved = {item.code: item.count for item in profile.unresolved}
    assert unresolved == {"S": 10, "R": 10, "D": 10, "E": 10}
    text = render_report((profile,))
    assert "not imputed from a region" in text
    assert "swing_versus_tip" in text


def test_ambiguous_only_skill_tally_assigns_nothing() -> None:
    profile = profile_from_skill_tally("receptions", {"R": 25})

    assert profile.total == 0
    assert profile.excluded_contacts == 25
    assert "NO_ASSIGNED_REGIMES" in render_report((profile,))


def test_regional_direction_agrees_only_as_a_description_of_two_samples() -> None:
    midwest = profile_contacts(
        "counted-midwest",
        _counts(platform_pass=70, hand_set=10, attack=20),
    )
    california = profile_contacts(
        "counted-california",
        _counts(platform_pass=20, hand_set=60, attack=20),
    )
    hypothesis = hypothesis_by_id("midwest-platform-vs-california-hand")

    agreed = evaluate_hypothesis(hypothesis, midwest, california)
    reversed_pair = evaluate_hypothesis(hypothesis, california, midwest)

    assert agreed.status is DirectionStatus.DIRECTION_AGREES
    assert agreed.evidence == EVIDENCE_UNKNOWN
    assert "Geography was not inferred" in agreed.statement
    assert reversed_pair.status is DirectionStatus.DIRECTION_DISAGREES
    assert reversed_pair.evidence == EVIDENCE_UNKNOWN
    text = render_report((), evaluation=agreed)
    assert "Evidence: UNKNOWN" in text
    assert "position mix" in text


def test_small_samples_do_not_receive_a_direction() -> None:
    baseline = profile_contacts("short-a", _counts(platform_pass=10))
    comparison = profile_contacts("short-b", _counts(hand_set=10))
    hypothesis = hypothesis_by_id("midwest-platform-vs-california-hand")

    evaluation = evaluate_hypothesis(hypothesis, baseline, comparison)

    assert baseline.total < MIN_CONTACTS_FOR_DIRECTION
    assert evaluation.status is DirectionStatus.INSUFFICIENT_COUNTS
    assert evaluation.checks == ()
    assert evaluation.evidence == EVIDENCE_UNKNOWN


def test_shift_inside_the_display_threshold_is_not_a_clear_direction() -> None:
    baseline = profile_contacts("near-a", _counts(platform_pass=16, hand_set=16))
    comparison = profile_contacts("near-b", _counts(platform_pass=17, hand_set=15))
    hypothesis = hypothesis_by_id("midwest-platform-vs-california-hand")

    evaluation = evaluate_hypothesis(hypothesis, baseline, comparison)

    assert baseline.total >= MIN_CONTACTS_FOR_DIRECTION
    platform_delta = next(
        delta.delta_share
        for delta in diff_profiles(baseline, comparison).deltas
        if delta.regime is ContactRegime.PLATFORM_PASS
    )
    assert abs(platform_delta) < CLEAR_SHARE_SHIFT
    assert evaluation.status is DirectionStatus.NO_CLEAR_SHIFT
    assert {check.outcome for check in evaluation.checks} == {"unclear"}


def test_entropy_hypothesis_uses_bits_not_a_region_name() -> None:
    specialist = profile_contacts("one-role", _counts(platform_pass=40))
    spread = profile_contacts(
        "counted-northeast",
        _counts(platform_pass=10, hand_set=10, attack=10, block_touch=10),
    )
    hypothesis = hypothesis_by_id("northeast-entropy-vs-specialist")

    evaluation = evaluate_hypothesis(hypothesis, specialist, spread)

    assert spread.entropy_bits == pytest.approx(2.0)
    assert specialist.entropy_bits == 0.0
    assert evaluation.status is DirectionStatus.DIRECTION_AGREES
    assert evaluation.evidence == EVIDENCE_UNKNOWN
    assert evaluation.checks[0].name == "entropy"


def test_beach_hypothesis_checks_recorded_surface_only() -> None:
    indoor = profile_contacts("gym", _counts(platform_pass=40), surface="dry")
    beach = profile_contacts("sand", _counts(hand_set=40), surface="wet")
    hypothesis = hypothesis_by_id("beach-wet-vs-indoor-dry")

    matched = evaluate_hypothesis(hypothesis, indoor, beach)
    swapped = evaluate_hypothesis(hypothesis, beach, indoor)

    assert matched.status is DirectionStatus.DIRECTION_AGREES
    assert swapped.status is DirectionStatus.DIRECTION_DISAGREES
    assert "wet_friction" in dict(beach.function_shares)
    assert "wet_friction" not in dict(indoor.function_shares)
    assert matched.evidence == EVIDENCE_UNKNOWN


def test_skill_code_evaluation_says_shares_exclude_unresolved_contacts() -> None:
    baseline = profile_from_skill_tally("file-a", {"A": 40, "S": 40})
    comparison = profile_from_skill_tally("file-b", {"A": 20, "B": 20, "E": 40})
    hypothesis = hypothesis_by_id("pnw-block-vs-midwest")

    evaluation = evaluate_hypothesis(hypothesis, baseline, comparison)

    assert baseline.total == 40
    assert baseline.excluded_contacts == 40
    assert "Skill-code shares exclude unresolved" in evaluation.statement
    assert evaluation.evidence == EVIDENCE_UNKNOWN
    assert evaluation.status is DirectionStatus.DIRECTION_AGREES


def test_regime_csv_roundtrip_and_duplicate_label(tmp_path: Path) -> None:
    path = tmp_path / "counts.csv"
    path.write_text(
        REGIME_HEADER + "\ngym,dry,30,10,0,0,0,0\nsand,wet,0,20,0,0,0,0\n",
        encoding="utf-8",
    )

    gym, sand = load_profiles(path)

    assert gym.label == "gym"
    assert gym.surface == "dry"
    assert dict(gym.counts)[ContactRegime.PLATFORM_PASS] == 30
    assert sand.surface == "wet"
    assert "wet_friction" in dict(sand.function_shares)
    path.write_text(
        REGIME_HEADER + "\ngym,,1,0,0,0,0,0\ngym,,1,0,0,0,0,0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate label"):
        load_profiles(path)


def test_header_only_template_has_no_samples() -> None:
    profiles = load_profiles(ROOT / "data" / "contact_counts_template.csv")

    assert profiles == ()
    assert (
        (ROOT / "data" / "skill_code_tally_template.csv")
        .read_text(encoding="utf-8")
        .startswith(SKILL_HEADER)
    )


def test_cli_lists_hypotheses_and_reports_a_gap(tmp_path: Path) -> None:
    path = tmp_path / "counts.csv"
    path.write_text(
        REGIME_HEADER + "\n"
        "current,unspecified,80,10,10,0,0,0\n"
        "target,unspecified,40,40,20,0,0,0\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = "src"
    listed = subprocess.run(
        [sys.executable, "scripts/contact_regime_report.py", "--list-hypotheses"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    report = subprocess.run(
        [
            sys.executable,
            "scripts/contact_regime_report.py",
            str(path),
            "--diff",
            "current",
            "target",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert listed.returncode == 0
    assert "UNKNOWN" in listed.stdout
    assert "midwest-platform-vs-california-hand" in listed.stdout
    assert report.returncode == 0
    assert "Largest added regime: hand_set" in report.stdout
    assert "not a regional measurement" in report.stdout


def test_diff_refuses_a_sample_with_no_assigned_contacts() -> None:
    empty = profile_contacts("current-log", {})
    target = profile_contacts("target", _counts(hand_set=40))

    with pytest.raises(ValueError, match="current-log"):
        diff_profiles(empty, target)


def test_exact_share_boundary_uses_the_count_ratio() -> None:
    baseline = profile_contacts("baseline", _counts(platform_pass=15, hand_set=25))
    comparison = profile_contacts("comparison", _counts(platform_pass=13, hand_set=27))
    opposite = profile_contacts("opposite", _counts(platform_pass=17, hand_set=23))
    hypothesis = hypothesis_by_id("midwest-platform-vs-california-hand")

    # Binary division puts this exact 1/20 shift just under the float cutoff.
    float_delta = (13 / 40) - (15 / 40)
    assert abs(float_delta) < 0.05

    agreed = evaluate_hypothesis(hypothesis, baseline, comparison)
    disagreed = evaluate_hypothesis(hypothesis, baseline, opposite)

    assert agreed.status is DirectionStatus.DIRECTION_AGREES
    assert disagreed.status is DirectionStatus.DIRECTION_DISAGREES
    assert {check.outcome for check in agreed.checks} == {"agree"}
    assert {check.outcome for check in disagreed.checks} == {"disagree"}


def test_unspecified_surface_is_missing_not_a_contradiction() -> None:
    indoor = profile_contacts("gym", _counts(platform_pass=40))
    beach = profile_contacts("sand", _counts(hand_set=40))
    wet_gym = profile_contacts("wet-gym", _counts(platform_pass=40), surface="wet")
    hypothesis = hypothesis_by_id("beach-wet-vs-indoor-dry")

    missing = evaluate_hypothesis(hypothesis, indoor, beach)
    contradicted = evaluate_hypothesis(hypothesis, wet_gym, beach)

    assert indoor.surface == "unspecified"
    assert missing.status is DirectionStatus.NO_CLEAR_SHIFT
    assert missing.checks[0].outcome == "unclear"
    assert contradicted.status is DirectionStatus.DIRECTION_DISAGREES


def test_utf8_bom_count_sheet_loads(tmp_path: Path) -> None:
    path = tmp_path / "counts.csv"
    body = REGIME_HEADER + "\ngym,dry,30,0,0,0,0,0\n"
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))

    (gym,) = load_profiles(path)

    assert gym.label == "gym"
    assert dict(gym.counts)[ContactRegime.PLATFORM_PASS] == 30


def test_cli_refuses_a_diff_with_no_assigned_contacts(tmp_path: Path) -> None:
    path = tmp_path / "counts.csv"
    path.write_text(
        REGIME_HEADER + "\n"
        "current,unspecified,0,0,0,0,0,0\n"
        "target,unspecified,0,40,0,0,0,0\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = "src"
    result = subprocess.run(
        [
            sys.executable,
            "scripts/contact_regime_report.py",
            str(path),
            "--diff",
            "current",
            "target",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 2
    assert "current" in result.stderr
    assert "Largest added regime" not in result.stdout
