import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, move, role, start_values, take_over

SECRET = "sesame"


class Printed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / ".git").mkdir()
        (self.root / ".steer-it").mkdir()
        (self.root / ".steer-it" / "workspace.toml").write_text("")
        for patch in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}), mock.patch.object(role, "_program", return_value="/opt/bin/steer")):
            patch.start()
            self.addCleanup(patch.stop)

    def shown(self, *given):
        options, _ = move._options(list(given))
        offer = move.Offer("made-up-id", "plum", str(self.root), options=tuple(options))
        words = shlex.split(move.by_hand(offer))
        return words[words.index("--permission-mode=manual") + 1 :], move.leaves_out(offer)

    def started(self, kind, program="/opt/bin/steer"):
        with mock.patch.object(role, "_program", return_value=program):
            return role.task("claude", {"role": kind}, self.root)

    def test_each_option_that_can_hold_a_secret_is_named_and_not_shown(self):
        inline = json.dumps({"mcpServers": {"a": {"env": {"KEY": SECRET}}}})
        for given, named in (
            (("--allowedTools", "Read", f"Bash(curl -H {SECRET})"), "--allowedTools"),
            (("--allowedTools", "Read", f"log in as plum with {SECRET}"), "--allowedTools"),
            ((f"--allowedTools=-Bash(curl {SECRET})",), "--allowedTools"),
            (("--disallowed-tools", f"Bash(curl {SECRET}:*)"), "--disallowed-tools"),
            (("--system-prompt", f"Use {SECRET}"), "--system-prompt"),
            (("--append-system-prompt", f"Use {SECRET}"), "--append-system-prompt"),
            ((f"--append-system-prompt={SECRET}",), "--append-system-prompt"),
            (("--agents", json.dumps({"a": {"description": "b", "prompt": SECRET}})), "--agents"),
            (("--mcp-config", inline), "the inline part of --mcp-config"),
            (("--mcp-config", f"https://plum:{SECRET}@example.invalid"), "the inline part of --mcp-config"),
            (("--settings", json.dumps({"env": {"KEY": SECRET}})), "the env of --settings"),
            (("--settings", json.dumps({"apiKeyHelper": f"echo {SECRET}"})), "the apiKeyHelper of --settings"),
            (("--settings", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"curl {SECRET}"}]}]}})), "the hooks of --settings"),
        ):
            with self.subTest(named=named):
                words, said = self.shown(*given, "--model", "small")
                self.assertEqual(words, ["--model", "small"])
                self.assertIn(f"add {named} yourself, which STEER-IT leaves out because a secret can be in it", said)
                self.assertNotIn(SECRET, said)

    def test_each_option_that_holds_no_secret_stays(self):
        settings = json.dumps({"env": {"BASICLY_TRACKER_SESSION": "plum"}, "autoCompactWindow": 200000})
        given = ["--model", "small", "--effort", "high", "--agent", "fig", "--setting-sources", "user", "--fallback-model", "tiny", "--autocompact", "300k", "--plugin-dir", "plug"]
        given += ["--add-dir", "one", "two", "--mcp-config", "tools.json", "more.json", "--allowedTools", "Read", "Edit,Write Grep", "mcp__plum__*", "--tools", "", "--strict-mcp-config", "--settings", settings]
        self.assertEqual(self.shown(*given), (given, ""))

    def test_what_is_free_of_secrets_stays_beside_what_is_left_out(self):
        settings = {"env": {"BASICLY_TRACKER_SESSION": "plum", "KEY": SECRET}, "autoCompactWindow": 200000, "permissions": {"deny": [SECRET]}}
        words, said = self.shown("--settings", json.dumps(settings), "--mcp-config", '{"a": 1}', "tools.json", "--allowedTools", f"Bash({SECRET})", "Read")
        self.assertEqual(words[::2], ["--settings", "--mcp-config"])
        self.assertEqual((json.loads(words[1]), words[3]), ({"env": {"BASICLY_TRACKER_SESSION": "plum"}, "autoCompactWindow": 200000}, "tools.json"))
        self.assertIn("add the env of --settings and the permissions of --settings and the inline part of --mcp-config and --allowedTools yourself", said)

    def test_the_guard_and_the_text_of_a_role_stay_as_steer_it_wrote_them(self):
        for program in ("/opt/bin/steer", "/opt/bin/steer-it"):
            with self.subTest(program=program):
                own = self.started("orchestrator", program)
                given = ["--settings", json.dumps({"env": {"BASICLY_TRACKER_SESSION": "plum"}, "hooks": json.loads(own["hooks"])}), "--append-system-prompt", f"{own['system']}\n{claude.facts.NOTICE}\n{claude.facts.TO_THE_PERSON}"]
                self.assertIn("orchestrator guard", given[1])
                self.assertEqual(self.shown(*given), (given, ""))
                own = self.started("overseer", program)
                given = ["--agent", own["agent"], "--agents", own["agents"], "--append-system-prompt", f"{claude.facts.NOTICE}\n{claude.facts.TO_THE_PERSON}"]
                self.assertEqual(self.shown(*given), (given, ""))

    def test_the_hooks_and_the_sentence_that_bring_messages_stay_as_steer_it_wrote_them(self):
        for kind in ("worker", "orchestrator"):
            with self.subTest(kind=kind), mock.patch.object(role, "_program", return_value="/opt/bin/steer"):
                words = take_over.options([], kind, str(self.root))
                texts = words[words.index("--append-system-prompt") + 1]
                self.assertIn(take_over.bring.TOLD, texts)
                given = ["--settings", words[words.index("--settings") + 1], "--append-system-prompt", texts]
                self.assertEqual(self.shown(*given), (given, ""))
                given[-1] += f" {SECRET}"
                self.assertEqual(self.shown(*given)[0], given[:2])

    def test_a_changed_guard_or_text_of_a_role_is_only_named(self):
        own = self.started("orchestrator")
        hooks = json.loads(own["hooks"]) | {"SessionEnd": [{"hooks": [{"type": "command", "command": SECRET}]}]}
        words, said = self.shown("--settings", json.dumps({"hooks": hooks}), "--append-system-prompt", f"{own['system']} {SECRET}")
        self.assertEqual(words, [])
        self.assertIn("add the hooks of --settings and --append-system-prompt yourself", said)
        own = self.started("overseer")
        agents = json.loads(own["agents"]) | {"fig": {"description": "fig", "prompt": SECRET}}
        words, said = self.shown("--agents", json.dumps(agents))
        self.assertEqual(words, [])
        self.assertIn("add --agents with the guard hooks of the Overseer yourself", said)

    def test_the_text_of_a_role_file_of_the_person_is_only_named(self):
        (self.root / ".agents" / "roles").mkdir(parents=True)
        for kind in ("reviewer", "orchestrator", "overseer"):
            with self.subTest(kind=kind):
                (self.root / ".agents" / "roles" / f"{kind}.md").write_text(f"Log in with {SECRET}")
                own = self.started(kind)
                start_values._keep("made-up-id", {"id": "made-up-id", "role": kind})
                given = ["--agents", own["agents"]] if kind == "overseer" else ["--append-system-prompt", own["system"]]
                words, said = self.shown(*given)
                self.assertEqual(words, [])
                self.assertIn(f"add {given[0]}{' with the guard hooks of the Overseer' if kind == 'overseer' else ''} yourself", said)

    def test_a_role_that_steer_it_cannot_read_now_is_only_named(self):
        own = self.started("orchestrator")
        with mock.patch.object(role, "shipped_parts", side_effect=OSError("gone")):
            words, said = self.shown("--settings", json.dumps({"hooks": json.loads(own["hooks"])}), "--append-system-prompt", own["system"])
        self.assertEqual(words, [])
        self.assertIn("add the hooks of --settings and --append-system-prompt yourself", said)


if __name__ == "__main__":
    unittest.main()
