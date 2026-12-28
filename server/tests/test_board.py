"""BenchCAD's page (board.py), read from the copy in fixtures/board and from broken copies of it."""
from datetime import date
from pathlib import Path

import pytest

from ftccad_server.board import BoardNotRead, read_board, with_scores
from ftccad_server.models import Entry, ModelList, Score, newest_list

PAGE = (Path(__file__).parent / "fixtures" / "board" / "leaderboard.html").read_text()
TODAY = date(2027, 1, 5)


def a_list(*entries: Entry, read_on=date(2026, 12, 27)) -> ModelList:
    source = {"name": "BenchCAD", "url": "https://benchcad.com/leaderboard", "read_on": read_on}
    return ModelList(scores_from=source, models=list(entries))


def entry(label, cli="claude", **more) -> Entry:
    return Entry(cli=cli, id=label.lower().replace(" ", "-"), label=label, **more)


def test_the_scores_of_the_two_programs_are_read():
    board = read_board(PAGE)
    assert len(board) == 55   # every row of that table but the one without a speed
    assert board["claude", "Claude Opus 5.6", "max"] == Score(score=0.914)
    assert board["claude", "Claude Opus 5.6", "high"] == Score(score=0.790, about=True)   # "≈0.790"
    assert board["codex", "GPT-6.2 Sol", "high"] == Score(score=0.640)
    assert ("codex", "Claude Opus 5.6", "max") not in board and ("claude", "GPT-6.2 Sol", "max") not in board


def test_todays_board_gives_todays_list():
    """The packaged list is exactly what the updater would make of the same page."""
    now = newest_list()
    assert with_scores(now, read_board(PAGE), date(2026, 12, 27)) == now


def cut(text, after):
    return text[:text.index(after) + len(after)]


BROKEN = {
    "nothing": "",
    "a page that needs JavaScript": "<html><body><div id=app></div><script src=app.js></script></body></html>",
    "no Harness column": PAGE.replace("<th>Harness</th>", "<th>Program</th>"),
    "two such tables": PAGE + PAGE,
    "cut off in the table": cut(PAGE, "GPT-6.1 Sol (max)"),
    "cut off after a row": cut(PAGE, "≈0.838</span></td><td>—</td><td>≈$4 (est.)</td></tr>"),
    "scores in percent": PAGE.replace('"lbt__v">0.', '"lbt__v">9'),
    "a score that is a word": PAGE.replace('"lbt__v">0.914<', '"lbt__v">best<'),
    "a model twice with two scores": PAGE.replace("Claude Opus 5.5 (max)", "Claude Opus 5.6 (max)"),
    "hardly any rows": PAGE.replace("Claude Code</b>", "Cursor</b>").replace("<b>Codex</b>", "<b>Cursor</b>"),
}


@pytest.mark.parametrize("what", list(BROKEN))
def test_a_page_in_another_form_is_not_read_at_all(what):
    assert BROKEN[what] != PAGE
    with pytest.raises(BoardNotRead) as error:
        with_scores(newest_list(), read_board(BROKEN[what]), TODAY)
    assert "\n" not in str(error.value) and "<" not in str(error.value)


def test_a_row_without_a_score_is_passed_over():
    board = read_board(PAGE.replace('"lbt__v">0.914<', '"lbt__v">—<'))
    assert ("claude", "Claude Opus 5.6", "max") not in board and len(board) == 54


def test_a_new_model_gets_only_the_scores_of_exactly_its_label_and_speed():
    board = {("claude", "Claude Opus 5.7", "max"): Score(score=0.95), ("claude", "Claude Opus 5.6", "high"): Score(score=0.8)}
    new = with_scores(a_list(entry("Claude Opus 5.7", is_new=True)), board, TODAY)
    assert new.models[0].scores == {"max": Score(score=0.95)}
    assert new.models[0].is_new and new.scores_from.read_on == TODAY   # still no score for Normal


def test_a_model_is_no_longer_new_once_it_has_all_its_scores():
    board = {("codex", "GPT-6.3 Astra", effort): Score(score=0.9) for effort in ("medium", "high", "max")}
    new = with_scores(a_list(entry("GPT-6.3 Astra", "codex", is_new=True), entry("GPT-6 Luna", "codex")), board, TODAY)
    assert [(m.is_new, set(m.scores)) for m in new.models] == [(False, {"high", "max"}), (False, set())]


def test_a_score_that_left_the_board_goes_but_not_most_of_them_at_once():
    three = {effort: Score(score=0.5) for effort in ("high", "max")}
    old = a_list(entry("Claude Opus 5.6", scores=three), entry("Claude Haiku 5.5", scores=three))
    board = {("claude", "Claude Opus 5.6", effort): Score(score=0.6) for effort in ("high", "max")}
    assert with_scores(old, board, TODAY).models[1].scores == {}
    with pytest.raises(BoardNotRead, match="most of the scores"):
        with_scores(old, {("claude", "Claude Opus 5.6", "max"): Score(score=0.6)}, TODAY)


# ---- large and awkward input: the time grows with its size, never faster ----

TABLE = "<table><tr><th>Harness</th></tr><tr><td>"
AWKWARD = {
    "a cell in pieces": TABLE + f"{'a' * 50}<i>" * 150_000,
    "a bold cell in pieces": TABLE + "<b>" + f"{'a' * 50}<i>" * 150_000,
    "a cell of signs": TABLE + "<" * 600_000,
    "a name that is almost one": TABLE.replace("Harness", "Model</th><th>Score</th><th>Harness") + "a (" * 700_000
                                 + "</td><td>0.5</td><td>Codex</td></tr></table>",
    "a long score": TABLE.replace("Harness", "Model</th><th>Score</th><th>Harness") + "GPT-6 Luna (max)</td><td>0."
                    + "1" * 2_000_000 + "</td><td>Codex</td></tr></table>",
    "rows": "<table>" + "<tr>" * 400_000 + "</table>",
    "tables": "<table><tr></table>" * 100_000,
}


@pytest.mark.timeout(8)
@pytest.mark.parametrize("what", list(AWKWARD))
def test_a_large_and_awkward_page_is_refused_in_time(what):
    with pytest.raises(BoardNotRead):
        read_board(AWKWARD[what])
