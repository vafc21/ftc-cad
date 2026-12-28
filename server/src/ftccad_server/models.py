"""The models the app offers and how good they are at CAD.

There are two lists of the same form. models.json beside this file comes with the server. The other one,
/etc/ftccad/models.json, is written on the Jetson by `ftccad-server update-models` (update.py) and can be edited
by hand. Of each line of models (Opus, Sol, ...) the newer entry of the two counts, so neither an old file on the
Jetson nor an old server hides a newer model. The server and run-cli (lockdown.py) both read them here.

The files have only the scores. The ranks are worked out from them, so the two can't disagree.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from .config import ConfigError
from .protocol import Effort

log = logging.getLogger(__name__)

MODELS_FILE = Path(__file__).with_name("models.json")
UPDATED_FILE = Path("/etc/ftccad/models.json")   # root's, so the server's user can't add a model to it
BOM = b"\xef\xbb\xbf"   # some editors put this at the start of a file

_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


@dataclass(frozen=True)
class Rank:
    rank: int      # 1 is the best; models with the same score share a rank
    score: float
    about: bool    # the score is not exact; the app says "about"


@dataclass(frozen=True)
class Model:
    cli: str
    id: str
    label: str
    ranks: dict[Effort, Rank | None]   # None: no score, never a guess
    is_new: bool
    scores_from: dict[str, str]


# ---- the file ----

class _Part(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")   # a misspelled name must not go unnoticed


class Score(_Part):
    score: float = Field(ge=0, le=1)
    about: bool = False


class Entry(_Part):
    cli: Literal["claude", "codex"]
    id: _Name
    label: _Name
    is_new: bool = False
    scores: dict[Effort, Score | None] = {}

    def score(self, effort: Effort) -> Score | None:
        return self.scores.get(effort)


class Source(_Part):
    name: str
    url: str
    read_on: date


class ModelList(_Part):
    """What a file holds."""
    scores_from: Source
    models: list[Entry] = Field(min_length=1)

    @model_validator(mode="after")
    def _different_ids(self) -> ModelList:
        ids = [entry.id for entry in self.models]
        for id in ids:
            if ids.count(id) > 1:
                raise ValueError(f"the id {id} is there twice")
        return self

    def text(self) -> str:
        """As a file, one model to a line, for people to read and edit."""
        def line(part: BaseModel) -> str:
            return json.dumps(part.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False)

        models = ",\n".join(f"    {line(entry)}" for entry in self.models)
        return f'{{\n  "scores_from": {line(self.scores_from)},\n  "models": [\n{models}\n  ]\n}}\n'


# ---- lines and versions, as the labels say them: "Claude Opus 5.6" is version 5.6 of the line opus ----

def line_of(label: str) -> str:
    """The last word without a digit, in small letters."""
    return next((word for word in reversed(label.lower().split()) if not re.search(r"\d", word)), label.lower())


def version_of(label: str) -> tuple[int, ...]:
    """(5, 6); () if the label names none."""
    found = re.search(r"\d+(?:\.\d+)*", label)
    return tuple(int(part) for part in found.group().split(".")) if found else ()


def label_of(id: str) -> str | None:
    """The label for a program's own name of a model: "Claude Opus 5.6" for claude-opus-5-6 (also with a date or
    [1m] behind it), "GPT-6.2 Sol" for gpt-6.2-sol. None for a name of any other form."""
    if found := re.fullmatch(r"claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", id):
        line, *version = found.groups()
        return f"Claude {line.title()} {'.'.join(part for part in version if part)}"
    if found := re.fullmatch(r"gpt-(\d{1,2}(?:\.\d{1,2})?)-([a-z]+)", id):
        return f"GPT-{found.group(1)} {found.group(2).title()}"
    return None


@cache
def load_models() -> tuple[Model, ...]:
    """The list as it was when the server started: an edit counts from the next start on, so a
    half-finished one can't break a running server. Raises ConfigError."""
    return _ranked(newest_list())


def id_of_line(cli: str, line: str) -> str:
    """The id of the model that stands for this line now. Both programs' lines are in every list (newest_list)."""
    return next(model.id for model in load_models() if model.cli == cli and line_of(model.label) == line)


def with_new_scores(models: Sequence[Model]) -> Sequence[Model]:
    """The same models with the scores the files hold now, so that a new reading of the board shows without a
    restart. If the files name other models now, or can't be read, nothing changes before the next start."""
    try:
        now = {model.id: model for model in _ranked(newest_list())}
    except ConfigError:
        return models
    if any(model.id not in now or now[model.id].label != model.label for model in models):
        return models
    return [now[model.id] for model in models]


def read_models(path: Path) -> tuple[Model, ...]:
    return _ranked(read_list(path))


def newest_list() -> ModelList:
    """The packaged list, with each entry that the updated one has in a newer version, or in the same version with
    scores read on the same day or later. A line that only the updated list has is left out: which lines there are
    is decided with a new server. A broken updated list is passed over; a broken packaged one raises ConfigError."""
    packaged = read_list(MODELS_FILE)
    try:
        updated = read_list(UPDATED_FILE) if UPDATED_FILE.exists() else None
    except ConfigError as error:
        log.warning("%s Until then the list that came with the server counts.", error)
        updated = None
    if updated is None:
        return packaged
    others = {(entry.cli, line_of(entry.label)): entry for entry in updated.models}

    def newer(entry: Entry) -> Entry:
        other = others.get((entry.cli, line_of(entry.label)))
        if other is None:
            return entry
        mine = (version_of(entry.label), packaged.scores_from.read_on)
        return other if (version_of(other.label), updated.scores_from.read_on) >= mine else entry

    models = [newer(entry) for entry in packaged.models]
    # The scores say one date. If they are from both lists it is the older one, so that none looks fresher than it is.
    used = [file.scores_from for file in (packaged, updated)
            if any(entry is mine and entry.scores for entry in models for mine in file.models)]
    return ModelList(scores_from=min(used or [packaged.scores_from], key=lambda source: source.read_on), models=models)


def read_list(path: Path) -> ModelList:
    try:
        return ModelList.model_validate_json(path.read_bytes().removeprefix(BOM))
    except OSError as error:
        raise ConfigError(f"Could not read the model list {path}: {error.strerror}.") from None
    except ValidationError as error:
        first = error.errors()[0]
        where = ", ".join(str(part + 1) if isinstance(part, int) else part for part in first["loc"])
        raise ConfigError(f"The model list has a mistake: {where + ': ' if where else ''}{first['msg'].removeprefix('Value error, ')}. "
                          f"Correct the file {path}.") from None


def _ranked(file: ModelList) -> tuple[Model, ...]:
    source = file.scores_from.model_dump(mode="json")
    return tuple(Model(entry.cli, entry.id, entry.label,
                       {effort: _rank(entry, effort, file.models) for effort in get_args(Effort)},
                       entry.is_new, source) for entry in file.models)


def _rank(entry: Entry, effort: Effort, entries: list[Entry]) -> Rank | None:
    mine = entry.score(effort)
    if mine is None:
        return None
    better = sum(1 for other in entries if (score := other.score(effort)) and score.score > mine.score)
    return Rank(1 + better, mine.score, mine.about)
