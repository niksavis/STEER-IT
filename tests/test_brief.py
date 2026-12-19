import contextlib
import io
import os
import unittest
from unittest import mock

from steer_it import brief

DAY = "2026-12-10"


def note(text, at="2026-12-10T09:00:00.000000Z", event="r-1#ev-1"):
    return {"at": at, "text": text, "id": event}


NOTES = [
    note("an old note before the handover", at="2026-12-09T08:00:00Z"),
    note("[handover 2026-12-09] made-up handover text", at="2026-12-09T20:00:00Z"),
    note("[goal 2026-12-10 plum]\nGoal: ship the made-up feature\nProof: a made-up check\nDigest: x"),
    note("[goal 2026-12-09 pear]\nGoal: yesterday\nProof: none"),
    note("[exempt 2026-12-10 plum repair plum-7]", event="r-1#ev-9"),
    note("[owner answers 2026-12-10] a made-up owner answer", at="2026-12-10T10:00:00Z"),
    note("a later made-up note", at="2026-12-10T11:00:00Z"),
]


class Brief(unittest.TestCase):
    def test_the_sections_match_orch_brief(self):
        text = brief.render("r-1", NOTES, ["claude plum: vendor idle; reported nothing"], brief.goals(NOTES, DAY), brief.exempt(NOTES, DAY))
        self.assertEqual(
            text,
            "\n".join([
                "record: r-1", "", "handover:", "[handover 2026-12-09] made-up handover text", "",
                "goals of today (1):", "- plum: ship the made-up feature | proof: a made-up check | state: set", "",
                "exempt uses of today (1 of 3):", "- plum: repair for plum-7 (r-1#ev-9)", "",
                "owner items (1):", "- 2026-12-10T10:00 [owner answers 2026-12-10] a made-up owner answer", "",
                "sessions:", "claude plum: vendor idle; reported nothing", "",
                "later notes (4 of 4):",
                "- 2026-12-10T09:00 [goal 2026-12-10 plum]\nGoal: ship the made-up feature\nProof: a made-up check\nDigest: x",
                "- 2026-12-10T09:00 [goal 2026-12-09 pear]\nGoal: yesterday\nProof: none",
                "- 2026-12-10T09:00 [exempt 2026-12-10 plum repair plum-7]",
                "- 2026-12-10T11:00 a later made-up note",
            ]),
        )

    def test_old_notes_are_left_out_to_stay_within_the_limit(self):
        many = [note("[handover x] h"), *(note(f"made-up note {number} " + "w" * 900) for number in range(40))]
        text = brief.render("r-1", many, [], [], [], limit=20_000)
        self.assertLessEqual(len(text.encode()), 20_000)
        self.assertIn("no session has written its state yet", text)
        self.assertRegex(text, r"later notes \((\d+) of 40\):")
        self.assertTrue(text.endswith("older note(s) left out; read them with: tracker show r-1"))
        self.assertIn("made-up note 39", text)
        self.assertNotIn("made-up note 0 ", text)

    def test_a_codex_or_copilot_session_is_refused(self):
        for variable in ("CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID"):
            said = io.StringIO()
            with mock.patch.dict(os.environ, {variable: "t1"}), contextlib.redirect_stderr(said), mock.patch.object(brief, "_notes") as read:
                self.assertEqual(brief.show("r-1", None), 1)
            read.assert_not_called()
            self.assertIn(brief.NOT_IN_CODEX_OR_COPILOT, said.getvalue())


if __name__ == "__main__":
    unittest.main()
