"""Live Dirichlet-multinomial posterior for contact-regime counts.

A professional model for this data is conjugate and compositional. Each regime
has a Jeffreys prior of one half. The likelihood is the assigned counts. The
posterior is Dirichlet with alpha equal to the prior plus those counts. The
posterior mean has a closed form. A 95 percent interval is a seeded Monte Carlo
draw from that Dirichlet.

The live loop scores a new session with the Dirichlet-multinomial log density
of the posterior *before* the session is added, then adds the counts. That
score is a proper scoring rule for the next count sheet. Repeating a session
id does not add the counts twice.

The posterior summarizes the counts under the stated prior. It is not a
regional measurement, and it does not fill unresolved skill codes.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ball001.contact_regimes import (
    REGIME_ORDER,
    ContactProfile,
    ContactRegime,
    _functions_for,
)

MODEL_NAME = "dirichlet_multinomial"
PRIOR_NAME = "jeffreys"
JEFFREYS_ALPHA = 0.5
DEFAULT_DRAWS = 2000
DEFAULT_SEED = 20261210
MIN_DRAWS = 200
EVIDENCE_UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ShareInterval:
    name: str
    count: int
    mean: float
    lower_95: float
    upper_95: float


@dataclass(frozen=True)
class PopulationPosterior:
    label: str
    assigned_contacts: int
    prior: str
    surface: str
    shares: tuple[ShareInterval, ...]
    function_loads: tuple[ShareInterval, ...]
    note: str


@dataclass(frozen=True)
class RegimeDeltaInterval:
    regime: ContactRegime
    delta_mean: float
    lower_95: float
    upper_95: float
    probability_positive: float
    probability_negative: float
    interval_excludes_zero: bool


@dataclass(frozen=True)
class PosteriorContrast:
    baseline_label: str
    comparison_label: str
    draws: int
    seed: int
    deltas: tuple[RegimeDeltaInterval, ...]
    evidence: str


@dataclass(frozen=True)
class SessionUpdate:
    session_id: str
    label: str
    ingested: bool
    assigned_contacts: int
    predictive_log_density: float | None
    predictive_log_density_per_contact: float | None
    reason: str


@dataclass(frozen=True)
class StoredSession:
    session_id: str
    label: str
    surface: str
    basis: str
    counts: tuple[tuple[ContactRegime, int], ...]
    excluded_contacts: int
    assigned_contacts: int
    predictive_log_density: float
    predictive_log_density_per_contact: float | None


@dataclass(frozen=True)
class PopulationState:
    label: str
    counts: tuple[tuple[ContactRegime, int], ...]
    sessions: tuple[StoredSession, ...]

    @property
    def assigned_contacts(self) -> int:
        return sum(count for _regime, count in self.counts)


@dataclass(frozen=True)
class LivePosterior:
    populations: tuple[PopulationState, ...]
    seed: int = DEFAULT_SEED
    draws: int = DEFAULT_DRAWS
    model: str = MODEL_NAME
    prior: str = PRIOR_NAME

    def population(self, label: str) -> PopulationState | None:
        for population in self.populations:
            if population.label == label:
                return population
        return None


def _check_draws(draws: int) -> int:
    if isinstance(draws, bool) or not isinstance(draws, int) or draws < MIN_DRAWS:
        raise ValueError(f"draws must be an int >= {MIN_DRAWS}, got {draws!r}")
    return draws


def _count_map(
    counts: Mapping[ContactRegime, int],
) -> tuple[tuple[ContactRegime, int], ...]:
    completed: list[tuple[ContactRegime, int]] = []
    for regime in REGIME_ORDER:
        count = counts.get(regime, 0)
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError(f"{regime.value} count must be a nonnegative int")
        completed.append((regime, count))
    unknown = set(counts) - set(REGIME_ORDER)
    if unknown:
        names = ", ".join(sorted(str(item) for item in unknown))
        raise ValueError(f"unknown contact regime: {names}")
    return tuple(completed)


def _counts_from_profile(
    profile: ContactProfile,
) -> tuple[tuple[ContactRegime, int], ...]:
    return _count_map(dict(profile.counts))


def posterior_alpha(
    counts: Sequence[tuple[ContactRegime, int]],
) -> tuple[tuple[ContactRegime, float], ...]:
    return tuple((regime, JEFFREYS_ALPHA + count) for regime, count in counts)


def posterior_mean(
    counts: Sequence[tuple[ContactRegime, int]],
) -> tuple[tuple[ContactRegime, float], ...]:
    alpha = posterior_alpha(counts)
    total = sum(value for _regime, value in alpha)
    return tuple((regime, value / total) for regime, value in alpha)


def log_dirichlet_multinomial(
    alpha: Sequence[tuple[ContactRegime, float]],
    counts: Sequence[tuple[ContactRegime, int]],
) -> float:
    """Log probability of ``counts`` under the Dirichlet-multinomial compound."""

    alpha_values = [value for _regime, value in alpha]
    count_values = [count for _regime, count in counts]
    total_count = sum(count_values)
    alpha0 = sum(alpha_values)
    score = (
        math.lgamma(alpha0)
        - math.lgamma(alpha0 + total_count)
        + math.lgamma(total_count + 1)
    )
    for prior, count in zip(alpha_values, count_values, strict=True):
        score += (
            math.lgamma(prior + count) - math.lgamma(prior) - math.lgamma(count + 1)
        )
    return score


def _quantile(sorted_draws: Sequence[float], probability: float) -> float:
    if not sorted_draws:
        raise ValueError("cannot take a quantile of no draws")
    position = probability * (len(sorted_draws) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_draws) - 1)
    weight = position - lower
    return sorted_draws[lower] * (1.0 - weight) + sorted_draws[upper] * weight


def _dirichlet_draws(
    alpha: Sequence[float],
    *,
    draws: int,
    seed: int,
) -> list[list[float]]:
    rng = random.Random(seed)
    samples: list[list[float]] = []
    for _draw in range(draws):
        gamma = [rng.gammavariate(value, 1.0) for value in alpha]
        total = sum(gamma)
        samples.append([value / total for value in gamma])
    return samples


def _surface_for_sessions(sessions: Sequence[StoredSession]) -> str:
    surfaces = {session.surface for session in sessions}
    if not surfaces:
        return "unspecified"
    if len(surfaces) == 1:
        return next(iter(surfaces))
    return "mixed"


def summarize_population(
    population: PopulationState,
    *,
    seed: int = DEFAULT_SEED,
    draws: int = DEFAULT_DRAWS,
) -> PopulationPosterior:
    draws = _check_draws(draws)
    assigned = population.assigned_contacts
    surface = _surface_for_sessions(population.sessions)
    load_surface = (
        surface if surface in {"wet", "dry", "unspecified"} else "unspecified"
    )
    alpha = [value for _regime, value in posterior_alpha(population.counts)]
    means = [value for _regime, value in posterior_mean(population.counts)]
    samples = _dirichlet_draws(alpha, draws=draws, seed=seed)
    share_rows: list[ShareInterval] = []
    for index, (regime, count) in enumerate(population.counts):
        column = sorted(sample[index] for sample in samples)
        share_rows.append(
            ShareInterval(
                regime.value,
                count,
                means[index],
                _quantile(column, 0.025),
                _quantile(column, 0.975),
            )
        )
    function_ids: list[str] = []
    for regime, count in population.counts:
        if count == 0 and assigned > 0:
            continue
        for function_id in _functions_for(regime, load_surface):
            if function_id not in function_ids:
                function_ids.append(function_id)
    if assigned == 0:
        function_ids = []
    function_rows: list[ShareInterval] = []
    regime_index = {
        regime: index for index, (regime, _count) in enumerate(population.counts)
    }
    for function_id in function_ids:
        member_indexes = [
            regime_index[regime]
            for regime, _count in population.counts
            if function_id in _functions_for(regime, load_surface)
        ]
        load_draws = sorted(
            sum(sample[index] for index in member_indexes) for sample in samples
        )
        mean_load = sum(means[index] for index in member_indexes)
        function_rows.append(
            ShareInterval(
                function_id,
                sum(population.counts[index][1] for index in member_indexes),
                mean_load,
                _quantile(load_draws, 0.025),
                _quantile(load_draws, 0.975),
            )
        )
    if assigned == 0:
        note = "PRIOR_ONLY. No assigned contacts are in the likelihood."
    else:
        note = (
            "Posterior summary of these assigned counts under a Jeffreys prior. "
            "It is not a regional measurement."
        )
    if surface == "mixed":
        note += (
            " Sessions recorded more than one surface, so wet friction is not added."
        )
    return PopulationPosterior(
        population.label,
        assigned,
        PRIOR_NAME,
        surface,
        tuple(share_rows),
        tuple(function_rows),
        note,
    )


def contrast_populations(
    baseline: PopulationState,
    comparison: PopulationState,
    *,
    seed: int = DEFAULT_SEED,
    draws: int = DEFAULT_DRAWS,
) -> PosteriorContrast:
    """Posterior of comparison shares minus baseline shares.

    The two populations are independent. Either population with no assigned
    contacts is refused: a prior-only difference is not a result.
    """

    draws = _check_draws(draws)
    empty = [
        population.label
        for population in (baseline, comparison)
        if population.assigned_contacts == 0
    ]
    if empty:
        names = ", ".join(empty)
        raise ValueError(
            f"cannot contrast a population with no assigned contacts: {names}"
        )
    baseline_alpha = [value for _regime, value in posterior_alpha(baseline.counts)]
    comparison_alpha = [value for _regime, value in posterior_alpha(comparison.counts)]
    baseline_draws = _dirichlet_draws(baseline_alpha, draws=draws, seed=seed)
    comparison_draws = _dirichlet_draws(comparison_alpha, draws=draws, seed=seed + 1)
    deltas: list[RegimeDeltaInterval] = []
    for index, (regime, _count) in enumerate(baseline.counts):
        difference = [
            comparison_draws[draw][index] - baseline_draws[draw][index]
            for draw in range(draws)
        ]
        ordered = sorted(difference)
        positive = sum(value > 0.0 for value in difference) / draws
        negative = sum(value < 0.0 for value in difference) / draws
        lower = _quantile(ordered, 0.025)
        upper = _quantile(ordered, 0.975)
        deltas.append(
            RegimeDeltaInterval(
                regime,
                sum(difference) / draws,
                lower,
                upper,
                positive,
                negative,
                lower > 0.0 or upper < 0.0,
            )
        )
    return PosteriorContrast(
        baseline.label,
        comparison.label,
        draws,
        seed,
        tuple(deltas),
        EVIDENCE_UNKNOWN,
    )


def _content_id(profile: ContactProfile) -> str:
    payload = {
        "basis": profile.basis.value,
        "counts": {regime.value: count for regime, count in profile.counts},
        "excluded_contacts": profile.excluded_contacts,
        "label": profile.label,
        "surface": profile.surface,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def session_ids(
    profiles: Sequence[ContactProfile],
    *,
    source: str = "",
) -> tuple[str, ...]:
    """Stable ids for one count sheet.

    The id includes the source path and the row number, so running the same
    file again is a no-op and a later file with the same counts is a new
    session of the same population.
    """

    identifiers: list[str] = []
    for index, profile in enumerate(profiles):
        raw = json.dumps(
            {"row": index, "session": _content_id(profile), "source": source},
            sort_keys=True,
            separators=(",", ":"),
        )
        identifiers.append(hashlib.sha256(raw.encode("utf-8")).hexdigest())
    return tuple(identifiers)


def new_posterior(
    *,
    seed: int = DEFAULT_SEED,
    draws: int = DEFAULT_DRAWS,
) -> LivePosterior:
    return LivePosterior((), _check_seed(seed), _check_draws(draws))


def _check_seed(seed: int) -> int:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError(f"seed must be an int, got {seed!r}")
    return seed


def update_posterior(
    state: LivePosterior,
    profiles: Sequence[ContactProfile],
    *,
    identifiers: Sequence[str] | None = None,
) -> tuple[LivePosterior, tuple[SessionUpdate, ...]]:
    """Score each new session against the current posterior, then add its counts."""

    if identifiers is None:
        identifiers = session_ids(profiles, source="")
    if len(identifiers) != len(profiles):
        raise ValueError("session ids must match the profiles one for one")
    populations = {population.label: population for population in state.populations}
    updates: list[SessionUpdate] = []
    for profile, session_id in zip(profiles, identifiers, strict=True):
        current = populations.get(profile.label)
        known = set()
        if current is not None:
            known = {session.session_id for session in current.sessions}
        if session_id in known:
            updates.append(
                SessionUpdate(
                    session_id,
                    profile.label,
                    False,
                    profile.total,
                    None,
                    None,
                    "already ingested",
                )
            )
            continue
        if profile.total == 0:
            updates.append(
                SessionUpdate(
                    session_id,
                    profile.label,
                    False,
                    0,
                    None,
                    None,
                    "no assigned contacts; likelihood unchanged",
                )
            )
            continue
        counts = _counts_from_profile(profile)
        prior_counts = current.counts if current is not None else _count_map({})
        density = log_dirichlet_multinomial(posterior_alpha(prior_counts), counts)
        per_contact = density / profile.total
        added = _count_map(
            {
                regime: dict(prior_counts)[regime] + dict(counts)[regime]
                for regime in REGIME_ORDER
            }
        )
        stored = StoredSession(
            session_id,
            profile.label,
            profile.surface,
            profile.basis.value,
            counts,
            profile.excluded_contacts,
            profile.total,
            density,
            per_contact,
        )
        previous = current.sessions if current is not None else ()
        populations[profile.label] = PopulationState(
            profile.label, added, previous + (stored,)
        )
        updates.append(
            SessionUpdate(
                session_id,
                profile.label,
                True,
                profile.total,
                density,
                per_contact,
                "scored against the posterior before this session, then added",
            )
        )
    ordered = tuple(populations[label] for label in populations)
    return (
        LivePosterior(ordered, state.seed, state.draws, state.model, state.prior),
        tuple(updates),
    )


def _counts_dict(counts: Sequence[tuple[ContactRegime, int]]) -> dict[str, int]:
    return {regime.value: count for regime, count in counts}


def _counts_from_dict(
    payload: Mapping[str, int],
) -> tuple[tuple[ContactRegime, int], ...]:
    return _count_map({ContactRegime(key): value for key, value in payload.items()})


def posterior_to_dict(state: LivePosterior) -> dict[str, object]:
    populations: dict[str, object] = {}
    for population in state.populations:
        populations[population.label] = {
            "counts": _counts_dict(population.counts),
            "sessions": [
                {
                    "assigned_contacts": session.assigned_contacts,
                    "basis": session.basis,
                    "counts": _counts_dict(session.counts),
                    "excluded_contacts": session.excluded_contacts,
                    "label": session.label,
                    "predictive_log_density": session.predictive_log_density,
                    "predictive_log_density_per_contact": (
                        session.predictive_log_density_per_contact
                    ),
                    "session_id": session.session_id,
                    "surface": session.surface,
                }
                for session in population.sessions
            ],
        }
    return {
        "draws": state.draws,
        "model": state.model,
        "populations": populations,
        "prior": state.prior,
        "prior_alpha": JEFFREYS_ALPHA,
        "seed": state.seed,
    }


def posterior_from_dict(payload: Mapping[str, object]) -> LivePosterior:
    if payload.get("model") != MODEL_NAME or payload.get("prior") != PRIOR_NAME:
        raise ValueError("posterior file is not a Jeffreys Dirichlet-multinomial state")
    if payload.get("prior_alpha") != JEFFREYS_ALPHA:
        raise ValueError("posterior file uses a different prior alpha")
    seed = _check_seed(payload["seed"])  # type: ignore[arg-type]
    draws = _check_draws(payload["draws"])  # type: ignore[arg-type]
    raw_populations = payload["populations"]
    if not isinstance(raw_populations, dict):
        raise TypeError("posterior populations must be an object")
    populations: list[PopulationState] = []
    for label, raw in raw_populations.items():
        if not isinstance(raw, dict):
            raise TypeError(f"population {label} is malformed")
        counts = _counts_from_dict(raw["counts"])
        sessions: list[StoredSession] = []
        for item in raw["sessions"]:
            sessions.append(
                StoredSession(
                    str(item["session_id"]),
                    str(item["label"]),
                    str(item["surface"]),
                    str(item["basis"]),
                    _counts_from_dict(item["counts"]),
                    int(item["excluded_contacts"]),
                    int(item["assigned_contacts"]),
                    float(item["predictive_log_density"]),
                    (
                        None
                        if item["predictive_log_density_per_contact"] is None
                        else float(item["predictive_log_density_per_contact"])
                    ),
                )
            )
        ledger = _count_map({})
        for session in sessions:
            session_counts = dict(session.counts)
            ledger = _count_map(
                {
                    regime: dict(ledger)[regime] + session_counts[regime]
                    for regime in REGIME_ORDER
                }
            )
        if ledger != counts:
            raise ValueError(f"population {label} counts do not match its sessions")
        populations.append(PopulationState(str(label), counts, tuple(sessions)))
    return LivePosterior(tuple(populations), seed, draws)


def save_posterior(path: Path, state: LivePosterior) -> None:
    path.write_text(
        json.dumps(posterior_to_dict(state), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def load_posterior(path: Path) -> LivePosterior:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"{path} does not contain a posterior object")
    return posterior_from_dict(payload)


def population_from_profile(profile: ContactProfile) -> PopulationState:
    """One counted sheet as its own population, scored against the Jeffreys prior."""

    counts = _counts_from_profile(profile)
    if profile.total == 0:
        return PopulationState(profile.label, counts, ())
    density = log_dirichlet_multinomial(posterior_alpha(_count_map({})), counts)
    session = StoredSession(
        session_ids((profile,))[0],
        profile.label,
        profile.surface,
        profile.basis.value,
        counts,
        profile.excluded_contacts,
        profile.total,
        density,
        density / profile.total,
    )
    return PopulationState(profile.label, counts, (session,))


def render_posterior(summary: PopulationPosterior) -> str:
    lines = [
        f"Dirichlet-multinomial posterior: {summary.label}",
        f"Prior: {summary.prior} ({JEFFREYS_ALPHA} per regime)",
        f"Assigned contacts in the likelihood: {summary.assigned_contacts}",
        f"Surface: {summary.surface}",
        summary.note,
        "",
        f"{'Regime':<16} {'Count':>5} {'Mean':>7} {'95% interval':>20}",
    ]
    for share in summary.shares:
        lines.append(
            f"{share.name:<16} {share.count:5d} {share.mean:7.3f} "
            f"[{share.lower_95:6.3f}, {share.upper_95:6.3f}]"
        )
    if summary.function_loads:
        lines.extend(["", "Posterior mean load of ball functions"])
        for share in summary.function_loads:
            lines.append(
                f"{share.name:<24} {share.mean:7.3f} "
                f"[{share.lower_95:6.3f}, {share.upper_95:6.3f}]"
            )
    return "\n".join(lines)


def render_contrast(contrast: PosteriorContrast) -> str:
    lines = [
        f"Posterior contrast: {contrast.comparison_label} minus {contrast.baseline_label}",
        f"Draws: {contrast.draws}. Seed: {contrast.seed}.",
        (
            "The two populations are independent. Evidence for a regional reading is "
            f"{contrast.evidence}."
        ),
        "",
        f"{'Regime':<16} {'Delta':>7} {'95% interval':>20} {'P(higher)':>10}",
    ]
    for delta in contrast.deltas:
        lines.append(
            f"{delta.regime.value:<16} {delta.delta_mean:7.3f} "
            f"[{delta.lower_95:6.3f}, {delta.upper_95:6.3f}] "
            f"{delta.probability_positive:10.3f}"
        )
    return "\n".join(lines)


def render_updates(updates: Sequence[SessionUpdate]) -> str:
    lines = ["Live update"]
    if not updates:
        lines.append("NO_SESSIONS")
        return "\n".join(lines)
    for update in updates:
        if update.predictive_log_density_per_contact is None:
            score = "not scored"
        else:
            score = f"log density per contact {update.predictive_log_density_per_contact:.3f}"
        lines.append(
            f"- {update.label} {update.session_id[:12]} "
            f"{'ingested' if update.ingested else 'skipped'}: {score}. {update.reason}"
        )
    return "\n".join(lines)
