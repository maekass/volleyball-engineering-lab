"""Report contact-regime shares, a practice gap, or a regional hypothesis check.

Regime CSV columns:
  label,surface,platform_pass,hand_set,attack,jump_serve,float_serve,block_touch

Skill-code CSV columns:
  label,surface,A,B,S,R,D,E

Surface is dry, wet, or blank for unspecified. A header-only file is valid and
reports that no samples were counted. Hypothesis checks stay UNKNOWN.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ball001.contact_posterior import (
    DEFAULT_DRAWS,
    DEFAULT_SEED,
    contrast_populations,
    load_posterior,
    new_posterior,
    population_from_profile,
    render_contrast,
    render_posterior,
    render_updates,
    save_posterior,
    session_ids,
    summarize_population,
    update_posterior,
)
from ball001.contact_regimes import (
    ContactProfile,
    diff_profiles,
    evaluate_hypothesis,
    hypothesis_by_id,
    load_profiles,
    render_hypothesis_catalog,
    render_report,
)


def _find(profiles: tuple[ContactProfile, ...], label: str) -> ContactProfile | None:
    for profile in profiles:
        if profile.label == label:
            return profile
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "csv_path",
        nargs="?",
        type=Path,
        help="Regime-count CSV or skill-code tally. See data/contact_counts_template.csv.",
    )
    parser.add_argument(
        "--list-hypotheses",
        action="store_true",
        help="Print the regional hypothesis catalog. Evidence for each item is UNKNOWN.",
    )
    parser.add_argument(
        "--diff",
        nargs=2,
        metavar=("BASELINE", "COMPARISON"),
        help="Share delta of COMPARISON minus BASELINE. COMPARISON is the target mix for a practice gap.",
    )
    parser.add_argument(
        "--hypothesis",
        help="Hypothesis id to check. Requires --baseline and --comparison labels from the CSV.",
    )
    parser.add_argument(
        "--baseline", help="CSV label assigned to the hypothesis baseline role."
    )
    parser.add_argument(
        "--comparison", help="CSV label assigned to the hypothesis comparison role."
    )
    parser.add_argument(
        "--state",
        type=Path,
        help="JSON checkpoint of the live Dirichlet-multinomial posterior.",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Score each new CSV row against the state, then add its counts.",
    )
    parser.add_argument(
        "--posterior",
        action="store_true",
        help="Print posterior means and 95 percent intervals for the counts.",
    )
    args = parser.parse_args(argv)

    catalog = render_hypothesis_catalog() + "\n" if args.list_hypotheses else ""
    if args.update and args.state is None:
        parser.error("--update requires --state")
    if args.csv_path is None and args.state is None:
        if args.list_hypotheses and args.diff is None and args.hypothesis is None:
            print(catalog, end="")
            return 0
        parser.error("a counts CSV or a --state file is required")

    profiles: tuple[ContactProfile, ...] = ()
    if args.csv_path is not None:
        path = args.csv_path
        if not path.is_file():
            print(f"counts file not found: {path}", file=sys.stderr)
            return 2
        try:
            profiles = load_profiles(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

    live = None
    updates: tuple = ()
    if args.state is not None:
        try:
            if args.state.is_file():
                live = load_posterior(args.state)
            elif args.update:
                live = new_posterior()
            else:
                print(f"posterior state not found: {args.state}", file=sys.stderr)
                return 2
            if args.update:
                if args.csv_path is None:
                    parser.error("--update requires a counts CSV")
                live, updates = update_posterior(
                    live,
                    profiles,
                    identifiers=session_ids(profiles, source=str(args.csv_path)),
                )
                save_posterior(args.state, live)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

    parts: list[str] = []
    if catalog:
        parts.append(catalog.rstrip("\n"))
    if updates:
        parts.append(render_updates(updates))

    if args.csv_path is not None and not args.update:
        diff = None
        if args.diff is not None:
            baseline_label, comparison_label = args.diff
            baseline = _find(profiles, baseline_label)
            comparison = _find(profiles, comparison_label)
            if baseline is None or comparison is None:
                missing = baseline_label if baseline is None else comparison_label
                print(f"no sample labeled {missing!r}", file=sys.stderr)
                return 2
            try:
                diff = diff_profiles(baseline, comparison)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
        evaluation = None
        if args.hypothesis is not None:
            if args.baseline is None or args.comparison is None:
                print(
                    "--hypothesis requires --baseline and --comparison labels",
                    file=sys.stderr,
                )
                return 2
            try:
                hypothesis = hypothesis_by_id(args.hypothesis)
            except KeyError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            baseline = _find(profiles, args.baseline)
            comparison = _find(profiles, args.comparison)
            if baseline is None or comparison is None:
                missing = args.baseline if baseline is None else args.comparison
                print(f"no sample labeled {missing!r}", file=sys.stderr)
                return 2
            evaluation = evaluate_hypothesis(hypothesis, baseline, comparison)
        parts.append(render_report(profiles, diff, evaluation).rstrip("\n"))

    show_posterior = (
        args.posterior
        or args.update
        or (args.state is not None and args.csv_path is None)
    )
    if show_posterior:
        try:
            if live is not None:
                seed, draws = live.seed, live.draws
                populations = live.populations
            else:
                seed, draws = DEFAULT_SEED, DEFAULT_DRAWS
                populations = tuple(
                    population_from_profile(profile) for profile in profiles
                )
            for population in populations:
                parts.append(
                    render_posterior(
                        summarize_population(population, seed=seed, draws=draws)
                    )
                )
            if args.diff is not None:
                baseline_label, comparison_label = args.diff
                by_label = {population.label: population for population in populations}
                baseline = by_label.get(baseline_label)
                comparison = by_label.get(comparison_label)
                if baseline is None or comparison is None:
                    missing = baseline_label if baseline is None else comparison_label
                    print(f"no posterior labeled {missing!r}", file=sys.stderr)
                    return 2
                parts.append(
                    render_contrast(
                        contrast_populations(
                            baseline, comparison, seed=seed, draws=draws
                        )
                    )
                )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

    if not parts:
        print("NO_CONTACT_SAMPLES")
        return 0
    print("\n\n".join(parts) + "\n", end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
