"""Exercise every playable model through the mounted automatic progression table."""

from functools import partial

from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game.global_game import PROGRESSION_STATS


def test_mounted_automatic_levels(tmp_path):
    """Verify every price and stat change, preparing only the ascension mission receipts.

    Args:
        tmp_path: Isolated world database shared by the two server starts.
    """
    profile = load_profile()
    options = profile[-1]
    models = sorted(options["creation_models"])
    assert {profession for profession, _ in models} == set(range(15))
    accounts = {
        f"Trial{chr(65 + job)}{chr(65 + sex)}": f"synthetic-level-account-{index}-playtest-only"
        for index, (job, sex) in enumerate(models)
    }
    serve = partial(serve_profile, profile, tmp_path / "levels.sqlite3", accounts)
    saved = {}
    through = {}

    def check(account, role, expected):
        """Compare only independently calculated attributes with the persistent role.

        Args:
            account: Owner of the role under test.
            role: Stored character identifier.
            expected: Expected numeric progression and resource values.
        """
        row = game.role(account, role)
        assert {key: row[key] for key in expected} == expected, (account, row["profession"])

    with serve() as (web, game):
        auto = game.automatic_progression
        assert auto is not None
        limit = game.level_limits.max_auto_level
        for account, (profession, sex) in zip(accounts, models, strict=True):
            role = game.create_role(account, account, {2: sex, 3: profession}, [])["id"]
            start = options["starting_stats"][f"{profession}:{sex}"]
            expected = {key: start[key] for key in PROGRESSION_STATS}
            expected.update(level=1, experience=0, hp=start.get("hp", start["max_hp"]), mp=start["max_mp"])
            check(account, role, expected)
            rules = auto.rules.get(profession, {})
            level = 1
            while level < limit and level in rules:
                required, increases = rules[level]
                if required > 1:
                    assert game.grant_experience(account, role, required - 1)
                    check(account, role, dict(expected, experience=required - 1))
                assert game.grant_experience(account, role, 1)
                gate = game.ascension_gates.get(level)
                if gate is not None:
                    check(account, role, dict(expected, experience=required))
                    assert game.advance_level(account, role) is None
                    with web.transaction(write=True) as db:
                        assert missions.accept(db, role, gate, missions.TURNED_IN, None)
                    assert game.advance_level(account, role) is not None
                    assert game.advance_level(account, role) is None
                for key, amount in increases.items():
                    expected[key] += amount
                level += 1
                expected["level"] = level
                if gate is None:
                    expected.update(hp=expected["max_hp"], mp=expected["max_mp"])
                check(account, role, expected)
            through[profession] = level
            assert game.grant_experience(account, role, 1)
            saved[account, role] = dict(expected, experience=1)
            check(account, role, saved[account, role])
            print(
                f"Model {profession}:{sex} reached {level} with {len(game.ascension_gates)} manual crossings",
                flush=True,
            )
    with serve() as (_, game):
        for (account, role), expected in saved.items():
            check(account, role, expected)
    assert min(through.values()) == limit, (limit, through)
