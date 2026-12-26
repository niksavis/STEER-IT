import json
import os
import shlex
import shutil
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest import mock

from steer_it import pack_copy
from steer_it.session import SourceError

VARIABLE = "$" + "{CLAUDE_SKILL_DIR}"
SKILLS = {
    "skills/alpha/SKILL.md": f"---\nname: alpha\ndescription: first\n---\n\nRun `python3 -B {VARIABLE}/scripts/run.py go` or `{VARIABLE}/../beta/scripts/side.py`.\nRead [more](references/more.md#top) and [the site](https://example.test/a).\n",
    "skills/alpha/references/more.md": f"# Top\n\n`python3 {VARIABLE}/../beta/scripts/side.py` and [back](../SKILL.md)\n",
    "skills/alpha/scripts/run.py": "import sys\nprint('run', *sys.argv[1:])\n",
    "skills/beta/SKILL.md": "---\nname: beta\ndescription: second\n---\n\nPlain text.\n",
    "skills/beta/scripts/side.py": "print('side')\n",
}
AGENTS = {
    "agents/claude/reviewer.md": "---\nname: reviewer\nskills:\n- alpha\n---\n\nReview.\n",
    "agents/claude/researcher.md": "---\nname: researcher\nskills:\n- alpha\n- beta\n---\n\nSearch.\n",
    "agents/copilot/reviewer.md": "---\nname: reviewer\n---\n\nReview.\n",
    "agents/copilot/researcher.md": "---\nname: researcher\n---\n\nSearch.\n",
}
LICENCES = {"LICENSE": "Made up licence of basicly itself\n", "THIRD_PARTY_NOTICES.md": "# Notices\n\nSee .basicly/core and [a gap](gone.md)\n"}
PACK = SKILLS | AGENTS | LICENCES
AGENTS_IN = {"claude": "agents", "copilot": "com.github.copilot/agents"}
QUOTED = (
    f'{VARIABLE}/scripts/".."/".."/".."/".."/".."/x.sh',
    f"{VARIABLE}/scripts/'..'/'..'/'..'/'..'/x.sh",
    f'"{VARIABLE}/scripts/"".."/x.sh',
    f'{VARIABLE}/scripts/"."./../../../../x.sh',
    f'{VARIABLE}/<name>/".."/".."/".."/".."/x.sh',
    f"{VARIABLE}/<a name>/../../../../x.sh",
    f'"{VARIABLE}/scripts".old/x.py',
    f'"{VARIABLE}/scripts/side.py".bak',
    f'"{VARIABLE}"-old/none.py',
    f'"{VARIABLE}/scripts/"@x/none.py',
    f"{VARIABLE}/scripts/+none.py",
    f"{VARIABLE}/scripts/[s]ide.py",
    f"{VARIABLE}/scripts/?ide.py",
)
PLUGIN = {"claude": ".claude-plugin/plugin.json", "copilot": "plugin.json"}


def source(folder: Path, changes: dict[str, str | None] | None = None) -> Path:
    files = {name: text for name, text in (PACK | (changes or {})).items() if text is not None}
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    sums = {name: sha256(text.encode()).hexdigest() for name, text in files.items()}
    (folder / "manifest.json").write_text(json.dumps({"basicly": "1.2.3", "files": sums}), encoding="utf-8")
    return folder


def held(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


class Case(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.base = Path(made.name).resolve()
        self.source = source(self.base / "source")
        self.folder = self.base / "copies" / "one"
        self.folder.parent.mkdir()

    def make(self, tool: str = "claude", folder: Path | None = None, **left_out: object) -> str:
        return pack_copy.make(tool, folder or self.folder, source=self.source, **left_out)

    def text(self, name: str) -> str:
        return (self.folder / name).read_text(encoding="utf-8")


class Made(Case):
    def test_each_tool_gets_its_skills_agents_and_licences_with_a_checksum_for_each_file(self):
        for tool, agents in AGENTS_IN.items():
            with self.subTest(tool):
                folder = self.base / "copies" / tool
                digest = self.make(tool, folder)
                files = held(folder)
                wanted = {*SKILLS, *LICENCES, PLUGIN[tool], f"{agents}/reviewer.md", f"{agents}/researcher.md", "manifest.json"}
                self.assertEqual(set(files), wanted)
                manifest = json.loads(files["manifest.json"])
                self.assertEqual(manifest["files"], {name: sha256(data).hexdigest() for name, data in files.items() if name != "manifest.json"})
                self.assertEqual((manifest["basicly"], manifest["tool"], digest), ("1.2.3", tool, sha256(files["manifest.json"]).hexdigest()))
                self.assertEqual(files[f"{agents}/reviewer.md"].decode(), AGENTS[f"agents/{tool}/reviewer.md"])
                self.assertEqual(json.loads(files[PLUGIN[tool]])["name"], "steer-it")

    def test_copilot_gets_the_schema_of_the_open_format(self):
        self.make("copilot")
        self.assertEqual(json.loads(self.text("plugin.json"))["$schema"], "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json")

    def test_a_second_run_gives_the_same_files_and_the_same_value(self):
        first, files = self.make(), held(self.folder)
        self.assertEqual((self.make(), held(self.folder)), (first, files))
        shutil.rmtree(self.folder)
        self.assertEqual((self.make(), held(self.folder)), (first, files))
        self.assertEqual([path.name for path in self.folder.parent.iterdir()], ["one"])

    def test_claude_code_fills_in_the_folder_in_a_skill_file_only(self):
        self.make()
        self.assertEqual(self.text("skills/alpha/SKILL.md"), SKILLS["skills/alpha/SKILL.md"])
        self.assertIn(f"python3 {self.folder}/skills/beta/scripts/side.py`", self.text("skills/alpha/references/more.md"))

    def test_copilot_gets_each_script_with_its_full_path(self):
        self.make("copilot")
        text = self.text("skills/alpha/SKILL.md")
        self.assertIn(f"python3 -B {self.folder}/skills/alpha/scripts/run.py go`", text)
        self.assertIn(f"`{self.folder}/skills/beta/scripts/side.py`", text)
        self.assertNotIn("CLAUDE_SKILL_DIR", text)

    def test_a_folder_that_a_text_cannot_name_as_one_plain_word_is_refused(self):
        for tool in AGENTS_IN:
            for name in ("it's", "a`b", "a\nb", "my own", "a;b", "a$(b)", "a&b", 'a"b', "a*b", "~a"):
                with self.subTest(tool=tool, name=name), self.assertRaisesRegex(SourceError, "full path"):
                    self.make(tool, self.base / "copies" / name)
            with self.subTest(tool=tool, name="near"), self.assertRaisesRegex(SourceError, "full path"):
                self.make(tool, Path("near"))
        self.assertEqual(list(self.folder.parent.iterdir()), [])

    def test_a_folder_with_letters_of_another_language_is_one_word_for_the_shell(self):
        folder = self.base / "copies" / "\xe9aba_1.2-x+y"
        self.assertEqual(pack_copy.faults(folder, self.make("copilot", folder)), [])
        line = (folder / "skills/alpha/references/more.md").read_text(encoding="utf-8").split("`")[1]
        self.assertEqual(shlex.split(line), ["python3", str(folder / "skills/beta/scripts/side.py")])

    def test_a_folder_below_a_name_that_the_rules_refuse_is_no_fault(self):
        folder = self.base / ".basicly" / "basicly-check"
        folder.parent.mkdir()
        self.assertEqual(pack_copy.faults(folder, self.make("copilot", folder)), [])

    def test_the_skill_and_the_agent_of_the_repository_win(self):
        for tool, agents in AGENTS_IN.items():
            with self.subTest(tool):
                full, less = self.base / "copies" / f"{tool}-full", self.base / "copies" / f"{tool}-less"
                self.make(tool, full)
                self.make(tool, less, skills_out=("beta",), agents_out=("reviewer",))
                self.assertEqual(set(held(full)) - set(held(less)), {"skills/beta/SKILL.md", f"{agents}/reviewer.md"})
                self.assertEqual(json.loads((less / "manifest.json").read_text())["without"], {"skills": ["beta"], "agents": ["reviewer"]})

    def test_an_agent_may_need_a_skill_that_the_repository_brings(self):
        shutil.rmtree(self.source)
        source(self.source, {"skills/beta/scripts/side.py": None, "skills/alpha/SKILL.md": "Plain.\n", "skills/alpha/references/more.md": None})
        self.assertEqual(pack_copy.faults(self.folder, self.make(skills_out=("beta",))), [])

    def test_the_order_of_the_left_out_names_changes_nothing(self):
        first = self.make(skills_out=("beta",), agents_out=["reviewer", "researcher"])
        self.assertEqual(self.make(skills_out=["beta", "beta"], agents_out=("researcher", "reviewer")), first)

    def test_a_name_that_the_pack_does_not_hold_is_refused(self):
        for left_out in ({"skills_out": ("gamma",)}, {"agents_out": ("alpha",)}):
            with self.subTest(left_out), self.assertRaisesRegex(SourceError, "gamma|alpha"):
                self.make(**left_out)
        self.assertFalse(self.folder.exists())

    def test_another_folder_of_that_name_is_kept(self):
        self.folder.mkdir()
        (self.folder / "mine.txt").write_text("mine")
        with self.assertRaisesRegex(SourceError, "manifest.json"):
            self.make()
        self.assertEqual(held(self.folder), {"mine.txt": b"mine"})

    def test_a_copy_of_other_names_is_not_taken_for_this_one(self):
        self.make()
        files = held(self.folder)
        with self.assertRaises(SourceError):
            self.make(skills_out=("beta",))
        self.assertEqual(held(self.folder), files)

    def test_a_write_that_stops_leaves_nothing(self):
        with mock.patch.object(pack_copy.Path, "rename", side_effect=OSError(28, "No space left on device")), self.assertRaisesRegex(SourceError, "No space left"):
            self.make()
        self.assertEqual(list(self.folder.parent.iterdir()), [])

    def test_a_damaged_package_is_refused(self):
        (self.source / "skills/beta/SKILL.md").write_text("changed")
        with self.assertRaisesRegex(SourceError, "Install STEER-IT again"):
            self.make()
        (self.source / "manifest.json").unlink()
        with self.assertRaisesRegex(SourceError, "Install STEER-IT again"):
            self.make()
        self.assertFalse(self.folder.exists())

    def test_a_package_that_names_a_file_outside_its_folder_writes_nothing(self):
        for name in ("skills/../../out.md", str(self.base / "out.md")):
            with self.subTest(name):
                shutil.rmtree(self.source)
                source(self.source)
                manifest = json.loads((self.source / "manifest.json").read_text())
                (self.source / name).write_text("out")
                manifest["files"][name] = sha256(b"out").hexdigest()
                (self.source / "manifest.json").write_text(json.dumps(manifest))
                with self.assertRaisesRegex(SourceError, "Install STEER-IT again"):
                    self.make()
                self.assertEqual(list(self.folder.parent.iterdir()), [])

    def test_bytecode_beside_the_package_does_not_get_in(self):
        (self.source / "skills/alpha/scripts/__pycache__").mkdir()
        (self.source / "skills/alpha/scripts/__pycache__/run.pyc").write_bytes(b"\0")
        self.make()
        self.assertNotIn("skills/alpha/scripts/__pycache__/run.pyc", held(self.folder))


class Checked(Case):
    def setUp(self):
        super().setUp()
        self.digest = self.make()

    def faults(self) -> str:
        return "\n".join(pack_copy.faults(self.folder, self.digest))

    def test_a_copy_as_it_was_made_has_no_fault(self):
        self.assertEqual(self.faults(), "")

    def test_a_changed_a_missing_and_an_added_file_are_each_named(self):
        (self.folder / "skills/alpha/scripts/run.py").write_text("print('other')\n")
        (self.folder / "skills/beta/SKILL.md").unlink()
        (self.folder / "skills/beta/more.md").write_text("new\n")
        self.assertEqual(self.faults().splitlines(), ["skills/alpha/scripts/run.py: changed", "skills/beta/SKILL.md: missing", "skills/beta/more.md: added"])

    def test_a_link_in_place_of_a_file_or_a_folder_is_named(self):
        same = self.base / "same.md"
        shutil.move(self.folder / "skills/beta/SKILL.md", same)
        os.symlink(same, self.folder / "skills/beta/SKILL.md")
        self.assertIn("skills/beta/SKILL.md: a link", self.faults())
        shutil.move(self.folder, self.base / "moved")
        os.symlink(self.base / "moved", self.folder)
        self.assertIn("a link", self.faults())

    @unittest.skipIf(os.geteuid() == 0, "root reads each folder")
    def test_a_folder_that_cannot_be_listed_is_named(self):
        hidden = self.folder / "skills/beta/hooks"
        hidden.mkdir()
        (hidden / "hooks.json").write_text("{}")
        self.addCleanup(hidden.chmod, 0o700)
        for mode in (0o300, 0o311, 0o000, 0o600):
            with self.subTest(oct(mode)):
                hidden.chmod(mode)
                self.assertIn("skills/beta/hooks", self.faults())

    def test_a_pipe_in_place_of_a_file_does_not_stop_the_check(self):
        (self.folder / "skills/beta/SKILL.md").unlink()
        os.mkfifo(self.folder / "skills/beta/SKILL.md")
        self.assertIn("skills/beta/SKILL.md: no file", self.faults())

    def test_a_changed_manifest_does_not_hide_a_missing_file(self):
        place = self.folder / "manifest.json"
        manifest = json.loads(place.read_text())
        (self.folder / "skills/beta/SKILL.md").unlink()
        del manifest["files"]["skills/beta/SKILL.md"]
        manifest["without"]["skills"] = ["beta"]
        place.write_text(json.dumps(manifest))
        self.assertIn("manifest.json: changed", self.faults())
        place.unlink()
        self.assertIn("manifest.json: missing", self.faults())

    def test_a_very_large_file_is_named_and_not_read(self):
        for name, told in (("big", "big: added"), ("skills/beta/SKILL.md", "skills/beta/SKILL.md: changed"), ("manifest.json", "manifest.json: changed")):
            with self.subTest(name):
                with (self.folder / name).open("ab") as large:
                    large.truncate(2**40)
                self.assertIn(told, self.faults())
                (self.folder / name).unlink()

    def test_no_other_file_is_read_before_the_manifest_is_right(self):
        read = []
        real = Path.read_bytes
        (self.folder / "manifest.json").write_text("{}")
        with mock.patch.object(Path, "read_bytes", lambda path: read.append(path.name) or real(path)):
            self.assertEqual(self.faults(), "manifest.json: changed")
        self.assertEqual(read, ["manifest.json"])

    def test_an_added_file_is_named_and_not_read(self):
        (self.folder / "skills/beta/extra.md").write_text("\n" * 190_000 + "[a](none.md)")
        read = []
        real = Path.read_bytes
        with mock.patch.object(Path, "read_bytes", lambda path: read.append(path.name) or real(path)):
            self.assertEqual(self.faults(), "skills/beta/extra.md: added")
        self.assertNotIn("extra.md", read)

    def test_an_added_empty_folder_is_named(self):
        (self.folder / "skills/beta/hooks").mkdir()
        self.assertEqual(self.faults(), "skills/beta/hooks: added")

    def test_an_empty_folder_in_place_of_a_file_is_a_missing_file(self):
        (self.folder / "skills/beta/SKILL.md").unlink()
        self.assertEqual(self.faults(), "skills/beta/SKILL.md: missing")
        (self.folder / "skills/beta/SKILL.md").mkdir()
        self.assertEqual(self.faults(), "skills/beta/SKILL.md: missing")

    def test_a_name_with_control_signs_is_told_on_one_line_without_them(self):
        (self.folder / "a\x1b[2J\nok").write_text("x")
        self.assertEqual(self.faults(), "'a\\x1b[2J\\nok: added'")

    def test_a_copy_stays_good_after_the_package_changed(self):
        shutil.rmtree(self.source)
        self.assertEqual(self.faults(), "")

    def test_a_moved_copy_is_refused(self):
        self.folder.rename(self.base / "copies" / "two")
        self.assertIn(str(self.folder), "\n".join(pack_copy.faults(self.base / "copies" / "two", self.digest)))

    def test_a_folder_that_is_gone_is_refused(self):
        shutil.rmtree(self.folder)
        self.assertIn("manifest.json: missing", self.faults())


class Texts(Case):
    def refused(self, changes: dict[str, str | None], tool: str = "claude", **left_out: object) -> str:
        shutil.rmtree(self.source)
        source(self.source, changes)
        with self.assertRaises(SourceError) as caught:
            self.make(tool, **left_out)
        self.assertFalse(self.folder.exists())
        return str(caught.exception)

    def test_a_text_that_needs_basicly_is_refused_with_its_place(self):
        for text in ("run python3 .basicly/core/x.py", "run basicly check", "run basicly --version", "run basicly-tracker list", "the `basicly` command", "run basicly\ncheck", 'basicly "$X"', "basicly $X", "basicly <verb>", "python3 -m basicly", "uvx basicly", "uv run basicly", 'uvx "basicly" check', "uvx --from a basicly", "basicly \\\ncheck", "basicly | jq", "run basicly && x", "basicly {verb}", "basicly [verb]", "basicly; x", "basicly > out", "x=$(basicly)"):
            for tool in AGENTS_IN:
                with self.subTest(text=text, tool=tool):
                    self.assertIn("skills/beta/SKILL.md:7:", self.refused({"skills/beta/SKILL.md": f"---\nname: beta\ndescription: second\n---\n\nPlain.\n{text}\n"}, tool))

    def test_a_script_that_needs_basicly_is_refused_with_its_place(self):
        self.assertIn("skills/beta/scripts/side.py:2:", self.refused({"skills/beta/scripts/side.py": "import os\nos.system('basicly check')\n"}))

    def test_a_script_that_names_basicly_as_a_word_of_a_command_is_refused(self):
        for line in ('run(["basicly", "check"])', "run(['uvx', 'basicly'])", 'run([sys.executable, "-m", "basicly"])', 'which("basicly")', 'tool = "basicly"', 'run(f"basicly {verb}")'):
            for tool in AGENTS_IN:
                with self.subTest(line=line, tool=tool):
                    self.assertIn("skills/beta/scripts/side.py:2:", self.refused({"skills/beta/scripts/side.py": f"import sys\n{line}\n"}, tool))

    def test_the_name_alone_is_no_command(self):
        shutil.rmtree(self.source)
        source(self.source, {"skills/beta/scripts/side.py": "FORMAT = 'basicly.capabilities'\nPLACE = 'state' + '/basicly'\nBASE = home / 'basicly' / FORMAT\n", "skills/beta/references/a.md": "both name basicly.toml)\n"})
        self.make()

    def test_a_link_without_a_file_is_refused_with_its_place(self):
        for link in ("[a](references/none.md)", "[a](<references/none.md>)", '[a](references/none.md "title")', "[a]: references/none.md", "[a](../gamma/SKILL.md)", "> [a]: references/none.md", '<a href="references/none.md">a</a>', "<img src='none.png'>", "<a href=references/none.md>a</a>", "<img alt=a src=none.png>"):
            with self.subTest(link):
                self.assertIn("skills/beta/SKILL.md:2:", self.refused({"skills/beta/SKILL.md": f"# Beta\n{link}\n"}))

    def test_a_link_to_the_skill_file_that_the_repository_replaces_is_refused(self):
        self.assertIn("skills/alpha/references/more.md:3:", self.refused({}, skills_out=("alpha",)))

    def test_a_folder_variable_that_no_tool_fills_in_is_refused_with_its_place(self):
        for word in ("$CLAUDE_SKILL_DIR/a", "$" + "{CLAUDE_PLUGIN_ROOT}/a", "$" + "{COPILOT_PLUGIN_ROOT}/a", "$PLUGIN_ROOT", "$" + "{CLAUDE_PROJECT_DIR}/a", "$OTHER_DIR/a", "$" + "{MY_ROOT}", "$env:CLAUDE_SKILL_DIR/a", "$" + "{!MY_DIR}", "$" + "{CLAUDE_PLUGIN_DATA}/a", 'os.environ["CLAUDE_PLUGIN_ROOT"]'):
            for tool in AGENTS_IN:
                with self.subTest(word=word, tool=tool):
                    self.assertIn("skills/beta/SKILL.md:2:", self.refused({"skills/beta/SKILL.md": f"# Beta\nrun {word}\n"}, tool))
        self.assertIn("skills/beta/scripts/side.py:1:", self.refused({"skills/beta/scripts/side.py": f"print('{VARIABLE}')\n"}))
        self.assertIn("agents/reviewer.md:5:", self.refused({"agents/claude/reviewer.md": f"---\nname: reviewer\n---\n\n{VARIABLE}/a\n"}))

    def test_a_path_to_a_script_that_is_not_there_is_refused_with_its_place(self):
        for tool in AGENTS_IN:
            for name in ("skills/beta/SKILL.md", "skills/beta/references/a.md"):
                with self.subTest(tool=tool, name=name):
                    self.assertIn(f"{name}:2:", self.refused({name: f"# Beta\nrun {VARIABLE}/scripts/none.py\n"}, tool))

    def test_a_path_that_leads_out_of_the_copy_is_refused_with_its_place(self):
        for tool in AGENTS_IN:
            for text in ("[a](../../../LICENSE)", "[a](../../../../etc/hosts)", f"run {VARIABLE}/../../../LICENSE", f"run {VARIABLE}/../../../gone.py", f"run {VARIABLE}/../../../one/LICENSE"):
                for name in ("skills/beta/SKILL.md", "skills/beta/a.md"):
                    with self.subTest(tool=tool, text=text, name=name):
                        self.assertIn(f"{name}:2:", self.refused({name: f"# Beta\n{text}\n"}, tool))

    def test_a_path_in_another_form_is_checked_too(self):
        for tool in AGENTS_IN:
            for place in ("//scripts/none.py", "/./scripts/none.py", "/scripts//none.py", "/scripts/../none.py"):
                with self.subTest(tool=tool, place=place):
                    self.assertIn("skills/beta/SKILL.md:2:", self.refused({"skills/beta/SKILL.md": f"# Beta\nrun {VARIABLE}{place}\n"}, tool))

    def test_a_path_that_goes_on_after_a_quote_mark_or_a_sign_of_the_shell_is_refused(self):
        for tool in AGENTS_IN:
            for text in (f'"{VARIABLE}"/scripts/side.py', f'"{VARIABLE}"/../../../etc/x.py', f"'{VARIABLE}/scripts'/../../../../x", f'"{VARIABLE}/"scripts/side.py', f'"{VARIABLE}/"../../../../x', f"{VARIABLE}/*/../../../../x", f"{VARIABLE}/scripts/$x/../../../../../x", f"{VARIABLE}/<name>/../../../../../x", f"{VARIABLE}/{{a,b}}/x", f"{VARIABLE}/scripts\\/side.py", f"{VARIABLE}/scripts/*.py", *QUOTED):
                for name in ("skills/beta/SKILL.md", "skills/beta/a.md"):
                    with self.subTest(tool=tool, text=text, name=name):
                        self.assertRegex(self.refused({name: f"# Beta\nrun {text}\n"}, tool), f"{name}:2: .*(cannot check|outside)")

    def test_a_path_before_a_sign_that_ends_a_word_is_good(self):
        path = f"{VARIABLE}/scripts/side.py"
        for tool in AGENTS_IN:
            for text in (f'["python3", "{path}"]', f'"{path}";', f"$(cat {path})", f"{path}|sort", f"{path}>out", f"<{path}>", f"`{path}`:", f'"{path}".', f'"{path}."'):
                with self.subTest(tool=tool, text=text):
                    shutil.rmtree(self.source)
                    source(self.source, {"skills/beta/SKILL.md": f"# Beta\nrun {text}\n"})
                    folder = self.base / "copies" / sha256(f"{tool} {text}".encode()).hexdigest()
                    self.assertEqual(pack_copy.faults(folder, self.make(tool, folder)), [])

    def test_a_path_in_quote_marks_or_at_the_end_of_a_sentence_is_good(self):
        for tool in AGENTS_IN:
            with self.subTest(tool):
                shutil.rmtree(self.source)
                path = f"{VARIABLE}/scripts/side.py"
                source(self.source, {"skills/beta/SKILL.md": f"# Beta\nrun \"{path}\", '{path}' or `{path}`. Read {VARIABLE}/scripts/, then ({path}).\n"})
                self.make(tool, self.base / "copies" / tool)

    def test_a_path_with_a_gap_to_fill_in_keeps_its_gap(self):
        shutil.rmtree(self.source)
        source(self.source, {"skills/alpha/references/more.md": f"run {VARIABLE}/scripts/<name>.py or {VARIABLE}/.\n"})
        self.make("copilot")
        self.assertEqual(self.text("skills/alpha/references/more.md"), f"run {self.folder}/skills/alpha/scripts/<name>.py or {self.folder}/skills/alpha/.\n")

    def test_a_comment_or_the_next_key_names_no_skill(self):
        shutil.rmtree(self.source)
        source(self.source, {"agents/claude/reviewer.md": "---\nname: reviewer\nskills:\n- alpha # not gamma\ntools: Read\n---\n\nReview.\n"})
        self.make()

    def test_an_agent_with_a_skill_that_the_pack_does_not_hold_is_refused(self):
        for skills in ("skills:\n- gamma\n", "skills: [alpha, gamma]\n", "skills: gamma\n", "skills: [alpha,\n  gamma]\n", "skills:\n  - alpha\n\n  - gamma\n", "skills:\r\n- alpha\r\n- gamma\r\n", "skills : gamma\n", '"skills": gamma\n'):
            with self.subTest(skills):
                found = self.refused({"agents/claude/reviewer.md": f"---\nname: reviewer\n{skills}---\n\nReview.\n"})
                self.assertRegex(found, r"agents/reviewer\.md.*gamma")
        for start in ("\N{ZERO WIDTH NO-BREAK SPACE}---\n", "--- \n"):
            with self.subTest(start):
                self.assertRegex(self.refused({"agents/claude/reviewer.md": f"{start}name: reviewer\nskills: gamma\n---\n\nReview.\n"}), r"agents/reviewer\.md.*gamma")

    def test_a_missing_licence_is_refused(self):
        for name in LICENCES:
            with self.subTest(name):
                self.assertIn(name, self.refused({name: None}))

    def test_a_copy_that_is_too_large_is_refused_with_its_size(self):
        self.assertRegex(self.refused({"THIRD_PARTY_NOTICES.md": "x" * 200_001}), r"20\d{4} bytes")

    def test_a_skill_file_that_is_too_long_is_refused(self):
        self.assertIn("skills/beta/SKILL.md: 501 lines", self.refused({"skills/beta/SKILL.md": "x\n" * 501}))

    def test_a_file_that_is_no_text_is_refused(self):
        (self.source / "skills/beta/logo.md").write_bytes(b"\xff\xfe")
        manifest = json.loads((self.source / "manifest.json").read_text())
        manifest["files"]["skills/beta/logo.md"] = sha256(b"\xff\xfe").hexdigest()
        (self.source / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(SourceError, "skills/beta/logo.md"):
            self.make()


if __name__ == "__main__":
    unittest.main()
