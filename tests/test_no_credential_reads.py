import ast
import re
import unittest
from pathlib import Path

import steer_it

SOURCE = Path(steer_it.__file__).parent
PATH_LIKE = re.compile(r"[\w.~/-]+")
CREDENTIAL = re.compile(r"(?i)credential|auth\.json|hosts\.ya?ml|hosts\.json|apps\.json|config\.json|netrc|token|github-copilot|keyring|keychain")
CREDENTIAL_MODULES = ("keyring", "netrc")
HIDE_LIST = "wall.py"
ALLOWED = {
    HIDE_LIST: (
        frozenset({".config/github-copilot", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN"}),
        "wall.py names these only to hide the folder from another tool and to remove the variables before it starts one",
    ),
    "claude.py": (
        frozenset({"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens", "postTokens"}),
        "claude.py reads these numbers in the session file of Claude Code to show the size of a context; they hold no credential",
    ),
    "pack/skills/swarm/scripts/round_report.py": (
        frozenset({"tokens", "known_tokens"}),
        "round_report.py counts the tokens that a run used; it holds no credential",
    ),
}


def credential_names(text: str) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and PATH_LIKE.fullmatch(node.value) and CREDENTIAL.search(node.value):
            found.append((node.lineno, node.value))
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            found += [(node.lineno, name) for name in names if name.partition(".")[0] in CREDENTIAL_MODULES]
    return found


def refused(place: str, text: str) -> list[tuple[int, str]]:
    allowed, _ = ALLOWED.get(place, (frozenset(), ""))
    return [(line, name) for line, name in credential_names(text) if name not in allowed]


class NoCredentialReads(unittest.TestCase):
    def test_no_module_names_a_credential_file(self):
        modules = sorted(SOURCE.rglob("*.py"))
        self.assertGreater(len(modules), 10)
        found = []
        for path in modules:
            place = path.relative_to(SOURCE).as_posix()
            found += [f"{place}:{line}: {name}" for line, name in refused(place, path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "STEER-IT reads no credential file; a module names one")

    def test_an_exception_holds_for_one_file_and_not_for_its_name(self):
        for place, (names, _) in ALLOWED.items():
            text = "\n".join(f"x = {name!r}" for name in sorted(names))
            with self.subTest(place):
                self.assertTrue((SOURCE / place).is_file())
                self.assertEqual(refused(place, text), [])
                self.assertEqual(len(refused(f"other/{place}", text)), len([name for name in names if CREDENTIAL.search(name)]))

    def test_the_scan_finds_each_credential_file(self):
        for text in (
            "Path.home() / '.claude' / '.credentials.json'",
            "home / 'auth.json'",
            "Path('~/.codex/auth.json')",
            "Path.home() / '.config' / 'gh' / 'hosts.yml'",
            "home() / 'config.json'",
            "Path.home() / '.config/github-copilot/apps.json'",
            "folder / 'oauth_token'",
            "Path.home() / '.netrc'",
            "import netrc",
            "import keyring",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(credential_names(text), [])

    def test_the_scan_lets_plain_words_pass(self):
        for text in ("x = 'authorize'", "x = 'session-state'", "secrets.token_hex(8)", "x = 'the passkey names another credential'"):
            with self.subTest(text=text):
                self.assertEqual(credential_names(text), [])


if __name__ == "__main__":
    unittest.main()
