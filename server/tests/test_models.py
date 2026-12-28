import json
import re
from pathlib import Path

import pytest

import ftccad_server.models as models_module
from ftccad_server.admin import main
from ftccad_server.config import ConfigError
from ftccad_server.models import load_models, read_models

SOURCE = {"name": "BenchCAD", "url": "https://benchcad.com/leaderboard", "read_on": "2026-12-27"}
BOARD = Path(__file__).parent / "fixtures" / "board" / "leaderboard.html"


def entry(id="opus", **more):
    return {"cli": "claude", "id": id, "label": id.title(), **more}


def scored(id, high=None, max=None):
    return entry(id, scores={name: {"score": score} for name, score in (("high", high), ("max", max)) if score is not None})


@pytest.fixture
def read(tmp_path):
    """Reads a models.json with this content."""
    def read(content):
        path = tmp_path / "models.json"
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return read_models(path)

    return read


def test_the_list_is_the_one_in_the_design():
    assert [(m.cli, m.id, m.label) for m in load_models()] == [
        ("claude", "fable", "Claude Fable 5.2"), ("claude", "opus", "Claude Opus 5.6"),
        ("claude", "sonnet", "Claude Sonnet 5.6"), ("claude", "haiku", "Claude Haiku 5.5"),
        ("codex", "gpt-6.3-astra", "GPT-6.3 Astra"), ("codex", "gpt-6.2-sol", "GPT-6.2 Sol"),
        ("codex", "gpt-6.1-terra", "GPT-6.1 Terra"), ("codex", "gpt-6-luna", "GPT-6 Luna")]


@pytest.mark.parametrize("effort, expected", [
    ("high", {"opus": (1, 0.790), "sonnet": (2, 0.708), "gpt-6.2-sol": (3, 0.640), "fable": (4, 0.609),
              "haiku": (5, 0.112)}),
    ("max", {"opus": (1, 0.914), "fable": (2, 0.835), "sonnet": (3, 0.820), "gpt-6.2-sol": (4, 0.731),
             "haiku": (5, 0.229)}),
    ("medium", {}),
])
def test_the_ranks_are_the_ones_in_the_design(effort, expected):
    ranks = {m.id: m.ranks[effort] for m in load_models()}
    assert {id: (rank.rank, rank.score) for id, rank in ranks.items() if rank is not None} == expected
    assert len(ranks) == 8   # the others are there, as None
    assert [id for id, rank in ranks.items() if rank and rank.about] == (
        ["fable", "opus", "sonnet"] if effort == "high" else [])


def test_every_score_is_the_one_on_the_board_and_none_is_left_out():
    """The table with a Harness column tests the models inside the two programs this server runs."""
    [table] = [t for t in re.findall(r"(?s)<table>.*?</table>", BOARD.read_text()) if "<th>Harness</th>" in t]
    board = {(name, effort, harness): (float(score), bool(about)) for name, effort, harness, about, score in re.findall(
        r'<b>([^<]+) \((low|medium|high|xhigh|max)\)</b>.*?<td><b>([^<]+)</b></td>.*?<span class="lbt__v">(≈?)([0-9.]+)</span>', table)}
    assert len(board) == 55
    for model in load_models():
        harness = {"claude": "Claude Code", "codex": "Codex"}[model.cli]
        for effort in ("high", "max"):
            rank = model.ranks[effort]
            assert (rank and (rank.score, rank.about)) == board.get((model.label, effort, harness)), (model.label, effort)


def test_only_the_newest_gpt_is_new_and_all_say_where_the_scores_are_from():
    assert [m.id for m in load_models() if m.is_new] == ["gpt-6.3-astra"]
    assert all(m.scores_from == SOURCE for m in load_models())


def test_ranks_follow_the_scores_and_the_order_of_the_file_stays(read):
    models = read({"scores_from": SOURCE, "models": [
        scored("low", high=0.1), scored("none"), scored("best", high=0.9), scored("same", high=0.5),
        scored("also", high=0.5, max=0)]})
    assert [m.id for m in models] == ["low", "none", "best", "same", "also"]
    assert [m.ranks["high"] and m.ranks["high"].rank for m in models] == [4, None, 1, 2, 2]
    assert [m.ranks["max"] and m.ranks["max"].rank for m in models] == [None, None, None, None, 1]


def test_blanks_around_names_and_a_mark_at_the_start_do_not_matter(read):
    """Some editors put a byte-order mark at the start of a file."""
    text = json.dumps({"scores_from": SOURCE, "models": [{"cli": "claude", "id": " opus\t", "label": " Claude Opus\n"}]})
    [model] = read(b"\xef\xbb\xbf" + text.encode())
    assert (model.id, model.label) == ("opus", "Claude Opus")


GOOD = {"scores_from": SOURCE, "models": [entry()]}


@pytest.mark.parametrize("content, where", [
    (b"", ""), (b"{", ""), (b"[]", ""), (b'{"models": "\xff"}', ""),
    ({"scores_from": SOURCE}, "models"),
    ({**GOOD, "models": []}, "models"),
    ({**GOOD, "scores_from": {**SOURCE, "read_on": "last week"}}, "scores_from, read_on"),
    ({**GOOD, "models": [entry(), entry("x", cli="gemini")]}, "models, 2, cli"),
    ({**GOOD, "models": [entry(is_mew=True)]}, "models, 1, is_mew"),
    ({**GOOD, "models": [entry(scores={"hihg": {"score": 0.5}})]}, "models, 1, scores, hihg"),
    ({**GOOD, "models": [entry(scores={"high": {"score": 64}})]}, "models, 1, scores, high, score"),
    ({**GOOD, "models": [entry(scores={"high": {"score": "0.5"}})]}, "models, 1, scores, high, score"),
    ({**GOOD, "models": [entry(scores={"high": {"score": float("nan")}})]}, ""),
    ({**GOOD, "models": [entry(scores={"high": {"rank": 1, "score": 0.5}})]}, "models, 1, scores, high, rank"),
    ({**GOOD, "models": [entry(), entry("b"), entry()]}, "the id opus is there twice"),
    ({**GOOD, "models": [entry(), entry("opus ")]}, "the id opus is there twice"),
    ({**GOOD, "models": [entry(" ")]}, "models, 1, id"),
    ({**GOOD, "models": [entry(label="\t")]}, "models, 1, label"),
])
def test_a_broken_file_is_one_plain_line(read, content, where):
    with pytest.raises(ConfigError) as error:
        read(content)
    text = str(error.value)
    assert text.startswith("The model list has a mistake: ") and "models.json" in text
    assert where in text and "Value error" not in text and "\n" not in text and len(text) < 400


def test_a_missing_file_is_one_plain_line(tmp_path):
    with pytest.raises(ConfigError, match="^Could not read the model list .*models.json: No such file"):
        read_models(tmp_path / "models.json")


def test_a_broken_file_stops_the_server_at_start(tmp_path, monkeypatch, capsys):
    broken = tmp_path / "models.json"
    broken.write_text("{")
    monkeypatch.setattr(models_module, "MODELS_FILE", broken)
    load_models.cache_clear()
    try:
        code = main(["serve"], {"FTCCAD_DATA_DIR": str(tmp_path / "data"), "FTCCAD_PUBLIC_HOST": "127.0.0.1"})
    finally:
        load_models.cache_clear()
    out, err = capsys.readouterr()
    assert (code, out, len(err.splitlines())) == (1, "", 1)
    assert err.startswith("The model list has a mistake: ")


def test_a_running_server_goes_on_with_the_list_it_started_with(tmp_path, monkeypatch):
    """Or a half-finished edit would break every job."""
    before = load_models()
    monkeypatch.setattr(models_module, "MODELS_FILE", tmp_path / "gone.json")
    assert load_models() == before
