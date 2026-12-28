import json
import re
from pathlib import Path

import pytest

import ftccad_server.models as models_module
from ftccad_server.admin import main
from ftccad_server.config import ConfigError
from ftccad_server.lockdown import Refused, build
from ftccad_server.models import Entry, ModelList, line_of, load_models, newest_list, read_models, version_of, with_new_scores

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


# ---- the list that update-models writes (/etc/ftccad/models.json), beside the packaged one ----

def listed(label, id=None, cli="claude", **more):
    return {"cli": cli, "id": id or label.split()[1].lower(), "label": label, **more}


def on(day):
    return {**SOURCE, "read_on": day}


HIGH = {"scores": {"high": {"score": 0.5}}}
PACKAGED = {"scores_from": on("2026-12-27"), "models": [
    listed("Claude Opus 5.6", **HIGH), listed("Claude Haiku 5.5"),
    listed("GPT-6.2 Sol", "gpt-6.2-sol", "codex", **HIGH), listed("GPT-6.1 Terra", "gpt-6.1-terra", "codex"),
    listed("GPT-6 Luna", "gpt-6-luna", "codex")]}


@pytest.fixture
def lists(tmp_path, monkeypatch):
    """Puts these two lists in their places (None: no file), as they are when a server or run-cli starts."""
    packaged, updated = tmp_path / "packaged.json", tmp_path / "etc" / "models.json"
    updated.parent.mkdir()
    monkeypatch.setattr(models_module, "MODELS_FILE", packaged)
    monkeypatch.setattr(models_module, "UPDATED_FILE", updated)

    def lists(new, old=PACKAGED):
        packaged.write_text(json.dumps(old))
        updated.unlink(missing_ok=True)
        if new is not None:
            updated.write_text(new if isinstance(new, str) else json.dumps(new))
        load_models.cache_clear()
        return load_models()

    yield lists
    load_models.cache_clear()


def labels(models):
    return [m.label for m in models]


def test_a_label_says_its_line_and_version():
    assert [(line_of(l), version_of(l)) for l in ("Claude Opus 5.6", "GPT-6.3 Astra", "GPT-6 Luna", "Claude Opus 10")] == [
        ("opus", (5, 6)), ("astra", (6, 3)), ("luna", (6,)), ("opus", (10,))]
    assert version_of("Claude Opus 5.10") > version_of("Claude Opus 5.9") > version_of("Claude Opus 5")
    assert version_of("Claude Opus") == ()


def test_without_an_updated_list_the_packaged_one_counts(lists):
    assert labels(lists(None)) == [m["label"] for m in PACKAGED["models"]]


def test_a_newer_version_of_a_line_takes_the_old_ones_place(lists):
    models = lists({"scores_from": on("2027-01-05"), "models": [
        listed("GPT-6.4 Sol", "gpt-6.4-sol", "codex", is_new=True), listed("Claude Opus 5.7", is_new=True),
        listed("Claude Haiku 5.5", **HIGH), listed("GPT-6.1 Terra", "gpt-6.1-terra", "codex"),
        listed("GPT-6 Luna", "gpt-6-luna", "codex")]})
    assert labels(models) == ["Claude Opus 5.7", "Claude Haiku 5.5", "GPT-6.4 Sol", "GPT-6.1 Terra", "GPT-6 Luna"]
    opus = models[0]
    assert (opus.id, opus.is_new, opus.ranks["high"]) == ("opus", True, None)   # not the old model's score
    assert models[0].scores_from["read_on"] == "2027-01-05"


def test_run_cli_starts_the_new_model_and_refuses_the_replaced_one(lists):
    lists(None)
    assert "gpt-6.2-sol" in build("codex", ["job", "gpt-6.2-sol", "high"])
    lists({**PACKAGED, "models": [listed("GPT-6.4 Sol", "gpt-6.4-sol", "codex")]})
    assert "gpt-6.4-sol" in build("codex", ["job", "gpt-6.4-sol", "high"])
    for refused in ("gpt-6.2-sol", "gpt-6.5-sol"):
        with pytest.raises(Refused):
            build("codex", ["job", refused, "high"])


def test_an_older_updated_list_never_hides_a_newer_server(lists):
    """A new server can bring newer models than the Jetson found by itself: then its own list counts, line by line."""
    models = lists({"scores_from": on("2027-02-01"), "models": [
        listed("Claude Opus 5.5", scores={"high": {"score": 0.9}}), listed("GPT-6.4 Sol", "gpt-6.4-sol", "codex")]})
    assert labels(models) == ["Claude Opus 5.6", "Claude Haiku 5.5", "GPT-6.4 Sol", "GPT-6.1 Terra", "GPT-6 Luna"]
    assert models[0].ranks["high"].score == 0.5
    assert models[0].scores_from["read_on"] == "2026-12-27"   # of two lists the older date: never fresher than it is


@pytest.mark.parametrize("day, score", [("2027-01-05", 0.7), ("2026-12-27", 0.7), ("2026-12-20", 0.5)])
def test_of_the_same_models_the_scores_that_were_read_last_count(lists, day, score):
    models = lists({"scores_from": on(day), "models": [listed("Claude Opus 5.6", scores={"high": {"score": 0.7}})]})
    assert models[0].ranks["high"].score == score
    assert models[0].scores_from["read_on"] == "2026-12-27"   # GPT-6.2 Sol's score is still the packaged one


def test_a_line_that_only_the_updated_list_has_is_left_out(lists):
    models = lists({"scores_from": on("2027-01-05"), "models": [listed("Claude Mythos 9"), listed("Claude Opus 5.7")]})
    assert labels(models)[0] == "Claude Opus 5.7" and "Claude Mythos 9" not in labels(models)


@pytest.mark.parametrize("broken", ["{", "[]", json.dumps({"scores_from": SOURCE, "models": []})])
def test_a_broken_updated_list_is_passed_over_with_one_line_in_the_log(lists, caplog, broken):
    assert labels(lists(broken)) == [m["label"] for m in PACKAGED["models"]]
    [record] = caplog.records
    assert "etc/models.json" in record.getMessage() and "\n" not in record.getMessage()


def test_the_smallest_and_the_other_model_follow_their_line(lists):
    from ftccad_server.adapters import smallest_model
    from ftccad_server.doctor import other_model
    lists(None)
    assert (smallest_model("claude"), smallest_model("codex"), other_model("codex")) == ("haiku", "gpt-6-luna", "gpt-6.1-terra")
    lists({"scores_from": on("2027-01-05"), "models": [
        listed("GPT-6.4 Luna", "gpt-6.4-luna", "codex"), listed("GPT-6.4 Terra", "gpt-6.4-terra", "codex")]})
    assert (smallest_model("codex"), other_model("codex")) == ("gpt-6.4-luna", "gpt-6.4-terra")


def test_new_scores_show_without_a_restart_but_new_models_do_not(lists, caplog):
    running = list(lists(None))
    updated = models_module.UPDATED_FILE
    updated.write_text(json.dumps({"scores_from": on("2027-01-05"), "models": [
        listed("Claude Opus 5.6", scores={"high": {"score": 0.8}})]}))
    fresh = with_new_scores(running)
    assert fresh[0].ranks["high"].score == 0.8 and labels(fresh) == labels(running)
    updated.write_text(json.dumps({"scores_from": on("2027-01-06"), "models": [listed("Claude Opus 5.7")]}))
    assert with_new_scores(running) is running
    updated.write_text("{")
    assert with_new_scores(fresh)[0].label == "Claude Opus 5.6"


def test_the_list_can_be_written_and_read_again(lists, tmp_path):
    lists(None)
    now = newest_list()
    assert isinstance(now, ModelList) and all(isinstance(entry, Entry) for entry in now.models)
    path = tmp_path / "again.json"
    path.write_text(now.text())
    assert read_models(path) == load_models()
    assert path.read_text().count("\n") > len(now.models)   # a file that its owner can read and edit
