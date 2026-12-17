"""Cross-check synthetic lesson messages in Java and Python without networking."""

import subprocess
import sys
from base64 import b64decode, b64encode
from pathlib import Path

from pwm.protocol.catalog import command_type
from pwm.protocol.roles import game_ticket


def check(classpath):
    """Run the lesson parser against fresh catalog fixtures and decode its reply.

    Args:
        classpath: Compiled lesson jar and the pinned Java lite runtime.

    Raises:
        subprocess.CalledProcessError: Java failed a positive or negative case.
        ValueError: The generated request differs from the Python model.
    """
    welcome = command_type(10001)
    accepted = command_type(10003)
    opening = welcome(f1=123, f2=9999).SerializeToString()
    result = accepted(f1=0, f38=True).SerializeToString()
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
    args.extend(b64encode(body).decode("ascii") for body in (opening, result))
    args.extend(kind + b64encode(body).decode("ascii") for kind, bodies in invalid.items() for body in bodies)
    output = subprocess.run(args, check=True, stdout=subprocess.PIPE)
    payload = b64decode(output.stdout.strip(), validate=True)
    expected = command_type(10002)(f6="lesson-example")
    if payload != expected.SerializeToString() or game_ticket(payload) != b"lesson-example":
        raise ValueError("Unexpected lesson login projection")
    print("Validated 10001, 10002, 10003 and rejected malformed lesson inputs")


if __name__ == "__main__":
    check(sys.argv[1])
