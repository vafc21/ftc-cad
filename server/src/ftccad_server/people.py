"""Positions, rights, codes and the team's words. Pure: no database, no clock of its own."""
import hashlib
import secrets
import unicodedata
from datetime import datetime, timedelta
from typing import Literal

from .protocol import clean_text

POSITIONS = ("none", "builder", "lead", "mentor")   # low to high
SCREEN_WORDS = {"none": "No position yet", "builder": "Builder", "lead": "Mechanical lead", "mentor": "Mentor"}
CLI_WORDS = {"none": "none", "builder": "builder", "lead": "mechanical lead", "mentor": "mentor"}
_TYPED = {"none": "none", "builder": "builder", "lead": "lead", "mechanical-lead": "lead",
          "mechanical lead": "lead", "mentor": "mentor"}

Right = Literal["keep", "make_project", "make_robot", "change_robot", "use_ai", "run_team"]
LEAST: dict[Right, str] = {"keep": "builder", "make_project": "builder", "use_ai": "builder",
                           "make_robot": "lead", "change_robot": "lead", "run_team": "mentor"}
_REFUSALS = {
    "keep": "Builders and up can keep versions on the Jetson.",
    "make_project": "Builders and up can make projects.",
    "use_ai": "Builders and up can use the AI.",
    "make_robot": "Mechanical leads and mentors can make a robot project.",
    # Keep into a robot, and send the STEP files it places: until approval requests are built (import design 5).
    "change_robot": "Mechanical leads and mentors can change the robot.",
    "run_team": "Only mentors can change the team.",
}
AI_OFF = "The AI is off for you. A mentor can tell you why."

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LIFE = timedelta(hours=24)
MAX_LAPTOPS = 5
MAX_WAITING_INVITES = 10
MAX_NAME = 40
WRONG_TRIES = 5
WRONG_WINDOW = timedelta(minutes=10)

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def position_from_cli(word: str) -> str:
    position = _TYPED.get(" ".join(word.casefold().split()))
    if position is None:
        raise ValueError(f"There is no position called {word}. Use mentor, lead, builder or none.")
    return position


def may(position: str, right: Right) -> bool:
    return POSITIONS.index(position) >= POSITIONS.index(LEAST[right])


def refusal(position: str, right: Right) -> str:
    return f"{_REFUSALS[right]} Your position: {SCREEN_WORDS[position]}."


def new_code() -> str:
    letters = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return f"{letters[:4]}-{letters[4:8]}-{letters[8:]}"


def normalize_code(typed: str) -> str | None:
    """The code in `typed`, or None if it can't be one. As team.ts `normalizeCode` and Rust's `code_hash`
    (all tested against protocol/fixtures/words/team.json): only ASCII letters and digits count, so a
    code pasted with a comma, en dashes or spaces of any kind still reads; O is 0, I and L are 1."""
    text = "".join(ch for ch in typed if ch.isascii() and ch.isalnum()).upper()
    text = text.replace("O", "0").replace("I", "1").replace("L", "1")
    return text if len(text) == 12 and all(ch in ALPHABET for ch in text) else None


def code_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def clean_label(typed: str) -> str:
    """A name or a laptop name as it is kept and shown: composed (NFC), every run of spaces, tabs or
    line breaks one space, and without control or format characters (Unicode Cc and Cf). So an escape
    sequence can't reach the Jetson's terminal, and a zero-width character can't make a second Vlad."""
    text = " ".join(unicodedata.normalize("NFC", clean_text(typed)).split())
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))
    return " ".join(text.split())   # what was between two dropped characters may meet


def clean_name(typed: str) -> str:
    name = clean_label(typed)
    if not name:
        raise ValueError("Type a name.")
    if len(name) > MAX_NAME:
        raise ValueError(f"Use at most {MAX_NAME} characters for a name.")
    return name


def name_key(name: str) -> str:
    """How names are compared: cleaned as they are kept, then without capitals."""
    return unicodedata.normalize("NFC", clean_name(name).casefold())


def laptop_name_for(name: str) -> str:
    return f"{name}'s laptop"


def free_laptop_name(wanted: str, taken: set[str]) -> str:
    if wanted not in taken:
        return wanted
    number = 2
    while f"{wanted} {number}" in taken:
        number += 1
    return f"{wanted} {number}"


def _screen(position: str) -> str:
    return SCREEN_WORDS.get(position, position)   # a position as stored, or already its screen word


def change_text(kind: str, by: str, person: str, detail: dict) -> str:
    if kind == "update":
        return f"The update made {person} the owner, a Mentor, with the AI on, with every laptop from before"
    if kind == "invite":
        return f"{by} invited {person} as a {_screen(detail['position'])}"
    if kind == "code":
        return f"{by} made a code for another laptop of {person}"
    if kind == "join":
        return f"{person} joined on {detail['laptop']}"
    if kind == "position":
        if detail["position"] in ("none", SCREEN_WORDS["none"]):
            return f"{by} took away {person}'s position"
        return f"{by} made {person} a {_screen(detail['position'])}"
    if kind == "rename":
        return f"{by} renamed {detail['old']} to {person}"
    if kind == "ai":
        return f"{by} switched the AI {'on' if detail['on'] else 'off'} for {person}"
    if kind == "remove_person":
        return f"{by} removed {person} from the team"
    if kind == "remove_laptop":
        return f"{by} removed the laptop {detail['laptop']} of {person}"
    if kind == "cancel":
        return f"{by} cancelled the code for {person}"
    if kind == "owner":
        return f"{by} made {person} the owner"
    raise ValueError(f"No such change: {kind}")


def day_time(at: datetime, now: datetime) -> str:
    """Within 7 days of now, before or after (a code runs out tomorrow): "Saturday 10:42"."""
    local = at.astimezone(now.tzinfo)
    clock = f"{local:%H:%M}"
    if abs(now - at) < timedelta(days=7):
        return f"{_DAYS[local.weekday()]} {clock}"
    return f"{local.day} {_MONTHS[local.month - 1]} {clock}"
