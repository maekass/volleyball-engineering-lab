"""The live posterior is a Dirichlet-multinomial over counted contacts."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from ball001.contact_posterior import (
    JEFFREYS_ALPHA,
    contrast_populations,
    load_posterior,
    log_dirichlet_multinomial,
    new_posterior,
    population_from_profile,
    posterior_alpha,
    posterior_mean,
    save_posterior,
    summarize_population,
    update_posterior,
)
from ball001.contact_regimes import (
    ContactRegime,
    profile_contacts,
    profile_from_skill_tally,
)

ROOT = Path(__file__).resolve().parents[1]
REGIME_HEADER = (
    "label,surface,platform_pass,hand_set,attack,jump_serve,float_serve,block_touch"
)


def _profile(label: str, **counts: int):
    mapped = {ContactRegime(key): value for key, value in counts.items()}
    return profile_contacts(label, mapped)


def test_posterior_mean_is_the_jeffreys_closed_form() -> None:
    profile = _profile("platform", platform_pass=40)
    population = population_from_profile(profile)
    means = dict(posterior_mean(population.counts))

    assert means[ContactRegime.PLATFORM_PASS] == pytest.approx(
        (40 + JEFFREYS_ALPHA) / (40 + 6 * JEFFREYS_ALPHA)
    )
    assert sum(means.values()) == pytest.approx(1.0)


def test_interval_contains_the_mean_and_shrinks_as_counts_grow() -> None:
    small = summarize_population(
        population_from_profile(_profile("small", platform_pass=30)), draws=400
    )
    large = summarize_population(
        population_from_profile(_profile("large", platform_pass=3000)),
        draws=400,
    )
    small_share = small.shares[0]
    large_share = large.shares[0]

    assert small_share.lower_95 < small_share.mean < small_share.upper_95
    small_width = small_share.upper_95 - small_share.lower_95
    large_width = large_share.upper_95 - large_share.lower_95
    assert large_width < small_width / 2


def test_same_seed_reproduces_the_interval() -> None:
    population = population_from_profile(_profile("gym", platform_pass=20, hand_set=20))
    first = summarize_population(population, seed=7, draws=200)
    second = summarize_population(population, seed=7, draws=200)

    assert first.shares == second.shares


def test_next_matching_session_scores_better_than_the_first() -> None:
    week = _profile("club", platform_pass=80)
    state, first = update_posterior(
        new_posterior(draws=200),
        (week,),
        identifiers=("week-1",),
    )
    _updated, second = update_posterior(
        state,
        (week,),
        identifiers=("week-2",),
    )

    assert first[0].ingested
    assert second[0].ingested
    assert second[0].predictive_log_density > first[0].predictive_log_density


def test_repeated_sheet_is_not_added_twice() -> None:
    profiles = (_profile("club", platform_pass=10, hand_set=10),)
    state, first = update_posterior(new_posterior(draws=200), profiles)
    again, second = update_posterior(state, profiles)

    assert first[0].ingested
    assert second[0].reason == "already ingested"
    assert again.population("club").assigned_contacts == 20


def test_unresolved_skill_codes_stay_out_of_the_likelihood() -> None:
    profile = profile_from_skill_tally("file", {"A": 10, "S": 30})
    population = population_from_profile(profile)

    assert population.assigned_contacts == 10
    assert dict(population.counts)[ContactRegime.JUMP_SERVE] == 0
    assert profile.excluded_contacts == 30


def test_contrast_of_separated_mixes_puts_the_mass_on_the_predicted_side() -> None:
    baseline = population_from_profile(_profile("baseline", platform_pass=200))
    comparison = population_from_profile(_profile("comparison", hand_set=200))
    contrast = contrast_populations(baseline, comparison, draws=400)
    by_regime = {delta.regime: delta for delta in contrast.deltas}

    assert contrast.evidence == "UNKNOWN"
    assert by_regime[ContactRegime.HAND_SET].probability_positive > 0.99
    assert by_regime[ContactRegime.HAND_SET].interval_excludes_zero
    assert by_regime[ContactRegime.PLATFORM_PASS].probability_negative > 0.99


def test_empty_population_is_not_a_contrast() -> None:
    empty = population_from_profile(profile_contacts("empty", {}))
    filled = population_from_profile(_profile("filled", attack=40))

    with pytest.raises(ValueError, match="empty"):
        contrast_populations(empty, filled, draws=200)
    summary = summarize_population(empty, draws=200)
    assert "PRIOR_ONLY" in summary.note


def test_state_roundtrip_keeps_the_session_ledger(tmp_path: Path) -> None:
    state, _updates = update_posterior(
        new_posterior(draws=200, seed=3),
        (_profile("club", platform_pass=12, hand_set=8),),
    )
    path = tmp_path / "posterior.json"
    save_posterior(path, state)
    loaded = load_posterior(path)
    first_text = path.read_text(encoding="utf-8")
    save_posterior(path, loaded)

    assert loaded.population("club").assigned_contacts == 20
    assert path.read_text(encoding="utf-8") == first_text
    tampered = path.read_text(encoding="utf-8").replace(
        '"platform_pass": 12', '"platform_pass": 99', 1
    )
    path.write_text(tampered, encoding="utf-8")
    with pytest.raises(ValueError, match="do not match"):
        load_posterior(path)


def test_first_session_score_matches_the_prior_predictive() -> None:
    profile = _profile("club", platform_pass=5, hand_set=5)
    _state, updates = update_posterior(new_posterior(draws=200), (profile,))
    prior_counts = tuple((regime, 0) for regime in ContactRegime)
    expected = log_dirichlet_multinomial(posterior_alpha(prior_counts), profile.counts)

    assert updates[0].predictive_log_density == pytest.approx(expected)


def test_cli_updates_a_checkpoint_once(tmp_path: Path) -> None:
    counts = tmp_path / "counts.csv"
    counts.write_text(
        REGIME_HEADER + "\nclub,dry,40,10,0,0,0,0\n",
        encoding="utf-8",
    )
    state = tmp_path / "posterior.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = "src"
    command = [
        sys.executable,
        "scripts/contact_regime_report.py",
        str(counts),
        "--state",
        str(state),
        "--update",
    ]
    first = subprocess.run(
        command, cwd=ROOT, check=False, capture_output=True, text=True, env=env
    )
    second = subprocess.run(
        command, cwd=ROOT, check=False, capture_output=True, text=True, env=env
    )

    assert first.returncode == 0
    assert "ingested" in first.stdout
    assert "not a regional measurement" in first.stdout
    assert second.returncode == 0
    assert "already ingested" in second.stdout
    assert load_posterior(state).population("club").assigned_contacts == 50
