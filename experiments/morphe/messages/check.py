"""Cross-check Java Lite with local SQLAlchemy-backed messages without external network access."""

import subprocess
import sys
from base64 import b64decode, b64encode
from pathlib import Path
from tempfile import TemporaryDirectory

from serve import seed_roles

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GlobalGameServer, Scene, login_roles
from pwm.protocol.catalog import command_type
from pwm.protocol.roles import game_ticket


def role_examples():
    """Build fresh ordered and malformed roster replies with the real local encoder.

    Returns:
        The SQLite-backed two-role reply and rejected byte sequences.

    Raises:
        ValueError: Reopening the SQLite file changed either account or creation order.
    """
    scene = Scene(11, (206.42, 323.463, 201.0))
    with TemporaryDirectory() as folder:
        path = Path(folder) / "world.db"
        with LocalWorldServer(path, port=0, allow_registration=True) as setup:
            setup.create_account("lesson", "only-a-lab-example")
            with GlobalGameServer(setup, 0, scene, send_mask=b"local-lesson-only") as game:
                seed_roles(game)
        with LocalWorldServer(path, port=0) as reopened:
            with GlobalGameServer(reopened, 0, scene, send_mask=b"local-lesson-only") as game:
                roles = game.roles("lesson")
                if [(role["id"], role["name"]) for role in roles] != [(1, "LumenFox"), (2, "AsterOwl")]:
                    raise ValueError("Unexpected stored lesson roles")
                visuals = {role["id"]: game.weapon_visual(role["id"]) for role in roles}
                result = login_roles(roles, weapon_visuals=visuals)
    login = command_type(10003)
    first, second = roles
    header = login(f1=0).SerializeToString()
    trailer = login(f38=True).SerializeToString()
    first_part = login_roles([first]).removeprefix(header).removesuffix(trailer)
    last_part = login_roles([second]).removeprefix(header).removesuffix(trailer)
    invalid = [
        login_roles([first]),
        login_roles([second, first]),
        login_roles([first, second, second]),
        login_roles([first, dict(second, id=1)]),
        login_roles([first, dict(second, id=0)]),
        login_roles([first, dict(second, id=2**31)]),
        login_roles([first, dict(second, name=" ")]),
        login_roles([first, dict(second, name=first["name"])]),
        result[:-1],
        result + trailer,
        login.FromString(result).SerializeToString(),
    ]
    for field in [*range(6, 16), 21, 22]:
        row = login.FromString(last_part)
        row.ClearField(f"f{field}")
        invalid.append(header + first_part + row.SerializeToString() + trailer)
    return result, invalid


def check(classpath):
    """Run the lesson parser against fresh catalog fixtures and decode its reply.

    Args:
        classpath: Compiled lesson jar and the pinned Java lite runtime.

    Raises:
        RuntimeError: Java failed a positive or negative case.
        ValueError: The generated request differs from the Python model.
    """
    welcome = command_type(10001)
    accepted = command_type(10003)
    opening = welcome(f1=123, f2=9999).SerializeToString()
    result = accepted(f1=0, f38=True).SerializeToString()
    roster, invalid_roles = role_examples()
    invalid = {
        "W": [
            b"",
            opening[:-1],
            opening + opening,
            welcome(f1=1).SerializeToString(),
            welcome(f1=0, f2=1).SerializeToString(),
            welcome(f1=1 << 30, f2=1).SerializeToString(),
            welcome(f1=1, f2=0).SerializeToString(),
        ],
        "A": [
            b"",
            *invalid_roles,
            result[:-1],
            result + result,
            accepted(f38=True).SerializeToString(),
            accepted(f1=0).SerializeToString(),
            accepted(f1=1, f38=True).SerializeToString(),
            accepted(f1=0, f38=False).SerializeToString(),
            accepted(f1=0, f6=[1], f38=True).SerializeToString(),
        ],
    }
    args = ["java", "-cp", classpath, str(Path(__file__).with_name("LessonMessagesTest.java"))]
    args.extend(b64encode(body).decode("ascii") for body in (opening, result, roster))
    args.extend(kind + b64encode(body).decode("ascii") for kind, bodies in invalid.items() for body in bodies)
    output = subprocess.run(args, stdout=subprocess.PIPE)
    if output.returncode:
        raise RuntimeError("Java rejected the lesson contract")
    payload = b64decode(output.stdout.strip(), validate=True)
    expected = command_type(10002)(f6="lesson-example")
    if payload != expected.SerializeToString() or game_ticket(payload) != b"lesson-example":
        raise ValueError("Unexpected lesson login projection")
    print("Validated 10001, 10002, 10003 and rejected malformed lesson inputs")
    print(f"SQLite roster reopened, two ordered roles and {sum(map(len, invalid.values()))} invalid replies checked")


if __name__ == "__main__":
    check(sys.argv[1])
