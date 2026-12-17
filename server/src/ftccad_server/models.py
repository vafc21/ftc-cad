"""The models the app offers and how good they are at CAD, from models.json, which is edited by hand.

The file has only the scores. The ranks are worked out from them, so the two can't disagree.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from .config import ConfigError
from .protocol import Effort

MODELS_FILE = Path(__file__).with_name("models.json")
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


class _Score(_Part):
    score: float = Field(ge=0, le=1)
    about: bool = False


class _Entry(_Part):
    cli: Literal["claude", "codex"]
    id: _Name
    label: _Name
    is_new: bool = False
    scores: dict[Effort, _Score | None] = {}

    def score(self, effort: Effort) -> _Score | None:
        return self.scores.get(effort)


class _Source(_Part):
    name: str
    url: str
    read_on: date


class _File(_Part):
    scores_from: _Source
    models: list[_Entry] = Field(min_length=1)

    @model_validator(mode="after")
    def _different_ids(self) -> _File:
        ids = [entry.id for entry in self.models]
        for id in ids:
            if ids.count(id) > 1:
                raise ValueError(f"the id {id} is there twice")
        return self


@cache
def load_models() -> tuple[Model, ...]:
    """The list as it was when the server started: an edit counts from the next start on, so a
    half-finished one can't break a running server. Raises ConfigError."""
    return read_models(MODELS_FILE)


def read_models(path: Path) -> tuple[Model, ...]:
    try:
        file = _File.model_validate_json(path.read_bytes().removeprefix(BOM))
    except OSError as error:
        raise ConfigError(f"Could not read the model list {path}: {error.strerror}.") from None
    except ValidationError as error:
        first = error.errors()[0]
        where = ", ".join(str(part + 1) if isinstance(part, int) else part for part in first["loc"])
        raise ConfigError(f"The model list has a mistake: {where + ': ' if where else ''}{first['msg'].removeprefix('Value error, ')}. "
                          f"Correct the file {path}.") from None
    source = file.scores_from.model_dump(mode="json")
    return tuple(Model(entry.cli, entry.id, entry.label,
                       {effort: _rank(entry, effort, file.models) for effort in get_args(Effort)},
                       entry.is_new, source) for entry in file.models)


def _rank(entry: _Entry, effort: Effort, entries: list[_Entry]) -> Rank | None:
    mine = entry.score(effort)
    if mine is None:
        return None
    better = sum(1 for other in entries if (score := other.score(effort)) and score.score > mine.score)
    return Rank(1 + better, mine.score, mine.about)
