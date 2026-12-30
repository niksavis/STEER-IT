import os
import re
import subprocess
import tempfile
from pathlib import Path

HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
PATH = r"[A-Za-z0-9._~/-]+"
HTTPS = re.compile(rf"https://(?P<host>{HOST}(?::[0-9]{{1,5}})?)/(?P<path>{PATH})")
SSH = re.compile(rf"ssh://(?:[A-Za-z0-9._-]+@)?(?P<host>{HOST})(?::[0-9]{{1,5}})?/(?P<path>{PATH})")
SHORT = re.compile(rf"[A-Za-z0-9._-]+@(?P<host>{HOST}):(?![-/])(?P<path>{PATH})")
WAYS = ("PATH", "LANG", "LC_ALL", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO")
SECONDS = 60
ROUTE = ("http.proxy", "http.proxyauthmethod", "http.sslcainfo", "http.sslcapath", "http.sslbackend", "http.sslverify", "http.sslversion")
DENIED = re.compile(r"could not read Username|Authentication failed|returned error: 401\b")
ABSENT = re.compile(r"returned error: 404\b|repository '[^']*' not found")


def public(address: str, seconds: float = SECONDS) -> bool | None:
    named = next((found for form in (HTTPS, SSH, SHORT) if (found := form.fullmatch(address))), None)
    if named is None:
        return False if address.startswith(("/", "file:///")) else None
    web = f"https://{named['host']}/{named['path']}"
    with tempfile.TemporaryDirectory(prefix="steer-it-") as folder:
        env = {name: value for name in WAYS if (value := os.environ.get(name))}
        env.update(_route(Path(folder), web), HOME=folder, XDG_CONFIG_HOME=folder, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        done = _ran(Path(folder), "ls-remote", "--", web, env=env, seconds=seconds)
    if done is None:
        return None
    if done.returncode == 0:
        return True
    return False if DENIED.search(done.stderr) or HTTPS.fullmatch(address) and ABSENT.search(done.stderr) else None


def _route(folder: Path, web: str) -> dict[str, str]:
    lines = (git(folder, "config", "--null", "--get-urlmatch", "http", web) or "").split("\0")
    kept = [(name, value) for name, _, value in (line.partition("\n") for line in lines) if name.lower() in ROUTE]
    env = {"GIT_CONFIG_COUNT": str(len(kept))}
    for number, (name, value) in enumerate(kept):
        env.update({f"GIT_CONFIG_KEY_{number}": name, f"GIT_CONFIG_VALUE_{number}": value})
    return env


def git(folder: Path, *words: str) -> str | None:
    done = _ran(folder, *words)
    return done.stdout if done is not None and done.returncode == 0 else None


def _ran(folder: Path, *words: str, env: dict[str, str] | None = None, seconds: float = SECONDS) -> subprocess.CompletedProcess[str] | None:
    kept = env if env is not None else {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        return subprocess.run(["git", *words], cwd=folder, env={**kept, "GIT_TERMINAL_PROMPT": "0"}, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=seconds, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
