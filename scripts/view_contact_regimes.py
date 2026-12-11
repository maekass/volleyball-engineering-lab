"""Draw counted contact regimes in the VS Code OCP CAD Viewer.

The viewer is the OCP CAD Viewer extension:
https://github.com/bernhard-42/vscode-ocp-cad-viewer

Install the extension, install this project with the viewer extra, open this
file, and use Run Without Debugging:

    pip install -e ".[viewer]"
    python scripts/view_contact_regimes.py counts.csv
    python scripts/view_contact_regimes.py --example --no-show --export out.step
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ball001.contact_geometry import (
    assembly_from_solids,
    contact_solid,
    render_contact_solid,
    save_step,
)
from ball001.contact_regimes import ContactRegime, load_profiles, profile_contacts
from ball001.vscode_viewer import show_model

EXAMPLE_COUNTS: dict[ContactRegime, int] = {
    ContactRegime.PLATFORM_PASS: 40,
    ContactRegime.HAND_SET: 12,
    ContactRegime.ATTACK: 30,
    ContactRegime.JUMP_SERVE: 8,
    ContactRegime.FLOAT_SERVE: 10,
    ContactRegime.BLOCK_TOUCH: 6,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "counts",
        nargs="?",
        type=Path,
        help="Regime-count CSV or skill-code tally.",
    )
    parser.add_argument(
        "--example",
        action="store_true",
        help="Draw a fixed example count. It is not a measurement.",
    )
    parser.add_argument(
        "--label",
        action="append",
        default=[],
        help="Profile label to draw. Repeatable. Default: every row.",
    )
    parser.add_argument(
        "--export",
        type=Path,
        help="Write the assembly as a STEP file.",
    )
    parser.add_argument(
        "--no-show",
        action="store_true",
        help="Do not send the assembly to the VS Code viewer.",
    )
    args = parser.parse_args(argv)
    if args.example == (args.counts is not None):
        parser.error("pass a count file or --example")
    if args.example and args.label:
        parser.error("--label cannot be used with --example")

    if args.example:
        print("Example counts for the viewer. Not a measurement.")
        solids = (contact_solid(profile_contacts("example", EXAMPLE_COUNTS)),)
    else:
        profiles = load_profiles(args.counts)
        if args.label:
            wanted = set(args.label)
            profiles = tuple(profile for profile in profiles if profile.label in wanted)
            missing = wanted - {profile.label for profile in profiles}
            if missing:
                names = ", ".join(sorted(missing))
                print(f"No profile named {names} in {args.counts}", file=sys.stderr)
                return 1
        if not profiles:
            print(f"No counted contacts in {args.counts}")
            return 0
        solids = tuple(contact_solid(profile) for profile in profiles)

    for solid in solids:
        print(render_contact_solid(solid))
        print()
    assembly = assembly_from_solids(solids)
    if args.export is not None:
        save_step(assembly, args.export)
        print(f"Exported: {args.export}")
    if not args.no_show:
        from ocp_vscode import show

        # https://github.com/bernhard-42/vscode-ocp-cad-viewer
        if not show_model(show, assembly):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
