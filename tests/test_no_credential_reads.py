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
    "home_view.py": (
        frozenset({".local/share/keyrings", ".local/share/uv/credentials", "credential.helper"}),
        "home_view.py names the two folders only to keep them closed, and writes a helper that answers no password in the Git settings that a tool sees",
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


class NoCredentialReads(unittest.TestCase):
    def test_no_module_names_a_credential_file(self):
        modules = sorted(SOURCE.rglob("*.py"))
        self.assertGreater(len(modules), 10)
        found = []
        for path in modules:
            allowed, _ = ALLOWED.get(path.name, (frozenset(), ""))
            found += [f"{path.name}:{line}: {name}" for line, name in credential_names(path.read_text(encoding="utf-8")) if name not in allowed]
        self.assertEqual(found, [], "STEER-IT reads no credential file; a module names one")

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
