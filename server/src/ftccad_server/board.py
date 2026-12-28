"""The scores on BenchCAD's page, for the list of models (update.py reads it every week).

The page has several tables. The one with a Harness column tests the models inside Claude Code and Codex, the two
programs this server runs, so only that one counts. A page in any other form than the one known here is not read at
all: then the old scores stay, with their date. No score is ever made up or taken from another version or speed.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from html.parser import HTMLParser

from .models import ModelList, Score
from .pages import read_html

BOARD_URL = "https://benchcad.com/leaderboard"
SPEEDS = ("high", "max")   # the ones the design ranks by (section 8); the app says there are no scores for Quick
_HARNESSES = {"Claude Code": "claude", "Codex": "codex"}
_NAME = re.compile(r"(\S.*\S) \((low|medium|high|xhigh|max)\)")
_SCORE = re.compile(r"(≈?)\s*(0\.\d+|1\.0+)")
_FEWEST = 10   # the page has 55 such rows (2026-12-27)

Board = Mapping[tuple[str, str, str], Score]   # (program, label, speed as the programs name it)


class BoardNotRead(Exception):
    """The page is not in the form we know. The text is ours and holds nothing of the page."""


class _Tables(HTMLParser):
    """Every table that is closed again, as rows of cells. A cell is its bold text, or all of it without any. Texts
    are kept as their pieces until a cell ends: joined piece by piece, a long one would take ever longer."""

    def __init__(self):
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._rows: list[list[str]] | None = None
        self._all: list[str] | None = None   # the open cell's texts
        self._bold: list[str] = []
        self._in_bold = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._rows = []
        elif tag == "tr" and self._rows is not None:
            self._rows.append([])
        elif tag in ("td", "th"):
            self._all, self._bold = [], []
        elif tag == "b":
            self._in_bold = True

    def handle_data(self, data):
        if self._all is not None:
            self._all.append(data)
            if self._in_bold:
                self._bold.append(data)

    def handle_endtag(self, tag):
        if tag == "b":
            self._in_bold = False
        elif tag in ("td", "th") and self._all is not None and self._rows:
            self._rows[-1].append(" ".join(("".join(self._bold) or "".join(self._all)).split()))
            self._all = None
        elif tag == "table" and self._rows is not None:
            self.tables.append(self._rows)
            self._rows = None


def read_board(page: str) -> Board:
    """Raises BoardNotRead."""
    parser = _Tables()
    read_html(parser, page)
    found = [rows for rows in parser.tables if rows and "Harness" in rows[0]]
    if len(found) != 1:
        raise BoardNotRead("the page has no table with a Harness column" if not found
                           else "the page has several tables with a Harness column")
    head, *rows = found[0]
    if not {"Model", "Score"} <= set(head):
        raise BoardNotRead("the table has other columns")
    board: dict[tuple[str, str, str], Score] = {}
    for row in rows:
        if len(row) != len(head):
            raise BoardNotRead("a row of the table is not whole")
        cells = dict(zip(head, row))
        name, cli = _NAME.fullmatch(cells["Model"]), _HARNESSES.get(cells["Harness"])
        if name is None or cli is None or cells["Score"] in ("", "—"):
            continue
        score = _SCORE.fullmatch(cells["Score"])
        if score is None:
            raise BoardNotRead("a score is not a number from 0 to 1")
        key, value = (cli, *name.groups()), Score(score=float(score.group(2)), about=bool(score.group(1)))
        if board.setdefault(key, value) != value:
            raise BoardNotRead("a model is there twice with different scores")
    if len(board) < _FEWEST:
        raise BoardNotRead("the table has hardly any scores")
    return board


def with_scores(old: ModelList, board: Board, today: date) -> ModelList:
    """The same models with the board's scores for exactly their labels, as read today. A new one is no longer
    "new" once it has all its scores. Raises BoardNotRead if most of the scores shown until now are gone."""
    models = []
    for entry in old.models:
        scores = {speed: board[key] for speed in SPEEDS if (key := (entry.cli, entry.label, speed)) in board}
        models.append(entry.model_copy(update={"scores": scores, "is_new": entry.is_new and len(scores) < len(SPEEDS)}))
    before, now = ({(entry.id, speed) for entry in each for speed in SPEEDS if entry.score(speed)}
                   for each in (old.models, models))
    if 2 * len(before - now) > len(before):
        raise BoardNotRead("most of the scores shown now are not on the page")
    return ModelList(scores_from=old.scores_from.model_copy(update={"read_on": today}), models=models)
