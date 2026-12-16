"""Verify the archive checker accepts and rejects observable outcomes."""

import json
import subprocess
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

EXPERIMENTS = Path(__file__).resolve().parents[3] / "experiments"
CAPTURES = EXPERIMENTS.parent / "research/screenshots/auto-combat"
TARGET = CAPTURES / "level-7-trace.jsonl"
CONTROLS = CAPTURES / "5582-controls.jsonl"


class AutoBattleArchiveTest(unittest.TestCase):
    def run_checker(self, target=TARGET, controls=CONTROLS):
        """Run the command against the specified saved evidence files."""
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(EXPERIMENTS / "verify_auto_battle_archive.py"),
                "--with-target",
                str(target),
                "--controls",
                str(controls),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_saved_traces_report_their_observed_windows(self):
        """Report all three counts and distinguish an unobserved follow-up."""
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "with_target": {"attack_requests": 24, "at_stop_timestamp": 1, "quiet_after_stop_seconds": 33},
                "without_target": {"attack_requests": 0, "active_seconds": 23.483},
                "without_skill": {"attack_requests": 0, "active_seconds": 105.551},
            },
        )

    def test_rejects_late_attacks_and_an_incomplete_stop_window(self):
        """Reject later attacks, reversed boundary rows and truncated captures."""
        lines = TARGET.read_text(encoding="utf-8").splitlines()
        last_attack, end = map(json.loads, lines[-2:])
        late_attack = last_attack | {"time": end["time"]}
        short_end = end | {"time": last_attack["time"]}
        variants = {
            "later attack": [*lines[:-2], json.dumps(late_attack), lines[-1]],
            "missing stop observation": lines[:-1],
            "short observation": [*lines[:-1], json.dumps(short_end)],
            "reversed same-second rows": [*lines[:-3], lines[-2], lines[-3], lines[-1]],
        }
        with TemporaryDirectory() as temporary:
            modified = Path(temporary) / "target.jsonl"
            for label, rows in variants.items():
                with self.subTest(label=label):
                    modified.write_text("\n".join(rows) + "\n", encoding="utf-8")
                    result = self.run_checker(target=modified)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("error: Target trace", result.stderr)

    def test_rejects_attacks_in_a_negative_control_or_missing_setup(self):
        """Reject negative traces that contain an attack or lack the empty skill list."""
        lines = CONTROLS.read_text(encoding="utf-8").splitlines()
        attack = json.loads(lines[2]) | {"packet": 12890}
        variants = {
            "unexpected attack": [*lines[:3], json.dumps(attack), *lines[3:]],
            "missing skill reset": [*lines[:4], *lines[5:]],
        }
        with TemporaryDirectory() as temporary:
            modified = Path(temporary) / "controls.jsonl"
            for label, rows in variants.items():
                with self.subTest(label=label):
                    modified.write_text("\n".join(rows) + "\n", encoding="utf-8")
                    result = self.run_checker(controls=modified)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("error: Control trace", result.stderr)

    def test_live_runs_must_report_the_expected_activity_and_a_complete_stop_window(self):
        """Check variable active counts and require zero requests after the recorded stop."""
        start = datetime(2030, 1, 1, tzinfo=UTC)

        def row(seconds, **fields):
            """Write one synthetic probe row at a known offset."""
            return {"time": (start + timedelta(seconds=seconds)).isoformat(), **fields}

        def save(folder, case, rows):
            """Store ordered probe rows in the file consumed by the command."""
            (folder / f"{case}.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")

        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            on = row(1, event="game_auto_probe_state", active=True)
            off = row(3, event="game_auto_probe_state", active=False)
            attack = row(2, event="game_auto_probe_attack_attempt", target_id=19)
            end = row(36, event="lab_trace_observation_end")
            for case, target, skill in (
                ("with_target", 19, 7),
                ("without_target", None, 7),
                ("without_skill", 19, None),
            ):
                setup = row(0, event="lab_autobattle_fixture", target=target, skill=skill)
                active = [attack] if target is not None and skill is not None else []
                save(folder, case, [setup, on, *active, off, end])

            command = [sys.executable, "-B", str(EXPERIMENTS / "verify_auto_battle_archive.py"), "--live", str(folder)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads(result.stdout),
                {
                    case: {"attack_requests": count, "active_seconds": 2, "quiet_after_stop_seconds": 33}
                    for case, count in (("with_target", 1), ("without_target", 0), ("without_skill", 0))
                },
            )

            setup = row(0, event="lab_autobattle_fixture", target=19, skill=None)
            for label, rows in {
                "active request": [setup, on, attack, off, end],
                "request after the stop row": [setup, on, off, attack | {"time": off["time"]}, end],
                "invalid on state": [setup, on | {"active": 1}, off, end],
                "quiet window incomplete": [setup, on, off, row(35, event="lab_trace_observation_end")],
                "missing observation marker": [setup, on, off, row(36, event="other")],
            }.items():
                with self.subTest(case=label):
                    save(folder, "without_skill", rows)
                    result = subprocess.run(command, capture_output=True, text=True, timeout=10)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("error: without_skill", result.stderr)
