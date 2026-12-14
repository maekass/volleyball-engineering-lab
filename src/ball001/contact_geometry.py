"""Draw assigned contact counts as pads on the ball.

A pad exists only where the count is positive. It is the skin shell inside a
cone from the ball center. That cone's solid angle is the regime's share of
the solid angle of a 40° cap, so the visible cap scales with the count. The
pad thickness is the skin thickness. The six directions are display slots so
two regimes that share a skin site stay apart. A direction is not a measured
contact location, and the pad is not a measured deformation.

Unresolved skill-code contacts stay off the ball. A regional hypothesis is not
read.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import cadquery as cq

from ball001.cad import outer_radius_mm
from ball001.contact_regimes import REGIMES, ContactProfile, ContactRegime
from ball001.design import BALL_001, BallDesign

MAX_PATCH_HALF_ANGLE_RAD = math.radians(40.0)
DISPLAY_SPACING_MM = 240.0

PATCH_DIRECTIONS: dict[ContactRegime, tuple[float, float, float]] = {
    ContactRegime.PLATFORM_PASS: (0.0, 0.0, 1.0),
    ContactRegime.HAND_SET: (0.0, 0.0, -1.0),
    ContactRegime.ATTACK: (1.0, 0.0, 0.0),
    ContactRegime.JUMP_SERVE: (-1.0, 0.0, 0.0),
    ContactRegime.FLOAT_SERVE: (0.0, 1.0, 0.0),
    ContactRegime.BLOCK_TOUCH: (0.0, -1.0, 0.0),
}

PATCH_COLORS: dict[ContactRegime, tuple[float, float, float]] = {
    ContactRegime.PLATFORM_PASS: (0.20, 0.45, 0.72),
    ContactRegime.HAND_SET: (0.90, 0.62, 0.18),
    ContactRegime.ATTACK: (0.75, 0.22, 0.18),
    ContactRegime.JUMP_SERVE: (0.48, 0.22, 0.62),
    ContactRegime.FLOAT_SERVE: (0.16, 0.55, 0.46),
    ContactRegime.BLOCK_TOUCH: (0.82, 0.40, 0.52),
}

BALL_COLOR = (0.93, 0.93, 0.90, 0.45)


@dataclass(frozen=True)
class ContactPatch:
    regime: ContactRegime
    task: str
    skin_site: str
    count: int
    share: Fraction
    direction: tuple[float, float, float]
    half_angle_rad: float
    solid: cq.Workplane


@dataclass(frozen=True)
class ContactSolid:
    label: str
    radius_mm: float
    pad_thickness_mm: float
    ball: cq.Workplane
    patches: tuple[ContactPatch, ...]


def patch_half_angle(count: int, total: int) -> float:
    """Half-angle whose cap solid angle is ``count / total`` of the 40° cap."""

    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError(f"count must be an int, got {count!r}")
    if isinstance(total, bool) or not isinstance(total, int):
        raise TypeError(f"total must be an int, got {total!r}")
    if count < 0:
        raise ValueError(f"count must be >= 0, got {count}")
    if total <= 0:
        raise ValueError(f"total must be positive, got {total}")
    if count > total:
        raise ValueError(f"count {count} exceeds total {total}")
    if count == 0:
        return 0.0
    share = Fraction(count, total)
    cos_max = math.cos(MAX_PATCH_HALF_ANGLE_RAD)
    cos_alpha = 1.0 - float(share) * (1.0 - cos_max)
    return math.acos(cos_alpha)


def contact_solid(
    profile: ContactProfile,
    design: BallDesign = BALL_001,
) -> ContactSolid:
    """Build the ball and one pad per regime with a positive assigned count."""

    radius_mm = outer_radius_mm(design)
    pad_thickness_mm = _skin_thickness_mm(design)
    ball = cq.Workplane("XY").sphere(radius_mm)
    if profile.total == 0:
        patches: tuple[ContactPatch, ...] = ()
    else:
        patches = tuple(
            _patch(regime, count, profile.total, radius_mm, pad_thickness_mm)
            for regime, count in profile.counts
            if count > 0
        )
    return ContactSolid(
        label=profile.label,
        radius_mm=radius_mm,
        pad_thickness_mm=pad_thickness_mm,
        ball=ball,
        patches=patches,
    )


def assembly_from_solids(
    solids: Sequence[ContactSolid],
    *,
    spacing_mm: float = DISPLAY_SPACING_MM,
) -> cq.Assembly:
    """Place one or more contact solids in a single assembly."""

    if not solids:
        raise ValueError("cannot build an assembly with no contact solids")
    if spacing_mm <= 0:
        raise ValueError(f"spacing must be positive, got {spacing_mm}")
    assembly = cq.Assembly(name="contact_regimes")
    for index, solid in enumerate(solids):
        group_name = _assembly_name(solid.label, index)
        group = cq.Assembly(name=group_name)
        group.add(solid.ball, name="ball", color=cq.Color(*BALL_COLOR))
        for patch in solid.patches:
            red, green, blue = PATCH_COLORS[patch.regime]
            group.add(
                patch.solid,
                name=patch.regime.value,
                color=cq.Color(red, green, blue),
            )
        assembly.add(
            group,
            name=group_name,
            loc=cq.Location((index * spacing_mm, 0.0, 0.0)),
        )
    return assembly


def save_step(assembly: cq.Assembly, path: Path) -> None:
    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError(
            f"STEP export path must end in .step or .stp, got {path.name}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    assembly.export(str(path), exportType="STEP")


def render_contact_solid(solid: ContactSolid) -> str:
    lines = [
        f"Contact pads: {solid.label}",
        f"Ball radius: {solid.radius_mm:.3f} mm",
        f"Pad thickness: {solid.pad_thickness_mm:.3f} mm (skin thickness)",
        "A pad exists only for a positive assigned count.",
        "Directions are display slots, not measured contact locations.",
        "Pad thickness is not a measured deformation.",
    ]
    if not solid.patches:
        lines.append("NO_PADS")
        return "\n".join(lines)
    lines.extend(
        [
            "",
            f"{'Regime':<16} {'Count':>5} {'Share':>10} {'Site':<8} {'Half-angle':>12}",
        ]
    )
    for patch in solid.patches:
        degrees = math.degrees(patch.half_angle_rad)
        lines.append(
            f"{patch.regime.value:<16} {patch.count:>5} "
            f"{patch.share.numerator:>4}/{patch.share.denominator:<5} "
            f"{patch.skin_site:<8} {degrees:>10.2f} deg"
        )
    return "\n".join(lines)


def _patch(
    regime: ContactRegime,
    count: int,
    total: int,
    radius_mm: float,
    pad_thickness_mm: float,
) -> ContactPatch:
    spec = REGIMES[regime]
    share = Fraction(count, total)
    half_angle = patch_half_angle(count, total)
    direction = PATCH_DIRECTIONS[regime]
    solid = _rotate_from_positive_z(
        _axial_pad(radius_mm, pad_thickness_mm, half_angle),
        direction,
    )
    return ContactPatch(
        regime=regime,
        task=spec.task,
        skin_site=spec.skin_site,
        count=count,
        share=share,
        direction=direction,
        half_angle_rad=half_angle,
        solid=solid,
    )


def _skin_thickness_mm(design: BallDesign) -> float:
    for layer in design.layers:
        if layer.name == "skin":
            thickness_mm = layer.thickness_m * 1000.0
            if thickness_mm <= 0:
                raise ValueError(f"{design.name} skin thickness must be positive")
            return thickness_mm
    raise ValueError(f"{design.name} has no skin layer")


def _axial_pad(
    radius_mm: float,
    pad_thickness_mm: float,
    half_angle_rad: float,
) -> cq.Workplane:
    outer_radius_mm_ = radius_mm + pad_thickness_mm
    shell = cq.Workplane("XY").sphere(outer_radius_mm_).cut(
        cq.Workplane("XY").sphere(radius_mm)
    )
    # Apex at the ball center, so both spherical faces keep half_angle_rad.
    height_mm = outer_radius_mm_ * 1.2
    cone = cq.Solid.makeCone(
        0.0,
        height_mm * math.tan(half_angle_rad),
        height_mm,
    )
    pad = shell.val().intersect(cone)
    return cq.Workplane("XY").newObject([pad])


def _rotate_from_positive_z(
    solid: cq.Workplane,
    direction: tuple[float, float, float],
) -> cq.Workplane:
    _x, y, z = direction
    axis_x, axis_y = -y, _x
    axis_length = math.hypot(axis_x, axis_y)
    if axis_length < 1e-12:
        if z > 0:
            return solid
        return solid.rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 180.0)
    angle_deg = math.degrees(math.atan2(axis_length, z))
    return solid.rotate(
        (0.0, 0.0, 0.0),
        (axis_x / axis_length, axis_y / axis_length, 0.0),
        angle_deg,
    )


def _assembly_name(label: str, index: int) -> str:
    cleaned = "".join(
        character if character.isalnum() or character in "-_" else "_"
        for character in label.strip()
    )
    if not cleaned:
        cleaned = "profile"
    return f"p{index}_{cleaned}"
