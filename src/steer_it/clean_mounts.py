import os
import re
from dataclasses import dataclass
from pathlib import Path

from steer_it import processes

ESCAPED = re.compile(r"\\([0-7]{3})")


@dataclass(frozen=True)
class Mount:
    disk: str
    inside: str
    point: str


@dataclass(frozen=True)
class World:
    name: str
    mounts: tuple[Mount, ...]


def world(pid: int | str) -> World:
    home = processes.PROCESSES / str(pid)
    lines = (home / "mountinfo").read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    fields = [line.split(" ") for line in lines]
    return World(os.readlink(home / "ns" / "mnt"), tuple(Mount(each[2], _plain(each[3]), _plain(each[4])) for each in fields))


def seen_from(here: World, pid: int | str, places: tuple[str, ...]) -> tuple[str, ...]:
    there = here if os.readlink(processes.PROCESSES / str(pid) / "ns" / "mnt") == here.name else world(pid)
    return (*places, *(found for place in places for found in _translated(here, there, place)))


def inside(place: Path) -> str:
    top = os.path.realpath(place)
    return next((mount.point for mount in world("self").mounts if _below(mount.point, top) is not None), "")


def _translated(here: World, there: World, place: str) -> list[str]:
    held = [mount for mount in there.mounts if _below(place, mount.point) is not None]
    if not held:
        return []
    longest = max(len(mount.point) for mount in held)
    mount = [mount for mount in held if len(mount.point) == longest][-1]
    inside = _joined(mount.inside, _below(place, mount.point) or "")
    return [_joined(each.point, rest) for each in here.mounts if each.disk == mount.disk and (rest := _below(inside, each.inside)) is not None]


def _below(place: str, top: str) -> str | None:
    if place == top:
        return ""
    start = top.rstrip("/") + "/"
    return place[len(start):] if place.startswith(start) else None


def _joined(top: str, rest: str) -> str:
    return f"{top.rstrip('/')}/{rest}" if rest else top


def _plain(field: str) -> str:
    return ESCAPED.sub(lambda found: chr(int(found[1], 8)), field)
