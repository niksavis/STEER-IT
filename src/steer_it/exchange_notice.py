import time
from collections.abc import Callable
from dataclasses import dataclass

from steer_it import bring, bring_wait, consent, entries, idle, privacy, role_holder, seen
from steer_it.session import state_folder

KEY = "g"
LABEL = "let them go on"
GOES_ON = f"the waiting messages can come now, up to {bring.MOST_FROM_ONE} from each sender"


@dataclass(frozen=True)
class Held:
    pid: int
    began: int
    receiver: str
    senders: tuple[str, ...]

    def told(self) -> str:
        return f"{self.receiver} holds back new messages of {', '.join(self.senders)}: the limit of {bring.MOST_FROM_ONE} from one sender is reached"


def held() -> list[Held]:
    found = []
    for place in sorted((state_folder().resolve() / idle.BRING).glob("*-*.json")):
        pid, _, began = place.stem.partition("-")
        if not (pid + began).isdigit() or seen.started(int(pid)) != int(began):
            continue
        waits = bring.Kept.of(seen.read(place)).waits
        if waits and (entry := role_holder.who((int(pid), int(began)))):
            tools = {each["name"]: each["tool"] for each in entries.every()[0] if each["open"]}
            found.append(Held(int(pid), int(began), entry["name"], tuple(privacy.name_with(tools.get(name, ""), name) for name in waits)))
    return found


class Notice:
    def __init__(self) -> None:
        self.held: list[Held] = []
        self.checked_at: float | None = None

    def refresh(self, every: float) -> None:
        if self.checked_at is None or time.monotonic() - self.checked_at >= every:
            self.held, self.checked_at = held(), time.monotonic()

    def shown(self, fits: Callable[[str], bool]) -> tuple[str, list[Held]]:
        text = ""
        for count in range(len(self.held), 0, -1):
            more = len(self.held) - count
            text = f"! {'; '.join(one.told() for one in self.held[:count])}" + (f"; {more} more" if more else "")
            if fits(text):
                return text, self.held[:count]
        return text, self.held[:1]

    def confirm(self, shown: list[Held]) -> str:
        if consent.by_an_agent():
            return "only the person lets messages go on, and this cockpit runs inside a coding agent"
        try:
            for one in shown:
                if seen.started(one.pid) == one.began:
                    bring_wait._change((one.pid, one.began, "claude"), bring.Kept.goes_on)
        except OSError as error:
            return f"the messages still wait: {type(error).__name__}"
        self.checked_at = None
        return GOES_ON
