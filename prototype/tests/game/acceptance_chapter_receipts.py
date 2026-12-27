"""Check previous and reciprocal entrances against isolated saved mission states."""

from acceptance_profile import load_profile, serve_profile
from test_global_game import ACCOUNTS

from pwm.db import missions


def test_each_chapter_accepts_either_paid_history_only(tmp_path):
    """Treat both older saves and new arrivals as earned receipts.

    Args:
        tmp_path: Disposable world database directory.
    """
    pairs = {
        2394: (2384, 2393),
        3316: (3258, 3315),
        3400: (3395, 3399),
        4822: (4823, 4821),
        4823: (4545, 4822),
        4984: (4469, 4983),
    }
    with serve_profile(load_profile(), tmp_path / "chapter.sqlite", ACCOUNTS) as (_, game):
        role = game.create_role("local", "RidgeRoute", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])
        with game.world.transaction(write=True) as db:
            for chapter, entrances in pairs.items():
                quest = game.missions[chapter]
                for parent in entrances:
                    assert not quest.prerequisite_met(db, role["id"])
                    for stage in (missions.ACCEPTED, missions.COMPLETED, missions.TURNED_IN):
                        saved = db.begin_nested()
                        try:
                            assert missions.accept(db, role["id"], parent, stage, None)
                            assert quest.prerequisite_met(db, role["id"]) == (stage == missions.TURNED_IN)
                        finally:
                            saved.rollback()
