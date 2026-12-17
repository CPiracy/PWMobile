"""Scene object identities, appearance and explicit defaults on the Global wire."""

import struct
from types import SimpleNamespace

import pytest

from pwm.game.global_game import login_roles, npc_message, player_message, scene_message
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import scalar_fields


@pytest.fixture
def mage():
    """Build a role with non-ASCII text, signed coordinates and boundary appearance values.

    Returns:
        A fresh role mapping for login, scene assignment and player snapshots.
    """
    return dict(
        id=7,
        profession=1,
        sex=0,
        level=15,
        name="Маг",
        hair=22,
        face=31,
        body=41,
        x=-12.5,
        y=0.0,
        z=2.0,
        appearance=struct.pack("<II", 0, 2**32 - 1),
    )


def test_ordered_login_keeps_each_roles_columns_and_empty_appearance(mage):
    """Keep role columns aligned when the second role has an empty appearance record.

    Args:
        mage: First role with explicit zero and maximum uint32 appearance values.
    """
    packet = login_roles([mage, dict(mage, id=8, name="Other", appearance=b"")])
    login = command_type(10003).FromString(packet)
    assert list(login.f6) == [7, 8]
    assert list(login.f7) == ["Маг", "Other"]
    assert list(login.f21[0].f1) == [0, 2**32 - 1]
    assert list(login.f21[1].f1) == []
    assert len(login.f22) == 2
    assert [tag for tag, _ in scalar_fields(packet)] == [1] + [*range(6, 16), 21, 22] * 2 + [38]


def test_assignment_preserves_optional_phase_and_seamless_transition(mage):
    """Preserve instance zero and omit phase and transition fields on ordinary entry.

    Args:
        mage: Role entering the same scene normally and through a seamless transition.
    """
    scene = SimpleNamespace(class_id=15, instance=0, scene_activation=(7, 8), open_dynamic_level=None)
    cls = command_type(10954)
    ordinary = cls.FromString(scene_message(scene, mage))
    assert ordinary.HasField("f2") and ordinary.f2 == 0
    assert list(ordinary.f4) == [7, 8]
    assert not ordinary.HasField("f10") and not ordinary.HasField("f11")
    scene.open_dynamic_level = 1
    seamless = cls.FromString(scene_message(scene, mage, seamless=True))
    assert seamless.f10 == 1 and seamless.f11 == 1


def test_player_mount_and_team_are_optional_and_independent(mage):
    """Check the unmounted solo defaults and retain team, mount and explicit costume color zero.

    Args:
        mage: Role rendered before and after the optional attributes are supplied.
    """
    scene = SimpleNamespace(class_id=15, instance=1, player_data_ids={"1:0": 109}, move_speed=3.5)
    cls = command_type(12507)
    player = cls.FromString(player_message(scene, mage))
    assert player.f1.f2 == 109 and player.f1.f10 == 3.5 and player.f1.f7 == "Маг"
    assert player.f21 == player.f22 == player.f35 == player.f52 == -1
    assert not player.HasField("f36") and not player.HasField("f58")
    mount = SimpleNamespace(riding=True, auto_mount_id=3, fashion_id=4, color_compose=5)
    member = dict(id=19, is_group=True, leader_id=7)
    player = cls.FromString(
        player_message(scene, mage, membership=member, mount_skin=mount, costume_visual=88, costume_color=0)
    )
    assert player.f35 == player.f52 == 19 and player.f36 and player.f53
    assert player.f7 == 3 and player.f58 == 4 and player.f59 == 5
    assert player.f54 == player.f11 == 88 and player.HasField("f55") and player.f55 == 0


def test_npc_preserves_owner_and_zero_health():
    """Keep owner, name and maximum health when current NPC health is explicitly zero."""
    npc = SimpleNamespace(server_id=7, data_id=53, position=(0.5, 1.0, 2.0), force=3, level=1)
    model = command_type(10870).FromString(npc_message(npc, name="Fox", hp=0, max_hp=2, owner_id=8))
    assert model.f14 == 8 and model.f1.HasField("f12") and model.f1.f12 == 0
    assert model.f1.f7 == "Fox" and model.f1.f15 == 2
