"""Check the gameplay queue against issue titles and acceptance checkboxes."""

import unittest

from gameplay_progress import PROGRESS, check_progress


class GameplayProgressTest(unittest.TestCase):
    def setUp(self):
        """Prepare an issue with one blocked, one partial and one accepted criterion."""
        self.row = "| 🟠 | [#5](https://github.com/CPiracy/PWMobile/issues/5) | Run | ⚪ 🟠 🟢 | Verify |"
        self.issue = dict(number=5, state="open", title="🟠 Run", body="- [ ] A\n- [ ] B\n- [x] C")

    def test_actionable_work_precedes_blocked_checks(self):
        """Keep the ticket actionable while a separate check needs the owner."""
        self.assertEqual(check_progress(self.row, [self.issue]), {5: "⚪🟠🟢"})

    def test_release_filter_keeps_other_milestones_under_review(self):
        """Keep deferred criteria open and detect drift outside the selected milestone."""
        second = self.row.replace("#5", "#6").replace("issues/5", "issues/6")
        table = f"### v0.1\n{self.row}\n### v0.2\n{second}"
        issues = [self.issue | dict(number=n, milestone={"title": f"v0.{n - 4} — Test"}) for n in (5, 6)]
        self.assertEqual(check_progress(table, issues, release="v0.1"), {5: "⚪🟠🟢"})
        self.assertEqual(check_progress(table, issues, release="v0.2"), {6: "⚪🟠🟢"})
        self.assertEqual(check_progress(table, issues), {5: "⚪🟠🟢", 6: "⚪🟠🟢"})
        issues[1]["milestone"] = issues[0]["milestone"]
        with self.assertRaisesRegex(ValueError, "#6"):
            check_progress(table, issues, release="v0.1")

    def test_rejects_drift(self):
        """Report changes in the title, state or checklist."""
        for change in (
            dict(title="⚪ Run"),
            dict(title="🟠 🟡 Run"),
            dict(state="closed"),
            dict(body="- [ ] A"),
            dict(body="- [X] A\n- [ ] B\n- [ ] C"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_progress(self.row, [self.issue | change])

    def test_rejects_missing_duplicate_and_inconsistent_rows(self):
        """Reject ambiguous links, colors and duplicated entries."""
        for text in ("", self.row + "\n" + self.row, self.row.replace("🟠 |", "⚪ |", 1), self.row.replace("⚪", "?")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                check_progress(text)

    def test_missing_marked_issue_is_reported(self):
        """Detect a dropped row even when all remaining rows are consistent."""
        with self.assertRaisesRegex(ValueError, "#81"):
            check_progress(self.row, [self.issue, self.issue | dict(number=81)])

    def test_repository_table_has_valid_markers(self):
        """Check the tracked table during normal offline test discovery."""
        self.assertTrue(check_progress(PROGRESS.read_text(encoding="utf-8")))

    def test_completed_issue_keeps_its_place_in_the_table(self):
        """Count accepted criteria after closure."""
        issue = dict(number=5, state="CLOSED", title="🟢 Run", body="- [X] Done")
        self.assertEqual(check_progress(self.row.replace("🟠", "🟢").replace("⚪ 🟢 🟢", "🟢"), [issue]), {5: "🟢"})
