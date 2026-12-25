import unittest
from pathlib import Path

from steer_it import dialog

FIXTURES = Path(__file__).parent / "fixtures" / "herdr"
RULE = "─" * 100
CODEX_START = """
Hooks need review
2 hooks are new or changed.
Hooks can run outside the sandbox after you trust them.

› 1. Review hooks
  2. Trust all and continue
  3. Continue without trusting (hooks won't run)

enter confirm · esc skip
"""
CODEX_MENU_ABOVE_THE_LINE = f"""
  Your 2026 Codex Recap

› Watch now
  Don't ask again for 2026

  ↑↓ choose · enter select · esc dismiss · type to continue
{RULE}
› Ask Codex to do anything
{RULE}
  Astra high · Standard · Ready · orchard · Context 0% used
  ← for agents · ? for shortcuts
"""
CODEX_LIST_IN_THE_ANSWER = f"""
• Press enter to confirm each step:

  1. Water the trees
  2. Pick the fruit

{RULE}
› 1. do the first step
{RULE}
  Astra high · Standard · Ready · orchard · Context 0% used
"""


def saved(name: str) -> list[str]:
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8").split("\n")


class Waits(unittest.TestCase):
    def test_each_saved_question_of_codex_and_copilot_waits_for_the_person(self):
        for name in ("codex-approval", "copilot-permission", "copilot-trust"):
            with self.subTest(name):
                self.assertTrue(dialog.waits("", saved(name)))
                self.assertTrue(dialog.waits("", [*saved(name), "", "", ""]))
        self.assertTrue(dialog.waits("", CODEX_START.split("\n")))

    def test_an_input_line_below_a_menu_does_not_wait(self):
        for name in ("codex-empty", "codex-half-typed", "codex-working", "copilot-empty", "copilot-half-typed"):
            with self.subTest(name):
                self.assertFalse(dialog.waits("orchard", saved(name)))
        for screen in (CODEX_MENU_ABOVE_THE_LINE, CODEX_LIST_IN_THE_ANSWER, "", "\n\n"):
            with self.subTest(screen=screen):
                self.assertFalse(dialog.waits("orchard", screen.split("\n")))

    def test_a_footer_without_a_numbered_choice_does_not_wait(self):
        self.assertFalse(dialog.waits("", ["Do it?", "Press enter to continue"]))
        self.assertFalse(dialog.waits("", ["› 1. old choice", *map(str, range(dialog.NEAR)), "Press enter to continue"]))

    def test_the_title_of_codex_says_that_it_waits_whatever_the_screen_shows(self):
        for title in ("[ . ] Action Required | Run touch command | orchard", "[ ! ] Action Required"):
            with self.subTest(title):
                self.assertTrue(dialog.waits(title, []))
        for title in ("Action Required", "orchard | [ . ] Action Required", "[ . ] Working | orchard", "[ . ] Action Requiredness"):
            with self.subTest(title):
                self.assertFalse(dialog.waits(title, []))


if __name__ == "__main__":
    unittest.main()
