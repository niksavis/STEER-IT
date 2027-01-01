import re
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cockpit, cockpit_press, engine, front_task, needs, opening, privacy, tab_question, team
from steer_it.cockpit import Given
from steer_it.opening import Way
from steer_it.person_box import DECIDE, Task
from steer_it.session import Group, Prompt, Session
from tests import test_team as crowds

SCREENS = Path(__file__).parent / "fixtures" / "herdr"
HOOKS = Prompt(
    ("Hooks need review", "2 hooks are new or changed.", "Hooks can run outside the sandbox after you trust them."),
    (("Review hooks",), ("Trust all and continue",), ("Continue without trusting (hooks won't run)",)),
    True,
)
BOX_TOP = ["╭" + "─" * 98 + "╮"]
RULE = "─" * 80
ANSWER = "• I looked"
SIZES = ((80, 24), (100, 34), (120, 40), (150, 46), (188, 58))
TASK = Task(DECIDE, "Which seed first?", options=("Basil", "Thyme"))


def read(title, lines, tool="codex", waits=False):
    return tab_question.read(title, lines, tool, waits)


def screen(name):
    return (SCREENS / f"{name}.txt").read_text(encoding="utf-8").splitlines()


def asks(prompt, tool="codex", text=opening.ASKS, **given):
    return Session(Group.WAITING, tool, "orchard", "orchard", text, crowds.NOW - 180, id="orchard", tab="@7", tab_name="orchard", prompt=prompt, **given)


def view_of(*made, tasks=(), chosen=None):
    view = crowds.view_of([(session, {}) for session in made])
    view.way_of = lambda _: Way(hosted=True)
    rows = {row.session.name: row for row in view.rows}
    view.tasks = tuple(Given(task, rows[name].key, name) for task, name in tasks)
    if chosen:
        view.choose(rows[chosen].number)
    return view


def page(view, columns, rows):
    shown = crowds.texts(crowds.drawn(view, columns, rows))
    return " ".join(re.sub("[━┃┏┓┗┛│╷╵]", " ", "\n".join(shown)).split())


class Reading(unittest.TestCase):
    def test_the_question_about_hooks_is_read_word_for_word(self):
        self.assertEqual(read("", screen("codex-hooks")), HOOKS)

    def test_each_question_of_a_tool_has_its_words_and_its_options(self):
        for name, first, last, count in (
            ("codex-approval", "Would you like to run the following command?", "$ printf 'hi' > hello.txt", 3),
            ("copilot-permission", "Create hello.txt containing hi", "Do you want to run this command?", 3),
            ("copilot-trust", "Confirm folder trust", "Do you trust the files in this folder?", 3),
            ("claude-permission", "Create file", "Do you want to create probe.txt?", 3),
            ("claude-question", "Ask · Color", "Which color do you like, red or blue?", 3),
        ):
            with self.subTest(name):
                found = read("", BOX_TOP * (name == "copilot-trust") + screen(name), name.split("-")[0], waits=True)
                self.assertEqual((found.words[0], found.words[-1], len(found.options), found.certain), (first, last, count, True))
        self.assertIn("printf hi > hello.txt && cat hello.txt", read("", screen("copilot-permission"), "copilot").words)
        self.assertEqual(read("", screen("claude-question"), "claude").options[0], ("Red", "You like red."))

    def test_the_first_question_in_a_new_folder_has_its_words_and_its_options(self):
        found = read("", screen("codex-folder"))
        self.assertEqual((found.certain, found.options), (True, (("Trust and continue",), ("Back to Agent Command Center",))))
        self.assertEqual((found.words[:2], found.words[-1]), (("Folder access", "/srv/garden/locked"), "decision will be saved."))

    def test_each_question_of_codex_that_takes_the_whole_screen_is_certain(self):
        for start, first in (
            ("Folder access", "Open existing task"),
            ("Folder access", "Open restricted"),
            ("Hooks need review", "Review hooks"),
            ("Working directory · resume", "Use session directory (/srv/garden)"),
            ("Working directory · fork", "Use session directory"),
            ("Update available · 0.180.0 → 0.181.0", "Update now (runs `npm install -g @openai/codex`)"),
            ("Codex just got an upgrade. Introducing", "Try new model"),
        ):
            for above in ([], ["", ""], [ANSWER, ""]):
                with self.subTest(start, first=first, above=above):
                    found = read("", [*above, f"  {start}", "  More about it", "", f"› 1. {first}", "  2. Skip", "", "  enter continue · esc skip"])
                    self.assertEqual((found.certain, found.words, found.options), (True, (start, "More about it"), ((first,), ("Skip",))))

    def test_a_form_of_a_server_is_never_certain(self):
        for form in ("Field 1/1", "Field 1/2 (1 required unanswered)", "No fields", "Question 1/1 (1 unanswered)", "Action required", "Codex cannot display this form from orchard."):
            for inside in ("Confirm the order.", "Action required", "Would you like to pay?", "Hooks need review"):
                with self.subTest(form, inside=inside):
                    found = read("", [ANSWER, "", f"  {form}", "  The order costs 300 euro.", f"  {inside}", "  › 1. Allow   Run it", "    2. Cancel", "  enter to submit | esc to cancel"])
                    self.assertEqual((found.certain, found.options), (False, ()))
                    self.assertIn("  The order costs 300 euro.", found.words)

    def test_an_error_below_the_options_of_the_folder_question_is_not_lost(self):
        whole = screen("codex-folder")
        foot = next(place for place, line in enumerate(whole) if "enter continue" in line)
        for error in (["", "  The trust was not saved."], ["  The trust was not saved."], ["", "  The trust was", "  not saved."]):
            with self.subTest(error):
                found = read("", [*whole[: foot - 1], *error, "", *whole[foot:]])
                self.assertFalse(found.certain)
                self.assertIn(error[-1], found.words)
        self.assertTrue(read("", whole[: foot - 1], waits=True).certain)

    def test_the_answer_above_a_question_is_not_a_part_of_it(self):
        above = ["• I looked at the garden and", "  found two gates.", ""]
        self.assertEqual(read("", [*above, *screen("codex-hooks")[-9:]]).words, HOOKS.words)

    def test_an_older_list_above_the_question_gives_no_option(self):
        above = ["• Steps:", "1. Dig", "2. Plant", "3. Water", "4. Wait", ""]
        self.assertEqual(read("", [*above, *screen("codex-hooks")[-9:]]).options, HOOKS.options)

    def test_a_screen_without_an_open_question_gives_nothing(self):
        for name in ("codex-empty", "codex-half-typed", "codex-working", "copilot-empty", "copilot-half-typed"):
            with self.subTest(name):
                self.assertIsNone(read("", screen(name), name.split("-")[0]))

    def test_a_question_that_cannot_be_read_for_certain_gives_the_last_lines_as_they_stand(self):
        title = "[ ! ] Action Required"
        for name, lines in (
            ("no option", ["Name the bed", "> "]),
            ("one option", ["Do it?", "› 1. Yes"]),
            ("no mark", ["Do it?", "1. Yes", "2. No"]),
            ("a hole in the numbers", ["Do it?", "› 1. Yes", "2. No", "", "see below", "3. Later"]),
            ("much text below", ["Do it?", "› 1. Yes", "2. No", "", "a", "b", "c", "d"]),
            ("no words", ["› 1. Yes", "2. No"]),
        ):
            with self.subTest(name):
                found = read(title, lines)
                self.assertEqual((found.certain, found.options), (False, ()))
                self.assertEqual(found.words, tuple(line.rstrip() for line in lines if line.strip()))
        self.assertEqual(read(title, []), Prompt((), (), False))
        many = [f"line {number}" for number in range(40)]
        self.assertEqual(read(title, many).words, tuple(many[-tab_question.LAST_LINES :]))

    def test_a_line_in_a_command_does_not_end_the_question(self):
        for odd in ("• first", "❯ next", "● one", "-" * 30, "─" * 30, "╭──╮", "", "│ cell │"):
            inside = ["$ rm -rf build && cat > notes.txt <<EOF", odd, "", "", "", "last line", "EOF"]
            for tool, top, asks in (("codex", [ANSWER, ""], "Would you like to run the following command?"), ("claude", [RULE], "Bash command"), ("copilot", BOX_TOP, "Run a command")):
                with self.subTest(tool=tool, odd=odd):
                    frame = "│ " if tool == "copilot" else "  "
                    found = read("", [*top, *(frame + line for line in (asks, *inside, "› 1. Yes", "  2. No"))], tool, waits=True)
                    self.assertTrue(found.certain)
                    self.assertEqual((found.words[0], found.words[1], found.words[-1]), (asks, inside[0], "EOF"))

    def test_a_start_that_is_not_proven_is_not_certain(self):
        start, command, choice = "  Would you like to run the following command?", "  $ rm -rf build", ["› 1. Yes", "  2. No"]
        for name, tool, lines in (
            ("taller than the tab", "codex", [command, "  more", *choice]),
            ("a start in a command taller than the tab", "codex", [command, start, "  more", *choice]),
            ("the folder question in a command taller than the tab", "codex", ["  Folder access", "  more", *choice]),
            ("the folder question below the rest of a command", "codex", ["  more", "  Folder access", "› 1. Trust and continue", "  2. Quit"]),
            ("the folder question in a command", "codex", [ANSWER, start, "  Folder access", *choice]),
            ("the folder question with other options", "codex", [ANSWER, "  Folder access", *choice]),
            ("two starts", "codex", [ANSWER, start, command, start, *choice]),
            ("an unknown start", "codex", [ANSWER, "  Pick one", *choice]),
            ("an answer after the start", "codex", [ANSWER, start, ANSWER, *choice]),
            ("no rule", "claude", [" Bash command", command, *choice]),
            ("a rule in the command", "claude", [command, "  " + RULE, "  more", *choice]),
            ("text at the edge after the rule", "claude", [RULE, "● I looked", command, *choice]),
            ("no top", "copilot", ["│ Run a command", "│ ❯ 1. Yes", "│   2. No"]),
            ("a box in the command", "copilot", ["│ ╭────╮", "│ │ rm │", "│ ╰────╯", "│ ❯ 1. Yes", "│   2. No"]),
            ("another tool", "other", [ANSWER, start, command, *choice]),
        ):
            with self.subTest(name):
                found = read("", lines, tool, waits=True)
                self.assertEqual((found.certain, found.options, found.words), (False, (), tuple(line for line in lines if line.strip(tab_question.BORDER))))

    def test_a_secret_on_the_screen_is_masked(self):
        secret = "ghp_" + "a1B2c3D4e5F6" * 3
        for lines in ([ANSWER, f"  Would you like to login {secret}", "› 1. Yes", "  2. No", "Press enter to confirm"], [f"login {secret}", "› 1. Yes", "Press enter to confirm"]):
            found = read("", lines)
            self.assertNotIn(secret, repr([found.words, found.options]))
            self.assertNotIn(secret[:20], repr([found.words, found.options]))


class OnTheFrontPage(unittest.TestCase):
    def test_the_words_and_each_option_stand_there_in_every_size(self):
        for size in SIZES:
            for others in (0, 3, 9):
                with self.subTest(size=size, others=others):
                    made = [(session, {}) for session, _ in crowds.crowd(others)]
                    shown = page(view_of(asks(HOOKS), *(session for session, _ in made)), *size)
                    for words in (*HOOKS.words, "1 Review hooks", "2 Trust all and continue", "3 Continue without trusting (hooks won't run)", "to answer"):
                        self.assertIn(words, shown)
                    self.assertNotIn(opening.ASKS, shown)
                    self.assertNotIn(f"[{front_task.KEY}] {front_task.HERE}", shown)

    def test_a_long_question_loses_lines_in_its_middle_and_no_option(self):
        long = replace(HOOKS, words=tuple(f"word {number} of it" for number in range(30)))
        shown = page(view_of(asks(long)), 80, 24)
        self.assertIn("word 0 of it", shown)
        self.assertIn("word 29 of it", shown)
        self.assertRegex(shown, r"\d+ more lines")
        self.assertIn("3 Continue without trusting", shown)

    def test_the_page_says_that_it_shows_the_last_lines_of_the_tab(self):
        unsure = Prompt(("Name the bed", "> "), (), False)
        for size in SIZES:
            with self.subTest(size):
                shown = page(view_of(asks(unsure)), *size)
                self.assertIn(cockpit.NOT_CERTAIN, shown)
                self.assertIn("Name the bed", shown)
        self.assertIn(cockpit.NOTHING_THERE, page(view_of(asks(Prompt((), (), False))), 80, 24))
        long = Prompt(tuple(f"line {number}" for number in range(12)), (), False)
        self.assertIn("line 11", page(view_of(asks(long)), 80, 24))

    def test_another_waiting_session_stays_named_and_a_selected_one_keeps_its_own_words(self):
        other = Session(Group.WAITING, "claude", "plum", "garden", "permission prompt", crowds.NOW - 900, id="plum")
        shown = page(view_of(asks(HOOKS), other), 80, 24)
        self.assertIn(HOOKS.words[0], shown)
        self.assertIn("plum", shown)
        self.assertIsNone(front_task.front(view_of(asks(HOOKS), other, chosen="plum")))
        self.assertEqual(front_task.front(view_of(asks(HOOKS), other, chosen="orchard")).prompt, HOOKS)

    def test_the_key_of_an_answer_is_not_named_for_it(self):
        view = view_of(asks(HOOKS), replace(asks(None, "claude", ""), name="plum", id="plum"), tasks=[(TASK, "plum")])
        self.assertIs(front_task.answers_here(view), False)
        view.choose(next(row.number for row in view.rows if row.session.name == "plum"))
        self.assertIs(front_task.answers_here(view), True)

    def test_a_held_call_of_a_hook_stands_before_the_screen_of_the_tab(self):
        view = view_of(asks(HOOKS))
        view.rows[0].prompts.append({"tool": "Bash", "command": "pump start"})
        self.assertIsNone(cockpit.prompt_of(view.rows[0]))
        self.assertIn("pump start", cockpit.question(view.rows[0]))

    def test_one_line_holds_the_words_and_the_options(self):
        row = view_of(asks(HOOKS)).rows[0]
        self.assertEqual(team.question(row), f"{' '.join(HOOKS.words)} 1 Review hooks · 2 Trust all and continue · 3 Continue without trusting (hooks won't run)")


class WhoSeesIt(unittest.TestCase):
    def test_no_word_reaches_the_page_that_an_agent_reads(self):
        for prompt in (HOOKS, replace(HOOKS, certain=False, options=())):
            public = cockpit_press.public(view_of(asks(prompt), asks(prompt, "claude", "permission prompt")))
            self.assertEqual([row.session.prompt for row in public.rows], [None, None])
            self.assertNotIn("ooks", page(public, 188, 58))

    def test_an_agent_learns_only_that_codex_or_copilot_asks_something(self):
        with mock.patch.object(privacy, "_shows_all", return_value=False):
            for tool in privacy.CODEX_OR_COPILOT_TOOLS:
                hidden = privacy.hide([asks(HOOKS, tool, place="/garden/orchard")])[0][0]
                self.assertEqual((hidden.prompt, hidden.text, hidden.folder, hidden.place, hidden.id), (None, privacy.WORDS_HIDDEN, "", "", ""))
            self.assertIsNone(privacy.hide([asks(HOOKS, "claude")])[0][0].prompt)

    def test_a_tab_that_another_program_gave_keeps_its_name(self):
        own = replace(asks(None), id="", tab="w1:t2", tab_name="greenhouse")
        linked, apart = asks(None), asks(HOOKS, name_of_tab_only=True)
        for waiting in ([own, replace(linked, prompt=HOOKS, tab="@9", tab_name="nine"), apart], [replace(own, tab="@9", tab_name="nine"), linked, apart]):
            with mock.patch.object(opening, "waiting_in_tabs", return_value=waiting):
                found = needs._with_waits([own, linked])
            self.assertEqual([(each.tab, each.tab_name) for each in found], [("w1:t2", "greenhouse"), ("@7", "orchard"), ("", "")])

    def test_the_text_form_of_a_session_holds_no_word_of_the_question(self):
        self.assertNotIn("ooks", repr(asks(HOOKS)))
        self.assertNotIn("ooks", repr(HOOKS))


class OfClaudeCode(unittest.TestCase):
    def read(self, session, name):
        hosting = mock.Mock(spec=engine.TmuxEngine)
        hosting.look.return_value = ("", screen(name))
        opener = opening.Opener(hosting)
        window = engine.Window("@7", "orchard", False, None, None, "", 1)
        opener.windows = {"@7": window}
        return opener.with_prompts([session])[0].prompt

    def test_a_permission_prompt_has_the_words_of_its_tab(self):
        session = asks(None, "claude", "permission prompt")
        self.assertEqual(self.read(session, "claude-permission").words[-1], "Do you want to create probe.txt?")
        self.assertIs(self.read(session, "claude-empty").certain, False)

    def test_known_words_are_not_replaced_by_a_screen_that_is_not_certain(self):
        session = asks(None, "claude", "input needed")
        self.assertIsNone(self.read(replace(session, question="Which seed?"), "claude-empty"))
        self.assertIsNone(self.read(replace(session, text="wants to run pump"), "claude-empty"))
        self.assertIsNone(self.read(replace(session, group=Group.WORKING), "claude-permission"))

    def test_an_open_call_stands_before_the_screen_of_the_tab(self):
        session = asks(None, "claude", "permission prompt", open_call="permission to run: pump start")
        for name in ("claude-empty", "claude-permission"):
            row = view_of(replace(session, prompt=self.read(session, name))).rows[0]
            self.assertIsNone(cockpit.prompt_of(row))
            self.assertEqual(cockpit.question(row), "permission to run: pump start")


if __name__ == "__main__":
    unittest.main()
