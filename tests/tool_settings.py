from pathlib import Path

HOME = (".claude.json", ".claude/settings.json", ".codex/config.toml", ".codex/hooks.json", ".copilot/config.json", ".copilot/hooks/own.json")
PROJECT = (".claude/settings.json", ".claude/settings.local.json", ".codex/config.toml", ".codex/hooks.json", ".github/hooks/own.json")
FOLDERS = (".claude", ".codex", ".copilot", ".github")
MARK = "made-up"


def put(home: Path, *projects: Path) -> None:
    for place, names in ((home, HOME), *((project, PROJECT) for project in projects)):
        for name in names:
            file = place / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(f'{{"{MARK}": true}}\n' if file.suffix == ".json" else f"{MARK} = true\n")


def held(*places: Path) -> dict[str, tuple[bytes, int]]:
    found = {}
    for place in places:
        for file in (place / ".claude.json", *(file for name in FOLDERS for file in (place / name).rglob("*"))):
            if file.is_file() and "sessions" not in file.relative_to(place).parts:
                found[str(file)] = (file.read_bytes(), file.stat().st_mtime_ns)
    return found
