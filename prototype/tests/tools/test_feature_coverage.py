"""Verify that support progress and changes to the target scope stay distinct."""

import unittest

from feature_coverage import Action, compare_actions, count_support, parse_ledger

HEADER = """
| Уровень | Описание |
|---|---|
| Стенд | Тест |

| ID | Группа | Действие | Цель | Уровень | Что подтверждено и где ограничение |
|---|---|---|---|---|---|
"""


class FeatureCoverageTest(unittest.TestCase):
    """Test the ledger entries used to publish the next progress snapshot."""

    def test_action_counts_exclude_candidates_even_when_tested(self):
        """An optional original mechanic does not inflate support totals."""
        actions = parse_ledger(
            HEADER
            + """| `bag-sort` | `PW-BAG` | Сортировать | Учтено | Global | [Проверка](inventory.md) |
| `bag-tabs` | `PW-BAG` | Фильтровать | Учтено | Стенд | [Тест](../prototype/tests/game/test_global_game.py) |
| `bag-optional-tab` | `PW-BAG` | Открыть вкладку | Уточнить | Стенд | [Тест](../prototype/tests/game/test_global_game.py) подтверждает учебную вкладку |
| `quest-turn-in` | `PW-QUEST` | Сдать задание | Учтено | Сверено | [Прогон](quest-runtime.md) |
"""
        )
        levels, candidates = count_support(actions)
        self.assertEqual(levels, {("PW-BAG", "Global"): 1, ("PW-BAG", "Стенд"): 1, ("PW-QUEST", "Сверено"): 1})
        self.assertEqual(candidates, {"PW-BAG": 1})

    def test_release_scope_preserves_validation_and_separates_voice_from_text(self):
        """Keep deferred voice candidates out of the text release without hiding errors."""
        ledger = (
            HEADER
            + """| chat-party | PW-CHAT | Написать | Учтено | Стенд | [Чат](chat.md) |
| chat-voice-army | PW-CHAT | Позвонить | Уточнить | Открыто | Нет комнаты |
| chat-speech-to-text | PW-CHAT | Надиктовать | Учтено | Открыто | Нет распознавания |
"""
        )
        current = parse_ledger(ledger, release="v0.1")
        later = parse_ledger(ledger, release="v0.2")
        self.assertEqual(set(current), {"chat-party"})
        self.assertEqual(set(later), {"chat-voice-army", "chat-speech-to-text"})
        self.assertEqual(current | later, parse_ledger(ledger))
        with self.assertRaises(ValueError):
            parse_ledger(ledger.replace("chat-voice-army", "chat-speech-to-text"), release="v0.1")

    def test_comparison_distinguishes_progress_and_scope_changes(self):
        """Compare pre-existing target actions by ID even when titles change."""
        pending = Action("PW-QUEST", "Сдать задание", "Учтено", "Открыто")
        candidate = Action("PW-BAG", "Открыть вкладку", "Уточнить", "Стенд")
        unknown = Action("PW-BAG", "Открыть вкладку", "Уточнить", "Открыто")
        before = {"branch": pending, "unused": pending, "tab": candidate, "possible": unknown}
        after = {
            "branch": Action("PW-QUEST", "Сдать этап", "Учтено", "Global"),
            "tab": Action("PW-BAG", candidate.title, "Учтено", "Стенд"),
            "new": Action("PW-BAG", "Фильтровать", "Учтено", "Сверено"),
            "possible": candidate,
        }
        self.assertEqual(
            compare_actions(before, after),
            [
                "- `branch` — Открыто → Global.",
                "- `new` добавлено в реестр (Учтено, Сверено).",
                "- `possible` — Открыто → Стенд (применимость уточняется).",
                "- `tab` изменение цели — Уточнить → Учтено.",
                "- `unused` исключено из реестра (Учтено, Открыто).",
            ],
        )

    def test_scope_and_level_can_change_together(self):
        """Show both changes when an action enters or leaves the target scope."""
        candidate = {"tab": Action("PW-BAG", "Открыть вкладку", "Уточнить", "Открыто")}
        confirmed = {"tab": Action("PW-BAG", "Открыть вкладку", "Учтено", "Global")}
        self.assertEqual(
            compare_actions(candidate, confirmed),
            [
                "- `tab` изменение цели — Уточнить → Учтено.",
                "- `tab` — Открыто → Global.",
            ],
        )
        self.assertEqual(
            compare_actions(confirmed, candidate),
            [
                "- `tab` изменение цели — Учтено → Уточнить.",
                "- `tab` — Global → Открыто (применимость уточняется).",
            ],
        )

    def test_invalid_or_duplicate_entries_do_not_produce_counts(self):
        """Reject rows whose stable ID or support category cannot be counted."""
        row = "| bag-sort | PW-BAG | Сортировать | Учтено | Global | [Проверка](inventory.md) |\n"
        for data in (row + row, row.replace("Global", "почти"), row.replace("bag-sort", "bag sort")):
            with self.subTest(data=data), self.assertRaises(Exception) as rejected:
                parse_ledger(HEADER + data)
            self.assertIn("invalid or duplicate action", str(rejected.exception))
        with self.assertRaises(Exception) as rejected:
            parse_ledger(HEADER + row.replace("[Проверка](inventory.md)", "Без ссылки"))
        self.assertIn("has no evidence link", str(rejected.exception))
