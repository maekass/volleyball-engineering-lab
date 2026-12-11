import math
from pathlib import Path

import pytest

from ball001.contact_geometry import (
    MAX_PATCH_HALF_ANGLE_RAD,
    PATCH_DIRECTIONS,
    assembly_from_solids,
    contact_solid,
    patch_half_angle,
    render_contact_solid,
    save_step,
)
from ball001.contact_regimes import (
    REGIME_ORDER,
    ContactRegime,
    profile_contacts,
    profile_from_skill_tally,
)
from ball001.design import BALL_001


def _cap_volume(radius_mm: float, plane_z_mm: float) -> float:
    height_mm = radius_mm - plane_z_mm
    return math.pi * height_mm**2 * (3.0 * radius_mm - height_mm) / 3.0


def _pad_volume(radius_mm: float, thickness_mm: float, half_angle_rad: float) -> float:
    plane_z_mm = radius_mm * math.cos(half_angle_rad)
    return _cap_volume(radius_mm + thickness_mm, plane_z_mm) - _cap_volume(
        radius_mm,
        plane_z_mm,
    )


def test_full_share_uses_the_maximum_half_angle() -> None:
    assert patch_half_angle(6, 6) == pytest.approx(MAX_PATCH_HALF_ANGLE_RAD)


def test_zero_count_has_no_half_angle() -> None:
    assert patch_half_angle(0, 6) == 0.0


def test_half_angle_rejects_a_count_past_the_total() -> None:
    with pytest.raises(ValueError, match="exceeds total"):
        patch_half_angle(4, 3)


def test_display_slots_are_the_six_axis_poles() -> None:
    assert set(PATCH_DIRECTIONS) == set(REGIME_ORDER)
    directions = list(PATCH_DIRECTIONS.values())
    assert len(set(directions)) == len(directions)
    for index, left in enumerate(directions):
        assert math.hypot(*left) == pytest.approx(1.0)
        for right in directions[index + 1 :]:
            dot = sum(a * b for a, b in zip(left, right, strict=True))
            assert dot <= 0.0


def test_empty_profile_draws_no_pads() -> None:
    solid = contact_solid(profile_contacts("empty", {}))

    assert solid.patches == ()
    assert "NO_PADS" in render_contact_solid(solid)
    sphere_volume = 4.0 / 3.0 * math.pi * solid.radius_mm**3
    assert solid.ball.val().Volume() == pytest.approx(sphere_volume, rel=1e-8)


def test_unresolved_skill_codes_are_not_drawn() -> None:
    profile = profile_from_skill_tally("clip", {"A": 4, "S": 9, "R": 3, "E": 2})
    solid = contact_solid(profile)

    assert [patch.regime for patch in solid.patches] == [ContactRegime.ATTACK]
    assert solid.patches[0].count == 4
    assert solid.patches[0].share == 1
    assert solid.patches[0].skin_site == "hand"


def test_pad_volume_matches_the_spherical_cap() -> None:
    profile = profile_contacts(
        "session",
        {
            ContactRegime.PLATFORM_PASS: 3,
            ContactRegime.HAND_SET: 1,
        },
    )
    solid = contact_solid(profile)

    assert solid.pad_thickness_mm == pytest.approx(
        BALL_001.layers[0].thickness_m * 1000.0
    )
    volumes = []
    for patch in solid.patches:
        expected = _pad_volume(
            solid.radius_mm,
            solid.pad_thickness_mm,
            patch.half_angle_rad,
        )
        volumes.append(patch.solid.val().Volume())
        assert volumes[-1] == pytest.approx(expected, rel=1e-4)
        center = patch.solid.val().Center()
        along = sum(
            component * axis
            for component, axis in zip(
                (center.x, center.y, center.z),
                patch.direction,
                strict=True,
            )
        )
        assert along > 0.9 * solid.radius_mm
    assert volumes[0] > volumes[1]


def test_equal_counts_make_equal_pads() -> None:
    counts = dict.fromkeys(REGIME_ORDER, 2)
    solid = contact_solid(profile_contacts("even", counts))
    volumes = [patch.solid.val().Volume() for patch in solid.patches]

    assert len(volumes) == len(REGIME_ORDER)
    assert volumes == pytest.approx([volumes[0]] * len(volumes), rel=1e-6)


def test_step_export_writes_a_cad_file(tmp_path: Path) -> None:
    solid = contact_solid(
        profile_contacts("session", {ContactRegime.BLOCK_TOUCH: 5})
    )
    path = tmp_path / "contacts.step"
    save_step(assembly_from_solids((solid,)), path)
    header = path.read_text(encoding="utf-8", errors="replace")[:40]

    assert header.startswith("ISO-10303-21")


def test_view_scripts_use_the_vscode_cad_viewer() -> None:
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    view_scripts = sorted(scripts.glob("view_*.py"))

    assert view_scripts
    for path in view_scripts:
        text = path.read_text(encoding="utf-8")
        assert "from ocp_vscode import show" in text
        assert "cadquery.vis" not in text
        assert "https://github.com/bernhard-42/vscode-ocp-cad-viewer" in text
