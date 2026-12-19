import re
from pathlib import Path

from steer_it import order, resolver
from steer_it.session import SourceError

METRIC = re.compile(r"^([1-6])\. ([^:,.]+)", re.MULTILINE)
METRICS = "123456"
REPO_LINE = re.compile(r"- (?P<repo>[^:\s]+): (?P<goal>.+) \(anchor: (?P<anchor>[a-z0-9.-]+)\)")
HYPOTHESIS = "Hypothesis to prove:"
PRIVATE = "Private to the workspace: do not copy this text into a housed project, a commit, a pull request or an outside service."


def block(root: Path, repo: str) -> str:
    named = resolver.setting(root, "goal", "north_star")
    if not named:
        return ""
    sections = _sections(_text(root, named))
    goals = [f"Repository goal: {found['goal']} (anchor: {found['anchor']})" for line in sections.get("Repository goals", "").splitlines() if (found := REPO_LINE.fullmatch(line.strip())) and found["repo"] == repo]
    if not goals:
        raise _refused(f"{named} has no repository goal line for {repo}. Write one under ## Repository goals: - {repo}: GOAL (anchor: RECORD)")
    aim = sections.get("Destination", "")
    paragraphs = [part for each in aim.split("\n\n") if (part := each.strip())]
    destination = next((part for part in paragraphs if not part.startswith(("Hypothesis", "1."))), "")
    hypothesis = next((part for part in paragraphs if part.startswith(HYPOTHESIS)), "")
    metrics = METRIC.findall(aim)
    if not destination or not hypothesis or "".join(number for number, _ in metrics) != METRICS:
        raise _refused(f"{named} lacks the Destination paragraph, the hypothesis or the {len(METRICS)} metrics")
    record = resolver.setting(root, "goal", "record")
    return "\n".join([
        f"North star ({record}):" if record else "North star:",
        f"Destination: {' '.join(destination.split())}",
        " ".join(hypothesis.split()),
        f"Metrics: {'; '.join(f'{number} {name.strip()}' for number, name in metrics)}",
        *goals,
        PRIVATE,
    ])


def _text(root: Path, named: str) -> str:
    path = root / named
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise _refused(f"the north star file {named} is not a file inside the workspace. Correct north_star under [goal] in {resolver.FILE}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        raise _refused(f"{named} cannot be read ({type(error).__name__})") from None


def _sections(text: str) -> dict[str, str]:
    parts = (part.partition("\n") for part in re.split(r"^## ", text, flags=re.MULTILINE)[1:])
    return {head.strip(): body for head, _, body in parts}


def _refused(what: str) -> SourceError:
    return SourceError(f"{order.COMMAND} refuses: {what}")
