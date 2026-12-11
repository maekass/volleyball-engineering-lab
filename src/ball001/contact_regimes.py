"""Count volleyball contacts by regime and report which ball functions they load.

The model is the counts. A sample is a vector of nonnegative integers over six
regimes. Shares exist only when the assigned total is positive, and they are
the count divided by that total. A diff is the difference of two such share
vectors. A ball function's load is the sum of shares for the regimes that
stress it. A regional hypothesis is a predicted sign on that difference. It is
not a parameter, not a prior, and not a way to fill in a missing contact. Its
evidence label stays UNKNOWN.

Serve, reception, dig, and set codes do not enter the counts. Geography is
never read out of a label. Display thresholds are not a statistical test.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from pathlib import Path

EVIDENCE_UNKNOWN = "UNKNOWN"
MIN_CONTACTS_FOR_DIRECTION = 30
CLEAR_SHARE_SHIFT_EXACT = Fraction(1, 20)
CLEAR_SHARE_SHIFT = float(CLEAR_SHARE_SHIFT_EXACT)
CLEAR_ENTROPY_SHIFT_BITS = 0.15
MULTI_REGIME_SHARE = 0.15

CONFOUNDERS: tuple[str, ...] = (
    "position mix",
    "height",
    "club density",
    "age of specialization",
    "beach access",
    "competition volume",
)

SURFACES: tuple[str, ...] = ("dry", "wet", "unspecified")
SKIN_ORDER: tuple[str, ...] = ("forearm", "palm", "hand", "fingers")
ENERGY_ORDER: tuple[str, ...] = ("pass", "set", "attack", "serve", "block")


class ContactRegime(StrEnum):
    PLATFORM_PASS = "platform_pass"
    HAND_SET = "hand_set"
    ATTACK = "attack"
    JUMP_SERVE = "jump_serve"
    FLOAT_SERVE = "float_serve"
    BLOCK_TOUCH = "block_touch"


class CountBasis(StrEnum):
    REGIME_COUNT = "regime_count"
    SKILL_CODE = "skill_code"


class DirectionStatus(StrEnum):
    INSUFFICIENT_COUNTS = "INSUFFICIENT_COUNTS"
    DIRECTION_AGREES = "DIRECTION_AGREES"
    DIRECTION_DISAGREES = "DIRECTION_DISAGREES"
    NO_CLEAR_SHIFT = "NO_CLEAR_SHIFT"


REGIME_ORDER: tuple[ContactRegime, ...] = tuple(ContactRegime)


@dataclass(frozen=True)
class FunctionSpec:
    function_id: str
    label: str
    studies: tuple[str, ...]


@dataclass(frozen=True)
class RegimeSpec:
    regime: ContactRegime
    task: str
    functions: tuple[str, ...]
    skin_site: str
    energy_class: str


@dataclass(frozen=True)
class UncountedTask:
    task_id: str
    reason: str


@dataclass(frozen=True)
class AssignedSkillCode:
    code: str
    skill: str
    regime: ContactRegime
    limitation: str


@dataclass(frozen=True)
class SkillAmbiguity:
    code: str
    skill: str
    candidate_regimes: tuple[ContactRegime, ...]
    reason: str


@dataclass(frozen=True)
class UnresolvedContacts:
    code: str
    skill: str
    count: int
    candidate_regimes: tuple[ContactRegime, ...]
    reason: str


@dataclass(frozen=True)
class RegionalHypothesis:
    hypothesis_id: str
    stated_tendency: str
    baseline_role: str
    comparison_role: str
    share_shifts: tuple[tuple[ContactRegime, int], ...]
    entropy_shift: int
    surface_pair: tuple[str, str] | None
    sources: tuple[str, ...]
    confounders: tuple[str, ...]
    evidence: str = EVIDENCE_UNKNOWN


@dataclass(frozen=True)
class ContactProfile:
    label: str
    surface: str
    basis: CountBasis
    counts: tuple[tuple[ContactRegime, int], ...]
    total: int
    excluded_contacts: int
    shares: tuple[tuple[ContactRegime, float], ...]
    entropy_bits: float
    leading: tuple[ContactRegime, ...]
    multi_regime: bool
    function_shares: tuple[tuple[str, float], ...]
    study_shares: tuple[tuple[str, float], ...]
    skin_shares: tuple[tuple[str, float], ...]
    energy_shares: tuple[tuple[str, float], ...]
    unresolved: tuple[UnresolvedContacts, ...]
    assignment_notes: tuple[str, ...]


@dataclass(frozen=True)
class RegimeDelta:
    regime: ContactRegime
    baseline_share: float
    comparison_share: float
    delta_share: float


@dataclass(frozen=True)
class ProfileDiff:
    baseline_label: str
    comparison_label: str
    deltas: tuple[RegimeDelta, ...]
    entropy_delta_bits: float
    baseline_surface: str
    comparison_surface: str


@dataclass(frozen=True)
class ShiftCheck:
    name: str
    predicted: str
    observed: str
    outcome: str


@dataclass(frozen=True)
class HypothesisEvaluation:
    hypothesis_id: str
    evidence: str
    baseline_label: str
    comparison_label: str
    status: DirectionStatus
    checks: tuple[ShiftCheck, ...]
    statement: str


FUNCTIONS: dict[str, FunctionSpec] = {
    "dry_friction": FunctionSpec(
        "dry_friction",
        "Dry friction",
        ("surface", "player_contact"),
    ),
    "rebound_consistency": FunctionSpec(
        "rebound_consistency",
        "Rebound consistency",
        ("impact", "player_contact"),
    ),
    "contact_duration": FunctionSpec(
        "contact_duration",
        "Contact duration",
        ("impact", "player_contact"),
    ),
    "compliance": FunctionSpec(
        "compliance",
        "Compliance",
        ("impact", "player_contact"),
    ),
    "release_consistency": FunctionSpec(
        "release_consistency",
        "Release consistency",
        ("player_contact",),
    ),
    "spin": FunctionSpec(
        "spin",
        "Spin",
        ("player_contact", "aerodynamics"),
    ),
    "peak_force": FunctionSpec(
        "peak_force",
        "Peak force",
        ("impact",),
    ),
    "impulse": FunctionSpec(
        "impulse",
        "Impulse",
        ("impact",),
    ),
    "energy_return": FunctionSpec(
        "energy_return",
        "Energy return",
        ("impact", "durability"),
    ),
    "drag_wake": FunctionSpec(
        "drag_wake",
        "Drag and wake",
        ("aerodynamics",),
    ),
    "trajectory_consistency": FunctionSpec(
        "trajectory_consistency",
        "Trajectory consistency",
        ("aerodynamics", "player_contact"),
    ),
    "seam_orientation": FunctionSpec(
        "seam_orientation",
        "Seam orientation",
        ("aerodynamics",),
    ),
    "tangential_friction": FunctionSpec(
        "tangential_friction",
        "Tangential friction",
        ("surface", "player_contact"),
    ),
    "deflection": FunctionSpec(
        "deflection",
        "Deflection",
        ("impact", "player_contact"),
    ),
    "wet_friction": FunctionSpec(
        "wet_friction",
        "Wet friction",
        ("surface", "player_contact"),
    ),
}

REGIMES: dict[ContactRegime, RegimeSpec] = {
    ContactRegime.PLATFORM_PASS: RegimeSpec(
        ContactRegime.PLATFORM_PASS,
        "Forearm pass",
        ("dry_friction", "rebound_consistency", "contact_duration"),
        "forearm",
        "pass",
    ),
    ContactRegime.HAND_SET: RegimeSpec(
        ContactRegime.HAND_SET,
        "Hand set",
        ("contact_duration", "compliance", "release_consistency", "spin"),
        "palm",
        "set",
    ),
    ContactRegime.ATTACK: RegimeSpec(
        ContactRegime.ATTACK,
        "Attack",
        ("peak_force", "impulse", "energy_return", "spin"),
        "hand",
        "attack",
    ),
    ContactRegime.JUMP_SERVE: RegimeSpec(
        ContactRegime.JUMP_SERVE,
        "Jump serve",
        ("peak_force", "impulse", "spin", "drag_wake"),
        "hand",
        "serve",
    ),
    ContactRegime.FLOAT_SERVE: RegimeSpec(
        ContactRegime.FLOAT_SERVE,
        "Float serve",
        ("drag_wake", "trajectory_consistency", "seam_orientation"),
        "hand",
        "serve",
    ),
    ContactRegime.BLOCK_TOUCH: RegimeSpec(
        ContactRegime.BLOCK_TOUCH,
        "Block touch",
        ("tangential_friction", "deflection", "contact_duration"),
        "fingers",
        "block",
    ),
}

UNCOUNTED_TASKS: tuple[UncountedTask, ...] = (
    UncountedTask(
        "out_of_system_set",
        "In-system versus out-of-system is a rally state. A hand-set count does not record it.",
    ),
    UncountedTask(
        "swing_versus_tip",
        "An attack count does not separate a full swing from a tip or roll shot.",
    ),
)

ASSIGNED_SKILL_CODES: dict[str, AssignedSkillCode] = {
    "A": AssignedSkillCode(
        "A",
        "attack",
        ContactRegime.ATTACK,
        "An attack code is counted as attack. It does not separate a swing from a tip.",
    ),
    "B": AssignedSkillCode(
        "B",
        "block",
        ContactRegime.BLOCK_TOUCH,
        "A block code is counted as block touch. It does not separate a stuff from a deflection.",
    ),
}

SKILL_AMBIGUITIES: dict[str, SkillAmbiguity] = {
    "S": SkillAmbiguity(
        "S",
        "serve",
        (ContactRegime.JUMP_SERVE, ContactRegime.FLOAT_SERVE),
        "A serve code does not record jump versus float.",
    ),
    "R": SkillAmbiguity(
        "R",
        "reception",
        (ContactRegime.PLATFORM_PASS, ContactRegime.HAND_SET),
        "A reception code does not record platform versus overhead.",
    ),
    "D": SkillAmbiguity(
        "D",
        "dig",
        (ContactRegime.PLATFORM_PASS, ContactRegime.HAND_SET),
        "A dig code does not record platform versus hand.",
    ),
    "E": SkillAmbiguity(
        "E",
        "set",
        (ContactRegime.HAND_SET, ContactRegime.PLATFORM_PASS),
        "A set code does not record a hand set versus a bump set.",
    ),
}

REGIME_CSV_COLUMNS: tuple[str, ...] = (
    "label",
    "surface",
    *(regime.value for regime in REGIME_ORDER),
)
SKILL_CSV_COLUMNS: tuple[str, ...] = (
    "label",
    "surface",
    *ASSIGNED_SKILL_CODES.keys(),
    *SKILL_AMBIGUITIES.keys(),
)


def _hypothesis(
    hypothesis_id: str,
    stated_tendency: str,
    baseline_role: str,
    comparison_role: str,
    share_shifts: tuple[tuple[ContactRegime, int], ...],
    entropy_shift: int,
    surface_pair: tuple[str, str] | None,
    sources: tuple[str, ...],
) -> RegionalHypothesis:
    return RegionalHypothesis(
        hypothesis_id=hypothesis_id,
        stated_tendency=stated_tendency,
        baseline_role=baseline_role,
        comparison_role=comparison_role,
        share_shifts=share_shifts,
        entropy_shift=entropy_shift,
        surface_pair=surface_pair,
        sources=sources,
        confounders=CONFOUNDERS,
        evidence=EVIDENCE_UNKNOWN,
    )


REGIONAL_HYPOTHESES: tuple[RegionalHypothesis, ...] = (
    _hypothesis(
        "midwest-platform-vs-california-hand",
        (
            "A Midwest-labeled sample is predicted to show a higher platform-pass "
            "share, and a California/Hawaii-labeled sample a higher hand-set share, "
            "than the other. The cited pages and videos are what those programs say "
            "they teach. They are not counts of either share."
        ),
        "Midwest-labeled sample",
        "California/Hawaii-labeled sample",
        (
            (ContactRegime.PLATFORM_PASS, -1),
            (ContactRegime.HAND_SET, 1),
        ),
        0,
        None,
        (
            "https://munciana.com/",
            "https://indianaelitevolleyball.com/training/",
            "https://www.youtube.com/watch?v=QzHWyGDTMe4",
            "https://www.youtube.com/watch?v=NECCL0BVJF4",
            "https://www.youtube.com/watch?v=dNYajUcQtNE",
        ),
    ),
    _hypothesis(
        "texas-attack-serve-vs-midwest-platform",
        (
            "A Texas/South-labeled sample is predicted to show higher attack and "
            "jump-serve shares, and a lower platform-pass share, than a "
            "Midwest-labeled sample. Aggressive serving in the tendency is not "
            "split into jump and float, so float serve is not a predicted shift. "
            "No source URL was supplied with this tendency."
        ),
        "Midwest-labeled sample",
        "Texas/South-labeled sample",
        (
            (ContactRegime.ATTACK, 1),
            (ContactRegime.JUMP_SERVE, 1),
            (ContactRegime.PLATFORM_PASS, -1),
        ),
        0,
        None,
        (),
    ),
    _hypothesis(
        "pnw-block-vs-midwest",
        (
            "A Pacific Northwest or Mountain West-labeled sample is predicted to "
            "show a higher block-touch share than a Midwest-labeled sample. No "
            "source URL was supplied with this tendency."
        ),
        "Midwest-labeled sample",
        "Pacific Northwest/Mountain West-labeled sample",
        ((ContactRegime.BLOCK_TOUCH, 1),),
        0,
        None,
        (),
    ),
    _hypothesis(
        "northeast-entropy-vs-specialist",
        (
            "A Northeast/Mid-Atlantic-labeled sample is predicted to spread across "
            "more contact regimes than a single-role specialist sample. No source "
            "URL was supplied with this tendency."
        ),
        "single-role specialist sample",
        "Northeast/Mid-Atlantic-labeled sample",
        (),
        1,
        None,
        (),
    ),
    _hypothesis(
        "beach-wet-vs-indoor-dry",
        (
            "A beach-labeled sample is predicted to be recorded wet, and an "
            "indoor-labeled sample dry. Wet friction is added because the surface "
            "was recorded wet, not because of a region name. The video is a "
            "citation of the crossover claim, not a friction measurement."
        ),
        "indoor-labeled sample",
        "beach-labeled sample",
        (),
        0,
        ("dry", "wet"),
        ("https://www.youtube.com/watch?v=dNYajUcQtNE",),
    ),
)


def _validate_catalog() -> None:
    seen: set[str] = set()
    for hypothesis in REGIONAL_HYPOTHESES:
        if hypothesis.hypothesis_id in seen:
            raise RuntimeError(f"duplicate hypothesis {hypothesis.hypothesis_id}")
        seen.add(hypothesis.hypothesis_id)
        if hypothesis.evidence != EVIDENCE_UNKNOWN:
            raise RuntimeError(
                f"{hypothesis.hypothesis_id} evidence must stay {EVIDENCE_UNKNOWN}"
            )
        if hypothesis.entropy_shift not in (-1, 0, 1):
            raise RuntimeError(f"{hypothesis.hypothesis_id} has a bad entropy sign")
        predicts_nothing = (
            not hypothesis.share_shifts
            and hypothesis.entropy_shift == 0
            and hypothesis.surface_pair is None
        )
        if predicts_nothing:
            raise RuntimeError(f"{hypothesis.hypothesis_id} predicts nothing")
        for regime, sign in hypothesis.share_shifts:
            if regime not in REGIMES or sign not in (-1, 1):
                raise RuntimeError(f"{hypothesis.hypothesis_id} has a bad share shift")
        if hypothesis.surface_pair is not None:
            baseline_surface, comparison_surface = hypothesis.surface_pair
            if baseline_surface not in SURFACES or comparison_surface not in SURFACES:
                raise RuntimeError(f"{hypothesis.hypothesis_id} has a bad surface pair")
        if hypothesis.confounders != CONFOUNDERS:
            raise RuntimeError(f"{hypothesis.hypothesis_id} dropped a confounder")
    for function_id in FUNCTIONS:
        if function_id == "wet_friction":
            continue
        if not any(function_id in spec.functions for spec in REGIMES.values()):
            raise RuntimeError(f"{function_id} is not used by a regime")
    for spec in REGIMES.values():
        for function_id in spec.functions:
            if function_id not in FUNCTIONS:
                raise RuntimeError(f"{spec.regime} names an unknown function")
        if spec.skin_site not in SKIN_ORDER or spec.energy_class not in ENERGY_ORDER:
            raise RuntimeError(f"{spec.regime} has an unknown site or energy class")


_validate_catalog()


def hypothesis_by_id(hypothesis_id: str) -> RegionalHypothesis:
    for hypothesis in REGIONAL_HYPOTHESES:
        if hypothesis.hypothesis_id == hypothesis_id:
            return hypothesis
    known = ", ".join(item.hypothesis_id for item in REGIONAL_HYPOTHESES)
    raise KeyError(f"unknown hypothesis {hypothesis_id!r}. Known ids: {known}")


def _check_surface(surface: str) -> str:
    cleaned = surface.strip().lower()
    if cleaned == "":
        return "unspecified"
    if cleaned not in SURFACES:
        allowed = ", ".join(SURFACES)
        raise ValueError(f"surface must be one of {allowed}, got {surface!r}")
    return cleaned


def _complete_counts(
    counts: Mapping[ContactRegime, int],
) -> tuple[tuple[ContactRegime, int], ...]:
    completed: list[tuple[ContactRegime, int]] = []
    for regime in REGIME_ORDER:
        count = counts.get(regime, 0)
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f"{regime.value} count must be an int, got {count!r}")
        if count < 0:
            raise ValueError(f"{regime.value} count must be >= 0, got {count}")
        completed.append((regime, count))
    unknown = set(counts) - set(REGIME_ORDER)
    if unknown:
        names = ", ".join(sorted(str(item) for item in unknown))
        raise ValueError(f"unknown contact regime: {names}")
    return tuple(completed)


def _share_rows(
    counts: Sequence[tuple[ContactRegime, int]],
    total: int,
) -> tuple[tuple[ContactRegime, float], ...]:
    if total == 0:
        return tuple((regime, 0.0) for regime, _count in counts)
    return tuple((regime, count / total) for regime, count in counts)


def _entropy(shares: Sequence[tuple[ContactRegime, float]]) -> float:
    bits = 0.0
    for _regime, share in shares:
        if share > 0.0:
            bits -= share * math.log2(share)
    return bits


def _functions_for(regime: ContactRegime, surface: str) -> tuple[str, ...]:
    function_ids = list(REGIMES[regime].functions)
    if surface == "wet":
        function_ids.append("wet_friction")
    return tuple(function_ids)


def _grouped_shares(
    counts: Sequence[tuple[ContactRegime, int]],
    shares: Sequence[tuple[ContactRegime, float]],
    surface: str,
    *,
    key_of: str,
) -> tuple[tuple[str, float], ...]:
    """Sum regime share once per key.

    ``key_of`` is ``function``, ``study``, ``skin``, or ``energy``.
    A regime with two functions in one study contributes its share once.
    """

    share_by_regime = dict(shares)
    totals: dict[str, float] = {}
    for regime, count in counts:
        if count == 0:
            continue
        share = share_by_regime[regime]
        if key_of == "function":
            keys = _functions_for(regime, surface)
        elif key_of == "study":
            keys = tuple(
                dict.fromkeys(
                    study
                    for function_id in _functions_for(regime, surface)
                    for study in FUNCTIONS[function_id].studies
                )
            )
        elif key_of == "skin":
            keys = (REGIMES[regime].skin_site,)
        elif key_of == "energy":
            keys = (REGIMES[regime].energy_class,)
        else:
            raise ValueError(key_of)
        for key in keys:
            totals[key] = totals.get(key, 0.0) + share
    if key_of == "skin":
        return tuple((site, totals.get(site, 0.0)) for site in SKIN_ORDER)
    if key_of == "energy":
        return tuple((energy, totals.get(energy, 0.0)) for energy in ENERGY_ORDER)
    ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return tuple(ranked)


def _build_profile(
    label: str,
    surface: str,
    basis: CountBasis,
    counts: tuple[tuple[ContactRegime, int], ...],
    excluded_contacts: int,
    unresolved: tuple[UnresolvedContacts, ...],
    assignment_notes: tuple[str, ...],
) -> ContactProfile:
    if not label.strip():
        raise ValueError("label must not be blank")
    total = sum(count for _regime, count in counts)
    shares = _share_rows(counts, total)
    if total == 0:
        leading: tuple[ContactRegime, ...] = ()
        multi_regime = False
        function_shares: tuple[tuple[str, float], ...] = ()
        study_shares: tuple[tuple[str, float], ...] = ()
        skin_shares: tuple[tuple[str, float], ...] = ()
        energy_shares: tuple[tuple[str, float], ...] = ()
    else:
        max_count = max(count for _regime, count in counts)
        leading = tuple(regime for regime, count in counts if count == max_count)
        multi_regime = (
            sum(share >= MULTI_REGIME_SHARE for _regime, share in shares) >= 2
        )
        function_shares = _grouped_shares(counts, shares, surface, key_of="function")
        study_shares = _grouped_shares(counts, shares, surface, key_of="study")
        skin_shares = _grouped_shares(counts, shares, surface, key_of="skin")
        energy_shares = _grouped_shares(counts, shares, surface, key_of="energy")
    return ContactProfile(
        label=label.strip(),
        surface=surface,
        basis=basis,
        counts=counts,
        total=total,
        excluded_contacts=excluded_contacts,
        shares=shares,
        entropy_bits=_entropy(shares),
        leading=leading,
        multi_regime=multi_regime,
        function_shares=function_shares,
        study_shares=study_shares,
        skin_shares=skin_shares,
        energy_shares=energy_shares,
        unresolved=unresolved,
        assignment_notes=assignment_notes,
    )


def profile_contacts(
    label: str,
    counts: Mapping[ContactRegime, int],
    *,
    surface: str = "unspecified",
) -> ContactProfile:
    """Profile contacts that were counted directly by regime."""

    completed = _complete_counts(counts)
    return _build_profile(
        label,
        _check_surface(surface),
        CountBasis.REGIME_COUNT,
        completed,
        0,
        (),
        ("Counts were entered by contact regime.",),
    )


def profile_from_skill_tally(
    label: str,
    tally: Mapping[str, int],
    *,
    surface: str = "unspecified",
) -> ContactProfile:
    """Assign attack and block codes. Leave serve, reception, dig, and set unresolved.

    Shares use assigned contacts only. Unresolved contacts are excluded and are
    not imputed from a regional hypothesis.
    """

    assigned: dict[ContactRegime, int] = {}
    unresolved: list[UnresolvedContacts] = []
    notes: list[str] = []
    excluded = 0
    for raw_code, count in tally.items():
        code = raw_code.strip().upper()
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f"{raw_code} count must be an int, got {count!r}")
        if count < 0:
            raise ValueError(f"{raw_code} count must be >= 0, got {count}")
        if count == 0:
            continue
        if code in ASSIGNED_SKILL_CODES:
            spec = ASSIGNED_SKILL_CODES[code]
            assigned[spec.regime] = assigned.get(spec.regime, 0) + count
            notes.append(spec.limitation)
        elif code in SKILL_AMBIGUITIES:
            ambiguity = SKILL_AMBIGUITIES[code]
            excluded += count
            unresolved.append(
                UnresolvedContacts(
                    ambiguity.code,
                    ambiguity.skill,
                    count,
                    ambiguity.candidate_regimes,
                    ambiguity.reason,
                )
            )
        else:
            raise ValueError(
                f"unknown skill code {raw_code!r}. Known codes: A, B, S, R, D, E."
            )
    unresolved_sorted = tuple(sorted(unresolved, key=lambda item: item.code))
    return _build_profile(
        label,
        _check_surface(surface),
        CountBasis.SKILL_CODE,
        _complete_counts(assigned),
        excluded,
        unresolved_sorted,
        tuple(dict.fromkeys(notes)),
    )


def diff_profiles(baseline: ContactProfile, comparison: ContactProfile) -> ProfileDiff:
    """Share delta is comparison minus baseline.

    A positive delta means the comparison sample has a higher share of that
    regime. For a practice gap, pass the current log as baseline and the
    target mix as comparison. A sample with no assigned contacts has no share
    to compare, so the diff is refused.
    """

    empty = [profile.label for profile in (baseline, comparison) if profile.total == 0]
    if empty:
        names = ", ".join(empty)
        raise ValueError(f"cannot diff a sample with no assigned contacts: {names}")

    baseline_shares = dict(baseline.shares)
    comparison_shares = dict(comparison.shares)
    deltas = tuple(
        RegimeDelta(
            regime,
            baseline_shares[regime],
            comparison_shares[regime],
            comparison_shares[regime] - baseline_shares[regime],
        )
        for regime in REGIME_ORDER
    )
    return ProfileDiff(
        baseline.label,
        comparison.label,
        deltas,
        comparison.entropy_bits - baseline.entropy_bits,
        baseline.surface,
        comparison.surface,
    )


def largest_positive_gap(diff: ProfileDiff) -> RegimeDelta | None:
    """Regime the comparison sample uses more than the baseline sample."""

    positives = tuple(delta for delta in diff.deltas if delta.delta_share > 0.0)
    if not positives:
        return None
    return max(positives, key=lambda delta: (delta.delta_share, delta.regime.value))


def _share_delta(
    baseline: ContactProfile,
    comparison: ContactProfile,
    regime: ContactRegime,
) -> Fraction:
    baseline_counts = dict(baseline.counts)
    comparison_counts = dict(comparison.counts)
    return Fraction(comparison_counts[regime], comparison.total) - Fraction(
        baseline_counts[regime], baseline.total
    )


def _shift_outcome(
    observed: Fraction | float,
    sign: int,
    threshold: Fraction | float,
) -> str:
    if abs(observed) < threshold:
        return "unclear"
    observed_positive = observed > 0
    agrees = (observed_positive and sign > 0) or (not observed_positive and sign < 0)
    return "agree" if agrees else "disagree"


def evaluate_hypothesis(
    hypothesis: RegionalHypothesis,
    baseline: ContactProfile,
    comparison: ContactProfile,
) -> HypothesisEvaluation:
    """Compare two counted samples with a hypothesis's predicted signs.

    The caller decides which sample fills which role. Labels are not parsed
    for geography. The result describes these two samples. Evidence for the
    regional tendency remains UNKNOWN.
    """

    if hypothesis.evidence != EVIDENCE_UNKNOWN:
        raise ValueError("regional hypotheses stay UNKNOWN")
    evidence = EVIDENCE_UNKNOWN
    role = (
        f"Caller assigned {baseline.label!r} to {hypothesis.baseline_role} and "
        f"{comparison.label!r} to {hypothesis.comparison_role}. "
        "Geography was not inferred from either label."
    )
    caveat = (
        " Evidence for the regional tendency remains UNKNOWN. "
        "The sign comparison is interpretable only when position mix and the "
        "other listed confounders are comparable. This check does not establish that."
    )
    if (
        baseline.basis is CountBasis.SKILL_CODE
        or comparison.basis is CountBasis.SKILL_CODE
    ):
        caveat += " Skill-code shares exclude unresolved serve, reception, dig, and set contacts."
    threshold = (
        f" A share shift is reported only when it reaches {CLEAR_SHARE_SHIFT:.2f} "
        f"and an entropy shift only when it reaches {CLEAR_ENTROPY_SHIFT_BITS:.2f} bits. "
        f"Each sample needs at least {MIN_CONTACTS_FOR_DIRECTION} assigned contacts. "
        "These are display rules, not a statistical test."
    )
    if (
        baseline.total < MIN_CONTACTS_FOR_DIRECTION
        or comparison.total < MIN_CONTACTS_FOR_DIRECTION
    ):
        statement = (
            f"{hypothesis.hypothesis_id}: INSUFFICIENT_COUNTS. "
            f"{baseline.label} has {baseline.total} assigned contacts and "
            f"{comparison.label} has {comparison.total}. "
            f"Direction is not reported below {MIN_CONTACTS_FOR_DIRECTION} "
            "assigned contacts in each sample." + caveat
        )
        return HypothesisEvaluation(
            hypothesis.hypothesis_id,
            evidence,
            baseline.label,
            comparison.label,
            DirectionStatus.INSUFFICIENT_COUNTS,
            (),
            role + statement,
        )

    checks: list[ShiftCheck] = []
    for regime, sign in hypothesis.share_shifts:
        observed = _share_delta(baseline, comparison, regime)
        direction = "higher" if sign > 0 else "lower"
        checks.append(
            ShiftCheck(
                regime.value,
                f"comparison {direction} than baseline",
                f"delta {float(observed):+.3f}",
                _shift_outcome(observed, sign, CLEAR_SHARE_SHIFT_EXACT),
            )
        )
    if hypothesis.entropy_shift != 0:
        entropy_delta = comparison.entropy_bits - baseline.entropy_bits
        direction = "higher" if hypothesis.entropy_shift > 0 else "lower"
        checks.append(
            ShiftCheck(
                "entropy",
                f"comparison {direction} than baseline",
                f"delta {entropy_delta:+.3f} bits",
                _shift_outcome(
                    entropy_delta, hypothesis.entropy_shift, CLEAR_ENTROPY_SHIFT_BITS
                ),
            )
        )
    if hypothesis.surface_pair is not None:
        expected_baseline, expected_comparison = hypothesis.surface_pair
        observed_pair = (baseline.surface, comparison.surface)
        if observed_pair == hypothesis.surface_pair:
            surface_outcome = "agree"
        elif any(
            observed != "unspecified" and observed != expected
            for observed, expected in zip(
                observed_pair, hypothesis.surface_pair, strict=True
            )
        ):
            surface_outcome = "disagree"
        else:
            surface_outcome = "unclear"
        checks.append(
            ShiftCheck(
                "surface",
                f"baseline {expected_baseline}, comparison {expected_comparison}",
                f"baseline {baseline.surface}, comparison {comparison.surface}",
                surface_outcome,
            )
        )
    outcomes = {check.outcome for check in checks}
    if "disagree" in outcomes:
        status = DirectionStatus.DIRECTION_DISAGREES
    elif "unclear" in outcomes or not checks:
        status = DirectionStatus.NO_CLEAR_SHIFT
    else:
        status = DirectionStatus.DIRECTION_AGREES
    statement = (
        f"{hypothesis.hypothesis_id}: {status.value}. "
        f"{hypothesis.stated_tendency} " + role + caveat + threshold
    )
    return HypothesisEvaluation(
        hypothesis.hypothesis_id,
        evidence,
        baseline.label,
        comparison.label,
        status,
        tuple(checks),
        statement,
    )


def _parse_count(raw: str, column: str, line_number: int) -> int:
    text = raw.strip()
    if text == "":
        return 0
    if not text.isdigit():
        raise ValueError(
            f"line {line_number}: {column} must be a non-negative integer, got {raw!r}"
        )
    return int(text)


def _read_rows(path: Path) -> tuple[tuple[str, ...], list[tuple[int, dict[str, str]]]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path} has no header")
        fieldnames = tuple(name.strip() for name in reader.fieldnames)
        if None in reader.fieldnames:
            raise ValueError(f"{path} has a row with more columns than the header")
        rows: list[tuple[int, dict[str, str]]] = []
        for line_number, row in enumerate(reader, start=2):
            if row.get(None):
                raise ValueError(
                    f"{path} line {line_number} has more columns than the header"
                )
            cleaned = {
                key.strip(): (value or "")
                for key, value in row.items()
                if key is not None
            }
            if all(value.strip() == "" for value in cleaned.values()):
                continue
            rows.append((line_number, cleaned))
    return fieldnames, rows


def _require_columns(
    path: Path, fieldnames: Sequence[str], expected: Sequence[str]
) -> None:
    if len(fieldnames) == len(expected) and set(fieldnames) == set(expected):
        return
    expected_text = ", ".join(expected)
    got = ", ".join(fieldnames)
    raise ValueError(f"{path} columns must be exactly [{expected_text}], got [{got}]")


def load_profiles(path: Path) -> tuple[ContactProfile, ...]:
    """Load regime counts or a skill-code tally.

    Regime columns are ``label,surface,platform_pass,hand_set,attack,jump_serve,float_serve,block_touch``.
    Skill columns are ``label,surface,A,B,S,R,D,E``. A header-only file returns
    no profiles.
    """

    fieldnames, rows = _read_rows(path)
    if "platform_pass" in fieldnames:
        _require_columns(path, fieldnames, REGIME_CSV_COLUMNS)
        kind = "regime"
    elif "A" in fieldnames or "S" in fieldnames:
        _require_columns(path, fieldnames, SKILL_CSV_COLUMNS)
        kind = "skill"
    else:
        raise ValueError(
            f"{path} is neither a regime-count file nor a skill-code tally. "
            "See data/contact_counts_template.csv."
        )
    profiles: list[ContactProfile] = []
    seen: set[str] = set()
    for line_number, row in rows:
        label = row["label"].strip()
        if label == "":
            raise ValueError(f"{path} line {line_number}: label must not be blank")
        if label in seen:
            raise ValueError(f"{path} line {line_number}: duplicate label {label!r}")
        seen.add(label)
        surface = row["surface"]
        if kind == "regime":
            counts = {
                regime: _parse_count(row[regime.value], regime.value, line_number)
                for regime in REGIME_ORDER
            }
            profiles.append(profile_contacts(label, counts, surface=surface))
        else:
            tally = {
                code: _parse_count(row[code], code, line_number)
                for code in (*ASSIGNED_SKILL_CODES, *SKILL_AMBIGUITIES)
            }
            profiles.append(profile_from_skill_tally(label, tally, surface=surface))
    return tuple(profiles)


def _format_share(share: float) -> str:
    return f"{share:7.3f}"


def render_profile(profile: ContactProfile) -> str:
    lines = [
        f"Contact-regime profile: {profile.label}",
        f"Surface: {profile.surface}",
        f"Count basis: {profile.basis.value}",
        f"Assigned contacts: {profile.total}",
        f"Excluded unresolved contacts: {profile.excluded_contacts}",
        "These shares describe this count. They are not a regional measurement.",
    ]
    if profile.total == 0 and profile.excluded_contacts == 0:
        lines.append("NO_CONTACTS_COUNTED")
        return "\n".join(lines)
    if profile.total == 0:
        lines.append(
            "NO_ASSIGNED_REGIMES. Unresolved skill-code contacts are excluded "
            "and are not imputed from a region."
        )
    else:
        lines.extend(
            [
                "",
                f"{'Regime':<16} {'Task':<16} {'Count':>5} {'Share':>7}",
            ]
        )
        tasks = {regime: spec.task for regime, spec in REGIMES.items()}
        count_lookup = dict(profile.counts)
        for regime, share in profile.shares:
            lines.append(
                f"{regime.value:<16} {tasks[regime]:<16} "
                f"{count_lookup[regime]:5d} {_format_share(share)}"
            )
        leading = ", ".join(regime.value for regime in profile.leading) or "none"
        lines.extend(
            [
                "",
                (
                    f"Entropy: {profile.entropy_bits:.3f} bits "
                    f"(0 = one regime, {math.log2(len(REGIME_ORDER)):.3f} = even across six)."
                ),
                f"Leading: {leading}",
                f"Multi-regime sample: {'yes' if profile.multi_regime else 'no'}",
                (
                    "A multi-regime sample is the situation in which an adaptation-cost "
                    "comparison is worth instrumenting. This flag does not measure "
                    "adaptation cost."
                ),
                "",
                "Ball functions loaded by assigned contacts",
            ]
        )
        for function_id, share in profile.function_shares:
            lines.append(
                f"{function_id:<24} {_format_share(share)}  {FUNCTIONS[function_id].label}"
            )
        lines.extend(["", "Existing studies this mix stresses"])
        for study, share in profile.study_shares:
            lines.append(f"{study:<24} {_format_share(share)}")
        lines.extend(["", "Skin-site share for exposure stratification, not a dose"])
        for site, share in profile.skin_shares:
            lines.append(f"{site:<24} {_format_share(share)}")
        lines.extend(["", "Energy class for impact and player-contact protocols"])
        for energy, share in profile.energy_shares:
            lines.append(f"{energy:<24} {_format_share(share)}")
    if profile.assignment_notes:
        lines.extend(["", "Assignment notes"])
        lines.extend(f"- {note}" for note in profile.assignment_notes)
    if profile.unresolved:
        lines.extend(
            [
                "",
                "Unresolved skill codes, excluded from shares",
                "These contacts are not imputed from a region.",
            ]
        )
        for item in profile.unresolved:
            candidates = ", ".join(regime.value for regime in item.candidate_regimes)
            lines.append(
                f"- {item.code} {item.skill}: {item.count}. {item.reason} "
                f"Candidates: {candidates}."
            )
    lines.extend(["", "Not counted by this instrument"])
    for task in UNCOUNTED_TASKS:
        lines.append(f"- {task.task_id}: {task.reason}")
    return "\n".join(lines)


def render_diff(diff: ProfileDiff) -> str:
    lines = [
        f"Contact-regime diff: {diff.comparison_label} minus {diff.baseline_label}",
        (
            "Positive delta means the comparison sample has a higher share. "
            "For a practice gap, the comparison sample is the target mix."
        ),
        f"Surfaces: baseline {diff.baseline_surface}, comparison {diff.comparison_surface}",
        f"Entropy delta: {diff.entropy_delta_bits:+.3f} bits",
        "",
        f"{'Regime':<16} {'Baseline':>8} {'Comparison':>11} {'Delta':>8}",
    ]
    for delta in diff.deltas:
        lines.append(
            f"{delta.regime.value:<16} {_format_share(delta.baseline_share)} "
            f"{_format_share(delta.comparison_share)} {delta.delta_share:+8.3f}"
        )
    gap = largest_positive_gap(diff)
    if gap is None:
        lines.append("Largest added regime: none")
    else:
        lines.append(
            f"Largest added regime: {gap.regime.value} ({gap.delta_share:+.3f})"
        )
    return "\n".join(lines)


def render_evaluation(evaluation: HypothesisEvaluation) -> str:
    hypothesis = hypothesis_by_id(evaluation.hypothesis_id)
    lines = [
        f"Hypothesis check: {evaluation.hypothesis_id}",
        f"Evidence: {evaluation.evidence}",
        f"Status: {evaluation.status.value}",
        f"Baseline role: {hypothesis.baseline_role} = {evaluation.baseline_label}",
        f"Comparison role: {hypothesis.comparison_role} = {evaluation.comparison_label}",
        "",
        evaluation.statement,
    ]
    if evaluation.checks:
        lines.extend(["", "Checks"])
        for check in evaluation.checks:
            lines.append(
                f"- {check.name}: predicted {check.predicted}; "
                f"observed {check.observed}; {check.outcome}"
            )
    lines.extend(["", "Confounders not adjusted"])
    lines.extend(f"- {item}" for item in hypothesis.confounders)
    if hypothesis.sources:
        lines.extend(["", "Sources supplied with the tendency"])
        lines.extend(f"- {source}" for source in hypothesis.sources)
    else:
        lines.extend(["", "Sources supplied with the tendency: none."])
    return "\n".join(lines)


def render_hypothesis_catalog() -> str:
    lines = [
        "Regional hypotheses",
        "Each item is a predicted sign on a diff the caller supplies.",
        f"Evidence for every item is {EVIDENCE_UNKNOWN}.",
        "",
    ]
    for hypothesis in REGIONAL_HYPOTHESES:
        lines.append(hypothesis.hypothesis_id)
        lines.append(f"  baseline: {hypothesis.baseline_role}")
        lines.append(f"  comparison: {hypothesis.comparison_role}")
        if hypothesis.share_shifts:
            shifts = ", ".join(
                f"{regime.value} {'+' if sign > 0 else '-'}"
                for regime, sign in hypothesis.share_shifts
            )
            lines.append(f"  share shifts (comparison minus baseline): {shifts}")
        if hypothesis.entropy_shift:
            sign = "+" if hypothesis.entropy_shift > 0 else "-"
            lines.append(f"  entropy shift: {sign}")
        if hypothesis.surface_pair is not None:
            baseline_surface, comparison_surface = hypothesis.surface_pair
            lines.append(
                f"  surface pair: baseline {baseline_surface}, "
                f"comparison {comparison_surface}"
            )
        lines.append(f"  {hypothesis.stated_tendency}")
        lines.append("")
    return "\n".join(lines).rstrip()


def render_report(
    profiles: Sequence[ContactProfile],
    diff: ProfileDiff | None = None,
    evaluation: HypothesisEvaluation | None = None,
) -> str:
    if not profiles and diff is None and evaluation is None:
        return "NO_CONTACT_SAMPLES\n"
    parts = [render_profile(profile) for profile in profiles]
    if diff is not None:
        parts.append(render_diff(diff))
    if evaluation is not None:
        parts.append(render_evaluation(evaluation))
    return "\n\n".join(parts) + "\n"
