import functools
import importlib.util
import os
import pwd
import re
import socket
import subprocess
import tomllib
import unicodedata
from collections.abc import Callable, Container, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from steer_it import bundle, facts, masking, resolver
from steer_it.masking import masked
from steer_it.session import SourceError

SECRET, MAIL, NETWORK = "a secret", "a mail address", "a network address"
PATH, HOST = "an absolute path or a path in a home folder", "a host that the project does not name"
COMPUTER, AUTHOR = "the user name or the name of this computer", "the name of an author of the project"
MONEY_OR_PLAN, DENIED = "a word about an account, a plan or a company", "a word of the denied list"
PERSON, UNSEEN = "an unknown name beside a word for a person or a client", "a sign that cannot be printed"
NAMES, TELEPHONE, AMOUNT = "an unknown name", "a number that can be a telephone number", "an amount of money"
LINK, RANDOM = "a web address that the project does not hold", "a long random word"
MAYBE_SECRET, MAYBE_PERSON = "a word that can be a secret", "a word that can be the name of a person or an account"
PRIVATE_LIFE = "a word about work, pay, leave or health"
MARKER = "a marker that switches a check off"
LOCAL = "basicly.local.toml"
A_WORD, A_HOST, A_LINK, A_COMMIT = "word", "host", "link", "commit"
GIT_SECONDS = 20
OFFLINE = {"GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8"}
NOT_TESTS = ("--", ".", ":(exclude,icase)*test*")
KNOWN_FROM = ("[[:alpha:]][[:alpha:]'’]+", r"[[:alnum:]_-]+(\.[[:alnum:]_-]+)+", r"[a-z]+://[^][:space:]\"'<>`)}]+")
DIGIT = re.compile(r"\d")


@dataclass(frozen=True)
class Sparing:
    pattern: re.Pattern[str]
    can_fit: Callable[[str], bool]

    def _is_worth_it(self, text: str) -> bool:
        return not text.isascii() or self.can_fit(text)

    def search(self, text: str) -> re.Match[str] | None:
        return self.pattern.search(text) if self._is_worth_it(text) else None

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        return self.pattern.finditer(text) if self._is_worth_it(text) else iter(())

    def sub(self, instead: str, text: str) -> str:
        return self.pattern.sub(instead, text) if self._is_worth_it(text) else text


def _has_a_digit(text: str) -> bool:
    return DIGIT.search(text) is not None


def _has_an_at(text: str) -> bool:
    return "@" in text


def _can_speak_a_mail(text: str) -> bool:
    low = text.lower()
    return any(sign in low for sign in ("dot", "(at)", "[at]", "{at}"))


SWITCH_OFF = re.compile(r"pragma:\s*allow", re.IGNORECASE)
COMMON_USERS = frozenset("root user users admin administrator ubuntu debian runner vscode node dev home test guest docker localhost".split())
MACHINES = frozenset("noreply no-reply bot actions github dependabot renovate".split())
NO_HOSTS = frozenset(("localhost", "::1", "::", ":::", "0.0.0.0", "example.com", "example.org", "example.net"))
EXAMPLES = ("127.", "192.0.2.", "198.51.100.", "203.0.113.", "2001:db8:")
TOP = "home|root|Users|Volumes|mnt|media|srv|data|opt|var|etc|usr|tmp|private|proc|dev|run|boot|bin|sbin|lib|workspace|workspaces|app"
PLACES = re.compile(
    rf"(?<![\w.~/)\]}}>*$-])/(?:[\w.@+-]+/[\w.@+*{{<$-]|(?:{TOP})(?![\w-]))"
    r"|(?:(?<=>)|(?<=\*\*)|(?<=\s-[A-Z]))/(?:home|root|Users|Volumes|mnt|media|srv|opt|var|etc|usr|tmp)/[\w.]"
    r"|(?<![\w/])~[\w-]*/|\$\{?HOME\b|%(?:USERPROFILE|APPDATA|HOMEPATH)%|\bfile:/|(?<![\w])[A-Za-z]:(?:\\|/(?!/))|\\\\[\w.$-]+\\[\w$]"
)
COMMIT = re.compile(r"\b[0-9a-f]{40}\b")
URL = Sparing(re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\"'<>`)\]}]+", re.IGNORECASE), lambda text: "://" in text)
URL_HOST = re.compile(r"://(?:[^/@\s]*@)?(\[[^\]\s]*\]|[^/:?#\s]+)")
ENDINGS = (
    "ai|app|at|au|be|biz|br|ca|ch|cloud|cn|co|com|cz|de|dev|dk|edu|es|eu|fi|fr|gov|hr|ie|in|info|int|io|it|jp|kr|ly|me|mil|net|nl|no|nz|online|org|pl|pt|ro|ru|se|si|site"
    "|sk|store|tech|to|top|tr|tv|ua|uk|us|xyz|za|corp|example|home|intern|internal|intra|invalid|intranet|lan|local|localdomain|prod|staging|vpn"
)
DOTTED = re.compile(rf"(?<![\w@./-])(?:[\w-]+\.)+(?:{ENDINGS})(?![\w(=-]|\.\w)", re.IGNORECASE)
WITH_A_PORT = Sparing(re.compile(rf"(?<![\w./:-])(?![\w.-]+\.(?:{facts.FILES}):)([a-z][\w-]*(?:\.[\w-]+)*):\d{{2,5}}(?![\w:.])", re.IGNORECASE), lambda text: ":" in text and _has_a_digit(text))
REACHED = re.compile(r"\b(?:ssh|scp|sftp|mosh|telnet|ping|rdp|vnc)\s+(?:-\w+\s+)*(?:to\s+|into\s+)?[`\"']?(\w[\w@.-]*)", re.IGNORECASE)
COMPUTERS = r"(?:hosts?|hostname|servers?|machine|laptop|desktop|workstation|vm|nas|box|cluster|bastion|raspberry|computer)"
NAMED_COMPUTER = (
    re.compile(rf"\b(?i:{COMPUTERS})\s+(?i:(?:is\s+)?(?:named|called|is)\s+)?[`\"'(]?([\w.-]+)"),
    re.compile(rf"(?<![\w.-])([\w.-]+)[`\"']?\s+(?i:{COMPUTERS})\b"),
    re.compile(r"\b(?i:runs?|running|lives|hosted|deployed)\s+on\s+[`\"']?(?!(?i:ubuntu|debian|windows|macos|linux|python|node)-)([\w.]+-[\w.-]+)"),
)
MAIL_ADDRESS = Sparing(re.compile(rf"(?<![\w/@])([\w.+%-]+)@((?:[\w-]+\.)+[a-z]{{2,}})(?![\w-])|(?<=[\w.]/)[\w.+%-]+@(?:[\w-]+\.)+(?:{ENDINGS})(?![\w-])", re.IGNORECASE), _has_an_at)
SPOKEN_MAIL = Sparing(re.compile(r"[\w.+-]+\s*(?:\(at\)|\[at\]|\{at\}|<at>|\bat\b)\s*[\w-]+\s*(?:\(dot\)|\[dot\]|\{dot\}|<dot>|\bdot\b)\s*[a-z]{2,}\b|[\w.+-]+\s*(?:\(at\)|\[at\]|\{at\})\s*[\w-]+\.[a-z]{2,}", re.IGNORECASE), _can_speak_a_mail)
AT_A_WORD = Sparing(re.compile(r"(?<![\w/@])([a-z][\w.-]*)@([a-z][\w-]*)(?![\w./-])", re.IGNORECASE), _has_an_at)
ADDRESSES = Sparing(re.compile(rf"(?<![\w.])(?!127\.|0\.0\.0\.0)(?:{facts.OCTET}\.){{3}}{facts.OCTET}(?![\w]|\.\d)|{facts.COLONS}|(?<![\w:-])(?:[0-9a-f]{{2}}[:-]){{5}}[0-9a-f]{{2}}(?![\w:-])", re.IGNORECASE), lambda text: "-" in text or text.count(":") > 1 or _has_a_digit(text))
PINS = re.compile(r"\b(?:pin|passcode|pass\s?code|unlock code|door code)\b(?:\s+code)?\s*(?:is|was|:|=)?\s*[`\"']?\d(?:[ -]?\d){3,7}\b|\becho\s+[^\s|]+\s*\|\s*sudo\b|\b(?:pw|pwd|passwort|lozinka)\b\s*(?:is|was|:|=)\s*\S+|\b(?:api[ _-]?key|pass(?:word|phrase)|secret|token)\s+[`\"']?(?=[\w-]*\d)(?=[\w-]*[a-z])[\w-]{8,}", re.IGNORECASE)
TIERS = "max|pro|plus|team|enterprise|business"
PLANS = "max|pro|plus|teams?|enterprise|business|free|paid|premium|starter|student|individual|personal|corporate|company|trial|annual|yearly|monthly"
OWNERS = r"my|our|his|her|their|your|whose|employer'?s?|company'?s?|client'?s?|customer'?s?"
WORDING = re.compile(
    rf"\b(?:{PLANS})[\s-]+(?:\d+x?\s+)?(?:plan|tier|subscriptions?|(?<!free )(?<!trial )seats?|licen[cs]es?|accounts?|memberships?|quota)\b"
    rf"|\b(?:plan|tier|subscription|seats?)\s+(?:is|are|was|were)\s+(?:the\s+)?(?:{TIERS})\b|\b(?:up|down)grad\w+\s+(?:\w+\s+)?(?:from|to)\s+(?:the\s+)?(?:{TIERS})\b|\bfrom\s+(?:{TIERS})\s+to\s+(?:{TIERS})\b"
    rf"|\b(?:claude|chatgpt|copilot|codex|openai|anthropic|github|cursor)\s+(?:code\s+)?(?:max|pro|enterprise|business|plus(?!\s+(?:the\s+)?(?:claude|chatgpt|copilot|codex|openai|anthropic|github|cursor)))\b"
    r"|\barn:aws[\w-]*:\S*\d{12}"
    rf"|\b(?:{OWNERS})\s+(?:[\w-]+\s+){{0,2}}(?:subscriptions?|accounts?|tenant|billing|invoices?|credit card|payroll|salary|employer|contract)\b"
    r"|\b(?:my|our|his|her|their)\s+(?:[\w-]+\s+)?(?:company|client|customer|boss|manager|colleague|coworker|wife|husband)\b"
    r"|\b(?:we|i|they|he|she|company|client|employer)\s+(?:only\s+)?(?:pays?|paid|are billed|is billed|subscribed?)\s+(?:for|to)\b|\bbilled\s+to\b|\bpaid\s+by\b|\bsubscribed\s+to\s+(?:the\s+)?\w+\s+(?:max|pro|plus|team|enterprise|business)\b"
    r"|\b(?:logged|signed)\s+in\s+(?:as|with)\s+(?!an?\b|the\b)\S+",
    re.IGNORECASE,
)
ACCOUNTS = re.compile(r"\b(?:account|tenant|username|user name|user id|login|organi[sz]ation id|org id|customer id|subscription id|(?:github|gitlab)\s+(?:user|handle))\b(?:\s+(?:name|id|number|no\.?))?\s*(?:is|was|:|=|#|named|called|to|as)?\s*([`\"']?)([\w.@-]+)", re.IGNORECASE)
SIGNED_IN = re.compile(r"\b(?:log|sign)(?:s|ged|ned|ging|ning)?\s+in(?:to)?\b[^.\n]{0,40}?\bas\s+[`\"']?([\w.-]+)", re.IGNORECASE)
COMPANY = re.compile(r"\b[A-ZÀ-Þ][\w&'.-]*(?:\s+[A-ZÀ-Þ&][\w&'.-]*)*,?\s+(?:Inc|Ltd|LLC|LLP|GmbH|AG|AB|Corp|Corporation|BV|B\.V|NV|N\.V|PLC|plc|KG|Oy|ApS|A/S|S\.A|SRL|S\.r\.l|Pty|d\.o\.o|d\.d|j\.d\.o\.o|Limited|Holdings?|Consulting|Bank|Insurance)\b")
PEOPLE = frozenset(
    "colleague colleagues coworker coworkers co-worker teammate teammates manager boss chief ceo cto cfo coo cio director supervisor intern contractor consultant freelancer employee employees"
    " employer client clients customer customers company firm agency contact friend friends wife husband brother sister son daughter partner mr mrs ms miss dr prof professor herr frau"
    " mentor recruiter accountant lawyer landlord neighbour neighbor stakeholder sponsor vendor supplier"
    " asked told emailed mailed phoned texted met thanked hired fired complained insisted suggested agreed approved wants wanted prefers said says thinks reported promised thanks thank"
    " he she him his her hers".split()
)
WHO = frozenset("called named is was from for by with the our a an and at to".split())
BEFORE_A_NAME = frozenset("colleague coworker teammate manager boss client customer employer contractor friend wife husband brother sister mr mrs ms dr asked told emailed phoned texted met thanked thanks ping cc".split())
WORD = re.compile(r"[^\W\d_](?:[\w'’&-]*\w)?")
SENTENCE = re.compile(r"(?<=[.!?:;])\s+|\n+")
HANDLE = Sparing(re.compile(r"(?<![\w/@`.])@([a-z][\w-]+)(?![\w/(])", re.IGNORECASE), _has_an_at)
LINKING = frozenset("van von de der den di da del la le bin al ben af av".split())
SUFFIXES = ("'s", "’s", "s", "es", "ed", "d", "ing", "ly", "er", "r", "n't", "'ll", "'re", "'ve", "'d")
STEMS = {"ing": "e", "ies": "y", "ied": "y"}
LIFE = re.compile(
    r"\bday[ -]?job\b|\b(?:my|our|his|her|their)\s+(?:\w+\s+)?(?:job|office|family|kids|doctor)\b|\bgigs?\b|\bfreelanc\w+|\binvoic(?:e|es|ed)\b|\bsalar(?:y|ies)\b|\bwages?\b|\bi\s+(?:bill|earn|charge)\b"
    r"|\b(?:the|a|our)\s+(?:client|customer)s?\s+(?:wants?|wanted|needs?|needed|asked|pays?|paid|said)\b"
    r"|\b(?:parental|maternity|paternity|sick|medical)\s+leave\b|\bon\s+(?:leave|holiday|vacation)\b|\b(?:hospital|surgery|pregnan\w+|diagnos(?:ed|is)\s+with|divorc\w+|burnout)\b",
    re.IGNORECASE,
)
DOES = re.compile(r"(?<![\w./@-])([^\W\d_]{3,})\s+(?:wrote|says|said|wants|wanted|asks|asked|thinks|thought|told|likes|prefers|left|quit|joined|lives|knows|owns|agreed|decided|suggested|reported|complained|promised|works\s+(?:at|for|in|on|from))\b")
HE = re.compile(r"\b(?:he|she|his|hers?|him)\b", re.IGNORECASE)
INITIAL = re.compile(r"(?<![\w.])[a-z]\.\s?([^\W\d_]{3,})", re.IGNORECASE)
MIXED = Sparing(re.compile(r"(?<![\w/])[\w-]*(?=[a-zA-Z]*\d)(?=[a-z\d]*[A-Z])(?=[A-Z\d]*[a-z])[a-zA-Z\d]{14,}|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|(?<![\w.])\d{12}(?![\w.])"), lambda text: text.count("-") > 3 or _has_a_digit(text))
NAME_SHAPE = re.compile(r"(?:Mc|Mac|O['’])?[^\W\d_][^\W\d_A-ZÀ-Þ]+(?:[-'’][^\W\d_]+)*")
CAPITALS = re.compile(r"(?<![\w./-])([A-ZÀ-Þ]{3,})\s+([A-ZÀ-Þ]{3,})(?![\w./-])")
DATE = Sparing(re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b|\b\d{1,2}[./]\d{1,2}[./]\d{4}\b"), _has_a_digit)
TELEPHONES = Sparing(re.compile(r"(?<![\w.+-])(?:\+|00)\(?\d[\d ()./-]{6,18}\d(?![\w-])|(?<![\w.+/-])\(?0\d{1,4}\)?[ /-]\d{2,4}(?:[ -]?\d{2,4}){1,3}(?![\w-])|(?<![\w.+-])\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w-])|\b(?:phone|tel|mobile|whatsapp|cell)\b[^\n\d]{0,20}\d[\d ()-]{5,}\d|\b(?:call|ring|phone|text)\b[^\n\d]{0,30}\d{3}[ -]?\d{3,}|\bext\.?\s?\d{1,5}\b", re.IGNORECASE), _has_a_digit)
CURRENCY = r"USD|EUR|GBP|SEK|NOK|DKK|CHF|HRK|PLN|JPY|INR|AUD|CAD|dollars?|euros?|pounds?|kronor|kroner|kr|bucks|quid|francs?"
SUMS = Sparing(re.compile(rf"[€£¥]\s?\d|\d\s?[€£¥]|\$\s?\d+(?:[.,]\d|\s?[km]\b|\d)|\$\d+\s*(?:per|an?|/|each)\b|\b\d[\d.,]*\s?k?\s?(?:{CURRENCY})\b|\b(?:{CURRENCY})\s?\d|\b\d[\d.,]*\s?k\s+(?:per|an?|/)\s*(?:month|year|quarter)\b|\b\d[\d.,]*\s*(?:per|an?|/)\s*(?:month|mo|year|seat)\b|\b\d[\d.,]*\s+an\s+hour\b|\b(?:quot\w+|budget|costs?|price|offer|revenue|fee)\b[^.\n]{{0,30}}\b\d[\d.,]*\s?k\b", re.IGNORECASE), _has_a_digit)
SECRET_WORD = re.compile(rf"(?:{masking.NAMES}|pass|pwd|pat|auth|bearer|basic)[\w-]*[\"'`]*$", re.IGNORECASE)
MARKS = "\"'`*_.,;:!?()[]{}<>"


@dataclass(frozen=True)
class Known:
    words: Container[str] = frozenset()
    hosts: Container[str] = frozenset()
    links: tuple[str, ...] = ()
    commits: Container[str] = frozenset()
    computer: frozenset[str] = frozenset()
    authors: frozenset[str] = frozenset()
    denied: tuple[tuple[str, re.Pattern[str]], ...] = ()

    def word(self, given: str) -> bool:
        low = given.lower().strip(MARKS)
        return all(self._part(part) for part in re.split(r"[-/_&]+", low) if part)

    def _part(self, low: str) -> bool:
        if low in self.words or not re.search(r"[^\W\d_]", low):
            return True
        stems = [low.removesuffix(end) for end in SUFFIXES if low.endswith(end)]
        stems += [low.removesuffix(end) + instead for end, instead in STEMS.items() if low.endswith(end)]
        return any(len(stem) > 2 and stem in self.words for stem in stems)

    def host(self, given: str) -> bool:
        low = given.lower().strip("[].")
        return low in self.hosts or low in NO_HOSTS or low.startswith(EXAMPLES)

    def link(self, given: str) -> bool:
        return any(link == given or link.startswith((given + "/", given + "#", given + "?")) for link in self.links)

    def lacks(self, needs: Iterable[str]) -> bool:
        return any(not self._holds(*need.split(" ", 1)) for need in needs)

    def _holds(self, kind: str, given: str) -> bool:
        return self.link(given) if kind == A_LINK else given in {A_WORD: self.words, A_HOST: self.hosts, A_COMMIT: self.commits}[kind]


@dataclass(frozen=True)
class _Noting:
    kind: str
    held: Container[str]
    used: set[str]

    def __contains__(self, given: object) -> bool:
        if given not in self.held:
            return False
        self.used.add(f"{self.kind} {given}")
        return True


@dataclass(frozen=True)
class Noted(Known):
    used: set[str] = field(default_factory=set)

    def link(self, given: str) -> bool:
        if not super().link(given):
            return False
        self.used.add(f"{A_LINK} {given}")
        return True


def noted(known: Known) -> Noted:
    used: set[str] = set()
    return Noted(_Noting(A_WORD, known.words, used), _Noting(A_HOST, known.hosts, used), known.links, _Noting(A_COMMIT, known.commits, used), known.computer, known.authors, known.denied, used)


@dataclass(frozen=True)
class Verdict:
    refused: tuple[str, ...] = ()
    doubts: tuple[str, ...] = ()


def judge(text: str, known: Known) -> Verdict:
    plain = unicodedata.normalize("NFKC", text)
    if not plain.replace("\n", "").replace("\t", "").isprintable() and any(sign not in "\n\t" and unicodedata.category(sign)[0] == "C" for sign in plain):
        return Verdict((UNSEEN,))
    plain = COMMIT.sub(lambda found: "commit" if found[0] in known.commits else found[0], plain)
    secret, maybe = _secrets(plain, known)
    bare = URL.sub(" ", plain)
    refuses = {
        MARKER: lambda: SWITCH_OFF.search(plain),
        SECRET: lambda: secret or PINS.search(plain),
        MAIL: lambda: _mail(plain),
        NETWORK: lambda: any(not known.host(found[0]) for found in ADDRESSES.finditer(plain)),
        PATH: lambda: PLACES.search(bare) or re.search(r"\bfile:/", plain),
        HOST: lambda: _host(plain, bare, known),
        COMPUTER: lambda: _own(plain, known.computer, known),
        AUTHOR: lambda: _own(plain, known.authors, known),
        MONEY_OR_PLAN: lambda: _privacy().hit(plain, _privacy().rules()) or WORDING.search(plain) or COMPANY.search(plain) or _account(plain, known),
        PERSON: lambda: _person(bare, known),
        DENIED: lambda: denied_in(plain, known),
    }
    doubts = {
        MAYBE_SECRET: lambda: maybe == MAYBE_SECRET,
        RANDOM: lambda: maybe == RANDOM or MIXED.search(bare),
        NAMES: lambda: _unknown_name(bare, known),
        TELEPHONE: lambda: TELEPHONES.search(DATE.sub(" ", bare)),
        PRIVATE_LIFE: lambda: LIFE.search(plain),
        AMOUNT: lambda: SUMS.search(plain),
        LINK: lambda: any(not known.link(found[0].rstrip(MARKS + "/")) for found in URL.finditer(plain)),
        MAYBE_PERSON: lambda: _maybe_person(bare, known),
    }
    return Verdict(_hits(refuses), _hits(doubts))


def denied_in(text: str, known: Known) -> bool:
    return bool(_privacy().hit(text.replace(_privacy().ALLOW_PRAGMA, "\n"), list(known.denied)))


def own_in(text: str, known: Known) -> bool:
    return _own(text, known.computer | known.authors, known) or denied_in(text, known)


def sources() -> tuple[Path, ...]:
    beside = Path(__file__).parent
    return (Path(__file__), beside / "masking.py", beside / "facts.py", bundle.part("hooks") / "secret-scan.py", bundle.part("tracker") / "privacy.py")


def private_words(top: Path) -> bytes:
    places = [folder / LOCAL for folder in dict.fromkeys([top, resolver.checkout(top), *resolver.workspaces(top)])]
    marks = [f"{found.st_ino} {found.st_size} {found.st_mtime_ns} {found.st_ctime_ns}" for place in places if (found := _found(place))]
    return "\0".join([*sorted(_computer()), "", *sorted(_authors(top)), "", *marks]).encode()


def _found(place: Path) -> os.stat_result | None:
    try:
        return place.stat()
    except OSError:
        return None


def _hits(rules: dict[str, Callable[[], object]]) -> tuple[str, ...]:
    return tuple(name for name, holds in rules.items() if holds())


def _secrets(text: str, known: Known) -> tuple[bool, str]:
    if _scan()(text):
        return True, ""
    shown = set(masked(text).split())
    words, maybe = text.split(), ""
    for number, word in enumerate(words):
        if word in shown or word in ("=", ":"):
            continue
        before = words[number - 1] if number else ""
        value = re.split(r"[=:]", word.rstrip(MARKS))[-1].strip(MARKS)
        if re.fullmatch(r"\d\.?\d?", value):
            continue
        named = SECRET_WORD.search(before.rstrip(":=")) or SECRET_WORD.search(word.partition("=")[0].partition(":")[0])
        assigned = bool(re.search(r"[=:]\S", word)) or before.endswith(("=", ":")) or before.lower() in ("is", "are", "was", "were")
        letters = bool(re.fullmatch(r"[^\W\d_]+(?:[-/'’][^\W\d_]+)*", value))
        if letters and known.word(value):
            maybe = maybe or (MAYBE_SECRET if assigned else "")
        elif not named and masking.LONG_WORD.search(word):
            maybe = RANDOM
        elif letters and value.islower() and not assigned:
            maybe = maybe or MAYBE_SECRET
        elif re.search(r"\w", value):
            return True, ""
    return False, maybe


def _mail(text: str) -> bool:
    return any(found[0].lower() != "git@github.com" for found in MAIL_ADDRESS.finditer(text)) or bool(SPOKEN_MAIL.search(text))


def _host(text: str, bare: str, known: Known) -> bool:
    hosts = [host[1] for url in URL.finditer(text) if (host := URL_HOST.search(url[0]))]
    hosts += [found[0] for found in DOTTED.finditer(bare)] + [found[1] for found in WITH_A_PORT.finditer(bare) if not known.word(found[1])]
    if any(not known.host(host) for host in hosts):
        return True
    named = [found[1].rpartition("@")[2] for found in REACHED.finditer(bare)]
    named += [name for pattern in NAMED_COMPUTER for name in pattern.findall(bare) if len(name) > 1 and re.search(r"[A-Z\d]|\w-\w", name) and re.search(r"[^\W\d_]", name)]
    return any(not known.host(name) and not _is_known_name(name, known) for name in named if name)


def _is_known_name(name: str, known: Known) -> bool:
    parts = [part for part in re.split(r"[^\w]+", name) if part]
    return all(part.lower() in known.words or known.word(part) for part in parts) and (not re.search(r"\d", name) or name.lower() in known.hosts or name.lower() in known.words)


def _own(text: str, names: Iterable[str], known: Known) -> bool:
    low = text.lower() if text.isascii() else ""
    for name in names:
        if low and name.isascii() and name.lower() not in low:
            continue
        for found in re.finditer(rf"(?<![\w]){re.escape(name)}(?![\w])", text, re.IGNORECASE):
            if found[0][0].isupper() or " " in name or re.search(r"\d", name) or name.lower() not in known.words:
                return True
    return False


def _account(text: str, known: Known) -> bool:
    if any(re.search(r"[\d_]|\w-\w", found[1]) and not _is_known_name(found[1], known) for found in SIGNED_IN.finditer(text)):
        return True
    return any((re.search(r"[\d_]|\w-\w", found[2]) or found[1] or not found[2].islower()) and not known.word(found[2]) or re.search(r"\d{6,}|@", found[2]) for found in ACCOUNTS.finditer(text))


def _named(word: str, known: Known) -> bool:
    return len(word) > 1 and word[0].isupper() and not re.search(r"\d", word) and not known.word(word)


def _person(text: str, known: Known) -> bool:
    for sentence in SENTENCE.split(text):
        words = [found[0] for found in WORD.finditer(sentence)]
        for number, word in enumerate(words):
            if word.lower().removesuffix("'s").removesuffix("’s") in PEOPLE and any(_named(other, known) for other in _beside(words, number)):
                return True
    return False


def _beside(words: list[str], number: int) -> Iterator[str]:
    for step in (1, -1):
        place = number + step
        for _ in range(4):
            if not 0 <= place < len(words):
                break
            yield words[place]
            if words[place].lower() not in WHO:
                break
            place += step


def _maybe_person(text: str, known: Known) -> bool:
    if any(not known.word(found[1]) for found in HANDLE.finditer(text)):
        return True
    if any(not (known.word(found[1]) or found[2].lower() in ("latest", "main", "master", "lts", "next", "stable")) for found in AT_A_WORD.finditer(text)):
        return True
    if HE.search(text) or any(not known.word(found[1]) for pattern in (INITIAL, DOES) for found in pattern.finditer(text)):
        return True
    words = [found[0] for found in WORD.finditer(text)]
    return any(word.lower() in BEFORE_A_NAME and other.islower() and not known.word(other) for word, other in zip(words, words[1:]))


def _unknown_name(text: str, known: Known) -> bool:
    if any(not known.word(found[1]) and not known.word(found[2]) for found in CAPITALS.finditer(text)):
        return True
    for sentence in SENTENCE.split(text):
        beside = False
        for number, word in enumerate(re.split(r"[\s/]+", sentence)):
            bare = word.strip(MARKS)
            if beside and (bare.lower() in LINKING or re.fullmatch(r"[A-Z]\.?|&|and", bare)):
                continue
            name = bool(re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", bare)) and not bare.isupper() and _named(bare, known)
            if name and (beside or NAME_SHAPE.fullmatch(bare)):
                return True
            beside = name and not word.endswith((",", ";", ":", ")"))
    return False


@functools.cache
def _scan() -> Callable[[str], str | None]:
    return bundle.secret_scan()


@functools.cache
def _privacy():
    path = bundle.part("tracker") / "privacy.py"
    spec = importlib.util.spec_from_file_location("steer_it_privacy", path)
    if not path.is_file() or spec is None or spec.loader is None:
        raise SourceError("this copy of STEER-IT holds no list of private words, so it cannot check the text. Install STEER-IT again")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def known(top: Path) -> Known:
    if not git(top, "rev-parse", "--verify", "--quiet", "HEAD", empty=True):
        raise SourceError("the check needs a Git repository with a commit, because it takes the known words from there")
    with ThreadPoolExecutor(len(KNOWN_FROM)) as pool:
        words, dotted, links = pool.map(lambda pattern: set(git(top, "grep", "-ohIE", pattern, "HEAD", *NOT_TESTS, empty=True)), KNOWN_FROM)
    return Known(
        words=frozenset(word.lower() for word in words),
        hosts=frozenset(name.lower() for name in dotted),
        links=tuple({link.rstrip(MARKS + "/") for link in links}),
        commits=frozenset(git(top, "rev-list", "--all")),
        computer=_computer(),
        authors=_authors(top),
        denied=denied(top),
    )


def without_words(top: Path) -> Known:
    return Known(computer=_computer(), authors=_authors(top), denied=denied(top))


def git(top: Path, *words: str, empty: bool = False) -> list[str]:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(["git", "-c", "log.showSignature=false", "-c", "core.quotePath=false", *words], cwd=top, capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=GIT_SECONDS, env=clean | OFFLINE)
    except subprocess.TimeoutExpired:
        raise SourceError(f"Git gave no answer in {GIT_SECONDS} seconds, so the text cannot be checked") from None
    except OSError:
        raise SourceError("Git does not run here, so the text cannot be checked") from None
    if done.returncode and not (empty and done.returncode == 1):
        raise SourceError("Git cannot read this project, so the text cannot be checked")
    return done.stdout.splitlines()


def _computer() -> frozenset[str]:
    names = {socket.gethostname(), socket.gethostname().partition(".")[0], Path.home().name}
    try:
        entry = pwd.getpwuid(os.getuid())
        full = entry.pw_gecos.partition(",")[0].strip()
        names |= {entry.pw_name, full, *(part for part in full.split() if len(part) > 2)}
    except KeyError:
        pass
    return frozenset(name for name in names if len(name) > 2 and name.lower() not in COMMON_USERS)


def _authors(top: Path) -> frozenset[str]:
    lines = set(git(top, "log", "--all", "--format=%an%x1f%ae"))
    lines.add("\x1f".join(" ".join(git(top, "config", "--get", name, empty=True)) for name in ("user.name", "user.email")))
    found = set()
    for line in lines:
        name, _, mail = line.partition("\x1f")
        local = mail.partition("@")[0].rpartition("+")[2]
        if MACHINES & set(re.split(r"[\W_]+", name.lower())) or local.lower() in MACHINES:
            continue
        found |= {name, mail, *(part for part in re.split(r"[\s.]+", name) if len(part) > 2), *([local] if len(local) > 3 else [])}
    return frozenset(name for name in found if len(name) > 2 and name.lower() not in COMMON_USERS)


def denied(top: Path) -> tuple[tuple[str, re.Pattern[str]], ...]:
    found = []
    for folder in dict.fromkeys([top, resolver.checkout(top), *resolver.workspaces(top)]):
        try:
            data = tomllib.loads((folder / LOCAL).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise SourceError(f"STEER-IT cannot read {LOCAL}, which holds the denied words, so the text cannot be checked") from None
        rules, privacy = _privacy().local_rules(data), data.get("privacy", {})
        if not isinstance(privacy, dict) or not isinstance(listed := privacy.get("denied", []), list) or len(rules) != len(listed) or (privacy and "denied" not in privacy):
            raise SourceError(f"{LOCAL} holds an entry that denies nothing, so the text cannot be checked. Each [[privacy.denied]] needs a text for name and a text for token")
        found += rules
    return tuple(found)
